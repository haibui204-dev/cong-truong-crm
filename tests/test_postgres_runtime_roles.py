"""Effective PostgreSQL privilege and lock-order tests using real, separate LOGIN roles."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from foundation.dossiers import change as change_dossier
from foundation.dossiers import detail as dossier_detail
from foundation.material_requests import MaterialError, Scope, command, list_requests
from foundation.migrate import MIGRATIONS
from foundation.runtime_roles import RuntimeRoleError, connect_runtime, validate_runtime
from foundation.seed_browser import seed
from foundation.tasks import change as change_task
from postgres_fixture import PostgresFixture, historical_material, historical_snapshot


class RuntimeRoleTests(unittest.TestCase):
    def setUp(self):
        self.fixture=PostgresFixture(self,create_schema=False)
        self.owner=self.fixture.owner
        self.author_account,self.manager_account,self.outsider_account=seed(self.owner,self.fixture.schema)
        self.fixture.configure()
        self.db=self.fixture.runtime()
        self.author=self.scope(self.author_account)
        self.manager=self.scope(self.manager_account)

    @staticmethod
    def scope(account):
        return Scope(account["workspace"],account["project"],account["account"])

    def submit(self):
        return command(self.db,self.author,key=uuid4(),action="submit",title="Kiểm tra quyền",
                       justification="Dữ liệu giả",estimate=1000)

    def denied(self,statement,params=None):
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            with self.db.transaction():
                self.db.execute(statement,params)
                # Roll back even an unexpectedly accepted mutation before reporting failure.
                self.fail("Runtime unexpectedly accepted a forbidden operation")

    def test_actual_login_is_restricted_and_can_complete_the_domain_workflow(self):
        names=self.db.execute("SELECT current_user AS current_name,session_user AS session_name").fetchone()
        self.assertEqual(self.fixture.runtime_role,self.db.info.user)
        self.assertEqual({"current_name":self.fixture.runtime_role,"session_name":self.fixture.runtime_role},names)
        roles=self.db.execute("""SELECT rolname,rolcanlogin,rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls
            FROM pg_roles WHERE rolname IN (%s,%s)""",(self.fixture.runtime_role,self.fixture.owner_role)).fetchall()
        self.assertEqual(2,len(roles))
        for role in roles:
            self.assertTrue(role["rolcanlogin"])
            for attribute in ("rolsuper","rolcreatedb","rolcreaterole","rolreplication","rolbypassrls"):
                self.assertFalse(role[attribute],(role["rolname"],attribute))
        self.assertEqual(0,self.db.execute("""SELECT count(*) AS n FROM pg_auth_members m
            JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=%s""",(self.fixture.runtime_role,)).fetchone()["n"])
        self.assertFalse(self.db.execute("SELECT has_database_privilege(current_user,current_database(),'CREATE') AS allowed").fetchone()["allowed"])
        owner=self.db.execute("""SELECT r.rolname FROM pg_namespace n JOIN pg_roles r ON r.oid=n.nspowner
            WHERE n.nspname=%s""",(self.fixture.schema,)).fetchone()["rolname"]
        self.assertEqual(self.fixture.owner_role,owner)
        # Reapplying scoped grants is allowed without giving the migrator CREATEROLE.
        self.fixture.configure()
        validate_runtime(self.db,self.fixture.schema)
        first=self.submit()
        returned=command(self.db,self.manager,key=uuid4(),action="return",request=first["id"],version=1,reason="Làm rõ")
        revised=command(self.db,self.author,key=uuid4(),action="resubmit",request=first["id"],version=returned["version"],
                        title="Bản bổ sung",justification="Đủ căn cứ",estimate=1250)
        approved=command(self.db,self.manager,key=uuid4(),action="approve",request=first["id"],version=revised["version"],reason="Duyệt")
        self.assertEqual((4,2,"approved"),(approved["version"],approved["revision"],approved["state"]))
        self.assertEqual(approved["id"],list_requests(self.db,self.author)["items"][0]["id"])

    def test_runtime_cannot_mutate_reference_data_or_rewrite_history(self):
        first=self.submit()
        statements=[
            "SELECT * FROM accounts", "SELECT * FROM workspaces", "SELECT * FROM schema_migrations",
            "UPDATE project_members SET role='manager' WHERE false",
            "INSERT INTO project_members SELECT * FROM project_members WHERE false",
            "DELETE FROM project_members WHERE false",
            "UPDATE projects SET name=name WHERE false",
            "UPDATE sandbox_credentials SET enabled=false WHERE false",
            "UPDATE sandbox_credentials SET verifier=verifier WHERE false",
            "INSERT INTO sandbox_credentials SELECT * FROM sandbox_credentials WHERE false",
            "DELETE FROM sandbox_credentials WHERE false",
            "UPDATE sandbox_sessions SET account_id=account_id WHERE false",
            "UPDATE material_requests SET author_id=author_id WHERE false",
            "UPDATE material_requests SET workspace_id=workspace_id WHERE false",
            "UPDATE material_requests SET policy_version=policy_version WHERE false",
            "DELETE FROM material_requests WHERE false",
            "TRUNCATE material_requests CASCADE",
            "UPDATE material_revisions SET estimate_vnd=estimate_vnd WHERE false",
            "UPDATE material_events SET reason=reason WHERE false",
            "UPDATE material_commands SET fingerprint=fingerprint WHERE false",
            "UPDATE technical_dossiers SET title=title WHERE false",
            "UPDATE technical_dossiers SET policy_version=policy_version WHERE false",
            "UPDATE technical_revisions SET reference=reference WHERE false",
            "UPDATE technical_revisions SET file_id=file_id WHERE false",
            "UPDATE technical_revisions SET file_sha256=file_sha256 WHERE false",
            "UPDATE technical_events SET reason=reason WHERE false",
        ]
        for table in ("material_revisions","material_events","material_commands",
                      "technical_dossiers","technical_revisions","technical_events"):
            statements.extend((f"DELETE FROM {table} WHERE false",f"TRUNCATE {table} CASCADE"))
        for statement in statements:
            with self.subTest(statement=statement):
                self.denied(statement)
        self.assertEqual(first["id"],list_requests(self.db,self.author)["items"][0]["id"])
        self.assertEqual(1,self.db.execute("SELECT count(*) AS n FROM material_events").fetchone()["n"])

    def test_dossier_projection_cannot_rewind_an_approved_revision(self):
        submitted = self.submit_dossier()
        target = (self.author.workspace, self.author.project, submitted["id"])
        approved = change_dossier(self.db, self.manager, dict(
            action="approve", key=str(uuid4()), dossier=str(submitted["id"]), version=submitted["version"],
            reason="Đã đối chiếu bản 1"))
        self.assertEqual(("approved", 2, 1), (approved["state"], approved["version"], approved["revision"]))

        with self.assertRaises(psycopg.errors.CheckViolation), self.db.transaction():
            self.db.execute("""UPDATE technical_dossiers SET state='submitted', version=1, revision=1
                WHERE (workspace_id,project_id,id)=(%s,%s,%s)""", target)
        with self.assertRaises(psycopg.errors.CheckViolation), self.db.transaction():
            self.db.execute("""UPDATE technical_dossiers SET state='submitted', version=3, revision=2
                WHERE (workspace_id,project_id,id)=(%s,%s,%s)""", target)
        with self.assertRaises(psycopg.errors.CheckViolation), self.db.transaction():
            self.db.execute("""INSERT INTO technical_revisions
                (workspace_id,project_id,dossier_id,revision,reference,scope,evidence)
                VALUES (%s,%s,%s,2,'MAU-BV02','Trục A','Bản sửa sai')""", target)

        projection = self.owner.execute("""SELECT state,version,revision FROM technical_dossiers
            WHERE (workspace_id,project_id,id)=(%s,%s,%s)""", target).fetchone()
        self.assertEqual(dict(state="approved", version=2, revision=1), projection)

    def submit_dossier(self):
        return change_dossier(self.db, self.author, dict(
            action="submit", key=str(uuid4()), title="Bản vẽ kiểm tra", category="drawing", due="2026-12-02",
            reference="MAU-BV01", scope="Trục A", evidence="Bản đầu tiên"))

    def test_dossier_progress_requires_each_event_and_its_matching_projection(self):
        submitted = self.submit_dossier()
        target = (self.author.workspace, self.author.project, submitted["id"])

        with self.assertRaises(psycopg.errors.CheckViolation), self.db.transaction():
            self.db.execute("""INSERT INTO technical_events
                (workspace_id,project_id,dossier_id,version,revision,author_id,actor_id,previous_state,
                 state,policy_version,reason,command_key,fingerprint)
                VALUES (%s,%s,%s,2,1,%s,%s,'submitted','returned',1,'Bổ sung',%s,%s)""",
                            (*target, self.author.actor, self.manager.actor, uuid4(), sha256(b"fixture").digest()))

        return_without_event = """UPDATE technical_dossiers SET state='returned', version=2, revision=1
            WHERE (workspace_id,project_id,id)=(%s,%s,%s)"""
        with self.assertRaises(psycopg.errors.ForeignKeyViolation), self.db.transaction():
            self.db.execute(return_without_event, target)
        with self.assertRaises(psycopg.errors.CheckViolation), self.db.transaction():
            self.db.execute(return_without_event, target)
            self.db.execute("""UPDATE technical_dossiers SET state='submitted', version=3, revision=2
                WHERE (workspace_id,project_id,id)=(%s,%s,%s)""", target)

        self.assertEqual([dict(version=1, state="submitted")],
                         self.owner.execute("""SELECT version,state FROM technical_events
                             WHERE (workspace_id,project_id,dossier_id)=(%s,%s,%s) ORDER BY version""", target).fetchall())
        self.assertEqual([dict(revision=1)], self.owner.execute("""SELECT revision FROM technical_revisions
            WHERE (workspace_id,project_id,dossier_id)=(%s,%s,%s) ORDER BY revision""", target).fetchall())
        self.assertEqual(dict(state="submitted", version=1, revision=1), self.owner.execute("""
            SELECT state,version,revision FROM technical_dossiers WHERE (workspace_id,project_id,id)=(%s,%s,%s)""",
                          target).fetchone())

    def test_runtime_cannot_ddl_disable_triggers_grant_or_assume_owner(self):
        target=sql.Identifier(self.fixture.schema)
        statements=[
            sql.SQL("CREATE TABLE {}.forbidden (id integer)").format(target),
            sql.SQL("CREATE SCHEMA {}").format(sql.Identifier("crm_test_forbidden_"+uuid4().hex)),
            sql.SQL("CREATE ROLE {}").format(sql.Identifier("crm_test_forbidden_role_"+uuid4().hex)),
            "ALTER TABLE material_requests ADD COLUMN forbidden integer",
            "ALTER TABLE material_revisions DISABLE TRIGGER USER",
            "ALTER TABLE material_events DISABLE TRIGGER USER",
            "DROP TABLE material_commands",
            sql.SQL("ALTER FUNCTION {}.material_lock_membership(uuid,uuid,uuid) SECURITY INVOKER").format(target),
            sql.SQL("DROP FUNCTION {}.material_lock_membership(uuid,uuid,uuid)").format(target),
            sql.SQL("SET ROLE {}").format(sql.Identifier(self.fixture.owner_role)),
            sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(self.fixture.owner_role)),
            sql.SQL("GRANT {} TO {}").format(sql.Identifier(self.fixture.owner_role),sql.Identifier(self.fixture.runtime_role)),
            "SET session_replication_role='replica'",
        ]
        for statement in statements:
            with self.subTest(statement=str(statement)):
                self.denied(statement)
        # PostgreSQL may warn rather than raise when a GRANT has no grantable privileges.
        # The effective privilege must stay absent in either case.
        try:
            with self.db.transaction():
                self.db.execute(sql.SQL("GRANT UPDATE ON project_members TO {}").format(sql.Identifier(self.fixture.runtime_role)))
                self.assertFalse(self.db.execute("""SELECT has_column_privilege(current_user,
                    'project_members','role','UPDATE') AS allowed""").fetchone()["allowed"])
        except psycopg.errors.InsufficientPrivilege:
            pass
        self.denied("UPDATE project_members SET role='manager' WHERE false")

    def test_temporary_membership_shadow_cannot_authorize_a_command(self):
        first=self.submit()
        forged=Scope(self.author.workspace,self.author.project,self.outsider_account["account"])
        self.db.execute("""CREATE TEMP TABLE project_members
            (workspace_id uuid,project_id uuid,account_id uuid,role text)""")
        self.db.execute("INSERT INTO pg_temp.project_members VALUES (%s,%s,%s,'manager')",
                        (forged.workspace,forged.project,forged.actor))
        validate_runtime(self.db,self.fixture.schema)  # TEMP ownership itself is allowed.
        self.assertEqual("manager",self.db.execute("SELECT role FROM pg_temp.project_members").fetchone()["role"])
        # Even a hostile path cannot redirect the definer helper to the forged table.
        self.db.execute(sql.SQL("SET search_path TO pg_temp,{},pg_catalog").format(sql.Identifier(self.fixture.schema)))
        with self.assertRaises(MaterialError) as caught:
            command(self.db,forged,key=uuid4(),action="approve",request=first["id"],version=1,reason="Giả quyền")
        self.assertEqual(404,caught.exception.status)
        self.assertEqual(1,self.db.execute("SELECT count(*) AS n FROM material_events").fetchone()["n"])
        self.assertEqual("submitted",self.db.execute("SELECT state FROM material_requests").fetchone()["state"])

    def test_guard_rejects_owner_admin_and_authenticated_identity_disguises(self):
        for dsn in (self.fixture.owner_dsn,self.fixture.admin_dsn):
            with self.assertRaises(RuntimeRoleError):
                with closing(connect_runtime(dsn,self.fixture.schema)):
                    pass
        for verb in ("SET ROLE","SET SESSION AUTHORIZATION"):
            with self.subTest(disguise=verb), closing(psycopg.connect(
                    self.fixture.admin_dsn,autocommit=True,connect_timeout=5,row_factory=dict_row)) as admin:
                admin.execute(sql.SQL("{} {}").format(sql.SQL(verb),sql.Identifier(self.fixture.runtime_role)))
                self.assertEqual(self.fixture.runtime_role,admin.execute("SELECT current_user AS name").fetchone()["name"])
                with self.assertRaises(RuntimeRoleError):
                    validate_runtime(admin,self.fixture.schema)

    def test_guard_rejects_privilege_drift_and_scoped_reconfiguration_repairs_grants(self):
        runtime=sql.Identifier(self.fixture.runtime_role)
        owner=sql.Identifier(self.fixture.owner_role)
        target=sql.Identifier(self.fixture.schema)
        drifts=[
            ("membership",self.fixture.admin,sql.SQL("GRANT {} TO {}").format(owner,runtime),
             sql.SQL("REVOKE {} FROM {}").format(owner,runtime)),
            ("column update",self.owner,sql.SQL("GRANT UPDATE(role) ON project_members TO {}").format(runtime),None),
            ("schema grant option",self.owner,sql.SQL("GRANT USAGE ON SCHEMA {} TO {} WITH GRANT OPTION").format(target,runtime),None),
            ("table grant option",self.owner,sql.SQL("GRANT SELECT ON material_requests TO {} WITH GRANT OPTION").format(runtime),None),
            ("trigger bypass parameter",self.fixture.admin,
             sql.SQL("GRANT SET ON PARAMETER session_replication_role TO {}").format(runtime),
             sql.SQL("REVOKE SET ON PARAMETER session_replication_role FROM {}").format(runtime)),
        ]
        for label,connection,grant,revoke in drifts:
            with self.subTest(drift=label):
                connection.execute(grant)
                try:
                    with self.assertRaises(RuntimeRoleError):
                        validate_runtime(self.db,self.fixture.schema)
                    with self.assertRaises(RuntimeRoleError):
                        with closing(connect_runtime(self.fixture.runtime_dsn,self.fixture.schema)):
                            pass
                finally:
                    if revoke is not None:
                        connection.execute(revoke)
                    self.fixture.configure()
                validate_runtime(self.db,self.fixture.schema)

    def test_guard_rejects_accessible_external_definer_function(self):
        extra=sql.Identifier("crm_test_external_"+uuid4().hex)
        self.owner.execute(sql.SQL("CREATE SCHEMA {}").format(extra))
        try:
            self.owner.execute(sql.SQL("""CREATE FUNCTION {}.unsafe_helper() RETURNS integer
                LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS 'SELECT 1'""").format(extra))
            self.owner.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(extra,sql.Identifier(self.fixture.runtime_role)))
            with self.assertRaises(RuntimeRoleError):
                validate_runtime(self.db,self.fixture.schema)
            with self.assertRaises(RuntimeRoleError):
                with closing(connect_runtime(self.fixture.runtime_dsn,self.fixture.schema)):
                    pass
        finally:
            self.owner.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(extra))
        validate_runtime(self.db,self.fixture.schema)

    def await_blocked(self,waiter,blocker):
        # Observe a database lock, not a timing guess. Connections are already authenticated.
        deadline=monotonic()+0.75
        while monotonic()<deadline:
            blocked=self.owner.execute("SELECT pg_blocking_pids(%s) AS pids",(waiter,)).fetchone()["pids"]
            if blocker in blocked:
                return
            sleep(0.01)
        self.fail("Expected PostgreSQL row-lock ordering was not observed before the bounded deadline")

    def test_membership_lock_orders_commands_and_revocation_in_both_directions(self):
        for command_first in (True,False):
            with self.subTest(command_first=command_first):
                self.owner.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'manager')
                    ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='manager'""",
                                   (self.manager.workspace,self.manager.project,self.manager.actor))
                first=self.submit()
                key=uuid4()
                with closing(self.fixture.runtime()) as writer, closing(self.fixture.migration()) as controller, \
                        closing(self.fixture.migration()) as revoker, ThreadPoolExecutor(max_workers=2) as pool:
                    writer_pid=writer.info.backend_pid
                    controller_pid=controller.info.backend_pid
                    revoker_pid=revoker.info.backend_pid

                    def decide():
                        try:
                            return command(writer,self.manager,key=key,action="approve",request=first["id"],
                                           version=1,reason="Quyết định có khóa quyền")
                        except MaterialError as error:
                            return error.status

                    def revoke():
                        with revoker.transaction():
                            return revoker.execute("DELETE FROM project_members WHERE workspace_id=%s AND project_id=%s AND account_id=%s",
                                                   (self.manager.workspace,self.manager.project,self.manager.actor)).rowcount

                    with controller.transaction():
                        if command_first:
                            # Command takes the membership SHARE lock before waiting on this aggregate.
                            controller.execute("SELECT id FROM material_requests WHERE id=%s FOR UPDATE",(first["id"],))
                            decision=pool.submit(decide)
                            self.await_blocked(writer_pid,controller_pid)
                            revocation=pool.submit(revoke)
                            self.await_blocked(revoker_pid,writer_pid)
                        else:
                            controller.execute("DELETE FROM project_members WHERE workspace_id=%s AND project_id=%s AND account_id=%s",
                                               (self.manager.workspace,self.manager.project,self.manager.actor))
                            decision=pool.submit(decide)
                            self.await_blocked(writer_pid,controller_pid)
                    result=decision.result(timeout=5)
                    if command_first:
                        self.assertEqual("approved",result["state"])
                        self.assertEqual(1,revocation.result(timeout=5))
                    else:
                        self.assertEqual(404,result)
                saved=self.db.execute("SELECT state,version FROM material_requests WHERE id=%s",(first["id"],)).fetchone()
                self.assertEqual({"state":"approved" if command_first else "submitted","version":2 if command_first else 1},saved)
                self.assertEqual(1 if command_first else 0,self.db.execute(
                    "SELECT count(*) AS n FROM material_commands WHERE key=%s",(key,)).fetchone()["n"])
                with self.assertRaises(MaterialError) as caught:
                    command(self.db,self.manager,key=key,action="approve",request=first["id"],version=1,
                            reason="Quyết định có khóa quyền")
                self.assertEqual(404,caught.exception.status)

    @staticmethod
    def historical_task_004(owner, author, manager):
        """Seed the deployed 004 format without using current services before their upgrade."""
        task = uuid4()
        assignment = dict(key=str(uuid4()), assignee=str(author.actor), title="Trước nâng cấp",
                          scope="Tầng 1", acceptance="Đủ hồ sơ", due="2026-12-02")
        update = dict(key=str(uuid4()), task=str(task), version=1, status="done")
        commands = (
            (manager, assignment, dict(id=task, status="todo", version=1), None),
            (author, update, dict(id=task, status="done", version=2), "todo"),
        )
        project = (author.workspace, author.project)
        with owner.transaction():
            owner.execute("""INSERT INTO project_tasks
                (workspace_id,project_id,id,assignee,title,scope,acceptance,due,status,version)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'done',2)""",
                          (*project, task, author.actor, assignment["title"], assignment["scope"],
                           assignment["acceptance"], assignment["due"]))
            for scope, payload, receipt, previous in commands:
                fingerprint = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                owner.execute("""INSERT INTO task_events (workspace_id,project_id,task_id,version,
                    actor,command_key,fingerprint,previous_status,status) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                              (*project, task, receipt["version"], scope.actor, payload["key"], fingerprint,
                               previous, receipt["status"]))
        return commands

    @staticmethod
    def task_snapshot(owner):
        return (owner.execute("SELECT * FROM project_tasks ORDER BY id").fetchall(),
                owner.execute("SELECT * FROM task_events ORDER BY task_id,version").fetchall())

    def test_populated_prior_upgrades_preserve_history_and_retry_receipts(self):
        for previous_version in (1,2,3,4):
            with self.subTest(previous_version=previous_version):
                fixture=PostgresFixture(self)
                with TemporaryDirectory() as directory:
                    for path in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
                        if int(path.name[:3])<=previous_version:
                            copy(path,directory)
                    fixture.migrate(Path(directory))
                author,manager,historical=historical_material(fixture.owner)
                prior_migrations = fixture.owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
                self.assertEqual(list(range(1, previous_version + 1)),
                                 [int(row["name"][:3]) for row in prior_migrations])
                if previous_version == 4:
                    task_commands = self.historical_task_004(fixture.owner, author, manager)
                    tasks_before = self.task_snapshot(fixture.owner)
                before=historical_snapshot(fixture.owner)
                fixture.migrate()
                fixture.configure()
                runtime=fixture.runtime()
                self.assertEqual(fixture.runtime_role,runtime.info.user)
                if previous_version == 4:
                    applied = fixture.owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
                    self.assertEqual(prior_migrations, applied[:previous_version])
                    self.assertEqual("005_technical_dossiers.sql", applied[previous_version]["name"])
                    for scope, payload, receipt, _ in task_commands:
                        self.assertEqual(receipt, change_task(runtime, scope, payload))
                    dossier = change_dossier(runtime, author, dict(
                        action="submit", key=str(uuid4()), title="Sau nâng cấp", category="drawing",
                        due="2026-12-02", reference="MAU-UPGRADE", scope="Tầng 1", evidence="Bản giả lập"))
                    self.assertEqual(("submitted", 1, 1), (dossier["state"], dossier["version"], dossier["revision"]))
                    self.assertEqual(tasks_before, self.task_snapshot(fixture.owner))
                for scope,payload,receipt in historical:
                    self.assertEqual(receipt,command(runtime,scope,**payload))
                self.assertEqual("approved",list_requests(runtime,author)["items"][0]["state"])
                self.assertEqual(before,historical_snapshot(fixture.owner))
                fixture.migrate()
                fixture.configure()
                validate_runtime(runtime,fixture.schema)
                self.assertEqual(before,historical_snapshot(fixture.owner))

    def test_populated_dossier_upgrade_preserves_history_and_receipts(self):
        fixture = PostgresFixture(self)
        with TemporaryDirectory() as directory:
            for path in MIGRATIONS.glob("00[1-5]_*.sql"):
                copy(path, directory)
            fixture.migrate(Path(directory))
        author, manager, _ = historical_material(fixture.owner)
        owner = fixture.owner
        target = (author.workspace, author.project, uuid4())
        submission = dict(action="submit", key=str(uuid4()), title="Hồ sơ trước nâng cấp", category="drawing",
                          due="2026-12-02", reference="MAU-UPGRADE", scope="Tầng 1", evidence="Minh chứng gốc")
        returned = dict(action="return", key=str(uuid4()), dossier=str(target[2]), version=1, reason="Bổ sung ảnh")
        commands = ((author, submission, 1, None, "submitted"), (manager, returned, 2, "submitted", "returned"))
        with owner.transaction():
            owner.execute("""INSERT INTO technical_dossiers
                (workspace_id,project_id,id,author_id,title,category,due,state,version,revision)
                VALUES (%s,%s,%s,%s,%s,'drawing','2026-12-02','submitted',1,1)""",
                          (*target, author.actor, submission["title"]))
            owner.execute("""INSERT INTO technical_revisions
                (workspace_id,project_id,dossier_id,revision,reference,scope,evidence) VALUES (%s,%s,%s,1,%s,%s,%s)""",
                          (*target, submission["reference"], submission["scope"], submission["evidence"]))
            for scope, command_data, version, previous, state in commands:
                key = command_data["key"]
                canonical = json.dumps({name: value for name, value in command_data.items() if name != "key"},
                                       ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                if previous is not None:
                    owner.execute("""UPDATE technical_dossiers SET state=%s,version=%s
                        WHERE (workspace_id,project_id,id)=(%s,%s,%s)""", (state, version, *target))
                owner.execute("""INSERT INTO technical_events
                    (workspace_id,project_id,dossier_id,version,revision,author_id,actor_id,previous_state,state,
                     policy_version,reason,command_key,fingerprint) VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,1,%s,%s,%s)""",
                              (*target, version, author.actor, scope.actor, previous, state, command_data.get("reason"),
                               key, sha256(canonical.encode()).digest()))

        before = owner.execute("SELECT * FROM technical_events ORDER BY version").fetchall()
        migrations = owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual([1, 2, 3, 4, 5], [int(row["name"][:3]) for row in migrations])
        fixture.migrate()
        fixture.configure()
        runtime = fixture.runtime()
        self.assertEqual(fixture.runtime_role, runtime.info.user)
        self.assertEqual(migrations, owner.execute("SELECT * FROM schema_migrations ORDER BY name LIMIT 5").fetchall())
        for scope, command_data, version, _, state in commands:
            self.assertEqual(dict(id=target[2], state=state, version=version, revision=1),
                             change_dossier(runtime, scope, command_data))
        detail = dossier_detail(runtime, author, target[2])
        self.assertIsNone(detail["file"])
        self.assertEqual(1, len(detail["history"]))
        historical = detail["history"][0]
        self.assertEqual((1, "returned", "Bổ sung ảnh", "Minh chứng gốc", None),
                         tuple(historical[field] for field in ("revision", "outcome", "reason", "evidence", "file")))
        self.assertEqual(before, owner.execute("SELECT * FROM technical_events ORDER BY version").fetchall())


if __name__=="__main__":
    unittest.main()
