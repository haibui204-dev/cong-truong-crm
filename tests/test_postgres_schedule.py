"""Synthetic scheduling history, scope and write recovery on PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import copy
from datetime import datetime
from hashlib import sha256
from http.cookiejar import CookieJar
import json
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
from urllib.request import HTTPCookieProcessor, build_opener
from uuid import uuid4

from psycopg import errors

from foundation.browser_app import App, password_verifier
from foundation.migrate import MIGRATIONS
from foundation.runtime_roles import validate_runtime
from postgres_fixture import (PostgresFixture, SplitBodyPost, app_body_read_post, held_membership,
                              historical_material, historical_snapshot, session_token,
                              wait_until_blocked, wait_until_expired)
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture


def boq_line(code, *, group=False):
    return dict(code=code, parent_code="", name="Hạng mục " + code,
                unit="" if group else "m3", quantity="" if group else "10.125",
                rate_vnd="" if group else "1000")


def item(title="Thi công móng", *, kind="task", boq_id=None, predecessors=(),
         start="2026-12-01", finish="2026-12-03"):
    return dict(id=str(uuid4()), title=title, kind=kind, boq_item_id=boq_id,
                predecessor_ids=list(predecessors), start_on=start, finish_on=finish)


def baseline(boq_version, *items):
    return dict(key=str(uuid4()), base_revision=0, boq_version=boq_version, items=list(items))


def move(row, start, finish):
    return dict(id=row["id"], start_on=start, finish_on=finish)


def revision(base, *dates):
    return dict(key=str(uuid4()), base_revision=base, items=list(dates))


def by_id(snapshot):
    return {row["id"]: row for row in snapshot["items"]}


class ScheduleTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.path = self.project_path + "/schedule"

    def publish_boq(self, manager, *rows, base_version=0, project_path=None):
        path = (project_path or self.project_path) + "/boq"
        status, receipt = self.http(manager, "POST", path, dict(
            key=str(uuid4()), base_version=base_version, rows=list(rows)))
        self.assertEqual(201, status, receipt)
        status, detail = self.http(manager, "GET", f"{path}/{receipt['version']}")
        self.assertEqual(200, status, detail)
        return receipt["version"], {row["code"]: row["id"] for row in detail["items"]}

    def send(self, caller, payload, **options):
        return self.http(caller, "POST", self.path, payload, **options)

    def save(self, caller, payload, **options):
        status, receipt = self.send(caller, payload, **options)
        self.assertEqual(201, status, receipt)
        return receipt

    def read(self, caller, suffix="", **options):
        status, response = self.http(caller, "GET", self.path + suffix, **options)
        self.assertEqual(200, status, response)
        return response

    def assert_invalid(self, manager, payload):
        status, error = self.send(manager, payload, base=self.replica)
        self.assertEqual(400, status, error)
        self.assertTrue(error["message"])
        self.assertEqual(404, self.http(manager, "GET", self.path + "/commands/" + payload["key"])[0])

    def test_baseline_links_and_earlier_dates_survive_revisions_and_a_new_boq(self):
        manager, member = map(self.user, (self.manager, self.author))
        empty = self.read(member, base=self.replica)
        self.assertEqual(("member", "Công trường A · Mẫu", str(self.author["account"]), 0, 0, None, []),
                         tuple(empty[field] for field in (
                             "role", "project_name", "account_id", "current_revision", "current_boq_version",
                             "revision", "items")))

        version, ids = self.publish_boq(manager, boq_line("MONG"))
        foundation = item(boq_id=ids["MONG"])
        milestone = item("Nghiệm thu móng", kind="milestone", predecessors=[foundation["id"]],
                         start="2026-12-03", finish="2026-12-03")
        draft = baseline(version, foundation, milestone)
        first = self.save(manager, draft)
        self.assertEqual((1, 1, str(self.manager["account"])),
                         tuple(first[field] for field in ("revision", "boq_version", "actor_id")))
        self.assertIsNotNone(datetime.fromisoformat(first["created_at"]).tzinfo)
        original = self.read(member, "/1")
        baseline_rows = by_id(original)
        self.assertEqual(foundation | dict(boq_code="MONG", baseline_start_on="2026-12-01",
                                          baseline_finish_on="2026-12-03", start_delta_days=0,
                                          finish_delta_days=0), baseline_rows[foundation["id"]])
        self.assertEqual(milestone | dict(boq_code=None, baseline_start_on="2026-12-03",
                                         baseline_finish_on="2026-12-03", start_delta_days=0,
                                         finish_delta_days=0), baseline_rows[milestone["id"]])

        self.publish_boq(manager, boq_line("THAN"), base_version=version)
        next_draft = revision(1, move(foundation, "2026-11-30", "2026-12-05"),
                              move(milestone, "2026-12-05", "2026-12-05"))
        second = self.save(manager, next_draft, base=self.replica)
        current = self.read(member)
        self.assertEqual((2, 2, 2, 1), tuple(current[field] for field in (
            "current_revision", "current_boq_version", "revision", "boq_version")))
        self.assertEqual(second, {field: current[field] for field in second})
        self.assertEqual({
            foundation["id"]: baseline_rows[foundation["id"]] | dict(
                start_on="2026-11-30", finish_on="2026-12-05", start_delta_days=-1, finish_delta_days=2),
            milestone["id"]: baseline_rows[milestone["id"]] | dict(
                start_on="2026-12-05", finish_on="2026-12-05", start_delta_days=2, finish_delta_days=2),
        }, by_id(current))
        self.assertEqual(original | {"current_revision": 2, "current_boq_version": 2},
                         self.read(member, "/1", base=self.replica))
        self.assertEqual(404, self.http(member, "GET", self.path + "/3")[0])
        self.assertEqual(409, self.send(manager, baseline(2, item()))[0])
        self.assertEqual(first, self.save(manager, draft, base=self.replica))

    def test_invalid_graph_dates_and_revisions_leave_no_partial_plan_or_receipt(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("VALID"))
        predecessor = item(start="2026-12-03", finish="2026-12-03")
        successor = item(kind="milestone", predecessors=[predecessor["id"]],
                         start="2026-12-03", finish="2026-12-03")
        invalid_rows = (
            (predecessor | {"predecessor_ids": [successor["id"]]}, successor),
            (predecessor | {"predecessor_ids": [predecessor["id"]]}, successor),
            (predecessor, successor | {"predecessor_ids": [predecessor["id"]] * 2}),
            (predecessor, successor | {"predecessor_ids": [str(uuid4())]}),
            (predecessor, successor | {"start_on": "2026-12-02", "finish_on": "2026-12-02"}),
            (predecessor, successor | {"finish_on": "2026-12-04"}),
            (predecessor, successor | {"start_on": "2026-12-04"}),
            (predecessor, successor | {"kind": ["task"]}),
            (predecessor, predecessor),
            (predecessor | {"start_on": "20261203"}, successor),
            (predecessor | {"start_on": "2026-02-29"}, successor),
            (predecessor | {"title": "x" * 151}, successor),
            (predecessor | {"predecessor_ids": [str(uuid4()) for _ in range(11)]}, successor),
            tuple(item() for _ in range(101)),
            (),
        )
        intent = baseline(version, predecessor, successor)
        for index, rows in enumerate(invalid_rows, 1):
            with self.subTest(case=index):
                self.assert_invalid(manager, intent | {"items": list(rows)})
        empty = self.read(manager)
        self.assertEqual((0, []), (empty["current_revision"], empty["items"]))
        self.assertEqual(1, self.save(manager, intent)["revision"])

        original = self.read(manager)
        left = move(predecessor, "2026-12-04", "2026-12-04")
        right = move(successor, "2026-12-04", "2026-12-04")
        revised = revision(1, left, right)
        for rows in ((left,), (left, left), (left, right, item()),
                     (left, right | {"title": "Không thể đổi tên"}),
                     (left, right | {"boq_item_id": str(uuid4())}),
                     (left, right | {"predecessor_ids": []}),
                     (left, right | {"id": str(uuid4())}),
                     (left, right | {"start_on": "2026-12-03", "finish_on": "2026-12-03"}),
                     (left, right | {"finish_on": "2026-12-05"})):
            with self.subTest(rows=rows):
                self.assert_invalid(manager, revised | {"items": list(rows)})
        self.assertEqual(original, self.read(manager))
        self.assertEqual(2, self.save(manager, revised)["revision"])

    def test_boq_reference_checks_the_selected_published_version_and_project(self):
        manager = self.user(self.manager)
        self.assert_invalid(manager, baseline(1, item()))
        older, old = self.publish_boq(manager, boq_line("OLD"), boq_line("GROUP", group=True))
        newer, new = self.publish_boq(manager, boq_line("NEW"), base_version=older)
        workspace, account = (self.manager[field] for field in ("workspace", "account"))
        other_project = uuid4()
        self.db.execute("INSERT INTO projects VALUES (%s,%s,'Công trường riêng')", (workspace, other_project))
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                        (workspace, other_project, account))
        _, other = self.publish_boq(manager, boq_line("OTHER"),
                                    project_path=f"/api/workspaces/{workspace}/projects/{other_project}")
        for version, linked in ((older, new["NEW"]), (newer, old["OLD"]), (newer, other["OTHER"])):
            with self.subTest(version=version, linked=linked):
                self.assert_invalid(manager, baseline(version, item(boq_id=linked)))
        draft = baseline(older, item(boq_id=old["OLD"]), item(boq_id=old["GROUP"]))
        self.assertEqual(older, self.save(manager, draft)["boq_version"])
        self.assertEqual({"OLD", "GROUP"}, {row["boq_code"] for row in self.read(manager)["items"]})

    def test_current_membership_account_and_manager_authority_cover_reads_writes_and_receipts(self):
        manager, member, outsider = map(self.user, (self.manager, self.author, self.outsider))
        version, _ = self.publish_boq(manager, boq_line("A"))
        draft = baseline(version, item())
        saved = self.save(manager, draft)
        receipt_path = f"/commands/{draft['key']}"
        endpoints = [self.path + suffix for suffix in ("", "/1", receipt_path)]
        for path in endpoints:
            with self.subTest(path=path):
                self.assertEqual(401, self.http(build_opener(), "GET", path)[0])
                self.assertEqual(404, self.http(outsider, "GET", path, base=self.replica)[0])
                self.assertEqual(403, self.http(manager, "GET", path, base=self.replica,
                                               headers={"X-CRM-Account": str(self.author["account"])})[0])
        self.assertEqual(404, self.send(outsider, draft)[0])
        self.assertEqual(403, self.send(member, draft, base=self.replica)[0])
        self.assertEqual(403, self.http(member, "GET", self.path + receipt_path)[0])
        self.assertEqual(403, self.send(manager, draft, origin="https://example.invalid")[0])
        self.assertEqual(403, self.send(manager, draft, headers={"X-CRM-Account": str(self.author["account"])})[0])
        self.assertEqual(saved, self.read(manager, receipt_path, base=self.replica))
        self.assertEqual(1, self.read(member, "/1")["revision"])

        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s", (self.author["account"],))
        self.assertEqual(404, self.http(member, "GET", self.path + receipt_path)[0])
        self.db.execute("UPDATE project_members SET role='member' WHERE account_id=%s", (self.manager["account"],))
        self.assertEqual(1, self.read(manager, "/1", base=self.replica)["revision"])
        self.assertEqual(403, self.http(manager, "GET", self.path + receipt_path, base=self.replica)[0])
        self.assertEqual(403, self.send(manager, draft, base=self.replica)[0])
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.manager["account"],))
        for path in endpoints:
            self.assertEqual(404, self.http(manager, "GET", path, base=self.replica)[0])
        self.assertEqual(404, self.send(manager, draft, base=self.replica)[0])
        self.assertEqual(1, self.read(member)["revision"])
        self.db.execute("UPDATE sandbox_credentials SET enabled=false WHERE account_id=%s", (self.author["account"],))
        for path in endpoints:
            self.assertEqual(401, self.http(member, "GET", path, base=self.replica)[0])
        self.assertEqual(401, self.send(member, draft, base=self.replica)[0])

    def restore_membership(self, role="manager"):
        account = self.manager["account"]
        self.db.execute("UPDATE sandbox_credentials SET enabled=true WHERE account_id=%s", (account,))
        self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,%s)
            ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role=EXCLUDED.role""",
                        (self.manager["workspace"], self.manager["project"], account, role))

    def test_split_body_logout_rotation_and_expiry_deny_before_publish(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("SPLIT"))
        for mode in ("logout", "rotation", "expiry"):
            with self.subTest(mode=mode):
                manager = self.user(self.manager)
                payload = baseline(version, item())
                with SplitBodyPost(self.primary, self.path, payload, manager) as request:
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
                self.assertEqual(404, self.http(
                    fresh, "GET", self.path + "/commands/" + payload["key"])[0])
                self.assertEqual(0, self.db.execute(
                    "SELECT count(*) AS n FROM schedule_revisions").fetchone()["n"])

    def test_read_membership_wait_expiry_and_revocation_deny_without_schedule(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("READ"))
        self.save(manager, baseline(version, item(title="Công việc riêng tư")))
        workspace, project, account = (self.manager[field] for field in
                                       ("workspace", "project", "account"))
        for scenario, status in (("expiry", 401), ("revoked", 404)):
            with self.subTest(scenario=scenario):
                self.restore_membership()
                manager = self.user(self.manager)
                if scenario == "expiry":
                    self.db.execute("""UPDATE sandbox_sessions
                        SET expires_at=clock_timestamp()+make_interval(secs=>2)
                        WHERE account_id=%s""", (account,))
                outcome = {}

                def run():
                    try:
                        outcome["status"], outcome["body"] = self.http(manager, "GET", self.path)
                    except Exception as error:  # noqa: BLE001 - captured for assertion
                        outcome["error"] = error

                with held_membership(self.fixture, workspace, project, account) as blocker:
                    worker = Thread(target=run, daemon=True)
                    worker.start()
                    wait_until_blocked(self.db, blocker.info.backend_pid,
                                       "schedule read never blocked on the held membership lock")
                    if scenario == "expiry":
                        wait_until_expired(self.db, account)
                    else:
                        blocker.execute("""DELETE FROM project_members
                            WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                        (workspace, project, account))
                    blocker.execute("COMMIT")
                    worker.join(timeout=8)
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(status, outcome["status"], outcome.get("body"))
                self.assertNotIn("Công việc riêng tư", json.dumps(outcome.get("body"), ensure_ascii=False))
                self.assertEqual(1, self.db.execute(
                    "SELECT count(*) AS n FROM schedule_revisions").fetchone()["n"])

    def test_publish_wait_on_project_lock_denies_after_expiry_or_credential_disable(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("WAIT"))
        workspace, project, account = (self.manager[field] for field in
                                       ("workspace", "project", "account"))
        for scenario in ("expiry", "disabled"):
            with self.subTest(scenario=scenario):
                self.restore_membership()
                manager = self.user(self.manager)
                payload = baseline(version, item(title="Bản chờ khóa"))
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
                        "SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || '/' || %s, 4708))",
                        (f"{workspace}/{project}",))
                    worker = Thread(target=run, daemon=True)
                    worker.start()
                    wait_until_blocked(self.db, blocker.info.backend_pid,
                                       "schedule publish never blocked on the held project lock")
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
                self.restore_membership()
                self.assertEqual(404, self.http(self.user(self.manager), "GET",
                                                f"{self.path}/commands/{payload['key']}")[0])
                self.assertEqual(0, self.db.execute(
                    "SELECT count(*) AS n FROM schedule_revisions").fetchone()["n"])

    def app(self):
        return App(self.fixture.runtime_dsn, self.fixture.schema, "http://127.0.0.1:8765", token_bytes(32))

    def test_app_body_read_logout_rotation_expiry_deny_before_publish(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("APPBODY"))
        app = self.app()
        before = self.db.execute("SELECT count(*) AS n FROM schedule_revisions").fetchone()["n"]
        for mode in ("logout", "rotation", "expiry"):
            with self.subTest(mode=mode):
                payload = baseline(version, item())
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

                    status, body, gate = app_body_read_post(app, self.path, payload, token, invalidate)
                self.assertTrue(gate, "application never read the body; body-before-identity gate not exercised")
                self.assertEqual(401, status, body)
                self.assertEqual({"message": "Vui lòng đăng nhập bằng tài khoản thử nghiệm."}, body)
                self.assertEqual(before, self.db.execute(
                    "SELECT count(*) AS n FROM schedule_revisions").fetchone()["n"])
                fresh = self.user(self.manager)
                self.assertEqual(404, self.http(
                    fresh, "GET", f"{self.path}/commands/{payload['key']}")[0])

    def test_historical_and_receipt_reads_wait_then_deny_without_private_content(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("WAITREAD"))
        first = item(title="Công việc riêng tư")
        self.save(manager, baseline(version, first))
        second = dict(key=str(uuid4()), base_revision=1,
                      items=[move(first, "2026-12-01", "2026-12-05")])
        self.save(manager, second)
        workspace, project, account = (self.manager[field] for field in
                                       ("workspace", "project", "account"))
        for suffix in ("/1", f"/commands/{second['key']}"):
            with self.subTest(suffix=suffix):
                self.restore_membership()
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
                                       "schedule read never blocked on the held membership lock")
                    blocker.execute("""DELETE FROM project_members
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                    (workspace, project, account))
                    blocker.execute("COMMIT")
                    worker.join(timeout=8)
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(404, outcome["status"], outcome.get("body"))
                self.assertEqual({"message": "Không tìm thấy hồ sơ hoặc dự án."}, outcome.get("body"))
                rendered = json.dumps(outcome.get("body"), ensure_ascii=False)
                for private in ("Công việc riêng tư", "items", "revision", "boq_version"):
                    self.assertNotIn(private, rendered)
        self.assertEqual(2, self.db.execute(
            "SELECT count(*) AS n FROM schedule_revisions").fetchone()["n"])

    def test_committed_replay_waits_for_current_access(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("REPLAY"))
        command = baseline(version, item())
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
                               "schedule replay never blocked on the held membership lock")
            blocker.execute("""UPDATE project_members SET role='member'
                WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                            (workspace, project, account))
            blocker.execute("COMMIT")
            worker.join(timeout=8)
        self.assertNotIn("error", outcome, str(outcome.get("error")))
        self.assertEqual(403, outcome["status"], outcome.get("body"))
        self.assertEqual({"message": "Bạn không có quyền thực hiện thao tác này."}, outcome.get("body"))
        self.assertEqual(1, self.db.execute("SELECT count(*) AS n FROM schedule_revisions").fetchone()["n"])
        self.restore_membership()
        self.assertEqual(receipt, self.read(self.user(self.manager), f"/commands/{command['key']}"))

    def test_duplicate_and_competing_writes_across_replicas_produce_single_committed_revisions(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("TEST"))
        root = item()
        initial = baseline(version, root)
        cursor_key = token_bytes(32).hex()
        _, primary_url = self.start_process(self.fixture, cursor_key)
        _, replica_url = self.start_process(self.fixture, cursor_key)

        def race(left, right, right_client):
            start = Barrier(2)

            def send(payload, caller, origin):
                start.wait(timeout=5)
                return self.send(caller, payload, base=origin)

            with ThreadPoolExecutor(max_workers=2) as pool:
                primary = pool.submit(send, left, manager, primary_url)
                replica = pool.submit(send, right, right_client, replica_url)
                return primary.result(timeout=10), replica.result(timeout=10)

        # A second login would replace the account's only valid session.
        primary_jar = next(handler.cookiejar for handler in manager.handlers
                           if isinstance(handler, HTTPCookieProcessor))
        replica_jar = CookieJar()
        for cookie in primary_jar:
            replica_jar.set_cookie(copy(cookie))
        replica_client = build_opener(HTTPCookieProcessor(replica_jar))
        duplicates = race(initial, initial, replica_client)
        self.assertEqual(201, duplicates[0][0], duplicates)
        self.assertEqual(duplicates[0], duplicates[1])
        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s", (self.author["account"],))
        second_manager = self.user(self.author)
        candidates = (revision(1, move(root, "2026-12-01", "2026-12-05")),
                      revision(1, move(root, "2026-12-01", "2026-12-08")))
        outcomes = race(*candidates, second_manager)
        self.assertEqual([201, 409], sorted(status for status, _ in outcomes))
        winner = 0 if outcomes[0][0] == 201 else 1
        self.assertEqual(candidates[winner]["items"][0]["finish_on"], self.read(manager)["items"][0]["finish_on"])
        for index, caller in enumerate((manager, second_manager)):
            path = f"{self.path}/commands/{candidates[index]['key']}"
            result = self.http(caller, "GET", path, base=self.replica)
            if index == winner:
                self.assertEqual((200, outcomes[winner][1]), result)
                self.assertEqual(result[1], self.save(caller, candidates[index]))
            else:
                self.assertEqual(404, result[0])
        self.assertEqual(409, self.send(manager, initial | {"items": [root | {"title": "Tên khác"}]})[0])
        self.assertEqual(duplicates[0][1], self.save(manager, initial, base=self.replica))
        self.assertEqual(2, self.read(manager)["current_revision"])

    def test_database_failure_rolls_back_all_rows_and_same_key_recovers(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("ROLLBACK"))
        foundation = item()
        milestone = item(kind="milestone", predecessors=[foundation["id"]],
                         start="2026-12-03", finish="2026-12-03")
        draft = baseline(version, foundation, milestone)
        with self.db.transaction():
            self.db.execute("""CREATE FUNCTION test_schedule_cancel() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.finish_on = DATE '2026-12-03' AND NEW.start_on = NEW.finish_on THEN
                        RAISE EXCEPTION 'Synthetic interrupted schedule' USING ERRCODE = '57014';
                    END IF;
                    RETURN NEW;
                END;
                $$""")
            self.db.execute("REVOKE ALL ON FUNCTION test_schedule_cancel() FROM PUBLIC")
            self.db.execute("""CREATE TRIGGER test_schedule_cancel BEFORE INSERT ON schedule_dates
                FOR EACH ROW EXECUTE FUNCTION test_schedule_cancel()""")
        self.assertEqual(503, self.send(manager, draft, base=self.replica)[0])
        for table in ("schedule_revisions", "schedule_items", "schedule_dates", "schedule_dependencies"):
            self.assertEqual(0, self.db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"], table)
        path = f"/commands/{draft['key']}"
        self.assertEqual(404, self.http(manager, "GET", self.path + path)[0])
        with self.db.transaction():
            self.db.execute("DROP TRIGGER test_schedule_cancel ON schedule_dates")
            self.db.execute("DROP FUNCTION test_schedule_cancel()")
        first = self.save(manager, draft, base=self.replica)
        self.assertEqual(first, self.read(manager, path))
        self.assertEqual({foundation["id"], milestone["id"]}, set(by_id(self.read(manager))))

    def test_database_seals_baselines_and_rejects_incomplete_revisions(self):
        manager = self.user(self.manager)
        version, _ = self.publish_boq(manager, boq_line("TEST"))
        foundation = item()
        milestone = item(kind="milestone", predecessors=[foundation["id"]],
                         start="2026-12-03", finish="2026-12-03")
        self.save(manager, baseline(version, foundation, milestone))
        original = self.read(manager)
        for statement in ("UPDATE schedule_revisions SET boq_version=boq_version",
                          "UPDATE schedule_items SET title='Khác'",
                          "UPDATE schedule_dates SET finish_on=finish_on",
                          "DELETE FROM schedule_dependencies"):
            for db, error in ((self.runtime, errors.InsufficientPrivilege), (self.db, errors.CheckViolation)):
                with self.subTest(statement=statement, role=db.info.user), self.assertRaises(error), db.transaction():
                    db.execute(statement)

        with self.assertRaises(errors.CheckViolation), self.runtime.transaction():
            self.runtime.execute("""INSERT INTO schedule_revisions
                (workspace_id,project_id,revision,previous_revision,boq_version,item_count,actor_id,command_key,
                 fingerprint) SELECT workspace_id,project_id,2,1,boq_version,item_count,actor_id,%s,fingerprint
                FROM schedule_revisions WHERE revision=1""", (uuid4(),))
            self.runtime.execute("""INSERT INTO schedule_dates
                (workspace_id,project_id,revision,item_id,start_on,finish_on)
                SELECT workspace_id,project_id,2,item_id,start_on,finish_on FROM schedule_dates
                WHERE revision=1 AND item_id=%s""", (foundation["id"],))
        self.assertEqual(original, self.read(manager))


class ScheduleUpgradeTests(BrowserFixture):
    def setUp(self):
        self.fixture = PostgresFixture(self)
        self.stack = self.enterContext(ExitStack())

    def test_existing_boq_and_material_history_survive_upgrade_and_schedule_can_use_old_ids(self):
        fixture, db = self.fixture, self.fixture.owner
        with TemporaryDirectory() as directory:
            for migration in MIGRATIONS.glob("00[1-8]_*.sql"):
                copyfile(migration, Path(directory, migration.name))
            fixture.migrate(Path(directory))
        old_migrations = db.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(list(range(1, 9)), [int(row["name"][:3]) for row in old_migrations])
        _, scope, _ = historical_material(db)
        manager = dict(login="quan-ly-truoc-nang-cap", password=token_urlsafe(20))
        salt = token_bytes(16)
        db.execute("""INSERT INTO sandbox_credentials (account_id,login,display_name,salt,verifier)
            VALUES (%s,%s,'Quản lý mẫu',%s,%s)""",
                   (scope.actor, manager["login"], salt, password_verifier(manager["password"], salt)))

        project = (scope.workspace, scope.project)
        work_id, key = uuid4(), uuid4()
        original_boq = dict(key=str(key), base_version=0, rows=[boq_line("MONG")])
        fingerprint = sha256(json.dumps([0, original_boq["rows"]], sort_keys=True,
                                        separators=(",", ":")).encode("ascii")).digest()
        # Populate the pre-upgrade BoQ format before schedule tables or grants exist.
        with db.transaction():
            db.execute("INSERT INTO boq_work_items (workspace_id,project_id,id,code,unit) VALUES (%s,%s,%s,'MONG','m3')",
                       (*project, work_id))
            db.execute("""INSERT INTO boq_lines (workspace_id,project_id,version,row_count,position,work_item_id,
                name,unit,quantity,rate_vnd) VALUES (%s,%s,1,1,1,%s,'Hạng mục MONG','m3',10.125,1000)""",
                       (*project, work_id))
            db.execute("""INSERT INTO boq_baselines (workspace_id,project_id,version,row_count,total_vnd,actor_id,
                command_key,fingerprint) VALUES (%s,%s,1,1,10125,%s,%s,%s)""",
                       (*project, scope.actor, key, fingerprint))

        def old_history():
            return (
                historical_snapshot(db),
                db.execute("SELECT * FROM boq_baselines ORDER BY version").fetchall(),
                db.execute("SELECT * FROM boq_work_items ORDER BY id").fetchall(),
                db.execute("SELECT * FROM boq_lines ORDER BY version,position").fetchall(),
            )

        before = old_history()
        fixture.migrate()
        fixture.configure()
        after = db.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(old_migrations, after[:8])
        self.assertEqual(["009_construction_schedule.sql", "010_daily_diary.sql",
                          "011_installed_quantities.sql", "012_counterparties_agreements.sql",
                          "013_allowances_purchases.sql", "014_deliveries_stock.sql",
                          "015_site_attendance.sql", "016_certification.sql",
                          "017_claims_advances.sql", "018_payables.sql",
                          "019_budget_cashflow.sql", "020_successor_debit.sql", "021_claim_list_indexes.sql",
                          "022_payable_adjustment_approval.sql", "023_allowance_approval.sql"],
                         [row["name"] for row in after[8:]])
        validate_runtime(fixture.runtime(), fixture.schema)
        self.primary = self.start(App(fixture.runtime_dsn, fixture.schema, "http://127.0.0.1:8765",
                                      token_bytes(32)))
        client = self.user(manager)
        path = f"/api/workspaces/{scope.workspace}/projects/{scope.project}"
        code, context = self.http(client, "GET", path + "/schedule")
        self.assertEqual(200, code, context)
        self.assertEqual((0, 1, []), (context["current_revision"], context["current_boq_version"], context["items"]))
        status, old_receipt = self.http(client, "GET", f"{path}/boq/imports/{key}")
        self.assertEqual(200, status, old_receipt)
        self.assertEqual((1, "10125"), (old_receipt["version"], old_receipt["total_vnd"]))
        self.assertEqual((201, old_receipt), self.http(client, "POST", path + "/boq", original_boq))

        original = baseline(1, item(boq_id=str(work_id)))
        status, schedule = self.http(client, "POST", path + "/schedule", original)
        self.assertEqual(201, status, schedule)
        self.assertEqual((1, 1), (schedule["revision"], schedule["boq_version"]))
        fixture.migrate()
        fixture.configure()
        self.assertEqual((201, schedule), self.http(client, "POST", path + "/schedule", original))
        self.assertEqual(before, old_history())
        self.assertEqual(after, db.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall())
