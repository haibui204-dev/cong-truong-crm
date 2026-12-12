"""Row 17: site attendance — record, duplicate refusal, correction and bounds."""
from datetime import timedelta
from urllib.request import urlopen
from uuid import uuid4

from psycopg import errors

from foundation import attendance
from foundation.material_requests import MaterialError, Scope
from foundation.progress import business_today
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture


class AttendanceTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.attendance_path = self.project_path + "/attendance"
        self.today = business_today()
        self.yesterday = self.today - timedelta(days=1)
        self.day = str(self.yesterday)

    # --- fixture helpers -------------------------------------------------
    def record_payload(self, day, crew, member, hours, *, role="Thợ hàn", key=None):
        return dict(action="record", key=key or str(uuid4()), business_date=day,
                    crew=crew, member=member, role=role, hours=hours)

    def record(self, client, day, crew, member, hours, *, role="Thợ hàn", key=None):
        return self.http(client, "POST", self.attendance_path,
                         self.record_payload(day, crew, member, hours, role=role, key=key))

    def correct_payload(self, entry_id, version, hours, *, role="Thợ hàn", reason="Sửa giờ làm",
                        key=None):
        return dict(action="correct", key=key or str(uuid4()), entry_id=entry_id,
                    expected_version=version, role=role, hours=hours, reason=reason)

    def correct(self, client, entry_id, version, hours, **fields):
        return self.http(client, "POST", self.attendance_path,
                         self.correct_payload(entry_id, version, hours, **fields))

    def read(self, client, start=None, end=None, suffix=""):
        start = start or self.day
        end = end or start
        return self.http(client, "GET",
                         f"{self.attendance_path}?from={start}&to={end}{suffix}")

    def active_rows(self, member=None, day=None):
        sql = "SELECT * FROM site_attendance WHERE state='active'"
        args = []
        if member is not None:
            sql += " AND member=%s"
            args.append(member)
        if day is not None:
            sql += " AND business_date=%s"
            args.append(day)
        return self.db.execute(sql + " ORDER BY business_date, crew, member, version",
                               tuple(args)).fetchall()

    # --- two crew members recorded and totalled --------------------------
    def test_record_two_crew_members_and_list_by_date(self):
        manager, member = self.user(self.manager), self.user(self.author)
        status, first = self.record(manager, self.day, "Tổ A", "Nguyễn Văn A", "6.50",
                                    role="Thợ hàn")
        self.assertEqual(201, status, first)
        status, second = self.record(manager, self.day, "Tổ A", "Trần Văn B", "8")
        self.assertEqual(201, status, second)
        self.assertEqual([("record", "6.50", 1, "active"), ("record", "8.00", 1, "active")],
                         [(first["action"], first["hours"], first["version"], first["state"]),
                          (second["action"], second["hours"], second["version"], second["state"])])

        status, listing = self.read(member)
        self.assertEqual(200, status, listing)
        self.assertEqual((self.day, self.day), (listing["from"], listing["to"]))
        self.assertEqual([("Nguyễn Văn A", "Tổ A", "6.50"), ("Trần Văn B", "Tổ A", "8.00")],
                         sorted((row["member"], row["crew"], row["hours"])
                                for row in listing["items"]))
        self.assertEqual("14.50", listing["active_hours_total"])
        self.assertEqual(2, listing["active_entries"])
        self.assertEqual([(self.day, "Tổ A", 2, "14.50")],
                         [(row["business_date"], row["crew"], row["member_count"], row["hours"])
                          for row in listing["totals"]])
        self.assertEqual({("active", 1)}, {(row["state"], row["version"])
                                           for row in listing["items"]})
        self.assertEqual({"Nguyễn Văn A", "Trần Văn B"},
                         {version["member"] for row in listing["items"]
                          for version in row["versions"]})

    # --- duplicate refused with no second row, replay is idempotent ------
    def test_duplicate_attendance_rejected_without_second_row(self):
        manager = self.user(self.manager)
        payload = self.record_payload(self.day, "Tổ A", "Nguyễn Văn A", "6.00")
        status, first = self.http(manager, "POST", self.attendance_path, payload)
        self.assertEqual(201, status, first)

        # Same project/date/crew/member under a new command key is a conflict.
        status, denied = self.record(manager, self.day, "Tổ A", "Nguyễn Văn A", "6.00")
        self.assertEqual(409, status, denied)
        self.assertEqual(1, len(self.active_rows("Nguyễn Văn A", self.yesterday)))
        self.assertEqual(1, self.db.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])

        # The same command key and payload replays the stored receipt only.
        status, replayed = self.http(manager, "POST", self.attendance_path, payload)
        self.assertEqual((201, first), (status, replayed))
        self.assertEqual(1, self.db.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])

        # Browser reconciliation: the committed receipt is readable by its
        # actor under the original key, and by nobody else.
        commands_before = self.db.execute(
            "SELECT count(*) AS n FROM attendance_commands").fetchone()["n"]
        status, looked_up = self.http(manager, "GET",
                                      self.attendance_path + "/commands/" + payload["key"])
        self.assertEqual((200, first), (status, looked_up))
        self.assertEqual(404, self.http(self.user(self.author), "GET",
                                        self.attendance_path + "/commands/" + payload["key"])[0])
        self.assertEqual(404, self.http(manager, "GET",
                                        self.attendance_path + "/commands/" + str(uuid4()))[0])
        self.assertEqual(400, self.http(manager, "GET",
                                        self.attendance_path + "/commands/not-a-uuid")[0])
        self.assertEqual(400, self.http(manager, "GET", self.attendance_path
                                        + "/commands/" + payload["key"] + "?x=1")[0])
        self.assertEqual(400, self.http(manager, "POST", self.attendance_path
                                        + "/commands/" + payload["key"], payload)[0])
        self.assertEqual(commands_before, self.db.execute(
            "SELECT count(*) AS n FROM attendance_commands").fetchone()["n"])
        changed = dict(payload, hours="5.00")
        self.assertEqual(409, self.http(manager, "POST", self.attendance_path, changed)[0])
        self.assertEqual(1, self.db.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])

        # The schema refuses a direct duplicate write, not just the API.
        with self.assertRaises(errors.UniqueViolation):
            with self.db.transaction():
                self.db.execute("""
                    INSERT INTO site_attendance
                        (workspace_id, project_id, id, business_date, crew, member, role,
                         hours, version, state, actor_id)
                    VALUES (%s,%s,%s,%s,'Tổ A','Nguyễn Văn A','Thợ hàn',6,1,'active',%s)""",
                                (self.author["workspace"], self.author["project"], uuid4(),
                                 self.yesterday, self.manager["account"]))
        self.assertEqual(1, len(self.active_rows("Nguyễn Văn A", self.yesterday)))

    # --- correction keeps the original and totals use the active version -
    def test_correction_with_reason_keeps_original_and_totals_active_only(self):
        manager, member = self.user(self.manager), self.user(self.author)
        status, original = self.record(manager, self.day, "Tổ A", "Nguyễn Văn A", "6.00")
        self.assertEqual(201, status, original)

        status, corrected = self.correct(manager, original["entry_id"], 1, "7.50",
                                         role="Thợ hàn bậc 2", reason="Bổ sung giờ làm thêm")
        self.assertEqual(201, status, corrected)
        self.assertEqual(("correct", 2, "active", original["entry_id"]),
                         (corrected["action"], corrected["version"], corrected["state"],
                          corrected["supersedes_id"]))
        self.assertEqual(("7.50", "6.00", "Bổ sung giờ làm thêm"),
                         (corrected["hours"], corrected["previous_hours"], corrected["reason"]))

        # The active projection shows the corrected value with the full history.
        status, listing = self.read(member)
        self.assertEqual(200, status, listing)
        item, = listing["items"]
        self.assertEqual(("7.50", 2, "Thợ hàn bậc 2"),
                         (item["hours"], item["version"], item["role"]))
        self.assertEqual([(1, "corrected", "6.00", None),
                          (2, "active", "7.50", "Bổ sung giờ làm thêm")],
                         [(row["version"], row["state"], row["hours"], row["reason"])
                          for row in item["versions"]])
        self.assertEqual("7.50", listing["active_hours_total"])
        self.assertEqual(1, listing["active_entries"])
        self.assertEqual("7.50", listing["totals"][0]["hours"])

        # The original row is preserved with every recorded value intact.
        stored = self.db.execute("""
            SELECT role, hours::text AS hours, state, reason, version FROM site_attendance
            WHERE id=%s""", (original["entry_id"],)).fetchone()
        self.assertEqual(("Thợ hàn", "6.00", "corrected", None, 1),
                         (stored["role"], stored["hours"], stored["state"], stored["reason"],
                          stored["version"]))

        # Only the active version can be corrected, and stale versions are refused.
        self.assertEqual(409, self.correct(manager, original["entry_id"], 1, "8.00")[0])
        self.assertEqual(409, self.correct(manager, corrected["entry_id"], 1, "8.00")[0])
        key = str(uuid4())
        payload = self.correct_payload(corrected["entry_id"], 2, "8.00",
                                       role="Thợ hàn bậc 2", reason="Điều chỉnh lần hai",
                                       key=key)
        status, second = self.http(manager, "POST", self.attendance_path, payload)
        self.assertEqual(201, status, second)
        self.assertEqual(3, second["version"])
        status, listing = self.read(member)
        self.assertEqual(200, status, listing)
        item, = listing["items"]
        self.assertEqual([1, 2, 3], [row["version"] for row in item["versions"]])
        self.assertEqual(["corrected", "corrected", "active"],
                         [row["state"] for row in item["versions"]])
        self.assertEqual("8.00", listing["active_hours_total"])

        # Replaying a correction command returns the stored receipt; a changed
        # payload under that key is a conflict.
        status, replay = self.http(manager, "POST", self.attendance_path, payload)
        self.assertEqual((201, second), (status, replay))
        self.assertEqual(409, self.http(manager, "POST", self.attendance_path,
                                        dict(payload, hours="8.50"))[0])
        self.assertEqual(3, self.db.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])
        # An empty reason is invalid before any write.
        self.assertEqual(400, self.correct(
            manager, second["entry_id"], 3, "8.00", reason="")[0])
        self.assertEqual(3, self.db.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])

        # History cannot be rewritten or deleted, only marked corrected by the
        # correction path; the guard trigger enforces it for direct writes too.
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("UPDATE site_attendance SET hours=1 WHERE id=%s",
                                (original["entry_id"],))
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("DELETE FROM site_attendance WHERE id=%s",
                                (original["entry_id"],))
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("UPDATE site_attendance SET state='active' WHERE id=%s",
                                (original["entry_id"],))
        self.assertEqual(3, self.db.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])

    # --- 24.5 hours and the per-member daily ceiling ---------------------
    def test_hours_over_24_rejected_at_api_and_database(self):
        manager, member = self.user(self.manager), self.user(self.author)
        for hours in ("24.5", "24.001", "25", "-1", "abc", "1.234", ""):
            status, result = self.record(manager, self.day, "Tổ A", "Nguyễn Văn A", hours)
            self.assertEqual(400, status, (hours, result))
        self.assertEqual(0, self.db.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])

        # 24.00 in one crew is the boundary and is accepted.
        status, accepted = self.record(manager, self.day, "Tổ A", "Nguyễn Văn A", "24.00")
        self.assertEqual(201, status, accepted)
        self.assertEqual("24.00", self.read(member)[1]["items"][0]["hours"])
        # A second crew on the same day would exceed one member's daily ceiling.
        status, denied = self.record(manager, self.day, "Tổ B", "Nguyễn Văn A", "0.01")
        self.assertEqual(409, status, denied)
        self.assertEqual(1, self.db.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])

        # Two crews under the ceiling are fine; correcting one up past 24 is not.
        other = str(self.today)
        status, first = self.record(manager, other, "Tổ A", "Trần Văn B", "20.00")
        self.assertEqual(201, status, first)
        status, second = self.record(manager, other, "Tổ B", "Trần Văn B", "4.00")
        self.assertEqual(201, status, second)
        self.assertEqual("24.00", self.read(member, other, other)[1]["active_hours_total"])
        status, denied = self.correct(manager, second["entry_id"], 1, "4.50")
        self.assertEqual(409, status, denied)
        self.assertEqual("4.00", self.db.execute(
            "SELECT hours::text AS hours FROM site_attendance WHERE id=%s",
            (second["entry_id"],)).fetchone()["hours"])

        # The schema also refuses a direct write that pushes the day over 24.
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("""
                    INSERT INTO site_attendance
                        (workspace_id, project_id, id, business_date, crew, member, role,
                         hours, version, state, actor_id)
                    VALUES (%s,%s,%s,%s,'Tổ C','Trần Văn B','Thợ phụ',1,1,'active',%s)""",
                                (self.author["workspace"], self.author["project"], uuid4(),
                                 self.today, self.manager["account"]))

    # --- project isolation and Vietnam business dates --------------------
    def test_cross_project_denial_and_vietnam_business_dates(self):
        manager, member, outsider = (self.user(self.manager), self.user(self.author),
                                     self.user(self.outsider))
        status, recorded_a = self.record(manager, self.day, "Tổ A", "Nguyễn Văn A", "4.00")
        self.assertEqual(201, status, recorded_a)

        # An account without membership never reaches this project's attendance.
        self.assertEqual(404, self.http(outsider, "GET",
                                        f"{self.attendance_path}?from={self.day}&to={self.day}")[0])
        self.assertEqual(404, self.http(outsider, "POST", self.attendance_path,
                                        self.record_payload(self.day, "Tổ A",
                                                            "Nguyễn Văn A", "4.00"))[0])
        project_b = uuid4()
        with self.db.transaction():
            self.db.execute("INSERT INTO projects (workspace_id, id, name) VALUES (%s,%s,'Dự án B')",
                            (self.author["workspace"], project_b))
            self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                            (self.author["workspace"], project_b, self.manager["account"]))
        path_b = f"/api/workspaces/{self.author['workspace']}/projects/{project_b}/attendance"
        # A second project is a separate ledger: even the same manager does not
        # see this project's rows, and a record cannot be corrected across it.
        status, empty = self.http(manager, "GET", f"{path_b}?from={self.day}&to={self.day}")
        self.assertEqual((200, []), (status, empty["items"]))
        status, isolated = self.http(
            manager, "POST", path_b,
            self.record_payload(self.day, "Tổ B", "Nguyễn Văn B", "3.00"))
        self.assertEqual(201, status, isolated)
        status, other_project = self.http(manager, "GET",
                                          f"{path_b}?from={self.day}&to={self.day}")
        self.assertEqual((200, ["Nguyễn Văn B"]),
                         (status, [row["member"] for row in other_project["items"]]))
        status, denied = self.http(manager, "POST", path_b,
                                   self.correct_payload(recorded_a["entry_id"], 1, "1.00"))
        self.assertEqual(404, status, denied)
        self.assertEqual("4.00", self.db.execute(
            "SELECT hours::text AS hours FROM site_attendance WHERE id=%s",
            (recorded_a["entry_id"],)).fetchone()["hours"])
        crossing = Scope(self.author["workspace"], self.author["project"],
                         self.outsider["account"])
        with self.fixture.runtime() as db:
            for call in (lambda: attendance.read(db, crossing, start=self.day, end=self.day),
                         lambda: attendance.change(db, crossing, self.record_payload(
                             self.day, "Tổ A", "Nguyễn Văn A", "4.00"))):
                with self.assertRaises(MaterialError) as denied:
                    call()
                self.assertEqual(404, denied.exception.status, str(denied.exception))

        # A future Vietnam business date is not a valid attendance date, neither
        # at the API nor at the schema.
        future = str(self.today + timedelta(days=1))
        status, denied = self.record(manager, future, "Tổ A", "Nguyễn Văn B", "1.00")
        self.assertEqual(400, status, denied)
        for value in ("2026-13-05", "2026-02-30", "2026-1-05", "05-12-2026", 20261205):
            status, result = self.record(manager, value, "Tổ A", "Nguyễn Văn B", "1.00")
            self.assertEqual(400, status, (value, result))
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("""
                    INSERT INTO site_attendance
                        (workspace_id, project_id, id, business_date, crew, member, role,
                         hours, version, state, actor_id)
                    VALUES (%s,%s,%s,%s,'Tổ A','Nguyễn Văn B','Thợ phụ',1,1,'active',%s)""",
                                (self.author["workspace"], self.author["project"], uuid4(),
                                 self.today + timedelta(days=1), self.manager["account"]))

    # --- bounded reads, page cursors and the served UI -------------------
    def test_bounded_reads_pagination_and_served_ui(self):
        manager, member = self.user(self.manager), self.user(self.author)
        days = [str(self.today - timedelta(days=offset)) for offset in (1, 2, 3)]
        for position, day in enumerate(days):
            self.assertEqual(201, self.record(manager, day, "Tổ A", f"Thành viên {position}",
                                              "2.00")[0])
        # The range is mandatory and bounded.
        self.assertEqual(400, self.http(member, "GET", self.attendance_path)[0])
        self.assertEqual(400, self.http(
            member, "GET", f"{self.attendance_path}?from={days[0]}")[0])
        self.assertEqual(400, self.http(
            member, "GET", f"{self.attendance_path}?from={days[0]}&to={days[2]}")[0])
        self.assertEqual(400, self.http(
            member, "GET", f"{self.attendance_path}?from={days[0]}&to={days[2]}&limit=0")[0])
        self.assertEqual(400, self.http(
            member, "GET", f"{self.attendance_path}?from={days[0]}&to={days[2]}&limit=101")[0])
        self.assertEqual(400, self.http(
            member, "GET", f"{self.attendance_path}?from={days[0]}&to={days[2]}&other=1")[0])
        far = str(self.today - timedelta(days=200))
        self.assertEqual(400, self.http(
            member, "GET", f"{self.attendance_path}?from={far}&to={days[0]}")[0])

        collected, suffix = [], "&limit=1"
        for _ in range(6):
            status, page = self.read(member, days[2], days[0], suffix)
            self.assertEqual(200, status, page)
            self.assertEqual(1, len(page["items"]))
            collected.append(page["items"][0]["entry_id"])
            if page["after"] is None:
                break
            suffix = f"&limit=1&after={page['after']}"
        self.assertEqual(3, len(set(collected)))
        # A cursor is bound to its date range: another range refuses it.
        status, page = self.read(member, days[2], days[0], "&limit=1")
        self.assertEqual(200, status)
        self.assertIsNotNone(page["after"])
        self.assertEqual(400, self.http(
            member, "GET",
            f"{self.attendance_path}?from={days[1]}&to={days[0]}&limit=1&after={page['after']}")[0])

        # The minimal UI is served by the same loopback application.
        with urlopen(self.primary + "/attendance", timeout=10) as response:
            body = response.read()
            self.assertEqual(200, response.status)
        self.assertIn("Chấm công hiện trường".encode(), body)
        self.assertIn(b"/attendance.js", body)


