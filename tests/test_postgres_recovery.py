"""Disposable CI restore into a different PostgreSQL 17 cluster and private object directory."""
from base64 import b64decode, b64encode
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
from secrets import token_bytes, token_urlsafe
from shutil import copy2, copytree
from stat import S_IMODE
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic
import unittest
from unittest.mock import patch
from uuid import uuid4
from wsgiref.util import setup_testing_defaults

import psycopg
from psycopg.conninfo import conninfo_to_dict

from foundation.browser_app import App, password_verifier
from foundation.material_requests import Scope, command
from foundation.project_files import ObjectStore
from foundation.seed_browser import seed
from foundation.tasks import change as change_task
from postgres_fixture import PostgresFixture, historical_snapshot


IDENTITY = "SELECT system_identifier::text FROM pg_catalog.pg_control_system()"
ORIGIN = "http://127.0.0.1:8765"


def disposable_endpoint(dsn):
    endpoint = conninfo_to_dict(dsn)
    if (endpoint.get("host") != "127.0.0.1" or endpoint.get("hostaddr")
            or endpoint.get("service") or endpoint.get("dbname") != "crm_test"
            or endpoint.get("user") != "crm_test" or not endpoint.get("port")):
        raise ValueError("Only the two loopback crm_test service databases are supported")
    return endpoint["port"]


def docker(container, tool, *args, **streams):
    if not re.fullmatch(r"[0-9a-f]{64}", container):
        raise ValueError("Expected the disposable GitHub Actions service container ID")
    return subprocess.run(
        ["docker", "exec", "-i", container, tool, "-U", "crm_test", "-d", "crm_test", *args],
        check=True, timeout=45, **streams,
    )


