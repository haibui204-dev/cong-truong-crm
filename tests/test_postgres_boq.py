"""Synthetic work breakdown baselines via HTTP, Chromium and restricted PostgreSQL."""
from base64 import b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from csv import DictWriter
from datetime import datetime
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import unittest
from urllib.parse import urlencode
from urllib.request import build_opener
from uuid import UUID, uuid4

from playwright.sync_api import expect
from psycopg import errors

from foundation.browser_app import App, password_verifier
from foundation.dossiers import change as change_dossier
from foundation import boq
from foundation.material_requests import Scope, command
from foundation.migrate import MIGRATIONS
from foundation.project_files import ObjectStore
from foundation.runtime_roles import validate_runtime
from postgres_fixture import (PostgresFixture, SplitBodyPost, app_body_read_post, held_membership,
                              historical_material, historical_snapshot, session_token,
                              wait_until_blocked, wait_until_expired)
from test_postgres_browser_app import BrowserFixture, VIEWPORTS


def line(code, name="Đổ bê tông", *, parent="", unit="m3", quantity="100.125", rate="1000000"):
    return dict(code=code, parent_code=parent, name=name, unit=unit, quantity=quantity, rate_vnd=rate)


def group(code, name="Kết cấu", *, parent=""):
    return line(code, name, parent=parent, unit="", quantity="", rate="")


def batch(*rows, base=0):
    return dict(key=str(uuid4()), base_version=base, rows=list(rows or (line("BT"),)))


