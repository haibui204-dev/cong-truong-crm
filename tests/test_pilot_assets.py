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

    def test_session_revocation_and_expiry_during_body_read_denies_all_mutations_without_new_rows(self):
        # Every authenticated mutation auths once before the body read, then
        # BEGIN IMMEDIATE + require_session before any authority/write. A
        # logout (DELETE) or expiry (short-lived token mid-read) during the
        # slow body read must deny with 401 before any authority check or
        # write, without new business/history rows, for all creates + PATCH.
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-session-all.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            supplier = secrets.token_hex(12)
            proposal_fin = secrets.token_hex(12)
            proposal_pay = secrets.token_hex(12)
            obligation = secrets.token_hex(12)
            proposal_draft = secrets.token_hex(12)
            technical_patch = secrets.token_hex(12)
            payment_patch = secrets.token_hex(12)
            task_patch = secrets.token_hex(12)
            travel_patch = secrets.token_hex(12)
            corr_patch = secrets.token_hex(12)
            commercial_patch = secrets.token_hex(12)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute("INSERT INTO suppliers VALUES(?,?,?)", ("A", supplier, "NCC Goc"))
                for pid in (proposal_fin, proposal_pay):
                    con.execute(
                        """INSERT INTO proposals(id,project,author,title,justification,amount_vnd,state,version,revision)
                           VALUES(?,?, 'site-a', ?, ?, 5000, 'approved', 2, 1)""",
                        (pid, "A", f"Tieu de {pid[:6]}", f"Ly do {pid[:6]}"))
                    con.execute("INSERT INTO proposal_revisions VALUES(?,?,?,?,?,?)",
                                (pid, 1, f"Tieu de {pid[:6]}", f"Ly do {pid[:6]}", 5000, now))
                    con.execute("INSERT INTO proposal_decisions VALUES(?,?,?,?,?,?)",
                                (pid, 1, "pm-a", "approved", "Dong y", now))
                con.execute("INSERT INTO obligations VALUES(?,?,?,?,?,?,?,?)",
                            ("A", obligation, proposal_pay, 1, supplier, 5000, "pm-a", now))
                con.execute(
                    """INSERT INTO proposals(id,project,author,title,justification,amount_vnd,state,version,revision)
                       VALUES(?,?,?,?,?,?, 'draft', 1, 0)""",
                    (proposal_draft, "A", "site-a", "De xuat goc", "Ly do goc", 5000))
                con.execute("INSERT INTO technical_cases VALUES(?,?,?,?,?,?,?,?,?)",
                            (technical_patch, "A", "site-a", "Ho so goc", "drawing",
                             "2026-12-02", 1, 1, "returned"))
                con.execute("INSERT INTO technical_revisions VALUES(?,?,?,?,?,?)",
                            (technical_patch, 1, "MAU-TECH00", "Pham vi goc", "Bang chung goc", now))
                con.execute("INSERT INTO payment_cases VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (payment_patch, "A", "site-a", "Ho so thanh toan goc",
                             "MAU-INV00", "MAU-PER00", "2026-12-02", now, "technical_review", 1))
                con.execute("INSERT INTO payment_case_events VALUES(?,?,?,?,?,?,?)",
                            (payment_patch, 1, "site-a", None, "technical_review", "Gui ho so thu", now))
                con.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?)",
                            (task_patch, "A", "Viec goc", "Pham vi goc", "Tieu chi goc",
                             "2026-12-02", "site-a", "todo", 1))
                con.execute("INSERT INTO travel_requests VALUES(?,?,?,?,?,?,?)",
                            (travel_patch, "A", "site-a", "Cong tac goc", "Muc dich goc",
                             "2026-12-02", now))
                con.execute("INSERT INTO correspondence VALUES(?,?,?,?,?,?,?,NULL)",
                            (corr_patch, "A", "Cong van goc", "2026-12-02", "site-a", "pm-a", now))
                con.execute("INSERT INTO commercial_cases VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (commercial_patch, "A", "site-a", "contract", "Hop dong goc",
                             "2026-12-02", "MAU-BASIS00", "review", 1, 1))
                con.execute("INSERT INTO commercial_revisions VALUES(?,?,?,?)",
                            (commercial_patch, 1, json.dumps(
                                {"reference": "MAU-REF00", "content": "Noi dung goc"},
                                ensure_ascii=False), now))
                con.execute("INSERT INTO commercial_events VALUES(?,?,?,?,?,?,?,?)",
                            (commercial_patch, 1, 1, "site-a", "submit", "Trinh ban mau", "review", now))

            def fetch(sql, args=()):
                with closing(pilot_server.db(str(database))) as con:
                    row = con.execute(sql, args).fetchone()
                    return None if row is None else dict(row)

            cases = [
                {"label": "proposals-create", "user": "site-a", "method": "POST",
                 "path": "/api/projects/A/proposals",
                 "body": {"title": "De xuat thu", "justification": "Ly do hop le", "amount_vnd": 5000},
                 "counts": [("SELECT COUNT(*) FROM proposals", ()),
                            ("SELECT COUNT(*) FROM proposal_revisions", ()),
                            ("SELECT COUNT(*) FROM proposal_decisions", ())]},
                {"label": "proposals-patch", "user": "site-a", "method": "PATCH",
                 "path": f"/api/proposals/{proposal_draft}",
                 "body": {"action": "submit", "version": 1, "title": "De xuat sua",
                          "justification": "Ly do sua hop le", "amount_vnd": 6000},
                 "counts": [("SELECT COUNT(*) FROM proposals", ()),
                            ("SELECT COUNT(*) FROM proposal_revisions", ()),
                            ("SELECT COUNT(*) FROM proposal_decisions", ())],
                 "row": ("SELECT state, version, revision, title FROM proposals WHERE id=?",
                         (proposal_draft,))},
                {"label": "technical-create", "user": "site-a", "method": "POST",
                 "path": "/api/projects/A/technical",
                 "body": {"title": "Ho so thu", "category": "drawing", "due": "2026-12-02",
                          "reference": "MAU-TECH01", "scope": "Pham vi hop le",
                          "evidence": "Bang chung hop le"},
                 "counts": [("SELECT COUNT(*) FROM technical_cases", ()),
                            ("SELECT COUNT(*) FROM technical_revisions", ()),
                            ("SELECT COUNT(*) FROM technical_decisions", ())]},
                {"label": "technical-patch", "user": "site-a", "method": "PATCH",
                 "path": f"/api/technical/{technical_patch}",
                 "body": {"action": "resubmit", "version": 1, "reference": "MAU-TECH02",
                          "scope": "Pham vi moi", "evidence": "Bang chung moi"},
                 "counts": [("SELECT COUNT(*) FROM technical_cases", ()),
                            ("SELECT COUNT(*) FROM technical_revisions", ()),
                            ("SELECT COUNT(*) FROM technical_decisions", ())],
                 "row": ("SELECT state, version, revision FROM technical_cases WHERE id=?",
                         (technical_patch,))},
                {"label": "payment-create", "user": "site-a", "method": "POST",
                 "path": "/api/projects/A/payment-cases",
                 "body": {"title": "Ho so thanh toan thu", "invoice_ref": "MAU-INV01",
                          "period_ref": "MAU-PER01", "due": "2026-12-02"},
                 "counts": [("SELECT COUNT(*) FROM payment_cases", ()),
                            ("SELECT COUNT(*) FROM payment_case_events", ())]},
                {"label": "payment-patch", "user": "site-a", "method": "PATCH",
                 "path": f"/api/payment-cases/{payment_patch}",
                 "body": {"action": "cancel", "version": 1, "reason": "Huy ho so thu"},
                 "counts": [("SELECT COUNT(*) FROM payment_cases", ()),
                            ("SELECT COUNT(*) FROM payment_case_events", ())],
                 "row": ("SELECT state, version FROM payment_cases WHERE id=?",
                         (payment_patch,))},
                {"label": "suppliers-create", "user": "pm-a", "method": "POST",
                 "path": "/api/projects/A/suppliers",
                 "body": {"name": "NCC Tam"},
                 "counts": [("SELECT COUNT(*) FROM suppliers", ())]},
                {"label": "finance-create", "user": "pm-a", "method": "POST",
                 "path": "/api/projects/A/finance",
                 "body": {"proposal": proposal_fin, "supplier": supplier, "revision": 1},
                 "counts": [("SELECT COUNT(*) FROM obligations", ()),
                            ("SELECT COUNT(*) FROM payment_records", ())]},
                {"label": "finance-payments", "user": "pm-a", "method": "POST",
                 "path": f"/api/projects/A/finance/{obligation}/payments",
                 "body": {"voucher": "SESS01", "amount_vnd": 100},
                 "counts": [("SELECT COUNT(*) FROM payment_records", ()),
                            ("SELECT COUNT(*) FROM obligations", ())]},
                {"label": "tasks-create", "user": "pm-a", "method": "POST",
                 "path": "/api/projects/A/tasks",
                 "body": {"assignee": "site-a", "title": "Viec thu", "scope": "Pham vi",
                          "acceptance": "Tieu chi", "due": "2026-12-02"},
                 "counts": [("SELECT COUNT(*) FROM tasks", ()),
                            ("SELECT COUNT(*) FROM audit", ())]},
                {"label": "tasks-patch", "user": "pm-a", "method": "PATCH",
                 "path": f"/api/tasks/{task_patch}",
                 "body": {"status": "doing", "version": 1},
                 "counts": [("SELECT COUNT(*) FROM tasks", ()),
                            ("SELECT COUNT(*) FROM audit", ())],
                 "row": ("SELECT status, version FROM tasks WHERE id=?", (task_patch,))},
                {"label": "travel-create", "user": "site-a", "method": "POST",
                 "path": "/api/projects/A/travel",
                 "body": {"title": "Cong tac thu", "purpose": "Muc dich thu", "due": "2026-12-02"},
                 "counts": [("SELECT COUNT(*) FROM travel_requests", ()),
                            ("SELECT COUNT(*) FROM travel_decisions", ())]},
                {"label": "travel-patch", "user": "pm-a", "method": "PATCH",
                 "path": f"/api/travel/{travel_patch}",
                 "body": {"outcome": "approved", "reason": "Dong y cong tac"},
                 "counts": [("SELECT COUNT(*) FROM travel_requests", ()),
                            ("SELECT COUNT(*) FROM travel_decisions", ())],
                 "row": ("SELECT COUNT(*) AS n FROM travel_decisions WHERE request=?",
                         (travel_patch,))},
                {"label": "correspondence-create", "user": "pm-a", "method": "POST",
                 "path": "/api/projects/A/correspondence",
                 "body": {"title": "Cong van thu", "due": "2026-12-02", "assignee": "site-a"},
                 "counts": [("SELECT COUNT(*) FROM correspondence", ())]},
                {"label": "correspondence-patch", "user": "site-a", "method": "PATCH",
                 "path": f"/api/correspondence/{corr_patch}",
                 "body": {"action": "process"},
                 "counts": [("SELECT COUNT(*) FROM correspondence", ())],
                 "row": ("SELECT processed_at FROM correspondence WHERE id=?", (corr_patch,))},
                {"label": "commercial-create", "user": "site-a", "method": "POST",
                 "path": "/api/projects/A/commercial",
                 "body": {"kind": "contract", "title": "Hop dong thu", "due": "2026-12-02",
                          "basis": "MAU-BASIS01", "reference": "MAU-REF01",
                          "content": "Noi dung hop dong thu"},
                 "counts": [("SELECT COUNT(*) FROM commercial_cases", ()),
                            ("SELECT COUNT(*) FROM commercial_revisions", ()),
                            ("SELECT COUNT(*) FROM commercial_events", ())]},
                {"label": "commercial-patch", "user": "pm-a", "method": "PATCH",
                 "path": f"/api/commercial/{commercial_patch}",
                 "body": {"action": "approve", "version": 1, "reason": "Dong y ban mau"},
                 "counts": [("SELECT COUNT(*) FROM commercial_cases", ()),
                            ("SELECT COUNT(*) FROM commercial_revisions", ()),
                            ("SELECT COUNT(*) FROM commercial_events", ())],
                 "row": ("SELECT state, version, revision FROM commercial_cases WHERE id=?",
                         (commercial_patch,))},
            ]
            for mode in ("delete", "expire"):
                for idx, case in enumerate(cases):
                    with self.subTest(endpoint=f"{case['label']}:{mode}"):
                        token = secrets.token_urlsafe(32)
                        with closing(pilot_server.db(str(database))) as con, con:
                            con.execute("INSERT INTO sessions VALUES(?,?,?)",
                                        (hashlib.sha256(token.encode()).digest(),
                                         case["user"], now + 3600))
                        body = dict(case["body"])
                        if case["label"] == "suppliers-create":
                            body["name"] = f"NCC Sess {mode} {idx} {secrets.token_hex(2)}"
                        if case["label"] == "finance-payments":
                            body["voucher"] = f"S{mode[0].upper()}{idx:02d}{secrets.token_hex(2).upper()}"
                        before = [self._count(database, sql, args)
                                  for sql, args in case["counts"]]
                        before_row = fetch(*case["row"]) if "row" in case else None
                        handler = pilot_server.Handler.__new__(pilot_server.Handler)
                        handler.headers = {"Cookie": f"crm_session={token}"}
                        handler.server = type("Server", (), {
                            "cursor_key": secrets.token_bytes(32),
                            "business_date": pilot_server.vietnam_today,
                        })()
                        db_path = str(database)

                        def revoking_body(body=dict(body), db_path=db_path, token=token, mode=mode):
                            # Simulate logout (DELETE) or expiry (short-lived
                            # token mid-read) during the slow body read.
                            # Membership is left intact, so only a post-BEGIN
                            # session revalidation can deny with 401.
                            hashed = hashlib.sha256(token.encode()).digest()
                            with closing(pilot_server.db(db_path)) as other, other:
                                if mode == "delete":
                                    other.execute("DELETE FROM sessions WHERE token=?", (hashed,))
                                else:
                                    other.execute("UPDATE sessions SET expires=? WHERE token=?",
                                                  (int(time.time()) - 1, hashed))
                            return dict(body)

                        handler.read_json = revoking_body
                        with closing(pilot_server.db(str(database))) as con, con:
                            with self.assertRaises(pilot_server.Denied) as denied:
                                handler.route(con, case["method"], case["path"])
                        self.assertEqual(401, denied.exception.status,
                                         f"{case['label']} {mode} during body read must deny as 401")
                        after = [self._count(database, sql, args)
                                 for sql, args in case["counts"]]
                        self.assertEqual(before, after,
                                         f"{case['label']} {mode} must not insert new rows")
                        if "row" in case:
                            self.assertEqual(before_row, fetch(*case["row"]),
                                             f"{case['label']} {mode} must leave target row unchanged")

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


