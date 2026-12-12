"""Row 10 progress and delay warnings: planned versus actual, explicit no-data."""
import json
from datetime import datetime, timedelta, timezone
from secrets import token_bytes, token_urlsafe
from urllib.request import urlopen
from uuid import uuid4

from playwright.sync_api import expect

from foundation import progress
from foundation.browser_app import password_verifier
from foundation.material_requests import MaterialError, Scope
from test_postgres_browser_app import BrowserFixture, VIEWPORTS


def boq_line(code, *, unit="m3", quantity="10.125"):
    return dict(code=code, parent_code="", name="Hạng mục " + code, unit=unit,
                quantity=quantity, rate_vnd="1000")


def schedule_item(title, *, kind="task", boq_id=None, start="2026-12-01", finish="2026-12-31"):
    return dict(id=str(uuid4()), title=title, kind=kind, boq_item_id=boq_id,
                predecessor_ids=[], start_on=start, finish_on=finish)


class ProgressTests(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.progress_path = self.project_path + "/progress"
        # The fixture is anchored on the Vietnam business day it runs in: its
        # commits are "now", so a hardcoded calendar date would silently become
        # a past-dated commit after midnight. Every scenario offset below is
        # relative to this anchor and every assertion reads the same offsets.
        self.today = progress.business_today()

    def on(self, offset=0):
        return (self.today + timedelta(days=offset)).isoformat()

    # --- fixture helpers -------------------------------------------------
    def publish_boq(self, manager, *rows, base_version=0):
        status, receipt = self.http(manager, "POST", self.project_path + "/boq", dict(
            key=str(uuid4()), base_version=base_version, rows=list(rows)))
        self.assertEqual(201, status, receipt)
        status, detail = self.http(manager, "GET",
                                   f"{self.project_path}/boq/{receipt['version']}")
        self.assertEqual(200, status, detail)
        return receipt["version"], {row["code"]: row["id"] for row in detail["items"]}

    def publish_schedule(self, manager, version, *items):
        status, receipt = self.http(manager, "POST", self.project_path + "/schedule", dict(
            key=str(uuid4()), base_revision=0, boq_version=version, items=list(items)))
        self.assertEqual(201, status, receipt)
        return receipt

    def diary_day(self, member, item_id, day):
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="save", key=str(uuid4()), diary_date=day, base_revision=0, version=0,
            schedule_item_id=item_id, crew="Tổ móng A", work_done="Thi công hạng mục",
            weather="sunny", temperature_c=28, conditions_note=None, labor=[], materials=[]))
        self.assertEqual(201, status, receipt)
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="submit", key=str(uuid4()), diary_date=day, revision=1, version=1))
        self.assertEqual(200, status, receipt)
        return receipt["version"]

    def approved_day(self, member, manager, item_id, day):
        version = self.diary_day(member, item_id, day)
        status, receipt = self.http(manager, "POST", self.project_path + "/diary", dict(
            action="approve", key=str(uuid4()), diary_date=day, revision=1, version=version,
            note="Đã đối chiếu hiện trường"))
        self.assertEqual(200, status, receipt)
        return receipt

    def record(self, member, day, quantity, unit="m3"):
        return self.http(member, "POST", self.project_path + "/quantities", dict(
            action="record", key=str(uuid4()), diary_date=day, diary_revision=1,
            quantity=quantity, unit=unit, crew="Tổ móng A", location="Trục A",
            evidence=["ảnh hiện trường"]))

    def release(self, manager, measurement, version):
        return self.http(manager, "POST", self.project_path + "/quantities", dict(
            action="release", key=str(uuid4()), measurement_id=measurement,
            expected_version=version, diary_revision=1, diary_approval_version=3, note=None))

    def second_manager(self):
        """A manager who did not write the correction, eligible to release it."""
        account, password, salt = uuid4(), token_urlsafe(18), token_bytes(16)
        login = "progress-manager-b-" + uuid4().hex[:8]
        with self.fixture.owner.transaction():
            self.fixture.owner.execute("INSERT INTO accounts VALUES (%s)", (account,))
            self.fixture.owner.execute(
                "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                (self.author["workspace"], self.author["project"], account))
            self.fixture.owner.execute(
                """INSERT INTO sandbox_credentials
                   (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
                (account, login, "Quản lý B", salt, password_verifier(password, salt)))
        return {"workspace": self.author["workspace"], "project": self.author["project"],
                "account": account, "login": login, "password": password}

    def correct(self, manager, measurement, version, quantity, reason="Sửa khối lượng"):
        return self.http(manager, "POST", self.project_path + "/quantities", dict(
            action="correct", key=str(uuid4()), measurement_id=measurement,
            expected_version=version, quantity=quantity,
            evidence=["biên bản đối chiếu"], reason=reason))

    def released_quantity(self, member, manager, item_id, day, quantity, unit="m3"):
        self.approved_day(member, manager, item_id, day)
        status, receipt = self.record(member, day, quantity, unit)
        self.assertEqual(201, status, receipt)
        status, released = self.release(manager, receipt["measurement_id"], 1)
        self.assertEqual(201, status, released)
        return released

    def released_commit_day(self):
        """The Vietnam business day the latest release actually committed on."""
        return self.db.execute("""SELECT (max(q.released_at) AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
            AS day FROM quantity_measurements q
            WHERE q.state IN ('released','superseded')""").fetchone()["day"]

    def synthetic_diary(self, item, boq_version, revision, day, *, approval_at):
        """Insert one approved diary day with an explicit (backdated) commit time.

        The business-date and commit-time dimensions of the cutoff are only
        deterministic when the fixture chooses the commit time, so this writes the
        same immutable day/revision/event history the application writes.
        """
        workspace, project = self.author["workspace"], self.author["project"]
        author, approver = self.author["account"], self.manager["account"]
        created = approval_at - timedelta(hours=2)
        events = ((1, "save", None, "draft", author, created),
                  (2, "submit", "draft", "submitted", author, approval_at - timedelta(hours=1)),
                  (3, "approve", "submitted", "approved", approver, approval_at))
        with self.db.transaction():
            self.db.execute("""INSERT INTO diary_days
                (workspace_id,project_id,diary_date,author_id,state,version,revision,created_at)
                VALUES (%s,%s,%s,%s,'approved',3,1,%s)""",
                            (workspace, project, day, author, created))
            self.db.execute("""INSERT INTO diary_revisions
                (workspace_id,project_id,diary_date,revision,schedule_revision,schedule_item_id,
                 boq_version,boq_item_id,crew,work_done,weather,labor_count,material_count,
                 author_id,created_at)
                VALUES (%s,%s,%s,1,%s,%s,%s,%s,'Tổ móng A','Thi công hạng mục','sunny',0,0,%s,%s)""",
                            (workspace, project, day, revision, item["id"], boq_version,
                             item["boq_item_id"], author, created))
            for number, action, previous, state, actor, when in events:
                self.db.execute("""INSERT INTO diary_events
                    (workspace_id,project_id,diary_date,version,revision,action,previous_state,
                     state,actor_id,command_key,fingerprint,occurred_at)
                    VALUES (%s,%s,%s,%s,1,%s,%s,%s,%s,%s,%s,%s)""",
                                (workspace, project, day, number, action, previous, state,
                                 actor, uuid4(), token_bytes(32), when))

    def synthetic_release(self, item, boq_version, day, quantity, *, released_at):
        """Insert a draft measurement and release it at an explicit commit time."""
        workspace, project = self.author["workspace"], self.author["project"]
        author, manager = self.author["account"], self.manager["account"]
        measurement, created = uuid4(), released_at - timedelta(hours=1)
        with self.db.transaction():
            self.db.execute("""INSERT INTO quantity_measurements
                (workspace_id,project_id,id,version,diary_date,diary_revision,boq_version,
                 boq_item_id,unit,quantity,direction,crew,location,evidence,state,uom_matches,
                 author_id,recorded_by,created_at)
                VALUES (%s,%s,%s,1,%s,1,%s,%s,'m3',%s,'installed','Tổ móng A','Trục A',
                        %s,'draft',true,%s,%s,%s)""",
                            (workspace, project, measurement, day, boq_version,
                             item["boq_item_id"], quantity, ["ảnh hiện trường"],
                             author, author, created))
            self.db.execute("""UPDATE quantity_measurements SET state='released', released_by=%s,
                released_at=%s, diary_approval_version=3
                WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=1""",
                            (manager, released_at, workspace, project, measurement))

    def progress(self, caller, query=""):
        status, result = self.http(caller, "GET",
                                   self.progress_path + (("?" + query) if query else ""))
        self.assertEqual(200, status, result)
        return result

    @staticmethod
    def by_title(result):
        return {item["title"]: item for item in result["items"]}

    def build_fixture(self):
        """Six scheduled items: partial, complete, no-data, milestone, unlinked, future."""
        manager, member = self.user(self.manager), self.user(self.author)
        version, ids = self.publish_boq(
            manager, boq_line("MONG"), boq_line("THEP", unit="kg", quantity="1000"),
            boq_line("SON", unit="m2", quantity="5.000"))
        items = [
            schedule_item("Đổ bê tông móng", boq_id=ids["MONG"],
                          start=self.on(-9), finish=self.on(-5)),
            schedule_item("Gia công thép", boq_id=ids["THEP"],
                          start=self.on(-9), finish=self.on(-5)),
            schedule_item("Sơn hoàn thiện", boq_id=ids["SON"],
                          start=self.on(-9), finish=self.on(-5)),
            schedule_item("Mốc bàn giao móng", kind="milestone",
                          start=self.on(-6), finish=self.on(-6)),
            schedule_item("Thi công tường", start=self.on(-9), finish=self.on(-8)),
            schedule_item("Công tác mái", start=self.on(5), finish=self.on(10)),
        ]
        self.publish_schedule(manager, version, *items)
        self.released_quantity(member, manager, items[0]["id"], self.on(-8), "4.00")
        self.released_quantity(member, manager, items[1]["id"], self.on(-7), "1000", unit="kg")
        return manager, member, version, items

    # --- row 10 fixture --------------------------------------------------
    def test_planned_versus_actual_fixture_reasons_and_explicit_no_data(self):
        manager, member, version, items = self.build_fixture()
        result = self.progress(member, f"as_of={self.on()}&limit=100")
        self.assertEqual(6, len(result["items"]))
        self.assertEqual({"quantity": "% khối lượng BoQ line",
                          "activity": "Ngày có nhật ký được duyệt"}, result["labels"])
        self.assertEqual((self.on(), 1, version),
                         (result["as_of"], result["schedule_revision"], result["boq_version"]))
        # Quantity progress must never be labelled as a work-item percentage.
        self.assertNotIn("% công việc", json.dumps(result, ensure_ascii=False))

        rows = self.by_title(result)
        mong = rows["Đổ bê tông móng"]
        self.assertEqual(("reported", "10.125", "4.000", "m3", "39.5", "% khối lượng BoQ line"),
                         (mong["quantity"]["state"], mong["quantity"]["line_quantity"],
                          mong["quantity"]["installed_quantity"], mong["quantity"]["unit"],
                          mong["quantity"]["progress_percent"], mong["quantity"]["label"]))
        self.assertEqual(("unverified", ["insufficient_quantity"], True, 5),
                         (mong["completion"], mong["delay"]["reasons"], mong["delay"]["delayed"],
                          mong["delay"]["days_overdue"]))
        self.assertEqual((1, self.on(-8), self.on(-8)),
                         (mong["activity"]["approved_days"], mong["activity"]["first_on"],
                          mong["activity"]["last_on"]))

        thep = rows["Gia công thép"]
        self.assertEqual(("1000.000", "100.0", "quantity", [], False),
                         (thep["quantity"]["installed_quantity"], thep["quantity"]["progress_percent"],
                          thep["completion"], thep["delay"]["reasons"], thep["delay"]["delayed"]))
        self.assertFalse(thep["quantity"]["over_measured"])

        # A measurable line with no released measurement is no_data: installed
        # quantity and percent are null, never 0 and never 100%.
        son = rows["Sơn hoàn thiện"]
        self.assertEqual(("no_data", "5.000", None, None, "% khối lượng BoQ line"),
                         (son["quantity"]["state"], son["quantity"]["line_quantity"],
                          son["quantity"]["installed_quantity"], son["quantity"]["progress_percent"],
                          son["quantity"]["label"]))
        self.assertNotIn(son["quantity"]["installed_quantity"], ("0.000", "5.000"))
        self.assertNotIn(son["quantity"]["progress_percent"], ("0.0", "100.0"))
        self.assertEqual(["no_diary_activity", "insufficient_quantity"], son["delay"]["reasons"])
        self.assertTrue(son["delay"]["delayed"])

        milestone = rows["Mốc bàn giao móng"]
        self.assertEqual(("milestone", ["milestone_overdue"], True, "unverified", "unlinked",
                          None, None),
                         (milestone["kind"], milestone["delay"]["reasons"],
                          milestone["delay"]["delayed"], milestone["completion"],
                          milestone["quantity"]["state"], milestone["quantity"]["label"],
                          milestone["quantity"]["installed_quantity"]))

        unlinked = rows["Thi công tường"]
        self.assertEqual(("unlinked", ["no_diary_activity"], True),
                         (unlinked["quantity"]["state"], unlinked["delay"]["reasons"],
                          unlinked["delay"]["delayed"]))

        # A planned finish in the future never fires the flag.
        future = rows["Công tác mái"]
        self.assertEqual((False, False, None, []),
                         (future["delay"]["overdue"], future["delay"]["delayed"],
                          future["delay"]["days_overdue"], future["delay"]["reasons"]))
        self.assertEqual(["Đổ bê tông móng", "Sơn hoàn thiện", "Mốc bàn giao móng", "Thi công tường"],
                         [item["title"] for item in result["delays"]])

        # The planned finish date itself is still "due today"; the next day is late.
        on_finish = self.by_title(self.progress(
            member, f"as_of={self.on(-5)}&limit=100"))["Đổ bê tông móng"]
        self.assertEqual((False, False, None),
                         (on_finish["delay"]["overdue"], on_finish["delay"]["delayed"],
                          on_finish["delay"]["days_overdue"]))
        day_late = self.by_title(self.progress(
            member, f"as_of={self.on(-4)}&limit=100"))["Đổ bê tông móng"]
        self.assertEqual((True, True, 1),
                         (day_late["delay"]["overdue"], day_late["delay"]["delayed"],
                          day_late["delay"]["days_overdue"]))

    def test_corrected_quantity_changes_progress_only_when_released(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, ids = self.publish_boq(manager, boq_line("MONG", quantity="10.125"))
        item = schedule_item("Đổ bê tông móng", boq_id=ids["MONG"],
                             start=self.on(-9), finish=self.on(-5))
        self.publish_schedule(manager, version, item)
        self.approved_day(member, manager, item["id"], self.on(-8))

        # A draft measurement is not progress: the row stays no_data, never 0%.
        status, draft = self.record(member, self.on(-8), "4.00")
        self.assertEqual(201, status, draft)
        row = self.by_title(self.progress(member, f"as_of={self.on()}"))["Đổ bê tông móng"]
        self.assertEqual(("no_data", None, None),
                         (row["quantity"]["state"], row["quantity"]["installed_quantity"],
                          row["quantity"]["progress_percent"]))

        status, released = self.release(manager, draft["measurement_id"], 1)
        self.assertEqual(201, status, released)
        row = self.by_title(self.progress(member, f"as_of={self.on()}"))["Đổ bê tông móng"]
        self.assertEqual(("reported", "4.000", "39.5"),
                         (row["quantity"]["state"], row["quantity"]["installed_quantity"],
                          row["quantity"]["progress_percent"]))

        # A pending correction does not change the released total until release.
        status, corrected = self.correct(manager, draft["measurement_id"], 1, "3.00")
        self.assertEqual(201, status, corrected)
        self.assertEqual("4.000", self.by_title(self.progress(
            member, f"as_of={self.on()}"))["Đổ bê tông móng"]["quantity"]["installed_quantity"])
        # The correcting manager wrote version 2 and cannot release it.
        self.assertEqual(403, self.release(manager, draft["measurement_id"],
                                           corrected["version"])[0])
        manager_b = self.user(self.second_manager())
        status, correction = self.release(manager_b, draft["measurement_id"],
                                          corrected["version"])
        self.assertEqual(201, status, correction)
        row = self.by_title(self.progress(member, f"as_of={self.on()}"))["Đổ bê tông móng"]
        self.assertEqual(("3.000", "29.6", False, ["insufficient_quantity"]),
                         (row["quantity"]["installed_quantity"], row["quantity"]["progress_percent"],
                          row["quantity"]["over_measured"], row["delay"]["reasons"]))

    def test_project_isolation_and_per_page_authorization(self):
        manager, member, version, items = self.build_fixture()

        # A second workspace/project has its own schedule; it never leaks across.
        other_workspace, other_project = uuid4(), uuid4()
        with self.fixture.owner.transaction():
            self.fixture.owner.execute("INSERT INTO workspaces (id) VALUES (%s)", (other_workspace,))
            self.fixture.owner.execute("INSERT INTO projects (workspace_id, id) VALUES (%s, %s)",
                                       (other_workspace, other_project))
            self.fixture.owner.execute("INSERT INTO project_members VALUES (%s, %s, %s, 'manager')",
                                       (other_workspace, other_project, self.manager["account"]))
        other = f"/api/workspaces/{other_workspace}/projects/{other_project}"
        status, boq = self.http(manager, "POST", other + "/boq", dict(
            key=str(uuid4()), base_version=0, rows=[boq_line("RIENG", quantity="2.000")]))
        self.assertEqual(201, status, boq)
        status, detail = self.http(manager, "GET", other + f"/boq/{boq['version']}")
        self.assertEqual(200, status, detail)
        status, other_schedule = self.http(manager, "POST", other + "/schedule", dict(
            key=str(uuid4()), base_revision=0, boq_version=boq["version"],
            items=[schedule_item("Hạng mục dự án khác", boq_id=detail["items"][0]["id"],
                                 start=self.on(-9), finish=self.on(-5))]))
        self.assertEqual(201, status, other_schedule)

        status, foreign = self.http(manager, "GET", other + f"/progress?as_of={self.on()}")
        self.assertEqual(200, status, foreign)
        self.assertEqual(["Hạng mục dự án khác"], [row["title"] for row in foreign["items"]])
        own = self.progress(member, f"as_of={self.on()}&limit=100")
        self.assertEqual(6, len(own["items"]))
        self.assertNotIn("Hạng mục dự án khác", [row["title"] for row in own["items"]])
        self.assertNotIn("RIENG", [row["boq_code"] for row in own["items"]])

        # An account outside the project is denied on page one and with a cursor.
        outsider = self.user(self.outsider)
        self.assertEqual(404, self.http(outsider, "GET",
                                        self.progress_path + f"?as_of={self.on()}")[0])
        first = self.progress(member, f"as_of={self.on()}&limit=2")
        # The cursor is bound to its account, so the outsider's page is refused
        # before any row is read (400 invalid cursor or 404 no membership).
        self.assertIn(self.http(outsider, "GET", self.progress_path +
                                f"?as_of={self.on()}&limit=2&after={first['after']}")[0], (400, 404))
        crossing = Scope(self.author["workspace"], self.author["project"], self.outsider["account"])
        with self.fixture.runtime() as db:
            with self.assertRaises(MaterialError) as denied:
                progress.read(db, crossing, as_of=progress.as_of_date(self.on()))
            self.assertEqual(404, denied.exception.status, str(denied.exception))

        # Authorization is rechecked on every page: a logout invalidates the next read.
        self.assertEqual(200, self.http(member, "DELETE", "/api/session")[0])
        self.assertEqual(401, self.http(member, "GET",
                                        self.progress_path + f"?as_of={self.on()}")[0])

    def test_bounded_pagination_cursor_integrity_and_validation(self):
        manager, member, version, items = self.build_fixture()
        first = self.progress(member, f"as_of={self.on()}&limit=2")
        self.assertEqual([1, 2], [row["position"] for row in first["items"]])
        self.assertIsNotNone(first["after"])
        self.assertEqual(["Đổ bê tông móng"], [row["title"] for row in first["delays"]])
        second = self.progress(member, f"as_of={self.on()}&limit=2&after={first['after']}")
        self.assertEqual([3, 4], [row["position"] for row in second["items"]])
        self.assertEqual(["Sơn hoàn thiện", "Mốc bàn giao móng"],
                         [row["title"] for row in second["delays"]])
        third = self.progress(member, f"as_of={self.on()}&limit=2&after={second['after']}")
        self.assertEqual([5, 6], [row["position"] for row in third["items"]])
        self.assertIsNone(third["after"])

        # A cursor is bound to the project, account, cut-off, page size and selector.
        for query in (f"as_of={self.on(-1)}&limit=2&after={first['after']}",
                      f"as_of={self.on()}&limit=3&after={first['after']}",
                      f"as_of={self.on()}&limit=2&after={first['after']}x"):
            self.assertEqual(400, self.http(member, "GET", self.progress_path + "?" + query)[0],
                             query)
        for query in ("limit=0", "limit=101", "as_of=2026-13-01", "revision=0",
                      "revision=99", "extra=1", "limit=2&limit=2"):
            status, _ = self.http(member, "GET", self.progress_path + "?" + query)
            self.assertIn(status, (400, 404), query)

        # The minimal UI panel is served by the same app.
        with urlopen(self.primary + "/progress", timeout=10) as response:
            body = response.read()
            self.assertEqual(200, response.status)
        self.assertIn("Tiến độ thực tế".encode(), body)
        self.assertIn(b"/progress.js", body)

    def test_project_without_schedule_reports_no_rows(self):
        member = self.user(self.author)
        result = self.progress(member, f"as_of={self.on()}")
        self.assertEqual((None, None, []),
                         (result["schedule_revision"], result["boq_version"], result["items"]))
        self.assertEqual([], result["delays"])
        # A revision beyond the current one is unknown even before a plan exists.
        self.assertEqual(404, self.http(member, "GET",
                                        self.progress_path + "?revision=1")[0])

    def test_as_of_cutoff_bounds_quantities_and_activity_to_commit_time(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, ids = self.publish_boq(manager, boq_line("MONG", quantity="4.000"))
        item = schedule_item("Đổ bê tông móng", boq_id=ids["MONG"],
                             start=self.on(-9), finish=self.on(-5))
        self.publish_schedule(manager, version, item)
        # Approved and released today against an earlier diary; the quantity
        # would be 100.0% and the diary day visible if time were ignored.
        self.released_quantity(member, manager, item["id"], self.on(-7), "4.00")

        # The cut-off is the end of the as_of Vietnam business day.
        self.assertEqual(f"{self.on(-8)}T00:00:00+07:00",
                         progress.cutoff_at(progress.as_of_date(self.on(-9))).isoformat())

        # S3-R10-02: a cut-off before the commit must not report the activity or 100.0%.
        early = self.by_title(self.progress(
            member, f"as_of={self.on(-9)}"))["Đổ bê tông móng"]
        self.assertEqual(("no_data", None, None, 0),
                         (early["quantity"]["state"], early["quantity"]["installed_quantity"],
                          early["quantity"]["progress_percent"], early["activity"]["approved_days"]))
        self.assertNotIn("100.0", json.dumps(early, ensure_ascii=False))
        self.assertNotIn(self.on(-7), json.dumps(early["activity"], ensure_ascii=False))

        # After the planned finish but before the commit, the item is still
        # delayed: a later release cannot clear the earlier warning.
        late = self.by_title(self.progress(
            member, f"as_of={self.on(-4)}"))["Đổ bê tông móng"]
        self.assertEqual((True, True, 1, "no_data"),
                         (late["delay"]["overdue"], late["delay"]["delayed"],
                          late["delay"]["days_overdue"], late["quantity"]["state"]))
        self.assertEqual(["no_diary_activity", "insufficient_quantity"], late["delay"]["reasons"])

        # Boundary: the commit's own business day includes it; the day before
        # excludes it. Derived from the stored release time, not the wall clock.
        committed = self.db.execute("""SELECT (min(q.released_at) AT TIME ZONE 'Asia/Ho_Chi_Minh')::date
            AS day FROM quantity_measurements q WHERE q.state IN ('released','superseded')"""
                                    ).fetchone()["day"]
        included = self.by_title(self.progress(member, f"as_of={committed}"))["Đổ bê tông móng"]
        self.assertEqual(("reported", "4.000", "100.0", 1),
                         (included["quantity"]["state"], included["quantity"]["installed_quantity"],
                          included["quantity"]["progress_percent"],
                          included["activity"]["approved_days"]))
        before = self.by_title(self.progress(
            member, f"as_of={committed - timedelta(days=1)}"))["Đổ bê tông móng"]
        self.assertEqual(("no_data", None, 0),
                         (before["quantity"]["state"], before["quantity"]["installed_quantity"],
                          before["activity"]["approved_days"]))

    def test_as_of_never_leaks_future_dated_business_activity(self):
        # REVIEW-S3-R2 probe S3-R10-02: approve a diary dated after the requested
        # day and release its 4.000 before the cut-off. The business date, not
        # only the commit time, must exclude it from both actuals dimensions.
        manager, member = self.user(self.manager), self.user(self.author)
        version, ids = self.publish_boq(manager, boq_line("MONG", quantity="4.000"))
        item = schedule_item("Đổ bê tông móng", boq_id=ids["MONG"],
                             start=self.on(-10), finish=self.on(10))
        self.publish_schedule(manager, version, item)
        future_day = self.today + timedelta(days=2)
        self.released_quantity(member, manager, item["id"], future_day.isoformat(), "4.00")

        # The release committed inside the as_of business day; only the business
        # date can exclude it.
        as_of = self.released_commit_day()
        self.assertGreater(future_day, as_of)
        row = self.by_title(self.progress(member, f"as_of={as_of.isoformat()}"))["Đổ bê tông móng"]
        self.assertEqual(("no_data", None, None, 0, None, None),
                         (row["quantity"]["state"], row["quantity"]["installed_quantity"],
                          row["quantity"]["progress_percent"], row["activity"]["approved_days"],
                          row["activity"]["first_on"], row["activity"]["last_on"]))
        self.assertNotIn("100.0", json.dumps(row, ensure_ascii=False))
        self.assertNotIn(future_day.isoformat(), json.dumps(row, ensure_ascii=False))

    def test_as_of_cutoff_bounds_business_date_and_commit_time_both_dimensions(self):
        # Both cutoff dimensions must hold: a diary day counts only when its
        # business date is at or before as_of AND its approval/release committed
        # before the end of the as_of Vietnam day. Commit times are explicit so
        # the outcome never depends on when this suite runs. The later-dated day
        # is committed EARLIER, so only the business date can exclude it.
        manager, member = self.user(self.manager), self.user(self.author)
        version, ids = self.publish_boq(manager, boq_line("MONG", quantity="10.000"))
        item = schedule_item("Đổ bê tông móng", boq_id=ids["MONG"],
                             start="2026-12-01", finish="2026-12-20")
        schedule = self.publish_schedule(manager, version, item)
        later, earlier = progress.as_of_date("2026-12-12"), progress.as_of_date("2026-12-05")
        self.synthetic_diary(item, version, schedule["revision"], later,
                             approval_at=datetime(2026, 12, 6, 5, tzinfo=timezone.utc))
        self.synthetic_release(item, version, later, "4.000",
                               released_at=datetime(2026, 12, 6, 6, tzinfo=timezone.utc))
        self.synthetic_diary(item, version, schedule["revision"], earlier,
                             approval_at=datetime(2026, 12, 8, 5, tzinfo=timezone.utc))
        self.synthetic_release(item, version, earlier, "2.000",
                               released_at=datetime(2026, 12, 8, 6, tzinfo=timezone.utc))

        # Proven commit order: the 2026-12-12 approval happened before 2026-12-05.
        order = self.db.execute("""SELECT diary_date FROM diary_events
            WHERE workspace_id=%s AND project_id=%s AND action='approve'
            ORDER BY occurred_at""", (self.author["workspace"], self.author["project"])).fetchall()
        self.assertEqual([later, earlier], [row["diary_date"] for row in order])

        # Both commits are before the as_of=2026-12-10 cut-off, but the later
        # business date contributes nothing while the earlier one is included.
        row = self.by_title(self.progress(member, "as_of=2026-12-10"))["Đổ bê tông móng"]
        self.assertEqual(("reported", "2.000", "20.0", 1, "2026-12-05", "2026-12-05",
                          False, []),
                         (row["quantity"]["state"], row["quantity"]["installed_quantity"],
                          row["quantity"]["progress_percent"], row["activity"]["approved_days"],
                          row["activity"]["first_on"], row["activity"]["last_on"],
                          row["delay"]["delayed"], row["delay"]["reasons"]))
        self.assertNotIn("2026-12-12", json.dumps(row, ensure_ascii=False))
        self.assertNotIn("4.000", json.dumps(row, ensure_ascii=False))

        # The earlier-dated day passes the business-date test for as_of=2026-12-07
        # but its approval and release committed after the cut-off: excluded.
        row = self.by_title(self.progress(member, "as_of=2026-12-07"))["Đổ bê tông móng"]
        self.assertEqual(("no_data", None, None, 0, None, None),
                         (row["quantity"]["state"], row["quantity"]["installed_quantity"],
                          row["quantity"]["progress_percent"], row["activity"]["approved_days"],
                          row["activity"]["first_on"], row["activity"]["last_on"]))
        self.assertNotIn("2.000", json.dumps(row, ensure_ascii=False))
        self.assertNotIn("2026-12-05", json.dumps(row, ensure_ascii=False))
        self.assertNotIn("2026-12-12", json.dumps(row, ensure_ascii=False))

    def test_browser_renders_first_page_no_data_warnings_and_continuation(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, ids = self.publish_boq(
            manager, boq_line("MONG"), boq_line("THEP", unit="kg", quantity="1000"),
            boq_line("SON", unit="m2", quantity="5.000"))
        fixtures = [
            schedule_item("Đổ bê tông móng", boq_id=ids["MONG"],
                          start=self.on(-9), finish=self.on(-5)),
            schedule_item("Gia công thép", boq_id=ids["THEP"],
                          start=self.on(-9), finish=self.on(-5)),
            schedule_item("Sơn hoàn thiện", boq_id=ids["SON"],
                          start=self.on(-9), finish=self.on(-5)),
        ]
        filler = [schedule_item(f"Hạng mục {n:02d}", start=self.on(-9), finish=self.on(10))
                  for n in range(48)]
        self.publish_schedule(manager, version, *fixtures, *filler)
        self.released_quantity(member, manager, fixtures[0]["id"], self.on(-8), "4.00")
        self.released_quantity(member, manager, fixtures[1]["id"], self.on(-7), "1000", unit="kg")

        url = self.primary + "/progress?project=" + self.path
        with self.chromium() as browser:
            for viewport in VIEWPORTS:
                with self.subTest(viewport=viewport), browser.new_context(viewport=viewport) as context:
                    page = context.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(error.message))
                    self.browser_login(page, self.author)
                    page.goto(url)
                    expect(page.locator("#workspace")).to_be_visible()
                    # S3-R10-01: the first page itself must render its rows.
                    expect(page.locator("#items article.progress-item")).to_have_count(50)
                    expect(page.locator("#items")).to_contain_text("Đổ bê tông móng")
                    expect(page.locator("#items")).to_contain_text("4.000 / 10.125 m3")
                    expect(page.locator("#items")).to_contain_text(
                        "Chưa có dữ liệu khối lượng đã duyệt (không phải 0%, không phải 100%)")
                    expect(page.locator("#items")).to_contain_text("Thiếu khối lượng")
                    expect(page.locator("#delay-list li")).not_to_have_count(0)
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                    # Continuation appends the final row and hides its button.
                    expect(page.locator("#more")).to_be_visible()
                    page.locator("#more").click()
                    expect(page.locator("#items article.progress-item")).to_have_count(51)
                    expect(page.locator("#more")).to_be_hidden()
                    # Reload renders the first page again instead of clearing it.
                    page.locator("#reload").click()
                    expect(page.locator("#items article.progress-item")).to_have_count(50)
                    expect(page.locator("#more")).to_be_visible()
                    self.assertEqual([], errors)