def csv_content(*rows):
    destination = StringIO()
    writer = DictWriter(destination, fieldnames=list(line("BT")), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return destination.getvalue()


class BoqTests(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.path = self.path.removesuffix("/materials") + "/boq"

    def send(self, client, payload, **options):
        return self.http(client, "POST", self.path, payload, **options)

    def save(self, client, payload, **options):
        status, receipt = self.send(client, payload, **options)
        self.assertEqual(201, status, receipt)
        return receipt

    def read(self, client, suffix="", **options):
        status, response = self.http(client, "GET", self.path + suffix, **options)
        self.assertEqual(200, status, response)
        return response

    def test_row_errors_do_not_create_a_version_or_reserve_the_key(self):
        manager = self.user(self.manager)
        first = self.save(manager, batch(line("ORIGINAL")))
        old_detail = self.read(manager, "/1")
        draft = batch(
            group("A"),
            line("A.01", parent="A"),
            line("A.02", parent="A", quantity="1.0001"),
            line("A.03", parent="A", unit="gallon", rate="-1"),
            line("ORPHAN", parent="MISSING"),
            group("C1", parent="C2"),
            group("C2", parent="C1"),
            line("A.01", parent="A"),
            base=1,
        )
        status, response = self.send(manager, draft, base=self.replica)
        self.assertEqual(400, status, response)
        self.assertTrue(response["message"])
        errors = {(error["row"], error["field"], error["code"]) for error in response["errors"]}
        expected = {(3, "quantity", "invalid_quantity"), (4, "unit", "invalid_unit"),
                    (4, "rate_vnd", "invalid_rate"), (5, "parent_code", "missing_parent"),
                    (6, "parent_code", "cycle"), (7, "parent_code", "cycle"), (8, "code", "duplicate_code")}
        self.assertTrue(expected <= errors, response["errors"])
        preview = {field: value for field, value in draft.items() if field != "key"}
        self.assertEqual((400, response), self.http(manager, "POST", self.path + "/preview", preview))
        self.assertEqual([first], self.read(manager)["items"])
        self.assertEqual(old_detail, self.read(manager, "/1", base=self.replica))
        status_path = f"/imports/{draft['key']}"
        self.assertEqual(404, self.http(manager, "GET", self.path + status_path)[0])
        self.assertEqual(404, self.http(manager, "GET", self.path + "/2")[0])

        fixed = self.save(manager, draft | {"rows": draft["rows"][:2]})
        self.assertEqual((2, 2), (fixed["version"], fixed["row_count"]))
        self.assertEqual(fixed, self.read(manager, status_path, base=self.replica))
        self.assertEqual(old_detail, self.read(manager, "/1"))

    def test_preview_matches_import_and_creates_no_baseline(self):
        manager, member = self.user(self.manager), self.user(self.author)
        rows = [group("G"), line("R", parent="G", quantity="0.003", rate="500")]
        preview = dict(base_version=0, rows=rows)
        expected = dict(base_version=0, row_count=2, total_vnd="2")
        self.assertEqual((200, expected), self.http(manager, "POST", self.path + "/preview", preview))
        self.assertEqual((200, expected), self.http(manager, "POST", self.path + "/preview", preview,
                                                    base=self.replica))
        self.assertEqual(403, self.http(member, "POST", self.path + "/preview", preview)[0])
        self.assertEqual(0, self.read(manager)["current_version"])
        self.assertEqual([], self.read(manager)["items"])
        self.assertEqual(404, self.http(manager, "GET", self.path + "/1")[0])

        receipt = self.save(manager, preview | {"key": str(uuid4())})
        self.assertEqual((1, None, 2, "2"), tuple(receipt[field] for field in (
            "version", "previous_version", "row_count", "total_vnd")))
        self.assertEqual(409, self.http(manager, "POST", self.path + "/preview", preview, base=self.replica)[0])

    def test_rejects_unbounded_and_non_exact_inputs(self):
        manager = self.user(self.manager)
        for value in (1, True, "", "0", "-1", "1e3", "1,25", "1000000000", "0.0001"):
            with self.subTest(quantity=value):
                status, response = self.send(manager, batch(line("Q", quantity=value)))
                self.assertEqual(400, status, response)
                self.assertIn((1, "quantity"), {(e["row"], e["field"]) for e in response["errors"]})
        for value in (1, True, "", "-1", "1.0", "1e3", "1000000000000000"):
            with self.subTest(rate_vnd=value):
                status, response = self.send(manager, batch(line("R", rate=value)))
                self.assertEqual(400, status, response)
                self.assertIn((1, "rate_vnd"), {(e["row"], e["field"]) for e in response["errors"]})

        for draft in (batch() | {"rows": []}, batch(*(line(f"R{i}") for i in range(201))),
                      batch() | {"base_version": True}):
            with self.subTest(fields=draft.keys(), size=len(draft["rows"])):
                self.assertEqual(400, self.send(manager, draft)[0])
        self.assertEqual(413, self.send(manager, batch(line("R", "x" * (256 * 1024))))[0])
        self.assertEqual([], self.read(manager)["items"])

    def test_exact_grouped_baseline_totals_and_immutable_version_rows(self):
        manager, member = self.user(self.manager), self.user(self.author)
        first = self.save(manager, batch(
            group("A"),
            line("A.01", "Đổ bê tông móng", parent="A"),
            line("A.02", parent="A", quantity="0.001", rate="500"),
            line("A.03", parent="A", quantity="999999999.999", rate="999999999999999"),
            line("ZERO", unit="ls", quantity="1", rate="0"),
        ))
        self.assertEqual((1, 5, "999999999998999100125001", str(self.manager["account"])),
                         (first["version"], first["row_count"], first["total_vnd"], first["actor_id"]))
        self.assertIsNotNone(datetime.fromisoformat(first["imported_at"]).tzinfo)
        before = self.read(member, "/1", base=self.replica)
        self.assertEqual(first, before["baseline"])
        self.assertIsNone(before["after"])
        actual = [tuple(row[field] for field in (
            "position", "code", "parent_code", "unit", "quantity", "rate_vnd", "amount_vnd"
        )) for row in before["items"]]
        self.assertEqual([
            (1, "A", None, None, None, None, None),
            (2, "A.01", "A", "m3", "100.125", "1000000", "100125000"),
            (3, "A.02", "A", "m3", "0.001", "500", "1"),
            (4, "A.03", "A", "m3", "999999999.999", "999999999999999", "999999999998999000000000"),
            (5, "ZERO", None, "ls", "1.000", "0", "0"),
        ], actual)
        self.assertEqual(5, len({UUID(row["id"]) for row in before["items"]}))
        self.assertEqual("Đổ bê tông móng", before["items"][1]["name"])

        second = self.save(manager, batch(group("A"), line("A.01", "Điều chỉnh móng", parent="A",
                                                          quantity="99.500"), base=1), base=self.replica)
        self.assertEqual((2, 1, "99500000"),
                         (second["version"], second["previous_version"], second["total_vnd"]))
        self.assertEqual([second, first], self.read(member)["items"])
        self.assertEqual(before, self.read(member, "/1"))
        updated = self.read(member, "/2")["items"][1]
        self.assertEqual("Điều chỉnh móng", updated["name"])
        self.assertEqual(before["items"][1]["id"], updated["id"])

        self.save(manager, batch(line("FILL"), base=2))
        for changed in (line("A.01", unit="m2"), group("A.01"), line("A")):
            with self.subTest(changed=changed):
                rejected = dict(base_version=3, rows=[line("FILL"), changed])
                status, result = self.http(manager, "POST", self.path + "/preview", rejected)
                self.assertEqual(400, status, result)
                self.assertIn("unit_changed", [error["code"] for error in result["errors"]])
                self.assertEqual((status, result), self.send(manager, rejected | {"key": str(uuid4())}))
        self.save(manager, batch(group("A"), line("A.01", parent="A"), base=3))
        restored = self.read(member, "/4")["items"]
        self.assertEqual([row["id"] for row in before["items"][:2]], [row["id"] for row in restored])

    def test_version_and_row_cursors_remain_scoped_after_a_new_import(self):
        manager, member = self.user(self.manager), self.user(self.author)
        rows = tuple(line(f"R{i:03}", quantity="125.500", rate="1") for i in range(1, 201))
        first = self.save(manager, batch(*rows))
        second = self.save(manager, batch(line("V2"), base=1))
        self.assertEqual("25200", first["total_vnd"])
        recent = self.read(manager, "?limit=1")
        self.assertEqual([second], recent["items"])
        next_version = "?" + urlencode(dict(limit=1, after=recent["after"]))
        first_page = self.read(manager, "/1")
        self.assertEqual(50, len(first_page["items"]))
        next_rows = "?" + urlencode(dict(after=first_page["after"]))
        third = self.save(manager, batch(line("V3"), base=2), base=self.replica)
        self.assertEqual(3, third["version"])
        older = self.read(manager, next_version, base=self.replica)
        self.assertEqual([first], older["items"])
        self.assertIsNone(older["after"])
        self.assertEqual(3, older["current_version"])
        self.assertEqual(100, len(self.read(manager, "/1?limit=100")["items"]))
        seen = first_page["items"].copy()
        for _ in range(3):
            self.assertTrue(next_rows)
            page = self.read(manager, "/1" + next_rows, base=self.replica)
            self.assertEqual(first, page["baseline"])
            self.assertLessEqual(len(page["items"]), 50)
            seen.extend(page["items"])
            next_rows = "?" + urlencode(dict(after=page["after"])) if page["after"] else ""
        self.assertEqual("", next_rows)
        self.assertEqual(list(range(1, 201)), [row["position"] for row in seen])

        row_cursor = "?" + urlencode(dict(after=first_page["after"]))
        for caller, suffix in ((member, next_version), (member, "/1" + row_cursor),
                               (manager, next_version.replace("limit=1", "limit=2")),
                               (manager, "/2" + row_cursor), (manager, row_cursor),
                               (manager, "?limit=101"), (manager, "/1?limit=0")):
            with self.subTest(suffix=suffix):
                self.assertEqual(400, self.http(caller, "GET", self.path + suffix)[0])

    def test_same_key_replays_original_receipt_and_competing_imports_commit_once(self):
        manager = self.user(self.manager)

        def race(left, right, right_client=manager):
            start = Barrier(2)

            def send(payload, client, origin):
                start.wait(timeout=5)
                return self.send(client, payload, base=origin)

            with ThreadPoolExecutor(max_workers=2) as pool:
                primary = pool.submit(send, left, manager, self.primary)
                replica = pool.submit(send, right, right_client, self.replica)
                return [primary.result(timeout=10), replica.result(timeout=10)]

        original = batch(line("FIRST"))
        duplicate = race(original, original)
        self.assertEqual([201, 201], [status for status, _ in duplicate])
        self.assertEqual(duplicate[0][1], duplicate[1][1])
        original_receipt = duplicate[0][1]
        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s", (self.author["account"],))
        alternate = self.user(self.author)
        competitors = [batch(line("LEFT"), base=1), batch(line("RIGHT"), base=1)]
        outcomes = race(*competitors, right_client=alternate)
        self.assertEqual([201, 409], sorted(status for status, _ in outcomes))
        winner = 0 if outcomes[0][0] == 201 else 1
        winning_receipt = outcomes[winner][1]
        saved = self.read(manager, "/2", base=self.replica)
        self.assertEqual(winning_receipt, saved["baseline"])
        self.assertEqual(competitors[winner]["rows"][0]["code"], saved["items"][0]["code"])
        for index, (client, payload) in enumerate(zip((manager, alternate), competitors, strict=True)):
            status, result = self.http(client, "GET", f"{self.path}/imports/{payload['key']}")
            self.assertEqual(200 if index == winner else 404, status, result)
            if index == winner:
                self.assertEqual(winning_receipt, result)

        self.assertEqual(original_receipt, self.save(manager, original, base=self.replica))
        self.assertEqual(original_receipt, self.read(manager, f"/imports/{original['key']}"))
        self.assertEqual(409, self.send(manager, original | {"base_version": 2})[0])
        self.assertEqual(409, self.send(manager, original | {"rows": [line("DIFFERENT")]})[0])
        self.assertEqual(409, self.send(manager, batch(line("STALE"), base=1))[0])
        self.assertEqual([winning_receipt, original_receipt], self.read(manager)["items"])

    def test_database_failure_rolls_back_identity_rows_snapshot_and_receipt(self):
        manager = self.user(self.manager)
        first = self.save(manager, batch(line("ORIGINAL")))
        attempt = batch(line("FIRST"), line("LAST"), base=1)
        with self.db.transaction():
            self.db.execute("""CREATE FUNCTION test_boq_cancel_tail() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.position = 2 THEN
                        RAISE EXCEPTION 'Synthetic interrupted import' USING ERRCODE = '57014';
                    END IF;
                    RETURN NEW;
                END;
                $$""")
            self.db.execute("REVOKE ALL ON FUNCTION test_boq_cancel_tail() FROM PUBLIC")
            self.db.execute("""CREATE TRIGGER test_boq_cancel_tail BEFORE INSERT ON boq_lines
                FOR EACH ROW EXECUTE FUNCTION test_boq_cancel_tail()""")
        self.assertEqual(503, self.send(manager, attempt, base=self.replica)[0])
        self.assertEqual(1, self.db.execute("SELECT count(*) AS n FROM boq_work_items").fetchone()["n"])
        self.assertEqual(1, self.db.execute("SELECT count(*) AS n FROM boq_lines").fetchone()["n"])
        self.assertEqual([first], self.read(manager)["items"])
        self.assertEqual(404, self.http(manager, "GET", f"{self.path}/imports/{attempt['key']}")[0])
        with self.db.transaction():
            self.db.execute("DROP TRIGGER test_boq_cancel_tail ON boq_lines")
            self.db.execute("DROP FUNCTION test_boq_cancel_tail()")

        saved = self.save(manager, attempt)
        self.assertEqual(2, saved["version"])
        self.assertEqual(["FIRST", "LAST"], [row["code"] for row in self.read(manager, "/2")["items"]])
        self.assertEqual(saved, self.read(manager, f"/imports/{attempt['key']}"))
        with self.assertRaises(errors.InsufficientPrivilege):
            self.runtime.execute("UPDATE boq_lines SET name='khác' WHERE version=1")
        with self.assertRaises(errors.CheckViolation):
            self.db.execute("UPDATE boq_lines SET name='khác' WHERE version=1")

    def test_reads_writes_continuations_and_receipts_check_current_access(self):
        manager, member, outsider = map(self.user, (self.manager, self.author, self.outsider))
        command = batch(line("PRIV-1"), line("PRIV-2"))
        first = self.save(manager, command)
        read = self.read(member)
        self.assertEqual("member", read["role"])
        self.assertEqual(str(self.author["account"]), read["account_id"])
        self.assertEqual([first], read["items"])
        self.assertEqual(first, self.read(member, "/1")["baseline"])
        cursor = self.read(manager, "/1?limit=1")["after"]
        history_path = self.path + "/1?" + urlencode(dict(limit=1, after=cursor))
        receipt_path = f"{self.path}/imports/{command['key']}"
        self.assertEqual(403, self.send(member, command)[0])
        self.assertEqual(403, self.http(member, "GET", receipt_path)[0])

        for path in (self.path, self.path + "/1", receipt_path):
            self.assertEqual(401, self.http(build_opener(), "GET", path)[0])
            self.assertEqual(404, self.http(outsider, "GET", path, base=self.replica)[0])
            self.assertEqual(403, self.http(manager, "GET", path, base=self.replica,
                                           headers={"X-CRM-Account": str(self.author["account"])})[0])
        self.assertEqual(404, self.send(outsider, command)[0])
        self.assertEqual(403, self.send(manager, command,
                                       headers={"X-CRM-Account": str(self.author["account"])})[0])
        self.assertEqual(first, self.read(manager, f"/imports/{command['key']}",
                                         headers={"X-CRM-Account": str(self.manager["account"])}))

        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s", (self.author["account"],))
        self.assertEqual(404, self.http(member, "GET", receipt_path)[0])
        other_project = uuid4()
        self.db.execute("INSERT INTO projects (workspace_id,id,name) VALUES (%s,%s,'Khu vực mẫu khác')",
                        (self.manager["workspace"], other_project))
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                        (self.manager["workspace"], other_project, self.manager["account"]))
        other_path = self.path.replace(str(self.manager["project"]), str(other_project))
        self.assertEqual(404, self.http(manager, "GET", other_path + "/1")[0])
        self.assertEqual(404, self.http(manager, "GET", receipt_path.replace(
            str(self.manager["project"]), str(other_project)))[0])
        self.assertEqual(400, self.http(manager, "GET", history_path.replace(
            str(self.manager["project"]), str(other_project)))[0])

        self.db.execute("UPDATE project_members SET role='member' WHERE project_id=%s AND account_id=%s",
                        (self.manager["project"], self.manager["account"]))
        self.assertEqual(first, self.read(manager, "/1", base=self.replica)["baseline"])
        self.assertEqual(403, self.http(manager, "GET", receipt_path, base=self.replica)[0])
        self.assertEqual(403, self.send(manager, command, base=self.replica)[0])
        self.db.execute("DELETE FROM project_members WHERE project_id=%s AND account_id=%s",
                        (self.manager["project"], self.manager["account"]))
        for path in (self.path, self.path + "/1", history_path, receipt_path):
            self.assertEqual(404, self.http(manager, "GET", path, base=self.replica)[0])
        self.assertEqual(404, self.send(manager, command, base=self.replica)[0])
        self.assertEqual([first], self.read(member)["items"])

    def test_split_body_logout_rotation_and_expiry_deny_before_import_or_preview(self):
        for kind in ("import", "preview"):
            for mode in ("logout", "rotation", "expiry"):
                with self.subTest(kind=kind, mode=mode):
                    manager = self.user(self.manager)
                    payload = batch(line("BODY")) if kind == "import" else dict(
                        base_version=0, rows=[line("BODY")])
                    url = self.path if kind == "import" else self.path + "/preview"
                    with SplitBodyPost(self.primary, url, payload, manager) as request:
                        if mode == "logout":
                            self.assertEqual(200, self.http(manager, "DELETE", "/api/session")[0])
                        elif mode == "rotation":
                            self.user(self.manager)
                        else:
                            self.db.execute(
                                "UPDATE sandbox_sessions SET expires_at=now() WHERE account_id=%s",
                                (self.manager["account"],))
                        status, body = request.finish()
                    self.assertEqual(401, status, body)
                    self.assertEqual({"message": "Vui lòng đăng nhập bằng tài khoản thử nghiệm."}, body)
                    fresh = self.user(self.manager)
                    if kind == "import":
                        self.assertEqual(404, self.http(
                            fresh, "GET", self.path + "/imports/" + payload["key"])[0])
                    self.assertEqual(0, self.db.execute(
                        "SELECT count(*) AS n FROM boq_baselines").fetchone()["n"])

    def restore_manager_membership(self):
        self.db.execute("UPDATE sandbox_credentials SET enabled=true WHERE account_id=%s",
                        (self.manager["account"],))
        self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'manager')
            ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='manager'""",
                        (self.manager["workspace"], self.manager["project"], self.manager["account"]))

    def wait_for_preview(self, manager, preview, blocker, action, message):
        outcome = {}

        def run():
            try:
                outcome["status"], outcome["body"] = self.http(
                    manager, "POST", self.path + "/preview", preview)
            except Exception as error:  # noqa: BLE001 - captured for assertion
                outcome["error"] = error

        worker = Thread(target=run, daemon=True)
        worker.start()
        wait_until_blocked(self.db, blocker.info.backend_pid, message)
        action()
        worker.join(timeout=8)
        self.assertNotIn("error", outcome, str(outcome.get("error")))
        return outcome

    def test_preview_waits_for_membership_then_current_denial_returns_no_private_totals(self):
        preview = dict(base_version=0, rows=[line("PRIV", quantity="2", rate="500")])
        messages = {401: "Vui lòng đăng nhập bằng tài khoản thử nghiệm.",
                    403: "Bạn không có quyền thực hiện thao tác này.",
                    404: "Không tìm thấy hồ sơ hoặc dự án."}
        for scenario, status in (("expiry", 401), ("disabled", 401), ("revoked", 404), ("demoted", 403)):
            with self.subTest(scenario=scenario):
                self.restore_manager_membership()
                manager = self.user(self.manager)
                workspace, project = self.manager["workspace"], self.manager["project"]
                if scenario == "expiry":
                    self.db.execute("""UPDATE sandbox_sessions
                        SET expires_at=clock_timestamp()+make_interval(secs=>2)
                        WHERE account_id=%s""", (self.manager["account"],))
                with held_membership(self.fixture, workspace, project, self.manager["account"]) as blocker:
                    def change(blocker=blocker, scenario=scenario):
                        if scenario == "expiry":
                            wait_until_expired(self.db, self.manager["account"])
                        elif scenario == "disabled":
                            blocker.execute("UPDATE sandbox_credentials SET enabled=false WHERE account_id=%s",
                                            (self.manager["account"],))
                        elif scenario == "revoked":
                            blocker.execute("""DELETE FROM project_members
                                WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                            (workspace, project, self.manager["account"]))
                        else:
                            blocker.execute("""UPDATE project_members SET role='member'
                                WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                            (workspace, project, self.manager["account"]))
                        blocker.execute("COMMIT")

                    outcome = self.wait_for_preview(manager, preview, blocker, change,
                                                    "preview never blocked on the held membership lock")
                self.assertEqual(status, outcome["status"], outcome.get("body"))
                self.assertEqual({"message": messages[status]}, outcome["body"])
                rendered = json.dumps(outcome["body"], ensure_ascii=False)
                for field in ("total_vnd", "row_count", "base_version"):
                    self.assertNotIn(field, rendered)
                self.assertNotIn("1000", rendered)
                self.assertEqual(0, self.db.execute(
                    "SELECT count(*) AS n FROM boq_baselines").fetchone()["n"])

    def test_status_and_history_wait_revocation_denies_without_receipt_or_rows(self):
        manager = self.user(self.manager)
        command = batch(line("RACE", quantity="2", rate="500"))
        self.save(manager, command)
        workspace, project = self.manager["workspace"], self.manager["project"]

        def durable():
            """Baseline rows (including the committed receipt) and item state."""
            return (
                [dict(row) for row in self.db.execute("""SELECT version, previous_version, row_count,
                        total_vnd::text, actor_id, command_key, fingerprint
                    FROM boq_baselines WHERE workspace_id=%s AND project_id=%s
                    ORDER BY version""", (workspace, project)).fetchall()],
                [dict(row) for row in self.db.execute("""SELECT id, code, unit FROM boq_work_items
                    WHERE workspace_id=%s AND project_id=%s ORDER BY code""",
                                                      (workspace, project)).fetchall()],
                [dict(row) for row in self.db.execute("""SELECT version, position, work_item_id,
                        quantity::text, rate_vnd::text, amount_vnd::text FROM boq_lines
                    WHERE workspace_id=%s AND project_id=%s ORDER BY version, position""",
                                                      (workspace, project)).fetchall()],
            )

        before = durable()
        endpoints = (f"/imports/{command['key']}", "")
        for suffix in endpoints:
            with self.subTest(suffix=suffix):
                self.restore_manager_membership()
                manager = self.user(self.manager)
                outcome = {}

                def run():
                    try:
                        outcome["status"], outcome["body"] = self.http(
                            manager, "GET", self.path + suffix)
                    except Exception as error:  # noqa: BLE001 - captured for assertion
                        outcome["error"] = error

                with held_membership(self.fixture, workspace, project, self.manager["account"]) as blocker:
                    worker = Thread(target=run, daemon=True)
                    worker.start()
                    wait_until_blocked(self.db, blocker.info.backend_pid,
                                       "read never blocked on the held membership lock")
                    blocker.execute("""DELETE FROM project_members
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                    (workspace, project, self.manager["account"]))
                    blocker.execute("COMMIT")
                    worker.join(timeout=8)
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(404, outcome["status"], outcome.get("body"))
                self.assertEqual({"message": "Không tìm thấy hồ sơ hoặc dự án."}, outcome["body"])
                self.assertNotIn("total_vnd", json.dumps(outcome["body"], ensure_ascii=False))
                self.assertEqual(before, durable(),
                                 "the denied private read changed baseline/item/receipt state")

    def app(self):
        return App(self.fixture.runtime_dsn, self.fixture.schema, "http://127.0.0.1:8765", token_bytes(32))

    def test_app_body_read_logout_rotation_expiry_deny_before_import_or_preview(self):
        app = self.app()
        for kind in ("import", "preview"):
            for mode in ("logout", "rotation", "expiry"):
                with self.subTest(kind=kind, mode=mode):
                    payload = batch(line("APPBODY")) if kind == "import" else dict(
                        base_version=0, rows=[line("APPBODY")])
                    url = self.path if kind == "import" else self.path + "/preview"
                    with session_token(self.fixture, self.manager["account"]) as token:
                        def invalidate(mode=mode):
                            if mode == "logout":
                                self.db.execute("DELETE FROM sandbox_sessions WHERE account_id=%s",
                                                (self.manager["account"],))
                            elif mode == "rotation":
                                self.db.execute("UPDATE sandbox_sessions SET token_hash=%s WHERE account_id=%s",
                                                (sha256(token_bytes(32)).digest(), self.manager["account"]))
                            else:
                                self.db.execute("UPDATE sandbox_sessions SET expires_at=now()"
                                                " WHERE account_id=%s", (self.manager["account"],))

                        status, body, gate = app_body_read_post(app, url, payload, token, invalidate)
                    self.assertTrue(gate, "application never read the body; body-before-identity gate not exercised")
                    self.assertEqual(401, status, body)
                    self.assertEqual({"message": "Vui lòng đăng nhập bằng tài khoản thử nghiệm."}, body)
                    self.assertEqual(0, self.db.execute(
                        "SELECT count(*) AS n FROM boq_baselines").fetchone()["n"])
                    if kind == "import":
                        fresh = self.user(self.manager)
                        self.assertEqual(404, self.http(
                            fresh, "GET", f"{self.path}/imports/{payload['key']}")[0])

    def test_import_wait_on_project_lock_denies_after_expiry_or_credential_disable(self):
        manager = self.user(self.manager)
        workspace, project, account = (self.manager[field] for field in
                                       ("workspace", "project", "account"))
        for scenario in ("expiry", "disabled"):
            with self.subTest(scenario=scenario):
                self.restore_manager_membership()
                manager = self.user(self.manager)
                payload = batch(line("LOCKED"))
                if scenario == "expiry":
                    self.db.execute("""UPDATE sandbox_sessions
                        SET expires_at=clock_timestamp()+make_interval(secs=>2)
                        WHERE account_id=%s""", (account,))
                outcome = {}

                def run():
                    try:
                        outcome["status"], outcome["body"] = self.send(manager, payload)
                    except Exception as error:  # noqa: BLE001 - captured for assertion
                        outcome["error"] = error

                blocker = self.fixture.migration()
                blocker.execute("BEGIN")
                try:
                    blocker.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || '/' || %s, 4707))",
                        (f"{workspace}/{project}",))
                    worker = Thread(target=run, daemon=True)
                    worker.start()
                    wait_until_blocked(self.db, blocker.info.backend_pid,
                                       "BoQ import never blocked on the held project lock")
                    if scenario == "expiry":
                        wait_until_expired(self.db, account)
                    else:
                        blocker.execute("UPDATE sandbox_credentials SET enabled=false WHERE account_id=%s",
                                        (account,))
                    blocker.execute("COMMIT")
                    worker.join(timeout=8)
                finally:
                    try:
                        blocker.execute("ROLLBACK")
                    except Exception:
                        pass
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(401, outcome["status"], outcome.get("body"))
                self.assertEqual({"message": "Vui lòng đăng nhập bằng tài khoản thử nghiệm."},
                                 outcome.get("body"))
                self.restore_manager_membership()
                self.assertEqual(404, self.http(self.user(self.manager), "GET",
                                                f"{self.path}/imports/{payload['key']}")[0])
                self.assertEqual(0, self.db.execute(
                    "SELECT count(*) AS n FROM boq_baselines").fetchone()["n"])

    def test_detail_and_continuation_reads_wait_then_deny_without_private_rows(self):
        manager = self.user(self.manager)
        command = batch(line("PRIV-1", quantity="2", rate="500"),
                        line("PRIV-2", quantity="3", rate="700"))
        self.save(manager, command)
        cursor = self.read(manager, "/1?limit=1")["after"]
        continuation = "/1?" + urlencode(dict(limit=1, after=cursor))
        workspace, project, account = (self.manager[field] for field in
                                       ("workspace", "project", "account"))

        def durable():
            """Baseline rows (including the committed receipt) and item state."""
            return (
                [dict(row) for row in self.db.execute("""SELECT version, previous_version, row_count,
                        total_vnd::text, actor_id, command_key, fingerprint
                    FROM boq_baselines WHERE workspace_id=%s AND project_id=%s
                    ORDER BY version""", (workspace, project)).fetchall()],
                [dict(row) for row in self.db.execute("""SELECT id, code, unit FROM boq_work_items
                    WHERE workspace_id=%s AND project_id=%s ORDER BY code""",
                                                      (workspace, project)).fetchall()],
                [dict(row) for row in self.db.execute("""SELECT version, position, work_item_id,
                        quantity::text, rate_vnd::text, amount_vnd::text FROM boq_lines
                    WHERE workspace_id=%s AND project_id=%s ORDER BY version, position""",
                                                      (workspace, project)).fetchall()],
            )

        before = durable()
        for suffix in ("/1", continuation):
            with self.subTest(suffix=suffix):
                self.restore_manager_membership()
                manager = self.user(self.manager)
                outcome = {}

                def run():
                    try:
                        outcome["status"], outcome["body"] = self.http(
                            manager, "GET", self.path + suffix)
                    except Exception as error:  # noqa: BLE001 - captured for assertion
                        outcome["error"] = error

                with held_membership(self.fixture, workspace, project, account) as blocker:
                    worker = Thread(target=run, daemon=True)
                    worker.start()
                    wait_until_blocked(self.db, blocker.info.backend_pid,
                                       "BoQ detail read never blocked on the held membership lock")
                    blocker.execute("""DELETE FROM project_members
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                    (workspace, project, account))
                    blocker.execute("COMMIT")
                    worker.join(timeout=8)
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(404, outcome["status"], outcome.get("body"))
                rendered = json.dumps(outcome.get("body"), ensure_ascii=False)
                self.assertEqual({"message": "Không tìm thấy hồ sơ hoặc dự án."}, outcome.get("body"))
                for private in ("PRIV-1", "PRIV-2", "items", "baseline"):
                    self.assertNotIn(private, rendered)
                self.assertEqual(before, durable(),
                                 "the denied private read changed baseline/item/receipt state")

    def test_committed_import_replay_waits_for_current_access(self):
        manager = self.user(self.manager)
        command = batch(line("REPLAY", quantity="2", rate="500"))
        receipt = self.save(manager, command)
        workspace, project, account = (self.manager[field] for field in
                                       ("workspace", "project", "account"))
        outcome = {}

        def run():
            try:
                outcome["status"], outcome["body"] = self.send(manager, command)
            except Exception as error:  # noqa: BLE001 - captured for assertion
                outcome["error"] = error

        with held_membership(self.fixture, workspace, project, account) as blocker:
            worker = Thread(target=run, daemon=True)
            worker.start()
            wait_until_blocked(self.db, blocker.info.backend_pid,
                               "BoQ replay never blocked on the held membership lock")
            blocker.execute("""DELETE FROM project_members
                WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                            (workspace, project, account))
            blocker.execute("COMMIT")
            worker.join(timeout=8)
        self.assertNotIn("error", outcome, str(outcome.get("error")))
        self.assertEqual(404, outcome["status"], outcome.get("body"))
        self.assertEqual({"message": "Không tìm thấy hồ sơ hoặc dự án."}, outcome.get("body"))
        self.assertEqual(1, self.db.execute("SELECT count(*) AS n FROM boq_baselines").fetchone()["n"])
        self.restore_manager_membership()
        self.assertEqual(receipt, self.read(self.user(self.manager), f"/imports/{command['key']}"))

    def test_preview_reads_one_domain_snapshot(self):
        # A preview must read the accepted version and the known unit map from
        # one statement snapshot. Recording the runtime connection proves the
        # domain read cannot be split by a same-project import commit.
        manager = self.user(self.manager)
        self.save(manager, batch(line("KEEP", unit="m3")))
        runtime = self.fixture.runtime()

        class RecordingConnection:
            def __init__(self, inner):
                self.inner, self.statements = inner, []

            def execute(self, sql, params=None):
                self.statements.append(sql)
                return self.inner.execute(sql) if params is None else self.inner.execute(sql, params)

            def transaction(self):
                return self.inner.transaction()

        recorder = RecordingConnection(runtime)
        result = boq.change(recorder, Scope(self.manager["workspace"], self.manager["project"],
                                            self.manager["account"]),
                            dict(base_version=1, rows=[line("KEEP", unit="m3"),
                                                       line("RACE", unit="m2", quantity="1", rate="1000")]),
                            preview=True)
        self.assertEqual({"base_version": 1, "row_count": 2, "total_vnd": "100126000"}, result)
        domain = [sql for sql in recorder.statements
                  if "boq_baselines" in sql or "boq_work_items" in sql]
        self.assertEqual(1, len(domain), domain)
        self.assertIn("boq_baselines", domain[0])
        self.assertIn("boq_work_items", domain[0])

    def test_preview_consistency_with_concurrent_publication(self):
        # Bounded consistency: a preview accepted for version N runs beside a
        # publication of N+1 that fixes a different unit for a new code. The
        # preview may succeed coherently against N or report baseline-changed,
        # but must never report unit_changed from N+1 items it never accepted.
        manager = self.user(self.manager)
        self.save(manager, batch(line("BASE", unit="m3")))
        version = 1
        for index in range(8):
            code = f"R{index}"
            preview = dict(base_version=version, rows=[
                line("BASE", unit="m3"),
                line(code, unit="m2", quantity="1", rate="1000")])
            publication = batch(line("BASE", unit="m3"),
                                line(code, unit="m3", quantity="2", rate="500"), base=version)
            start = Barrier(2)

            def preview_call():
                start.wait(timeout=5)
                return self.http(manager, "POST", self.path + "/preview", preview)

            def publish_call():
                start.wait(timeout=5)
                return self.send(manager, publication)

            with ThreadPoolExecutor(max_workers=2) as pool:
                preview_future = pool.submit(preview_call)
                publish_future = pool.submit(publish_call)
                status, body = preview_future.result(timeout=10)
                published, receipt = publish_future.result(timeout=10)
            self.assertEqual(201, published, receipt)
            self.assertIn(status, (200, 409), body)
            if status == 200:
                self.assertEqual({"base_version": version, "row_count": 2, "total_vnd": "100126000"}, body)
            else:
                self.assertEqual({"message": "Hồ sơ đã thay đổi hoặc mã gửi đã được dùng. Hãy tải lại."}, body)
                self.assertNotIn("errors", body)
            version = receipt["version"]

    def open_boq(self, page, account, **options):
        self.browser_login(page, account, **options)
        page.locator("#open-boq").click()
        expect(page.locator("#workspace")).to_be_visible()
        expect(page.locator("#context")).to_have_text("Công trường A · Mẫu")

    @staticmethod
    def version_button(page, version):
        return page.locator(f'#list button[data-version="{version}"]')

    @staticmethod
    def confirm_preview(page):
        page.locator("#submit").click()
        expect(page.locator("#preview")).to_be_visible()
        return page.locator("#confirm-import")

    def test_browser_desktop_and_mobile_preview_replay_and_read_version_history(self):
        with self.chromium() as browser:
            for index, viewport in enumerate(VIEWPORTS):
                with (self.subTest(viewport=viewport), browser.new_context(viewport=viewport) as manager_context,
                      browser.new_context(viewport=viewport) as member_context):
                    self.browser_flow(manager_context.new_page(), member_context.new_page(), 2 * index)

    def browser_flow(self, manager, member, base):
        first_version, second_version = base + 1, base + 2
        self.open_boq(manager, self.manager)
        self.open_boq(member, self.author, base=self.replica)
        expect(manager.locator("#account")).to_have_text("Quản lý A")
        expect(member.locator("#account")).to_have_text("Hiện trường A")
        expect(member.locator("#editor")).to_be_hidden()
        group_code = f"BR{first_version}"
        task_name = 'Đổ bê tông "mẫu", móng A'
        original = line(group_code + ".01", task_name, parent=group_code)
        fixture = group(group_code), original
        editor = manager.locator("#csv")
        editor.fill(csv_content(fixture[0], original | {"quantity": "1.0001"}))
        manager.locator("#submit").click()
        expect(manager.locator("#row-errors")).to_contain_text("Dòng dữ liệu 2")
        expect(manager.locator("#row-errors")).to_contain_text("Khối lượng")
        expect(self.version_button(manager, first_version)).to_have_count(0)
        editor.fill(csv_content(*fixture))
        confirm = self.confirm_preview(manager)
        expect(manager.locator("#row-errors")).to_be_hidden()
        expect(manager.locator("#preview-summary")).to_contain_text("100.125.000 VND")
        expect(self.version_button(manager, first_version)).to_have_count(0)
        self.assertTrue(manager.evaluate("document.documentElement.scrollWidth <= innerWidth"))

        attempts, receipts = [], []
        failed_refreshes = []
        publish_url = self.primary + self.path

        def lose_receipt_and_refresh(route):
            if route.request.method != "POST":
                if len(attempts) == 2 and not failed_refreshes:
                    failed_refreshes.append(route.request.url)
                    route.abort()
                else:
                    route.continue_()
                return
            attempts.append(route.request.post_data_json)
            result = route.fetch()
            receipts.append((result.status, result.json()))
            if len(attempts) == 1:
                if base == 0:
                    route.abort()
                else:
                    route.fulfill(status=201, content_type="application/json", body="{}")
            else:
                route.fulfill(response=result)

        manager.route(publish_url, lose_receipt_and_refresh)
        confirm.click()
        expect(manager.locator("#retry")).to_be_visible()
        manager.locator("#retry").click()
        expect(manager.locator("#refresh-saved")).to_be_visible()
        expect(manager.locator("#retry")).to_be_hidden()
        manager.locator("#refresh-saved").click()
        expect(manager.locator("#detail-heading")).to_have_text(f"Phiên bản {first_version}")
        expect(editor).to_have_value("")
        manager.unroute(publish_url, lose_receipt_and_refresh)
        self.assertEqual([publish_url], failed_refreshes)
        self.assertEqual(2, len(attempts))
        self.assertEqual(attempts[0], attempts[1])
        self.assertEqual({"base_version": base, "rows": list(fixture)},
                         {field: value for field, value in attempts[0].items() if field != "key"})
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(201, receipts[0][0])
        expect(manager.locator("#rows")).to_contain_text(task_name)

        revised_name = "Điều chỉnh bản móng " + "X" * 100
        editor.fill(csv_content(fixture[0], original | {"name": revised_name, "quantity": "90.500"}))
        self.confirm_preview(manager).click()
        expect(manager.locator("#detail-heading")).to_have_text(f"Phiên bản {second_version}")
        expect(manager.locator("#rows")).to_contain_text(revised_name)
        expect(manager.locator("#summary")).to_contain_text("90.500.000 VND")
        self.assertTrue(manager.evaluate("document.documentElement.scrollWidth <= innerWidth"))

        member.evaluate("""async () => {
            const reload = document.getElementById('reload');
            reload.click();
            // controls() disables every action synchronously while the
            // reload is in flight; wait for that exact state to clear.
            while (reload.disabled) await new Promise(resolve => setTimeout(resolve, 10));
        }""")
        self.version_button(member, first_version).click()
        expect(member.locator("#rows")).to_contain_text(task_name)
        expect(member.locator("#summary")).to_contain_text("100.125.000 VND")
        self.version_button(member, second_version).click()
        expect(member.locator("#rows")).to_contain_text(revised_name)
        self.assertTrue(member.evaluate("document.documentElement.scrollWidth <= innerWidth"))

    def test_browser_requires_explicit_review_after_a_concurrent_import(self):
        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s", (self.author["account"],))
        other_manager = self.user(self.author)
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            page = context.new_page()
            self.open_boq(page, self.manager)
            csv = csv_content(line("DRAFT", "Bản soạn hiện trường"))
            editor = page.locator("#csv")
            editor.fill(csv)
            self.save(other_manager, batch(line("PUBLISHED")), base=self.replica)
            page.locator("#reload").click()
            expect(self.version_button(page, 1)).to_be_visible()
            preview_url = self.primary + self.path + "/preview"
            with page.expect_response(lambda response: response.url == preview_url) as stale_preview:
                page.locator("#submit").click()
            self.assertEqual(409, stale_preview.value.status)
            self.assertEqual(0, stale_preview.value.request.post_data_json["base_version"])
            expect(page.locator("#conflict")).to_be_visible()
            expect(editor).to_have_value(csv)
            page.locator("#latest").click()
            expect(page.locator("#detail-heading")).to_have_text("Phiên bản 1")
            confirm = self.confirm_preview(page)

            self.save(other_manager, batch(line("ANOTHER"), base=1), base=self.replica)
            publish_url = self.primary + self.path
            with page.expect_response(lambda response: response.url == publish_url
                                      and response.request.method == "POST") as stale_import:
                confirm.click()
            self.assertEqual(409, stale_import.value.status)
            stale_command = stale_import.value.request.post_data_json
            self.assertEqual(1, stale_command["base_version"])
            expect(page.locator("#conflict")).to_be_visible()
            expect(editor).to_have_value(csv)
            self.assertEqual(2, self.read(other_manager)["current_version"])

            page.locator("#latest").click()
            expect(page.locator("#detail-heading")).to_have_text("Phiên bản 2")
            expect(editor).to_have_value(csv)
            confirm = self.confirm_preview(page)
            with page.expect_response(lambda response: response.url == publish_url
                                      and response.request.method == "POST") as accepted:
                confirm.click()
            self.assertEqual(201, accepted.value.status)
            actual_command = accepted.value.request.post_data_json
            self.assertNotEqual(stale_command["key"], actual_command["key"])
            self.assertEqual(2, actual_command["base_version"])
            expect(page.locator("#detail-heading")).to_have_text("Phiên bản 3")
            expect(page.locator("#rows")).to_contain_text("Bản soạn hiện trường")

    def test_browser_replaced_manager_session_clears_stale_draft_and_retry(self):
        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s", (self.author["account"],))
        with self.chromium() as browser:
            for retry in (False, True):
                with self.subTest(retry=retry), browser.new_context(viewport=VIEWPORTS[1]) as context:
                    older = context.new_page()
                    self.open_boq(older, self.manager)
                    older.locator("#csv").fill(csv_content(line("STALE-DRAFT")))
                    url = self.primary + self.path + "/preview"
                    action = older.locator("#submit")
                    if retry:
                        confirm = self.confirm_preview(older)
                        url = self.primary + self.path
                        older.route(url, lambda route: route.abort())
                        confirm.click()
                        action = older.locator("#retry")
                        expect(action).to_be_enabled()
                        older.unroute(url)

                    newer = context.new_page()
                    newer.goto(self.primary)
                    expect(newer.locator("#account")).to_have_text("Quản lý A")
                    newer.locator("#logout").click()
                    expect(newer.locator("#login-name")).to_be_visible()
                    self.browser_login(newer, self.author)
                    expect(newer.locator("#account")).to_have_text("Hiện trường A")
                    with older.expect_response(lambda response: response.url == url
                                               and response.request.method == "POST") as denied:
                        action.click()
                    self.assertEqual(403, denied.value.status)
                    expect(older.locator("#workspace")).to_be_hidden()
                    expect(older.locator("#account")).to_be_empty()
                    expect(older.locator("#csv")).to_have_value("")
                    expect(older.locator("#retry")).to_be_hidden()
        self.assertEqual([], self.read(self.user(self.author))["items"])

    def test_browser_membership_revocation_clears_open_baseline(self):
        self.save(self.user(self.manager), batch(line("REVOKE", "Dữ liệu của dự án")))
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            page = context.new_page()
            self.open_boq(page, self.author, base=self.replica)
            expect(page.locator("#rows")).to_contain_text("Dữ liệu của dự án")
            self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.author["account"],))
            with page.expect_response(self.replica + self.path) as denied:
                page.locator("#reload").click()
            self.assertEqual(404, denied.value.status)
            expect(page.locator("#workspace")).to_be_hidden()
            expect(page.locator("#rows")).to_be_empty()
            expect(page.locator("#list")).to_be_empty()


