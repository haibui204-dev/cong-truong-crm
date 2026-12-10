"""Bounded read contracts against isolated synthetic, loopback-only databases.

These are deterministic correctness/query-count regressions, not throughput or
production-capacity benchmarks. Large fixtures are inserted directly so their
read behavior cannot contaminate the separate workflow test database.
"""
from contextlib import closing
import http.client
import importlib.util
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "pilot"))
SPEC = importlib.util.spec_from_file_location("pilot_read_server", ROOT / "pilot/server.py")
P = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(P)


def key(kind, number):
    return f"{kind:02x}{number:022x}"


class BoundedReadTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / "reads.sqlite"
        self.passwords = P.init(self.path)
        self.cookies = {}
        self.server = P.Sandbox(self.path, business_date=lambda: "2026-11-30")
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=3)
        self.temporary.cleanup()

    def request(self, method, path, cookie=None, data=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        headers = {"Cookie": cookie} if cookie else {}
        if data is not None:
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, None if data is None else json.dumps(data), headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read()), dict(response.getheaders())
        finally:
            connection.close()

    def login(self, user="pm-a"):
        if user not in self.cookies:
            status, body, headers = self.request("POST", "/api/login", data={
                "user": user, "password": self.passwords[user]})
            self.assertEqual((status, body["user"]), (200, user))
            self.cookies[user] = headers["Set-Cookie"].split(";", 1)[0]
        return self.cookies[user]

    def get(self, path, user="pm-a", **query):
        target = path + ("?" + urlencode(query) if query else "")
        status, body, _ = self.request("GET", target, self.login(user))
        self.assertEqual(status, 200, body)
        return body

    def page(self, path, user="pm-a", **query):
        body = self.get(path, user, **query)
        self.assertIsInstance(body, dict)
        self.assertIsInstance(body["items"], list)
        self.assertEqual(body["limit"], query.get("limit", 50))
        self.assertLessEqual(len(body["items"]), body["limit"])
        self.assertTrue(body["next_cursor"] is None or isinstance(body["next_cursor"], str))
        return body

    def all_items(self, path, user="pm-a", **query):
        rows, seen = [], set()
        while True:
            page = self.page(path, user, **query)
            rows.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                return rows
            self.assertNotIn(cursor, seen, "Pagination must advance")
            seen.add(cursor)
            query = {**query, "cursor": cursor}

    def seed_tasks(self, count, start=1, assignee="site-a", project="A", due="2026-12-01"):
        with closing(P.db(self.path)) as connection, connection:
            connection.executemany("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,1)", [
                (key(1 if project == "A" else 9, number), project, f"Việc mẫu {number:04d}",
                 "Phạm vi giả", "Đầu ra giả", due, assignee, "todo")
                for number in range(start, start + count)])

    def test_page_limits_order_cursor_scope_and_revocation(self):
        self.seed_tasks(125)
        path = "/api/projects/A/tasks"
        first = self.page(path)
        self.assertEqual(len(first["items"]), 50)
        self.assertIsNotNone(first["next_cursor"])
        self.assertEqual(len(self.page(path, limit=100)["items"]), 100)
        rows = self.all_items(path, limit=17)
        self.assertEqual([row["id"] for row in rows], [key(1, number) for number in range(1, 126)])
        self.assertEqual(len({row["id"] for row in rows}), 125)
        last = self.page(path, limit=100, cursor=self.page(path, limit=100)["next_cursor"])
        self.assertEqual((len(last["items"]), last["next_cursor"]), (25, None))

        manager = self.login()
        for query in ("limit=0", "limit=-1", "limit=101", "limit=1.5", "limit=no", "limit=",
                      "limit=2&limit=3", "q=a&q=b", "cursor=a&cursor=b", "unknown=value",
                      "cursor=not-a-cursor", "cursor=" + "x" * 8192):
            with self.subTest(query=query[:80]):
                self.assertEqual(self.request("GET", path + "?" + query, manager)[0], 400)

        cursor = self.page(path, limit=2)["next_cursor"]
        for target, user, params, expected in [
            (path, "pm-a", {"limit": 3, "cursor": cursor}, 400),
            (path, "pm-a", {"limit": 2, "cursor": cursor, "q": "Việc"}, 400),
            (path, "site-a", {"limit": 2, "cursor": cursor}, 400),
            ("/api/projects/A/proposals", "pm-a", {"limit": 2, "cursor": cursor}, 400),
            (path, "site-b", {"limit": 2, "cursor": cursor}, 404),
        ]:
            with self.subTest(target=target, user=user, params=params):
                self.assertEqual(self.request("GET", target + "?" + urlencode(params), self.login(user))[0], expected)
        self.assertEqual(self.request("GET", path + "?" + urlencode({"limit": 2, "cursor": cursor}))[0], 401)
        with closing(P.db(self.path)) as connection, connection:
            connection.execute("DELETE FROM payment_roles WHERE project='A' AND user='pm-a'")
            connection.execute("DELETE FROM members WHERE project='A' AND user='pm-a'")
        self.assertEqual(self.request("GET", path + "?" + urlencode({"limit": 2, "cursor": cursor}), manager)[0], 404)

    def test_search_is_literal_accent_folded_and_uses_authorized_proposal_snapshot(self):
        self.seed_tasks(3)
        proposal = key(2, 1)
        with closing(P.db(self.path)) as connection, connection:
            connection.execute("UPDATE tasks SET title='Bê tông Đà Nẵng' WHERE id=?", (key(1, 1),))
            connection.execute("UPDATE tasks SET title='Vật tư 100%_mẫu' WHERE id=?", (key(1, 2),))
            connection.execute("INSERT INTO proposals VALUES(?,?,?,?,?,900,'returned',3,1)",
                               (proposal, "A", "site-a", "Bí mật bản đang sửa", "Nháp riêng"))
            connection.execute("INSERT INTO proposal_revisions VALUES(?,1,?,?,900,1)",
                               (proposal, "Tiêu đề đã trình", "Căn cứ đã trình"))
            connection.execute("INSERT INTO proposal_decisions VALUES(?,1,'pm-a','returned','Bổ sung',2)", (proposal,))
        self.assertEqual([row["id"] for row in self.page("/api/projects/A/tasks", q="be tong da nang")["items"]], [key(1, 1)])
        self.assertEqual([row["id"] for row in self.page("/api/projects/A/tasks", q="%_")["items"]], [key(1, 2)])
        self.assertEqual(self.page("/api/projects/A/tasks", q="Không tìm thấy")["items"], [])
        self.assertEqual(self.page("/api/projects/A/proposals", q="bi mat")["items"], [])
        self.assertEqual([row["id"] for row in self.page("/api/projects/A/proposals", "site-a", q="bi mat")["items"]], [proposal])
        visible = self.page("/api/projects/A/proposals", q="tieu de da trinh")["items"]
        self.assertEqual([(row["id"], row["title"]) for row in visible], [(proposal, "Tiêu đề đã trình")])

    def test_inbox_filters_and_metrics_cover_all_authorized_pages_and_projects(self):
        with closing(P.db(self.path)) as connection, connection:
            # Current main adds the soft-revocation `active` column to members.
            connection.execute("INSERT INTO members(project,user,role) VALUES('B','pm-a','worker')")
        for index, due in enumerate(("2026-11-29", "2026-11-30", "2026-12-06", "2026-12-07")):
            self.seed_tasks(30, start=index * 30 + 1, assignee="pm-a", due=due)
        self.seed_tasks(1, assignee="pm-a", project="B", due="2026-11-29")
        with closing(P.db(self.path)) as connection, connection:
            connection.execute("UPDATE tasks SET title='Bê tông ngoài trang đầu' WHERE id=?", (key(1, 90),))
            connection.execute("INSERT INTO proposals VALUES(?,?,?,?,?,900,'submitted',2,1)",
                               (key(2, 1), "A", "site-a", "Vật tư chưa có hạn", "Căn cứ giả"))
            connection.execute("INSERT INTO proposal_revisions VALUES(?,1,?,?,900,1)",
                               (key(2, 1), "Vật tư chưa có hạn", "Căn cứ giả"))
        path = "/api/inbox"
        initial = self.page(path, limit=2)
        self.assertEqual(initial["summary"], {"total": 122, "overdue": 31, "today": 30})
        self.assertEqual((initial["matched"], initial["business_date"]), (122, "2026-11-30"))
        for due, count in (("all", 122), ("overdue", 31), ("today", 30), ("week", 60), ("undated", 1)):
            with self.subTest(due=due):
                filtered = self.page(path, limit=7, due=due)
                self.assertEqual(filtered["matched"], count)
                self.assertEqual(filtered["summary"], initial["summary"])
                rows = self.all_items(path, limit=7, due=due)
                self.assertEqual(len(rows), count)
                self.assertEqual(len({(row["kind"], row["id"]) for row in rows}), count)
        found = self.page(path, q="be tong", due="week")
        self.assertEqual((found["matched"], [row["id"] for row in found["items"]]), (1, [key(1, 90)]))
        self.assertEqual(found["summary"], initial["summary"])
        self.assertEqual(self.page(path, q="no such synthetic record")["matched"], 0)
        self.assertEqual(self.page(path, "site-b")["summary"], {"total": 0, "overdue": 0, "today": 0})
        changed = urlencode({"limit": 2, "due": "today", "cursor": initial["next_cursor"]})
        self.assertEqual(self.request("GET", path + "?" + changed, self.login())[0], 400)
        self.assertEqual(self.request("GET", path + "?due=invalid", self.login())[0], 400)

    def seed_histories(self, revisions=61):
        proposal, technical, commercial, payment = (key(kind, 1) for kind in (2, 3, 4, 5))
        with closing(P.db(self.path)) as connection, connection:
            connection.execute("INSERT INTO proposals VALUES(?,?,?,?,?,900,'submitted',?,?)",
                               (proposal, "A", "site-a", "Đề xuất lịch sử", "Căn cứ giả", revisions * 2, revisions))
            connection.execute("INSERT INTO technical_cases VALUES(?,?,?,?,?,?,?,?,'submitted')",
                               (technical, "A", "site-a", "Kỹ thuật lịch sử", "acceptance", "2026-12-01", revisions, revisions * 2 - 1))
            connection.execute("INSERT INTO commercial_cases VALUES(?,?,?,?,?,?,?,'review',?,?)",
                               (commercial, "A", "site-a", "contract", "Thương mại lịch sử", "2026-12-01", "MAU-GOC", revisions, revisions * 2 - 1))
            for revision in range(1, revisions + 1):
                connection.execute("INSERT INTO proposal_revisions VALUES(?,?,?,?,900,?)",
                                   (proposal, revision, f"Đề xuất bản {revision}", "Căn cứ giả", revision))
                connection.execute("INSERT INTO technical_revisions VALUES(?,?,?,?,?,?)",
                                   (technical, revision, f"MAU-KT-{revision:03d}", "Phạm vi giả", f"Minh chứng {revision}", revision))
                payload = json.dumps({"reference": f"MAU-TM-{revision:03d}", "content": f"Phạm vi {revision}"})
                connection.execute("INSERT INTO commercial_revisions VALUES(?,?,?,?)", (commercial, revision, payload, revision))
                connection.execute("INSERT INTO commercial_events VALUES(?,?,?,'site-a','submit','Giả','review',?)",
                                   (commercial, revision * 2 - 1, revision, revision * 2 - 1))
                if revision < revisions:
                    connection.execute("INSERT INTO proposal_decisions VALUES(?,?,'pm-a','returned','Bổ sung',?)", (proposal, revision, revision))
                    connection.execute("INSERT INTO technical_decisions VALUES(?,?,'pm-a','returned','Bổ sung',?)", (technical, revision, revision))
                    connection.execute("INSERT INTO commercial_events VALUES(?,?,?,'pm-a','return','Bổ sung','returned',?)",
                                       (commercial, revision * 2, revision, revision * 2))
            connection.execute("INSERT INTO payment_cases VALUES(?,?,?,?,?,?,?,1,'completed',5)",
                               (payment, "A", "site-a", "Thanh toán lịch sử", "MAU-HOA-DON", "MAU-KY", "2026-12-01"))
            previous = None
            for version, (actor, state) in enumerate((
                    ("site-a", "technical_review"), ("pm-a", "finance_review"),
                    ("finance-a", "approval"), ("director-a", "approved"), ("archive-a", "completed")), 1):
                connection.execute("INSERT INTO payment_case_events VALUES(?,?,?,?,?,'Căn cứ giả',?)",
                                   (payment, version, actor, previous, state, version))
                previous = state
        return {"proposals": proposal, "technical": technical, "commercial": commercial, "payment-cases": payment}

    def test_histories_are_bounded_continuable_and_object_authorized(self):
        records = self.seed_histories()
        for kind, identifier in records.items():
            with self.subTest(kind=kind):
                direct = f"/api/{kind}/{identifier}"
                detail = self.get(direct, "site-a")
                expected = 5 if kind == "payment-cases" else 61
                self.assertEqual(len(detail["history"]), min(expected, 50))
                self.assertEqual(detail["history_limit"], 50)
                self.assertEqual(detail["history_next_cursor"] is None, expected <= 50)
                if expected > 50:
                    remaining = self.page(direct + "/history", "site-a", limit=50, cursor=detail["history_next_cursor"])
                    self.assertEqual((len(remaining["items"]), remaining["next_cursor"]), (11, None))
                history = self.all_items(direct + "/history", "site-a", limit=17 if expected > 50 else 2)
                self.assertEqual(len(history), expected)
                field = "version" if kind == "payment-cases" else "revision"
                self.assertEqual({row[field] for row in history}, set(range(1, expected + 1)))
                self.assertEqual(self.request("GET", direct + "/history")[0], 401)
                self.assertEqual(self.request("GET", direct + "/history", self.login("site-b"))[0], 404)
                summary = self.page(f"/api/projects/A/{kind}", "site-a")["items"][0]
                self.assertNotIn("history", summary)
                self.assertNotIn("events", summary)
                if kind in ("technical", "commercial"):
                    self.assertIn("latest", summary)
                    self.assertIsInstance(summary["actions"], list)
        direct = "/api/commercial/" + records["commercial"]
        detail = self.get(direct, "site-a")
        self.assertEqual((len(detail["events"]), detail["events_limit"]), (50, 50))
        self.assertIsNotNone(detail["events_next_cursor"])
        events = self.all_items(direct + "/events", "site-a")
        self.assertEqual({row["version"] for row in events}, set(range(1, 122)))
        self.assertEqual(self.request("GET", direct + "/events", self.login("site-b"))[0], 404)
        cursor = self.page(direct + "/history", "site-a", limit=2)["next_cursor"]
        self.assertEqual(self.request("GET", direct + "/events?" + urlencode({"limit": 2, "cursor": cursor}), self.login("site-a"))[0], 400)

        with closing(P.db(self.path)) as connection, connection:
            connection.execute("INSERT INTO proposals VALUES(?,?,?,?,?,900,'draft',1,0)",
                               (key(2, 2), "A", "site-a", "Nháp riêng", "Không công khai"))
        private = "/api/proposals/" + key(2, 2) + "/history"
        self.assertEqual(self.page(private, "site-a")["items"], [])
        self.assertEqual(self.request("GET", private, self.login())[0], 404)

    def test_finance_balances_include_all_payment_pages_and_options_are_searchable(self):
        proposal, obligation, supplier = key(2, 1), key(6, 1), key(7, 1)
        with closing(P.db(self.path)) as connection, connection:
            connection.executemany("INSERT INTO suppliers VALUES('A',?,?)", [
                (key(7, number), f"Nhà cung cấp {number:03d}") for number in range(1, 111)])
            for number in range(1, 62):
                identifier = key(2, number)
                connection.execute("INSERT INTO proposals VALUES(?,?,?,?,?,900000,'approved',3,1)",
                                   (identifier, "A", "site-a", f"Đề xuất duyệt {number:03d}", "Căn cứ giả"))
                connection.execute("INSERT INTO proposal_revisions VALUES(?,1,?,?,900000,1)",
                                   (identifier, f"Đề xuất duyệt {number:03d}", "Căn cứ giả"))
                connection.execute("INSERT INTO proposal_decisions VALUES(?,1,'pm-a','approved','Đủ',2)", (identifier,))
            connection.execute("INSERT INTO obligations VALUES('A',?,?,1,?,900000,'pm-a',3)",
                               (obligation, proposal, supplier))
            connection.executemany("INSERT INTO payment_records VALUES('A',?,?,1000,'pm-a',4)", [
                (obligation, f"READ-{number:03d}") for number in range(1, 106)])
        finance = self.page("/api/projects/A/finance", limit=1)
        row = finance["items"][0]
        self.assertEqual((row["amount_vnd"], row["paid_vnd"], row["balance_vnd"]), (900000, 105000, 795000))
        self.assertNotIn("vouchers", row)
        payments = "/api/projects/A/finance/" + obligation + "/payments"
        self.assertEqual(len(self.page(payments)["items"]), 50)
        vouchers = self.all_items(payments, limit=17)
        self.assertEqual((len(vouchers), sum(value["amount_vnd"] for value in vouchers)), (105, 105000))
        self.assertEqual(len({value["voucher"] for value in vouchers}), 105)
        self.assertEqual(self.page("/api/projects/A/finance", limit=1)["items"][0]["balance_vnd"], 795000)
        eligible = self.all_items("/api/projects/A/finance/eligible")
        self.assertEqual(len(eligible), 60)
        self.assertNotIn(proposal, {value["id"] for value in eligible})
        self.assertEqual([value["id"] for value in self.page("/api/projects/A/finance/eligible", q="duyet 061")["items"]], [key(2, 61)])
        self.assertEqual(len(self.all_items("/api/projects/A/suppliers")), 110)
        self.assertEqual([value["id"] for value in self.page("/api/projects/A/suppliers", q="cung cap 110")["items"]], [key(7, 110)])
        for path in (payments, "/api/projects/A/finance/eligible", "/api/projects/A/finance"):
            with self.subTest(path=path):
                self.assertEqual(self.request("GET", path, self.login("site-a"))[0], 403)
                self.assertEqual(self.request("GET", path, self.login("site-b"))[0], 404)

    def test_other_collections_and_single_project_keep_authorization(self):
        for path in ("/api/projects", "/api/projects/A/members", "/api/projects/A/audit",
                     "/api/projects/A/travel", "/api/projects/A/correspondence",
                     "/api/projects/A/intake-samples", "/api/projects/A/acceptance-options"):
            with self.subTest(path=path):
                self.page(path, limit=2)
                self.assertEqual(self.request("GET", path)[0], 401)
                self.assertEqual(self.request("GET", path + "?unsupported=1", self.login())[0], 400)
                if path != "/api/projects":
                    self.assertEqual(self.request("GET", path, self.login("site-b"))[0], 404)
        self.assertEqual(self.get("/api/projects/A")["id"], "A")
        self.assertEqual(self.request("GET", "/api/projects/A", self.login("site-b"))[0], 404)

    def test_unicode_sort_keys_keep_cursor_continuations_usable(self):
        names = ["😀" * 149 + suffix for suffix in ("A", "B", "C")]
        for name in names:
            status, body, _ = self.request("POST", "/api/projects/A/suppliers",
                                           self.login(), {"name": name})
            self.assertEqual(status, 201, body)
        rows = self.all_items("/api/projects/A/suppliers", limit=1)
        self.assertEqual([row["name"] for row in rows], names)

    def seed_query_rows(self, start, stop):
        self.seed_tasks(stop - start, start=start, assignee="pm-a")
        with closing(P.db(self.path)) as connection, connection:
            for number in range(start, stop):
                proposal, technical, commercial, payment = (key(kind, number) for kind in (2, 3, 4, 5))
                connection.execute("INSERT INTO proposals VALUES(?,?,?,?,?,900,'submitted',2,1)",
                                   (proposal, "A", "site-a", f"Đề xuất {number}", "Căn cứ giả"))
                connection.execute("INSERT INTO proposal_revisions VALUES(?,1,?,?,900,1)",
                                   (proposal, f"Đề xuất {number}", "Căn cứ giả"))
                connection.execute("INSERT INTO technical_cases VALUES(?,?,?,?,?,?,2,3,'submitted')",
                                   (technical, "A", "site-a", f"Kỹ thuật {number}", "drawing", "2026-12-01"))
                for revision in (1, 2):
                    connection.execute("INSERT INTO technical_revisions VALUES(?,?,?,?,?,1)",
                                       (technical, revision, f"MAU-KT-{revision}", "Phạm vi", "Minh chứng"))
                connection.execute("INSERT INTO technical_decisions VALUES(?,1,'pm-a','returned','Bổ sung',1)", (technical,))
                connection.execute("INSERT INTO payment_cases VALUES(?,?,?,?,?,?,?,1,'technical_review',1)",
                                   (payment, "A", "site-a", f"Thanh toán {number}", "MAU-HOA-DON", "MAU-KY", "2026-12-01"))
                connection.execute("INSERT INTO payment_case_events VALUES(?,1,'site-a',NULL,'technical_review','Giả',1)", (payment,))
                connection.execute("INSERT INTO commercial_cases VALUES(?,?,?,?,?,?,?,'review',2,3)",
                                   (commercial, "A", "site-a", "contract", f"Thương mại {number}", "2026-12-01", "MAU-GOC"))
                for revision in (1, 2):
                    connection.execute("INSERT INTO commercial_revisions VALUES(?,?,?,1)",
                                       (commercial, revision, json.dumps({"reference": f"MAU-TM-{revision}", "content": "Phạm vi"})))
                connection.executemany("INSERT INTO commercial_events VALUES(?,?,?,?,?,?,?,1)", [
                    (commercial, 1, 1, "site-a", "submit", "Giả", "review"),
                    (commercial, 2, 1, "pm-a", "return", "Bổ sung", "returned"),
                    (commercial, 3, 2, "site-a", "resubmit", "Giả", "review")])

    def count_selects(self, path):
        cookie = self.login()
        statements = []
        original = P.db

        def traced(database):
            connection = original(database)
            connection.set_trace_callback(lambda statement: statements.append(statement)
                                          if re.match(r"\s*(SELECT|WITH)\b", statement, re.I) else None)
            return connection

        with patch.object(P, "db", traced):
            status, body, _ = self.request("GET", path + "?limit=50", cookie)
        self.assertEqual(status, 200, body)
        self.assertEqual(len(body["items"]), 50)
        return len(statements)

    def test_page_query_counts_remain_bounded_from_100_to_1000_records(self):
        paths = ("/api/projects/A/tasks", "/api/projects/A/proposals", "/api/projects/A/technical",
                 "/api/projects/A/payment-cases", "/api/projects/A/commercial", "/api/inbox")
        self.seed_query_rows(1, 101)
        smaller = {path: self.count_selects(path) for path in paths}
        self.seed_query_rows(101, 1001)
        larger = {path: self.count_selects(path) for path in paths}
        for path in paths:
            with self.subTest(path=path):
                self.assertGreater(smaller[path], 0, "The SQL trace must be active")
                self.assertEqual(larger[path], smaller[path], (smaller, larger))
                if path != "/api/inbox":
                    self.assertLessEqual(larger[path], 10, "An ordinary page must not query per row")
        print("SELECT counts at 100/1,000 records: " + json.dumps({path: [smaller[path], larger[path]] for path in paths}))


if __name__ == "__main__":
    unittest.main()
