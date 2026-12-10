"""Row 9 installed quantities: released measurement versions on exact diary and BoQ pins."""
from concurrent.futures import ThreadPoolExecutor
from secrets import token_bytes
from threading import Barrier
from uuid import uuid4

from foundation import quantities
from foundation.material_requests import MaterialError, Scope
from postgres_fixture import PostgresFixture
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture


def boq_line(code, *, unit="m3", quantity="10.125"):
    return dict(code=code, parent_code="", name="Hạng mục " + code, unit=unit,
                quantity=quantity, rate_vnd="1000")


def schedule_item(title="Đổ bê tông móng", *, kind="task", boq_id=None, start="2026-12-01",
                  finish="2026-12-31"):
    return dict(id=str(uuid4()), title=title, kind=kind, boq_item_id=boq_id,
                predecessor_ids=[], start_on=start, finish_on=finish)


class QuantityTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.quantities_path = self.project_path + "/quantities"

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

    def setup_work(self, *lines):
        manager = self.user(self.manager)
        version, ids = self.publish_boq(manager, *(lines or (boq_line("MONG"),)))
        task = schedule_item(boq_id=ids["MONG"])
        self.publish_schedule(manager, version, task)
        return manager, task["id"], version

    def diary_day(self, member, item_id, day):
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="save", key=str(uuid4()), diary_date=day, base_revision=0,
            schedule_item_id=item_id, crew="Tổ móng A", work_done="Đổ bê tông móng trục A",
            weather="sunny", temperature_c=28, conditions_note=None, labor=[], materials=[]))
        self.assertEqual(201, status, receipt)
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="submit", key=str(uuid4()), diary_date=day, revision=1, version=1))
        self.assertEqual(200, status, receipt)
        return receipt["version"]

    def approve_day(self, manager, day, version):
        status, receipt = self.http(manager, "POST", self.project_path + "/diary", dict(
            action="approve", key=str(uuid4()), diary_date=day, revision=1, version=version,
            note="Đã đối chiếu hiện trường"))
        self.assertEqual(200, status, receipt)
        return receipt

    def approved_day(self, member, manager, item_id, day):
        return self.approve_day(manager, day, self.diary_day(member, item_id, day))

    def record_payload(self, day, revision, quantity, unit="m3", evidence=None):
        return dict(action="record", key=str(uuid4()), diary_date=day, diary_revision=revision,
                    quantity=quantity, unit=unit, crew="Tổ móng A", location="Trục A",
                    evidence=["ảnh hiện trường"] if evidence is None else evidence)

    def record(self, caller, payload):
        return self.http(caller, "POST", self.quantities_path, payload)

    def release_payload(self, measurement, version, diary_revision=1, note=None):
        return dict(action="release", key=str(uuid4()), measurement_id=measurement,
                    expected_version=version, diary_revision=diary_revision, note=note)

    def release(self, caller, measurement, version, diary_revision=1, note=None):
        return self.http(caller, "POST", self.quantities_path,
                         self.release_payload(measurement, version, diary_revision, note))

    def correct_payload(self, measurement, expected_version, quantity, reason="Sửa khối lượng"):
        return dict(action="correct", key=str(uuid4()), measurement_id=measurement,
                    expected_version=expected_version, quantity=quantity,
                    evidence=["biên bản đối chiếu"], reason=reason)

    def correct(self, caller, measurement, expected_version, quantity, reason="Sửa khối lượng"):
        return self.http(caller, "POST", self.quantities_path,
                         self.correct_payload(measurement, expected_version, quantity, reason))

    def totals(self, caller, version=1):
        status, result = self.http(caller, "GET", f"{self.quantities_path}?version={version}")
        self.assertEqual(200, status, result)
        return {row["code"]: row["installed_quantity"] for row in result["items"]}, result

    def day_quantities(self, caller, day, revision=None):
        suffix = f"?diary_date={day}" + ("" if revision is None else f"&revision={revision}")
        status, result = self.http(caller, "GET", self.quantities_path + suffix)
        self.assertEqual(200, status, result)
        return result

    def event_count(self):
        return self.fixture.owner.execute(
            "SELECT count(*) AS n FROM quantity_events").fetchone()["n"]

    # --- row 9 fixture ---------------------------------------------------
    def test_row_9_release_correction_preserves_history_replay_and_stale_conflict(self):
        manager, item_id, boq_version = self.setup_work()
        member = self.user(self.author)
        for day in ("2026-12-02", "2026-12-03"):
            self.approved_day(member, manager, item_id, day)

        status, first = self.record(member, self.record_payload("2026-12-02", 1, "4.00"))
        self.assertEqual(201, status, first)
        self.assertEqual((1, "draft"), (first["version"], first["state"]))
        status, released_first = self.release(manager, first["measurement_id"], 1)
        self.assertEqual(201, status, released_first)
        self.assertEqual("released", released_first["state"])
        status, second = self.record(member, self.record_payload("2026-12-03", 1, "3.50"))
        self.assertEqual(201, status, second)
        status, released_second = self.release(manager, second["measurement_id"], 1)
        self.assertEqual(201, status, released_second)
        self.assertEqual(({"MONG": "7.500"}, "7.500"),
                         (self.totals(member)[0], self.totals(member)[0]["MONG"]))

        # Two measurements in one day read, ordered by measurement identity and version.
        day_view = self.day_quantities(member, "2026-12-02")
        self.assertEqual(("MONG", "m3", "2026-12-02", 1),
                         (day_view["boq_code"], day_view["boq_unit"],
                          day_view["diary_date"], day_view["diary_revision"]))
        self.assertEqual([("4.000", "released", "Quản lý A")],
                         [(row["quantity"], row["state"], row["released_by_name"])
                          for row in day_view["items"]])

        # Manager corrects M1 to 3.00 with a reason; the 4.00 version still counts until release.
        status, corrected = self.correct(manager, first["measurement_id"], 1, "3.00",
                                         reason="Đo lại cao độ móng trục A")
        self.assertEqual(201, status, corrected)
        self.assertEqual((2, "draft"), (corrected["version"], corrected["state"]))
        self.assertEqual({"MONG": "7.500"}, self.totals(member)[0])

        # Release the correction with an explicit payload so the exact replay is testable.
        payload = self.release_payload(first["measurement_id"], 2)
        status, released_correction = self.http(manager, "POST", self.quantities_path, payload)
        self.assertEqual(201, status, released_correction)
        self.assertEqual({"MONG": "6.500"}, self.totals(member)[0])

        # Old 4.00, its author, approver and decision remain visible after supersession.
        history = self.day_quantities(member, "2026-12-02")["items"]
        self.assertEqual([(1, "superseded", "4.000", "Quản lý A"),
                          (2, "released", "3.000", "Quản lý A")],
                         [(row["version"], row["state"], row["quantity"], row["released_by_name"])
                          for row in history])
        self.assertTrue(all(row["released_at"] for row in history))
        self.assertEqual(["biên bản đối chiếu"], history[1]["evidence"])
        self.assertEqual(["ảnh hiện trường"], history[0]["evidence"])
        self.assertEqual("Đo lại cao độ móng trục A", history[1]["reason"])
        status, measurement_history = self.http(
            member, "GET", f"{self.quantities_path}?measurement_id={first['measurement_id']}")
        self.assertEqual(200, status, measurement_history)
        self.assertEqual([1, 2], [row["version"] for row in measurement_history["items"]])
        self.assertEqual([("record", 1), ("release", 1), ("correct", 2), ("release", 2)],
                         [(event["action"], event["measurement_version"])
                          for event in reversed(measurement_history["events"])])

        # Exact same key and payload replays the original receipt without a new event.
        before = self.event_count()
        status, again = self.http(manager, "POST", self.quantities_path, payload)
        self.assertEqual(201, status, again)
        self.assertEqual({key: released_correction[key] for key in
                          ("measurement_id", "version", "event_version", "action", "state",
                           "occurred_at")},
                         {key: again[key] for key in
                          ("measurement_id", "version", "event_version", "action", "state",
                           "occurred_at")})
        self.assertEqual(before, self.event_count())
        self.assertEqual({"MONG": "6.500"}, self.totals(member)[0])

        # A different payload under the same key is a 409, with no new event.
        changed = {**payload, "note": "payload khác"}
        self.assertEqual(409, self.http(manager, "POST", self.quantities_path, changed)[0])
        self.assertEqual(before, self.event_count())

        # A stale correction/release prepared against version 1 is 409 with no event.
        stale_before = self.event_count()
        self.assertEqual(409, self.correct(manager, first["measurement_id"], 1, "3.50")[0])
        self.assertEqual(409, self.release(manager, first["measurement_id"], 1)[0])
        self.assertEqual(stale_before, self.event_count())
        self.assertEqual({"MONG": "6.500"}, self.totals(member)[0])

        # Cross-scope denial: a project outsider sees no quantities and cannot write.
        outsider = self.user(self.outsider)
        self.assertEqual(404, self.http(outsider, "GET", f"{self.quantities_path}?version=1")[0])
        self.assertEqual(404, self.record(outsider, self.record_payload("2026-12-02", 1, "1.00"))[0])

    def test_uom_mismatch_is_held_and_never_released(self):
        manager, item_id, version = self.setup_work()
        member = self.user(self.author)
        self.approved_day(member, manager, item_id, "2026-12-02")
        status, receipt = self.record(member, self.record_payload("2026-12-02", 1, "4.00", unit="kg"))
        self.assertEqual(201, status, receipt)
        self.assertEqual(409, self.release(manager, receipt["measurement_id"], 1)[0])
        self.assertEqual({"MONG": "0.000"}, self.totals(member)[0])
        held = self.day_quantities(member, "2026-12-02")["items"][0]
        self.assertEqual((False, "draft", "kg", "m3"),
                         (held["uom_matches"], held["state"], held["unit"], held["boq_unit"]))

    def test_validation_permissions_and_pinned_diary_approval(self):
        manager, item_id, version = self.setup_work()
        member = self.user(self.author)
        version_after_submit = self.diary_day(member, item_id, "2026-12-02")
        # Release before the pinned diary revision is approved is refused.
        status, receipt = self.record(member, self.record_payload("2026-12-02", 1, "4.00"))
        self.assertEqual(201, status, receipt)
        self.assertEqual(409, self.release(manager, receipt["measurement_id"], 1)[0])
        # The member is not a manager and cannot release or correct.
        self.assertEqual(403, self.release(member, receipt["measurement_id"], 1)[0])
        self.assertEqual(403, self.correct(member, receipt["measurement_id"], 1, "3.00")[0])
        # A plain draft cannot be corrected before release.
        self.assertEqual(409, self.correct(manager, receipt["measurement_id"], 1, "3.00")[0])
        self.approve_day(manager, "2026-12-02", version_after_submit)
        status, released = self.release(manager, receipt["measurement_id"], 1)
        self.assertEqual(201, status, released)

        # Quantity grammar: positive for the first version, at most three decimals.
        for bad in ("0", "-1", "1.0001", "01", "abc"):
            self.assertEqual(400, self.record(member, self.record_payload("2026-12-02", 1, bad))[0],
                             bad)
        self.assertEqual(400, self.record(member, self.record_payload(
            "2026-12-02", 1, "1.00", unit="litre"))[0])
        self.assertEqual(400, self.record(member, self.record_payload(
            "2026-12-02", 1, "1.00", evidence=[""]))[0])
        self.assertEqual(404, self.record(member, self.record_payload("2026-12-02", 9, "1.00"))[0])
        self.assertEqual(404, self.record(member, self.record_payload("2026-11-30", 1, "1.00"))[0])

        # The measurement author cannot release their own version, even as a manager.
        own = self.record_payload("2026-12-02", 1, "2.00")
        status, own_receipt = self.record(manager, own)
        self.assertEqual(201, status, own_receipt)
        self.assertEqual(403, self.release(manager, own_receipt["measurement_id"], 1)[0])
        # Release against the wrong pinned diary revision is a stale-style 409.
        corrected = self.correct(manager, receipt["measurement_id"], 1, "3.00")[1]
        self.assertEqual(409, self.release(manager, receipt["measurement_id"],
                                           corrected["version"], diary_revision=2)[0])
        # Zero is allowed as a correction, and negative netting is refused.
        status, released_correction = self.release(manager, receipt["measurement_id"],
                                                   corrected["version"])
        self.assertEqual(201, status, released_correction)
        status, zeroed = self.correct(manager, receipt["measurement_id"],
                                      released_correction["version"], "0.000",
                                      reason="Đối chiếu lại: hạng mục chưa thi công")
        self.assertEqual(201, status, zeroed)
        self.assertEqual(400, self.correct(manager, receipt["measurement_id"],
                                           zeroed["version"], "-1.00")[0])
        self.assertEqual(201, self.release(manager, receipt["measurement_id"], zeroed["version"])[0])
        self.assertEqual({"MONG": "0.000"}, self.totals(member)[0])

        # Command status is bounded to the authenticated actor's own receipt.
        status, own_status = self.http(manager, "GET", self.quantities_path + "/commands/" + own["key"])
        self.assertEqual(200, status, own_status)
        self.assertEqual((own_receipt["measurement_id"], own_receipt["version"]),
                         (own_status["measurement_id"], own_status["version"]))
        self.assertEqual(404, self.http(manager, "GET",
                                        self.quantities_path + "/commands/" + str(uuid4()))[0])

        # Missing or extra fields are rejected before any write.
        self.assertEqual(400, self.http(member, "POST", self.quantities_path,
                                        {"action": "release"})[0])
        self.assertEqual(400, self.http(member, "POST", self.quantities_path,
                                        {**self.record_payload("2026-12-02", 1, "1.00"),
                                         "extra": 1})[0])
        self.assertEqual(400, self.http(member, "GET", self.quantities_path)[0])
        self.assertEqual(400, self.http(member, "GET", self.quantities_path + "?version=0")[0])

    def test_cumulative_is_per_exact_boq_version_and_bounded(self):
        manager, item_id, version = self.setup_work(boq_line("MONG"), boq_line("THEP", unit="kg", quantity="1000"))
        member = self.user(self.author)
        self.approved_day(member, manager, item_id, "2026-12-02")
        status, receipt = self.record(member, self.record_payload("2026-12-02", 1, "4.00"))
        self.assertEqual(201, status, receipt)
        self.assertEqual(201, self.release(manager, receipt["measurement_id"], 1)[0])

        self.assertEqual({"MONG": "4.000", "THEP": "0.000"}, self.totals(member, version)[0])
        status, first_page = self.http(member, "GET", f"{self.quantities_path}?version={version}&limit=1")
        self.assertEqual(200, status, first_page)
        self.assertEqual(["MONG"], [row["code"] for row in first_page["items"]])
        self.assertIsNotNone(first_page["after"])
        status, second_page = self.http(member, "GET", f"{self.quantities_path}?version={version}"
                                        f"&limit=1&after={first_page['after']}")
        self.assertEqual(200, status, second_page)
        self.assertEqual(["THEP"], [row["code"] for row in second_page["items"]])
        self.assertIsNone(second_page["after"])

        # A later BoQ version starts from its own exact projection, never reusing v1 totals.
        version2, ids = self.publish_boq(manager, boq_line("MONG", quantity="12.000"),
                                         boq_line("THEP", unit="kg", quantity="900"), base_version=version)
        self.assertEqual({"MONG": "0.000", "THEP": "0.000"}, self.totals(member, version2)[0])
        self.assertEqual({"MONG": "4.000", "THEP": "0.000"}, self.totals(member, version)[0])

    def test_project_and_tenant_isolation_and_competing_connections(self):
        manager, item_id, version = self.setup_work()
        member = self.user(self.author)
        self.approved_day(member, manager, item_id, "2026-12-02")
        status, receipt = self.record(member, self.record_payload("2026-12-02", 1, "4.00"))
        self.assertEqual(201, status, receipt)
        self.assertEqual(201, self.release(manager, receipt["measurement_id"], 1)[0])

        # A member of another project/tenant cannot read or write this project's quantities.
        other_workspace, other_project, other_account = uuid4(), uuid4(), uuid4()
        with self.fixture.owner.transaction():
            self.fixture.owner.execute("INSERT INTO workspaces (id) VALUES (%s)", (other_workspace,))
            self.fixture.owner.execute("INSERT INTO projects (workspace_id, id) VALUES (%s, %s)",
                                       (other_workspace, other_project))
            self.fixture.owner.execute("INSERT INTO accounts (id) VALUES (%s)", (other_account,))
            self.fixture.owner.execute("INSERT INTO project_members VALUES (%s, %s, %s, 'manager')",
                                       (other_workspace, other_project, other_account))
            self.fixture.owner.execute(
                """INSERT INTO sandbox_credentials (account_id, login, display_name, salt, verifier)
                   VALUES (%s, %s, 'Tài khoản dự án khác', %s, %s)""",
                (other_account, "foreign-" + uuid4().hex[:8], token_bytes(16), token_bytes(32)))
        foreign = Scope(other_workspace, other_project, other_account)
        crossing = Scope(self.author["workspace"], self.author["project"], other_account)
        with self.fixture.runtime() as db:
            with self.assertRaises(MaterialError) as denied:
                quantities.read(db, crossing, version=1)
            self.assertEqual(404, denied.exception.status, str(denied.exception))
            with self.assertRaises(MaterialError) as denied:
                quantities.change(db, crossing, self.record_payload("2026-12-02", 1, "1.00"))
            self.assertEqual(404, denied.exception.status, str(denied.exception))
            # Their own empty project exposes no baseline and no foreign projection.
            with self.assertRaises(MaterialError) as denied:
                quantities.read(db, foreign, version=1)
            self.assertEqual(404, denied.exception.status, str(denied.exception))

        # Manager corrects M1, then two independent connections race to release version 2.
        status, corrected = self.correct(manager, receipt["measurement_id"], 1, "3.00")
        self.assertEqual(201, status, corrected)
        payloads = [self.release_payload(receipt["measurement_id"], 2) for _ in range(2)]
        scope = Scope(self.author["workspace"], self.author["project"], self.manager["account"])
        barrier, results = Barrier(2), []

        def attempt(payload):
            with self.fixture.runtime() as db:
                barrier.wait()
                try:
                    results.append(("ok", quantities.change(db, scope, payload)))
                except MaterialError as error:
                    results.append(("error", error.status))

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(attempt, payloads))
        self.assertEqual(1, sum(1 for kind, _ in results if kind == "ok"))
        self.assertEqual([409], [value for kind, value in results if kind == "error"])
        self.assertEqual({"MONG": "3.000"}, self.totals(member)[0])
        self.assertEqual(4, self.event_count())
