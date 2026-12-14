"""Disposable CI restore into a different PostgreSQL 17 cluster and private object directory."""
from base64 import b64decode, b64encode
from datetime import datetime
from hashlib import sha256
from io import BytesIO, StringIO
import csv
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


def request(app, method, path, data=None, cookie="", account=None):
    path, _, query = path.partition("?")
    body = json.dumps(data).encode() if data is not None else b""
    response = []
    environ = {}
    setup_testing_defaults(environ)
    environ.update(REQUEST_METHOD=method, PATH_INFO=path, HTTP_ORIGIN=ORIGIN, HTTP_HOST=app.host,
                   CONTENT_LENGTH=str(len(body)), CONTENT_TYPE="application/json", QUERY_STRING=query)
    environ["HTTP_COOKIE"] = cookie
    if account is not None:
        environ["HTTP_X_CRM_ACCOUNT"] = account
    environ["wsgi.input"] = BytesIO(body)
    payload = b"".join(app(environ, lambda status, headers: response.extend([status, dict(headers)])))
    status, headers = response
    # Attachment downloads answer with raw bytes, so only JSON bodies are decoded.
    if headers["Content-Type"].split(";", 1)[0] == "application/json":
        payload = json.loads(payload)
    return int(status[:3]), payload, headers


def dossier_snapshot(db):
    """The full restored projection: dossier row, its revisions and its append-only events."""
    return {
        "dossiers": db.execute("SELECT * FROM technical_dossiers ORDER BY id").fetchall(),
        "revisions": db.execute("SELECT * FROM technical_revisions ORDER BY dossier_id,revision").fetchall(),
        "events": db.execute("SELECT * FROM technical_events ORDER BY dossier_id,version").fetchall(),
    }


def attachment(filename, media_type, contents):
    return dict(filename=filename, media_type=media_type, content=b64encode(contents).decode("ascii"))


