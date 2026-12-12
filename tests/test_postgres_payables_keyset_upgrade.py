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
ALLOWANCE = "023_allowance_approval.sql"
INDEXES = ("payment_claims_party_created", "payment_claims_project_created")
PRE_022_PAYABLE_ADJUSTMENTS = ("workspace_id", "project_id", "id", "payable_id",
                                 "delta_vnd", "reason", "actor_id", "adjusted_at")
# 023 (flagged out-of-lane extension): a through-020 schema also lacks the
# allowance approval columns, so population patches those shapes too.
PRE_023_ALLOWANCE_VERSIONS = ("workspace_id", "project_id", "allowance_id", "version",
                              "supersedes_version", "boq_version", "boq_item_id", "unit",
                              "limit_quantity", "reason", "actor_id", "created_at")


@contextmanager
def pre_022_runtime_columns():
    """Let runtime validation/grants describe a pre-022 schema during population.

    The current runtime contract expects the 022 adjustment columns (SELECT
    via EXPECTED_COLUMNS, INSERT via status/proposed_by, UPDATE via
    status/approved_by/approved_at); a schema populated through 020/021 has
    none of them yet. Population code runs against that older shape, then
    the real migrate() applies 021/022 and fixture.configure() re-grants
    under the current contract.
    """
    saved = (runtime_roles.EXPECTED_COLUMNS["payable_adjustments"],
             runtime_roles.INSERT_COLUMNS.get("payable_adjustments"),
             runtime_roles.UPDATE_COLUMNS.get("payable_adjustments"),
             runtime_roles.EXPECTED_COLUMNS["supply_allowance_versions"],
             runtime_roles.INSERT_COLUMNS.get("supply_allowance_versions"),
             runtime_roles.UPDATE_COLUMNS.get("supply_allowance_versions"))
    runtime_roles.EXPECTED_COLUMNS["payable_adjustments"] = PRE_022_PAYABLE_ADJUSTMENTS
    runtime_roles.INSERT_COLUMNS["payable_adjustments"] = PRE_022_PAYABLE_ADJUSTMENTS[:-1]
    runtime_roles.UPDATE_COLUMNS.pop("payable_adjustments", None)
    runtime_roles.EXPECTED_COLUMNS["supply_allowance_versions"] = PRE_023_ALLOWANCE_VERSIONS
    runtime_roles.INSERT_COLUMNS["supply_allowance_versions"] = PRE_023_ALLOWANCE_VERSIONS[:-1]
    runtime_roles.UPDATE_COLUMNS.pop("supply_allowance_versions", None)
    try:
        yield
    finally:
        (runtime_roles.EXPECTED_COLUMNS["payable_adjustments"],
         runtime_roles.INSERT_COLUMNS["payable_adjustments"],
         runtime_roles.UPDATE_COLUMNS["payable_adjustments"],
         runtime_roles.EXPECTED_COLUMNS["supply_allowance_versions"],
         runtime_roles.INSERT_COLUMNS["supply_allowance_versions"],
         runtime_roles.UPDATE_COLUMNS["supply_allowance_versions"]) = saved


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
    # payable_adjustments is compared on its pre-022 columns only, so a
    # population-era row can be proved unchanged across the 022 upgrade
    # (the new approval columns are asserted separately by the callers).
    result = {}
    for table in ("payment_claims", "claim_revisions", "claim_decisions",
                  "claim_certificate_links", "commercial_commands", "payables",
                  "payment_evidence", "payable_allocations", "payable_adjustments",
                  "budget_lines", "budget_line_versions", "purchase_orders",
                  "purchase_order_lines", "quantity_measurements", "quantity_events",
                  "certification_bases", "certification_allocations", "certification_certificates",
                  "certification_commands", "certification_debits", "certification_debit_assignments",
                  "measurement_replacements"):
        if table == "payable_adjustments":
            result[table] = fixture.owner.execute(
                """SELECT to_jsonb(x) AS row FROM (
                       SELECT workspace_id, project_id, id, payable_id, delta_vnd,
                              reason, actor_id, adjusted_at
                       FROM payable_adjustments) x ORDER BY to_jsonb(x)""").fetchall()
        else:
            result[table] = fixture.owner.execute(
                f"SELECT to_jsonb(t) AS row FROM {table} t ORDER BY to_jsonb(t)").fetchall()
    return result


