"""Prove the claims indexes append to the exact, populated owner successor-debit schema."""
from contextlib import contextmanager
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from foundation import runtime_roles
from foundation.migrate import MIGRATIONS, apply
from postgres_fixture import PostgresFixture
import test_postgres_budget as budget_fixtures


PAYABLES = "018_payables.sql"
BUDGET = "019_budget_cashflow.sql"
SUCCESSION = "020_successor_debit.sql"
PAGINATION = "021_claim_list_indexes.sql"
APPROVAL = "022_payable_adjustment_approval.sql"
INDEXES = ("payment_claims_party_created", "payment_claims_project_created")
PRE_022_PAYABLE_ADJUSTMENTS = ("workspace_id", "project_id", "id", "payable_id",
                                 "delta_vnd", "reason", "actor_id", "adjusted_at")


@contextmanager
def pre_022_runtime_columns():
    """Let runtime validation describe a pre-022 schema during population.

    The current runtime contract expects the 022 adjustment columns; a schema
    populated through 020/021 has none of them yet. Population code runs
    against that older shape, then the real migrate() applies 021/022 and
    fixture.configure() re-grants under the current contract.
    """
    original = runtime_roles.EXPECTED_COLUMNS["payable_adjustments"]
    runtime_roles.EXPECTED_COLUMNS["payable_adjustments"] = PRE_022_PAYABLE_ADJUSTMENTS
    try:
        yield
    finally:
        runtime_roles.EXPECTED_COLUMNS["payable_adjustments"] = original


def ledger(fixture):
    return fixture.owner.execute(
        "SELECT name,sha256,applied_at FROM schema_migrations ORDER BY name").fetchall()


def through_020(test):
    directory = Path(test.enterContext(TemporaryDirectory(prefix="crm-successor-first-")))
    for path in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
        if int(path.name[:3]) <= 20:
            copy(path, directory)
    return directory


def indexes(fixture):
    rows = fixture.owner.execute("""SELECT c.relname, i.indisvalid, i.indisready
        FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname=current_schema() AND c.relname=ANY(%s) ORDER BY c.relname""",
        (list(INDEXES),)).fetchall()
    return [(r["relname"],r["indisvalid"],r["indisready"]) for r in rows]


def snapshot(fixture):
    return {table: fixture.owner.execute(
        f"SELECT to_jsonb(t) AS row FROM {table} t ORDER BY to_jsonb(t)").fetchall()
        for table in ("payment_claims", "claim_revisions", "claim_decisions",
                      "claim_certificate_links", "commercial_commands", "payables",
                      "payment_evidence", "payable_allocations", "payable_adjustments",
                      "budget_lines", "budget_line_versions", "purchase_orders",
                      "purchase_order_lines", "quantity_measurements", "quantity_events",
                      "certification_bases", "certification_allocations", "certification_certificates",
                      "certification_commands", "certification_debits", "certification_debit_assignments",
                      "measurement_replacements")}