def test_browser_pagination_keeps_the_loaded_attendance_range():
    from pathlib import Path
    from urllib.parse import parse_qs, urlencode, urlsplit

    from playwright.sync_api import expect, sync_playwright

    assets = Path(__file__).resolve().parents[1] / "foundation" / "static"
    origin = "http://127.0.0.1"
    project = "/api/workspaces/11111111-1111-4111-8111-111111111111/projects/22222222-2222-4222-8222-222222222222"
    applied = ("2020-01-01", "2020-01-07")
    dirty = ("2020-02-01", "2020-02-07")
    cursor_a = "33333333-3333-4333-8333-333333333333"
    cursor_b = "44444444-4444-4444-8444-444444444444"
    calls, pending = [], []

    def result(route, span, name, hours, after=None):
        route.fulfill(json={
            "account_id": "55555555-5555-4555-8555-555555555555",
            "account_name": "Tài khoản mẫu", "project_name": "Công trường mẫu",
            "from": span[0], "to": span[1], "totals": [], "active_entries": 2,
            "active_hours_total": hours, "after": after,
            "items": [{"business_date": span[0], "crew": "Đội mẫu", "member": name,
                       "hours": "4.00", "role": "Thợ", "version": 1, "state": "active",
                       "actor": "Người mẫu"}],
        })

    def serve(route):
        url = urlsplit(route.request.url)
        if url.path == "/attendance":
            route.fulfill(path=assets / "attendance.html", content_type="text/html; charset=utf-8")
        elif url.path == "/attendance.js":
            route.fulfill(path=assets / "attendance.js", content_type="text/javascript; charset=utf-8")
        elif url.path == "/style.css":
            route.fulfill(path=assets / "style.css", content_type="text/css; charset=utf-8")
        elif url.path == project + "/attendance":
            query = parse_qs(url.query)
            span = (query["from"][0], query["to"][0])
            after = query.get("after", [None])[0]
            calls.append((span, after))
            if len(calls) == 1:
                result(route, span, "Cũ 1", "8.00", cursor_a)
            elif (span, after) == (applied, None):
                attempt = calls.count((applied, None))
                if attempt == 1:
                    route.fulfill(status=503, json={"message": "Tạm gián đoạn"})
                elif attempt == 2:
                    route.fulfill(json={
                        "account_id": "55555555-5555-4555-8555-555555555555",
                        "account_name": "Tài khoản mẫu", "project_name": "Công trường mẫu",
                        "from": span[0], "to": span[1], "totals": [], "active_entries": 20,
                        "active_hours_total": "99.00", "after": cursor_b, "items": [None],
                    })
                else:
                    pending.append(route)
            elif (span, after) == (calls[0][0], cursor_a):
                result(route, span, "Cũ 2", "8.00")
            elif (span, after) == (applied, cursor_b):
                result(route, span, "Mới 2", "12.00")
            else:
                route.fulfill(status=400, json={"message": "Sai kỳ hoặc con trỏ"})
        else:
            route.abort()

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        page = browser.new_page()
        page.route("**/*", serve)
        page.goto(origin + "/attendance?" + urlencode({"project": project + "/materials"}))
        entries, totals, more = (page.locator(s) for s in ("#entries", "#totals", "#more"))
        loaded_range = page.locator("#loaded-range")

        def set_range(span):
            page.locator("#range-from").fill(span[0])
            page.locator("#range-to").fill(span[1])

        expect(entries.locator("li")).to_have_count(1)
        expect(more).to_be_enabled()
        initial = calls[0][0]
        expect(loaded_range).to_have_text("Đang xem: " + " → ".join(initial))
        set_range(applied)
        expect(more).to_be_disabled()
        assert len(calls) == 1
        page.locator("#range-load").click()
        expect(page.locator("#notice")).to_have_text("Tạm gián đoạn")
        expect(entries).to_contain_text("Cũ 1")
        expect(totals).to_contain_text("8.00")
        expect(loaded_range).to_have_text("Đang xem: " + " → ".join(initial))
        expect(more).to_be_disabled()

        page.locator("#range-load").click()
        expect(page.locator("#notice")).to_contain_text("Không đọc được dữ liệu chấm công")
        expect(entries).to_contain_text("Cũ 1")
        expect(totals).to_contain_text("8.00")
        expect(totals).not_to_contain_text("99.00")
        expect(loaded_range).to_have_text("Đang xem: " + " → ".join(initial))
        expect(more).to_be_disabled()

        set_range(initial)
        more.click()
        expect(entries.locator("li")).to_have_count(2)
        expect(entries).to_contain_text("Cũ 2")
        expect(more).to_be_hidden()

        set_range(applied)
        with page.expect_request(lambda request: urlsplit(request.url).path == project + "/attendance"):
            page.locator("#range-load").click()
        set_range(dirty)
        assert len(pending) == 1
        result(pending.pop(), applied, "Mới 1", "12.00", cursor_b)
        expect(entries.locator("li")).to_have_count(1)
        expect(entries).to_contain_text("Mới 1")
        expect(entries).not_to_contain_text("Cũ")
        expect(totals).to_contain_text("12.00")
        expect(loaded_range).to_have_text("Đang xem: " + " → ".join(applied))
        expect(more).to_be_disabled()
        set_range(applied)
        more.click()
        expect(entries.locator("li")).to_have_count(2)
        expect(entries).to_contain_text("Mới 2")
        expect(totals).to_contain_text("12.00")
        expect(more).to_be_hidden()
        assert calls == [(initial, None), (applied, None), (applied, None), (initial, cursor_a),
                         (applied, None), (applied, cursor_b)]


