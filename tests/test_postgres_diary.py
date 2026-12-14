"""Row 8 daily field diary on PostgreSQL: two Vietnam business dates, pinned work, review and reopen."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import copy
from datetime import date, datetime, timezone
from decimal import Decimal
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
from foundation.diary import business_date
from foundation.migrate import MIGRATIONS
from foundation.runtime_roles import validate_runtime
from foundation import schedule
from postgres_fixture import (PostgresFixture, SplitBodyPost, app_body_read_post,
                              arm_expiry_for_lock_wait, held_membership,
                              historical_material, historical_snapshot, session_token,
                              wait_until_blocked, wait_until_expired)
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture


def boq_line(code, *, group=False):
    return dict(code=code, parent_code="", name="Hạng mục " + code,
                unit="" if group else "m3", quantity="" if group else "10.125",
                rate_vnd="" if group else "1000")


def schedule_item(title="Đổ bê tông móng", *, kind="task", boq_id=None, start="2026-12-01",
                  finish="2026-12-31"):
    return dict(id=str(uuid4()), title=title, kind=kind, boq_item_id=boq_id,
                predecessor_ids=[], start_on=start, finish_on=finish)


def schedule_baseline(boq_version, *items):
    return dict(key=str(uuid4()), base_revision=0, boq_version=boq_version, items=list(items))


def diary_save(schedule_item_id, *, day="2026-12-02", base_revision=0, version=0, key=None,
               crew="Tổ móng A",
               work_done="Đổ bê tông móng trục A", weather="sunny", temperature_c=28,
               conditions_note="Máy trộn hoạt động bình thường",
               labor=None, materials=None):
    return dict(action="save", key=key or str(uuid4()), diary_date=day,
                base_revision=base_revision, version=version,
                schedule_item_id=schedule_item_id, crew=crew,
                work_done=work_done, weather=weather, temperature_c=temperature_c,
                conditions_note=conditions_note,
                labor=labor if labor is not None else [
                    dict(trade="Thợ chính", workers=4, hours="8"),
                    dict(trade="Phụ hồ", workers=3, hours="7.5")],
                materials=materials if materials is not None else [
                    dict(name="Bê tông tươi", unit="m3", quantity="20.000"),
                    dict(name="Thép D16", unit="kg", quantity="1250")])


def decision(action, day, revision, version=None, key=None, **extra):
    payload = dict(action=action, key=key or str(uuid4()), diary_date=day, revision=revision,
                   version=version, **extra)
    if action == "approve":
        payload.setdefault("note", None)
    return payload


class DiaryTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.path = self.project_path + "/diary"

    def publish_boq(self, manager, *rows, base_version=0):
        path = self.project_path + "/boq"
        status, receipt = self.http(manager, "POST", path, dict(
            key=str(uuid4()), base_version=base_version, rows=list(rows)))
        self.assertEqual(201, status, receipt)
        status, detail = self.http(manager, "GET", f"{path}/{receipt['version']}")
        self.assertEqual(200, status, detail)
        return receipt["version"], {row["code"]: row["id"] for row in detail["items"]}

    def publish_schedule(self, manager, version, *items, base_revision=0):
        status, receipt = self.http(manager, "POST", self.project_path + "/schedule",
                                    schedule_baseline(version, *items) if base_revision == 0 else
                                    dict(key=str(uuid4()), base_revision=base_revision,
                                         items=[dict(id=item["id"], start_on=item["start_on"],
                                                     finish_on=item["finish_on"]) for item in items]))
        self.assertEqual(201, status, receipt)
        return receipt

    def setup_work(self, *, start="2026-12-01", finish="2026-12-31"):
        manager = self.user(self.manager)
        version, ids = self.publish_boq(manager, boq_line("MONG"))
        task = schedule_item(boq_id=ids["MONG"], start=start, finish=finish)
        self.publish_schedule(manager, version, task)
        return manager, task["id"]

    def send(self, caller, payload, **options):
        return self.http(caller, "POST", self.path, payload, **options)

    def save(self, caller, payload, **options):
        status, receipt = self.send(caller, payload, **options)
        self.assertEqual(201 if payload.get("action") == "save" else 200, status, receipt)
        return receipt

    def read(self, caller, suffix="", **options):
        status, response = self.http(caller, "GET", self.path + suffix, **options)
        self.assertEqual(200, status, response)
        return response

    def test_two_vietnam_days_record_work_labor_materials_and_conditions(self):
        self.assertEqual(date(2026, 12, 3),
                         business_date(datetime(2026, 12, 2, 17, 30, tzinfo=timezone.utc)))
        self.assertEqual(date(2026, 12, 2),
                         business_date(datetime(2026, 12, 2, 16, 59, tzinfo=timezone.utc)))
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        empty = self.read(member)
        self.assertEqual((str(self.author["account"]), []),
                         (empty["account_id"], empty["items"]))
        self.assertRegex(empty["today"], r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
        first = self.save(member, diary_save(item_id, day="2026-12-02"))
        second = self.save(member, diary_save(item_id, day="2026-12-03", crew="Tổ móng B",
                                              work_done="Đổ bê tông móng trục B",
                                              weather="rain", temperature_c=24,
                                              conditions_note="Mưa nhẹ cuối buổi",
                                              labor=[dict(trade="Thợ chính", workers=5, hours="8")],
                                              materials=[dict(name="Bê tông tươi", unit="m3",
                                                              quantity="12.500")]))
        self.assertEqual((1, 1, "draft", str(self.author["account"])),
                         (first["revision"], first["version"], first["state"],
                          self.read(member, "/2026-12-02")["author_id"]))
        listing = self.read(member)
        self.assertEqual(["2026-12-03", "2026-12-02"],
                         [row["diary_date"] for row in listing["items"]])
        detail = self.read(member, "/2026-12-02")
        self.assertEqual((1, "draft", 1), tuple(detail[key] for key in (
            "revision", "state", "selected_revision")))
        self.assertEqual({"save", "submit"}, set(detail["actions"]))
        revision = detail["revision_detail"]
        self.assertEqual(("Tổ móng A", "Đổ bê tông móng trục A", "sunny", 28,
                          "Máy trộn hoạt động bình thường", "MONG", "Hạng mục MONG",
                          "Đổ bê tông móng", "2026-12-01", "2026-12-31", 1),
                         tuple(revision[key] for key in ("crew", "work_done", "weather", "temperature_c",
                                                         "conditions_note", "boq_code", "boq_name",
                                                         "schedule_title", "planned_start_on",
                                                         "planned_finish_on", "schedule_revision")))
        self.assertEqual([("Thợ chính", 4, "8.00"), ("Phụ hồ", 3, "7.50")],
                         [(row["trade"], row["workers"], row["hours"]) for row in detail["labor"]])
        self.assertEqual([("Bê tông tươi", "m3", "20.000"), ("Thép D16", "kg", "1250.000")],
                         [(row["name"], row["unit"], row["quantity"]) for row in detail["materials"]])
        self.assertEqual([("save", None, "draft", 1)],
                         [(row["action"], row["previous_state"], row["state"], row["revision"])
                          for row in reversed(detail["history"])])
        self.assertEqual(second["revision"], 1)
        manager_view = self.read(manager, "/2026-12-02")
        self.assertEqual(("manager", []), (manager_view["role"], manager_view["actions"]))
        self.assertEqual(404, self.http(self.user(self.outsider), "GET", self.path + "/2026-12-02")[0])
        self.assertEqual(404, self.send(self.user(self.outsider), diary_save(item_id))[0])

    def test_submit_review_approve_reopen_and_correct_with_pinned_history(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        draft = diary_save(item_id, day="2026-12-02")
        self.save(member, draft)
        submitted = self.save(member, decision("submit", "2026-12-02", 1, 1))
        self.assertEqual((2, 1, "submitted"),
                         (submitted["version"], submitted["revision"], submitted["state"]))
        submitted = self.read(manager, "/2026-12-02")
        self.assertEqual((["approve"], "submitted", 1), (submitted["actions"], submitted["state"],
                                                         submitted["revision"]))
        self.assertEqual(409, self.send(member, diary_save(item_id, day="2026-12-02",
                                                           base_revision=1, version=2))[0])
        self.assertEqual(403, self.send(member, decision("approve", "2026-12-02", 1, 2))[0])
        self.assertEqual(409, self.send(manager, decision("approve", "2026-12-02", 2, 2))[0])
        approved = self.save(manager, decision("approve", "2026-12-02", 1, 2, note="Đã đối chiếu"))
        self.assertEqual((3, 1, "approved"), (approved["version"], approved["revision"],
                                              approved["state"]))
        approved_read = self.read(member, "/2026-12-02")
        self.assertEqual(([], 1), (approved_read["actions"], approved_read["approved_revision"]))
        self.assertEqual(403, self.send(member, decision("reopen", "2026-12-02", 1, 3,
                                                         reason="Tự mở lại"))[0])
        reopened = self.save(manager, decision("reopen", "2026-12-02", 1, 3,
                                               reason="Bổ sung nhân công buổi chiều"))
        self.assertEqual((4, 1, "reopened"), (reopened["version"], reopened["revision"],
                                              reopened["state"]))
        reopened_view = self.read(member, "/2026-12-02")
        self.assertEqual(({"save", "submit"}, 1), (set(reopened_view["actions"]),
                                                   reopened_view["revision"]))
        corrected = self.save(member, diary_save(
            item_id, day="2026-12-02", base_revision=1, version=4, crew="Tổ móng A · ca chiều",
            work_done="Đổ bê tông móng trục A và vệ sinh",
            labor=[dict(trade="Thợ chính", workers=6, hours="8"),
                   dict(trade="Phụ hồ", workers=4, hours="4.5")],
            materials=[dict(name="Bê tông tươi", unit="m3", quantity="22.500")]))
        self.assertEqual((5, 2, "reopened"), (corrected["version"], corrected["revision"],
                                              corrected["state"]))
        self.assertEqual(409, self.send(manager, decision("approve", "2026-12-02", 1, 5))[0])
        self.save(member, decision("submit", "2026-12-02", 2, 5))
        final = self.save(manager, decision("approve", "2026-12-02", 2, 6, note="Duyệt bản sửa"))
        self.assertEqual((7, 2, "approved"), (final["version"], final["revision"], final["state"]))
        original = self.read(member, "/2026-12-02?revision=1")
        self.assertEqual((1, "Tổ móng A", "Đổ bê tông móng trục A", 2),
                         (original["selected_revision"], original["revision_detail"]["crew"],
                          original["revision_detail"]["work_done"], original["revision_detail"]["labor_count"]))
        self.assertEqual("Bê tông tươi", original["materials"][0]["name"])
        self.assertEqual("20.000", original["materials"][0]["quantity"])
        current = self.read(member, "/2026-12-02")
        self.assertEqual((2, "approved", "Tổ móng A · ca chiều", 2, 2),
                         (current["revision"], current["state"], current["revision_detail"]["crew"],
                          current["revision_detail"]["labor_count"], current["approved_revision"]))
        self.assertEqual(1, current["revision_detail"]["schedule_revision"])
        history = [(row["version"], row["action"], row["revision"], row["previous_state"],
                    row["state"], row["reason"])
                   for row in reversed(current["history"])]
        self.assertEqual([
            (1, "save", 1, None, "draft", None),
            (2, "submit", 1, "draft", "submitted", None),
            (3, "approve", 1, "submitted", "approved", "Đã đối chiếu"),
            (4, "reopen", 1, "approved", "reopened", "Bổ sung nhân công buổi chiều"),
            (5, "save", 2, "reopened", "reopened", None),
            (6, "submit", 2, "reopened", "submitted", None),
            (7, "approve", 2, "submitted", "approved", "Duyệt bản sửa"),
        ], history)

    def test_retries_stale_revisions_pages_and_receipt_access(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        draft = diary_save(item_id, day="2026-12-02")
        first = self.save(member, draft)
        self.assertEqual(first, self.save(member, draft))
        self.assertEqual(409, self.send(member, draft | {"work_done": "Nội dung khác"})[0])
        self.assertEqual(409, self.send(member, diary_save(item_id, day="2026-12-02"))[0])
        second_payload = diary_save(item_id, day="2026-12-02", base_revision=1, version=1,
                                    work_done="Bản sửa nháp")
        second = self.save(member, second_payload)
        self.assertEqual((2, 2), (second["version"], second["revision"]))
        self.assertEqual(second, self.save(member, second_payload))
        self.assertEqual(409, self.send(member, diary_save(item_id, day="2026-12-02",
                                                           base_revision=1, version=2,
                                                           work_done="Bản sửa khác"))[0])
        receipt_path = "/commands/" + draft["key"]
        self.assertEqual({key: first[key] for key in ("diary_date", "version", "revision", "state",
                                                      "action")},
                         {key: self.read(member, receipt_path)[key] for key in
                          ("diary_date", "version", "revision", "state", "action")})
        self.assertEqual(404, self.http(manager, "GET", self.path + receipt_path)[0])
        self.assertEqual(404, self.http(self.user(self.outsider), "GET", self.path + receipt_path)[0])
        for day in ("2026-12-01", "2026-12-03", "2026-12-04", "2026-12-05"):
            self.save(member, diary_save(item_id, day=day))
        page = self.read(member, "?limit=2")
        self.assertEqual(["2026-12-05", "2026-12-04"], [row["diary_date"] for row in page["items"]])
        page = self.read(member, "?limit=2&after=" + page["after"])
        self.assertEqual(["2026-12-03", "2026-12-02"], [row["diary_date"] for row in page["items"]])
        page = self.read(member, "?limit=2&after=" + page["after"])
        self.assertEqual((["2026-12-01"], None), ([row["diary_date"] for row in page["items"]],
                                                  page["after"]))
        for query in ("?limit=0", "?limit=101", "?limit=x", "?after=2026-12-03",
                      "?limit=2&after=bad", "?limit=2&extra=1"):
            with self.subTest(query=query):
                self.assertEqual(400, self.http(member, "GET", self.path + query)[0])
        self.assertEqual(404, self.http(member, "GET", self.path + "/2026-12-02?revision=9")[0])
        self.assertEqual(400, self.http(member, "GET", self.path + "/2026-12-02?revision=0")[0])
        self.assertEqual(404, self.http(member, "GET", self.path + "/2026-12-09")[0])

    def test_invalid_rows_are_rejected_without_writing_a_day(self):
        manager = self.user(self.manager)
        version, ids = self.publish_boq(manager, boq_line("MONG"), boq_line("THAN"))
        task = schedule_item(boq_id=ids["MONG"])
        unlinked = schedule_item(title="Không liên kết")
        milestone = schedule_item(title="Mốc", kind="milestone", boq_id=ids["THAN"],
                                  start="2026-12-02", finish="2026-12-02")
        self.publish_schedule(manager, version, task, unlinked, milestone)
        member = self.user(self.author)
        base = diary_save(task["id"])
        invalid = (
            base | {"diary_date": "2026-11-30"},
            base | {"diary_date": "2026-13-01"},
            base | {"diary_date": "2026-02-30"},
            base | {"weather": "stormy"},
            base | {"temperature_c": 61},
            base | {"temperature_c": "28"},
            base | {"crew": ""},
            base | {"work_done": "x" * 2001},
            base | {"conditions_note": "x" * 501},
            base | {"labor": [dict(trade=f"Tổ {index}", workers=1, hours="8") for index in range(11)]},
            base | {"labor": [dict(trade="Trùng", workers=1, hours="8")] * 2},
            base | {"labor": [dict(trade="Tổ", workers=0, hours="8")]},
            base | {"labor": [dict(trade="Tổ", workers=1, hours="0.4")]},
            base | {"labor": [dict(trade="Tổ", workers=1, hours="24.5")]},
            base | {"labor": [dict(trade="Tổ", workers=1, hours="8.123")]},
            base | {"labor": [dict(trade="Tổ", workers=1)]},
            base | {"materials": [dict(name=f"Vật tư {index}", unit="kg", quantity="1")
                                  for index in range(21)]},
            base | {"materials": [dict(name="Cát", unit="", quantity="1")]},
            base | {"materials": [dict(name="Cát", unit="lit", quantity="1")]},
            base | {"materials": [dict(name="Cát", unit="m3", quantity="0")]},
            base | {"materials": [dict(name="Cát", unit="m3", quantity="1.2345")]},
            base | {"extra": True},
            base | {"version": -1},
            base | {"version": "0"},
            {key: value for key, value in base.items() if key != "temperature_c"},
            {key: value for key, value in base.items() if key != "version"},
            base | {"schedule_item_id": str(uuid4())},
            base | {"schedule_item_id": unlinked["id"]},
            base | {"schedule_item_id": milestone["id"]},
        )
        for index, payload in enumerate(invalid, 1):
            with self.subTest(case=index):
                status, error = self.send(member, payload)
                self.assertEqual(400, status, error)
                self.assertTrue(error["message"])
        self.assertEqual([], self.read(member)["items"])
        for query, expected in (({"action": "submit", "key": str(uuid4()), "version": 1,
                                  "diary_date": "2026-12-02", "revision": 1, "extra": 1}, 400),
                                ({"action": "approve", "key": str(uuid4()), "version": 1,
                                  "diary_date": "2026-12-02", "revision": 1}, 400),
                                ({"action": "reopen", "key": str(uuid4()), "version": 1,
                                  "diary_date": "2026-12-02", "revision": 1}, 400),
                                ({"action": "delete", "key": str(uuid4()),
                                  "diary_date": "2026-12-02"}, 400),
                                (dict(base, base_revision=5), 404)):
            with self.subTest(payload=query):
                self.assertEqual(expected, self.send(member, query)[0])
        self.assertEqual(1, self.save(member, base)["revision"])
        self.assertEqual(409, self.send(member, base | {"key": str(uuid4())})[0])

    def test_labor_hours_decimals_round_trip_through_corrections(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        revision = 0
        for hours in ("0.5", "0.50", "0.75"):
            with self.subTest(saved=hours):
                revision += 1
                saved = self.save(member, diary_save(
                    item_id, day="2026-12-02", base_revision=revision - 1, version=revision - 1,
                    labor=[dict(trade="Thợ chính", workers=1, hours=hours)]))
                self.assertEqual(revision, saved["revision"])
                stored = self.read(member, "/2026-12-02")["labor"]
                self.assertEqual((1, Decimal(hours)), (len(stored), Decimal(stored[0]["hours"])))
                revision += 1
                corrected = self.save(member, diary_save(
                    item_id, day="2026-12-02", base_revision=revision - 1, version=revision - 1,
                    work_done="Sửa giờ công " + hours,
                    labor=[dict(trade="Thợ chính", workers=1, hours=stored[0]["hours"])]))
                self.assertEqual(revision, corrected["revision"])
                self.assertEqual(Decimal(hours),
                                 Decimal(self.read(member, "/2026-12-02")["labor"][0]["hours"]))
        for hours in ("0.4", "0.49", "24.01"):
            with self.subTest(rejected=hours):
                status, error = self.send(member, diary_save(
                    item_id, day="2026-12-02", base_revision=revision, version=revision,
                    labor=[dict(trade="Phụ hồ", workers=1, hours=hours)]))
                self.assertEqual(400, status, error)
        self.assertEqual(revision, self.read(member, "/2026-12-02")["revision"])

    def test_cross_project_work_items_and_days_stay_scoped(self):
        manager, item_a = self.setup_work()
        status, boq_a_detail = self.http(manager, "GET", self.project_path + "/boq/1")
        self.assertEqual(200, status, boq_a_detail)
        boq_a = {row["code"]: row["id"] for row in boq_a_detail["items"]}["MONG"]
        member = self.user(self.author)
        self.save(member, diary_save(item_a, day="2026-12-02"))
        other = self.outsider
        other_path = f"/api/workspaces/{other['workspace']}/projects/{other['project']}"
        # The same account belongs to both projects; the manager also manages both.
        self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'member'),(%s,%s,%s,'manager')""",
                        (other["workspace"], other["project"], self.author["account"],
                         other["workspace"], other["project"], self.manager["account"]))
        manager_b = self.user(self.manager)
        status, boq_receipt = self.http(manager_b, "POST", other_path + "/boq", dict(
            key=str(uuid4()), base_version=0, rows=[boq_line("MONG")]))
        self.assertEqual(201, status, boq_receipt)
        status, boq_detail = self.http(manager_b, "GET",
                                       f"{other_path}/boq/{boq_receipt['version']}")
        self.assertEqual(200, status, boq_detail)
        boq_b = {row["code"]: row["id"] for row in boq_detail["items"]}["MONG"]
        cross = schedule_item(title="Vượt BoQ dự án", boq_id=boq_a)
        status, error = self.http(manager_b, "POST", other_path + "/schedule",
                                  schedule_baseline(boq_receipt["version"], cross))
        self.assertEqual(400, status, error)
        self.assertEqual(0, self.db.execute("""SELECT count(*) AS n FROM schedule_revisions
            WHERE workspace_id=%s AND project_id=%s""",
                                            (other["workspace"], other["project"])).fetchone()["n"])
        item_b = schedule_item(title="Đổ bê tông móng B", boq_id=boq_b)
        status, schedule_receipt = self.http(manager_b, "POST", other_path + "/schedule",
                                             schedule_baseline(boq_receipt["version"], item_b))
        self.assertEqual(201, status, schedule_receipt)
        status, saved_b = self.http(member, "POST", other_path + "/diary", diary_save(
            item_b["id"], day="2026-12-02", crew="Tổ móng B", work_done="Đổ bê tông móng trục B"))
        self.assertEqual(201, status, saved_b)
        status, error = self.http(member, "POST", other_path + "/diary",
                                  diary_save(item_a, day="2026-12-03"))
        self.assertEqual(400, status, error)
        status, error = self.http(member, "POST", self.path,
                                  diary_save(item_b["id"], day="2026-12-03"))
        self.assertEqual(400, status, error)
        status, listing_b = self.http(member, "GET", other_path + "/diary")
        self.assertEqual((200, ["2026-12-02"]),
                         (status, [row["diary_date"] for row in listing_b["items"]]))
        status, listing_a = self.http(member, "GET", self.path)
        self.assertEqual((200, ["2026-12-02"]),
                         (status, [row["diary_date"] for row in listing_a["items"]]))
        status, detail_b = self.http(member, "GET", other_path + "/diary/2026-12-02")
        self.assertEqual((200, "Tổ móng B", str(boq_b)),
                         (status, detail_b["revision_detail"]["crew"],
                          detail_b["revision_detail"]["boq_item_id"]))
        status, detail_a = self.http(member, "GET", self.path + "/2026-12-02")
        self.assertEqual((200, "Tổ móng A", str(boq_a)),
                         (status, detail_a["revision_detail"]["crew"],
                          detail_a["revision_detail"]["boq_item_id"]))
        self.assertEqual(404, self.http(member, "GET", other_path + "/diary/2026-12-03")[0])
        self.assertEqual(404, self.http(member, "GET", self.path + "/2026-12-03")[0])
        for project, foreign in (((other["workspace"], other["project"]), item_a),
                                 ((self.author["workspace"], self.author["project"]), item_b["id"])):
            self.assertEqual(0, self.db.execute("""SELECT count(*) AS n FROM diary_revisions
                WHERE workspace_id=%s AND project_id=%s AND schedule_item_id=%s""",
                                                (*project, foreign)).fetchone()["n"])

    def test_current_membership_account_and_manager_authority_cover_every_endpoint(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        draft = diary_save(item_id, day="2026-12-02")
        self.save(member, draft)
        detail_path = self.path + "/2026-12-02"
        receipt_path = self.path + "/commands/" + draft["key"]
        for path in (self.path, detail_path, receipt_path):
            with self.subTest(path=path):
                self.assertEqual(401, self.http(build_opener(), "GET", path)[0])
                self.assertEqual(404, self.http(self.user(self.outsider), "GET", path)[0])
                self.assertEqual(403, self.http(manager, "GET", path,
                                               headers={"X-CRM-Account": str(self.author["account"])})[0])
        self.assertEqual(404, self.send(self.user(self.outsider), draft)[0])
        self.assertEqual(403, self.send(manager, diary_save(item_id, day="2026-12-02",
                                                            base_revision=1, version=1))[0])
        self.assertEqual(403, self.send(manager, decision("submit", "2026-12-02", 1, 1))[0])
        self.assertEqual(403, self.send(member, decision("approve", "2026-12-02", 1, 1))[0])
        self.assertEqual(403, self.send(member, decision("reopen", "2026-12-02", 1, 1,
                                                         reason="Không có quyền"))[0])
        self.assertEqual(403, self.send(manager, draft, origin="https://example.invalid")[0])
        self.assertEqual(403, self.send(manager, draft,
                                        headers={"X-CRM-Account": str(self.author["account"])})[0])
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        self.save(manager, decision("approve", "2026-12-02", 1, 2))
        self.assertEqual(1, self.read(member, "/2026-12-02")["revision"])
        self.db.execute("UPDATE project_members SET role='member' WHERE account_id=%s",
                        (self.manager["account"],))
        self.assertEqual(403, self.send(manager, decision("reopen", "2026-12-02", 1, 3,
                                                          reason="Đã bị hạ quyền"))[0])
        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s",
                        (self.manager["account"],))
        self.assertEqual("reopened", self.save(manager, decision(
            "reopen", "2026-12-02", 1, 3, reason="Mở lại hợp lệ"))["state"])
        self.db.execute("UPDATE sandbox_credentials SET enabled=false WHERE account_id=%s",
                        (self.author["account"],))
        self.assertEqual(401, self.http(member, "GET", detail_path)[0])
        self.assertEqual(401, self.send(member, diary_save(item_id, day="2026-12-03"))[0])
        self.db.execute("UPDATE sandbox_credentials SET enabled=true WHERE account_id=%s",
                        (self.author["account"],))
        self.assertEqual(200, self.http(member, "GET", detail_path)[0])
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.author["account"],))
        self.assertEqual(404, self.http(member, "GET", detail_path)[0])
        self.assertEqual(404, self.send(member, diary_save(item_id, day="2026-12-03"))[0])

    def test_historical_selection_is_read_only_and_decision_binds_displayed_revision(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        self.save(member, diary_save(item_id, day="2026-12-02"))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        self.save(manager, decision("approve", "2026-12-02", 1, 2))
        self.save(manager, decision("reopen", "2026-12-02", 1, 3, reason="Bổ sung bản hai"))
        self.save(member, diary_save(item_id, day="2026-12-02", base_revision=1, version=4,
                                     work_done="Bản hai đã bổ sung"))
        self.save(member, decision("submit", "2026-12-02", 2, 5))

        historical = self.read(manager, "/2026-12-02?revision=1")
        self.assertEqual((1, 2, []), (historical["selected_revision"], historical["revision"],
                                      historical["actions"]))
        before = (self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"],
                  self.db.execute("""SELECT state, version, revision FROM diary_days
                      WHERE diary_date='2026-12-02'""").fetchone())
        for payload in (decision("approve", "2026-12-02", 1, 6),
                        decision("reopen", "2026-12-02", 1, 6, reason="Sai bản đang xem"),
                        decision("approve", "2026-12-02", 2, 5)):
            with self.subTest(action=payload["action"], revision=payload["revision"],
                              version=payload["version"]):
                status, error = self.send(manager, payload)
                self.assertEqual(409, status, error)
                self.assertEqual(
                    404, self.http(manager, "GET", self.path + "/commands/" + payload["key"])[0])
        after = (self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"],
                 self.db.execute("""SELECT state, version, revision FROM diary_days
                     WHERE diary_date='2026-12-02'""").fetchone())
        self.assertEqual(before, after)
        approved = self.save(manager, decision("approve", "2026-12-02", 2, 6, note="Duyệt bản hiện tại"))
        self.assertEqual((7, 2, "approved"), (approved["version"], approved["revision"], approved["state"]))

    def test_stale_decision_across_same_revision_reopen_resubmit_cycle_has_no_effect(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        self.save(member, diary_save(item_id, day="2026-12-02"))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        stale = decision("approve", "2026-12-02", 1, 2, note="Duyệt bản đầu đã xem")
        self.save(manager, decision("approve", "2026-12-02", 1, 2))
        self.save(manager, decision("reopen", "2026-12-02", 1, 3, reason="Mở lại để bổ sung"))
        # Same content revision 1 returns to submitted: (state, revision) repeats
        # its earlier pair, but the monotonic workflow version has moved on.
        self.save(member, decision("submit", "2026-12-02", 1, 4))
        before = (self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"],
                  self.db.execute("""SELECT state, version, revision FROM diary_days
                      WHERE diary_date='2026-12-02'""").fetchone())
        status, error = self.send(manager, stale)
        self.assertEqual(409, status, error)
        self.assertEqual(404, self.http(manager, "GET", self.path + "/commands/" + stale["key"])[0])
        after = (self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"],
                 self.db.execute("""SELECT state, version, revision FROM diary_days
                     WHERE diary_date='2026-12-02'""").fetchone())
        self.assertEqual(before, after)
        self.assertEqual(("submitted", 5, 1), tuple(after[1][field] for field in
                                                    ("state", "version", "revision")))
        self.save(manager, decision("approve", "2026-12-02", 1, 5, note="Duyệt bản hiện tại"))

    def test_stale_save_after_submit_approve_reopen_conflicts_without_event_or_receipt(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        created = diary_save(item_id, day="2026-12-02")
        first = self.save(member, created)
        # The author opens the draft at workflow version 1 / revision 1, then
        # the day is submitted, approved and reopened: revision stays 1 and
        # becomes editable again, but the workflow version has moved to 4.
        opened = self.read(member, "/2026-12-02")
        self.assertEqual((1, 1, "draft", {"save", "submit"}),
                         (opened["version"], opened["revision"], opened["state"],
                          set(opened["actions"])))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        self.save(manager, decision("approve", "2026-12-02", 1, 2))
        self.save(manager, decision("reopen", "2026-12-02", 1, 3,
                                    reason="Bổ sung sau khi duyệt"))
        reopened = self.read(member, "/2026-12-02")
        self.assertEqual((4, 1, "reopened"), (reopened["version"], reopened["revision"],
                                              reopened["state"]))
        before = (self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"],
                  self.db.execute("SELECT count(*) AS n FROM diary_revisions").fetchone()["n"],
                  self.db.execute("""SELECT state, version, revision FROM diary_days
                      WHERE diary_date='2026-12-02'""").fetchone())
        # A fresh save still carrying the opened version 1 must be refused:
        # base_revision alone (1) still matches the reopened day.
        stale = diary_save(item_id, day="2026-12-02", base_revision=1, version=1,
                           work_done="Bản sửa đã chuẩn bị trước khi trình duyệt")
        status, error = self.send(member, stale)
        self.assertEqual(409, status, error)
        self.assertEqual(404, self.http(member, "GET", self.path + "/commands/" + stale["key"])[0])
        after = (self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"],
                 self.db.execute("SELECT count(*) AS n FROM diary_revisions").fetchone()["n"],
                 self.db.execute("""SELECT state, version, revision FROM diary_days
                     WHERE diary_date='2026-12-02'""").fetchone())
        self.assertEqual(before, after)
        # A create that claims to have seen a version of a day that does not
        # exist is likewise stale, with no event or receipt.
        bogus_create = diary_save(item_id, day="2026-12-03", version=1)
        self.assertEqual(409, self.send(member, bogus_create)[0])
        self.assertEqual(404, self.http(member, "GET",
                                        self.path + "/commands/" + bogus_create["key"])[0])
        self.assertEqual(before[0], self.db.execute(
            "SELECT count(*) AS n FROM diary_events").fetchone()["n"])
        self.assertEqual(0, self.db.execute("""SELECT count(*) AS n FROM diary_days
            WHERE diary_date='2026-12-03'""").fetchone()["n"])
        # Exact committed retries after re-authorization return the original
        # result, even though the workflow version has since moved on.
        events = self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"]
        self.assertEqual(first, self.save(member, created))
        self.assertEqual(events, self.db.execute(
            "SELECT count(*) AS n FROM diary_events").fetchone()["n"])
        # A correct save at the reopened version commits revision 2; replaying
        # that exact payload after resubmission still returns its receipt.
        corrected = diary_save(item_id, day="2026-12-02", base_revision=1, version=4,
                               work_done="Bản sửa sau khi mở lại")
        receipt = self.save(member, corrected)
        self.assertEqual((5, 2, "reopened"), (receipt["version"], receipt["revision"],
                                              receipt["state"]))
        self.save(member, decision("submit", "2026-12-02", 2, 5))
        events = self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"]
        self.assertEqual(receipt, self.save(member, corrected))
        self.assertEqual(events, self.db.execute(
            "SELECT count(*) AS n FROM diary_events").fetchone()["n"])
        current = self.read(member, "/2026-12-02")
        self.assertEqual(("submitted", 6, 2), (current["state"], current["version"],
                                               current["revision"]))

    def test_committed_decision_replay_requires_current_authorization(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        self.save(member, diary_save(item_id, day="2026-12-02"))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        key = str(uuid4())
        approved = decision("approve", "2026-12-02", 1, 2, key=key, note="Đã đối chiếu")
        receipt = self.save(manager, approved)
        events = self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"]
        self.assertEqual(receipt, self.save(manager, approved))
        self.assertEqual(events, self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"])
        self.save(manager, decision("reopen", "2026-12-02", 1, 3, reason="Mở lại sau duyệt"))
        events = self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"]
        self.assertEqual(receipt, self.save(manager, approved))
        self.assertEqual(events, self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"])
        self.db.execute("UPDATE project_members SET role='member' WHERE account_id=%s",
                        (self.manager["account"],))
        self.assertEqual(403, self.send(manager, approved)[0])
        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s",
                        (self.manager["account"],))
        self.db.execute("DELETE FROM project_members WHERE account_id=%s",
                        (self.manager["account"],))
        denied = self.send(manager, approved)
        self.assertEqual(404, denied[0], denied[1])
        self.assertEqual(events, self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"])

    def test_split_body_logout_rotation_and_expiry_deny_before_save(self):
        _, item_id = self.setup_work()
        for mode in ("logout", "rotation", "expiry"):
            with self.subTest(mode=mode):
                member = self.user(self.author)
                payload = diary_save(item_id, day="2026-12-02")
                with SplitBodyPost(self.primary, self.path, payload, member) as request:
                    if mode == "logout":
                        self.assertEqual(200, self.http(member, "DELETE", "/api/session")[0])
                    elif mode == "rotation":
                        self.user(self.author)
                    else:
                        self.db.execute(
                            "UPDATE sandbox_sessions SET expires_at=now() WHERE account_id=%s",
                            (self.author["account"],))
                    status, body = request.finish()
                self.assertEqual(401, status, body)
                self.assertEqual({"message": "Vui lòng đăng nhập bằng tài khoản thử nghiệm."}, body)
                fresh = self.user(self.author)
                self.assertEqual(404, self.http(
                    fresh, "GET", self.path + "/commands/" + payload["key"])[0])
                self.assertEqual(0, self.db.execute(
                    "SELECT count(*) AS n FROM diary_days").fetchone()["n"])

    def app(self):
        return App(self.fixture.runtime_dsn, self.fixture.schema, "http://127.0.0.1:8765", token_bytes(32))

    def test_app_body_read_logout_rotation_expiry_deny_before_save_or_decision(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        self.save(member, diary_save(item_id, day="2026-12-02"))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        app = self.app()
        before_events = self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"]
        for kind, account in (("save", self.author), ("decision", self.manager)):
            for mode in ("logout", "rotation", "expiry"):
                with self.subTest(kind=kind, mode=mode):
                    payload = (diary_save(item_id, day="2026-12-03") if kind == "save" else
                               decision("approve", "2026-12-02", 1, 2, note="Đọc thân yêu cầu"))
                    with session_token(self.fixture, account["account"]) as token:
                        def invalidate(mode=mode, account=account):
                            if mode == "logout":
                                self.db.execute("DELETE FROM sandbox_sessions WHERE account_id=%s",
                                                (account["account"],))
                            elif mode == "rotation":
                                self.db.execute("UPDATE sandbox_sessions SET token_hash=%s WHERE account_id=%s",
                                                (sha256(token_bytes(32)).digest(), account["account"]))
                            else:
                                self.db.execute("UPDATE sandbox_sessions SET expires_at=now()"
                                                " WHERE account_id=%s", (account["account"],))

                        status, body, gate = app_body_read_post(app, self.path, payload, token, invalidate)
                    self.assertTrue(gate, "application never read the body; body-before-identity gate not exercised")
                    self.assertEqual(401, status, body)
                    self.assertEqual({"message": "Vui lòng đăng nhập bằng tài khoản thử nghiệm."}, body)
                    self.assertEqual(before_events, self.db.execute(
                        "SELECT count(*) AS n FROM diary_events").fetchone()["n"])
                    self.assertEqual(("submitted", 2, 1), tuple(self.db.execute(
                        """SELECT state, version, revision FROM diary_days
                           WHERE diary_date='2026-12-02'""").fetchone()[field]
                        for field in ("state", "version", "revision")))
        self.assertEqual(0, self.db.execute(
            "SELECT count(*) AS n FROM diary_days WHERE diary_date='2026-12-03'").fetchone()["n"])

    def test_detail_pins_approval_and_history_to_the_read_head(self):
        from unittest.mock import patch
        from foundation import diary

        manager, item = self.setup_work()
        author = self.user(self.author)
        day = "2026-12-02"
        self.save(author, diary_save(item))
        self.save(author, decision("submit", day, 1, 1))
        read_head = diary._day

        def append_after_head(*args):
            head = read_head(*args)
            self.save(manager, decision("approve", day, 1, 2), base=self.replica)
            return head

        with patch.object(diary, "_day", append_after_head):
            detail = self.read(author, "/" + day)
        self.assertEqual((2, None, [2, 1]), (detail["version"], detail["approved_revision"],
                                               [e["version"] for e in detail["history"]]))
        fresh = self.read(author, "/" + day)
        self.assertEqual((3, 1, 3), (fresh["version"], fresh["approved_revision"],
                                     fresh["history"][0]["version"]))

    def test_history_keyset_uses_workflow_version_and_preserves_the_snapshot(self):
        manager, item = self.setup_work()
        author = self.user(self.author)
        day = "2026-12-02"
        for n in range(20):
            self.save(author, diary_save(item, base_revision=n, version=n))
        first = self.read(manager, "/" + day)
        self.assertEqual((20, False, None), (len(first["history"]), first["history_truncated"],
                                             first["history_after"]))
        for version in range(20, 41, 3):
            self.save(author, decision("submit", day, 20, version))
            self.save(manager, decision("approve", day, 20, version + 1))
            self.save(manager, decision("reopen", day, 20, version + 2, reason="Bổ sung"))
        detail = self.read(manager, "/" + day + "?revision=1")
        self.assertEqual((1, [], 41), (detail["selected_revision"], detail["actions"],
                                        detail["history_upper_version"]))
        self.save(author, decision("submit", day, 20, 41))
        versions = [e["version"] for e in detail["history"]]
        for size in (20, 1):
            suffix = "/" + day + "/history?revision=1&after=" + detail["history_after"]
            detail = self.read(manager, suffix, base=self.replica)
            self.assertEqual(detail, self.read(manager, suffix))
            self.assertEqual((day, 1, 41, size), (detail["diary_date"], detail["selected_revision"],
                                                   detail["history_upper_version"], len(detail["history"])))
            self.assertFalse({"actions", "revision_detail", "version"} & detail.keys())
            for event in detail["history"]:
                self.assertFalse({"command_key", "fingerprint", "actor_id"} & event.keys())
                versions.append(event["version"])
        self.assertEqual(list(range(41, 0, -1)), versions)
        self.assertEqual((False, None), (detail["history_truncated"], detail["history_after"]))
        self.assertEqual(42, self.read(manager, "/" + day)["history_upper_version"])
        self.assertEqual(42, self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"])

    def test_history_continuation_requires_the_same_live_context(self):
        manager, item = self.setup_work()
        author = self.user(self.author)
        for n in range(21):
            self.save(author, diary_save(item, base_revision=n, version=n))
        self.save(author, diary_save(item, day="2026-12-01"))
        token = self.read(manager, "/2026-12-02")["history_after"]
        suffix = "/2026-12-02/history?revision=21&after=" + token
        last = self.read(manager, suffix)
        self.assertEqual([1], [e["version"] for e in last["history"]])
        list_cursor = self.read(manager, "?limit=1")["after"]
        for invalid in (suffix.replace("12-02", "12-01", 1), suffix.replace("revision=21", "revision=1"),
                        suffix.replace(token, list_cursor), suffix + "&limit=20", suffix + "&after=" + token,
                        "/2026-12-02/history", "/2026-12-02/history?revision=21&after="):
            self.assertEqual(400, self.http(manager, "GET", self.path + invalid)[0])
        self.assertEqual(405, self.http(manager, "POST", self.path + suffix)[0])
        self.assertEqual(400, self.http(author, "GET", self.path + suffix)[0])
        account = self.manager["account"]
        self.db.execute("UPDATE project_members SET role='member' WHERE account_id=%s", (account,))
        self.assertEqual(403, self.http(manager, "GET", self.path + suffix)[0])
        renewed = self.user(self.manager)
        self.assertEqual(401, self.http(manager, "GET", self.path + suffix)[0])
        self.assertEqual(400, self.http(renewed, "GET", self.path + suffix)[0])
        suffix = "/2026-12-02/history?revision=21&after=" + self.read(renewed, "/2026-12-02")["history_after"]
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (account,))
        status, body = self.http(renewed, "GET", self.path + suffix)
        self.assertEqual((404, {"message"}), (status, set(body)))
        self.assertEqual(22, self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"])


    def test_list_historical_and_receipt_reads_wait_then_deny_without_content(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        self.save(member, diary_save(item_id, day="2026-12-02", work_done="Nội dung riêng tư"))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        self.save(manager, decision("approve", "2026-12-02", 1, 2))
        self.save(manager, decision("reopen", "2026-12-02", 1, 3, reason="Bổ sung"))
        second = diary_save(item_id, day="2026-12-02", base_revision=1, version=4,
                            work_done="Nội dung riêng tư bản hai")
        self.save(member, second)
        # A second day lets an authorized read issue a real signed continuation
        # cursor; the denial matrix must cover the app's cursor branch.
        self.save(member, diary_save(item_id, day="2026-12-01", work_done="Ngày trước"))
        continuation = self.read(member, "?limit=1")["after"]
        self.assertTrue(continuation, "authorized read did not issue a continuation cursor")
        workspace, project, account = (self.author[field] for field in
                                       ("workspace", "project", "account"))

        def durable():
            """Durable day/revision rows, event log and the committed receipt."""
            return (
                [dict(row) for row in self.db.execute("""SELECT diary_date, state, version, revision
                    FROM diary_days ORDER BY diary_date""").fetchall()],
                [dict(row) for row in self.db.execute("""SELECT diary_date, revision, work_done
                    FROM diary_revisions ORDER BY diary_date, revision""").fetchall()],
                self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"],
                [dict(row) for row in self.db.execute("""SELECT diary_date, action, command_key
                    FROM diary_events WHERE command_key=%s""", (second["key"],)).fetchall()],
            )

        before = durable()
        for suffix in ("", "/2026-12-02?revision=1", f"/commands/{second['key']}",
                       "?limit=1&after=" + continuation):
            with self.subTest(suffix=suffix):
                self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'member')
                    ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='member'""",
                                (workspace, project, account))
                member = self.user(self.author)
                outcome = {}

                def run():
                    try:
                        outcome["status"], outcome["body"] = self.http(
                            member, "GET", self.path + suffix)
                    except Exception as error:  # noqa: BLE001 - captured for assertion
                        outcome["error"] = error

                with held_membership(self.fixture, workspace, project, account) as blocker:
                    worker = Thread(target=run, daemon=True)
                    worker.start()
                    try:
                        wait_until_blocked(self.db, blocker.info.backend_pid,
                                           "diary read never blocked on the held membership lock")
                    except AssertionError as error:
                        worker.join(timeout=3)
                        raise AssertionError(f"{error}; alive={worker.is_alive()} outcome={outcome}") from error
                    blocker.execute("""DELETE FROM project_members
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                    (workspace, project, account))
                    blocker.execute("COMMIT")
                    worker.join(timeout=8)
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(404, outcome["status"], outcome.get("body"))
                self.assertEqual({"message": "Không tìm thấy hồ sơ hoặc dự án."}, outcome.get("body"))
                rendered = json.dumps(outcome.get("body"), ensure_ascii=False)
                for private in ("Nội dung riêng tư", "Ngày trước", "items", "revision_detail", "crew"):
                    self.assertNotIn(private, rendered)
                self.assertEqual(before, durable(),
                                 "the denied diary read changed contents/events/receipts")
        self.assertEqual(2, self.db.execute("SELECT count(*) AS n FROM diary_days").fetchone()["n"])
        self.assertEqual(6, self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"])

    def test_committed_decision_replay_waits_for_current_access(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        self.save(member, diary_save(item_id, day="2026-12-02"))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        approved = decision("approve", "2026-12-02", 1, 2, note="Đã đối chiếu")
        receipt = self.save(manager, approved)
        workspace, project, account = (self.manager[field] for field in
                                       ("workspace", "project", "account"))
        events = self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"]
        outcome = {}

        def run():
            try:
                outcome["status"], outcome["body"] = self.send(manager, approved)
            except Exception as error:  # noqa: BLE001 - captured for assertion
                outcome["error"] = error

        with held_membership(self.fixture, workspace, project, account) as blocker:
            worker = Thread(target=run, daemon=True)
            worker.start()
            wait_until_blocked(self.db, blocker.info.backend_pid,
                               "diary replay never blocked on the held membership lock")
            blocker.execute("""DELETE FROM project_members
                WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                            (workspace, project, account))
            blocker.execute("COMMIT")
            worker.join(timeout=8)
        self.assertNotIn("error", outcome, str(outcome.get("error")))
        self.assertEqual(404, outcome["status"], outcome.get("body"))
        self.assertEqual({"message": "Không tìm thấy hồ sơ hoặc dự án."}, outcome.get("body"))
        self.assertEqual(events, self.db.execute("SELECT count(*) AS n FROM diary_events").fetchone()["n"])
        self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'manager')
            ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='manager'""",
                        (workspace, project, account))
        self.assertEqual(receipt, self.read(self.user(self.manager), f"/commands/{approved['key']}"))

    def test_read_membership_wait_expiry_and_revocation_deny_without_content(self):
        _, item_id = self.setup_work()
        member = self.user(self.author)
        self.save(member, diary_save(item_id, day="2026-12-02", work_done="Nội dung riêng tư"))
        for n in range(1, 21):
            self.save(member, diary_save(item_id, base_revision=n, version=n))
        workspace, project, account = (self.author[field] for field in
                                       ("workspace", "project", "account"))
        for scenario, status in (("expiry", 401), ("revoked", 404),
                                 ("history-expiry", 401), ("history-revoked", 404)):
            with self.subTest(scenario=scenario):
                self.db.execute("UPDATE sandbox_credentials SET enabled=true WHERE account_id=%s",
                                (account,))
                self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'member')
                    ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='member'""",
                                (workspace, project, account))
                member = self.user(self.author)
                suffix = "/2026-12-02"
                if scenario.startswith("history-"):
                    token = self.read(member, suffix)["history_after"]
                    suffix += "/history?revision=21&after=" + token
                outcome = {}

                def run():
                    try:
                        outcome["status"], outcome["body"] = self.http(
                            member, "GET", self.path + suffix)
                    except Exception as error:  # noqa: BLE001 - captured for assertion
                        outcome["error"] = error

                with held_membership(self.fixture, workspace, project, account) as blocker:
                    worker = Thread(target=run, daemon=True)
                    if scenario.endswith("expiry"):
                        arm_expiry_for_lock_wait(self.db, account)
                    worker.start()
                    wait_until_blocked(self.db, blocker.info.backend_pid,
                                       "diary read never blocked on the held membership lock")
                    if scenario.endswith("expiry"):
                        wait_until_expired(self.db, account)
                    else:
                        blocker.execute("""DELETE FROM project_members
                            WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                        (workspace, project, account))
                    blocker.execute("COMMIT")
                    worker.join(timeout=8)
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(status, outcome["status"], outcome.get("body"))
                self.assertNotIn("Nội dung riêng tư",
                                 json.dumps(outcome.get("body"), ensure_ascii=False))
                self.assertEqual(1, self.db.execute(
                    "SELECT count(*) AS n FROM diary_days").fetchone()["n"])

    def test_decision_wait_on_project_lock_denies_without_event_or_receipt(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        self.save(member, diary_save(item_id, day="2026-12-02"))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        workspace, project, account = (self.manager[field] for field in
                                       ("workspace", "project", "account"))
        for scenario in ("expiry", "disabled"):
            with self.subTest(scenario=scenario):
                self.db.execute("UPDATE sandbox_credentials SET enabled=true WHERE account_id=%s",
                                (account,))
                self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'manager')
                    ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='manager'""",
                                (workspace, project, account))
                manager = self.user(self.manager)
                payload = decision("approve", "2026-12-02", 1, 2, note="Duyệt khi chờ khóa")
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
                        "SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || '/' || %s, 4709))",
                        (f"{workspace}/{project}",))
                    worker = Thread(target=run, daemon=True)
                    if scenario == "expiry":
                        arm_expiry_for_lock_wait(self.db, account)
                    worker.start()
                    wait_until_blocked(self.db, blocker.info.backend_pid,
                                       "diary decision never blocked on the held project lock")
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
                stored = self.db.execute("""SELECT state, version, revision FROM diary_days
                    WHERE diary_date='2026-12-02'""").fetchone()
                self.assertEqual(("submitted", 2, 1), tuple(stored[field] for field in
                                                            ("state", "version", "revision")))
                self.assertEqual(2, self.db.execute(
                    "SELECT count(*) AS n FROM diary_events").fetchone()["n"])
                self.db.execute("UPDATE sandbox_credentials SET enabled=true WHERE account_id=%s",
                                (account,))
                self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'manager')
                    ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='manager'""",
                                (workspace, project, account))
                self.assertEqual(404, self.http(self.user(self.manager), "GET",
                                                self.path + "/commands/" + payload["key"])[0])

    def test_database_seals_revisions_events_and_rejects_forged_transitions(self):
        manager = self.user(self.manager)
        version, ids = self.publish_boq(manager, boq_line("MONG"))
        first = schedule_item(boq_id=ids["MONG"])
        second = schedule_item(title="Công việc thứ hai", boq_id=ids["MONG"])
        self.publish_schedule(manager, version, first, second)
        member = self.user(self.author)
        self.save(member, diary_save(first["id"], day="2026-12-02"))
        self.save(member, decision("submit", "2026-12-02", 1, 1))
        self.save(manager, decision("approve", "2026-12-02", 1, 2))
        original = {table: self.db.execute(f"SELECT * FROM {table} ORDER BY 1,2,3").fetchall()
                    for table in ("diary_days", "diary_revisions", "diary_labor",
                                  "diary_materials", "diary_events")}
        for statement in ("UPDATE diary_revisions SET crew=crew",
                          "DELETE FROM diary_labor", "DELETE FROM diary_materials",
                          "UPDATE diary_events SET reason=reason", "DELETE FROM diary_events",
                          "UPDATE diary_days SET author_id=author_id", "DELETE FROM diary_days"):
            with self.subTest(statement=statement):
                with self.assertRaises(errors.InsufficientPrivilege), self.runtime.transaction():
                    self.runtime.execute(statement)
        for statement in ("UPDATE diary_revisions SET crew=crew", "UPDATE diary_labor SET trade=trade",
                          "UPDATE diary_materials SET name=name", "UPDATE diary_events SET reason=reason",
                          "DELETE FROM diary_revisions", "DELETE FROM diary_labor",
                          "DELETE FROM diary_materials", "DELETE FROM diary_events",
                          "DELETE FROM diary_days"):
            with self.subTest(owner=statement):
                with self.assertRaises(errors.CheckViolation), self.db.transaction():
                    self.db.execute(statement)
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute("UPDATE diary_days SET state='draft', version=version+1")
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute("""INSERT INTO diary_events (workspace_id,project_id,diary_date,version,
                revision,action,previous_state,state,actor_id,command_key,fingerprint)
                VALUES (%s,%s,'2026-12-02',4,1,'submit','approved','submitted',%s,%s,%s)""",
                           (self.author["workspace"], self.author["project"],
                            self.author["account"], uuid4(), token_bytes(32)))
        self.assertEqual(original, {table: self.db.execute(
            f"SELECT * FROM {table} ORDER BY 1,2,3").fetchall()
            for table in ("diary_days", "diary_revisions", "diary_labor",
                          "diary_materials", "diary_events")})
        self.assertEqual((1, "approved"),
                         (self.read(member, "/2026-12-02")["revision"],
                          self.read(member, "/2026-12-02")["state"]))
        self.save(manager, decision("reopen", "2026-12-02", 1, 3, reason="Kiểm tra khóa"))
        day = (self.author["workspace"], self.author["project"], "2026-12-02")
        sealed = {table: self.db.execute(f"SELECT * FROM {table} ORDER BY 1,2,3").fetchall()
                  for table in ("diary_days", "diary_revisions", "diary_labor",
                                "diary_materials", "diary_events")}
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute("""INSERT INTO diary_events (workspace_id,project_id,diary_date,version,
                revision,action,previous_state,state,actor_id,command_key,fingerprint)
                VALUES (%s,%s,%s,5,2,'save','reopened','reopened',%s,%s,%s)""",
                           (*day, self.author["account"], uuid4(), token_bytes(32)))
            self.db.execute("""INSERT INTO diary_revisions (workspace_id,project_id,diary_date,revision,
                schedule_revision,schedule_item_id,boq_version,boq_item_id,crew,work_done,weather,
                labor_count,material_count,author_id)
                VALUES (%s,%s,%s,2,1,%s,1,%s,'Tổ',%s,'sunny',1,0,%s)""",
                           (*day, second["id"], ids["MONG"], "Nội dung", self.author["account"]))
            self.db.execute("UPDATE diary_days SET version=5, revision=2 WHERE workspace_id=%s AND project_id=%s AND diary_date=%s", day)
        with self.assertRaises(errors.CheckViolation), self.db.transaction():
            self.db.execute("""INSERT INTO diary_events (workspace_id,project_id,diary_date,version,
                revision,action,previous_state,state,actor_id,command_key,fingerprint)
                VALUES (%s,%s,%s,5,2,'save','reopened','reopened',%s,%s,%s)""",
                           (*day, self.author["account"], uuid4(), token_bytes(32)))
            self.db.execute("""INSERT INTO diary_revisions (workspace_id,project_id,diary_date,revision,
                schedule_revision,schedule_item_id,boq_version,boq_item_id,crew,work_done,weather,
                labor_count,material_count,author_id)
                VALUES (%s,%s,%s,2,1,%s,1,%s,'Tổ',%s,'sunny',0,0,%s)""",
                           (*day, second["id"], ids["MONG"], "Nội dung", self.author["account"]))
            self.db.execute("UPDATE diary_days SET version=5, revision=2 WHERE workspace_id=%s AND project_id=%s AND diary_date=%s", day)
        self.assertEqual(sealed["diary_days"], self.db.execute(
            "SELECT * FROM diary_days ORDER BY 1,2,3").fetchall())
        self.assertEqual((4, 1, "reopened"), tuple(self.read(member, "/2026-12-02")[key]
                                                   for key in ("version", "revision", "state")))

    def test_schedule_revision_pins_do_not_drift(self):
        manager = self.user(self.manager)
        version, ids = self.publish_boq(manager, boq_line("MONG"))
        first = schedule_item(boq_id=ids["MONG"], start="2026-12-01", finish="2026-12-10")
        second = schedule_item(title="Cốp pha", boq_id=ids["MONG"], start="2026-12-01",
                               finish="2026-12-03")
        self.publish_schedule(manager, version, first, second)
        member = self.user(self.author)
        self.save(member, diary_save(first["id"], day="2026-12-02"))
        self.publish_schedule(manager, version, first | {"start_on": "2026-12-05",
                                                         "finish_on": "2026-12-12"},
                              second | {"start_on": "2026-12-01", "finish_on": "2026-12-03"},
                              base_revision=1)
        pinned = self.read(member, "/2026-12-02")
        self.assertEqual((1, "2026-12-01", "2026-12-10"),
                         (pinned["revision_detail"]["schedule_revision"],
                          pinned["revision_detail"]["planned_start_on"],
                          pinned["revision_detail"]["planned_finish_on"]))
        self.assertEqual(409, self.send(member, diary_save(first["id"], day="2026-12-02"))[0])
        corrected = self.save(member, diary_save(first["id"], day="2026-12-02", base_revision=1,
                                                 version=1,
                                                 work_done="Bản sửa trong cửa sổ đã ghim"))
        self.assertEqual(2, corrected["revision"])
        self.assertEqual(409, self.send(member, diary_save(first["id"], day="2026-12-02",
                                                           key=str(uuid4())))[0])
        self.assertEqual(400, self.send(member, diary_save(second["id"], day="2026-12-05",
                                                           key=str(uuid4())))[0])
        self.save(member, diary_save(first["id"], day="2026-12-07"))
        detail = self.read(member, "/2026-12-07")
        self.assertEqual((2, "2026-12-05", "2026-12-12"),
                         (detail["revision_detail"]["schedule_revision"],
                          detail["revision_detail"]["planned_start_on"],
                          detail["revision_detail"]["planned_finish_on"]))
        self.assertEqual(400, self.send(member, diary_save(second["id"], day="2026-12-04",
                                                           key=str(uuid4())))[0])

    def test_duplicate_and_competing_commands_commit_once_across_replicas(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        cursor_key = token_bytes(32).hex()
        _, primary_url = self.start_process(self.fixture, cursor_key)
        _, replica_url = self.start_process(self.fixture, cursor_key)
        primary_jar = next(handler.cookiejar for handler in member.handlers
                           if isinstance(handler, HTTPCookieProcessor))
        replica_jar = CookieJar()
        for cookie in primary_jar:
            replica_jar.set_cookie(copy(cookie))
        replica_client = build_opener(HTTPCookieProcessor(replica_jar))

        def race(left, right, left_client, right_client):
            start = Barrier(2)

            def send(payload, caller, origin):
                start.wait(timeout=5)
                return self.send(caller, payload, base=origin)

            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(send, left, left_client, primary_url)
                second = pool.submit(send, right, right_client, replica_url)
                return first.result(timeout=10), second.result(timeout=10)

        draft = diary_save(item_id, day="2026-12-02")
        duplicates = race(draft, draft, member, replica_client)
        self.assertEqual(201, duplicates[0][0], duplicates)
        self.assertEqual(duplicates[0], duplicates[1])
        candidates = (diary_save(item_id, day="2026-12-03", work_done="Bản một"),
                      diary_save(item_id, day="2026-12-03", work_done="Bản hai"))
        outcomes = race(candidates[0], candidates[1], member, replica_client)
        self.assertEqual([201, 409], sorted(status for status, _ in outcomes))
        winner = 0 if outcomes[0][0] == 201 else 1
        stored = self.read(member, "/2026-12-03")
        self.assertEqual(candidates[winner]["work_done"], stored["revision_detail"]["work_done"])
        for index, payload in enumerate(candidates):
            path = "/commands/" + payload["key"]
            if index == winner:
                self.assertEqual(outcomes[winner][1],
                                 {key: self.read(member, path)[key] for key in
                                  ("diary_date", "version", "revision", "state", "action",
                                   "occurred_at")})
            else:
                self.assertEqual(404, self.http(member, "GET", self.path + path)[0])
        save = diary_save(item_id, day="2026-12-04", base_revision=0)
        self.save(member, save)
        revision = diary_save(item_id, day="2026-12-04", base_revision=1, version=1,
                              work_done="Bản sửa")
        submission = decision("submit", "2026-12-04", 1, 1)
        outcomes = race(revision, submission, member, replica_client)
        statuses = sorted(status for status, _ in outcomes)
        self.assertEqual(409, statuses[1], outcomes)
        self.assertIn(statuses[0], (200, 201), outcomes)
        final = self.read(member, "/2026-12-04")
        self.assertIn((final["state"], final["revision"]), (("submitted", 1), ("draft", 2)))
        self.assertEqual(1, self.db.execute(
            "SELECT count(*) AS n FROM diary_days WHERE diary_date='2026-12-04'").fetchone()["n"])

    def test_database_failure_rolls_back_all_history_and_same_key_recovers(self):
        manager, item_id = self.setup_work()
        member = self.user(self.author)
        draft = diary_save(item_id, day="2026-12-02")
        with self.db.transaction():
            self.db.execute("""CREATE FUNCTION test_diary_cancel() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'Synthetic interrupted diary' USING ERRCODE = '57014';
                END;
                $$""")
            self.db.execute("REVOKE ALL ON FUNCTION test_diary_cancel() FROM PUBLIC")
            self.db.execute("""CREATE TRIGGER test_diary_cancel BEFORE INSERT ON diary_materials
                FOR EACH ROW EXECUTE FUNCTION test_diary_cancel()""")
        self.assertEqual(503, self.send(member, draft)[0])
        for table in ("diary_days", "diary_revisions", "diary_labor", "diary_materials",
                      "diary_events"):
            self.assertEqual(0, self.db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"],
                             table)
        receipt_path = "/commands/" + draft["key"]
        self.assertEqual(404, self.http(member, "GET", self.path + receipt_path)[0])
        with self.db.transaction():
            self.db.execute("DROP TRIGGER test_diary_cancel ON diary_materials")
            self.db.execute("DROP FUNCTION test_diary_cancel()")
        first = self.save(member, draft)
        self.assertEqual({key: first[key] for key in ("diary_date", "version", "revision", "state")},
                         {key: self.read(member, receipt_path)[key] for key in
                          ("diary_date", "version", "revision", "state")})
        detail = self.read(member, "/2026-12-02")
        self.assertEqual((1, 2), (detail["revision"], detail["revision_detail"]["labor_count"]))
        self.assertEqual(["save"], [row["action"] for row in detail["history"]])


class DiaryUpgradeTests(BrowserFixture):
    def setUp(self):
        self.fixture = PostgresFixture(self)
        self.stack = self.enterContext(ExitStack())

    def test_populated_009_upgrade_keeps_history_and_accepts_pinned_diary(self):
        fixture, db = self.fixture, self.fixture.owner
        with TemporaryDirectory() as directory:
            for migration in MIGRATIONS.glob("00[1-9]_*.sql"):
                copyfile(migration, Path(directory, migration.name))
            fixture.migrate(Path(directory))
        old_migrations = db.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(list(range(1, 10)), [int(row["name"][:3]) for row in old_migrations])
        author_scope, manager_scope, _ = historical_material(db)
        logins = {}
        for scope, display in ((author_scope, "Hiện trường cũ"), (manager_scope, "Quản lý cũ")):
            login = "diary-" + uuid4().hex[:10]
            salt = token_bytes(16)
            password = token_urlsafe(20)
            db.execute("""INSERT INTO sandbox_credentials (account_id,login,display_name,salt,verifier)
                VALUES (%s,%s,%s,%s,%s)""", (scope.actor, login, display, salt,
                                              password_verifier(password, salt)))
            logins[scope.actor] = dict(login=login, password=password)

        project = (author_scope.workspace, author_scope.project)
        work_id, key = uuid4(), uuid4()
        rows = [boq_line("MONG")]
        fingerprint = sha256(json.dumps([0, rows], sort_keys=True,
                                        separators=(",", ":")).encode("ascii")).digest()
        with db.transaction():
            db.execute("""INSERT INTO boq_work_items (workspace_id,project_id,id,code,unit)
                VALUES (%s,%s,%s,'MONG','m3')""", (*project, work_id))
            db.execute("""INSERT INTO boq_lines (workspace_id,project_id,version,row_count,position,
                work_item_id,name,unit,quantity,rate_vnd)
                VALUES (%s,%s,1,1,1,%s,'Hạng mục MONG','m3',10.125,1000)""", (*project, work_id))
            db.execute("""INSERT INTO boq_baselines (workspace_id,project_id,version,row_count,total_vnd,
                actor_id,command_key,fingerprint) VALUES (%s,%s,1,1,10125,%s,%s,%s)""",
                       (*project, manager_scope.actor, key, fingerprint))
        work_item = schedule_item(title="Đổ bê tông cũ", boq_id=str(work_id))
        schedule_receipt = schedule.change(db, manager_scope, dict(
            key=str(uuid4()), base_revision=0, boq_version=1, items=[work_item]))
        self.assertEqual((1, 1), (schedule_receipt["revision"], schedule_receipt["boq_version"]))
        old_material = historical_snapshot(db)
        old_boq = (db.execute("SELECT * FROM boq_baselines ORDER BY version").fetchall(),
                   db.execute("SELECT * FROM boq_work_items ORDER BY id").fetchall(),
                   db.execute("SELECT * FROM boq_lines ORDER BY version,position").fetchall())
        old_schedule = (db.execute("SELECT * FROM schedule_revisions ORDER BY revision").fetchall(),
                        db.execute("SELECT * FROM schedule_items ORDER BY position").fetchall(),
                        db.execute("SELECT * FROM schedule_dates ORDER BY revision,item_id").fetchall(),
                        db.execute("SELECT * FROM schedule_dependencies ORDER BY item_id,position").fetchall())

        fixture.migrate()
        fixture.configure()
        after = db.execute("SELECT * FROM schema_migrations ORDER BY name").fetchall()
        self.assertEqual(old_migrations, after[:9])
        self.assertEqual(["010_daily_diary.sql", "011_installed_quantities.sql",
                          "012_counterparties_agreements.sql", "013_allowances_purchases.sql",
                          "014_deliveries_stock.sql", "015_site_attendance.sql",
                          "016_certification.sql", "017_claims_advances.sql",
                          "018_payables.sql", "019_budget_cashflow.sql",
                          "020_successor_debit.sql", "021_claim_list_indexes.sql",
                          "022_payable_adjustment_approval.sql", "023_allowance_approval.sql"],
                         [row["name"] for row in after[9:]])
        validate_runtime(fixture.runtime(), fixture.schema)
        self.primary = self.start(App(fixture.runtime_dsn, fixture.schema, "http://127.0.0.1:8765",
                                      token_bytes(32)))
        author = self.user(logins[author_scope.actor])
        manager = self.user(logins[manager_scope.actor])
        path = f"/api/workspaces/{author_scope.workspace}/projects/{author_scope.project}"
        status, empty = self.http(author, "GET", path + "/diary")
        self.assertEqual((200, []), (status, empty["items"]))
        draft = diary_save(work_item["id"], day="2026-12-02")
        status, saved = self.http(author, "POST", path + "/diary", draft)
        self.assertEqual(201, status, saved)
        self.http(author, "POST", path + "/diary",
                  decision("submit", "2026-12-02", 1, 1, key=str(uuid4())))
        status, approved = self.http(manager, "POST", path + "/diary",
                                     decision("approve", "2026-12-02", 1, 2, note="Duyệt sau nâng cấp"))
        self.assertEqual((200, "approved", 1), (status, approved["state"], approved["revision"]))
        status, detail = self.http(author, "GET", path + "/diary/2026-12-02")
        self.assertEqual((200, "approved", str(work_id)),
                         (status, detail["state"], detail["revision_detail"]["boq_item_id"]))
        self.assertEqual(old_material, historical_snapshot(db))
        self.assertEqual(old_boq, (db.execute("SELECT * FROM boq_baselines ORDER BY version").fetchall(),
                                   db.execute("SELECT * FROM boq_work_items ORDER BY id").fetchall(),
                                   db.execute("SELECT * FROM boq_lines ORDER BY version,position").fetchall()))
        self.assertEqual(old_schedule, (
            db.execute("SELECT * FROM schedule_revisions ORDER BY revision").fetchall(),
            db.execute("SELECT * FROM schedule_items ORDER BY position").fetchall(),
            db.execute("SELECT * FROM schedule_dates ORDER BY revision,item_id").fetchall(),
            db.execute("SELECT * FROM schedule_dependencies ORDER BY item_id,position").fetchall()))
        fixture.migrate()
        fixture.configure()
        self.assertEqual((201, saved), self.http(author, "POST", path + "/diary", draft))
