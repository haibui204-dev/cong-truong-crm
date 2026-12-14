"""Rows 22-23: budget/actual cost and cash-flow fixtures.

Every scenario runs against real PostgreSQL through the HTTP API with the
service's own runtime connections. The executed card fixture is:

* budget 100,000,000 on work item MONG; recognized cost 30,000,000 plus
  issued purchase-order commitments 25,000,000 reported separately ->
  variance vs recognized +70,000,000, exposure variance +45,000,000,
  explained by exactly those two source components;
* a replacement budget keeps revision 1 readable with its approval actor/time
  while the current revision is unambiguous and actuals stay bound to source
  rows;
* cash-flow period P1: the client counterparty has expected 30,000,000 and
  recorded 10,000,000 -> net position -20,000,000; the supplier reconciles
  independently at expected 25,000,000; period/counterparty totals equal the
  sums of their own rows;
* an empty period returns zero totals and a foreign project sees 404.
"""
from datetime import datetime, timedelta
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from urllib.request import urlopen
from uuid import uuid4

from psycopg import errors

from foundation import budget as budget_module
from foundation import cashflow as cashflow_module
from foundation.browser_app import password_verifier
from foundation.material_requests import MaterialError, Scope
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture


BASE = Path(__file__).resolve().parent.parent / "foundation" / "static"


def boq_line(code="MONG", *, unit="m3", quantity="10.125"):
    return dict(code=code, parent_code="", name="Hạng mục " + code, unit=unit,
                quantity=quantity, rate_vnd="1000")


def schedule_item(title="Đổ bê tông móng", *, kind="task", boq_id=None,
                  start="2026-12-01", finish="2026-12-31"):
    return dict(id=str(uuid4()), title=title, kind=kind, boq_item_id=boq_id,
                predecessor_ids=[], start_on=start, finish_on=finish)


class BudgetCashflowTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.quantities_path = self.project_path + "/quantities"
        self.certifications_path = self.project_path + "/certifications"
        self.claims_path = self.project_path + "/claims"
        self.advances_path = self.project_path + "/advances"
        self.payables_path = self.project_path + "/payables"
        self.orders_path = self.project_path + "/purchase-orders"
        self.counterparties_path = self.project_path + "/counterparties"
        self.budget_path = self.project_path + "/budget"
        self.cashflow_path = self.project_path + "/cashflow"

    # --- fixture helpers (rows 9/11/12/18/19-20/21 patterns) -------------
    def publish_boq(self, manager, *rows, base_version=0):
        status, receipt = self.http(manager, "POST", self.project_path + "/boq", dict(
            key=str(uuid4()), base_version=base_version, rows=list(rows)))
        self.assertEqual(201, status, receipt)
        status, detail = self.http(manager, "GET",
                                   f"{self.project_path}/boq/{receipt['version']}")
        self.assertEqual(200, status, detail)
        return receipt["version"], {row["code"]: row["id"] for row in detail["items"]}

    def publish_schedule(self, manager, version, *items):
        status, receipt = self.http(manager, "POST", self.project_path + "/schedule", dict(
            key=str(uuid4()), base_revision=0, boq_version=version, items=list(items)))
        self.assertEqual(201, status, receipt)
        return receipt

    def setup_work(self, *lines):
        manager = self.user(self.manager)
        version, ids = self.publish_boq(manager, *(lines or (boq_line(),)))
        task = schedule_item(boq_id=ids["MONG"])
        self.publish_schedule(manager, version, task)
        return manager, task["id"], version, ids

    def diary_day(self, member, item_id, day):
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="save", key=str(uuid4()), diary_date=day, base_revision=0, version=0,
            schedule_item_id=item_id, crew="Tổ móng A",
            work_done="Đổ bê tông móng trục A", weather="sunny", temperature_c=28,
            conditions_note=None, labor=[], materials=[]))
        self.assertEqual(201, status, receipt)
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="submit", key=str(uuid4()), diary_date=day, revision=1, version=1))
        self.assertEqual(200, status, receipt)
        return receipt["version"]

    def approved_day(self, member, manager, item_id, day, revision=1, version=1):
        self.assertEqual(revision, 1)
        if version == 1:
            version = self.diary_day(member, item_id, day)
        status, receipt = self.http(manager, "POST", self.project_path + "/diary", dict(
            action="approve", key=str(uuid4()), diary_date=day, revision=revision,
            version=version, note="Đã đối chiếu hiện trường"))
        self.assertEqual(200, status, receipt)
        return receipt

    def record_payload(self, day, revision, quantity, unit="m3"):
        return dict(action="record", key=str(uuid4()), diary_date=day,
                    diary_revision=revision, quantity=quantity, unit=unit,
                    crew="Tổ móng A", location="Trục A",
                    evidence=["ảnh hiện trường"])

    def released_measurement(self, quantity="32.000", day="2026-12-02"):
        manager, item_id, boq_version, ids = self.setup_work()
        member = self.user(self.author)
        self.approved_day(member, manager, item_id, day)
        status, draft = self.http(member, "POST", self.quantities_path,
                                  self.record_payload(day, 1, quantity))
        self.assertEqual(201, status, draft)
        status, released = self.http(
            manager, "POST", self.quantities_path,
            dict(action="release", key=str(uuid4()),
                 measurement_id=draft["measurement_id"], expected_version=1,
                 diary_revision=1, diary_approval_version=3, note=None))
        self.assertEqual(201, status, released)
        return (manager, member, draft["measurement_id"], boq_version,
                str(ids["MONG"]), ids)

    def counterparty(self, manager, role, name, *, code, kind, boq_version, item_id,
                     quantity="32.000", unit="m3", rate="1000000"):
        status, party = self.http(manager, "POST", self.counterparties_path, dict(
            action="counterparty", key=str(uuid4()), role=role, name=name,
            tax_code=None, contacts=[]))
        self.assertEqual(201, status, party)
        status, agreement = self.http(manager, "POST", self.project_path + "/agreements",
                                      dict(action="agreement", key=str(uuid4()),
                                           counterparty_id=party["counterparty_id"],
                                           kind=kind, code=code, title="Hợp đồng " + code,
                                           lines=[dict(boq_version=boq_version,
                                                       boq_item_id=item_id,
                                                       quantity=quantity, unit=unit,
                                                       rate_vnd=rate)]))
        self.assertEqual(201, status, agreement)
        return (party["counterparty_id"], agreement["agreement_id"],
                agreement["lines"][0]["line_id"])

    def qs_callers(self):
        """Distinct allocator/certifier managers (OD-5: releaser != allocator != certifier)."""
        callers = []
        for login in ("manager-allocator", "manager-certifier"):
            account, password, salt = uuid4(), token_urlsafe(18), token_bytes(16)
            login = f"{login}-{uuid4().hex[:8]}"
            with self.fixture.owner.transaction():
                self.fixture.owner.execute("INSERT INTO accounts VALUES (%s)", (account,))
                self.fixture.owner.execute(
                    "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                    (self.author["workspace"], self.author["project"], account))
                self.fixture.owner.execute(
                    """INSERT INTO sandbox_credentials
                       (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
                    (account, login, "Quản lý QS", salt, password_verifier(password, salt)))
            callers.append(self.user(
                {"workspace": self.author["workspace"], "project": self.author["project"],
                 "account": account, "login": login, "password": password}))
        return callers

    def certified_basis(self, quantity="32.000", certified="30.000"):
        manager, member, measurement, boq_version, item_id, ids = \
            self.released_measurement(quantity)
        party_id, agreement_id, line_id = self.counterparty(
            manager, "client", "Chủ đầu tư A", code="C1", kind="owner",
            boq_version=boq_version, item_id=item_id)
        allocator, certifier = self.qs_callers()
        status, allocation = self.http(
            allocator, "POST", self.certifications_path, dict(
                action="allocate", key=str(uuid4()), measurement_id=measurement,
                party_type="owner", party_id=party_id, agreement_id=agreement_id,
                line_id=line_id, quantity=quantity, note=None))
        self.assertEqual(201, status, allocation)
        status, certificate = self.http(
            certifier, "POST", self.certifications_path, dict(
                action="certify", key=str(uuid4()),
                allocation_id=allocation["allocation_id"], allocation_version=1,
                quantity=certified, evidence=["biên bản nghiệm thu"], note=None))
        self.assertEqual(201, status, certificate)
        return {"manager": manager, "member": member, "party_id": party_id,
                "agreement_id": agreement_id, "line_id": line_id,
                "certificate_id": certificate["certificate_id"],
                "boq_version": boq_version, "item_id": item_id, "boq_ids": ids}

    def approved_claim(self, setup, amount=30_000_000, *, decided_at=None,
                       certificate_id=None, party_type="owner", party_id=None):
        status, draft = self.http(
            setup["manager"], "POST", self.claims_path,
            dict(action="create", key=str(uuid4()), party_type=party_type,
                 party_id=party_id or setup["party_id"], amount_vnd=amount,
                 certificates=[dict(certificate_id=certificate_id
                                    or setup["certificate_id"],
                                    amount_vnd=amount)], note=None))
        self.assertEqual(201, status, draft)
        claim_id = draft["claim_id"]
        status, submitted = self.http(setup["manager"], "POST", self.claims_path, dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(201, status, submitted)
        approve = dict(action="approve", key=str(uuid4()), claim_id=claim_id,
                       revision=1, note="Đã duyệt")
        # OD-3: approval must come from a manager independent of the
        # creator/submitter above.
        reviewer, _ = self.independent_manager()
        with self.fixture.fixed_audit_default("claim_decisions", "decided_at", decided_at):
            status, approved = self.http(reviewer, "POST", self.claims_path, approve)
        self.assertEqual(201, status, approved)
        return claim_id

    def recognize(self, manager, claim_id, *, recognized_at=None):
        payload = dict(action="recognize", key=str(uuid4()), claim_id=claim_id, revision=1)
        with self.fixture.fixed_audit_default("payables", "recognized_at", recognized_at):
            status, payable = self.http(manager, "POST", self.payables_path, payload)
        self.assertEqual(201, status, payable)
        return payable

    def evidence(self, manager, party_id, amount, reference, paid_on, *, verified_at=None):
        # Historical payment fixtures must remain deterministic after the
        # reporting knowledge cutoff is enforced. Only the disposable owner
        # pins the server default; no client can supply an audit timestamp.
        instant = verified_at or paid_on + "T12:00:00+07:00"
        with self.fixture.fixed_audit_default("payment_evidence", "verified_at", instant):
            status, row = self.http(manager, "POST", self.payables_path, dict(
                action="evidence", key=str(uuid4()), counterparty_id=party_id,
                amount_vnd=amount, paid_on=paid_on, reference=reference, note=None))
        self.assertEqual(201, status, row)
        return row

    def supplier(self, manager, name):
        status, party = self.http(manager, "POST", self.counterparties_path, dict(
            action="counterparty", key=str(uuid4()), role="supplier", name=name,
            tax_code=None, contacts=[]))
        self.assertEqual(201, status, party)
        return party["counterparty_id"]

    def issued_order(self, manager, supplier_id, boq_version, item_id, *,
                     quantity="25.000", price="1000000"):
        status, order = self.http(manager, "POST", self.orders_path, dict(
            action="purchase_order", key=str(uuid4()), supplier_id=supplier_id,
            code="PO-" + uuid4().hex[:8].upper(),
            lines=[dict(boq_version=boq_version, boq_item_id=item_id, unit="m3",
                        ordered_quantity=quantity, unit_price_vnd=price)]))
        self.assertEqual(201, status, order)
        # OD-6 (flagged out-of-lane fixture edit): issuer != creator, so the
        # shared fixture issues through a distinct manager account. Callers
        # that receive goods here (creator = manager) stay receiver-legal.
        issuer, _ = self.independent_manager("manager-issuer")
        status, issued = self.http(issuer, "POST", self.orders_path, dict(
            action="issue", key=str(uuid4()),
            purchase_order_id=order["purchase_order_id"], expected_version=1))
        self.assertEqual(201, status, issued)
        return issued

    def budget_payload(self, version, item_id, amount, *, key=None):
        return dict(action="budget", key=key or str(uuid4()), boq_version=version,
                    work_item_id=item_id, amount_vnd=amount)

    def post_budget(self, caller, payload):
        return self.http(caller, "POST", self.budget_path, payload)

    def read_budget(self, caller):
        status, result = self.http(caller, "GET", self.budget_path)
        self.assertEqual(200, status, result)
        return result

    def read_cashflow(self, caller, date_from, date_to, *, verified_through=None):
        suffix = "" if verified_through is None else f"&verified_through={verified_through}"
        status, result = self.http(
            caller, "GET",
            f"{self.cashflow_path}?from={date_from}&to={date_to}{suffix}")
        self.assertEqual(200, status, result)
        return result

    def business_date(self, table, column, where, params):
        return self.fixture.owner.execute(
            f"SELECT ({column} AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS day "
            f"FROM {table} WHERE {where} ORDER BY {column} DESC LIMIT 1",
            params).fetchone()["day"]

    def count(self, table):
        return self.fixture.owner.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]

    def extra_manager(self, login, display_name):
        """A second eligible manager account (OD-4 distinct-actor fixtures)."""
        account, password, salt = uuid4(), token_urlsafe(18), token_bytes(16)
        login = f"{login}-{uuid4().hex[:8]}"
        with self.fixture.owner.transaction():
            self.fixture.owner.execute("INSERT INTO accounts VALUES (%s)", (account,))
            self.fixture.owner.execute(
                "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                (self.author["workspace"], self.author["project"], account))
            self.fixture.owner.execute(
                """INSERT INTO sandbox_credentials
                   (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
                (account, login, display_name, salt, password_verifier(password, salt)))
        account_row = {"workspace": self.author["workspace"],
                       "project": self.author["project"], "account": account,
                       "login": login, "password": password}
        return account_row, self.user(account_row)

    def finance_fixture(self):
        """100,000,000 budget; 30,000,000 recognized + 25,000,000 committed."""
        setup = self.certified_basis()
        manager = setup["manager"]
        claim_id = self.approved_claim(setup, 30_000_000)
        payable = self.recognize(manager, claim_id)
        # OD-4: allocations of this payable's evidence need an allocator who
        # is neither its recognizer (manager) nor its verifier, so the shared
        # fixture carries a distinct allocator account/client for callers
        # (recovery/keyset) that allocate.
        allocator_account, allocator = self.extra_manager(
            "allocator", "Người phân bổ")
        setup.update(allocator=allocator, allocator_account=allocator_account)
        supplier_id = self.supplier(manager, "Nhà cung cấp B")
        order = self.issued_order(manager, supplier_id, setup["boq_version"],
                                  setup["item_id"])
        status, line = self.post_budget(
            manager, self.budget_payload(setup["boq_version"], setup["item_id"],
                                         100_000_000))
        self.assertEqual(201, status, line)
        setup.update(claim_id=claim_id, payable=payable, supplier_id=supplier_id,
                     order=order, budget_line=line)
        return setup

    def period_of_fixture(self, setup):
        owner = self.fixture.owner
        approved = self.business_date(
            "claim_decisions", "decided_at",
            "workspace_id=%s AND project_id=%s AND claim_id=%s AND revision=1 "
            "AND action='approve'",
            (self.author["workspace"], self.author["project"], setup["claim_id"]))
        issued = self.business_date(
            "purchase_orders", "issued_at",
            "workspace_id=%s AND project_id=%s AND id=%s",
            (self.author["workspace"], self.author["project"],
             setup["order"]["purchase_order_id"]))
        return min(approved, issued), max(approved, issued)

    # --- card fixture: budget, actual cost, variance ---------------------
    def test_budget_actual_cost_variance_and_source_breakdown(self):
        setup = self.finance_fixture()
        manager = setup["manager"]

        result = self.read_budget(manager)
        self.assertEqual(1, len(result["lines"]), result)
        line = result["lines"][0]
        self.assertEqual(str(setup["item_id"]), line["work_item_id"])
        self.assertEqual(100_000_000, line["budget_vnd"])
        self.assertEqual(30_000_000, line["recognized_payables_vnd"])
        self.assertEqual(25_000_000, line["committed_purchase_orders_vnd"])
        # Recognized cost and commitments are separate measures (A3):
        # commitments never inflate actual cost.
        self.assertEqual(30_000_000, line["recognized_cost_vnd"])
        self.assertEqual(25_000_000, line["commitments_vnd"])
        self.assertEqual(55_000_000, line["exposure_vnd"])
        self.assertEqual(30_000_000, line["actual_vnd"])  # deprecated alias
        self.assertEqual(70_000_000, line["variance_vnd"])
        self.assertEqual(45_000_000, line["exposure_variance_vnd"])
        # The breakdown has exactly two distinct components summing to exposure.
        self.assertEqual(1, len(line["sources"]["recognized_payables"]))
        self.assertEqual(1, len(line["sources"]["committed_purchase_orders"]))
        payables = line["sources"]["recognized_payables"]
        orders = line["sources"]["committed_purchase_orders"]
        self.assertEqual(setup["payable"]["payable_id"], payables[0]["payable_id"])
        self.assertEqual(setup["claim_id"], payables[0]["claim_id"])
        self.assertEqual(30_000_000, payables[0]["amount_vnd"])
        self.assertEqual(setup["order"]["purchase_order_id"],
                         orders[0]["purchase_order_id"])
        self.assertEqual(25_000_000, orders[0]["amount_vnd"])
        self.assertEqual(line["recognized_cost_vnd"],
                         sum(row["amount_vnd"] for row in payables))
        self.assertEqual(line["commitments_vnd"],
                         sum(row["amount_vnd"] for row in orders))
        self.assertEqual(line["exposure_vnd"],
                         line["recognized_cost_vnd"] + line["commitments_vnd"])
        self.assertEqual(line["budget_vnd"] - line["recognized_cost_vnd"],
                         line["variance_vnd"])
        self.assertEqual(line["budget_vnd"] - line["exposure_vnd"],
                         line["exposure_variance_vnd"])
        self.assertEqual({"budget_vnd": 100_000_000,
                          "recognized_payables_vnd": 30_000_000,
                          "committed_purchase_orders_vnd": 25_000_000,
                          "recognized_cost_vnd": 30_000_000,
                          "commitments_vnd": 25_000_000,
                          "exposure_vnd": 55_000_000,
                          "actual_vnd": 30_000_000,
                          "variance_vnd": 70_000_000,
                          "exposure_variance_vnd": 45_000_000}, result["totals"])

        # Re-running the report is stable: no derived row is stored or mutated.
        self.assertEqual(result, self.read_budget(manager))

    # --- card fixture: approved revision history -------------------------
    def test_budget_revision_keeps_prior_version_and_actuals(self):
        setup = self.finance_fixture()
        manager = setup["manager"]
        line_id = setup["budget_line"]["budget_line_id"]

        revise = dict(action="revise", key=str(uuid4()), budget_line_id=line_id,
                      expected_version=1, amount_vnd=120_000_000,
                      reason="Bổ sung khối lượng móng")
        status, revision = self.post_budget(manager, revise)
        self.assertEqual(201, status, revision)
        self.assertEqual(("revise_budget", 2, 1, 120_000_000),
                         (revision["action"], revision["version"],
                          revision["supersedes_version"], revision["amount_vnd"]))
        status, replay = self.post_budget(manager, revise)
        self.assertEqual(201, status, replay)
        self.assertEqual(revision, replay)

        result = self.read_budget(manager)
        line = result["lines"][0]
        self.assertEqual(120_000_000, line["budget_vnd"])
        self.assertEqual(2, line["current_version"]["version"])
        self.assertEqual(120_000_000, line["current_version"]["amount_vnd"])
        self.assertEqual("Bổ sung khối lượng móng", line["current_version"]["reason"])
        self.assertEqual(str(self.manager["account"]),
                         line["current_version"]["approved_by"])
        history = line["history"]
        self.assertEqual([1, 2], [row["version"] for row in history])
        # Revision 1 stays readable with its own amount and approval snapshot.
        self.assertEqual(100_000_000, history[0]["amount_vnd"])
        self.assertIsNone(history[0]["reason"])
        self.assertEqual(str(self.manager["account"]), history[0]["approved_by"])
        self.assertTrue(history[0]["approved_at"])
        # Actuals keep rolling up from the same source rows, not from budgets.
        self.assertEqual(30_000_000, line["actual_vnd"])
        self.assertEqual(30_000_000, line["recognized_cost_vnd"])
        self.assertEqual(55_000_000, line["exposure_vnd"])
        self.assertEqual(90_000_000, line["variance_vnd"])
        self.assertEqual(65_000_000, line["exposure_variance_vnd"])
        self.assertEqual(setup["payable"]["payable_id"],
                         line["sources"]["recognized_payables"][0]["payable_id"])
        self.assertEqual(setup["order"]["purchase_order_id"],
                         line["sources"]["committed_purchase_orders"][0]["purchase_order_id"])
        # A stale expected version cannot silently replace the newer revision.
        status, error = self.post_budget(manager, dict(
            action="revise", key=str(uuid4()), budget_line_id=line_id,
            expected_version=1, amount_vnd=130_000_000, reason="Ghi đè cũ"))
        self.assertEqual(409, status, error)
        self.assertEqual(2, self.count("budget_line_versions"))

    # --- card fixture: cash flow P1 --------------------------------------
    def test_cashflow_period_reconciles_to_source_rows(self):
        setup = self.finance_fixture()
        manager = setup["manager"]
        start, end = self.period_of_fixture(setup)
        self.evidence(manager, setup["party_id"], 10_000_000, "UNC-2026-001",
                      start.isoformat())

        result = self.read_cashflow(manager, start.isoformat(), end.isoformat())
        self.assertEqual({"from": start.isoformat(), "to": end.isoformat()},
                         result["period"])
        # Expected rows: one approved claim and one issued purchase order.
        expected = result["expected_rows"]
        self.assertEqual(2, len(expected), expected)
        claim_row = next(row for row in expected if row["kind"] == "claim")
        order_row = next(row for row in expected if row["kind"] == "purchase_order")
        self.assertEqual((setup["claim_id"], setup["party_id"], 30_000_000),
                         (claim_row["source_id"], claim_row["counterparty_id"],
                          claim_row["amount_vnd"]))
        self.assertEqual((setup["order"]["purchase_order_id"],
                          setup["supplier_id"], 25_000_000),
                         (order_row["source_id"], order_row["counterparty_id"],
                          order_row["amount_vnd"]))
        # Recorded rows: one verified payment evidence row.
        self.assertEqual([("payment_evidence", 10_000_000)],
                         [(row["kind"], row["amount_vnd"])
                          for row in result["recorded_rows"]])

        parties = {row["counterparty_id"]: row for row in result["counterparties"]}
        self.assertEqual(2, len(parties))
        # Signed/gross measures (A3): owner claim is expected inflow, the
        # supplier PO expected outflow; signed movement is receipts - paid.
        client = parties[setup["party_id"]]
        self.assertEqual((30_000_000, 0, 30_000_000, 0, 10_000_000, -10_000_000,
                          10_000_000, -40_000_000, 30_000_000, 10_000_000,
                          -10_000_000),
                         (client["expected_inflow_vnd"], client["expected_outflow_vnd"],
                          client["signed_expected_net_vnd"], client["receipts_vnd"],
                          client["disbursements_vnd"], client["signed_net_movement_vnd"],
                          client["gross_recorded_volume_vnd"],
                          client["recorded_vs_expected_variance_vnd"],
                          client["expected_vnd"], client["recorded_vnd"],
                          client["net_position_vnd"]))
        supplier = parties[setup["supplier_id"]]
        self.assertEqual((0, 25_000_000, -25_000_000, 0, 0, 25_000_000,
                          25_000_000, 0, 0),
                         (supplier["expected_inflow_vnd"], supplier["expected_outflow_vnd"],
                          supplier["signed_expected_net_vnd"],
                          supplier["signed_net_movement_vnd"],
                          supplier["gross_recorded_volume_vnd"],
                          supplier["recorded_vs_expected_variance_vnd"],
                          supplier["expected_vnd"], supplier["recorded_vnd"],
                          supplier["net_position_vnd"]))
        totals = result["totals"]
        self.assertEqual((30_000_000, 25_000_000, 55_000_000),
                         (totals["expected_claims_vnd"],
                          totals["expected_purchase_orders_vnd"],
                          totals["expected_vnd"]))
        self.assertEqual((30_000_000, 25_000_000, 5_000_000),
                         (totals["expected_inflow_vnd"], totals["expected_outflow_vnd"],
                          totals["signed_expected_net_vnd"]))
        self.assertEqual((0, 10_000_000, 10_000_000),
                         (totals["receipts_vnd"], totals["disbursements_vnd"],
                          totals["recorded_vnd"]))
        self.assertEqual((-10_000_000, 10_000_000, -15_000_000, -10_000_000),
                         (totals["signed_net_movement_vnd"],
                          totals["gross_recorded_volume_vnd"],
                          totals["recorded_vs_expected_variance_vnd"],
                          totals["net_position_vnd"]))
        # Reproduce the sums from the source rows inside the test.
        expected_sum = sum(row["amount_vnd"] for row in expected)
        recorded_sum = sum(row["amount_vnd"] for row in result["recorded_rows"])
        self.assertEqual(expected_sum, totals["expected_vnd"])
        self.assertEqual(recorded_sum, totals["gross_recorded_volume_vnd"])
        self.assertEqual(recorded_sum, totals["recorded_vnd"])
        self.assertEqual(totals["receipts_vnd"] - totals["disbursements_vnd"],
                         totals["signed_net_movement_vnd"])
        self.assertEqual(expected_sum,
                         sum(row["expected_vnd"] for row in result["counterparties"]))
        self.assertEqual(recorded_sum,
                         sum(row["recorded_vnd"] for row in result["counterparties"]))
        self.assertEqual(totals["signed_net_movement_vnd"],
                         sum(row["signed_net_movement_vnd"]
                             for row in result["counterparties"]))
        self.assertEqual(totals["net_position_vnd"],
                         totals["signed_net_movement_vnd"])
        # Exclusions are explicit, not silently dropped.
        self.assertEqual({"claims_not_approved_in_period": 0,
                          "claims_without_decision": 0,
                          "purchase_orders_draft": 0,
                          "purchase_orders_cancelled_in_period": 0},
                         result["excluded_counts"])

    def test_cashflow_receipts_and_empty_period(self):
        setup = self.finance_fixture()
        manager = setup["manager"]
        status, advance = self.http(manager, "POST", self.advances_path, dict(
            action="advance", key=str(uuid4()), counterparty_id=setup["party_id"],
            agreement_id=setup["agreement_id"], amount_vnd=5_000_000,
            received_on="2026-12-01", note=None))
        self.assertEqual(201, status, advance)
        result = self.read_cashflow(manager, "2026-12-01", "2026-12-01")
        self.assertEqual([("advance", 5_000_000)],
                         [(row["kind"], row["amount_vnd"])
                          for row in result["recorded_rows"]])
        party = next(row for row in result["counterparties"]
                     if row["counterparty_id"] == setup["party_id"])
        self.assertEqual((0, 5_000_000, 5_000_000, 5_000_000, 5_000_000),
                         (party["expected_vnd"], party["receipts_vnd"],
                          party["recorded_vnd"], party["signed_net_movement_vnd"],
                          party["net_position_vnd"]))
        self.assertEqual(5_000_000, result["totals"]["receipts_vnd"])
        self.assertEqual(5_000_000, result["totals"]["gross_recorded_volume_vnd"])

        empty = self.read_cashflow(manager, "2020-01-01", "2020-01-31")
        self.assertEqual([], empty["expected_rows"])
        self.assertEqual([], empty["recorded_rows"])
        self.assertEqual([], empty["counterparties"])
        self.assertEqual({"expected_claims_vnd": 0, "expected_purchase_orders_vnd": 0,
                          "expected_inflow_vnd": 0, "expected_outflow_vnd": 0,
                          "signed_expected_net_vnd": 0, "receipts_vnd": 0,
                          "disbursements_vnd": 0, "signed_net_movement_vnd": 0,
                          "gross_recorded_volume_vnd": 0,
                          "recorded_vs_expected_variance_vnd": 0,
                          "expected_vnd": 0, "recorded_vnd": 0,
                          "net_position_vnd": 0}, empty["totals"])

    def test_cashflow_verification_cutoff_and_explicit_restatement(self):
        manager = self.user(self.manager)
        party = self.supplier(manager, "Synthetic cutoff supplier")
        before = self.evidence(manager, party, 1_000_000, "BEFORE-MIDNIGHT", "2026-12-31",
                               verified_at="2026-12-31T23:59:59.999999+07:00")
        midnight = self.evidence(manager, party, 2_000_000, "AT-MIDNIGHT", "2026-12-31",
                                 verified_at="2027-01-01T00:00:00+07:00")
        late = self.evidence(manager, party, 3_000_000, "VERIFIED-JAN-2", "2026-12-31",
                             verified_at="2027-01-02T09:00:00+07:00")
        # A wider verification horizon never widens the paid-on period.
        self.evidence(manager, party, 4_000_000, "PAID-JAN-2", "2027-01-02",
                      verified_at="2027-01-02T10:00:00+07:00")
        # The restatement horizon is also exclusive at Vietnam midnight.
        self.evidence(manager, party, 5_000_000, "AFTER-RESTATEMENT", "2026-12-31",
                      verified_at="2027-01-03T00:00:00+07:00")
        original = self.read_cashflow(manager, "2026-12-01", "2026-12-31")
        self.assertEqual(("original", "2026-12-31", "2027-01-01T00:00:00+07:00"),
                         (original["payment_view"], original["verified_through"],
                          original["verification_cutoff"]))
        self.assertEqual([before["evidence_id"]],
                         [row["source_id"] for row in original["recorded_rows"]])
        restated = self.read_cashflow(manager, "2026-12-01", "2026-12-31",
                                      verified_through="2027-01-02")
        self.assertEqual(("restatement", "2027-01-02", "2027-01-03T00:00:00+07:00"),
                         (restated["payment_view"], restated["verified_through"],
                          restated["verification_cutoff"]))
        rows = {row["source_id"]: row for row in restated["recorded_rows"]}
        self.assertEqual({row["evidence_id"] for row in (before, midnight, late)}, set(rows))
        for evidence in (before, midnight, late):
            row = rows[evidence["evidence_id"]]
            self.assertEqual("2026-12-31", row["business_date"])
            self.assertEqual(datetime.fromisoformat(evidence["verified_at"]),
                             datetime.fromisoformat(row["verified_at"]))
        self.assertEqual(1_000_000, original["totals"]["disbursements_vnd"])
        self.assertEqual(6_000_000, restated["totals"]["disbursements_vnd"])
        self.assertEqual(original["expected_rows"], restated["expected_rows"])
        self.assertEqual(original, self.read_cashflow(manager, "2026-12-01", "2026-12-31"))

    def test_cashflow_restatement_rejects_invalid_horizons(self):
        manager = self.user(self.manager)
        for suffix in ("", "2026-12-31", "2026-12-30", "2027-02-30", "20270102",
                       "2027-1-2", "2101-01-01", "2027-01-02T00:00:00Z",
                       "2027-01-02&verified_through=2027-01-03",
                       "2027-01-02&verified_through=2027-01-02",
                       "&verified_through=2027-01-02"):
            with self.subTest(verified_through=suffix):
                status, error = self.http(manager, "GET", self.cashflow_path
                    + "?from=2026-12-01&to=2026-12-31&verified_through=" + suffix)
                self.assertEqual(400, status, error)

    def test_cashflow_ten_in_ten_out_signed_zero_gross_twenty(self):
        """A3 card: VND 10m in + 10m out -> signed movement 0, gross 20m."""
        setup = self.finance_fixture()
        manager = setup["manager"]
        status, advance = self.http(manager, "POST", self.advances_path, dict(
            action="advance", key=str(uuid4()), counterparty_id=setup["party_id"],
            agreement_id=setup["agreement_id"], amount_vnd=10_000_000,
            received_on="2026-12-01", note=None))
        self.assertEqual(201, status, advance)
        self.evidence(manager, setup["party_id"], 10_000_000, "UNC-10-10",
                      "2026-12-01")
        result = self.read_cashflow(manager, "2026-12-01", "2026-12-01")
        party = next(row for row in result["counterparties"]
                     if row["counterparty_id"] == setup["party_id"])
        self.assertEqual((10_000_000, 10_000_000, 0, 20_000_000, 0),
                         (party["receipts_vnd"], party["disbursements_vnd"],
                          party["signed_net_movement_vnd"],
                          party["gross_recorded_volume_vnd"],
                          party["net_position_vnd"]))
        self.assertEqual((0, 20_000_000),
                         (result["totals"]["signed_net_movement_vnd"],
                          result["totals"]["gross_recorded_volume_vnd"]))

    def test_cashflow_excludes_unapproved_and_draft_rows_explicitly(self):
        setup = self.certified_basis()
        manager = setup["manager"]
        # A submitted-then-returned claim must never count as expected.
        status, returned = self.http(manager, "POST", self.claims_path, dict(
            action="create", key=str(uuid4()), party_type="owner",
            party_id=setup["party_id"], amount_vnd=30_000_000,
            certificates=[dict(certificate_id=setup["certificate_id"],
                               amount_vnd=30_000_000)], note=None))
        self.assertEqual(201, status, returned)
        status, submitted = self.http(manager, "POST", self.claims_path, dict(
            action="submit", key=str(uuid4()), claim_id=returned["claim_id"],
            revision=1))
        self.assertEqual(201, status, submitted)
        reviewer, _ = self.independent_manager()
        status, returned = self.http(reviewer, "POST", self.claims_path, dict(
            action="return", key=str(uuid4()), claim_id=returned["claim_id"],
            revision=1, reason="Thiếu chứng từ"))
        self.assertEqual(201, status, returned)
        # The remaining claim is approved and stays the only expected claim.
        claim_id = self.approved_claim(setup, 30_000_000)
        supplier_id = self.supplier(manager, "Nhà cung cấp C")
        status, order = self.http(manager, "POST", self.orders_path, dict(
            action="purchase_order", key=str(uuid4()), supplier_id=supplier_id,
            code="PO-DRAFT-1",
            lines=[dict(boq_version=setup["boq_version"],
                        boq_item_id=setup["item_id"], unit="m3",
                        ordered_quantity="1.000", unit_price_vnd="700000")]))
        self.assertEqual(201, status, order)

        day = self.business_date(
            "claim_decisions", "decided_at",
            "workspace_id=%s AND project_id=%s AND claim_id=%s AND action='approve'",
            (self.author["workspace"], self.author["project"], claim_id))
        result = self.read_cashflow(manager, day.isoformat(), day.isoformat())
        self.assertEqual([30_000_000],
                         [row["amount_vnd"] for row in result["expected_rows"]
                          if row["kind"] == "claim"])
        self.assertEqual(0, result["totals"]["expected_purchase_orders_vnd"])
        self.assertEqual(1, result["excluded_counts"]["claims_not_approved_in_period"])
        self.assertEqual(1, result["excluded_counts"]["purchase_orders_draft"])

    # --- isolation, validation and schema backstops ----------------------
    def test_cross_project_isolation_and_period_validation(self):
        setup = self.finance_fixture()
        manager = setup["manager"]
        outsider = self.user(self.outsider)
        self.assertEqual(404, self.http(outsider, "GET", self.budget_path)[0])
        self.assertEqual(404, self.http(
            outsider, "GET", f"{self.cashflow_path}?from=2026-12-01&to=2026-12-31")[0])
        self.assertEqual(404, self.post_budget(
            outsider, self.budget_payload(setup["boq_version"], setup["item_id"],
                                          1_000_000))[0])
        # Another project resolves only its own (empty) figures: project A's
        # budget, claims and purchase orders never leak into project B.
        path_b = (f"/api/workspaces/{self.outsider['workspace']}"
                  f"/projects/{self.outsider['project']}/budget")
        status, other = self.http(outsider, "GET", path_b)
        self.assertEqual(200, status, other)
        self.assertEqual([], other["lines"])
        self.assertEqual({"budget_vnd": 0, "recognized_payables_vnd": 0,
                          "committed_purchase_orders_vnd": 0,
                          "recognized_cost_vnd": 0, "commitments_vnd": 0,
                          "exposure_vnd": 0, "actual_vnd": 0,
                          "variance_vnd": 0, "exposure_variance_vnd": 0},
                         other["totals"])
        start, end = self.period_of_fixture(setup)
        status, other = self.http(
            outsider, "GET",
            f"/api/workspaces/{self.outsider['workspace']}"
            f"/projects/{self.outsider['project']}/cashflow"
            f"?from={start.isoformat()}&to={end.isoformat()}")
        self.assertEqual(200, status, other)
        self.assertEqual([], other["expected_rows"])
        self.assertEqual([], other["counterparties"])
        self.assertEqual(0, other["totals"]["expected_vnd"])

        for query in ("", "?from=2026-12-01", "?to=2026-12-31",
                      "?from=2026-12-31&to=2026-12-01",
                      "?from=2024-01-01&to=2026-01-01",
                      "?from=2026-12-01&to=2026-12-31&extra=1"):
            status, error = self.http(manager, "GET", self.cashflow_path + query)
            self.assertEqual(400, status, (query, error))
        self.assertEqual(405, self.http(manager, "POST", self.cashflow_path, {})[0])

    def test_budget_validation_and_authority(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, ids = self.publish_boq(manager, boq_line("MONG"))
        item_id = ids["MONG"]
        valid = self.budget_payload(version, item_id, 100_000_000)

        for payload in (dict(valid, amount_vnd="100000000"),
                        dict(valid, amount_vnd=1.5),
                        dict(valid, amount_vnd=True),
                        dict(valid, amount_vnd=-1),
                        dict(valid, amount_vnd=1_000_000_000_000),
                        dict(valid, boq_version="1"),
                        dict(valid, work_item_id=str(uuid4()))):
            status, error = self.post_budget(manager, dict(payload, key=str(uuid4())))
            self.assertIn(status, (400, 404), (payload, error))
        # Non-managers cannot approve budgets; unknown actions and fields are 400.
        self.assertEqual(403, self.post_budget(
            member, self.budget_payload(version, item_id, 100_000_000))[0])
        self.assertEqual(400, self.post_budget(manager, dict(
            action="unknown", key=str(uuid4()), boq_version=version,
            work_item_id=item_id, amount_vnd=1))[0])
        self.assertEqual(400, self.post_budget(manager, dict(
            valid, key=str(uuid4()), extra=1))[0])
        status, line = self.post_budget(manager, valid)
        self.assertEqual(201, status, line)
        # A second budget identity for the same work item is refused.
        self.assertEqual(409, self.post_budget(
            manager, self.budget_payload(version, item_id, 90_000_000))[0])
        # Revisions require a reason and a valid head.
        line_id = line["budget_line_id"]
        self.assertEqual(400, self.post_budget(manager, dict(
            action="revise", key=str(uuid4()), budget_line_id=line_id,
            expected_version=1, amount_vnd=1, reason=""))[0])
        self.assertEqual(404, self.post_budget(manager, dict(
            action="revise", key=str(uuid4()), budget_line_id=str(uuid4()),
            expected_version=1, amount_vnd=1, reason="X"))[0])
        # Command replay semantics: same key+payload replays, changed payload 409.
        status, replay = self.post_budget(manager, valid)
        self.assertEqual(201, status, replay)
        self.assertEqual(line, replay)
        self.assertEqual(409, self.post_budget(
            manager, dict(valid, amount_vnd=99_000_000))[0])
        self.assertEqual(404, self.http(
            manager, "GET", self.budget_path + "/commands/" + str(uuid4()))[0])

    def test_schema_backstops_append_only_budget(self):
        setup = self.finance_fixture()
        line_id = setup["budget_line"]["budget_line_id"]
        workspace, project = self.author["workspace"], self.author["project"]
        # Direct SQL cannot approve a budget version by a non-manager.
        with self.assertRaises(errors.CheckViolation):
            self.db.execute("""INSERT INTO budget_line_versions (workspace_id,
                project_id, budget_line_id, version, supersedes_version, amount_vnd,
                reason, approved_by) VALUES (%s,%s,%s,2,1,1,'x',%s)""",
                            (workspace, project, line_id,
                             self.author["account"]))
        # Direct SQL cannot skip the head or overwrite/delete approved history.
        with self.assertRaises(errors.CheckViolation):
            self.db.execute("""INSERT INTO budget_line_versions (workspace_id,
                project_id, budget_line_id, version, supersedes_version, amount_vnd,
                reason, approved_by) VALUES (%s,%s,%s,3,1,1,'x',%s)""",
                            (workspace, project, line_id,
                             self.manager["account"]))
        with self.assertRaises(errors.CheckViolation):
            self.db.execute("UPDATE budget_line_versions SET amount_vnd=1 "
                            "WHERE budget_line_id=%s", (line_id,))
        with self.assertRaises(errors.CheckViolation):
            self.db.execute("DELETE FROM budget_line_versions WHERE budget_line_id=%s",
                            (line_id,))
        with self.assertRaises(errors.CheckViolation):
            self.db.execute("UPDATE budget_lines SET work_item_id=%s WHERE id=%s",
                            (uuid4(), line_id))
        self.assertEqual(setup["budget_line"]["amount_vnd"], self.db.execute(
            "SELECT amount_vnd FROM budget_line_versions WHERE budget_line_id=%s",
            (line_id,)).fetchone()["amount_vnd"])

    def test_static_pages_are_served(self):
        for asset, media, needle in (("/budget", "text/html", "Ngân sách"),
                                     ("/budget.js", "text/javascript", "budgetBase"),
                                     ("/cashflow", "text/html", "Dòng tiền"),
                                     ("/cashflow.js", "text/javascript", "cashflowBase")):
            with urlopen(self.primary + asset) as response:
                self.assertEqual(media + "; charset=utf-8",
                                 response.headers.get("Content-Type"))
                self.assertIn(needle, response.read().decode("utf-8"))
        self.assertIn("budget.js", (BASE / "budget.html").read_text("utf-8"))
        self.assertIn("cashflow.js", (BASE / "cashflow.html").read_text("utf-8"))
        self.assertIn("open-budget", (BASE / "index.html").read_text("utf-8"))
        self.assertIn("open-cashflow", (BASE / "index.html").read_text("utf-8"))

    def test_service_layer_integer_and_isolation(self):
        setup = self.finance_fixture()
        manager = setup["manager"]
        scope = Scope(self.author["workspace"], self.author["project"],
                      self.manager["account"])
        connection = self.fixture.runtime()
        # Service-level calls keep integer VND and never accept floats.
        status, result = self.http(manager, "GET", self.budget_path)
        self.assertEqual(200, status, result)
        for row in result["lines"]:
            for field in ("budget_vnd", "actual_vnd", "variance_vnd",
                          "recognized_cost_vnd", "commitments_vnd", "exposure_vnd",
                          "exposure_variance_vnd"):
                self.assertIsInstance(row[field], int)
        with self.assertRaises(MaterialError) as caught:
            budget_module.change(connection, scope, dict(
                action="budget", key=str(uuid4()), boq_version=setup["boq_version"],
                work_item_id=str(setup["item_id"]), amount_vnd=1.0))
        self.assertEqual(400, caught.exception.status)
        with self.assertRaises(MaterialError) as caught:
            cashflow_module.read(connection, scope,
                                 date_from="2026-12-31", date_to="2026-12-01")
        self.assertEqual(400, caught.exception.status)
