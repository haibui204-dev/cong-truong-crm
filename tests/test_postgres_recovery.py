"""Disposable CI logical restore into a different PostgreSQL 17 cluster."""
from io import BytesIO
import json
import os
import re
from base64 import b64encode
from pathlib import Path
from secrets import token_bytes
import subprocess
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic
import unittest
from unittest.mock import patch
from uuid import uuid4
from wsgiref.util import setup_testing_defaults

import psycopg
from psycopg.conninfo import conninfo_to_dict

from foundation.browser_app import App
from foundation.material_requests import Scope, command
from foundation.seed_browser import seed
from postgres_fixture import PostgresFixture, historical_snapshot
from foundation import dossiers as dossier_service
from foundation.project_files import ObjectStore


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
    return int(status[:3]), json.loads(payload), headers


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
        from foundation.tasks import change
        assignment = dict(key=str(uuid4()), assignee=str(a.actor), title="Khôi phục giao việc",
                          scope="Kiểm tra", acceptance="Có kết quả", due="2026-12-02")
        assigned = change(sdb,m,assignment)
        update = dict(key=str(uuid4()), task=str(assigned["id"]), version=1, status="doing")
        updated = change(sdb,a,update)
        source_blobs = TemporaryDirectory(prefix="crm-source-blobs-")
        self.addCleanup(source_blobs.cleanup)
        target_blobs = TemporaryDirectory(prefix="crm-target-blobs-")
        self.addCleanup(target_blobs.cleanup)
        source_store = ObjectStore(Path(source_blobs.name))
        attachment_bytes = "Minh chứng giả lập · tầng 1\n".encode()
        dossier_submit = dict(action="submit", key=str(uuid4()), category="drawing", due="2026-12-02",
                              title="Hồ sơ khôi phục", reference="MAU-KP01", scope="Tầng 1",
                              evidence="Minh chứng giả lập",
                              file=dict(filename="khoi-phuc.txt", media_type="text/plain",
                                        content=b64encode(attachment_bytes).decode("ascii")))
        dossier_receipt = dossier_service.change(sdb, a, dossier_submit, object_store=source_store)
        dossier_approval = dict(action="approve", dossier=str(dossier_receipt["id"]),
                                version=dossier_receipt["version"], key=str(uuid4()),
                                reason="Đã đối chiếu hồ sơ")
        dossier_approved = dossier_service.change(sdb, m, dossier_approval, object_store=source_store)
        dossier_file = source.owner.execute(
            "SELECT file_id,file_name,file_media_type,file_size,file_sha256"
            " FROM technical_revisions WHERE dossier_id=%s AND revision=1",
            (dossier_receipt["id"],)).fetchone()
        self.assertIsNotNone(dossier_file["file_id"])
        before = historical_snapshot(source.owner, include_dossiers=True)
        # Backup phase: capture the source ObjectStore object alongside the DB snapshot.
        # The restore must use this capture, not the fixture input variable.
        captured_digest = bytes(dossier_file["file_sha256"]).hex()
        captured_bytes = source_store.read(
            dossier_file["file_id"], dossier_file["file_size"], captured_digest)
        self.assertEqual(attachment_bytes, captured_bytes)
        migration_records = source.owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(10, len(migration_records))
        self.assertEqual(["001_material_requests.sql", "002_browser_sessions.sql",
                          "003_runtime_membership_lock.sql", "004_project_tasks.sql",
                          "005_task_noop_receipts.sql", "006_technical_dossiers.sql",
                          "007_project_files.sql", "008_work_breakdown_boq.sql",
                          "009_construction_schedule.sql", "010_daily_diary.sql"],
                         [row["name"] for row in migration_records])
        self.assertEqual([415_670_181, 415_670_183],
                         [row["estimate_vnd"] for row in before["material_revisions"]])
        s_app = App(source.runtime_dsn, source.schema, ORIGIN, token_bytes(32))
        prior_cookie = self.login(s_app, author)
        self.login(s_app, outside)
        self.assertEqual(200, request(s_app, "GET", "/api/session", cookie=prior_cookie)[0])

        with TemporaryFile() as archive:
            started = monotonic()
            docker(source_container, "pg_dump", "--format=custom", "--strict-names",
                   "--schema=" + source.schema, stdout=archive)
            dump_seconds = monotonic() - started
            self.assertGreater(archive.tell(), 0)
            # These committed changes are intentionally later than the logical backup.
            late = command(sdb, a, key=uuid4(), action="submit", title="Sau bản sao",
                           justification="Không có trong điểm khôi phục", estimate=97)
            source.owner.execute("DELETE FROM project_members WHERE account_id=%s", (outside["account"],))
            source.owner.execute("UPDATE sandbox_credentials SET enabled=false WHERE account_id=%s",
                                 (outside["account"],))
            archive.seek(0)
            started = monotonic()
            docker(target_container, "pg_restore", "--single-transaction", "--exit-on-error",
                   "--no-owner", "--no-acl", "--role=" + target.owner_role, stdin=archive)
            restore_seconds = monotonic() - started

        # The destination stays sealed to app traffic until fresh grants, cookie invalidation
        # and reconciliation of externally known access changes finish in one transaction.
        self.assertEqual(2, target.owner.execute("SELECT count(*) AS n FROM sandbox_sessions").fetchone()["n"])
        with target.owner.transaction():
            target.configure()
            target.owner.execute("DELETE FROM sandbox_sessions")
            target.owner.execute("DELETE FROM project_members WHERE account_id=%s", (outside["account"],))
            target.owner.execute("UPDATE sandbox_credentials SET enabled=false WHERE account_id=%s",
                                 (outside["account"],))

        self.assertEqual(before, historical_snapshot(target.owner, include_dossiers=True))
        self.assertEqual(migration_records, target.owner.execute(
            "SELECT * FROM schema_migrations ORDER BY name").fetchall())
        self.assertIsNone(target.owner.execute("SELECT id FROM material_requests WHERE id=%s",
                                               (late["id"],)).fetchone())
        self.assertEqual(0, target.owner.execute("SELECT count(*) AS n FROM sandbox_sessions").fetchone()["n"])
        self.assertEqual(0, target.owner.execute(
            "SELECT count(*) AS n FROM project_members WHERE account_id=%s", (outside["account"],)).fetchone()["n"])

        tdb = target.runtime()
        self.assertEqual(assigned,change(tdb,m,assignment))
        self.assertEqual(updated,change(tdb,a,update))
        self.assertEqual(2,target.owner.execute("SELECT count(*) AS n FROM task_events").fetchone()["n"])
        self.assertEqual({"status":"doing","version":2},target.owner.execute(
            "SELECT status,version FROM project_tasks WHERE id=%s",(assigned["id"],)).fetchone())
        # Restore the populated dossier attachment bytes from the backup-phase capture,
        # not from the fixture input variable.
        target_store = ObjectStore(Path(target_blobs.name))
        target_store.put(dossier_file["file_id"], captured_bytes)
        self.assertEqual(dossier_receipt,
                         dossier_service.change(tdb, a, dossier_submit, object_store=target_store))
        self.assertEqual(dossier_approved,
                         dossier_service.change(tdb, m, dossier_approval, object_store=target_store))
        restored_meta, restored_bytes = dossier_service.revision_files(
            tdb, a, dossier_receipt["id"], 1, dossier_file["file_id"], object_store=target_store)
        self.assertEqual(captured_bytes, restored_bytes)
        self.assertEqual(dossier_file["file_id"], restored_meta["id"])
        self.assertEqual(target.runtime_role, tdb.execute("SELECT current_user AS who").fetchone()["who"])
        self.assertEqual(target.owner_role, target.owner.execute("""
            SELECT pg_get_userbyid(proowner) AS who FROM pg_proc
            WHERE pronamespace = current_schema()::regnamespace AND proname = 'material_lock_membership'
            """).fetchone()["who"])
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            tdb.execute("UPDATE material_events SET policy_version=2 WHERE false")
        for scope, payload, receipt in commands:
            self.assertEqual(receipt, command(tdb, scope, **payload))
        self.assertEqual(before, historical_snapshot(target.owner, include_dossiers=True))

        t_app = App(target.runtime_dsn, target.schema, ORIGIN, token_bytes(32),
                    object_store=target_store)
        self.assertEqual(401, request(t_app, "GET", "/api/session", cookie=prior_cookie)[0])
        self.assertEqual(401, request(t_app, "POST", "/api/session", {
            "login": outside["login"], "password": outside["password"],
        })[0])
        cookie = self.login(t_app, author)
        self.assertEqual(200, request(t_app, "GET", "/api/session", cookie=cookie)[0])
        path = f"/api/workspaces/{a.workspace}/projects/{a.project}/materials"
        status, detail, _ = request(t_app, "GET", f"{path}/{last['id']}", cookie=cookie)
        self.assertEqual(200, status)
        self.assertEqual("approved", detail["state"])
        # Compare the restored attachment via the authenticated download endpoint,
        # not only the direct service helper.
        file_path = (f"/api/workspaces/{a.workspace}/projects/{a.project}/dossiers/"
                     f"{dossier_receipt['id']}/revisions/1/files/{dossier_file['file_id']}")
        raw_environ = {}
        setup_testing_defaults(raw_environ)
        raw_environ.update(REQUEST_METHOD="GET", PATH_INFO=file_path, HTTP_ORIGIN=ORIGIN,
                           HTTP_HOST=t_app.host, HTTP_COOKIE=cookie,
                           CONTENT_LENGTH="0", CONTENT_TYPE="application/json")
        raw_environ["wsgi.input"] = BytesIO(b"")
        captured = []
        def start_response(status_line, response_headers):
            captured.extend([status_line, dict(response_headers)])
        body = b"".join(t_app(raw_environ, start_response))
        self.assertEqual("200 OK", captured[0])
        self.assertEqual(captured_bytes, body)
        self.assertEqual("text/plain", captured[1]["Content-Type"].split(";")[0])
        print(f"Synthetic archive durations only: dump={dump_seconds:.3f}s restore={restore_seconds:.3f}s")


if __name__ == "__main__":
    unittest.main()