def reconcile_access(db, changes):
    """Apply the access changes recorded beside the restore point.

    The record is written after the backup, outside both database and archive, so the
    restore must replay the recorded revocations rather than infer them from its own
    backup-aged membership rows.
    """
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

    def check_download(self, app, path, cookie, expected, media_type):
        status, contents, headers = request(app, "GET", path, cookie=cookie)
        self.assertEqual((200, expected), (status, contents))
        self.assertEqual(media_type, headers["Content-Type"].split(";", 1)[0])
        self.assertEqual("no-store", headers["Cache-Control"])
        self.assertEqual("nosniff", headers["X-Content-Type-Options"])
        self.assertEqual(str(len(expected)), headers["Content-Length"])
        self.assertTrue(headers["Content-Disposition"].startswith("attachment;"))

    def verified_clusters(self):
        """Check both TCP and container identities before creating a fixture or archive."""
        source_dsn = os.environ["CRM_RECOVERY_SOURCE_DSN"]
        target_dsn = os.environ["CRM_RECOVERY_TARGET_DSN"]
        source_container = os.environ["CRM_RECOVERY_SOURCE_CONTAINER"]
        target_container = os.environ["CRM_RECOVERY_TARGET_CONTAINER"]
        self.assertNotEqual(disposable_endpoint(source_dsn), disposable_endpoint(target_dsn))
        self.assertNotEqual(source_container, target_container)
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
        return source_dsn, target_dsn, source_container, target_container

    def test_restore_diary_history_and_authorized_replay_after_resubmit(self):
        """#27: same submitted revision, different workflow version after reopening."""
        from test_postgres_diary import boq_line, decision, diary_save, schedule_baseline, schedule_item

        source_dsn, target_dsn, source_container, target_container = self.verified_clusters()
        source = self.fixture_for(source_dsn)
        author, manager, outside = seed(source.owner, source.schema)
        source.configure()
        # Hold the signing key constant so rotation cannot mask a missing session binding.
        cursor_key = token_bytes(32)
        app = App(source.runtime_dsn, source.schema, ORIGIN, cursor_key)
        writer, reviewer = self.login(app, author), self.login(app, manager)
        base = f"/api/workspaces/{author['workspace']}/projects/{author['project']}"
        path, day = base + "/diary", "2026-12-02"

        def post(route, cookie, payload, expected=201):
            status, result, _ = request(app, "POST", route, payload, cookie=cookie)
            self.assertEqual(expected, status, result)
            return result

        post(base + "/boq", reviewer, dict(key=str(uuid4()), base_version=0, rows=[boq_line("MONG")]))
        status, boq, _ = request(app, "GET", base + "/boq/1", cookie=reviewer)
        self.assertEqual(200, status)
        task = schedule_item(boq_id=boq["items"][0]["id"])
        post(base + "/schedule", reviewer, schedule_baseline(1, task))

        # 19 saves + 7 submit/approve/reopen cycles + resubmission: 20 + 20 + 1 events.
        first = diary_save(task["id"], day=day)
        saved = post(path, writer, first)
        for version in range(1, 19):
            post(path, writer, diary_save(task["id"], day=day, base_revision=version,
                                          version=version, crew="Tổ móng B"))
        for version in range(19, 40, 3):
            post(path, writer, decision("submit", day, 19, version), 200)
            approval = decision("approve", day, 19, version + 1)
            approved = post(path, reviewer, approval, 200)
            post(path, reviewer, decision("reopen", day, 19, version + 2, reason="Bổ sung"), 200)
        post(path, writer, decision("submit", day, 19, 40), 200)

        def snapshot(db):
            # Include actor, command key, fingerprint, original time and every child row.
            return {
                "day": db.execute("SELECT * FROM diary_days ORDER BY diary_date").fetchall(),
                "revisions": db.execute("SELECT * FROM diary_revisions ORDER BY revision").fetchall(),
                "labor": db.execute("SELECT * FROM diary_labor ORDER BY revision, position").fetchall(),
                "materials": db.execute("SELECT * FROM diary_materials ORDER BY revision, position").fetchall(),
                "events": db.execute("SELECT * FROM diary_events ORDER BY version").fetchall(),
            }

        detail = f"{path}/{day}?revision=1"
        history = f"{path}/{day}/history?revision=1&after="

        def traverse(current, cookie):
            status, head, _ = request(current, "GET", path + "/" + day, cookie=cookie)
            self.assertEqual(200, status, head)
            self.assertEqual((19, 41, ["approve"]), (head["selected_revision"], head["version"], head["actions"]))
            status, page, _ = request(current, "GET", detail, cookie=cookie)
            self.assertEqual(200, status, page)
            self.assertEqual((19, 41, "submitted", 19, [], first["crew"]),
                             (page["revision"], page["version"], page["state"], page["approved_revision"],
                              page["actions"], page["revision_detail"]["crew"]))
            cursor = page["history_after"]
            events = []
            for size in (20, 20, 1):
                self.assertEqual((day, 1, 41, size),
                                 (page["diary_date"], page["selected_revision"],
                                  page["history_upper_version"], len(page["history"])))
                events.extend(page["history"])
                if size == 1:
                    self.assertFalse(page["history_truncated"])
                    self.assertIsNone(page["history_after"])
                    break
                self.assertTrue(page["history_truncated"])
                status, page, _ = request(current, "GET", history + page["history_after"], cookie=cookie)
                self.assertEqual(200, status, page)
                self.assertFalse({"actions", "revision_detail", "version"} & page.keys())
            self.assertEqual(list(range(41, 0, -1)), [event["version"] for event in events])
            self.assertFalse(any({"command_key", "fingerprint", "actor_id"} & e.keys() for e in events))
            return events, cursor

        rows = snapshot(source.owner)
        self.assertEqual((1, 19, 38, 38, 41), tuple(map(len, rows.values())))
        events, prior_cursor = traverse(app, reviewer)
        target = self.fixture_for(target_dsn)
        target.schema = source.schema
        target.owner = target.migration()
        self.assertIsNone(target.owner.execute(
            "SELECT to_regnamespace(%s) AS oid", (target.schema,)).fetchone()["oid"])
        with TemporaryFile() as archive:
            docker(source_container, "pg_dump", "--format=custom", "--strict-names",
                   "--schema=" + source.schema, stdout=archive)
            self.assertGreater(archive.tell(), 0)
            archive.seek(0)
            docker(target_container, "pg_restore", "--single-transaction", "--exit-on-error",
                   "--no-owner", "--no-acl", "--role=" + target.owner_role, stdin=archive)
        self.assertEqual(rows, snapshot(target.owner))
        target.migrate()
        with target.owner.transaction():
            target.configure()
            self.assertEqual(2, target.owner.execute("DELETE FROM sandbox_sessions").rowcount)
        restored = App(target.runtime_dsn, target.schema, ORIGIN, cursor_key)
        self.assertEqual(401, request(restored, "GET", detail, cookie=reviewer)[0])
        self.assertEqual(401, request(restored, "POST", path, first, cookie=writer)[0])
        writer, reviewer = self.login(restored, author), self.login(restored, manager)
        self.assertEqual(400, request(restored, "GET", history + prior_cursor, cookie=reviewer)[0])
        self.assertEqual(404, request(restored, "GET", detail, cookie=self.login(restored, outside))[0])
        self.assertEqual(events, traverse(restored, reviewer)[0])

        # The last committed approval used the same content (19) but workflow 38, not 41.
        for cookie, payload, receipt, code in ((writer, first, saved, 201), (reviewer, approval, approved, 200)):
            lookup = path + "/commands/" + payload["key"]
            self.assertEqual((200, receipt), request(restored, "GET", lookup, cookie=cookie)[:2])
            self.assertEqual((code, receipt), request(restored, "POST", path, payload, cookie=cookie)[:2])
        stale = dict(approval, key=str(uuid4()))
        self.assertEqual(409, request(restored, "POST", path, stale, cookie=reviewer)[0])
        self.assertEqual(404, request(restored, "GET", path + "/commands/" + stale["key"], cookie=reviewer)[0])
        # Now try a valid current decision with the old key. Only a fingerprint conflict should reject it.
        changed = dict(approval, version=41)
        self.assertEqual(409, request(restored, "POST", path, changed, cookie=reviewer)[0])
        self.assertEqual(404, request(restored, "GET", path + "/commands/" + approval["key"], cookie=writer)[0])

        runtime = target.runtime()
        for statement in ("UPDATE diary_days SET author_id=author_id", "UPDATE diary_revisions SET crew=crew",
                          "UPDATE diary_labor SET trade=trade", "UPDATE diary_materials SET name=name",
                          "UPDATE diary_events SET reason=reason"):
            with self.subTest(statement=statement):
                with self.assertRaises(psycopg.errors.InsufficientPrivilege), runtime.transaction():
                    runtime.execute(statement)
                with self.assertRaises(psycopg.errors.CheckViolation), target.owner.transaction():
                    target.owner.execute(statement)
        self.assertEqual(rows, snapshot(target.owner))

    def test_restore_late_verified_payment_preserves_original_and_restatement_once(self):
        source_dsn, target_dsn, source_container, target_container = self.verified_clusters()

        source = self.fixture_for(source_dsn)
        _, manager, _ = seed(source.owner, source.schema)
        source.configure()
        app = App(source.runtime_dsn, source.schema, ORIGIN, token_bytes(32))
        cookie = self.login(app, manager)
        base = f"/api/workspaces/{manager['workspace']}/projects/{manager['project']}"
        status, party, _ = request(app, "POST", base + "/counterparties", dict(
            action="counterparty", key=str(uuid4()), role="supplier",
            name="Synthetic close/restore supplier", tax_code=None, contacts=[]), cookie=cookie)
        self.assertEqual(201, status, party)
        payload = dict(action="evidence", key=str(uuid4()),
                       counterparty_id=party["counterparty_id"], amount_vnd=10_000_000,
                       paid_on="2026-12-31", reference="SYNTHETIC-31-DEC-2-JAN", note=None)
        with source.fixed_audit_default("payment_evidence", "verified_at",
                                        "2027-01-02T09:00:00+07:00"):
            status, receipt, _ = request(app, "POST", base + "/payables", payload, cookie=cookie)
        self.assertEqual(201, status, receipt)
        self.assertEqual(datetime.fromisoformat("2027-01-02T09:00:00+07:00"),
                         datetime.fromisoformat(receipt["verified_at"]))

        def views(current_app, current_cookie):
            result = {}
            for view, through, cutoff, count, amount in (
                ("original", "2026-12-31", "2027-01-01T00:00:00+07:00", 0, 0),
                ("restatement", "2027-01-02", "2027-01-03T00:00:00+07:00", 1, 10_000_000),
            ):
                query = "?from=2026-12-01&to=2026-12-31"
                if view == "restatement":
                    query += "&verified_through=" + through
                for endpoint in ("reports", "cashflow"):
                    path = base + "/" + endpoint + query
                    status, body, _ = request(current_app, "GET", path, cookie=current_cookie)
                    self.assertEqual(200, status, body)
                    self.assertEqual((view, through, cutoff),
                                     (body["payment_view"], body["verified_through"],
                                      body["verification_cutoff"]))
                    result[path] = body
                    if endpoint == "reports":
                        section = body["sections"]["payments"]
                        rows = section["items"]
                        self.assertEqual(amount, section["totals"]["verified_vnd"])
                        self.assertEqual("2027-01-01T00:00:00+07:00", body["effective_at"])
                    else:
                        rows = body["recorded_rows"]
                        self.assertEqual(amount, body["totals"]["disbursements_vnd"])
                        self.assertEqual(-amount, body["totals"]["signed_net_movement_vnd"])
                    self.assertEqual(count, len(rows))
                    for row in rows:
                        self.assertEqual("2026-12-31", row["paid_on"])
                        self.assertEqual(receipt["verified_at"], row["verified_at"])
                        ids = row["source_ids"] if endpoint == "reports" else [row["source_id"]]
                        self.assertEqual([receipt["evidence_id"]], ids)
                csv_path = base + "/reports" + query + "&format=csv"
                status, data, _ = request(current_app, "GET", csv_path, cookie=current_cookie)
                self.assertEqual(200, status, data)
                result[csv_path] = data
                rows = list(csv.DictReader(StringIO(data.decode("utf-8"))))
                for row in rows:
                    self.assertEqual((view, through, cutoff, "reports-v3"),
                                     (row["payment_view"], row["verified_through"],
                                      row["verification_cutoff"], row["export_version"]))
                payments = [row for row in rows if row["section"] == "payments"]
                items = [row for row in payments if row["key"] != "TOTAL"]
                totals = [row for row in payments if row["key"] == "TOTAL"]
                self.assertEqual(count, len(items))
                self.assertEqual(1, len(totals))
                self.assertEqual(receipt["evidence_id"] if count else "", totals[0]["source_ids"])
                self.assertEqual(amount, sum(int(row["verified_vnd"]) for row in items))
                self.assertEqual(amount, sum(int(row["verified_vnd"]) for row in totals))
                for row in items:
                    self.assertEqual(receipt["evidence_id"], row["source_ids"])
                    self.assertEqual("2026-12-31", row["paid_on"])
                    self.assertEqual(receipt["verified_at"], row["verified_at"])
            return result

        before = views(app, cookie)
        status, replay, _ = request(app, "POST", base + "/payables", payload, cookie=cookie)
        self.assertEqual((201, receipt), (status, replay))
        self.assertEqual(before, views(app, cookie))
        self.assertEqual(1, source.owner.execute("SELECT count(*) AS n FROM payment_evidence")
                         .fetchone()["n"])
        target = self.fixture_for(target_dsn)
        target.schema = source.schema
        target.owner = target.migration()
        self.assertIsNone(target.owner.execute(
            "SELECT to_regnamespace(%s) AS oid", (target.schema,)).fetchone()["oid"])
        with TemporaryFile() as archive:
            docker(source_container, "pg_dump", "--format=custom", "--strict-names",
                   "--schema=" + source.schema, stdout=archive)
            self.assertGreater(archive.tell(), 0)
            archive.seek(0)
            docker(target_container, "pg_restore", "--single-transaction", "--exit-on-error",
                   "--no-owner", "--no-acl", "--role=" + target.owner_role, stdin=archive)
        target.migrate()
        target.owner.execute("DELETE FROM sandbox_sessions")
        target.configure()
        restored_app = App(target.runtime_dsn, target.schema, ORIGIN, token_bytes(32))
        self.assertEqual(401, request(restored_app, "GET", base + "/cashflow"
            + "?from=2026-12-01&to=2026-12-31", cookie=cookie)[0])
        restored_cookie = self.login(restored_app, manager)
        self.assertEqual(before, views(restored_app, restored_cookie))
        status, replay, _ = request(restored_app, "POST", base + "/payables", payload,
                                    cookie=restored_cookie)
        self.assertEqual((201, receipt), (status, replay))
        self.assertEqual(before, views(restored_app, restored_cookie))
        self.assertEqual(1, target.owner.execute("SELECT count(*) AS n FROM payment_evidence")
                         .fetchone()["n"])

    def test_restore_populated_finance_after_owner_020_upgrade(self):
        # This test also checks the post-restore business projections, not just
        # whether the archive tool can reopen an empty migration schema.
        from test_postgres_payables_keyset_upgrade import indexes, ledger, populated_020, snapshot

        source_dsn, target_dsn, source_container, target_container = self.verified_clusters()

        with patch.dict(os.environ, CRM_TEST_ADMIN_DSN=source_dsn):
            case, _, before, rows, paths, projections, _, _ = populated_020(self)
        source = case.fixture
        source.migrate()
        source_ledger = ledger(source)
        source_indexes = indexes(source)
        self.assertEqual(before, source_ledger[:-2])
        self.assertEqual(rows, snapshot(source))
        target = self.fixture_for(target_dsn)
        target.schema = source.schema
        target.owner = target.migration()
        self.assertIsNone(target.owner.execute(
            "SELECT to_regnamespace(%s) AS oid", (target.schema,)).fetchone()["oid"])

        with TemporaryFile() as archive:
            docker(source_container, "pg_dump", "--format=custom", "--strict-names",
                   "--schema=" + source.schema, stdout=archive)
            self.assertGreater(archive.tell(), 0)
            archive.seek(0)
            docker(target_container, "pg_restore", "--single-transaction", "--exit-on-error",
                   "--no-owner", "--no-acl", "--role=" + target.owner_role, stdin=archive)

        self.assertEqual(source_ledger, ledger(target))
        self.assertEqual(source_indexes, indexes(target))
        self.assertEqual(rows, snapshot(target))
        # The population-era legacy adjustment survived dump/restore as the
        # approved backfill migration 022 produced on the source.
        legacy_id = rows["payable_adjustments"][0]["row"]["id"]
        legacy = target.owner.execute(
            "SELECT status, approved_by FROM payable_adjustments WHERE id=%s",
            (legacy_id,)).fetchone()
        self.assertEqual(("approved", case.manager["account"]),
                         (legacy["status"], legacy["approved_by"]))
        target.migrate()  # Exact 001-022 restore remains a no-op.
        self.assertEqual(source_ledger, ledger(target))
        self.assertEqual(rows, snapshot(target))
        # Reconfigure the new runtime role and invalidate archived sessions before serving.
        target.owner.execute("DELETE FROM sandbox_sessions")
        target.configure()
        app = App(target.runtime_dsn, target.schema, ORIGIN, token_bytes(32))
        cookie = self.login(app, case.manager)
        account = str(case.manager["account"])
        for url, (status, body) in zip(paths, projections, strict=True):
            with self.subTest(url=url):
                actual_status, actual, _ = request(app, "GET", url, cookie=cookie, account=account)
                self.assertEqual(status, actual_status)
                if url == paths[0]:
                    # Payable projection was captured from owner rows in the
                    # population era; compare its money fields to the
                    # restored HTTP read (budget/cashflow compare in full).
                    self.assertEqual(body, {k: actual[k] for k in body})
                else:
                    self.assertEqual(body, actual)

    def test_restore_exact_business_history_without_reactivating_old_access(self):
        source_dsn, target_dsn, source_container, target_container = self.verified_clusters()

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
        # A manager whose project membership ends after the backup point: it keeps reading
        # attachments at the source until the revocation, and must lose them at the target.
        reviewer = dict(account=uuid4(), workspace=a.workspace, project=a.project,
                        login="revoked-reviewer", password=token_urlsafe(18))
        salt = token_bytes(16)
        with source.owner.transaction():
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
        source_store = ObjectStore(source_objects)
        s_app = App(source.runtime_dsn, source.schema, ORIGIN, token_bytes(32), object_store=source_store)
        source_cookies = {user["account"]: self.login(s_app, user) for user in (author, manager, outside, reviewer)}
        prior_cookie = source_cookies[a.actor]
        reviewer_cookie = source_cookies[reviewer["account"]]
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
        assigned = change_task(sdb, m, assignment)
        update = dict(key=str(uuid4()), task=str(assigned["id"]), version=1, status="doing")
        updated = change_task(sdb, a, update)
        dossier_collection = f"/api/workspaces/{a.workspace}/projects/{a.project}/dossiers"
        submission = dict(title="Bản vẽ khôi phục", category="drawing", due="2026-12-02",
                          reference="MAU-DR01", scope="Trục A", evidence="Bản vẽ số 1")
        # One independently identifiable object on each revision, including a synthetic 1x1 PNG.
        files = {
            1: ("ban-ve.txt", "text/plain", "Bản vẽ khôi phục · bản 1\n".encode("utf-8")),
            2: ("anh-ban-ve.png", "image/png", b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgaFjxHwAD1AIoHUNoUQAAAABJRU5ErkJggg==")),
        }
        dossier_commands = []
        for actor, action, data in (
            (a, "submit", dict(submission, file=attachment(*files[1]))),
            (m, "return", {"reason": "Bổ sung kích thước"}),
            (a, "resubmit", dict(reference="MAU-DR02", scope="Trục A sửa đổi", evidence="Bản vẽ số 2",
                                 file=attachment(*files[2]))),
            (m, "approve", {"reason": "Đã kiểm tra bản 2"}),
        ):
            payload = dict(data, action=action, key=str(uuid4()))
            if dossier_commands:
                receipt = dossier_commands[-1][2]
                payload.update(dossier=receipt["id"], version=receipt["version"])
            receipt = self.dossier_write(s_app, dossier_collection, source_cookies[actor.actor], payload)
            dossier_commands.append((actor, payload, receipt))
        final_dossier = dossier_commands[-1][2]
        self.assertEqual(("approved", 2, 4),
                         (final_dossier["state"], final_dossier["revision"], final_dossier["version"]))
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
            # The current project manager can read every retained revision file at the source.
            self.check_download(s_app, f"{path}/{item['id']}", reviewer_cookie, contents, media_type)
        self.assertNotEqual(file_metadata[1]["id"], file_metadata[2]["id"])
        current_files = f"{dossier_path}/revisions/2/files"
        file_path = f"{current_files}/{file_metadata[2]['id']}"
        # A seeded account with no membership in this project never reaches the bytes.
        self.assertEqual(404, request(s_app, "GET", file_path, cookie=source_cookies[outside["account"]])[0])
        dossiers_before = dossier_snapshot(source.owner)
        self.assertEqual((1, 2, 4), tuple(len(rows) for rows in dossiers_before.values()))
        before = historical_snapshot(source.owner, include_dossiers=True)
        migration_records = source.owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(22, len(migration_records))
        self.assertEqual(["001_material_requests.sql", "002_browser_sessions.sql",
                          "003_runtime_membership_lock.sql", "004_project_tasks.sql",
                          "005_task_noop_receipts.sql", "006_technical_dossiers.sql",
                          "007_project_files.sql", "008_work_breakdown_boq.sql",
                          "009_construction_schedule.sql", "010_daily_diary.sql",
                          "011_installed_quantities.sql", "012_counterparties_agreements.sql",
                          "013_allowances_purchases.sql", "014_deliveries_stock.sql",
                          "015_site_attendance.sql", "016_certification.sql",
                          "017_claims_advances.sql", "018_payables.sql",
                          "019_budget_cashflow.sql", "020_successor_debit.sql",
                          "021_claim_list_indexes.sql", "022_payable_adjustment_approval.sql", "023_allowance_approval.sql"],
                         [row["name"] for row in migration_records])
        self.assertEqual([415_670_181, 415_670_183],
                         [row["estimate_vnd"] for row in before["material_revisions"]])
        self.assertEqual(200, request(s_app, "GET", "/api/session", cookie=prior_cookie)[0])
        self.assertEqual(200, request(s_app, "GET", "/api/session", cookie=reviewer_cookie)[0])

        # Access changes known outside the backup, persisted as their own record.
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
            # Ending the manager membership stops attachment access but leaves the session live.
            self.assertEqual(200, request(s_app, "GET", "/api/session", cookie=reviewer_cookie)[0])
            self.assertEqual(404, request(s_app, "GET", file_path, cookie=reviewer_cookie)[0])
            archive.seek(0)
            started = monotonic()
            docker(target_container, "pg_restore", "--single-transaction", "--exit-on-error",
                   "--no-owner", "--no-acl", "--role=" + target.owner_role, stdin=archive)
            restore_seconds = monotonic() - started

        # The archived object directory is the restore artifact, not a rebuild from database rows.
        copytree(archived_objects, target_objects)
        self.assertEqual(0o700, S_IMODE(target_objects.stat().st_mode))
        objects = {revision: target_objects / f"{item['id']}.blob" for revision, item in file_metadata.items()}
        self.assertEqual(set(objects.values()), set(target_objects.iterdir()))
        for revision, obj in objects.items():
            self.assertEqual(0o600, S_IMODE(obj.stat().st_mode))
            self.assertEqual(file_metadata[revision]["sha256"], sha256(obj.read_bytes()).hexdigest())
        # The archive predates the late write, so its object is absent from the restored directory.
        self.assertNotIn(f"{late_file['id']}.blob", {path.name for path in target_objects.iterdir()})
        # The destination stays sealed to app traffic until fresh grants, cookie invalidation
        # and reconciliation of externally known access changes finish in one transaction.
        self.assertEqual(4, target.owner.execute("SELECT count(*) AS n FROM sandbox_sessions").fetchone()["n"])
        reviewer_grant = """SELECT role FROM project_members WHERE workspace_id=%s AND project_id=%s
            AND account_id=%s"""
        reviewer_scope = (a.workspace, a.project, reviewer["account"])
        # The backup still carries the manager membership the external record revokes.
        self.assertEqual("manager", target.owner.execute(reviewer_grant, reviewer_scope).fetchone()["role"])
        with target.owner.transaction():
            target.configure()
            target.owner.execute("DELETE FROM sandbox_sessions")
            reconcile_access(target.owner, json.loads(revocation_record.read_text(encoding="utf-8")))

        self.assertEqual(before, historical_snapshot(target.owner, include_dossiers=True))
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

        t_app = App(target.runtime_dsn, target.schema, ORIGIN, token_bytes(32),
                    object_store=ObjectStore(target_objects))
        self.assertEqual(401, request(t_app, "GET", "/api/session", cookie=prior_cookie)[0])
        self.assertEqual(401, request(t_app, "GET", file_path, cookie=reviewer_cookie)[0])
        self.assertEqual(401, request(t_app, "POST", "/api/session", {
            "login": outside["login"], "password": outside["password"],
        })[0])
        target_cookies = {user["account"]: self.login(t_app, user) for user in (author, manager, reviewer)}
        cookie = target_cookies[a.actor]
        self.assertEqual(200, request(t_app, "GET", "/api/session", cookie=cookie)[0])
        # The revoked manager can still authenticate but no longer sees any retained file.
        revoked_cookie = target_cookies[reviewer["account"]]
        self.assertEqual(404, request(t_app, "GET", file_path, cookie=revoked_cookie)[0])
        self.assertEqual(404, request(t_app, "GET", current_files, cookie=revoked_cookie)[0])

        tdb = target.runtime()
        # Every restored dossier command replays without appending new history.
        for actor, payload, receipt in dossier_commands:
            self.assertEqual(receipt, self.dossier_write(t_app, dossier_collection,
                                                        target_cookies[actor.actor], payload))
        self.assertEqual(set(objects.values()), set(target_objects.iterdir()))
        # An approved dossier cannot be rewound: neither role may rewrite the projection
        # or rewrite/delete the event history it must agree with.
        for statement in ("UPDATE technical_dossiers SET policy_version=policy_version",
                          "UPDATE technical_revisions SET evidence=evidence",
                          "DELETE FROM technical_events"):
            for db, error in ((tdb, psycopg.errors.InsufficientPrivilege),
                              (target.owner, psycopg.errors.CheckViolation)):
                with self.subTest(statement=statement, role=db.info.user):
                    with self.assertRaises(error), db.transaction():
                        db.execute(statement)
                        self.fail("Restored history allowed a rewrite")
        self.assertEqual(dossiers_before, dossier_snapshot(target.owner))
        # Populated-prior task receipts and their projection replay without new history.
        self.assertEqual(assigned, change_task(tdb, m, assignment))
        self.assertEqual(updated, change_task(tdb, a, update))
        self.assertEqual(2, target.owner.execute("SELECT count(*) AS n FROM task_events").fetchone()["n"])
        self.assertEqual({"status": "doing", "version": 2}, target.owner.execute(
            "SELECT status,version FROM project_tasks WHERE id=%s", (assigned["id"],)).fetchone())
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

        path = f"/api/workspaces/{a.workspace}/projects/{a.project}/materials"
        status, detail, _ = request(t_app, "GET", f"{path}/{last['id']}", cookie=cookie)
        self.assertEqual(200, status)
        self.assertEqual("approved", detail["state"])
        # The restored projection agrees with the restored event history for both revisions.
        code, recovered, _ = request(t_app, "GET", dossier_path, cookie=cookie)
        self.assertEqual(200, code)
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
        # A retained file is only served under its own revision.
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