def populated_020(test):
    directory = through_020(test)
    case = budget_fixtures.BudgetCashflowTests()
    test.addCleanup(case.doCleanups)
    with pre_022_runtime_columns():
        # Exact owner filenames/bytes, not a 021 schema with indexes removed.
        with patch("foundation.seed_browser.apply", side_effect=lambda db: apply(db, directory)):
            case.setUp()
        fixture = case.fixture
        before = ledger(fixture)
        test.assertEqual(20, len(before))
        test.assertEqual([PAYABLES,BUDGET,SUCCESSION], [r["name"] for r in before[-3:]])
        test.assertEqual([], indexes(fixture))
        setup = case.finance_fixture()
        # OD-4: manager recognizes and verifies; the allocation must come
        # from the distinct allocator carried by the shared finance fixture.
        caller = setup["manager"]
        allocator = setup["allocator"]
        start, end = (d.isoformat() for d in case.period_of_fixture(setup))
        evidence = case.evidence(caller, setup["party_id"], 10_000_000, "SYNTHETIC-KEYSET-20", start)
        payable_id = setup["payable"]["payable_id"]
        allocation = dict(action="allocate", key=str(uuid4()), evidence_id=evidence["evidence_id"],
                          allocations=[dict(payable_id=payable_id, amount_vnd=10_000_000)])
        status, receipt = case.http(allocator, "POST", case.payables_path, allocation)
        test.assertEqual(201, status, receipt)
        for _ in range(53):
            status, draft = case.http(caller, "POST", case.claims_path, dict(
                action="create", key=str(uuid4()), party_type="owner", party_id=setup["party_id"],
                amount_vnd=1, certificates=[dict(certificate_id=setup["certificate_id"],
                                                amount_vnd=1)], note=None))
            test.assertEqual(201, status, draft)
        caller = allocator
        paths = (case.payables_path + "/" + payable_id, case.budget_path,
                 case.cashflow_path + "?" + urlencode({"from":start,"to":end}))
        projections = [case.http(caller, "GET", url) for url in paths]
        test.assertEqual([200,200,200], [s for s,_ in projections])
        payable, budget, cashflow = (value for _,value in projections)
        test.assertEqual(20_000_000, payable["remaining_vnd"])
        # Preserve the owner's current report semantics, not business approval of those semantics.
        # A3 (PR #59): actual_vnd is now recognized cost only (30m), variance is
        # budget - recognized (70m); the 25m issued PO is commitments/exposure,
        # no longer conflated into actuals.
        test.assertEqual((100_000_000,30_000_000,70_000_000), tuple(
            budget["totals"][k] for k in ("budget_vnd","actual_vnd","variance_vnd")))
        test.assertEqual((55_000_000,10_000_000), tuple(
            cashflow["totals"][k] for k in ("expected_vnd","recorded_vnd")))
        rows = snapshot(fixture)
        test.assertEqual((54,1,1,1), tuple(len(rows[k]) for k in (
            "payment_claims","payable_allocations","budget_line_versions","purchase_orders")))
        test.assertEqual((1,1,1), tuple(len(rows[k]) for k in (
            "certification_certificates","certification_debits","certification_debit_assignments")))
    return case, caller, before, rows, paths, projections, allocation, receipt


class PayablesKeysetUpgradeTests(unittest.TestCase):
    def test_populated_owner_020_upgrade_preserves_books_and_projections(self):
        case, caller, before, rows, paths, projections, allocation, receipt = populated_020(self)
        fixture = case.fixture
        fixture.migrate()
        after = ledger(fixture)
        self.assertEqual(before, after[:-2])  # Includes original filenames, hashes, timestamps.
        self.assertEqual([PAGINATION, APPROVAL], [row["name"] for row in after[-2:]])
        fixture.configure()
        self.assertEqual([(name,True,True) for name in INDEXES], indexes(fixture))
        self.assertEqual(rows, snapshot(fixture))
        self.assertEqual(projections, [case.http(caller, "GET", url) for url in paths])
        self.assertEqual((201,receipt), case.http(caller, "POST", case.payables_path, allocation))
        self.assertEqual(rows, snapshot(fixture))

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
        self.assertEqual(after, ledger(fixture))
        self.assertEqual(rows, snapshot(fixture))

    def test_old_index_lineages_fail_closed_without_ledger_rewrites(self):
        for version in (18,19,20):
            with self.subTest(version=version):
                fixture = PostgresFixture(self)
                legacy = through_020(self)
                # Modify temporary test inputs, never a real migration ledger.
                (legacy/SUCCESSION).unlink()
                if version<=19:
                    (legacy/BUDGET).unlink()
                if version==18:
                    (legacy/PAYABLES).unlink()
                name = f"{version:03}_claim_list_indexes.sql"
                copy(MIGRATIONS/PAGINATION, legacy/name)
                fixture.migrate(legacy)
                before = ledger(fixture)
                self.assertEqual(name, before[-1]["name"])
                self.assertEqual([(i,True,True) for i in INDEXES], indexes(fixture))
                with self.assertRaisesRegex(RuntimeError, "Unknown previously applied migration"):
                    fixture.migrate()
                self.assertEqual(before, ledger(fixture))
                self.assertIsNone(fixture.owner.execute(
                    "SELECT to_regclass('measurement_replacements') AS name").fetchone()["name"])
                if version==20:
                    self.assertEqual(BUDGET,before[-2]["name"])
