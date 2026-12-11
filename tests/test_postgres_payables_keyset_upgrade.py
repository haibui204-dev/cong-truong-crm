"""Proof that the claims indexes append to a populated Payables-first database."""
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from foundation.migrate import MIGRATIONS, apply
from postgres_fixture import PostgresFixture
import test_postgres_payables as payables_fixtures


PAYABLES = "018_payables.sql"
PAGINATION = "019_claim_list_indexes.sql"
LEGACY = "018_claim_list_indexes.sql"
INDEXES = ("payment_claims_party_created", "payment_claims_project_created")


class PayablesKeysetUpgradeTests(unittest.TestCase):
    def ledger(self, fixture):
        return fixture.owner.execute(
            "SELECT name,sha256,applied_at FROM schema_migrations ORDER BY name").fetchall()

    def through_018(self):
        directory = Path(self.enterContext(TemporaryDirectory(prefix="crm-payables-first-")))
        for path in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
            if int(path.name[:3]) <= 18:
                copy(path, directory)
        return directory

    def indexes(self, fixture):
        rows = fixture.owner.execute("""SELECT c.relname, i.indisvalid, i.indisready
            FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=current_schema() AND c.relname=ANY(%s) ORDER BY c.relname""",
            (list(INDEXES),)).fetchall()
        return [(r["relname"],r["indisvalid"],r["indisready"]) for r in rows]

    def snapshot(self, fixture):
        return {table: fixture.owner.execute(
            f"SELECT to_jsonb(t) AS row FROM {table} t ORDER BY to_jsonb(t)").fetchall()
            for table in ("payment_claims", "claim_revisions", "claim_decisions",
                          "claim_certificate_links", "commercial_commands", "payables",
                          "payment_evidence", "payable_allocations", "payable_adjustments")}

    def test_populated_payables_first_upgrade_preserves_claims_and_books(self):
        directory = self.through_018()
        case = payables_fixtures.PayablesTests()
        self.addCleanup(case.doCleanups)
        # Seed with the exact prior filenames/bytes, not with the full candidate.
        with patch("foundation.seed_browser.apply", side_effect=lambda db: apply(db, directory)):
            case.setUp()
        fixture = case.fixture
        before = self.ledger(fixture)
        self.assertEqual(18, len(before))
        self.assertEqual(PAYABLES, before[-1]["name"])
        self.assertEqual([], self.indexes(fixture))
        setup = case.recognized_basis()
        caller = setup["manager"]
        status, evidence = case.post_payable(caller, case.evidence_payload(
            setup["party_id"], 10_000_000, "SYNTHETIC-KEYSET-01"))
        self.assertEqual(201, status, evidence)
        allocation_cmd = case.allocate_payload(evidence["evidence_id"], setup["payable_id"], 10_000_000)
        status, allocation = case.post_payable(caller, allocation_cmd)
        self.assertEqual(201, status, allocation)
        for _ in range(53):
            status, draft = case.post_claim(caller, case.create_payload(
                setup["party_id"], 1, setup["certificate_id"]))
            self.assertEqual(201, status, draft)
        history = self.snapshot(fixture)
        self.assertEqual(54, len(history["payment_claims"]))
        self.assertEqual(1, len(history["payable_allocations"]))
        status, payable_before = case.read_payable(caller, setup["payable_id"])
        self.assertEqual(200, status, payable_before)
        self.assertEqual(20_000_000, payable_before["remaining_vnd"])

        fixture.migrate()
        after = self.ledger(fixture)
        self.assertEqual(before, after[:-1])  # Includes original filenames, hashes and timestamps.
        self.assertEqual(PAGINATION, after[-1]["name"])
        self.assertEqual([(name,True,True) for name in INDEXES], self.indexes(fixture))
        self.assertEqual(history, self.snapshot(fixture))
        self.assertEqual((200,payable_before), case.read_payable(caller, setup["payable_id"]))
        self.assertEqual((201,allocation), case.post_payable(caller, allocation_cmd))
        self.assertEqual(history, self.snapshot(fixture))

        status, first = case.http(caller, "GET", case.claims_path)
        self.assertEqual(200, status, first)
        self.assertEqual(50, len(first["claims"]))
        status, second = case.http(caller, "GET",
            case.claims_path+"?"+urlencode({"after":first["after"]}))
        self.assertEqual(200, status, second)
        self.assertEqual(4, len(second["claims"]))
        self.assertIsNone(second["after"])
        actual = [row["claim_id"] for page in (first,second) for row in page["claims"]]
        expected = fixture.owner.execute("SELECT id FROM payment_claims ORDER BY created_at,id").fetchall()
        self.assertEqual([str(row["id"]) for row in expected], actual)

        fixture.migrate()
        self.assertEqual(after, self.ledger(fixture))
        self.assertEqual(history, self.snapshot(fixture))

    def test_old_index_lineage_fails_closed_without_rewriting_ledger(self):
        fixture = PostgresFixture(self)
        legacy = self.through_018()
        (legacy/PAYABLES).unlink()  # Temporary test input only; no migration ledger edits.
        copy(MIGRATIONS/PAGINATION, legacy/LEGACY)
        fixture.migrate(legacy)
        before = self.ledger(fixture)
        self.assertEqual(LEGACY, before[-1]["name"])
        self.assertEqual([(name,True,True) for name in INDEXES], self.indexes(fixture))
        with self.assertRaisesRegex(RuntimeError, "Unknown previously applied migration"):
            fixture.migrate()
        self.assertEqual(before, self.ledger(fixture))
        self.assertIsNone(fixture.owner.execute(
            "SELECT to_regclass('payables') AS name").fetchone()["name"])
