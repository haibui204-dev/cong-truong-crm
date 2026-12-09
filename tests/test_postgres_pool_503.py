"""Pool admission maps to JSON 503 with a real psycopg_pool (synthetic only)."""
import io
import json
import re
import threading
import unittest
from hashlib import sha256
from secrets import token_bytes
from uuid import uuid4

from psycopg_pool import ConnectionPool
from psycopg_pool.errors import PoolTimeout, TooManyRequests

from foundation.browser_app import App, MESSAGES
from foundation.seed_browser import seed
from postgres_fixture import PostgresFixture


def wsgi_env(app, method="GET", path="/api/session"):
    return {
        "REQUEST_METHOD": method,
        "PATH_INFO": path,
        "QUERY_STRING": "",
        "HTTP_HOST": app.host,
        "HTTP_ORIGIN": app.origin,
        "CONTENT_TYPE": "",
        "CONTENT_LENGTH": "",
        "wsgi.input": io.BytesIO(b""),
    }


def call(app, **kwargs):
    env = wsgi_env(app, **kwargs)
    captured = {}

    def respond(status, headers):
        captured["status"] = status
        captured["headers"] = dict(headers)

    body = b"".join(app(env, respond))
    return int(captured["status"].split()[0]), json.loads(body.decode()), captured["headers"]


class PoolAdmissionTests(unittest.TestCase):
    def test_pool_timeout_and_queue_full_map_to_json_503(self):
        fixture = PostgresFixture(self, create_schema=False)
        key = token_bytes(32)
        app = App(fixture.runtime_dsn, fixture.schema, "http://127.0.0.1:8765", key)
        # Real pool: one backend connection, short wait, single waiting slot.
        # Holding the only connection forces the next acquisition to wait
        # (timeout) and a further queued acquisition to be rejected
        # immediately (queue full). Both must read as JSON 503, never 500.
        with ConnectionPool(fixture.runtime_dsn, min_size=1, max_size=1,
                            kwargs={"autocommit": True, "connect_timeout": 3},
                            timeout=0.3, max_waiting=1, open=False) as pool:
            pool.wait(timeout=8)
            app.connection = pool.connection
            with pool.connection():
                # Timeout: the only connection is held, so acquisition waits
                # past timeout=0.3 and raises PoolTimeout.
                with self.assertRaises(PoolTimeout):
                    with pool.connection(timeout=0.05):
                        pass
                status, payload, headers = call(app)
                self.assertEqual(503, status)
                self.assertEqual({"message": MESSAGES[503]}, payload)
                self.assertIn("application/json", headers.get("Content-Type", ""))
                # Queue full: occupy the single waiting slot in another
                # thread, then the next acquisition is rejected at once
                # with TooManyRequests.
                import time
                started = threading.Event()
                release = threading.Event()

                def occupy():
                    started.set()
                    try:
                        with pool.connection(timeout=5):
                            release.wait(timeout=8)
                    except Exception:
                        pass

                waiter = threading.Thread(target=occupy, daemon=True)
                waiter.start()
                self.assertTrue(started.wait(timeout=5), "waiter did not start")
                # Let the waiter enqueue in the pool before the next
                # acquisition; poll pool stats so the queue-full path is
                # deterministic rather than a timing guess.
                deadline = time.monotonic() + 5
                while True:
                    try:
                        waiting = pool.get_stats().get("requests_waiting", 0)
                    except Exception:
                        waiting = 0
                    if waiting >= 1:
                        break
                    if time.monotonic() > deadline:
                        self.fail("queue-full waiter never queued; cannot verify TooManyRequests path")
                    time.sleep(0.01)
                try:
                    with self.assertRaises(TooManyRequests):
                        with pool.connection(timeout=5):
                            pass
                    status, payload, headers = call(app)
                finally:
                    release.set()
                    waiter.join(timeout=5)
                self.assertEqual(503, status)
                self.assertEqual({"message": MESSAGES[503]}, payload)
                self.assertIn("application/json", headers.get("Content-Type", ""))


