"""Prove migration 023 two-step allowances append to a populated 022 schema.

The predecessor books are built with the exact owner 001-022 files: a BoQ
baseline published over HTTP and one legacy allowance inserted in the
pre-023 single-step shape. After migrate(), the legacy version is a
documented approved allowance (proposed/approved by its original actor),
its effective limit is unchanged, and new allowances flow
propose (member or manager) -> approve (different manager) with OD-6
independence. Fresh-install application of 001-023 is covered by
test_postgres_migrations.
"""
from contextlib import contextmanager
from pathlib import Path
from shutil import copy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from foundation import runtime_roles
from foundation.migrate import MIGRATIONS, apply
from psycopg import errors
from test_postgres_supply import SupplyTests, boq_line


ALLOWANCE = "023_allowance_approval.sql"
PRE_023_COLUMNS = ("workspace_id", "project_id", "allowance_id", "version",
                   "supersedes_version", "boq_version", "boq_item_id", "unit",
                   "limit_quantity", "reason", "actor_id", "created_at")
PRE_023_INSERT = PRE_023_COLUMNS[:-1]


@contextmanager
def pre_023_runtime_columns():
    """Let runtime validation/grants describe a pre-023 schema during population.

    The current runtime contract expects the 023 allowance columns; a schema
    populated through 022 has none of them yet. Population code runs against
    that older shape, then the real migrate() applies 023 and
    fixture.configure() re-grants under the current contract.
    """
    saved = (runtime_roles.EXPECTED_COLUMNS["supply_allowance_versions"],
             runtime_roles.INSERT_COLUMNS.get("supply_allowance_versions"),
             runtime_roles.UPDATE_COLUMNS.get("supply_allowance_versions"))
    runtime_roles.EXPECTED_COLUMNS["supply_allowance_versions"] = PRE_023_COLUMNS
    runtime_roles.INSERT_COLUMNS["supply_allowance_versions"] = PRE_023_INSERT
    runtime_roles.UPDATE_COLUMNS.pop("supply_allowance_versions", None)
    try:
        yield
    finally:
        (runtime_roles.EXPECTED_COLUMNS["supply_allowance_versions"],
         runtime_roles.INSERT_COLUMNS["supply_allowance_versions"],
         runtime_roles.UPDATE_COLUMNS["supply_allowance_versions"]) = saved


def through_022(test):
    directory = Path(test.enterContext(TemporaryDirectory(prefix="crm-allowance-022-")))
    for path in MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql"):
        if int(path.name[:3]) <= 22:
            copy(path, directory)
    return directory


