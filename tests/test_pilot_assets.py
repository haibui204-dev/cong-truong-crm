"""Clean-checkout smoke for the pilot API-only contract (loopback, synthetic only)."""
import hashlib
import json
import secrets
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

PILOT = Path(__file__).resolve().parent.parent / "pilot"
if str(PILOT) not in sys.path:
    sys.path.insert(0, str(PILOT))

import server as pilot_server


class PilotAssetTests(unittest.TestCase):
    def test_clean_checkout_is_api_only_without_static(self):
        # Slice contract: pilot is API-only; no M0 site/ copy is shipped.
        # The legacy static paths must 404 as JSON for an authenticated
        # session, never serve HTML/JS/CSS (even unauthenticated must not 200).
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-smoke.sqlite3"
            creds = pilot_server.init(str(database))
            service = pilot_server.Sandbox(str(database), 0)
            worker = threading.Thread(target=service.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(service.server_close)
            self.addCleanup(service.shutdown)
            base = f"http://127.0.0.1:{service.server_port}"

            def fetch(path, cookie=None):
                request = Request(base + path, headers={"Cookie": cookie} if cookie else {})
                try:
                    with urlopen(request, timeout=5) as response:
                        return response.status, response.headers.get_content_type(), response.read()
                except HTTPError as error:
                    with error:
                        return error.code, error.headers.get_content_type(), error.read()

            def login(user):
                payload = json.dumps({"user": user, "password": creds[user]}).encode()
                request = Request(base + "/api/login", data=payload,
                                  headers={"Content-Type": "application/json"})
                with urlopen(request, timeout=5) as response:
                    self.assertEqual(200, response.status)
                    return response.headers["Set-Cookie"].split(";", 1)[0]

            self.assertEqual({}, pilot_server.ASSETS, "pilot must ship no static assets in this slice")
            cookie = login("pm-a")
            for path in ("/", "/ui.js", "/ui.css", "/planning.js"):
                status, content_type, body = fetch(path, cookie)
                self.assertEqual(404, status, path)
                self.assertEqual("application/json", content_type, path)
                self.assertIn("error", body.decode("utf-8", errors="strict"), path)
            # Without a session there is no static bypass: the same paths
            # must not serve 200 (they require auth before the API 404).
            for path in ("/", "/ui.js"):
                status, _, _ = fetch(path)
                self.assertIn(status, (401, 404), path)
                self.assertNotEqual(200, status, path)


class PilotTocTouTests(unittest.TestCase):
    """Demotion between the manager check and the write must deny without new rows."""

    def _handler(self, database, token, body):
        handler = pilot_server.Handler.__new__(pilot_server.Handler)
        handler.headers = {"Cookie": f"crm_session={token}"}
        handler.server = type("Server", (), {
            "cursor_key": secrets.token_bytes(32),
            "business_date": pilot_server.vietnam_today,
        })()
        path = str(database)

        def demoting_body():
            with closing(pilot_server.db(path)) as demote, demote:
                demote.execute(
                    "UPDATE members SET role='worker' WHERE project='A' AND user='pm-a'")
            return dict(body)

        handler.read_json = demoting_body
        return handler

    def _count(self, database, sql, args=()):
        with closing(pilot_server.db(str(database))) as con:
            return con.execute(sql, args).fetchone()[0]

    def _promote_manager(self, database):
        with closing(pilot_server.db(str(database))) as con, con:
            con.execute(
                "UPDATE members SET role='manager' WHERE project='A' AND user='pm-a'")

    def test_demotion_during_body_read_denies_finance_and_tasks_without_new_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-toctou.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            supplier = secrets.token_hex(12)
            proposal_obligation = secrets.token_hex(12)
            proposal_payment = secrets.token_hex(12)
            obligation = secrets.token_hex(12)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute(
                    "INSERT INTO suppliers VALUES(?,?,?)", ("A", supplier, "NCC Goc"))
                for pid in (proposal_obligation, proposal_payment):
                    con.execute(
                        """INSERT INTO proposals(id,project,author,title,justification,amount_vnd,state,version,revision)
                           VALUES(?,?, 'site-a', ?, ?, 5000, 'approved', 2, 1)""",
                        (pid, "A", f"Tieu de {pid[:6]}", f"Ly do {pid[:6]}"))
                    con.execute(
                        "INSERT INTO proposal_revisions VALUES(?,?,?,?,?,?)",
                        (pid, 1, f"Tieu de {pid[:6]}", f"Ly do {pid[:6]}", 5000, now))
                    con.execute(
                        "INSERT INTO proposal_decisions VALUES(?,?,?,?,?,?)",
                        (pid, 1, "pm-a", "approved", "Dong y", now))
                con.execute(
                    "INSERT INTO obligations VALUES(?,?,?,?,?,?,?,?)",
                    ("A", obligation, proposal_payment, 1, supplier, 5000, "pm-a", now))
            token = secrets.token_urlsafe(32)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute("INSERT INTO sessions VALUES(?,?,?)",
                            (hashlib.sha256(token.encode()).digest(), "pm-a", now + 3600))
            cases = [
                ("suppliers", "/api/projects/A/suppliers",
                 {"name": "NCC Demotion"}, "SELECT COUNT(*) FROM suppliers", ()),
                ("finance", "/api/projects/A/finance",
                 {"proposal": proposal_obligation, "supplier": supplier, "revision": 1},
                 "SELECT COUNT(*) FROM obligations", ()),
                ("payments", f"/api/projects/A/finance/{obligation}/payments",
                 {"voucher": "DEMOTE01", "amount_vnd": 100},
                 "SELECT COUNT(*) FROM payment_records", ()),
                ("tasks", "/api/projects/A/tasks",
                 {"assignee": "site-a", "title": "Viec demotion",
                  "scope": "Pham vi", "acceptance": "Tieu chi", "due": "2026-12-02"},
                 "SELECT COUNT(*) FROM tasks", ()),
                ("correspondence", "/api/projects/A/correspondence",
                 {"title": "Cong van demotion", "due": "2026-12-02", "assignee": "site-a"},
                 "SELECT COUNT(*) FROM correspondence", ()),
            ]
            for label, path, body, count_sql, args in cases:
                with self.subTest(endpoint=label):
                    self._promote_manager(database)
                    before = self._count(database, count_sql, args)
                    handler = self._handler(database, token, body)
                    with closing(pilot_server.db(str(database))) as con, con:
                        with self.assertRaises(pilot_server.Denied) as denied:
                            handler.route(con, "POST", path)
                    self.assertEqual(403, denied.exception.status,
                                     f"{label} demotion to worker must deny as 403")
                    self.assertEqual(before, self._count(database, count_sql, args),
                                     f"{label} demotion must not insert new rows")

    def test_revocation_during_body_read_denies_proposal_without_new_row(self):
        # Proposals validate the body before BEGIN IMMEDIATE, then recheck
        # membership inside the write txn. A revocation during the body
        # read must surface as JSON 404 (Denied 404 via dispatch), never
        # as an unhandled IntegrityError 500, and must not insert a row.
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-proposal-toctou.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            token = secrets.token_urlsafe(32)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute("INSERT INTO sessions VALUES(?,?,?)",
                            (hashlib.sha256(token.encode()).digest(), "site-a", now + 3600))
            body = {"title": "De xuat thu hoi", "justification": "Ly do hop le", "amount_vnd": 5000}
            before = self._count(database, "SELECT COUNT(*) FROM proposals")
            handler = pilot_server.Handler.__new__(pilot_server.Handler)
            handler.headers = {"Cookie": f"crm_session={token}"}
            handler.server = type("Server", (), {
                "cursor_key": secrets.token_bytes(32),
                "business_date": pilot_server.vietnam_today,
            })()
            path = str(database)

            def revoking_body():
                with closing(pilot_server.db(path)) as revoke, revoke:
                    revoke.execute("DELETE FROM members WHERE project='A' AND user='site-a'")
                return dict(body)

            handler.read_json = revoking_body
            with closing(pilot_server.db(str(database))) as con, con:
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "POST", "/api/projects/A/proposals")
            self.assertEqual(404, denied.exception.status,
                             "revocation during body read must deny proposal as 404")
            self.assertEqual(before, self._count(database, "SELECT COUNT(*) FROM proposals"),
                             "revocation must not insert new proposal rows")
            # Dispatch maps the same Denied to JSON 404 (no IntegrityError 500):
            # the revoked author now reads as JSON 404 over HTTP with no new row.
            service = pilot_server.Sandbox(str(database), 0)
            worker = threading.Thread(target=service.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(service.server_close)
            self.addCleanup(service.shutdown)
            base = f"http://127.0.0.1:{service.server_port}"
            payload = json.dumps(body).encode()
            request = Request(base + "/api/projects/A/proposals", data=payload,
                              headers={"Content-Type": "application/json",
                                       "Cookie": f"crm_session={token}"})
            try:
                with urlopen(request, timeout=5) as response:
                    self.fail("revoked proposal POST must not succeed")
            except HTTPError as error:
                with error:
                    self.assertEqual(404, error.code)
                    self.assertEqual("application/json", error.headers.get_content_type())
                    content = json.loads(error.read().decode("utf-8"))
                    self.assertIn("error", content)
            self.assertEqual(before, self._count(database, "SELECT COUNT(*) FROM proposals"),
                             "revoked HTTP POST must not insert new proposal rows")

    def test_revocation_during_body_read_denies_technical_without_new_row(self):
        # Dossier create validates the body before BEGIN IMMEDIATE, then
        # rechecks membership inside the write txn. A revocation during
        # the body read must surface as JSON 404 (Denied 404), never as
        # an unhandled IntegrityError 500, and must not insert rows.
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-technical-toctou.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            token = secrets.token_urlsafe(32)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute("INSERT INTO sessions VALUES(?,?,?)",
                            (hashlib.sha256(token.encode()).digest(), "site-a", now + 3600))
            body = {"title": "Ho so thu hoi", "category": "drawing", "due": "2026-12-02",
                    "reference": "MAU-TECH01", "scope": "Pham vi hop le", "evidence": "Bang chung hop le"}
            before_cases = self._count(database, "SELECT COUNT(*) FROM technical_cases")
            before_revisions = self._count(database, "SELECT COUNT(*) FROM technical_revisions")
            handler = pilot_server.Handler.__new__(pilot_server.Handler)
            handler.headers = {"Cookie": f"crm_session={token}"}
            handler.server = type("Server", (), {
                "cursor_key": secrets.token_bytes(32),
                "business_date": pilot_server.vietnam_today,
            })()
            path = str(database)

            def revoking_body():
                with closing(pilot_server.db(path)) as revoke, revoke:
                    revoke.execute("DELETE FROM members WHERE project='A' AND user='site-a'")
                return dict(body)

            handler.read_json = revoking_body
            with closing(pilot_server.db(str(database))) as con, con:
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "POST", "/api/projects/A/technical")
            self.assertEqual(404, denied.exception.status,
                             "revocation during body read must deny dossier as 404")
            self.assertEqual(before_cases, self._count(database, "SELECT COUNT(*) FROM technical_cases"),
                             "revocation must not insert new dossier rows")
            self.assertEqual(before_revisions, self._count(database, "SELECT COUNT(*) FROM technical_revisions"),
                             "revocation must not insert new dossier revision rows")
            service = pilot_server.Sandbox(str(database), 0)
            worker = threading.Thread(target=service.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(service.server_close)
            self.addCleanup(service.shutdown)
            base = f"http://127.0.0.1:{service.server_port}"
            payload = json.dumps(body).encode()
            request = Request(base + "/api/projects/A/technical", data=payload,
                              headers={"Content-Type": "application/json",
                                       "Cookie": f"crm_session={token}"})
            try:
                with urlopen(request, timeout=5) as response:
                    self.fail("revoked dossier POST must not succeed")
            except HTTPError as error:
                with error:
                    self.assertEqual(404, error.code)
                    self.assertEqual("application/json", error.headers.get_content_type())
                    content = json.loads(error.read().decode("utf-8"))
                    self.assertIn("error", content)
            self.assertEqual(before_cases, self._count(database, "SELECT COUNT(*) FROM technical_cases"),
                             "revoked HTTP POST must not insert new dossier rows")

    def test_revocation_during_body_read_denies_payment_case_without_new_row(self):
        # Payment-case create validates the body before BEGIN IMMEDIATE,
        # then rechecks membership inside the write txn. A revocation
        # during the body read must surface as JSON 404 (Denied 404),
        # never as an unhandled IntegrityError 500, and must not insert rows.
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-payment-toctou.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            token = secrets.token_urlsafe(32)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute("INSERT INTO sessions VALUES(?,?,?)",
                            (hashlib.sha256(token.encode()).digest(), "site-a", now + 3600))
            body = {"title": "Ho so thanh toan thu hoi", "invoice_ref": "MAU-INV01",
                    "period_ref": "MAU-PER01", "due": "2026-12-02"}
            before_cases = self._count(database, "SELECT COUNT(*) FROM payment_cases")
            before_events = self._count(database, "SELECT COUNT(*) FROM payment_case_events")
            handler = pilot_server.Handler.__new__(pilot_server.Handler)
            handler.headers = {"Cookie": f"crm_session={token}"}
            handler.server = type("Server", (), {
                "cursor_key": secrets.token_bytes(32),
                "business_date": pilot_server.vietnam_today,
            })()
            path = str(database)

            def revoking_body():
                with closing(pilot_server.db(path)) as revoke, revoke:
                    revoke.execute("DELETE FROM members WHERE project='A' AND user='site-a'")
                return dict(body)

            handler.read_json = revoking_body
            with closing(pilot_server.db(str(database))) as con, con:
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "POST", "/api/projects/A/payment-cases")
            self.assertEqual(404, denied.exception.status,
                             "revocation during body read must deny payment case as 404")
            self.assertEqual(before_cases, self._count(database, "SELECT COUNT(*) FROM payment_cases"),
                             "revocation must not insert new payment-case rows")
            self.assertEqual(before_events, self._count(database, "SELECT COUNT(*) FROM payment_case_events"),
                             "revocation must not insert new payment-case event rows")
            service = pilot_server.Sandbox(str(database), 0)
            worker = threading.Thread(target=service.serve_forever, daemon=True)
            worker.start()
            self.addCleanup(service.server_close)
            self.addCleanup(service.shutdown)
            base = f"http://127.0.0.1:{service.server_port}"
            payload = json.dumps(body).encode()
            request = Request(base + "/api/projects/A/payment-cases", data=payload,
                              headers={"Content-Type": "application/json",
                                       "Cookie": f"crm_session={token}"})
            try:
                with urlopen(request, timeout=5) as response:
                    self.fail("revoked payment-case POST must not succeed")
            except HTTPError as error:
                with error:
                    self.assertEqual(404, error.code)
                    self.assertEqual("application/json", error.headers.get_content_type())
                    content = json.loads(error.read().decode("utf-8"))
                    self.assertIn("error", content)
            self.assertEqual(before_cases, self._count(database, "SELECT COUNT(*) FROM payment_cases"),
                             "revoked HTTP POST must not insert new payment-case rows")

    def test_session_revocation_during_body_read_denies_dossier_and_payment_without_new_rows(self):
        # Dossier/payment create auth once before the body read, then BEGIN
        # IMMEDIATE + membership recheck. A logout (DELETE FROM sessions)
        # during the body read must deny with 401 before any authority
        # check or insert, without new case/history rows.
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-session-toctou.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            cases = [
                ("/api/projects/A/technical",
                 {"title": "Ho so thu hoi", "category": "drawing", "due": "2026-12-02",
                  "reference": "MAU-TECH01", "scope": "Pham vi hop le", "evidence": "Bang chung hop le"},
                 [("SELECT COUNT(*) FROM technical_cases", ()),
                  ("SELECT COUNT(*) FROM technical_revisions", ())]),
                ("/api/projects/A/payment-cases",
                 {"title": "Ho so thanh toan thu hoi", "invoice_ref": "MAU-INV01",
                  "period_ref": "MAU-PER01", "due": "2026-12-02"},
                 [("SELECT COUNT(*) FROM payment_cases", ()),
                  ("SELECT COUNT(*) FROM payment_case_events", ())]),
            ]
            for path, body, counts in cases:
                with self.subTest(endpoint=path):
                    token = secrets.token_urlsafe(32)
                    with closing(pilot_server.db(str(database))) as con, con:
                        con.execute("INSERT INTO sessions VALUES(?,?,?)",
                                    (hashlib.sha256(token.encode()).digest(), "site-a", now + 3600))
                    before = [self._count(database, sql, args) for sql, args in counts]
                    handler = pilot_server.Handler.__new__(pilot_server.Handler)
                    handler.headers = {"Cookie": f"crm_session={token}"}
                    handler.server = type("Server", (), {
                        "cursor_key": secrets.token_bytes(32),
                        "business_date": pilot_server.vietnam_today,
                    })()
                    db_path = str(database)

                    def revoking_body(body=dict(body), db_path=db_path, token=token):
                        # Simulate logout during the slow body read: the token
                        # is deleted but membership is left intact, so only a
                        # post-BEGIN session revalidation can deny.
                        with closing(pilot_server.db(db_path)) as logout, logout:
                            logout.execute("DELETE FROM sessions WHERE token=?",
                                           (hashlib.sha256(token.encode()).digest(),))
                        return dict(body)

                    handler.read_json = revoking_body
                    with closing(pilot_server.db(str(database))) as con, con:
                        with self.assertRaises(pilot_server.Denied) as denied:
                            handler.route(con, "POST", path)
                    self.assertEqual(401, denied.exception.status,
                                     f"{path} logout during body read must deny as 401")
                    after = [self._count(database, sql, args) for sql, args in counts]
                    self.assertEqual(before, after,
                                     f"{path} revoked session must not insert new rows")

    def test_collection_reads_begin_before_authority_lookup(self):
        # Policy and data must share one snapshot: BEGIN must precede the
        # membership/manager lookup, otherwise a revocation/demotion just
        # before BEGIN reads with stale authority (incl. manager
        # finance/roster). Fail if any authority SELECT precedes BEGIN.
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-snapshot.sqlite3"
            pilot_server.init(str(database))
            key = secrets.token_bytes(32)

            class Recording:
                def __init__(self, con):
                    self._con = con
                    self.statements = []
                def execute(self, sql, *args, **kwargs):
                    self.statements.append(sql)
                    return self._con.execute(sql, *args, **kwargs)

            def statements_for(uid, path, params=None):
                with closing(pilot_server.db(str(database))) as raw:
                    rec = Recording(raw)
                    try:
                        pilot_server.collection_view(rec, uid, path, params or {},
                                                     key, pilot_server.vietnam_today)
                    except (pilot_server.Denied, Exception):
                        pass
                    finally:
                        try:
                            raw.rollback()
                        except Exception:
                            pass
                    return list(rec.statements)

            for uid, path in (("pm-a", "/api/projects/A/members"),
                              ("pm-a", "/api/projects/A/finance"),
                              ("site-a", "/api/projects/A/tasks"),
                              ("pm-a", "/api/projects/A/finance/" + "a" * 24)):
                stmts = statements_for(uid, path)
                self.assertGreater(len(stmts), 0, f"{path} must touch the database")
                self.assertEqual("BEGIN", stmts[0], f"{path} must BEGIN before authority lookup")
                begins = [i for i, s in enumerate(stmts) if s == "BEGIN"]
                member_selects = [i for i, s in enumerate(stmts)
                                  if "FROM members" in s or "FROM obligations" in s]
                if member_selects:
                    self.assertLess(begins[0], member_selects[0],
                                    f"{path} authority lookup must be inside the snapshot")


if __name__ == "__main__":
    unittest.main()