def test_browser_attendance_defaults_to_vietnam_business_day():
    from datetime import datetime
    from pathlib import Path
    from urllib.parse import parse_qs, urlencode, urlsplit

    from playwright.sync_api import expect, sync_playwright

    assets = Path(__file__).resolve().parents[1] / "foundation" / "static"
    origin = "http://127.0.0.1"
    project = "/api/workspaces/11111111-1111-4111-8111-111111111111/projects/22222222-2222-4222-8222-222222222222"
    cases = (
        ("2026-12-31T16:59:59+00:00", "2026-12-25", "2026-12-31"),
        ("2026-12-31T17:00:00+00:00", "2026-12-26", "2027-01-01"),
    )

    def verify(page, instant, start, end):
        reads, writes = [], []

        def serve(route):
            request = route.request
            url = urlsplit(request.url)
            if url.path == "/attendance":
                route.fulfill(path=assets / "attendance.html", content_type="text/html; charset=utf-8")
            elif url.path == "/attendance.js":
                route.fulfill(path=assets / "attendance.js", content_type="text/javascript; charset=utf-8")
            elif url.path == "/style.css":
                route.fulfill(body="", content_type="text/css")
            elif url.path == project + "/attendance" and request.method == "POST":
                payload = request.post_data_json
                writes.append(payload)
                # B2: the browser now refuses to confirm a write from an
                # unreadable/empty success body, so the mock must return
                # the realistic matching receipt the real API returns.
                route.fulfill(status=201, json={
                    "action": payload["action"],
                    "entry_id": "66666666-6666-4666-8666-666666666666",
                    "business_date": payload["business_date"],
                    "crew": payload["crew"], "member": payload["member"],
                    "role": payload["role"], "hours": payload["hours"],
                    "version": 1, "state": "active",
                })
            elif url.path == project + "/attendance":
                query = parse_qs(url.query)
                reads.append((query["from"][0], query["to"][0]))
                route.fulfill(json={
                    "account_id": "55555555-5555-4555-8555-555555555555",
                    "account_name": "Tài khoản mẫu", "project_name": "Công trường mẫu",
                    "totals": [], "active_entries": 0, "active_hours_total": "0.00",
                    "after": None, "items": [],
                })
            else:
                route.abort()

        page.clock.set_fixed_time(datetime.fromisoformat(instant))
        page.route("**/*", serve)
        page.goto(origin + "/attendance?" + urlencode({"project": project + "/materials"}))
        range_from, range_to, record_date = (
            page.locator(selector) for selector in ("#range-from", "#range-to", "#record-date")
        )
        expect(page.locator("#loaded-range")).to_have_text(f"Đang xem: {start} → {end}")
        expect(range_from).to_have_value(start)
        expect(range_to).to_have_value(end)
        expect(record_date).to_have_value(end)
        assert reads == [(start, end)]

        for selector, value in (
            ("#record-crew", "Đội mẫu"),
            ("#record-member", "Người mẫu"),
            ("#record-role", "Thợ"),
            ("#record-hours", "8"),
        ):
            page.locator(selector).fill(value)

        # Reloading must use the user's entered range and must not replace the draft's date.
        edited_start, edited_end, edited_record = "2026-12-21", "2026-12-24", "2026-12-23"
        range_from.fill(edited_start)
        range_to.fill(edited_end)
        record_date.fill(edited_record)
        page.locator("#range-load").click()
        expect(page.locator("#loaded-range")).to_have_text(f"Đang xem: {edited_start} → {edited_end}")
        expect(record_date).to_have_value(edited_record)
        page.get_by_role("button", name="Lưu ngày công").click()
        expect(record_date).to_have_value(end)
        expect(range_from).to_have_value(edited_start)
        expect(range_to).to_have_value(edited_end)
        assert len(writes) == 1
        assert writes[0]["business_date"] == edited_record
        page.wait_for_function("!busy")
        assert reads == [(start, end), (edited_start, edited_end), (edited_start, edited_end)]

    with sync_playwright() as playwright, playwright.chromium.launch() as browser:
        for timezone in ("UTC", "Asia/Ho_Chi_Minh"):
            for instant, start, end in cases:
                page = browser.new_page(timezone_id=timezone)
                try:
                    verify(page, instant, start, end)
                finally:
                    page.close()