def request(app, method, path, data=None, cookie=""):
    body = json.dumps(data).encode() if data is not None else b""
    response = []
    environ = {}
    setup_testing_defaults(environ)
    environ.update(REQUEST_METHOD=method, PATH_INFO=path, HTTP_ORIGIN=ORIGIN, HTTP_HOST=app.host,
                   HTTP_COOKIE=cookie, CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/json")
    environ["wsgi.input"] = BytesIO(body)
    payload = b"".join(app(environ, lambda status, headers: response.extend([status, dict(headers)])))
    status, headers = response
    if headers["Content-Type"].split(";", 1)[0] == "application/json":
        payload = json.loads(payload)
    return int(status[:3]), payload, headers


def dossier_snapshot(db):
    return {
        "dossiers": db.execute("SELECT * FROM technical_dossiers ORDER BY id").fetchall(),
        "revisions": db.execute("SELECT * FROM technical_revisions ORDER BY dossier_id,revision").fetchall(),
        "events": db.execute("SELECT * FROM technical_events ORDER BY dossier_id,version").fetchall(),
    }


def boq_snapshot(db):
    return {
        "baselines": db.execute("SELECT * FROM boq_baselines ORDER BY workspace_id,project_id,version").fetchall(),
        "items": db.execute("SELECT * FROM boq_work_items ORDER BY workspace_id,project_id,code").fetchall(),
        "lines": db.execute("SELECT * FROM boq_lines ORDER BY workspace_id,project_id,version,position").fetchall(),
    }


def schedule_snapshot(db):
    return {
        "revisions": db.execute("SELECT * FROM schedule_revisions ORDER BY workspace_id,project_id,revision").fetchall(),
        "items": db.execute("SELECT * FROM schedule_items ORDER BY workspace_id,project_id,position").fetchall(),
        "dates": db.execute("SELECT * FROM schedule_dates ORDER BY workspace_id,project_id,revision,item_id").fetchall(),
        "dependencies": db.execute(
            "SELECT * FROM schedule_dependencies ORDER BY workspace_id,project_id,item_id,position").fetchall(),
    }


def diary_snapshot(db):
    return {
        "days": db.execute("SELECT * FROM diary_days ORDER BY workspace_id,project_id,diary_date").fetchall(),
        "revisions": db.execute(
            "SELECT * FROM diary_revisions ORDER BY workspace_id,project_id,diary_date,revision").fetchall(),
        "labor": db.execute(
            "SELECT * FROM diary_labor ORDER BY workspace_id,project_id,diary_date,revision,position").fetchall(),
        "materials": db.execute(
            "SELECT * FROM diary_materials ORDER BY workspace_id,project_id,diary_date,revision,position").fetchall(),
        "events": db.execute(
            "SELECT * FROM diary_events ORDER BY workspace_id,project_id,diary_date,version").fetchall(),
    }


def diary_payload(item_id, day, *, key=None, crew="Tổ móng khôi phục", work_done="Đổ bê tông khôi phục"):
    return {
        "action": "save", "key": str(key or uuid4()), "diary_date": day, "base_revision": 0,
        "schedule_item_id": str(item_id), "crew": crew, "work_done": work_done,
        "weather": "sunny", "temperature_c": 30, "conditions_note": "Điều kiện khôi phục",
        "labor": [dict(trade="Thợ chính", workers=4, hours="8")],
        "materials": [dict(name="Bê tông tươi", unit="m3", quantity="20.000")],
    }


def schedule_revision(base_revision, task, milestone, day):
    return dict(key=str(uuid4()), base_revision=base_revision, items=[
        dict(id=task, start_on="2026-12-01", finish_on=day),
        dict(id=milestone, start_on=day, finish_on=day),
    ])


def boq_payload(version, quantity):
    return {
        "key": str(uuid4()),
        "base_version": version,
        "rows": [
            dict(code="A", parent_code="", name="Kết cấu", unit="", quantity="", rate_vnd=""),
            dict(code="A.01", parent_code="A", name="Bê tông", unit="m3", quantity=quantity,
                 rate_vnd="999999999999999"),
        ],
    }


def attachment(filename, media_type, contents):
    return dict(filename=filename, media_type=media_type, content=b64encode(contents).decode("ascii"))


def reconcile_access(db, changes):
    for scope in changes["removed_memberships"]:
        db.execute("""DELETE FROM project_members WHERE workspace_id=%s AND project_id=%s
            AND account_id=%s""", scope)
    for account in changes["disabled_accounts"]:
        db.execute("UPDATE sandbox_credentials SET enabled=false WHERE account_id=%s", (account,))


class RecoveryTests(unittest.TestCase):
    def fixture_for(self, dsn):
        with patch.dict(os.environ, CRM_TEST_ADMIN_DSN=dsn):
            return PostgresFixture(self, create_schema=False)

    def login(self, app, user):
        status, _, headers = request(app, "POST", "/api/session", {
            "login": user["login"], "password": user["password"],
        })
        self.assertEqual(200, status)
        return headers["Set-Cookie"].split(";", 1)[0]

    def dossier_write(self, app, path, cookie, payload):
        status, receipt, _ = request(app, "POST", path, payload, cookie=cookie)
        self.assertEqual(201 if payload["action"] == "submit" else 200, status, receipt)
        return receipt

    def boq_write(self, app, path, cookie, payload):
        status, receipt, _ = request(app, "POST", path, payload, cookie=cookie)
        self.assertEqual(201, status, receipt)
        return receipt

    def boq_detail(self, app, path, cookie, receipt, quantity, amount):
        status, detail, _ = request(app, "GET", f"{path}/{receipt['version']}", cookie=cookie)
        self.assertEqual(200, status, detail)
        self.assertEqual(receipt, detail["baseline"])
        group, leaf = detail["items"]
        self.assertEqual((1, "A", None, "Kết cấu", None, None, None, None), tuple(
            group[key] for key in ("position", "code", "parent_code", "name", "unit", "quantity", "rate_vnd",
                                  "amount_vnd")))
        self.assertEqual(("A.01", "A", "Bê tông", "m3", quantity, "999999999999999", amount),
                         tuple(leaf[key] for key in ("code", "parent_code", "name", "unit", "quantity",
                                                     "rate_vnd", "amount_vnd")))
        self.assertEqual(amount, receipt["total_vnd"])
        return detail

    def check_restored_boq(self, app, path, cookie, manager_cookie, revoked_cookie, other_paths,
                           commands, details, late):
        status, collection, _ = request(app, "GET", path, cookie=cookie)
        self.assertEqual(200, status, collection)
        self.assertEqual(2, collection["current_version"])
        self.assertEqual(len(commands), len(collection["items"]))
        self.assertEqual({receipt["version"]: receipt for _, receipt in commands},
                         {receipt["version"]: receipt for receipt in collection["items"]})
        for (payload, receipt), detail in zip(commands, details, strict=True):
            revision_path = f"{path}/{receipt['version']}"
            receipt_path = f"{path}/imports/{payload['key']}"
            self.assertEqual((200, detail), request(app, "GET", revision_path, cookie=cookie)[:2])
            self.assertEqual((200, receipt), request(app, "GET", receipt_path, cookie=manager_cookie)[:2])
            self.assertEqual(receipt, self.boq_write(app, path, manager_cookie, payload))
            self.assertEqual(403, request(app, "GET", receipt_path, cookie=cookie)[0])
            self.assertEqual(403, request(app, "POST", path, payload, cookie=cookie)[0])
            for url in (path, revision_path, receipt_path):
                self.assertEqual(404, request(app, "GET", url, cookie=revoked_cookie)[0], url)
            self.assertEqual(404, request(app, "POST", path, payload, cookie=revoked_cookie)[0])
        for other_path in other_paths:
            status, other_collection, _ = request(app, "GET", other_path, cookie=cookie)
            self.assertEqual(200, status, other_collection)
            self.assertEqual([], other_collection["items"])
            self.assertEqual(404, request(app, "GET", f"{other_path}/1", cookie=cookie)[0], other_path)
            self.assertEqual(404, request(app, "GET", other_path, cookie=manager_cookie)[0], other_path)
            self.assertEqual(404, request(app, "GET", f"{other_path}/1", cookie=manager_cookie)[0], other_path)
            self.assertEqual(404, request(app, "POST", other_path, commands[0][0], cookie=manager_cookie)[0],
                             other_path)
        self.assertEqual(404, request(app, "GET", f"{path}/3", cookie=cookie)[0])
        self.assertEqual(404, request(app, "GET", f"{path}/imports/{late['key']}", cookie=manager_cookie)[0])

    def check_restored_schedule(self, app, path, cookie, manager_cookie, revoked_cookie, other_paths,
                                commands, details, late):
        self.assertEqual((200, details[-1]), request(app, "GET", path, cookie=cookie)[:2])
        for (payload, receipt), detail in zip(commands, details, strict=True):
            revision = f"{path}/{receipt['revision']}"
            command_path = f"{path}/commands/{payload['key']}"
            self.assertEqual((200, detail), request(app, "GET", revision, cookie=cookie)[:2])
            self.assertEqual((200, receipt), request(app, "GET", command_path, cookie=manager_cookie)[:2])
            self.assertEqual((201, receipt), request(app, "POST", path, payload, cookie=manager_cookie)[:2])
            self.assertEqual(403, request(app, "GET", command_path, cookie=cookie)[0])
            self.assertEqual(403, request(app, "POST", path, payload, cookie=cookie)[0])
            for endpoint in (path, revision, command_path):
                self.assertEqual(404, request(app, "GET", endpoint, cookie=revoked_cookie)[0], endpoint)
            self.assertEqual(404, request(app, "POST", path, payload, cookie=revoked_cookie)[0])
        for other in other_paths:
            status, empty, _ = request(app, "GET", other, cookie=cookie)
            self.assertEqual(200, status, empty)
            self.assertEqual((0, 0, []), (empty["current_revision"], empty["current_boq_version"], empty["items"]))
            self.assertEqual(404, request(app, "GET", f"{other}/1", cookie=cookie)[0])
            self.assertEqual(404, request(app, "GET", other, cookie=manager_cookie)[0])
        self.assertEqual(404, request(app, "GET", f"{path}/3", cookie=cookie)[0])
        self.assertEqual(404, request(app, "GET", f"{path}/commands/{late['key']}", cookie=manager_cookie)[0])

    def check_download(self, app, path, cookie, expected, media_type):
        status, contents, headers = request(app, "GET", path, cookie=cookie)
        self.assertEqual((200, expected), (status, contents))
        self.assertEqual(media_type, headers["Content-Type"].split(";", 1)[0])
        self.assertEqual("no-store", headers["Cache-Control"])
        self.assertEqual("nosniff", headers["X-Content-Type-Options"])
        self.assertEqual(str(len(expected)), headers["Content-Length"])
        self.assertTrue(headers["Content-Disposition"].startswith("attachment;"))

    def test_restore_exact_business_history_without_reactivating_old_access(self):
        source_dsn = os.environ["CRM_RECOVERY_SOURCE_DSN"]
        target_dsn = os.environ["CRM_RECOVERY_TARGET_DSN"]
        source_container = os.environ["CRM_RECOVERY_SOURCE_CONTAINER"]
        target_container = os.environ["CRM_RECOVERY_TARGET_CONTAINER"]
        self.assertNotEqual(disposable_endpoint(source_dsn), disposable_endpoint(target_dsn))
        self.assertNotEqual(source_container, target_container)

        # Validate both TCP connections against the container-side Unix-socket connections
        # before creating fixtures or streaming an archive between them.
        cluster_ids = []
        for dsn, container in ((source_dsn, source_container), (target_dsn, target_container)):
            with psycopg.connect(dsn, connect_timeout=5) as db:
                self.assertEqual(17, db.info.server_version // 10000)
                cluster_id = db.execute(IDENTITY).fetchone()[0]
            observed = docker(container, "psql", "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1",
                              "-c", IDENTITY, capture_output=True, text=True).stdout.strip()
            self.assertEqual(cluster_id, observed)
            cluster_ids.append(cluster_id)
        self.assertNotEqual(*cluster_ids)

        source = self.fixture_for(source_dsn)
        target = self.fixture_for(target_dsn)
        target.schema = source.schema  # Preserve qualified schema references in migration 003.
        target.owner = target.migration()
        self.assertIsNone(target.owner.execute(
            "SELECT to_regnamespace(%s) AS oid", (target.schema,)).fetchone()["oid"])
        author, manager, outside = seed(source.owner, source.schema)
        source.configure()
        sdb = source.runtime()
        a, m = [Scope(row["workspace"], row["project"], row["account"]) for row in (author, manager)]
        other_project = uuid4()
        reviewer = dict(account=uuid4(), workspace=a.workspace, project=a.project,
                        login="revoked-reviewer", password=token_urlsafe(18))
        salt = token_bytes(16)
        with source.owner.transaction():
            source.owner.execute("INSERT INTO projects VALUES (%s,%s,%s)",
                                 (a.workspace, other_project, "Công trường cùng nhóm · Mẫu"))
            source.owner.execute("""INSERT INTO project_members
                VALUES (%s,%s,%s,'member'), (%s,%s,%s,'member')""",
                                 (a.workspace, other_project, a.actor,
                                  outside["workspace"], outside["project"], a.actor))
            source.owner.execute("INSERT INTO accounts (id) VALUES (%s)", (reviewer["account"],))
            source.owner.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                                 (a.workspace, a.project, reviewer["account"]))
            source.owner.execute("""INSERT INTO sandbox_credentials
                (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
                                 (reviewer["account"], reviewer["login"], "Người duyệt mẫu", salt,
                                  password_verifier(reviewer["password"], salt)))
        work = Path(self.enterContext(TemporaryDirectory(prefix="crm-recovery-")))
        source_objects, archived_objects, target_objects = (work / name for name in ("source", "archive", "target"))
        source_objects.mkdir(mode=0o700)
        self.assertFalse(target_objects.exists())
        s_app = App(source.runtime_dsn, source.schema, ORIGIN, token_bytes(32),
                    object_store=ObjectStore(source_objects))
        source_cookies = {user["account"]: self.login(s_app, user) for user in (author, manager, outside, reviewer)}
        prior_cookie = source_cookies[a.actor]
        reviewer_cookie = source_cookies[reviewer["account"]]
        manager_cookie = source_cookies[m.actor]
        dossier_collection = f"/api/workspaces/{a.workspace}/projects/{a.project}/dossiers"
        boq_path = f"/api/workspaces/{a.workspace}/projects/{a.project}/boq"
        other_boq_paths = (f"/api/workspaces/{a.workspace}/projects/{other_project}/boq",
                           f"/api/workspaces/{outside['workspace']}/projects/{outside['project']}/boq")
        schedule_path = boq_path.removesuffix("/boq") + "/schedule"
        other_schedule_paths = tuple(path.removesuffix("/boq") + "/schedule" for path in other_boq_paths)
        change_set = (
            (a, {"action": "submit", "title": "Ống thử", "justification": "Hồ sơ giả lập",
                 "estimate": 415_670_181}),
            (m, {"action": "return", "reason": "Bổ sung thông số"}),
            (a, {"action": "resubmit", "title": "Ống thử đã sửa", "justification": "Đủ thông số",
                 "estimate": 415_670_183}),
            (m, {"action": "approve", "reason": "Đã đối chiếu"}),
        )
        commands = []
        for scope, draft in change_set:
            payload = dict(draft, key=uuid4())
            if commands:
                last = commands[-1][2]
                payload.update(request=last["id"], version=last["version"])
            commands.append((scope, payload, command(sdb, scope, **payload)))
        last = commands[-1][2]
        self.assertEqual((4, 2, "approved"), (last["version"], last["revision"], last["state"]))
        assignment = dict(key=str(uuid4()), assignee=str(a.actor), title="Khôi phục giao việc",
                          scope="Kiểm tra", acceptance="Có kết quả", due="2026-12-02")
        assigned = change_task(sdb,m,assignment)
        update = dict(key=str(uuid4()), task=str(assigned["id"]), version=1, status="doing")
        updated = change_task(sdb,a,update)
        dossier_commands = []
        submission = dict(title="Bản vẽ khôi phục",category="drawing",due="2026-12-02",
                          reference="MAU-DR01",scope="Trục A",evidence="Bản vẽ số 1")
        # One independently identifiable object on each revision, including a synthetic 1x1 PNG.
        files = {
            1: ("ban-ve.txt", "text/plain", "Bản vẽ khôi phục · bản 1\n".encode("utf-8")),
            2: ("anh-ban-ve.png", "image/png", b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgaFjxHwAD1AIoHUNoUQAAAABJRU5ErkJggg==")),
        }
        for actor,action,data in (
            (a,"submit",dict(submission, file=attachment(*files[1]))),
            (m,"return",{"reason":"Bổ sung kích thước"}),
            (a,"resubmit",dict(reference="MAU-DR02", scope="Trục A sửa đổi", evidence="Bản vẽ số 2",
                               file=attachment(*files[2]))),
            (m,"approve",{"reason":"Đã kiểm tra bản 2"}),
        ):
            payload = dict(data,action=action,key=str(uuid4()))
            if dossier_commands:
                receipt = dossier_commands[-1][2]
                payload.update(dossier=receipt["id"],version=receipt["version"])
            receipt = self.dossier_write(s_app, dossier_collection, source_cookies[actor.actor], payload)
            dossier_commands.append((actor,payload,receipt))
        final_dossier = dossier_commands[-1][2]
        self.assertEqual(("approved",2,4), (final_dossier["state"],final_dossier["revision"],final_dossier["version"]))
        dossier_path = f"{dossier_collection}/{final_dossier['id']}"
        file_metadata = {}
        for revision, (filename, media_type, contents) in files.items():
            path = f"{dossier_path}/revisions/{revision}/files"
            status, listing, _ = request(s_app, "GET", path, cookie=prior_cookie)
            self.assertEqual(200, status)
            item, = listing["items"]
            file_metadata[revision] = item
            self.assertEqual(dict(id=item["id"], filename=filename, media_type=media_type,
                                  size=len(contents), sha256=sha256(contents).hexdigest()), item)
            self.check_download(s_app, f"{path}/{item['id']}", reviewer_cookie, contents, media_type)
        self.assertNotEqual(file_metadata[1]["id"], file_metadata[2]["id"])
        current_files = f"{dossier_path}/revisions/2/files"
        file_path = f"{current_files}/{file_metadata[2]['id']}"
        self.assertEqual(404, request(s_app, "GET", file_path, cookie=source_cookies[outside["account"]])[0])
        dossiers_before = dossier_snapshot(source.owner)
        self.assertEqual((1,2,4), tuple(len(rows) for rows in dossiers_before.values()))
        boq_commands, boq_details = [], []
        for version, (quantity, amount) in enumerate((
            ("100.125", "100124999999999900"),
            ("101.005", "101004999999999899"),
        ), 1):
            payload = boq_payload(version - 1, quantity)
            receipt = self.boq_write(s_app, boq_path, manager_cookie, payload)
            self.assertEqual((version, 2, str(m.actor)),
                             (receipt["version"], receipt["row_count"], receipt["actor_id"]))
            boq_commands.append((payload, receipt))
            boq_details.append(self.boq_detail(s_app, boq_path, reviewer_cookie, receipt, quantity, amount))
        self.assertEqual(1, boq_commands[1][1]["previous_version"])
        self.assertIsNone(boq_commands[0][1]["previous_version"])
        stable_ids = [item["id"] for item in boq_details[0]["items"]]
        self.assertEqual(2, len(set(stable_ids)))
        self.assertEqual(stable_ids, [item["id"] for item in boq_details[1]["items"]])
        self.assertEqual(404, request(s_app, "GET", f"{boq_path}/2",
                                      cookie=source_cookies[outside["account"]])[0])
        boq_before = boq_snapshot(source.owner)
        self.assertEqual((2, 2, 4), tuple(len(rows) for rows in boq_before.values()))

        task, milestone = str(uuid4()), str(uuid4())
        initial = dict(key=str(uuid4()), base_revision=0, boq_version=1, items=[
            dict(id=task, title="Đổ bê tông · Khôi phục", kind="task", boq_item_id=stable_ids[1],
                 predecessor_ids=[], start_on="2026-12-01", finish_on="2026-12-03"),
            dict(id=milestone, title="Nghiệm thu · Khôi phục", kind="milestone", boq_item_id=None,
                 predecessor_ids=[task], start_on="2026-12-03", finish_on="2026-12-03"),
        ])
        revised = schedule_revision(1, task, milestone, "2026-12-06")
        schedule_commands, schedule_details = [], []
        for number, payload in enumerate((initial, revised), 1):
            status, receipt, _ = request(s_app, "POST", schedule_path, payload, cookie=manager_cookie)
            self.assertEqual(201, status, receipt)
            self.assertEqual((number, 1, str(m.actor)),
                             tuple(receipt[field] for field in ("revision", "boq_version", "actor_id")))
            schedule_commands.append((payload, receipt))
        for number, finish, change in ((1, "2026-12-03", 0), (2, "2026-12-06", 3)):
            status, detail, _ = request(s_app, "GET", f"{schedule_path}/{number}", cookie=prior_cookie)
            self.assertEqual(200, status, detail)
            self.assertEqual((2, 2, number, 1), tuple(detail[field] for field in (
                "current_revision", "current_boq_version", "revision", "boq_version")))
            rows = {row["id"]: row for row in detail["items"]}
            self.assertEqual({
                task: initial["items"][0] | dict(
                    boq_code="A.01", finish_on=finish, baseline_start_on="2026-12-01",
                    baseline_finish_on="2026-12-03", start_delta_days=0, finish_delta_days=change),
                milestone: initial["items"][1] | dict(
                    boq_code=None, start_on=finish, finish_on=finish, baseline_start_on="2026-12-03",
                    baseline_finish_on="2026-12-03", start_delta_days=change, finish_delta_days=change),
            }, rows)
            schedule_details.append(detail)
        schedule_before = schedule_snapshot(source.owner)
        self.assertEqual((2, 2, 4, 1), tuple(len(rows) for rows in schedule_before.values()))

        diary_path = schedule_path.removesuffix("/schedule") + "/diary"
        diary_draft = diary_payload(task, "2026-12-02")
        status, diary_saved = request(s_app, "POST", diary_path, diary_draft, cookie=prior_cookie)
        self.assertEqual(201, status, diary_saved)
        self.assertEqual((1, 1, "draft"), (diary_saved["version"], diary_saved["revision"],
                                           diary_saved["state"]))
        status, diary_submitted = request(s_app, "POST", diary_path, {
            "action": "submit", "key": str(uuid4()), "diary_date": "2026-12-02", "revision": 1,
        }, cookie=prior_cookie)
        self.assertEqual((200, "submitted"), (status, diary_submitted["state"]))
        status, diary_approved = request(s_app, "POST", diary_path, {
            "action": "approve", "key": str(uuid4()), "diary_date": "2026-12-02", "revision": 1,
            "note": "Duyệt trước bản sao",
        }, cookie=manager_cookie)
        self.assertEqual((200, "approved"), (status, diary_approved["state"]))
        status, diary_detail = request(s_app, "GET", diary_path + "/2026-12-02", cookie=prior_cookie)
        self.assertEqual((200, "approved", 1, "A.01", "20.000"),
                         (status, diary_detail["state"], diary_detail["revision"],
                          diary_detail["revision_detail"]["boq_code"],
                          diary_detail["materials"][0]["quantity"]))
        diary_before = diary_snapshot(source.owner)
        self.assertEqual((1, 1, 1, 1, 3), tuple(len(rows) for rows in diary_before.values()))
        self.assertEqual(404, request(s_app, "GET", diary_path + "/2026-12-02",
                                      cookie=source_cookies[outside["account"]])[0])

        before = historical_snapshot(source.owner)
        migration_records = source.owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(9, len(migration_records))
        self.assertEqual([415_670_181, 415_670_183],
                         [row["estimate_vnd"] for row in before["material_revisions"]])
        self.assertEqual(200, request(s_app, "GET", "/api/session", cookie=prior_cookie)[0])

        changes = dict(removed_memberships=[[str(user[key]) for key in ("workspace", "project", "account")]
                                            for user in (outside, reviewer)],
                       disabled_accounts=[str(outside["account"])])
        revocation_record = work / "post-backup-access.json"
        with TemporaryFile() as archive:
            # Test writes are quiescent during both copies, so the archive and objects share a fixture point.
            started = monotonic()
            docker(source_container, "pg_dump", "--format=custom", "--strict-names",
                   "--schema=" + source.schema, stdout=archive)
            dump_seconds = monotonic() - started
            self.assertGreater(archive.tell(), 0)
            copytree(source_objects, archived_objects)
            # These committed changes are intentionally later than the logical backup.
            late = command(sdb, a, key=uuid4(), action="submit", title="Sau bản sao",
                           justification="Không có trong điểm khôi phục", estimate=97)
            late_boq = boq_payload(2, "3.125")
            late_boq["rows"][1]["code"] = "A.02"
            late_boq_receipt = self.boq_write(s_app, boq_path, manager_cookie, late_boq)
            self.assertEqual(3, late_boq_receipt["version"])
            self.assertEqual((200, late_boq_receipt), request(
                s_app, "GET", f"{boq_path}/imports/{late_boq['key']}", cookie=manager_cookie)[:2])
            self.assertEqual((3, 3, 6), tuple(len(rows) for rows in boq_snapshot(source.owner).values()))
            late_schedule = schedule_revision(2, task, milestone, "2026-12-09")
            status, late_schedule_receipt, _ = request(
                s_app, "POST", schedule_path, late_schedule, cookie=manager_cookie)
            self.assertEqual(201, status, late_schedule_receipt)
            self.assertEqual(3, late_schedule_receipt["revision"])
            self.assertEqual((200, late_schedule_receipt), request(
                s_app, "GET", f"{schedule_path}/commands/{late_schedule['key']}", cookie=manager_cookie)[:2])
            self.assertEqual((3, 2, 6, 1), tuple(len(rows) for rows in schedule_snapshot(source.owner).values()))
            late_diary = diary_payload(task, "2026-12-03", crew="Ghi sau bản sao")
            status, late_diary_receipt = request(s_app, "POST", diary_path, late_diary, cookie=prior_cookie)
            self.assertEqual(201, status, late_diary_receipt)
            late_dossier = self.dossier_write(s_app, dossier_collection, prior_cookie, dict(
                submission, action="submit", key=str(uuid4()), title="Bản vẽ sau bản sao", reference="MAU-LATE",
                file=attachment("sau-ban-sao.txt", "text/plain", b"After the backup\n")))
            late_path = f"{dossier_collection}/{late_dossier['id']}/revisions/1/files"
            status, listing, _ = request(s_app, "GET", late_path, cookie=prior_cookie)
            self.assertEqual(200, status)
            late_file, = listing["items"]
            self.assertTrue((source_objects / f"{late_file['id']}.blob").is_file())
            # The fixture supplies known changes in a record separate from either database and the backup.
            revocation_record.write_text(json.dumps(changes), encoding="utf-8")
            with source.owner.transaction():
                reconcile_access(source.owner, changes)
            self.assertEqual(200, request(s_app, "GET", "/api/session", cookie=reviewer_cookie)[0])
            self.assertEqual(404, request(s_app, "GET", file_path, cookie=reviewer_cookie)[0])
            archive.seek(0)
            started = monotonic()
            docker(target_container, "pg_restore", "--single-transaction", "--exit-on-error",
                   "--no-owner", "--no-acl", "--role=" + target.owner_role, stdin=archive)
            restore_seconds = monotonic() - started

        copytree(archived_objects, target_objects)
        self.assertEqual(0o700, S_IMODE(target_objects.stat().st_mode))
        objects = {revision: target_objects / f"{item['id']}.blob" for revision, item in file_metadata.items()}
        self.assertEqual(set(objects.values()), set(target_objects.iterdir()))
        for revision, obj in objects.items():
            self.assertEqual(0o600, S_IMODE(obj.stat().st_mode))
            self.assertEqual(file_metadata[revision]["sha256"], sha256(obj.read_bytes()).hexdigest())
        # The destination stays sealed to app traffic until fresh grants, cookie invalidation
        # and reconciliation of externally known access changes finish in one transaction.
        self.assertEqual(4, target.owner.execute("SELECT count(*) AS n FROM sandbox_sessions").fetchone()["n"])
        reviewer_grant = """SELECT role FROM project_members WHERE workspace_id=%s AND project_id=%s
            AND account_id=%s"""
        reviewer_scope = (a.workspace, a.project, reviewer["account"])
        self.assertEqual("manager", target.owner.execute(reviewer_grant, reviewer_scope).fetchone()["role"])
        with target.owner.transaction():
            target.configure()
            target.owner.execute("DELETE FROM sandbox_sessions")
            reconcile_access(target.owner, json.loads(revocation_record.read_text(encoding="utf-8")))

        self.assertEqual(before, historical_snapshot(target.owner))
        self.assertEqual(migration_records, target.owner.execute(
            "SELECT * FROM schema_migrations ORDER BY name").fetchall())
        self.assertIsNone(target.owner.execute("SELECT id FROM material_requests WHERE id=%s",
                                               (late["id"],)).fetchone())
        self.assertIsNone(target.owner.execute("SELECT id FROM technical_dossiers WHERE id=%s",
                                               (late_dossier["id"],)).fetchone())
        self.assertEqual(0, target.owner.execute("SELECT count(*) AS n FROM sandbox_sessions").fetchone()["n"])
        self.assertEqual(0, target.owner.execute(
            "SELECT count(*) AS n FROM project_members WHERE account_id=%s", (outside["account"],)).fetchone()["n"])
        self.assertIsNone(target.owner.execute(reviewer_grant, reviewer_scope).fetchone())
        self.assertEqual(dossiers_before, dossier_snapshot(target.owner))
        self.assertEqual(boq_before, boq_snapshot(target.owner))
        self.assertEqual(schedule_before, schedule_snapshot(target.owner))
        self.assertEqual(diary_before, diary_snapshot(target.owner))
        self.assertIsNone(target.owner.execute(
            "SELECT diary_date FROM diary_days WHERE diary_date='2026-12-03'").fetchone())

        t_app = App(target.runtime_dsn, target.schema, ORIGIN, token_bytes(32),
                    object_store=ObjectStore(target_objects))
        self.assertEqual(401, request(t_app, "GET", "/api/session", cookie=prior_cookie)[0])
        self.assertEqual(401, request(t_app, "GET", file_path, cookie=reviewer_cookie)[0])
        self.assertEqual(401, request(t_app, "GET", boq_path, cookie=prior_cookie)[0])
        self.assertEqual(401, request(t_app, "GET", schedule_path, cookie=prior_cookie)[0])
        self.assertEqual(401, request(t_app, "GET", diary_path, cookie=prior_cookie)[0])
        self.assertEqual(401, request(t_app, "GET", diary_path + "/2026-12-02", cookie=prior_cookie)[0])
        self.assertEqual(401, request(t_app, "POST", "/api/session", {
            "login": outside["login"], "password": outside["password"],
        })[0])
        target_cookies = {user["account"]: self.login(t_app, user) for user in (author, manager, reviewer)}
        cookie = target_cookies[a.actor]
        self.assertEqual(200, request(t_app, "GET", "/api/session", cookie=cookie)[0])
        revoked_cookie = target_cookies[reviewer["account"]]
        self.assertEqual(404, request(t_app, "GET", file_path, cookie=revoked_cookie)[0])
        self.assertEqual(404, request(t_app, "GET", current_files, cookie=revoked_cookie)[0])
        self.check_restored_boq(t_app, boq_path, cookie, target_cookies[m.actor], revoked_cookie,
                                other_boq_paths, boq_commands, boq_details, late_boq)
        self.check_restored_schedule(t_app, schedule_path, cookie, target_cookies[m.actor], revoked_cookie,
                                     other_schedule_paths, schedule_commands, schedule_details, late_schedule)
        self.assertEqual((200, diary_detail), request(
            t_app, "GET", diary_path + "/2026-12-02", cookie=cookie)[:2])
        self.assertEqual(404, request(t_app, "GET", diary_path + "/2026-12-02", cookie=revoked_cookie)[0])
        self.assertEqual(404, request(t_app, "GET", diary_path + "/2026-12-03", cookie=cookie)[0])
        self.assertEqual((404,), request(t_app, "GET", diary_path + "/commands/" + diary_draft["key"],
                                         cookie=manager_cookie)[:1])
        self.assertEqual((201, diary_saved), request(
            t_app, "POST", diary_path, diary_draft, cookie=cookie)[:2])
        self.assertEqual(404, request(t_app, "POST", diary_path, diary_draft, cookie=revoked_cookie)[0])

        tdb = target.runtime()
        for actor,payload,receipt in dossier_commands:
            self.assertEqual(receipt, self.dossier_write(t_app, dossier_collection,
                                                        target_cookies[actor.actor], payload))
        self.assertEqual(set(objects.values()), set(target_objects.iterdir()))
        for statement in ("UPDATE technical_dossiers SET policy_version=policy_version",
                          "UPDATE technical_revisions SET evidence=evidence", "DELETE FROM technical_events",
                          "UPDATE boq_baselines SET total_vnd=total_vnd", "UPDATE boq_lines SET name=name",
                          "DELETE FROM boq_work_items",                          "UPDATE schedule_revisions SET created_at=created_at",
                          "UPDATE schedule_items SET title=title", "UPDATE schedule_dates SET finish_on=finish_on",
                          "DELETE FROM schedule_dependencies",
                          "UPDATE diary_revisions SET crew=crew", "UPDATE diary_labor SET trade=trade",
                          "UPDATE diary_materials SET name=name", "UPDATE diary_events SET reason=reason",
                          "DELETE FROM diary_revisions", "DELETE FROM diary_labor",
                          "DELETE FROM diary_materials", "DELETE FROM diary_events",
                          "DELETE FROM diary_days"):
            for db, error in ((tdb, psycopg.errors.InsufficientPrivilege),
                              (target.owner, psycopg.errors.CheckViolation)):
                with self.subTest(statement=statement, role=db.info.user):
                    with self.assertRaises(error), db.transaction():
                        db.execute(statement)
                        self.fail("Restored history allowed a rewrite")
        self.assertEqual(dossiers_before,dossier_snapshot(target.owner))
        self.assertEqual(boq_before, boq_snapshot(target.owner))
        self.assertEqual(schedule_before, schedule_snapshot(target.owner))
        self.assertEqual(diary_before, diary_snapshot(target.owner))
        self.assertEqual(assigned,change_task(tdb,m,assignment))
        self.assertEqual(updated,change_task(tdb,a,update))
        self.assertEqual(2,target.owner.execute("SELECT count(*) AS n FROM task_events").fetchone()["n"])
        self.assertEqual({"status":"doing","version":2},target.owner.execute(
            "SELECT status,version FROM project_tasks WHERE id=%s",(assigned["id"],)).fetchone())
        self.assertEqual(target.runtime_role, tdb.execute("SELECT current_user AS who").fetchone()["who"])
        self.assertEqual(target.owner_role, target.owner.execute("""
            SELECT pg_get_userbyid(proowner) AS who FROM pg_proc
            WHERE pronamespace = current_schema()::regnamespace AND proname = 'material_lock_membership'
            """).fetchone()["who"])
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            tdb.execute("UPDATE material_events SET policy_version=2 WHERE false")
        for scope, payload, receipt in commands:
            self.assertEqual(receipt, command(tdb, scope, **payload))
        self.assertEqual(before, historical_snapshot(target.owner))

        path = f"/api/workspaces/{a.workspace}/projects/{a.project}/materials"
        status, detail, _ = request(t_app, "GET", f"{path}/{last['id']}", cookie=cookie)
        self.assertEqual(200, status)
        self.assertEqual("approved", detail["state"])
        code, recovered, _ = request(t_app,"GET",dossier_path,cookie=cookie)
        self.assertEqual(200,code)
        self.assertEqual(("approved", 4, 2, 1, []),
                         tuple(recovered[key] for key in ("state", "version", "revision", "policy_version", "actions")))
        self.assertEqual([
            (2, "MAU-DR02", "Trục A sửa đổi", "Bản vẽ số 2", "approved", "Đã kiểm tra bản 2", "Quản lý A", 1),
            (1, "MAU-DR01", "Trục A", "Bản vẽ số 1", "returned", "Bổ sung kích thước", "Quản lý A", 1),
        ], [tuple(rev[key] for key in ("revision", "reference", "scope", "evidence", "outcome", "reason",
                                       "reviewer", "policy_version")) for rev in recovered["history"]])
        self.assertEqual(file_metadata[2], recovered["file"])
        self.assertEqual(file_metadata, {row["revision"]: row["file"] for row in recovered["history"]})
        for revision, item in file_metadata.items():
            path = f"{dossier_path}/revisions/{revision}/files"
            self.assertEqual((200, {"items": [item]}), request(t_app, "GET", path, cookie=cookie)[:2])
            _, media_type, contents = files[revision]
            self.check_download(t_app, f"{path}/{item['id']}", cookie, contents, media_type)
        wrong_revision = f"{dossier_path}/revisions/1/files/{file_metadata[2]['id']}"
        self.assertEqual(404, request(t_app, "GET", wrong_revision, cookie=cookie)[0])

        current = objects[2]
        # Same-length corruption must fail the checksum, even when the stored size still matches.
        original = files[2][2]
        current.write_bytes(bytes([original[0] ^ 1]) + original[1:])
        for object_state in ("corrupt", "missing"):
            with self.subTest(object_state=object_state):
                if object_state == "missing":
                    current.unlink()
                status, error, headers = request(t_app, "GET", file_path, cookie=cookie)
                self.assertEqual(503, status)
                self.assertEqual({"message"}, set(error))
                self.assertNotIn("Content-Disposition", headers)
                self.assertEqual("no-store", headers["Cache-Control"])
                self.assertEqual(404, request(t_app, "GET", file_path, cookie=revoked_cookie)[0])
        copy2(archived_objects / current.name, current)
        self.check_download(t_app, file_path, cookie, original, files[2][1])
        self.assertEqual(dossiers_before, dossier_snapshot(target.owner))
        print(f"Synthetic archive durations only: dump={dump_seconds:.3f}s restore={restore_seconds:.3f}s")


if __name__ == "__main__":
    unittest.main()
