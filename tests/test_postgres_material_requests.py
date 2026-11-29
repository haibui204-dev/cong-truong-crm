"""Integration tests. CRM_TEST_DSN must name a disposable PostgreSQL test database."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from uuid import uuid4

import psycopg
from psycopg import sql

from foundation.material_requests import MaterialError, Scope, command, list_requests
from foundation.migrate import MIGRATIONS, apply


DSN = os.environ.get("CRM_TEST_DSN")


class MaterialTests(unittest.TestCase):
    def connect(self):
        con = psycopg.connect(DSN, autocommit=True, connect_timeout=5)
        con.execute(sql.SQL("SET search_path TO {}, pg_catalog").format(sql.Identifier(self.schema)))
        return con

    def setUp(self):
        if not DSN:
            self.fail("Set CRM_TEST_DSN to a disposable PostgreSQL database")
        self.schema = "crm_test_" + uuid4().hex
        self.db = self.connect()
        self.addCleanup(self.db.close)
        schema = sql.Identifier(self.schema)
        self.db.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        self.addCleanup(self.db.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(schema))
        apply(self.db)
        a, b, p, q = (uuid4() for _ in range(4))
        author, manager, other = (uuid4() for _ in range(3))
        with self.db.cursor() as cur:
            cur.executemany("INSERT INTO workspaces VALUES (%s)", [(a,), (b,)])
            cur.executemany("INSERT INTO accounts VALUES (%s)", [(author,), (manager,), (other,)])
            cur.executemany("INSERT INTO projects VALUES (%s,%s)", [(a, p), (a, q), (b, p)])
            cur.executemany("INSERT INTO project_members VALUES (%s,%s,%s,%s)", [
                (a, p, author, "member"), (a, p, manager, "manager"), (a, p, other, "member"),
                (a, q, manager, "manager"), (b, p, manager, "manager"),
            ])
        self.author, self.manager, self.other = (Scope(a, p, x) for x in (author, manager, other))
        self.outside = [Scope(a, q, manager), Scope(b, p, manager)]

    def submit(self, actor=None, key=None, **fields):
        return command(self.db, actor or self.author, key=key or uuid4(), action="submit",
                       **({"title": "Ống cấp nước", "justification": "Lắp đặt", "estimate": 500} | fields))

    def step(self, scope, action, row, key=None, **fields):
        return command(self.db, scope, key=key or uuid4(), action=action,
                       request=row["id"], version=row["version"], **fields)

    def expect(self, status, fn, *args, **kwargs):
        with self.assertRaises(MaterialError) as out:
            fn(*args, **kwargs)
        self.assertEqual(status, out.exception.status)

    def counts(self):
        return self.db.execute("""SELECT (SELECT count(*) FROM material_requests),
            (SELECT count(*) FROM material_revisions), (SELECT count(*) FROM material_events),
            (SELECT count(*) FROM material_commands)""").fetchone()

    def race(self, calls):
        gate = Barrier(len(calls), timeout=5)

        def run(call):
            with self.connect() as connection:
                gate.wait()
                try:
                    return command(connection, **call)
                except MaterialError as error:
                    return error.status

        with ThreadPoolExecutor(max_workers=len(calls)) as pool:
            return list(pool.map(run, calls))

    def test_return_resubmit_and_approve_keeps_snapshots_and_policy(self):
        first = self.submit()
        returned = self.step(self.manager, "return", first, reason="Cần bổ sung")
        second = self.step(self.author, "resubmit", returned, title="Ống", justification="Bổ sung", estimate=1250)
        self.expect(409, self.step, self.manager, "approve", first, reason="Không được ghi vào bản cũ")
        done = self.step(self.manager, "approve", second, reason="Đủ căn cứ")
        self.assertEqual((4, 2, "approved"), (done["version"], done["revision"], done["state"]))
        self.assertEqual([(1, 500), (2, 1250)], self.db.execute(
            "SELECT revision, estimate_vnd FROM material_revisions ORDER BY revision").fetchall())
        self.assertEqual([(None, "submitted", 1), ("submitted", "returned", 1),
                          ("returned", "submitted", 1), ("submitted", "approved", 1)],
                         self.db.execute("""SELECT previous_state,state,policy_version
                                          FROM material_events ORDER BY version""").fetchall())
        self.assertEqual((1, 2, 4, 4), self.counts())

    def test_project_workspace_and_object_isolation(self):
        first = self.submit()
        for scope in [self.other, *self.outside]:
            self.assertEqual([], list_requests(self.db, scope)["items"])
            self.expect(404, self.step, scope, "approve", first, reason="Không thấy")
        self.expect(403, self.step, self.author, "approve", first, reason="Không tự duyệt")
        authored_by_manager = self.submit(self.manager)
        self.expect(403, self.step, self.manager, "approve", authored_by_manager, reason="Không tự duyệt")
        self.assertEqual(2, len(list_requests(self.db, self.manager)["items"]))
        self.assertEqual(1, len(list_requests(self.db, self.author)["items"]))

    def test_replay_after_lost_response_and_revocation(self):
        first = self.submit()
        key = uuid4()
        done = self.step(self.manager, "approve", first, key=key, reason="Duyệt")
        self.assertEqual(done, self.step(self.manager, "approve", first, key=key, reason="Duyệt"))
        self.expect(409, self.step, self.manager, "approve", first, key=key, reason="Khác dữ liệu")
        self.db.execute("UPDATE project_members SET role='member' WHERE account_id=%s", (self.manager.actor,))
        self.expect(404, self.step, self.manager, "approve", first, key=key, reason="Duyệt")
        self.assertEqual([], list_requests(self.db, self.manager)["items"])
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.manager.actor,))
        self.expect(404, list_requests, self.db, self.manager)
        self.assertEqual((1, 1, 2, 2), self.counts())

    def test_independent_approval_and_return_race(self):
        first = self.submit()
        self.db.execute("UPDATE project_members SET role='manager' WHERE account_id=%s", (self.other.actor,))
        fields = dict(request=first["id"], version=1, reason="Đối chiếu")
        results = self.race([dict(scope=self.manager, key=uuid4(), action="approve", **fields),
                             dict(scope=self.other, key=uuid4(), action="return", **fields)])
        self.assertEqual(1, results.count(409))
        winner = next(item for item in results if item != 409)
        self.assertEqual(2, winner["version"])
        self.assertEqual(winner["state"], list_requests(self.db, self.author)["items"][0]["state"])
        self.assertEqual((1, 1, 2, 2), self.counts())

    def test_independent_idempotent_submit_race(self):
        fields = dict(scope=self.author, key=uuid4(), action="submit",
                      title="Phụ kiện", justification="Thi công", estimate=123)
        first, second = self.race([fields, fields])
        self.assertEqual(first, second)
        self.assertEqual((1, 1, 1, 1), self.counts())

    def test_resubmit_race_cannot_replace_the_new_revision(self):
        first = self.submit()
        returned = self.step(self.manager, "return", first, reason="Làm rõ")
        fields = dict(scope=self.author, action="resubmit", request=returned["id"],
                      version=returned["version"], title="Sửa", justification="Đã bổ sung")
        results = self.race([dict(key=uuid4(), estimate=501, **fields),
                             dict(key=uuid4(), estimate=502, **fields)])
        self.assertEqual(1, results.count(409))
        self.assertIn(list_requests(self.db, self.author)["items"][0]["estimate_vnd"], (501, 502))
        self.assertEqual((1, 2, 3, 3), self.counts())

    def test_page_bound_and_revoked_continuation(self):
        for _ in range(52):
            self.submit()
        a = list_requests(self.db, self.manager)
        b = list_requests(self.db, self.manager, after=a["after"])
        self.assertEqual((50, 2, None), (len(a["items"]), len(b["items"]), b["after"]))
        all_ids = [item["id"] for item in a["items"] + b["items"]]
        self.assertEqual(sorted(set(all_ids)), all_ids)
        self.expect(400, list_requests, self.db, self.manager, limit=101)
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.manager.actor,))
        self.expect(404, list_requests, self.db, self.manager, after=a["after"])

    def test_invalid_money_and_db_history_immutability(self):
        for estimate in (True, -1, 0, 1.5, "100", 2**53):
            self.expect(400, self.submit, estimate=estimate)
        self.expect(400, self.submit, title="\ud800")
        self.submit(estimate=(2**53)-1)
        for query in ("UPDATE material_revisions SET estimate_vnd=9", "DELETE FROM material_events"):
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.db.execute(query)
        self.assertEqual((1, 1, 1, 1), self.counts())

    def test_migrations_repeat_on_populated_db_and_reject_changed_history(self):
        first = self.submit()
        apply(self.db)
        self.assertEqual(first["id"], list_requests(self.db, self.author)["items"][0]["id"])
        with TemporaryDirectory() as directory:
            path = Path(directory)
            for migration in MIGRATIONS.glob("*.sql"):
                shutil.copy(migration, path)
            (path / "001_material_requests.sql").write_text("SELECT 1;\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "was edited"):
                apply(self.db, path)
        self.assertEqual((1, 1, 1, 1), self.counts())

    def test_write_failure_rolls_back_revision_and_idempotency(self):
        self.db.execute("ALTER TABLE material_events ADD CONSTRAINT test_force_error CHECK (version > 1) NOT VALID")
        key = uuid4()
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.submit(key=key)
        self.assertEqual((0, 0, 0, 0), self.counts())
        self.db.execute("ALTER TABLE material_events DROP CONSTRAINT test_force_error")
        self.assertEqual(1, self.submit(key=key)["version"])


if __name__ == "__main__":
    unittest.main()
