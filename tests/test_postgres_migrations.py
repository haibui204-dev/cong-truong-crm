"""Migration proofs on disposable owned schemas.

Proof A applies 001-023 to a fresh non-superuser-owned schema.
Proof B provisions the exact Slice A set 001-007 with its original ledger and
then runs the Slice B/C/D runner against the same schema, applying only 008-023
and leaving the 001-007 names and hashes byte-identical.
"""
from hashlib import sha256
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
import unittest

from foundation.migrate import MIGRATIONS
from postgres_fixture import PostgresFixture
from psycopg import errors

SLICE_A = ("001_material_requests.sql", "002_browser_sessions.sql",
           "003_runtime_membership_lock.sql", "004_project_tasks.sql",
           "005_task_noop_receipts.sql", "006_technical_dossiers.sql",
           "007_project_files.sql")
SLICE_B = ("008_work_breakdown_boq.sql", "009_construction_schedule.sql",
           "010_daily_diary.sql")
SLICE_C = ("011_installed_quantities.sql",)
SLICE_D = ("012_counterparties_agreements.sql", "013_allowances_purchases.sql",
           "014_deliveries_stock.sql", "015_site_attendance.sql")
SLICE_E = ("016_certification.sql", "017_claims_advances.sql", "018_payables.sql",
           "019_budget_cashflow.sql", "020_successor_debit.sql", "021_claim_list_indexes.sql",
           "022_payable_adjustment_approval.sql", "023_allowance_approval.sql")


class MigrationProofTests(unittest.TestCase):
    def ledger(self, owner):
        return owner.execute(
            "SELECT name,sha256 FROM schema_migrations ORDER BY name").fetchall()

    def assert_hashes_match_files(self, rows):
        self.assertEqual(len(rows), len({row["name"] for row in rows}))
        for row in rows:
            path = MIGRATIONS / row["name"]
            self.assertTrue(path.is_file(), row["name"])
            self.assertEqual(sha256(path.read_bytes()).hexdigest(), row["sha256"],
                             row["name"])

    def test_fresh_owned_schema_applies_001_through_023_and_reruns_idempotently(self):
        fixture = PostgresFixture(self)
        fixture.migrate()
        rows = self.ledger(fixture.owner)
        self.assertEqual(list(SLICE_A + SLICE_B + SLICE_C + SLICE_D + SLICE_E),
                         [row["name"] for row in rows])
        self.assert_hashes_match_files(rows)
        # Re-running the exact runner must not edit or duplicate the ledger.
        fixture.migrate()
        self.assertEqual(rows, self.ledger(fixture.owner))
        fixture.configure()
        runtime = fixture.runtime()
        # The runtime login can read the new app tables but not the ledger.
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM boq_baselines").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM agreements").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM purchase_orders").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM stock_movements").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM site_attendance").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM certification_bases").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM payment_claims").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM advances").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM payables").fetchone()["n"])
        self.assertEqual(0, runtime.execute(
            "SELECT count(*) AS n FROM payment_evidence").fetchone()["n"])
        with self.assertRaises(errors.InsufficientPrivilege):
            runtime.execute("SELECT count(*) FROM schema_migrations").fetchone()

    def test_slice_a_schema_applies_only_008_023_and_preserves_001_007_hashes(self):
        fixture = PostgresFixture(self)
        with TemporaryDirectory(prefix="slice-a-migrations-") as directory:
            for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
                if int(path.name[:3]) <= 7:
                    copy(path, directory)
            fixture.migrate(Path(directory))
        before = self.ledger(fixture.owner)
        self.assertEqual(list(SLICE_A), [row["name"] for row in before])
        # The real Slice B/C runner now runs against the same schema and ledger.
        fixture.migrate()
        after = self.ledger(fixture.owner)
        self.assertEqual(list(SLICE_A + SLICE_B + SLICE_C + SLICE_D + SLICE_E),
                         [row["name"] for row in after])
        self.assertEqual(before, after[:len(before)])
        self.assert_hashes_match_files(after)
        fixture.migrate()
        self.assertEqual(after, self.ledger(fixture.owner))
        fixture.configure()
        fixture.runtime()
