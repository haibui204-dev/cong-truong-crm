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
from test_postgres_payables_keyset_upgrade import (
    ALLOWANCE, APPROVAL, PAGINATION, ledger, payable_money, pre_022_runtime_columns)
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
            # Population-era books (schema through 021): certified basis and
            # claim approval run over HTTP (tables 022 does not alter);
            # recognition, allocation and the legacy adjustment are owner-SQL
            # inserts in their pre-022 shape because current payables service
            # SQL reads the 022 status column. Actors stay distinct:
            # manager recognizes/verifies, allocator allocates.
            setup = case.certified_basis()
            manager = setup["manager"]
            claim_id = case.approved_claim(setup, 30_000_000)
            workspace, project = case.author["workspace"], case.author["project"]
            payable_id = uuid4()
            owner.execute(
                """INSERT INTO payables (workspace_id, project_id, id, claim_id,
                   claim_revision, party_type, party_id, amount_vnd, recognized_by)
                   VALUES (%s,%s,%s,%s,1,'owner',%s,30000000,%s)""",
                (workspace, project, payable_id, claim_id, setup["party_id"],
                 case.manager["account"]))
            allocator_account, allocator = case.extra_manager(
                "allocator", "Người phân bổ")
            evidence = case.evidence(manager, setup["party_id"], 10_000_000,
                                     "SYNTHETIC-022-LEGACY", "2026-12-03")
            owner.execute(
                """INSERT INTO payable_allocations (workspace_id, project_id, id,
                   evidence_id, payable_id, amount_vnd, actor_id)
                   VALUES (%s,%s,%s,%s,%s,10000000,%s)""",
                (workspace, project, uuid4(), evidence["evidence_id"], payable_id,
                 allocator_account["account"]))
            # One adjustment in the exact pre-022 single-step shape.
            legacy = owner.execute(
                """INSERT INTO payable_adjustments
                   (workspace_id, project_id, id, payable_id, delta_vnd, reason, actor_id)
                   VALUES (%s,%s,%s,%s,-5000000,'Legacy một bước',%s)
                   RETURNING id, adjusted_at""",
                (workspace, project, uuid4(),
                 payable_id, case.manager["account"])).fetchone()
            money = payable_money(fixture, payable_id)
            self.assertEqual((-5_000_000, 15_000_000),
                             (money["adjustment_vnd"], money["remaining_vnd"]))

        fixture.migrate()
        after = ledger(fixture)
        self.assertEqual(before, after[:-2])
        self.assertEqual([APPROVAL, ALLOWANCE], [row["name"] for row in after[-2:]])
        fixture.configure()

        row = owner.execute(
            """SELECT status, actor_id, proposed_by, approved_by, adjusted_at, approved_at
               FROM payable_adjustments WHERE id=%s""", (legacy["id"],)).fetchone()
        self.assertEqual("approved", row["status"])
        self.assertEqual(row["actor_id"], row["proposed_by"])
        self.assertEqual(row["actor_id"], row["approved_by"])
        self.assertEqual(row["adjusted_at"], row["approved_at"])

        status, detail = case.http(manager, "GET", case.payables_path + "/" + str(payable_id))
        self.assertEqual(200, status, detail)
        self.assertEqual((-5_000_000, 15_000_000),
                         (detail["adjustment_vnd"], detail["remaining_vnd"]))
        self.assertEqual([("approved", str(case.manager["account"]))],
                         [(item["status"], item["approved_by"])
                          for item in detail["adjustments"]])

        self.assertIs(True, detail["adjustments"][0]["legacy_single_step"])

        # New flow on the upgraded schema: propose moves nothing; recognizer
        # and proposer are both forbidden approvers; a third manager lands it.
        approver_account, approver = case.extra_manager("approver", "Người phê duyệt")
        status, proposed = case.http(allocator, "POST", case.payables_path, dict(
            action="propose_adjustment", key=str(uuid4()), payable_id=str(payable_id),
            delta_vnd=-5_000_000, reason="Sau nâng cấp 022"))
        self.assertEqual(201, status, proposed)
        self.assertEqual("pending", proposed["status"])
        self.assertNotIn("legacy_single_step", proposed)

        def assert_mixed_detail(expected_status, remaining):
            status, detail = case.http(manager, "GET", case.payables_path + "/" + str(payable_id))
            self.assertEqual(200, status, detail)
            self.assertEqual(remaining, detail["remaining_vnd"])
            items = {item["adjustment_id"]: item for item in detail["adjustments"]}
            self.assertEqual({str(legacy["id"]), proposed["adjustment_id"]}, set(items))
            self.assertIs(True, items[str(legacy["id"])]["legacy_single_step"])
            current = items[proposed["adjustment_id"]]
            self.assertEqual(expected_status, current["status"])
            self.assertNotIn("legacy_single_step", current)

        assert_mixed_detail("pending", 15_000_000)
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
        self.assertNotIn("legacy_single_step", approved)
        assert_mixed_detail("approved", 10_000_000)

        fixture.migrate()
        self.assertEqual(after, ledger(fixture))


if __name__ == "__main__":
    unittest.main()
