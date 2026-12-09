"""Pool admission maps to JSON 503 with a real psycopg_pool (synthetic only)."""
import io
import json
import re
import threading
import time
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


class SessionInvalidationInsideWriteTxnTests(unittest.TestCase):
    """In-txn session row lock wins over a passed autocommit identity (synthetic only).

    The pre-read identity() can pass, then a logout, rotation or expiry can
    commit while the write waits for its project/record lock. Revalidating
    the token inside the write txn with a SELECT FOR SHARE row lock held
    before any membership/project/record lock must deny with 401 and leave
    business, history and idempotency receipts unchanged. The owner
    connection invalidates while the runtime connection writes: invalidation
    via the second connection wins.
    """

    def setUp(self):
        self.fixture = PostgresFixture(self, create_schema=False)
        schema = self.fixture.schema
        self.key = token_bytes(32)
        self.owner = self.fixture.owner
        self.author, self.manager, _ = seed(self.owner, schema)
        self.fixture.configure()
        self.runtime = self.fixture.runtime()
        self.app = App(self.fixture.runtime_dsn, schema, "http://127.0.0.1:8765", self.key)

    def create_session(self, account_id):
        token_hash = token_bytes(32)
        self.owner.execute(
            "INSERT INTO sandbox_sessions VALUES (%s,%s,clock_timestamp()+make_interval(secs=>3600))"
            " ON CONFLICT (account_id) DO UPDATE SET token_hash=EXCLUDED.token_hash,"
            " expires_at=EXCLUDED.expires_at",
            (account_id, token_hash))
        return token_hash

    def invalidate(self, mode, account_id, token_hash):
        if mode == "logout":
            self.owner.execute("DELETE FROM sandbox_sessions WHERE account_id=%s", (account_id,))
        elif mode == "rotate":
            self.owner.execute("UPDATE sandbox_sessions SET token_hash=%s WHERE account_id=%s",
                               (sha256(token_bytes(32)).digest(), account_id))
        else:
            self.owner.execute("UPDATE sandbox_sessions SET expires_at=clock_timestamp()-make_interval(secs=>1)"
                               " WHERE account_id=%s", (account_id,))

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

    def dossier_counts(self):
        return {
            name: self.owner.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
            for name, table in (("dossiers", "technical_dossiers"),
                                ("revisions", "technical_revisions"),
                                ("events", "technical_events"))
        }

    def test_material_invalidation_after_identity_denies_without_write(self):
        from foundation.material_requests import MaterialError, Scope, command
        scope = Scope(self.author["workspace"], self.author["project"], self.author["account"])
        # A valid session still writes: the row lock must not break the happy path.
        valid_hash = self.create_session(self.author["account"])
        command(self.runtime, scope, key=uuid4(), action="submit",
                title="Mẫu hợp lệ", justification="Lắp đặt", estimate=100,
                session_hash=valid_hash)
        for mode in ("logout", "rotate", "expiry"):
            with self.subTest(mode=mode):
                stale = self.create_session(self.author["account"])
                before = self.material_counts()
                # identity() in autocommit would have passed before this commit;
                # the owner commit below lands before the write txn starts.
                self.invalidate(mode, self.author["account"], stale)
                with self.assertRaises(MaterialError) as denied:
                    command(self.runtime, scope, key=uuid4(), action="submit",
                            title=f"Mẫu {mode}", justification="Lắp đặt", estimate=100,
                            session_hash=stale)
                self.assertEqual(401, denied.exception.status)
                self.assertEqual(before, self.material_counts(),
                                 f"{mode} after identity must not write business/history/receipt rows")

    def test_task_invalidation_after_identity_denies_without_write(self):
        from foundation.material_requests import MaterialError, Scope
        from foundation import tasks as task_service
        scope = Scope(self.manager["workspace"], self.manager["project"], self.manager["account"])
        valid_hash = self.create_session(self.manager["account"])
        task_service.change(self.runtime, scope,
                            {"key": str(uuid4()), "assignee": str(self.author["account"]),
                             "title": "Kiểm tra hợp lệ", "scope": "Zone A",
                             "acceptance": "Report", "due": "2026-12-02"},
                            session_hash=valid_hash)
        for mode in ("logout", "rotate", "expiry"):
            with self.subTest(mode=mode):
                stale = self.create_session(self.manager["account"])
                before = self.task_counts()
                self.invalidate(mode, self.manager["account"], stale)
                with self.assertRaises(MaterialError) as denied:
                    task_service.change(self.runtime, scope,
                                        {"key": str(uuid4()), "assignee": str(self.author["account"]),
                                         "title": f"Kiểm tra {mode}", "scope": "Zone A",
                                         "acceptance": "Report", "due": "2026-12-02"},
                                        session_hash=stale)
                self.assertEqual(401, denied.exception.status)
                self.assertEqual(before, self.task_counts(),
                                 f"{mode} after identity must not write business/history rows")

    def test_dossier_invalidation_after_identity_denies_without_write(self):
        from foundation.material_requests import MaterialError, Scope
        from foundation import dossiers as dossier_service
        scope = Scope(self.author["workspace"], self.author["project"], self.author["account"])
        valid_hash = self.create_session(self.author["account"])
        dossier_service.change(self.runtime, scope,
                               {"action": "submit", "key": str(uuid4()),
                                "title": "Hồ sơ hợp lệ", "category": "drawing",
                                "due": "2026-12-02", "reference": "MAU-VALID01",
                                "scope": "Pham vi", "evidence": "Bang chung"},
                               session_hash=valid_hash)
        for mode in ("logout", "rotate", "expiry"):
            with self.subTest(mode=mode):
                stale = self.create_session(self.author["account"])
                before = self.dossier_counts()
                self.invalidate(mode, self.author["account"], stale)
                with self.assertRaises(MaterialError) as denied:
                    dossier_service.change(self.runtime, scope,
                                           {"action": "submit", "key": str(uuid4()),
                                            "title": f"Hồ sơ {mode}", "category": "drawing",
                                            "due": "2026-12-02", "reference": "MAU-INVALID01",
                                            "scope": "Pham vi", "evidence": "Bang chung"},
                                           session_hash=stale)
                self.assertEqual(401, denied.exception.status)
                self.assertEqual(before, self.dossier_counts(),
                                 f"{mode} after identity must not write business/history rows")

    def create_expiring_session(self, account_id):
        # Short wall-clock TTL so expiry lands while the writer waits on a
        # record lock. No concurrent UPDATE is needed (and it would deadlock
        # against the writer's FOR SHARE session lock): the clock alone
        # invalidates the token, which FOR SHARE cannot serialize.
        token_hash = token_bytes(32)
        self.owner.execute(
            "INSERT INTO sandbox_sessions VALUES (%s,%s,clock_timestamp()+make_interval(secs=>1))"
            " ON CONFLICT (account_id) DO UPDATE SET token_hash=EXCLUDED.token_hash,"
            " expires_at=EXCLUDED.expires_at",
            (account_id, token_hash))
        return token_hash

    def wait_blocked(self, observer, writer_pid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            row = observer.execute(
                "SELECT pg_blocking_pids(%s::int) AS b", (writer_pid,)).fetchone()
            if row and row["b"]:
                return True
            time.sleep(0.01)
        return False

    def test_material_expiry_during_record_wait_denies_without_write(self):
        """Wall-clock expiry while blocked on the record lock must 401 (synthetic only).

        Two connections: the owner holds the material row lock, the runtime
        writer blocks on FOR UPDATE, the token expires via the clock while
        blocked, then the owner commits (releasing the lock and proving no
        concurrent invalidation write was needed). The recheck after the
        blocking lock must deny before any business/history/receipt write.
        """
        from foundation.material_requests import MaterialError, Scope, command
        author_scope = Scope(self.author["workspace"], self.author["project"],
                             self.author["account"])
        manager_scope = Scope(self.author["workspace"], self.author["project"],
                              self.manager["account"])
        valid_hash = self.create_session(self.author["account"])
        submitted = command(self.runtime, author_scope, key=uuid4(), action="submit",
                            title="Mẫu giữ khóa", justification="Lắp đặt", estimate=100,
                            session_hash=valid_hash)
        before = self.material_counts()
        short_hash = self.create_expiring_session(self.manager["account"])
        writer = self.runtime
        writer_pid = writer.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
        outcome = {}

        def run():
            try:
                command(writer, manager_scope, key=uuid4(), action="approve",
                        request=submitted["id"], version=submitted["version"],
                        reason="Duyệt khi hết hạn", session_hash=short_hash)
                outcome["ok"] = True
            except Exception as error:  # noqa: BLE001 - captured for assertion
                outcome["error"] = error

        with self.owner.transaction():
            self.owner.execute(
                """SELECT id FROM material_requests WHERE workspace_id=%s
                   AND project_id=%s AND id=%s FOR UPDATE""",
                (author_scope.workspace, author_scope.project, submitted["id"]))
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            self.assertTrue(self.wait_blocked(self.owner, writer_pid),
                            "writer never blocked on material row; cannot prove expiry-during-wait")
            # Let the 1s TTL lapse while the writer is still blocked on the row.
            time.sleep(1.3)
        thread.join(timeout=8)
        self.assertIn("error", outcome, "expired writer must not approve")
        self.assertIsInstance(outcome["error"], MaterialError)
        self.assertEqual(401, outcome["error"].status)
        self.assertEqual(before, self.material_counts(),
                         "expiry during record wait must not write business/history/receipt rows")

    def test_task_expiry_during_record_wait_denies_without_write(self):
        """Wall-clock expiry while blocked on the task row must 401 (synthetic only)."""
        from foundation.material_requests import MaterialError, Scope
        from foundation import tasks as task_service
        scope = Scope(self.manager["workspace"], self.manager["project"],
                      self.manager["account"])
        valid_hash = self.create_session(self.manager["account"])
        created = task_service.change(self.runtime, scope,
                                      {"key": str(uuid4()),
                                       "assignee": str(self.author["account"]),
                                       "title": "Kiểm tra giữ khóa", "scope": "Zone A",
                                       "acceptance": "Report", "due": "2026-12-02"},
                                      session_hash=valid_hash)
        before = self.task_counts()
        short_hash = self.create_expiring_session(self.manager["account"])
        writer = self.runtime
        writer_pid = writer.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
        outcome = {}

        def run():
            try:
                task_service.change(writer, scope,
                                    {"key": str(uuid4()), "task": str(created["id"]),
                                     "version": created["version"], "status": "doing"},
                                    session_hash=short_hash)
                outcome["ok"] = True
            except Exception as error:  # noqa: BLE001 - captured for assertion
                outcome["error"] = error

        with self.owner.transaction():
            self.owner.execute(
                """SELECT id FROM project_tasks WHERE workspace_id=%s
                   AND project_id=%s AND id=%s FOR UPDATE""",
                (scope.workspace, scope.project, created["id"]))
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            self.assertTrue(self.wait_blocked(self.owner, writer_pid),
                            "writer never blocked on task row; cannot prove expiry-during-wait")
            time.sleep(1.3)
        thread.join(timeout=8)
        self.assertIn("error", outcome, "expired writer must not update")
        self.assertIsInstance(outcome["error"], MaterialError)
        self.assertEqual(401, outcome["error"].status)
        self.assertEqual(before, self.task_counts(),
                         "expiry during record wait must not write business/history rows")

    def test_dossier_expiry_during_record_wait_denies_without_write(self):
        """Wall-clock expiry while blocked on the dossier row must 401 (synthetic only)."""
        from foundation.material_requests import MaterialError, Scope
        from foundation import dossiers as dossier_service
        author_scope = Scope(self.author["workspace"], self.author["project"],
                             self.author["account"])
        manager_scope = Scope(self.author["workspace"], self.author["project"],
                              self.manager["account"])
        valid_hash = self.create_session(self.author["account"])
        submitted = dossier_service.change(self.runtime, author_scope,
                                           {"action": "submit", "key": str(uuid4()),
                                            "title": "Hồ sơ giữ khóa", "category": "drawing",
                                            "due": "2026-12-02", "reference": "MAU-LOCK01",
                                            "scope": "Pham vi", "evidence": "Bang chung"},
                                           session_hash=valid_hash)
        before = self.dossier_counts()
        short_hash = self.create_expiring_session(self.manager["account"])
        writer = self.runtime
        writer_pid = writer.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
        outcome = {}

        def run():
            try:
                dossier_service.change(writer, manager_scope,
                                       {"action": "approve", "key": str(uuid4()),
                                        "dossier": str(submitted["id"]),
                                        "version": submitted["version"],
                                        "reason": "Duyệt khi hết hạn"},
                                       session_hash=short_hash)
                outcome["ok"] = True
            except Exception as error:  # noqa: BLE001 - captured for assertion
                outcome["error"] = error

        with self.owner.transaction():
            self.owner.execute(
                """SELECT id FROM technical_dossiers WHERE workspace_id=%s
                   AND project_id=%s AND id=%s FOR UPDATE""",
                (author_scope.workspace, author_scope.project, submitted["id"]))
            thread = threading.Thread(target=run, daemon=True)
            thread.start()
            self.assertTrue(self.wait_blocked(self.owner, writer_pid),
                            "writer never blocked on dossier row; cannot prove expiry-during-wait")
            time.sleep(1.3)
        thread.join(timeout=8)
        self.assertIn("error", outcome, "expired writer must not approve")
        self.assertIsInstance(outcome["error"], MaterialError)
        self.assertEqual(401, outcome["error"].status)
        self.assertEqual(before, self.dossier_counts(),
                         "expiry during record wait must not write business/history rows")


if __name__ == "__main__":
    unittest.main()