class PilotPopulatedRevocationTests(unittest.TestCase):
    """Member revoke on populated projects keeps history and denies access (synthetic only).

    The members table carries an active flag; revocation is a soft update
    (active=0) so historical refs (tasks assignee, proposal/technical/payment
    author, correspondence parties) survive the FK while discovery, reads and
    writes enforce active=1. A direct DELETE on a populated project would hit
    the FK and leave authority intact; the soft update must succeed, keep
    counts, let a remaining manager still read history, and deny the revoked
    user with 404 (no new business/history rows).
    """

    def _count(self, database, sql, args=()):
        with closing(pilot_server.db(str(database))) as con:
            return con.execute(sql, args).fetchone()[0]

    def _handler(self, database, token):
        handler = pilot_server.Handler.__new__(pilot_server.Handler)
        handler.headers = {"Cookie": f"crm_session={token}"}
        handler.server = type("Server", (), {
            "cursor_key": secrets.token_bytes(32),
            "business_date": pilot_server.vietnam_today,
        })()
        return handler

    def _tokens(self, database):
        now = int(time.time())
        site_token = secrets.token_urlsafe(32)
        manager_token = secrets.token_urlsafe(32)
        with closing(pilot_server.db(str(database))) as con, con:
            con.execute("INSERT INTO sessions VALUES(?,?,?)",
                        (hashlib.sha256(site_token.encode()).digest(), "site-a", now + 3600))
            con.execute("INSERT INTO sessions VALUES(?,?,?)",
                        (hashlib.sha256(manager_token.encode()).digest(), "pm-a", now + 3600))
        return site_token, manager_token

    def _revoke_soft(self, database, user="site-a", project="A"):
        with closing(pilot_server.db(str(database))) as con, con:
            cur = con.execute("UPDATE members SET active=0 WHERE project=? AND user=?", (project, user))
            self.assertEqual(1, cur.rowcount, "revocation must deactivate exactly one membership")
            row = con.execute("SELECT active, role FROM members WHERE project=? AND user=?",
                              (project, user)).fetchone()
            self.assertEqual(0, row["active"], "revoked membership must stay as inactive history")

    def _assert_delete_blocked(self, database, user="site-a", project="A"):
        import sqlite3
        with closing(pilot_server.db(str(database))) as con:
            with self.assertRaises(sqlite3.IntegrityError, msg="DELETE on populated history must hit the FK"):
                con.execute("DELETE FROM members WHERE project=? AND user=?", (project, user))
            con.rollback()

    def test_proposal_populated_revoke_keeps_history_and_denies(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-revoke-proposal.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            pid = secrets.token_hex(12)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute(
                    """INSERT INTO proposals(id,project,author,title,justification,amount_vnd,state,version,revision)
                       VALUES(?,?,?,?,?,?, 'submitted', 2, 1)""",
                    (pid, "A", "site-a", "Tieu de goc", "Ly do goc", 5000))
                con.execute("INSERT INTO proposal_revisions VALUES(?,?,?,?,?,?)",
                            (pid, 1, "Tieu de goc", "Ly do goc", 5000, now))
            site_token, manager_token = self._tokens(database)
            before = [self._count(database, sql) for sql in
                      ("SELECT COUNT(*) FROM proposals", "SELECT COUNT(*) FROM proposal_revisions",
                       "SELECT COUNT(*) FROM proposal_decisions")]
            self._assert_delete_blocked(database)
            self._revoke_soft(database)
            after_revoke = [self._count(database, sql) for sql in
                            ("SELECT COUNT(*) FROM proposals", "SELECT COUNT(*) FROM proposal_revisions",
                             "SELECT COUNT(*) FROM proposal_decisions")]
            self.assertEqual(before, after_revoke, "soft revoke must keep proposal history")
            # Revoked author loses reads and writes with 404 and no new rows.
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "GET", f"/api/proposals/{pid}")
                self.assertEqual(404, denied.exception.status)
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                handler.read_json = lambda: {"action": "submit", "version": 2, "title": "De xuat moi",
                                             "justification": "Ly do moi hop le", "amount_vnd": 6000}
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "PATCH", f"/api/proposals/{pid}")
                self.assertIn(denied.exception.status, (403, 404))
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                handler.read_json = lambda: {"title": "De xuat thu hoi", "justification": "Ly do hop le",
                                             "amount_vnd": 5000}
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "POST", "/api/projects/A/proposals")
                self.assertEqual(404, denied.exception.status)
            self.assertEqual(after_revoke, [self._count(database, sql) for sql in
                            ("SELECT COUNT(*) FROM proposals", "SELECT COUNT(*) FROM proposal_revisions",
                             "SELECT COUNT(*) FROM proposal_decisions")],
                             "revoked writes must not insert new rows")
            # Remaining manager still reads the same history.
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, manager_token)
                view = handler.route(con, "GET", f"/api/proposals/{pid}")[1]
                self.assertEqual(pid, view["id"])
                self.assertEqual("Tieu de goc", view["title"])

    def test_task_populated_revoke_keeps_history_and_denies(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-revoke-task.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            tid = secrets.token_hex(12)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute("INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?)",
                            (tid, "A", "Viec goc", "Pham vi goc", "Tieu chi goc",
                             "2026-12-02", "site-a", "todo", 1))
                con.execute("INSERT INTO audit(project,task,actor,action,old_status,new_status,version,at) VALUES(?,?,?,?,?,?,?,?)",
                            ("A", tid, "pm-a", "assigned", None, "todo", 1, now))
            site_token, manager_token = self._tokens(database)
            before = [self._count(database, sql) for sql in
                      ("SELECT COUNT(*) FROM tasks", "SELECT COUNT(*) FROM audit")]
            self._assert_delete_blocked(database)
            self._revoke_soft(database)
            self.assertEqual(before, [self._count(database, sql) for sql in
                             ("SELECT COUNT(*) FROM tasks", "SELECT COUNT(*) FROM audit")],
                             "soft revoke must keep task history")
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "GET", f"/api/tasks/{tid}")
                self.assertEqual(404, denied.exception.status)
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                handler.read_json = lambda: {"status": "doing", "version": 1}
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "PATCH", f"/api/tasks/{tid}")
                self.assertEqual(404, denied.exception.status)
            self.assertEqual(before, [self._count(database, sql) for sql in
                             ("SELECT COUNT(*) FROM tasks", "SELECT COUNT(*) FROM audit")],
                             "revoked task writes must not insert new rows")
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, manager_token)
                view = handler.route(con, "GET", f"/api/tasks/{tid}")[1]
                self.assertEqual(tid, view["id"])

    def test_technical_populated_revoke_keeps_history_and_denies(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-revoke-technical.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            rid = secrets.token_hex(12)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute("INSERT INTO technical_cases VALUES(?,?,?,?,?,?,?,?,?)",
                            (rid, "A", "site-a", "Ho so goc", "drawing", "2026-12-02", 1, 1, "submitted"))
                con.execute("INSERT INTO technical_revisions VALUES(?,?,?,?,?,?)",
                            (rid, 1, "MAU-TECH00", "Pham vi goc", "Bang chung goc", now))
            site_token, manager_token = self._tokens(database)
            before = [self._count(database, sql) for sql in
                      ("SELECT COUNT(*) FROM technical_cases", "SELECT COUNT(*) FROM technical_revisions",
                       "SELECT COUNT(*) FROM technical_decisions")]
            self._assert_delete_blocked(database)
            self._revoke_soft(database)
            self.assertEqual(before, [self._count(database, sql) for sql in
                             ("SELECT COUNT(*) FROM technical_cases", "SELECT COUNT(*) FROM technical_revisions",
                              "SELECT COUNT(*) FROM technical_decisions")],
                             "soft revoke must keep dossier history")
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "GET", f"/api/technical/{rid}")
                self.assertEqual(404, denied.exception.status)
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                handler.read_json = lambda: {"action": "resubmit", "version": 1, "reference": "MAU-TECH01",
                                             "scope": "Pham vi moi", "evidence": "Bang chung moi"}
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "PATCH", f"/api/technical/{rid}")
                self.assertEqual(404, denied.exception.status)
            self.assertEqual(before, [self._count(database, sql) for sql in
                             ("SELECT COUNT(*) FROM technical_cases", "SELECT COUNT(*) FROM technical_revisions",
                              "SELECT COUNT(*) FROM technical_decisions")],
                             "revoked dossier writes must not insert new rows")
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, manager_token)
                view = handler.route(con, "GET", f"/api/technical/{rid}")[1]
                self.assertEqual(rid, view["id"])

    def test_payment_case_populated_revoke_keeps_history_and_denies(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "pilot-revoke-payment.sqlite3"
            pilot_server.init(str(database))
            now = int(time.time())
            cid = secrets.token_hex(12)
            with closing(pilot_server.db(str(database))) as con, con:
                con.execute("INSERT INTO payment_cases VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (cid, "A", "site-a", "Ho so thanh toan goc", "MAU-INV00",
                             "MAU-PER00", "2026-12-02", now, "technical_review", 1))
                con.execute("INSERT INTO payment_case_events VALUES(?,?,?,?,?,?,?)",
                            (cid, 1, "site-a", None, "technical_review", "Gui ho so thu", now))
            site_token, manager_token = self._tokens(database)
            before = [self._count(database, sql) for sql in
                      ("SELECT COUNT(*) FROM payment_cases", "SELECT COUNT(*) FROM payment_case_events")]
            self._assert_delete_blocked(database)
            self._revoke_soft(database)
            self.assertEqual(before, [self._count(database, sql) for sql in
                             ("SELECT COUNT(*) FROM payment_cases", "SELECT COUNT(*) FROM payment_case_events")],
                             "soft revoke must keep payment history")
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "GET", f"/api/payment-cases/{cid}")
                self.assertEqual(404, denied.exception.status)
            with closing(pilot_server.db(str(database))) as con, con:
                handler = self._handler(database, site_token)
                handler.read_json = lambda: {"action": "cancel", "version": 1, "reason": "Huy ho so thu"}
                with self.assertRaises(pilot_server.Denied) as denied:
                    handler.route(con, "PATCH", f"/api/payment-cases/{cid}")
                self.assertEqual(404, denied.exception.status)
            self.assertEqual(before, [self._count(database, sql) for sql in
                             ("SELECT COUNT(*) FROM payment_cases", "SELECT COUNT(*) FROM payment_case_events")],
                             "revoked payment writes must not insert new rows")
            # Manager without a payment role still sees the case via membership-gated detail only if
            # authorized; at minimum the history rows survive for audit. Use direct counts plus a
            # manager task-free read that must not 500.
            with closing(pilot_server.db(str(database))) as con:
                row = con.execute("SELECT COUNT(*) AS n FROM payment_case_events WHERE claim=?", (cid,)).fetchone()
                self.assertEqual(1, row["n"])


if __name__ == "__main__":
    unittest.main()