def payable_money(fixture, payable_id):
    """Population-era position (all adjustments counted) straight from owner rows."""
    row = fixture.owner.execute(
        """SELECT p.amount_vnd AS recognized_vnd,
                  COALESCE((SELECT sum(a.delta_vnd) FROM payable_adjustments a
                            WHERE a.workspace_id=p.workspace_id AND a.project_id=p.project_id
                              AND a.payable_id=p.id), 0)::bigint AS adjustment_vnd,
                  COALESCE((SELECT sum(x.amount_vnd) FROM payable_allocations x
                            WHERE x.workspace_id=p.workspace_id AND x.project_id=p.project_id
                              AND x.payable_id=p.id), 0)::bigint AS allocated_vnd
           FROM payables p WHERE p.id=%s""", (payable_id,)).fetchone()
    recognized = int(row["recognized_vnd"])
    adjustment = int(row["adjustment_vnd"])
    allocated = int(row["allocated_vnd"])
    return {"recognized_vnd": recognized, "adjustment_vnd": adjustment,
            "allocated_vnd": allocated,
            "remaining_vnd": recognized + adjustment - allocated}


def populated_020(test):
    directory = through_020(test)
    case = budget_fixtures.BudgetCashflowTests()
    test.addCleanup(case.doCleanups)
    with pre_022_runtime_columns():
        # Exact owner filenames/bytes, not a 021 schema with indexes removed.
        with patch("foundation.seed_browser.apply", side_effect=lambda db: apply(db, directory)):
            case.setUp()
        fixture = case.fixture
        owner = fixture.owner
        workspace, project = case.author["workspace"], case.author["project"]
        before = ledger(fixture)
        test.assertEqual(20, len(before))
        test.assertEqual([PAYABLES,BUDGET,SUCCESSION], [r["name"] for r in before[-3:]])
        test.assertEqual([], indexes(fixture))
        # Population-era books (schema through 020). Steps whose tables the
        # 022 migration does not alter run over HTTP as before (certified
        # basis, claim approval, supplier order, budget, evidence, claim
        # drafts). Payable recognition, allocation and the legacy adjustment
        # are inserted with owner SQL in their pre-022 shape: current
        # payables service SQL reads the 022 status column (approved-only
        # balances), which a populated-020 schema cannot have yet, so those
        # three rows simulate books written before 022 existed. OD-4 actors
        # are still distinct: manager recognizes/verifies, the fixture's
        # allocator allocates, manager authored the legacy adjustment.
        setup = case.certified_basis()
        manager = setup["manager"]
        claim_id = case.approved_claim(setup, 30_000_000)
        payable_id = uuid4()
        owner.execute(
            """INSERT INTO payables (workspace_id, project_id, id, claim_id,
               claim_revision, party_type, party_id, amount_vnd, recognized_by)
               VALUES (%s,%s,%s,%s,1,'owner',%s,30000000,%s)""",
            (workspace, project, payable_id, claim_id, setup["party_id"],
             case.manager["account"]))
        allocator_account, allocator = case.extra_manager("allocator", "Người phân bổ")
        supplier_id = case.supplier(manager, "Nhà cung cấp B")
        order = case.issued_order(manager, supplier_id, setup["boq_version"],
                                  setup["item_id"])
        status, line = case.post_budget(
            manager, case.budget_payload(setup["boq_version"], setup["item_id"],
                                         100_000_000))
        test.assertEqual(201, status, line)
        setup.update(claim_id=claim_id, payable={"payable_id": str(payable_id)},
                     supplier_id=supplier_id, order=order, budget_line=line,
                     allocator=allocator, allocator_account=allocator_account)
        start, end = (d.isoformat() for d in case.period_of_fixture(setup))
        evidence = case.evidence(manager, setup["party_id"], 10_000_000, "SYNTHETIC-KEYSET-20", start)
        owner.execute(
            """INSERT INTO payable_allocations (workspace_id, project_id, id,
               evidence_id, payable_id, amount_vnd, actor_id)
               VALUES (%s,%s,%s,%s,%s,10000000,%s)""",
            (workspace, project, uuid4(), evidence["evidence_id"], payable_id,
             allocator_account["account"]))
        owner.execute(
            """INSERT INTO payable_adjustments (workspace_id, project_id, id,
               payable_id, delta_vnd, reason, actor_id)
               VALUES (%s,%s,%s,%s,-5000000,'Legacy 020',%s)""",
            (workspace, project, uuid4(), payable_id, case.manager["account"]))
        for _ in range(53):
            status, draft = case.http(manager, "POST", case.claims_path, dict(
                action="create", key=str(uuid4()), party_type="owner", party_id=setup["party_id"],
                amount_vnd=1, certificates=[dict(certificate_id=setup["certificate_id"],
                                                amount_vnd=1)], note=None))
            test.assertEqual(201, status, draft)
        caller = allocator
        paths = (case.payables_path + "/" + str(payable_id), case.budget_path,
                 case.cashflow_path + "?" + urlencode({"from":start,"to":end}))
        # Budget/cashflow projections are schema-compatible and captured
        # over HTTP; the payable position is captured from owner rows (the
        # HTTP payable read needs the 022 column that does not exist yet).
        # Captured as manager: read bodies carry the caller's account
        # identity, and both callers compare against manager reads.
        projections = [(200, payable_money(fixture, payable_id)),
                       case.http(manager, "GET", case.budget_path),
                       case.http(manager, "GET", case.cashflow_path + "?" + urlencode({"from":start,"to":end}))]
        test.assertEqual([200,200,200], [s for s,_ in projections])
        payable, budget, cashflow = (value for _,value in projections)
        test.assertEqual((30_000_000,-5_000_000,10_000_000,15_000_000), tuple(
            payable[k] for k in ("recognized_vnd","adjustment_vnd","allocated_vnd","remaining_vnd")))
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
        test.assertEqual(1, len(rows["payable_adjustments"]))
        test.assertEqual((1,1,1), tuple(len(rows[k]) for k in (
            "certification_certificates","certification_debits","certification_debit_assignments")))
    # No HTTP allocation exists in the population era, so there is no
    # allocation receipt to replay; callers allocate afresh after upgrade.
    return case, caller, before, rows, paths, projections, None, None