class SupplyAllowanceUpgradeTests(unittest.TestCase):
    def test_populated_022_upgrade_backfills_legacy_allowance(self):
        directory = through_022(self)
        case = SupplyTests()
        self.addCleanup(case.doCleanups)
        with pre_023_runtime_columns():
            with patch("foundation.seed_browser.apply",
                       side_effect=lambda db: apply(db, directory)):
                case.setUp()
            fixture = case.fixture
            owner = case.db
            workspace, project = case.author["workspace"], case.author["project"]
            manager = case.user(case.manager)
            member = case.user(case.author)
            version, items = case.publish_boq(manager, boq_line("MONG"))
            allowance_id = uuid4()
            # One allowance in the exact pre-023 single-step shape.
            with owner.transaction():
                owner.execute(
                    """INSERT INTO supply_allowances
                       (workspace_id, project_id, id, created_by)
                       VALUES (%s,%s,%s,%s)""",
                    (workspace, project, allowance_id, case.manager["account"]))
                owner.execute(
                    """INSERT INTO supply_allowance_versions
                       (workspace_id, project_id, allowance_id, version, boq_version,
                        boq_item_id, unit, limit_quantity, actor_id)
                       VALUES (%s,%s,%s,1,%s,%s,'m3',5.000,%s)""",
                    (workspace, project, allowance_id, version,
                     items["MONG"]["id"], case.manager["account"]))
            # The current HTTP read needs the 023 status column, so the
            # population-era effective limit is captured from owner rows
            # (as in the 022 upgrade test's payable-money capture).
            self.assertEqual("5.000", owner.execute(
                "SELECT limit_quantity::text AS limit_quantity "
                "FROM supply_allowance_versions WHERE allowance_id=%s",
                (allowance_id,)).fetchone()["limit_quantity"])
            ledger_before = owner.execute(
                "SELECT name,sha256,applied_at FROM schema_migrations ORDER BY name"
            ).fetchall()
            self.assertEqual(22, len(ledger_before))
            self.assertEqual("022_payable_adjustment_approval.sql",
                             ledger_before[-1]["name"])

        fixture.migrate()
        after = owner.execute(
            "SELECT name,sha256,applied_at FROM schema_migrations ORDER BY name"
        ).fetchall()
        self.assertEqual(ledger_before, after[:-1])
        self.assertEqual(ALLOWANCE, after[-1]["name"])
        fixture.configure()

        row = owner.execute(
            """SELECT status, actor_id, proposed_by, approved_by, created_at, approved_at,
                      limit_quantity::text AS limit_quantity
               FROM supply_allowance_versions WHERE allowance_id=%s""",
            (allowance_id,)).fetchone()
        self.assertEqual("approved", row["status"])
        self.assertEqual(row["actor_id"], row["proposed_by"])
        self.assertEqual(row["actor_id"], row["approved_by"])
        self.assertEqual(row["created_at"], row["approved_at"])
        self.assertEqual("5.000", row["limit_quantity"])

        got = case.allowance_by_item(member, items["MONG"]["id"])
        self.assertEqual(("approved", 1, None, "5.000"),
                         (got["approval_status"], got["effective_version"],
                          got["pending_version"], got["effective_limit_quantity"]))

        # New flow: a member proposes a revision; it stays non-effective
        # until a manager other than the proposer approves it.
        status, proposed = case.revise_allowance(
            member, str(allowance_id), expected_version=1, limit="8.000",
            reason="Sau nâng cấp 023")
        self.assertEqual(201, status, proposed)
        self.assertEqual(("pending", 2), (proposed["status"], proposed["version"]))
        got = case.allowance_by_item(member, items["MONG"]["id"])
        self.assertEqual((1, 2, "5.000"),
                         (got["effective_version"], got["pending_version"],
                          got["effective_limit_quantity"]))
        self.assertEqual(403, case.approve_allowance(member, str(allowance_id), 2)[0])
        status, approved = case.approve_allowance(manager, str(allowance_id), 2)
        self.assertEqual(201, status, approved)
        self.assertEqual("8.000", case.allowance_by_item(
            member, items["MONG"]["id"])["effective_limit_quantity"])

        # A manager proposal likewise needs a different manager approver,
        # and the 023 trigger refuses a direct-SQL self-approval.
        status, proposed3 = case.revise_allowance(
            manager, str(allowance_id), expected_version=2, limit="9.000",
            reason="Đề xuất của quản lý")
        self.assertEqual(201, status, proposed3)
        self.assertEqual(403, case.approve_allowance(manager, str(allowance_id), 3)[0])
        with self.assertRaises(errors.CheckViolation):
            with owner.transaction():
                owner.execute(
                    """UPDATE supply_allowance_versions
                       SET status='approved', approved_by=%s, approved_at=clock_timestamp()
                       WHERE allowance_id=%s AND version=3""",
                    (case.manager["account"], allowance_id))
        approver, _ = case.independent_manager("manager-approver")
        status, approved3 = case.approve_allowance(approver, str(allowance_id), 3)
        self.assertEqual(201, status, approved3)
        self.assertEqual("9.000", case.allowance_by_item(
            member, items["MONG"]["id"])["effective_limit_quantity"])

        fixture.migrate()
        self.assertEqual(after, owner.execute(
            "SELECT name,sha256,applied_at FROM schema_migrations ORDER BY name"
        ).fetchall())


if __name__ == "__main__":
    unittest.main()
