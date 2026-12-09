"""Pool admission maps to JSON 503 with a real psycopg_pool (synthetic only)."""
import io
import json
import threading
import unittest
from secrets import token_bytes

from psycopg_pool import ConnectionPool
from psycopg_pool.errors import PoolTimeout, TooManyRequests

from foundation.browser_app import App, MESSAGES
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


if __name__ == "__main__":
    unittest.main()