class SessionInvalidationDuringBodyReadTests(unittest.TestCase):
    """Task/material POSTs read the body before resolving identity (synthetic only).

    A logout, rotation or expiry during the network body read must deny with
    401 before any authority check or write, matching the dossier POST order.
    """

    def setUp(self):
        self.fixture = PostgresFixture(self, create_schema=False)
        schema = self.fixture.schema
        self.key = token_bytes(32)
        self.owner = self.fixture.owner
        self.author, self.manager, _ = seed(self.owner, schema)
        self.fixture.configure()
        self.app = App(self.fixture.runtime_dsn, schema, "http://127.0.0.1:8765", self.key)

    def login_token(self, account):
        raw = json.dumps({"login": account["login"],
                          "password": account["password"]}).encode()
        env = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/api/session",
            "QUERY_STRING": "",
            "HTTP_HOST": self.app.host,
            "HTTP_ORIGIN": self.app.origin,
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(raw)),
            "wsgi.input": io.BytesIO(raw),
        }
        captured = {}

        def respond(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)

        body = b"".join(self.app(env, respond))
        self.assertTrue(captured["status"].startswith("200"), body.decode())
        match = re.search(r"crm_sandbox=([A-Za-z0-9_-]{43})",
                          captured["headers"].get("Set-Cookie", ""))
        self.assertIsNotNone(match, captured["headers"])
        return match.group(1)

    def post_with_invalidation(self, path, payload, token, invalidate):
        raw = json.dumps(payload).encode()
        inner = io.BytesIO(raw)
        armed = {"done": False}

        class InvalidatingReader:
            def read(self, size=-1):
                if not armed["done"]:
                    armed["done"] = True
                    invalidate()
                return inner.read(size)

        env = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": path,
            "QUERY_STRING": "",
            "HTTP_HOST": self.app.host,
            "HTTP_ORIGIN": self.app.origin,
            "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(raw)),
            "HTTP_COOKIE": f"crm_sandbox={token}",
            "wsgi.input": InvalidatingReader(),
        }
        captured = {}

        def respond(status, headers):
            captured["status"] = status
            captured["headers"] = dict(headers)

        body = b"".join(self.app(env, respond))
        status = int(captured["status"].split()[0])
        try:
            data = json.loads(body.decode())
        except Exception:
            data = None
        self.assertTrue(armed["done"], "body was never read; TOCTOU not exercised")
        return status, data

    def material_counts(self):
        return {
            name: self.owner.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
            for name, table in (("requests", "material_requests"),
                                ("revisions", "material_revisions"),
                                ("events", "material_events"),
                                ("commands", "material_commands"))
        }

    def task_counts(self):
        return {
            name: self.owner.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
            for name, table in (("tasks", "project_tasks"), ("events", "task_events"))
        }

    def invalidators(self, account_id):
        return {
            "logout": lambda: self.owner.execute(
                "DELETE FROM sandbox_sessions WHERE account_id=%s", (account_id,)),
            "rotate": lambda: self.owner.execute(
                "UPDATE sandbox_sessions SET token_hash=%s WHERE account_id=%s",
                (sha256(token_bytes(32)).digest(), account_id)),
            "expiry": lambda: self.owner.execute(
                "UPDATE sandbox_sessions SET expires_at=clock_timestamp()-make_interval(secs=>1)"
                " WHERE account_id=%s", (account_id,)),
        }

    def test_material_session_invalidated_during_body_read_is_401_without_write(self):
        path = (f"/api/workspaces/{self.author['workspace']}"
                f"/projects/{self.author['project']}/materials")
        for mode, invalidate in self.invalidators(self.author["account"]).items():
            with self.subTest(mode=mode):
                token = self.login_token(self.author)
                before = self.material_counts()
                payload = {"action": "submit", "key": str(uuid4()),
                           "title": f"Mẫu {mode}", "justification": "Lắp đặt", "estimate": 100}
                status, data = self.post_with_invalidation(path, payload, token, invalidate)
                self.assertEqual(401, status, data)
                self.assertEqual({"message": MESSAGES[401]}, data)
                self.assertEqual(before, self.material_counts(),
                                 f"{mode} during body read must not write business or history rows")

    def test_task_session_invalidated_during_body_read_is_401_without_write(self):
        path = (f"/api/workspaces/{self.manager['workspace']}"
                f"/projects/{self.manager['project']}/tasks")
        for mode, invalidate in self.invalidators(self.manager["account"]).items():
            with self.subTest(mode=mode):
                token = self.login_token(self.manager)
                before = self.task_counts()
                payload = {"key": str(uuid4()), "assignee": str(self.author["account"]),
                           "title": f"Kiểm tra {mode}", "scope": "Zone A",
                           "acceptance": "Report", "due": "2026-12-02"}
                status, data = self.post_with_invalidation(path, payload, token, invalidate)
                self.assertEqual(401, status, data)
                self.assertEqual({"message": MESSAGES[401]}, data)
                self.assertEqual(before, self.task_counts(),
                                 f"{mode} during body read must not write business or history rows")


if __name__ == "__main__":
    unittest.main()