class BoqUpgradeTests(BrowserFixture):
    def setUp(self):
        self.fixture = PostgresFixture(self)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)

    def test_populated_slice_a_preserves_attachment_history_and_receipts_through_boq_upgrade(self):
        fixture = self.fixture
        owner = fixture.owner
        with TemporaryDirectory() as directory:
            for migration in MIGRATIONS.glob("00[1-7]_*.sql"):
                copyfile(migration, Path(directory, migration.name))
            fixture.migrate(Path(directory))
        applied = owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(list(range(1, 8)), [int(row["name"][:3]) for row in applied])
        author, manager, material_commands = historical_material(owner)
        account = dict(account=manager.actor, login="manager-upgrade", password=token_urlsafe(20))
        salt = token_bytes(16)
        owner.execute("""INSERT INTO sandbox_credentials (account_id,login,display_name,salt,verifier)
            VALUES (%s,%s,'Quản lý mẫu',%s,%s)""",
                      (manager.actor, account["login"], salt, password_verifier(account["password"], salt)))

        file_id, dossier_id = uuid4(), uuid4()
        target = (author.workspace, author.project, dossier_id)
        content = "Tệp giả có trước nâng cấp\n".encode()
        digest = sha256(content).digest()
        metadata = dict(filename="bien-ban.txt", media_type="text/plain")
        store = ObjectStore(Path(self.stack.enter_context(TemporaryDirectory())))
        store.put(file_id, content)
        submission = dict(action="submit", key=str(uuid4()), title="Hồ sơ trước nâng cấp", category="drawing",
                          due="2026-12-02", reference="MAU-PREV06", scope="Tầng 1", evidence="Biên bản gốc",
                          file=metadata | {"content": b64encode(content).decode("ascii")})
        decision = dict(action="return", key=str(uuid4()), dossier=str(dossier_id), version=1, reason="Bổ sung")
        canonical_submission = submission | {"file": metadata | {"size": len(content), "sha256": digest.hex()}}
        dossier_commands = ((author, submission, canonical_submission, "submitted", 1, None),
                            (manager, decision, decision, "returned", 2, "submitted"))
        with owner.transaction():
            owner.execute("""INSERT INTO technical_dossiers
                (workspace_id,project_id,id,author_id,title,category,due,state,version,revision)
                VALUES (%s,%s,%s,%s,%s,'drawing','2026-12-02','submitted',1,1)""",
                          (*target, author.actor, submission["title"]))
            owner.execute("""INSERT INTO technical_revisions
                (workspace_id,project_id,dossier_id,revision,reference,scope,evidence,
                 file_id,file_name,file_media_type,file_size,file_sha256)
                VALUES (%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s,%s)""",
                          (*target, submission["reference"], submission["scope"], submission["evidence"],
                           file_id, metadata["filename"], metadata["media_type"], len(content), digest))
            for scope, draft, canonical, state, version, previous in dossier_commands:
                if previous:
                    owner.execute("""UPDATE technical_dossiers SET state=%s,version=%s WHERE id=%s""",
                                  (state, version, dossier_id))
                encoded = json.dumps({field: value for field, value in canonical.items() if field != "key"},
                                     ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
                owner.execute("""INSERT INTO technical_events
                    (workspace_id,project_id,dossier_id,version,revision,author_id,actor_id,previous_state,state,
                     policy_version,reason,command_key,fingerprint) VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,1,%s,%s,%s)""",
                              (*target, version, author.actor, scope.actor, previous, state, draft.get("reason"),
                               draft["key"], sha256(encoded).digest()))

        def snapshot():
            return (historical_snapshot(owner),
                    owner.execute("SELECT * FROM technical_dossiers ORDER BY id").fetchall(),
                    owner.execute("SELECT * FROM technical_revisions ORDER BY dossier_id,revision").fetchall(),
                    owner.execute("SELECT * FROM technical_events ORDER BY dossier_id,version").fetchall())

        before = snapshot()
        fixture.migrate()
        fixture.configure()
        runtime = fixture.runtime()
        self.assertEqual(fixture.runtime_role, runtime.info.user)
        for scope, draft, receipt in material_commands:
            self.assertEqual(receipt, command(runtime, scope, **draft))
        for scope, draft, _, state, version, _ in dossier_commands:
            self.assertEqual(dict(id=dossier_id, state=state, version=version, revision=1),
                             change_dossier(runtime, scope, draft))

        self.primary = self.start(App(fixture.runtime_dsn, fixture.schema, "http://127.0.0.1:8765",
                                      token_bytes(32), object_store=store))
        client = self.user(account)
        project_path = f"/api/workspaces/{manager.workspace}/projects/{manager.project}"
        file_path = f"{project_path}/dossiers/{dossier_id}/revisions/1/files/{file_id}"
        with client.open(self.primary + file_path, timeout=10) as downloaded:
            self.assertEqual(200, downloaded.status)
            self.assertEqual(content, downloaded.read())
        import_path = project_path + "/boq"
        draft = batch(line("UPGRADE", quantity="12.500"))
        status, result = self.http(client, "POST", import_path, draft)
        self.assertEqual(201, status, result)
        self.assertEqual((1, "12500000"), (result["version"], result["total_vnd"]))
        self.assertEqual(before, snapshot())
        after = owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(applied, after[:7])
        self.assertEqual(["008_work_breakdown_boq.sql", "009_construction_schedule.sql",
                          "010_daily_diary.sql", "011_installed_quantities.sql",
                          "012_counterparties_agreements.sql", "013_allowances_purchases.sql",
                          "014_deliveries_stock.sql", "015_site_attendance.sql",
                          "016_certification.sql", "017_claims_advances.sql",
                          "018_payables.sql", "019_budget_cashflow.sql",
                          "020_successor_debit.sql", "021_claim_list_indexes.sql",
                          "022_payable_adjustment_approval.sql", "023_allowance_approval.sql"],
                         [row["name"] for row in after[7:]])
        fixture.migrate()
        fixture.configure()
        validate_runtime(runtime, fixture.schema)
        self.assertEqual((201, result), self.http(client, "POST", import_path, draft))
        self.assertEqual(before, snapshot())
        self.assertEqual(after, owner.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall())