class PayablesKeysetUpgradeTests(unittest.TestCase):
    def test_populated_owner_020_upgrade_preserves_books_and_projections(self):
        case, caller, before, rows, paths, projections, _, _ = populated_020(self)
        fixture = case.fixture
        fixture.migrate()
        after = ledger(fixture)
        self.assertEqual(before, after[:-3])  # Includes original filenames, hashes, timestamps.
        self.assertEqual([PAGINATION, APPROVAL, ALLOWANCE],
                         [row["name"] for row in after[-3:]])
        fixture.configure()
        self.assertEqual([(name,True,True) for name in INDEXES], indexes(fixture))
        self.assertEqual(rows, snapshot(fixture))
        # The legacy adjustment backfills as approved by its original actor.
        legacy_id = rows["payable_adjustments"][0]["row"]["id"]
        legacy = fixture.owner.execute(
            """SELECT status, actor_id, proposed_by, approved_by, adjusted_at, approved_at
               FROM payable_adjustments WHERE id=%s""", (legacy_id,)).fetchone()
        self.assertEqual("approved", legacy["status"])
        self.assertEqual(legacy["actor_id"], legacy["proposed_by"])
        self.assertEqual(legacy["actor_id"], legacy["approved_by"])
        self.assertEqual(legacy["adjusted_at"], legacy["approved_at"])
        # Projections preserved: payable money (owner-captured pre-upgrade)
        # equals the HTTP read after upgrade; budget/cashflow fully equal.
        status, payable = case.http(caller, "GET", paths[0])
        self.assertEqual(200, status, payable)
        self.assertEqual(projections[0][1],
                         {k: payable[k] for k in projections[0][1]})
        manager = case.user(case.manager)
        self.assertEqual([s for s,_ in projections[1:]],
                         [case.http(manager, "GET", url)[0] for url in paths[1:]])
        self.assertEqual([b for _,b in projections[1:]],
                         [case.http(manager, "GET", url)[1] for url in paths[1:]])

        # The upgraded service allocates new evidence as the distinct
        # allocator and replays that receipt exactly.
        evidence = case.evidence(manager, payable["party_id"], 15_000_000,
                                 "SYNTHETIC-KEYSET-22", "2026-12-03")
        allocation = dict(action="allocate", key=str(uuid4()),
                          evidence_id=evidence["evidence_id"],
                          allocations=[dict(payable_id=payable["payable_id"],
                                            amount_vnd=15_000_000)])
        status, receipt = case.http(caller, "POST", case.payables_path, allocation)
        self.assertEqual(201, status, receipt)
        self.assertEqual(0, receipt["allocations"][0]["payable_remaining_vnd"])
        self.assertEqual((201,receipt), case.http(caller, "POST", case.payables_path, allocation))
        rows = snapshot(fixture)
        self.assertEqual((2,1), (len(rows["payable_allocations"]),
                                 len(rows["payable_adjustments"])))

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
