"""Effective PostgreSQL privilege and lock-order tests using real, separate LOGIN roles."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from foundation.material_requests import MaterialError, Scope, command, list_requests
from foundation.migrate import MIGRATIONS
from foundation.runtime_roles import RuntimeRoleError, connect_runtime, validate_runtime
from foundation.seed_browser import seed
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
        ]
        for table in ("material_revisions","material_events","material_commands"):
            statements.extend((f"DELETE FROM {table} WHERE false",f"TRUNCATE {table} CASCADE"))
        for statement in statements:
            with self.subTest(statement=statement):
                self.denied(statement)
        self.assertEqual(first["id"],list_requests(self.db,self.author)["items"][0]["id"])
        self.assertEqual(1,self.db.execute("SELECT count(*) AS n FROM material_events").fetchone()["n"])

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

    def test_populated_001_and_002_upgrades_preserve_history_and_retry_receipts(self):
        for previous_version in (1,2,3):
            with self.subTest(previous_version=previous_version):
                fixture=PostgresFixture(self)
                with TemporaryDirectory() as directory:
                    for path in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
                        if int(path.name[:3])<=previous_version:
                            copy(path,directory)
                    fixture.migrate(Path(directory))
                author,_,historical=historical_material(fixture.owner)
                before=historical_snapshot(fixture.owner)
                fixture.migrate()
                fixture.configure()
                runtime=fixture.runtime()
                self.assertEqual(fixture.runtime_role,runtime.info.user)
                for scope,payload,receipt in historical:
                    self.assertEqual(receipt,command(runtime,scope,**payload))
                self.assertEqual("approved",list_requests(runtime,author)["items"][0]["state"])
                self.assertEqual(before,historical_snapshot(fixture.owner))
                fixture.migrate()
                fixture.configure()
                validate_runtime(runtime,fixture.schema)
                self.assertEqual(before,historical_snapshot(fixture.owner))

    def test_populated_006_upgrade_applies_only_007_and_preserves_dossier_receipts(self):
        import json
        from hashlib import sha256
        from foundation import dossiers
        from postgres_fixture import historical_snapshot
        fixture=PostgresFixture(self)
        with TemporaryDirectory() as directory:
            for path in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
                if int(path.name[:3])<=6:
                    copy(path,directory)
            fixture.migrate(Path(directory))
        self.assertEqual(6,fixture.owner.execute(
            "SELECT count(*) AS n FROM schema_migrations").fetchone()["n"])
        artifact=(MIGRATIONS/"006_technical_dossiers.sql").read_bytes()
        stored=fixture.owner.execute(
            "SELECT sha256 FROM schema_migrations WHERE name=%s",
            ("006_technical_dossiers.sql",)).fetchone()
        self.assertEqual(sha256(artifact).hexdigest(),stored["sha256"])
        workspace,project,author_id,manager_id=(uuid4() for _ in range(4))
        with fixture.owner.transaction():
            fixture.owner.execute("INSERT INTO workspaces VALUES (%s)",(workspace,))
            fixture.owner.execute("INSERT INTO accounts VALUES (%s),(%s)",(author_id,manager_id))
            fixture.owner.execute("INSERT INTO projects VALUES (%s,%s)",(workspace,project))
            fixture.owner.execute(
                "INSERT INTO project_members VALUES (%s,%s,%s,'member'),(%s,%s,%s,'manager')",
                (workspace,project,author_id,workspace,project,manager_id))
        # 006 has no 007 attachment columns and no 007 grants, so populate 006 via
        # explicit 006-compatible owner SQL (not the current 007 writer or runtime).
        # Fingerprints are frozen 006 canonicals so post-007 replay is idempotent.
        # They must not be derived via the current dossiers._draft: a _draft
        # change must break stored 006 instead of staying green.
        dossier_id,submit_key,approve_key=(uuid4() for _ in range(3))
        submit=dict(action="submit",key=str(submit_key),category="drawing",due="2026-12-02",
                    title="Nâng cấp",reference="MAU-NC01",scope="Tầng 1",evidence="Trước nâng cấp")
        approve=dict(action="approve",dossier=str(dossier_id),version=1,
                     key=str(approve_key),reason="Duyệt trước nâng cấp")
        submit_canonical=json.dumps({"action":"submit","category":"drawing","due":"2026-12-02",
            "evidence":"Trước nâng cấp","reference":"MAU-NC01","scope":"Tầng 1","title":"Nâng cấp"},
            ensure_ascii=False,sort_keys=True,separators=(",",":"))
        approve_canonical=json.dumps({"action":"approve","dossier":str(dossier_id),
            "reason":"Duyệt trước nâng cấp","version":1},
            ensure_ascii=False,sort_keys=True,separators=(",",":"))
        self.assertEqual('{"action":"submit","category":"drawing","due":"2026-12-02","evidence":"Trước nâng cấp","reference":"MAU-NC01","scope":"Tầng 1","title":"Nâng cấp"}',
                         submit_canonical)
        self.assertEqual(f'{{"action":"approve","dossier":"{dossier_id}","reason":"Duyệt trước nâng cấp","version":1}}',
                         approve_canonical)
        submit_fp=sha256(submit_canonical.encode()).digest()
        approve_fp=sha256(approve_canonical.encode()).digest()
        with fixture.owner.transaction():
            fixture.owner.execute(
                """INSERT INTO technical_dossiers (workspace_id,project_id,id,author_id,title,category,due,
                    state,version,revision) VALUES (%s,%s,%s,%s,%s,%s,%s,'submitted',1,1)""",
                (workspace,project,dossier_id,author_id,"Nâng cấp","drawing","2026-12-02"))
            fixture.owner.execute(
                """INSERT INTO technical_revisions (workspace_id,project_id,dossier_id,revision,reference,
                    scope,evidence) VALUES (%s,%s,%s,1,%s,%s,%s)""",
                (workspace,project,dossier_id,"MAU-NC01","Tầng 1","Trước nâng cấp"))
            fixture.owner.execute(
                """INSERT INTO technical_events (workspace_id,project_id,dossier_id,version,revision,
                    author_id,actor_id,previous_state,state,policy_version,reason,command_key,fingerprint)
                    VALUES (%s,%s,%s,1,1,%s,%s,NULL,'submitted',1,NULL,%s,%s)""",
                (workspace,project,dossier_id,author_id,author_id,submit_key,submit_fp))
            fixture.owner.execute(
                """UPDATE technical_dossiers SET state='approved',version=2
                   WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                (workspace,project,dossier_id))
            fixture.owner.execute(
                """INSERT INTO technical_events (workspace_id,project_id,dossier_id,version,revision,
                    author_id,actor_id,previous_state,state,policy_version,reason,command_key,fingerprint)
                    VALUES (%s,%s,%s,2,1,%s,%s,'submitted','approved',1,%s,%s,%s)""",
                (workspace,project,dossier_id,author_id,manager_id,"Duyệt trước nâng cấp",approve_key,approve_fp))
        first={"id":dossier_id,"state":"submitted","version":1,"revision":1}
        approved={"id":dossier_id,"state":"approved","version":2,"revision":1}
        # 006 lacks the 007 attachment columns, so the guard must fail closed before upgrade.
        with self.assertRaises(RuntimeRoleError):
            fixture.configure()
        # Snapshot the explicit 006 history before 007; the helper compares the
        # common 006 columns so the 006 snapshot stays equal after the upgrade.
        before=historical_snapshot(fixture.owner,include_dossiers=True)
        # Only 007 remains; attachment columns and refreshed grants arrive here.
        fixture.migrate()
        self.assertEqual(["001_material_requests.sql","002_browser_sessions.sql",
                          "003_runtime_membership_lock.sql","004_project_tasks.sql",
                          "005_task_noop_receipts.sql","006_technical_dossiers.sql",
                          "007_project_files.sql","008_work_breakdown_boq.sql",
                          "009_construction_schedule.sql","010_daily_diary.sql",
                          "011_installed_quantities.sql","012_counterparties_agreements.sql",
                          "013_allowances_purchases.sql","014_deliveries_stock.sql",
                          "015_site_attendance.sql","016_certification.sql",
                          "017_claims_advances.sql","018_payables.sql",
                          "019_budget_cashflow.sql","020_successor_debit.sql", "021_claim_list_indexes.sql",
                          "022_payable_adjustment_approval.sql", "023_allowance_approval.sql"],
                         [row["name"] for row in fixture.owner.execute(
                             "SELECT name FROM schema_migrations ORDER BY name").fetchall()])
        fixture.configure()
        upgraded=fixture.runtime()
        validate_runtime(upgraded,fixture.schema)
        # History is preserved by the 007 upgrade itself, before any replay.
        self.assertEqual(before,historical_snapshot(fixture.owner,include_dossiers=True))
        author_scope,manager_scope=(Scope(workspace,project,actor)
                                    for actor in (author_id,manager_id))
        self.assertEqual(approved["id"],dossiers.detail(upgraded,manager_scope,approved["id"])["id"])
        self.assertEqual(first,dossiers.change(upgraded,author_scope,submit))
        self.assertEqual(approved,dossiers.change(upgraded,manager_scope,approve))
        self.assertEqual([1,2],[row["version"] for row in fixture.owner.execute(
            "SELECT version FROM technical_events WHERE dossier_id=%s ORDER BY version",
            (first["id"],)).fetchall()])
        # Same explicit dossier set is preserved across the 007 upgrade and replay.
        self.assertEqual(before,historical_snapshot(fixture.owner,include_dossiers=True))
        after_upgrade=historical_snapshot(fixture.owner,include_dossiers=True)
        self.assertEqual(first,dossiers.change(upgraded,author_scope,submit))
        self.assertEqual(approved,dossiers.change(upgraded,manager_scope,approve))
        self.assertEqual(after_upgrade,historical_snapshot(fixture.owner,include_dossiers=True))


if __name__=="__main__":
    unittest.main()
