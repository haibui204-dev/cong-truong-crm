"""Prove migration 022 two-step adjustments append to a populated 021 schema.

The predecessor books are built with the exact owner 001-021 files: a
recognized payable, distinct-allocator allocation, and one legacy adjustment
inserted in the pre-022 single-step shape. After migrate(), the legacy row is
a documented approved adjustment (proposed/approved by its original actor),
balances are unchanged, and new adjustments flow propose -> approve with
OD-4 independence. Fresh-install application of 001-022 is covered by
test_postgres_migrations.
"""
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from foundation.migrate import MIGRATIONS, apply
from test_postgres_payables_keyset_upgrade import APPROVAL, PAGINATION, ledger, pre_022_runtime_columns
import test_postgres_budget as budget_fixtures


def through_021(test):
    directory = Path(test.enterContext(TemporaryDirectory(prefix="crm-payables-021-")))
    for path in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
        if int(path.name[:3]) <= 21:
            copy(path, directory)
    return directory


class PayableAdjustmentUpgradeTests(unittest.TestCase):
    def test_populated_021_upgrade_backfills_legacy_adjustment(self):
        directory = through_021(self)
        case = budget_fixtures.BudgetCashflowTests()
        self.addCleanup(case.doCleanups)
        with pre_022_runtime_columns():
            with patch("foundation.seed_browser.apply",
                       side_effect=lambda db: apply(db, directory)):
                case.setUp()
            fixture = case.fixture
            owner = fixture.owner
            before = ledger(fixture)
            self.assertEqual(21, len(before))
            self.assertEqual(PAGINATION, before[-1]["name"])
            setup = case.finance_fixture()
            manager, allocator = setup["manager"], setup["allocator"]
            payable_id = setup["payable"]["payable_id"]
            evidence = case.evidence(manager, setup["party_id"], 10_000_000,
                                     "SYNTHETIC-022-LEGACY", "2026-12-03")
            status, allocation = case.http(allocator, "POST", case.payables_path, dict(
                action="allocate", key=str(uuid4()),
                evidence_id=evidence["evidence_id"],
                allocations=[dict(payable_id=payable_id, amount_vnd=10_000_000)]))
            self.assertEqual(201, status, allocation)
            # One adjustment in the exact pre-022 single-step shape.
            legacy = owner.execute(
                """INSERT INTO payable_adjustments
                   (workspace_id, project_id, id, payable_id, delta_vnd, reason, actor_id)
                   VALUES (%s,%s,%s,%s,-5000000,'Legacy một bước',%s)
                   RETURNING id, adjusted_at""",
                (case.author["workspace"], case.author["project"], uuid4(),
                 payable_id, case.manager["account"])).fetchone()
            status, detail = case.http(manager, "GET", case.payables_path + "/" + payable_id)
            self.assertEqual(200, status, detail)
            self.assertEqual((-5_000_000, 15_000_000),
                             (detail["adjustment_vnd"], detail["remaining_vnd"]))

        fixture.migrate()
        after = ledger(fixture)
        self.assertEqual(before, after[:-1])
        self.assertEqual(APPROVAL, after[-1]["name"])
        fixture.configure()

        row = owner.execute(
            """SELECT status, actor_id, proposed_by, approved_by, adjusted_at, approved_at
               FROM payable_adjustments WHERE id=%s""", (legacy["id"],)).fetchone()
        self.assertEqual("approved", row["status"])
        self.assertEqual(row["actor_id"], row["proposed_by"])
        self.assertEqual(row["actor_id"], row["approved_by"])
        self.assertEqual(row["adjusted_at"], row["approved_at"])

        status, detail = case.http(manager, "GET", case.payables_path + "/" + payable_id)
        self.assertEqual(200, status, detail)
        self.assertEqual((-5_000_000, 15_000_000),
                         (detail["adjustment_vnd"], detail["remaining_vnd"]))
        self.assertEqual([("approved", str(case.manager["account"]))],
                         [(item["status"], item["approved_by"])
                          for item in detail["adjustments"]])

        # New flow on the upgraded schema: propose moves nothing; recognizer
        # and proposer are both forbidden approvers; a third manager lands it.
        approver_account, approver = case.extra_manager("approver", "Người phê duyệt")
        status, proposed = case.http(allocator, "POST", case.payables_path, dict(
            action="propose_adjustment", key=str(uuid4()), payable_id=payable_id,
            delta_vnd=-5_000_000, reason="Sau nâng cấp 022"))
        self.assertEqual(201, status, proposed)
        self.assertEqual("pending", proposed["status"])
        for caller in (manager, allocator):
            self.assertEqual(403, case.http(caller, "POST", case.payables_path, dict(
                action="approve_adjustment", key=str(uuid4()),
                adjustment_id=proposed["adjustment_id"]))[0])
        status, approved = case.http(approver, "POST", case.payables_path, dict(
            action="approve_adjustment", key=str(uuid4()),
            adjustment_id=proposed["adjustment_id"]))
        self.assertEqual(201, status, approved)
        self.assertEqual(10_000_000, approved["remaining_vnd"])
        self.assertEqual(str(approver_account["account"]), approved["approved_by"])

        fixture.migrate()
        self.assertEqual(after, ledger(fixture))


if __name__ == "__main__":
    unittest.main()
