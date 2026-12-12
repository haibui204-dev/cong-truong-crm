"""Rows 26-27: portfolio insight/alerts and period quantity/payment reports.

Executed fixtures against real PostgreSQL through the HTTP API:

* Project A (manager-a is a member) carries exactly one delayed schedule item
  (revision 2, finish 2026-12-05, no diary activity), one stock exception
  (25.000 m3 received on a BoQ line of 10.125 m3) and one cost variance
  (budget 100,000,000 vs actual 55,000,000) -> exactly three drillable alerts.
* Project B is created in the same workspace *after* the first portfolio read,
  is not a member project of manager-a, and really carries its own delay alert
  (site-b reads one alert for B). manager-a's counts and totals are identical
  with and without B, and B never appears.
* Every alert drills to its exact source rows: the schedule item id, every
  signed stock movement id plus the pinned BoQ line, and the payable/PO-line
  ids; the alert number recomputes from those rows.
* The period report (2026-12) reports quantities per BoQ line/UOM (32.000 m3),
  certified quantity (30.000 m3), claimed 30,000,000 VND and paid 10,000,000
  VND; every section total equals the sum of its rows and CSV agrees with JSON
  cell for cell.
* An empty period returns zero totals and no rows, never an error and never
  another project's rows.
"""
from datetime import date, datetime, timezone
from decimal import Decimal
import csv
from io import StringIO
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

from psycopg import sql

from foundation.progress import business_today
from test_postgres_budget import BudgetCashflowTests, boq_line, schedule_item

BASE = Path(__file__).resolve().parent.parent / "foundation" / "static"


class PortfolioReportsTests(BudgetCashflowTests):
    """Reuses the executed budget/cash-flow fixture helpers from their own file."""

    def setUp(self):
        super().setUp()
        self.sites_path = self.project_path + "/stock-sites"
        self.deliveries_path = self.project_path + "/deliveries"
        self.portfolio_path = f"/api/workspaces/{self.author['workspace']}/portfolio"
        self.reports_path = self.project_path + "/reports"

    # --- fixture helpers --------------------------------------------------
    def publish_schedule_at(self, manager, version, base, *items):
        status, receipt = self.http(manager, "POST", self.project_path + "/schedule", dict(
            key=str(uuid4()), base_revision=base, boq_version=version, items=list(items)))
        self.assertEqual(201, status, receipt)
        return receipt

    def create_site(self, manager, code):
        status, site = self.http(manager, "POST", self.sites_path, dict(
            action="site", key=str(uuid4()), code=code, name="Kho " + code))
        self.assertEqual(201, status, site)
        return site["site_id"]

    def order_line(self, order_id):
        row = self.db.execute(
            "SELECT id FROM purchase_order_lines WHERE workspace_id=%s AND project_id=%s "
            "AND order_id=%s ORDER BY position LIMIT 1",
            (self.author["workspace"], self.author["project"], order_id)).fetchone()
        return row["id"]

    def record_receipt(self, manager, order, site_id, day, quantity):
        status, receipt = self.http(manager, "POST", self.deliveries_path, dict(
            action="receipt", key=str(uuid4()), purchase_order_id=order["purchase_order_id"],
            site_id=site_id, received_on=day,
            lines=[dict(order_line_id=str(self.order_line(order["purchase_order_id"])),
                        quantity=quantity)]))
        self.assertEqual(201, status, receipt)
        return receipt

    def as_of(self):
        """Deterministic portfolio cut-off: PO issuance and stock receipts
        stamp the database clock, so the as-of must cover both the fixed
        December-2026 schedule and the runtime day whenever the test runs."""
        if getattr(self, "_portfolio_as_of", None) is None:
            self._portfolio_as_of = max(date(2026, 12, 20), business_today())
        return self._portfolio_as_of

    def portfolio(self, caller, as_of=None):
        status, result = self.http(
            caller, "GET", self.portfolio_path + f"?as_of={as_of or self.as_of()}")
        self.assertEqual(200, status, result)
        return result

    def drill(self, caller, alert_id, as_of=None):
        status, result = self.http(
            caller, "GET",
            f"{self.portfolio_path}/alerts/{alert_id}?as_of={as_of or self.as_of()}")
        self.assertEqual(200, status, result)
        return result

    def report(self, caller, date_from, date_to, fmt="json", *, verified_through=None):
        suffix = "&format=csv" if fmt == "csv" else ""
        if verified_through is not None:
            suffix += f"&verified_through={verified_through}"
        path = f"{self.reports_path}?from={date_from}&to={date_to}{suffix}"
        if fmt == "csv":
            response = caller.open(self.primary + path, timeout=10)
            return response.status, response.read()
        return self.http(caller, "GET", path)

    def fixture_a(self):
        """Certified/claim/payable/PO/budget fixture plus a real stock exception."""
        manager = self.user(self.manager)
        member = self.user(self.author)
        version, ids = self.publish_boq(manager, boq_line())
        item_id = str(ids["MONG"])
        task = schedule_item("Đổ bê tông móng", kind="task", boq_id=item_id,
                             start="2026-12-01", finish="2026-12-31")
        # The baseline carries the measured item and one overdue task without
        # diary activity: exactly one delay warning at as_of 2026-12-20.
        delayed = schedule_item("Móng trục B", kind="task", boq_id=None,
                                start="2026-12-01", finish="2026-12-05")
        self.publish_schedule(manager, version, task, delayed)
        self.approved_day(member, manager, task["id"], "2026-12-02")
        status, draft = self.http(member, "POST", self.quantities_path,
                                  self.record_payload("2026-12-02", 1, "32.000"))
        self.assertEqual(201, status, draft)
        status, released = self.http(
            manager, "POST", self.quantities_path,
            dict(action="release", key=str(uuid4()),
                 measurement_id=draft["measurement_id"], expected_version=1,
                 diary_revision=1, diary_approval_version=3, note=None))
        self.assertEqual(201, status, released)
        party_id, agreement_id, line_id = self.counterparty(
            manager, "client", "Chủ đầu tư A", code="C1", kind="owner",
            boq_version=version, item_id=item_id)
        allocator, certifier = self.qs_callers()
        status, allocation = self.http(
            allocator, "POST", self.certifications_path, dict(
                action="allocate", key=str(uuid4()), measurement_id=draft["measurement_id"],
                party_type="owner", party_id=party_id, agreement_id=agreement_id,
                line_id=line_id, quantity="32.000", note=None))
        self.assertEqual(201, status, allocation)
        certificate = self.certify_at(certifier, allocation["allocation_id"], "30.000",
                                      "2026-12-15T09:00:00+07:00")
        self.assertEqual(datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc),
                         self.certificate_audit_time(certificate))
        setup = {"manager": manager, "member": member, "party_id": party_id,
                 "agreement_id": agreement_id, "line_id": line_id,
                 "certificate_id": certificate["certificate_id"],
                 "boq_version": version, "item_id": item_id, "boq_ids": ids}
        claim_id = self.approved_claim(setup, 30_000_000,
                                       decided_at="2026-12-15T10:00:00+07:00")
        payable = self.recognize(manager, claim_id,
                                 recognized_at="2026-12-15T11:00:00+07:00")
        supplier_id = self.supplier(manager, "Nhà cung cấp B")
        order = self.issued_order(manager, supplier_id, version, item_id,
                                  quantity="25.000")
        status, line = self.post_budget(
            manager, self.budget_payload(version, item_id, 100_000_000))
        self.assertEqual(201, status, line)
        site_id = self.create_site(manager, "KHO-A")
        receipt = self.record_receipt(manager, order, site_id, "2026-12-06", "25.000")
        payment = self.evidence(manager, party_id, 10_000_000, "UNC-A-1", "2026-12-10")
        return {"setup": setup, "manager": manager, "order": order, "receipt": receipt,
                "payment": payment, "payable": payable, "task": delayed,
                "site_id": site_id, "claim_id": claim_id}

    def create_unauthorized_project(self):
        """Project B in A's workspace, owned by site-b (not manager-a)."""
        workspace = self.author["workspace"]
        project = uuid4()
        self.db.execute("INSERT INTO projects VALUES (%s,%s,%s)",
                        (workspace, project, "Công trường B nội bộ"))
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,%s)",
                        (workspace, project, self.outsider["account"], "manager"))
        path = f"/api/workspaces/{workspace}/projects/{project}"
        b_user = self.user(self.outsider)
        status, receipt = self.http(b_user, "POST", path + "/boq", dict(
            key=str(uuid4()), base_version=0, rows=[boq_line()]))
        self.assertEqual(201, status, receipt)
        status, detail = self.http(b_user, "GET", f"{path}/boq/{receipt['version']}")
        self.assertEqual(200, status, detail)
        item = {row["code"]: row["id"] for row in detail["items"]}["MONG"]
        status, schedule = self.http(b_user, "POST", path + "/schedule", dict(
            key=str(uuid4()), base_revision=0, boq_version=receipt["version"],
            items=[schedule_item(boq_id=item, start="2026-12-01", finish="2026-12-05")]))
        self.assertEqual(201, status, schedule)
        return project, b_user

    @staticmethod
    def parse_csv(payload):
        text = payload.decode("utf-8") if isinstance(payload, bytes) else payload
        return list(csv.DictReader(StringIO(text)))

    def assert_section_sums(self, section, quantity=False, stage=None):
        if quantity:
            # No scalar cross-unit total (A1): groups sum only within their
            # own (BoQ version, unit) / (BoQ version, line, unit) dimension.
            self.assertNotIn("quantity", section["totals"])
            by_version_unit, by_item = {}, {}
            for item in section["items"]:
                qty = Decimal(item["quantity"])
                key_vu = (item["boq_version"], item["unit"])
                by_version_unit[key_vu] = by_version_unit.get(key_vu, Decimal(0)) + qty
                key_item = (item["boq_version"], item["work_item_id"], item["unit"])
                by_item[key_item] = by_item.get(key_item, Decimal(0)) + qty
            self.assertEqual({(row["boq_version"], row["unit"]): Decimal(row["quantity"])
                              for row in section["totals"]["by_boq_version_unit"]},
                             by_version_unit)
            self.assertEqual({(row["boq_version"], row["work_item_id"], row["unit"]):
                              Decimal(row["quantity"])
                              for row in section["by_work_item"]}, by_item)
            self.assertEqual(section["totals"]["source_count"],
                             sum(item["source_count"] for item in section["items"]))
        elif stage == "claims":
            totals = section["totals"]
            self.assertEqual(totals["recognized_vnd"],
                             sum(item["recognized_vnd"] for item in section["items"]))
            self.assertEqual(totals["amount_vnd"], totals["recognized_vnd"])
            self.assertEqual(totals["allocated_vnd"],
                             sum(item["allocated_vnd"] for item in section["items"]))
            self.assertEqual(totals["outstanding_vnd"],
                             totals["recognized_vnd"] + totals["adjustment_vnd"]
                             - totals["allocated_vnd"])
            by_party = {(row["party_type"], row["party_id"]): row["recognized_vnd"]
                        for row in totals["by_party"]}
            self.assertEqual(len(by_party), len(totals["by_party"]))
            for item in section["items"]:
                party = (item["party_type"], item["party_id"])
                self.assertIn(party, by_party)
        else:
            totals = section["totals"]
            self.assertEqual(totals["verified_vnd"],
                             sum(item["verified_vnd"] for item in section["items"]))
            self.assertEqual(totals["amount_vnd"], totals["verified_vnd"])
            self.assertEqual(totals["unallocated_vnd"],
                             totals["verified_vnd"] - totals["allocated_vnd"])

    def test_payment_verification_close_and_restatement_json_csv(self):
        setup = self.certified_basis()
        manager = setup["manager"]
        claim = self.approved_claim(setup, decided_at="2026-12-15T09:00:00+07:00")
        payable = self.recognize(manager, claim, recognized_at="2026-12-15T10:00:00+07:00")
        party = setup["party_id"]
        before = self.evidence(manager, party, 1_000_000, "CLOSE-BEFORE", "2026-12-31",
                               verified_at="2026-12-31T23:59:59.999999+07:00")
        midnight = self.evidence(manager, party, 2_000_000, "CLOSE-MIDNIGHT", "2026-12-31",
                                 verified_at="2027-01-01T00:00:00+07:00")
        late = self.evidence(manager, party, 3_000_000, "CLOSE-JAN-2", "2026-12-31",
                             verified_at="2027-01-02T09:00:00+07:00")
        self.evidence(manager, party, 4_000_000, "PAID-OUTSIDE", "2027-01-02",
                      verified_at="2027-01-02T10:00:00+07:00")
        self.evidence(manager, party, 5_000_000, "VERIFIED-OUTSIDE", "2026-12-31",
                      verified_at="2027-01-03T00:00:00+07:00")
        _, allocator = self.extra_manager("cutoff-allocator", "Independent allocator")
        with self.fixture.fixed_audit_default("payable_allocations", "allocated_at",
                                              "2027-01-02T11:00:00+07:00"):
            status, allocation = self.http(allocator, "POST", self.payables_path, dict(
                action="allocate", key=str(uuid4()), evidence_id=late["evidence_id"],
                allocations=[dict(payable_id=payable["payable_id"], amount_vnd=3_000_000)]))
        self.assertEqual(201, status, allocation)
        status, original = self.report(manager, "2026-12-01", "2026-12-31")
        self.assertEqual(200, status, original)
        status, restated = self.report(manager, "2026-12-01", "2026-12-31",
                                       verified_through="2027-01-02")
        self.assertEqual(200, status, restated)
        for result, view, through, cutoff, evidence, amount in (
            (original, "original", "2026-12-31", "2027-01-01T00:00:00+07:00",
             [before], 1_000_000),
            (restated, "restatement", "2027-01-02", "2027-01-03T00:00:00+07:00",
             [before, midnight, late], 6_000_000),
        ):
            self.assertEqual((view, through, cutoff),
                             (result["payment_view"], result["verified_through"],
                              result["verification_cutoff"]))
            self.assertEqual("2027-01-01T00:00:00+07:00", result["effective_at"])
            payments = result["sections"]["payments"]
            by_id = {row["source_ids"][0]: row for row in payments["items"]}
            self.assertEqual({row["evidence_id"] for row in evidence}, set(by_id))
            self.assertEqual(amount, payments["totals"]["verified_vnd"])
            self.assertEqual(0, payments["totals"]["allocated_vnd"])
            self.assertEqual(amount, payments["totals"]["unallocated_vnd"])
            for source in evidence:
                item = by_id[source["evidence_id"]]
                self.assertEqual("2026-12-31", item["paid_on"])
                self.assertEqual(datetime.fromisoformat(source["verified_at"]),
                                 datetime.fromisoformat(item["verified_at"]))
            status, payload = self.report(manager, "2026-12-01", "2026-12-31", "csv",
                verified_through=None if view == "original" else through)
            self.assertEqual(200, status, payload)
            rows = self.parse_csv(payload)
            for row in rows:
                # Scope metadata belongs on TOTAL rows as well as evidence rows.
                self.assertEqual((view, through, cutoff, "reports-v3"),
                                 (row["payment_view"], row["verified_through"],
                                  row["verification_cutoff"], row["export_version"]))
                self.assertEqual(str(self.author["project"]), row["project_id"])
                self.assertEqual("2026-12-01", row["date_from"])
                self.assertEqual("2026-12-31", row["date_to"])
                self.assertEqual(result["effective_at"], row["effective_at"])
            csv_payments = [row for row in rows if row["section"] == "payments"
                            and row["key"] != "TOTAL"]
            self.assertEqual(len(evidence), len(csv_payments))
            self.assertEqual(amount, sum(int(row["verified_vnd"]) for row in csv_payments))
            for row in csv_payments:
                self.assertEqual("2026-12-31", row["paid_on"])
                self.assertIsNotNone(datetime.fromisoformat(row["verified_at"]).utcoffset())
                item = next(item for item in payments["items"] if item["key"] == row["key"])
                self.assertEqual(datetime.fromisoformat(item["verified_at"]),
                                 datetime.fromisoformat(row["verified_at"]))
        # Restatement changes payment verification knowledge only, never the
        # allocation/physical/acceptance/recognition period cutoff.
        for section in ("quantities", "acceptance", "claims"):
            self.assertEqual(original["sections"][section], restated["sections"][section])
        self.assertEqual(0, restated["sections"]["claims"]["totals"]["allocated_vnd"])
        self.assertEqual(original, self.report(manager, "2026-12-01", "2026-12-31")[1])

    def test_payment_verification_original_and_restatement_in_browser(self):
        """#31: a late verification changes only an explicit restatement."""
        from urllib.parse import parse_qs, urlencode, urlsplit
        from playwright.sync_api import expect

        manager = self.user(self.manager)
        supplier = self.supplier(manager, "Synthetic browser verification supplier")
        reference = "SYNTHETIC-BROWSER-VERIFICATION"
        evidence = self.evidence(manager, supplier, 10_000_000, reference,
                                 "2026-12-31", verified_at="2027-01-02T09:00:00+07:00")
        query = urlencode({"project": self.path, "account": str(self.manager["account"])})

        with self.chromium() as browser, browser.new_context() as context:
            page = context.new_page()
            # Log in after fixture writes: this rotates the manager's HTTP session.
            self.browser_login(page, self.manager)
            for route, api_path, rows_id, totals_id, source_token in (
                ("reports", self.reports_path, "reports-payments", "reports-totals",
                 evidence["evidence_id"][:8]),
                ("cashflow", self.cashflow_path, "cashflow-recorded", "cashflow-totals",
                 reference),
            ):
                with self.subTest(page=route):
                    page.goto(f"{self.primary}/{route}?{query}")
                    if route == "reports":
                        # Reports loads its default period on navigation; finish
                        # that request before submitting the deterministic period.
                        expect(page.locator("#payment-view")).to_be_visible()
                    else:
                        expect(page.locator("#context")).not_to_be_empty()
                    page.locator("#from").fill("2026-12-01")
                    page.locator("#to").fill("2026-12-31")

                    def load(through):
                        page.locator("#verified-through").fill(through)
                        wanted = {"from": ["2026-12-01"], "to": ["2026-12-31"]}
                        if through:
                            wanted["verified_through"] = [through]

                        def matches(response):
                            url = urlsplit(response.url)
                            return (response.request.method == "GET"
                                    and url.path == api_path
                                    and parse_qs(url.query) == wanted)

                        with page.expect_response(matches) as pending:
                            page.locator("#load").click()
                        response = pending.value
                        self.assertEqual(200, response.status)
                        result = response.json()
                        # A response event precedes rendering; wait for the
                        # asynchronous load handler to finish before inspecting UI.
                        expect(page.locator("#period-results")).to_be_visible()
                        return result

                    rows = page.locator(f"#{rows_id} > li")
                    totals = page.locator(f"#{totals_id}")
                    view = page.locator("#payment-view")
                    original = load("")
                    self.assertEqual("original", original["payment_view"])
                    if route == "reports":
                        self.assertEqual([], original["sections"]["payments"]["items"])
                        self.assertEqual(0, original["sections"]["payments"]["totals"]["verified_vnd"])
                    else:
                        self.assertEqual([], original["recorded_rows"])
                        self.assertEqual(0, original["totals"]["disbursements_vnd"])
                    expect(rows.filter(has_text=source_token)).to_have_count(0)
                    expect(totals).not_to_contain_text("10.000.000")
                    original_totals, original_view = totals.inner_text(), view.inner_text()

                    restated = load("2027-01-02")
                    self.assertEqual("restatement", restated["payment_view"])
                    self.assertEqual("2027-01-02", restated["verified_through"])
                    if route == "reports":
                        items = restated["sections"]["payments"]["items"]
                        self.assertEqual([[evidence["evidence_id"]]],
                                         [item["source_ids"] for item in items])
                        self.assertEqual(10_000_000,
                            restated["sections"]["payments"]["totals"]["verified_vnd"])
                    else:
                        items = restated["recorded_rows"]
                        self.assertEqual([evidence["evidence_id"]],
                                         [item["source_id"] for item in items])
                        self.assertEqual(10_000_000, restated["totals"]["disbursements_vnd"])
                        self.assertEqual(-10_000_000, restated["totals"]["signed_net_movement_vnd"])
                    self.assertEqual(datetime.fromisoformat(evidence["verified_at"]),
                                     datetime.fromisoformat(items[0]["verified_at"]))
                    expect(rows).to_have_count(1)
                    expect(rows.filter(has_text=source_token)).to_have_count(1)
                    expect(rows).to_contain_text("31/12/2026")
                    expect(rows).to_contain_text("02/01/2027")
                    expect(rows).to_contain_text("10.000.000")
                    expect(totals).to_contain_text("10.000.000")
                    expect(view).to_contain_text("02/01/2027")

                    self.assertEqual(original, load(""))
                    expect(rows.filter(has_text=source_token)).to_have_count(0)
                    expect(totals).to_have_text(original_totals)
                    expect(view).to_have_text(original_view)

    def test_report_restatement_rejects_invalid_horizons_for_json_and_csv(self):
        manager = self.user(self.manager)
        for fmt in ("json", "csv"):
            for horizon in ("", "2026-12-31", "2026-12-30", "2027-02-30", "20270102",
                            "2027-1-2", "2101-01-01", "2027-01-02T00:00:00Z",
                            "2027-01-02&verified_through=2027-01-03",
                            "2027-01-02&verified_through=2027-01-02",
                            "&verified_through=2027-01-02"):
                with self.subTest(format=fmt, verified_through=horizon):
                    status, error = self.http(manager, "GET", self.reports_path
                        + "?from=2026-12-01&to=2026-12-31&format=" + fmt
                        + "&verified_through=" + horizon)
                    self.assertEqual(400, status, error)

    def test_portfolio_alerts_and_period_reports(self):
        fixture = self.fixture_a()
        manager = fixture["manager"]
        project_a = self.author["project"]

        # --- one read before project B exists ------------------------------
        before = self.portfolio(manager)
        self.assertEqual(3, before["counts"]["alerts"], before["counts"])
        self.assertEqual({"alerts": 3, "delay": 1, "stock_exception": 1,
                          "cost_variance": 1}, before["counts"])
        self.assertEqual([str(project_a)],
                         [row["project_id"] for row in before["projects"]])

        # --- project B exists and really has its own alert ----------------
        project_b, b_user = self.create_unauthorized_project()
        foreign = self.portfolio(b_user)
        self.assertEqual(1, foreign["counts"]["alerts"])
        self.assertEqual("delay", foreign["alerts"][0]["kind"])
        self.assertEqual([str(project_b)],
                         [row["project_id"] for row in foreign["projects"]])

        # --- counts and totals are identical with and without B -----------
        after = self.portfolio(manager)
        self.assertEqual(before["counts"], after["counts"])
        self.assertEqual(before["totals"], after["totals"])
        # Stock excess is grouped by unit, never summed across units (A4),
        # and every kind is aligned to the same as-of basis.
        self.assertNotIn("excess_quantity", after["totals"])
        self.assertEqual([{"unit": "m3", "excess_quantity": "14.875", "alerts": 1}],
                         after["totals"]["excess_by_unit"])
        self.assertEqual({"delay": "as_of", "stock_exception": "as_of",
                          "cost_variance": "as_of"}, after["basis"])
        self.assertNotIn(str(project_b), [row["project_id"] for row in after["projects"]])
        self.assertNotIn(str(project_b),
                         [row["project_id"] for row in after["alerts"]])
        # An account with no membership in this workspace sees nothing at all.
        self.assertEqual(404, self.http(
            b_user, "GET",
            f"/api/workspaces/{uuid4()}/portfolio?as_of=2026-12-20")[0])

        # --- drill-down: delay --------------------------------------------
        delay = next(item for item in after["alerts"] if item["kind"] == "delay")
        detail = self.drill(manager, delay["alert_id"])
        self.assertEqual(delay["alert_id"], detail["alert_id"])
        self.assertEqual(delay["sources"], detail["sources"])
        self.assertEqual(delay["value_days"], detail["value_days"])
        self.assertEqual(1, len(detail["sources"]))
        self.assertEqual(str(fixture["task"]["id"]), detail["sources"][0]["id"])
        self.assertEqual(detail["value_days"], sum(row["days"] for row in detail["sources"]))
        self.assertEqual((self.as_of() - date(2026, 12, 5)).days,
                         detail["value_days"])  # planned finish 2026-12-05

        # --- drill-down: stock exception ----------------------------------
        stock = next(item for item in after["alerts"] if item["kind"] == "stock_exception")
        detail = self.drill(manager, stock["alert_id"])
        self.assertEqual("above_boq_quantity", detail["reason"])
        self.assertEqual(Decimal("14.875"), Decimal(detail["value_quantity"]))
        self.assertEqual(Decimal("14.875"), Decimal(detail["source_total_quantity"]))
        self.assertEqual(
            Decimal(detail["value_quantity"]),
            abs(sum(Decimal(row["signed_quantity"]) for row in detail["sources"])))
        movements = [row for row in detail["sources"] if row["kind"] == "stock_movement"]
        self.assertEqual(1, len(movements))
        stored = self.db.execute(
            "SELECT id, quantity::text AS quantity, direction FROM stock_movements "
            "WHERE workspace_id=%s AND project_id=%s AND id=%s",
            (self.author["workspace"], project_a, movements[0]["id"])).fetchone()
        self.assertIsNotNone(stored, "drill source id is not a stored movement")
        self.assertEqual(Decimal(stored["quantity"]),
                         Decimal(movements[0]["quantity"]))
        self.assertEqual(stored["direction"], movements[0]["direction"])
        line_sources = [row for row in detail["sources"] if row["kind"] == "boq_line"]
        self.assertEqual(1, len(line_sources))
        self.assertEqual(Decimal("10.125"), Decimal(line_sources[0]["quantity"]))

        # --- drill-down: cost variance ------------------------------------
        variance = next(item for item in after["alerts"]
                        if item["kind"] == "cost_variance")
        detail = self.drill(manager, variance["alert_id"])
        # Recognized cost and commitments are separate (A3): variance is
        # against recognized cost; exposure variance against both.
        self.assertEqual(30_000_000, detail["recognized_cost_vnd"])
        self.assertEqual(25_000_000, detail["commitments_vnd"])
        self.assertEqual(55_000_000, detail["exposure_vnd"])
        self.assertEqual(30_000_000, detail["actual_vnd"])  # deprecated alias
        self.assertEqual(Decimal("70000000"), Decimal(detail["variance_vnd"]))
        self.assertEqual(Decimal("45000000"),
                         Decimal(detail["exposure_variance_vnd"]))
        self.assertEqual(100_000_000, detail["budget_vnd"])
        self.assertEqual(55_000_000,
                         sum(row["amount_vnd"] for row in detail["sources"]))
        self.assertEqual(55_000_000, detail["source_total_vnd"])
        self.assertEqual(detail["budget_vnd"] - detail["recognized_cost_vnd"],
                         detail["variance_vnd"])
        self.assertEqual(detail["budget_vnd"] - detail["source_total_vnd"],
                         detail["exposure_variance_vnd"])
        self.assertEqual("as_of", detail["basis"])
        kinds = {row["kind"] for row in detail["sources"]}
        self.assertEqual({"payable", "purchase_order_line"}, kinds)
        payable_source = next(row for row in detail["sources"] if row["kind"] == "payable")
        stored = self.db.execute(
            "SELECT amount_vnd::bigint AS amount_vnd FROM payables "
            "WHERE workspace_id=%s AND project_id=%s AND id=%s",
            (self.author["workspace"], project_a, payable_source["id"])).fetchone()
        self.assertEqual(stored["amount_vnd"], payable_source["amount_vnd"])

        self.assertEqual(404, self.http(
            manager, "GET", f"{self.portfolio_path}/alerts/{'0' * 32}")[0])

        # --- period report: row sums, CSV vs JSON -------------------------
        status, report = self.report(manager, "2026-12-01", "2026-12-31")
        self.assertEqual(200, status, report)
        self.assertEqual("2026-12-01", report["date_from"])
        sections = report["sections"]
        self.assert_section_sums(sections["quantities"], quantity=True)
        self.assert_section_sums(sections["acceptance"], quantity=True)
        self.assert_section_sums(sections["claims"], stage="claims")
        self.assert_section_sums(sections["payments"], stage="payments")
        self.assertEqual([{"boq_version": fixture["setup"]["boq_version"], "unit": "m3",
                           "quantity": "32.000", "source_count": 1}],
                         sections["quantities"]["totals"]["by_boq_version_unit"])
        self.assertEqual([{"boq_version": fixture["setup"]["boq_version"], "unit": "m3",
                           "quantity": "30.000", "source_count": 1}],
                         sections["acceptance"]["totals"]["by_boq_version_unit"])
        self.assertEqual(30_000_000, sections["claims"]["totals"]["amount_vnd"])
        self.assertEqual(30_000_000, sections["claims"]["totals"]["recognized_vnd"])
        self.assertEqual(30_000_000, sections["claims"]["totals"]["outstanding_vnd"])
        self.assertEqual(10_000_000, sections["payments"]["totals"]["amount_vnd"])
        self.assertEqual(10_000_000, sections["payments"]["totals"]["verified_vnd"])
        self.assertEqual(10_000_000, sections["payments"]["totals"]["unallocated_vnd"])
        # No cross-stage/cross-unit grand totals (A1); scope is carried (A4).
        self.assertNotIn("quantity", report["totals"])
        self.assertNotIn("amount_vnd", report["totals"])
        self.assertEqual(str(project_a), report["project_id"])
        self.assertEqual("reports-v3", report["export_version"])
        self.assertEqual({"from": "2026-12-01", "to": "2026-12-31"}, report["period"])
        self.assertEqual("2027-01-01T00:00:00+07:00", report["effective_at"])
        self.assertEqual("m3", sections["quantities"]["items"][0]["unit"])
        self.assertEqual(str(fixture["setup"]["item_id"]),
                         sections["quantities"]["items"][0]["work_item_id"])
        print("S5-005 sums:", {
            "alerts": after["counts"],
            "quantities": sections["quantities"]["totals"],
            "acceptance": sections["acceptance"]["totals"],
            "claims": sections["claims"]["totals"],
            "payments": sections["payments"]["totals"],
            "stock_excess": stock["value_quantity"],
            "delay_days": delay["value_days"],
            "budget_actual_variance": (variance["budget_vnd"],
                                       variance["actual_vnd"],
                                       variance["variance_vnd"])})

        status, payload = self.report(manager, "2026-12-01", "2026-12-31", fmt="csv")
        self.assertEqual(200, status, payload)
        rows = self.parse_csv(payload)
        self.assertEqual(
            ["section", "key", "work_item_id", "boq_version", "unit", "party_type",
             "party_id", "quantity", "amount_vnd", "source_count",
             "project_id", "date_from", "date_to", "effective_at", "export_version",
             "source_ids", "revision", "direction", "agreement_id", "contract_version",
             "recognized_vnd", "adjustment_vnd", "allocated_vnd", "outstanding_vnd",
             "verified_vnd", "unallocated_vnd", "paid_on", "verified_at",
             "payment_view", "verified_through", "verification_cutoff"],
            list(rows[0].keys()))
        # Every CSV row carries the same scope as the JSON result (A4).
        for row in rows:
            self.assertEqual(str(project_a), row["project_id"])
            self.assertEqual("2026-12-01", row["date_from"])
            self.assertEqual("2026-12-31", row["date_to"])
            self.assertEqual(report["effective_at"], row["effective_at"])
            self.assertEqual("reports-v3", row["export_version"])
        for name in ("quantities", "acceptance", "claims", "payments"):
            section = sections[name]
            section_rows = [row for row in rows if row["section"] == name]
            item_rows = [row for row in section_rows if row["key"] != "TOTAL"]
            total_rows = [row for row in section_rows if row["key"] == "TOTAL"]
            self.assertEqual(len(section["items"]), len(item_rows))
            # TOTAL rows are per group, never across units or stages.
            expected_groups = (len(section["totals"]["by_boq_version_unit"])
                               if name in ("quantities", "acceptance")
                               else len(section["totals"]["by_party"]))
            self.assertEqual(expected_groups, len(total_rows))
            for item, row in zip(section["items"], item_rows):
                self.assertEqual(name, row["section"])
                self.assertEqual(item["key"], row["key"])
                self.assertEqual(item["work_item_id"] or "", row["work_item_id"])
                self.assertEqual("" if item["boq_version"] is None
                                 else str(item["boq_version"]), row["boq_version"])
                self.assertEqual(item["unit"] or "", row["unit"])
                self.assertEqual(item["party_type"] or "", row["party_type"])
                self.assertEqual(item["party_id"] or "", row["party_id"])
                self.assertEqual(item["quantity"] or "", row["quantity"])
                self.assertEqual("" if item["amount_vnd"] is None
                                 else str(item["amount_vnd"]), row["amount_vnd"])
                self.assertEqual(str(item["source_count"]), row["source_count"])
                self.assertEqual(";".join(item["source_ids"]), row["source_ids"])
                for field in ("recognized_vnd", "adjustment_vnd", "allocated_vnd",
                              "outstanding_vnd", "verified_vnd", "unallocated_vnd"):
                    self.assertEqual("" if item.get(field) is None else str(item[field]),
                                     row[field], field)
            if name in ("quantities", "acceptance"):
                self.assertEqual(
                    {(str(g["boq_version"]), g["unit"], g["quantity"])
                     for g in section["totals"]["by_boq_version_unit"]},
                    {(row["boq_version"], row["unit"], row["quantity"])
                     for row in total_rows})
            else:
                amount_field = "recognized_vnd" if name == "claims" else "verified_vnd"
                self.assertEqual(
                    {(g["party_type"] or "", g["party_id"], str(g[amount_field]))
                     for g in section["totals"]["by_party"]},
                    {(row["party_type"], row["party_id"], row["amount_vnd"])
                     for row in total_rows})

        # --- empty period: headers, zero totals, no other project's rows --
        status, empty = self.report(manager, "2020-01-01", "2020-01-31")
        self.assertEqual(200, status, empty)
        for name in ("quantities", "acceptance", "claims", "payments"):
            self.assertEqual([], empty["sections"][name]["items"])
        self.assertEqual([], empty["sections"]["quantities"]["totals"]
                         ["by_boq_version_unit"])
        self.assertEqual([], empty["sections"]["acceptance"]["totals"]
                         ["by_boq_version_unit"])
        self.assertEqual(0, empty["sections"]["claims"]["totals"]["recognized_vnd"])
        self.assertEqual(0, empty["sections"]["payments"]["totals"]["verified_vnd"])
        status, payload = self.report(manager, "2020-01-01", "2020-01-31", fmt="csv")
        self.assertEqual(200, status, payload)
        rows = self.parse_csv(payload)
        # One fallback TOTAL row per empty section, scope still carried.
        self.assertEqual(4, len(rows))
        for name in ("quantities", "acceptance", "claims", "payments"):
            total_row = next(row for row in rows if row["section"] == name)
            self.assertEqual("TOTAL", total_row["key"])
            self.assertEqual("", total_row["work_item_id"])
            self.assertEqual(str(project_a), total_row["project_id"])
            self.assertEqual("reports-v3", total_row["export_version"])
        self.assertEqual("0.000", next(row for row in rows
                                       if row["section"] == "quantities")["quantity"])
        self.assertEqual("0", next(row for row in rows
                                   if row["section"] == "claims")["amount_vnd"])
        self.assertEqual("0", next(row for row in rows
                                   if row["section"] == "claims")["recognized_vnd"])

        # --- project B never leaks into project A's report ----------------
        b_reports = (f"/api/workspaces/{self.author['workspace']}/projects/{project_b}"
                     "/reports?from=2026-12-01&to=2026-12-31")
        status, foreign_report = self.http(b_user, "GET", b_reports)
        self.assertEqual(200, status, foreign_report)
        self.assertEqual([], foreign_report["sections"]["quantities"]["items"])
        self.assertEqual([], foreign_report["sections"]["claims"]["items"])
        status, _ = self.http(manager, "GET", b_reports)
        self.assertEqual(404, status)

    # --- A1/A4-adjacent fixtures -------------------------------------------
    def record_and_release(self, member, manager, day, quantity, unit="m3"):
        status, draft = self.http(member, "POST", self.quantities_path,
                                  self.record_payload(day, 1, quantity, unit))
        self.assertEqual(201, status, draft)
        status, released = self.http(manager, "POST", self.quantities_path, dict(
            action="release", key=str(uuid4()),
            measurement_id=draft["measurement_id"], expected_version=1,
            diary_revision=1, diary_approval_version=3, note=None))
        self.assertEqual(201, status, released)
        return draft["measurement_id"]

    def allocate_certify(self, manager, measurement, party_type, party,
                         agreement, line, quantity, decided_at):
        allocator, certifier = self.qs_callers()
        status, allocation = self.http(allocator, "POST", self.certifications_path, dict(
            action="allocate", key=str(uuid4()), measurement_id=measurement,
            party_type=party_type, party_id=party, agreement_id=agreement,
            line_id=line, quantity=quantity, note=None))
        self.assertEqual(201, status, allocation)
        return self.certify_at(certifier, allocation["allocation_id"], quantity, decided_at)

    def certify_at(self, manager, allocation_id, quantity, instant, *, key=None):
        payload = dict(action="certify", key=key or str(uuid4()),
                       allocation_id=str(allocation_id), allocation_version=1,
                       quantity=quantity, evidence=["biên bản nghiệm thu"], note=None)
        with self.fixture.fixed_audit_default("certification_certificates", "decided_at", instant):
            status, certificate = self.http(manager, "POST", self.certifications_path, payload)
        self.assertEqual(201, status, certificate)
        return certificate

    def certificate_audit_time(self, certificate):
        return self.db.execute(
            "SELECT decided_at FROM certification_certificates WHERE id=%s",
            (certificate["certificate_id"],)).fetchone()["decided_at"]

    def test_reports_two_units_two_parties_never_cross_total(self):
        """A1 card: 4 m3 + 3 kg installed, owner + subcontract acceptance.

        JSON, CSV (and the Node UI fixture) must keep units and parties
        apart: no 7.000 combined physical total, no 11.000 stage sum, and
        no claimed+paid money grand total.
        """
        manager = self.user(self.manager)
        member = self.user(self.author)
        version, ids = self.publish_boq(
            manager, boq_line("MONG"), boq_line("THEP", unit="kg", quantity="1000"))
        item_m3, item_kg = str(ids["MONG"]), str(ids["THEP"])
        task_m3 = schedule_item("Đổ bê tông móng", kind="task", boq_id=item_m3,
                                start="2026-12-01", finish="2026-12-31")
        task_kg = schedule_item("Lắp thép", kind="task", boq_id=item_kg,
                                start="2026-12-01", finish="2026-12-31")
        self.publish_schedule(manager, version, task_m3, task_kg)
        self.approved_day(member, manager, task_m3["id"], "2026-12-02")
        m3_measurement = self.record_and_release(member, manager, "2026-12-02", "4.000")
        self.approved_day(member, manager, task_kg["id"], "2026-12-03")
        kg_measurement = self.record_and_release(member, manager, "2026-12-03",
                                                 "3.000", unit="kg")
        party_o, agreement_o, line_o = self.counterparty(
            manager, "client", "Chủ đầu tư A", code="C1", kind="owner",
            boq_version=version, item_id=item_m3, quantity="4.000")
        cert_o = self.allocate_certify(manager, m3_measurement, "owner", party_o,
                                       agreement_o, line_o, "4.000",
                                       "2026-12-15T09:00:00+07:00")
        party_s, agreement_s, line_s = self.counterparty(
            manager, "subcontractor", "Nhà thầu phụ B", code="S1", kind="subcontract",
            boq_version=version, item_id=item_kg, quantity="1000", unit="kg",
            rate="2000")
        cert_s = self.allocate_certify(manager, kg_measurement, "subcontract",
                                       party_s, agreement_s, line_s, "3.000",
                                       "2026-12-15T09:30:00+07:00")
        claim_o = self.approved_claim(
            {"manager": manager, "party_id": party_o,
             "certificate_id": cert_o["certificate_id"]},
            4_000_000, decided_at="2026-12-15T10:00:00+07:00")
        self.recognize(manager, claim_o, recognized_at="2026-12-15T11:00:00+07:00")
        claim_s = self.approved_claim(
            {"manager": manager, "party_id": party_s,
             "certificate_id": cert_s["certificate_id"]},
            6_000, decided_at="2026-12-15T10:30:00+07:00",
            party_type="subcontract", party_id=party_s)
        self.recognize(manager, claim_s, recognized_at="2026-12-15T11:30:00+07:00")
        self.evidence(manager, party_o, 1_000_000, "UNC-TWO-1", "2026-12-10")

        status, report = self.report(manager, "2026-12-01", "2026-12-31")
        self.assertEqual(200, status, report)
        sections = report["sections"]
        self.assertEqual({(version, "m3", "4.000"), (version, "kg", "3.000")},
                         {(g["boq_version"], g["unit"], g["quantity"])
                          for g in sections["quantities"]["totals"]
                          ["by_boq_version_unit"]})
        self.assertEqual({4_000_000, 6_000},
                         {row["recognized_vnd"] for row in sections["claims"]["items"]})
        self.assertEqual({("owner", party_o, 4_000_000),
                          ("subcontract", party_s, 6_000)},
                         {(row["party_type"], row["party_id"], row["recognized_vnd"])
                          for row in sections["claims"]["totals"]["by_party"]})
        self.assertEqual(4_006_000, sections["claims"]["totals"]["outstanding_vnd"])
        self.assertEqual(1_000_000, sections["payments"]["totals"]["verified_vnd"])
        self.assertEqual({(version, "m3", "owner", str(agreement_o), 1),
                          (version, "kg", "subcontract", str(agreement_s), 1)},
                         {(row["boq_version"], row["unit"], row["party_type"],
                           row["agreement_id"], row["contract_version"])
                          for row in sections["acceptance"]["items"]})
        self.assertNotIn("quantity", report["totals"])
        self.assertNotIn("amount_vnd", report["totals"])

        status, payload = self.report(manager, "2026-12-01", "2026-12-31", fmt="csv")
        self.assertEqual(200, status, payload)
        rows = self.parse_csv(payload)
        physical = [row for row in rows if row["section"] in ("quantities", "acceptance")]
        self.assertNotIn("7.000", [row["quantity"] for row in physical])
        self.assertNotIn("11.000", [row["quantity"] for row in physical])
        self.assertEqual({("m3", "TOTAL", "4.000"), ("kg", "TOTAL", "3.000")},
                         {(row["unit"], row["key"], row["quantity"])
                          for row in rows if row["section"] == "quantities"
                          and row["key"] == "TOTAL"})
        claim_rows = [row for row in rows if row["section"] == "claims"
                      and row["key"] != "TOTAL"]
        self.assertEqual({"owner", "subcontract"},
                         {row["party_type"] for row in claim_rows})
        for row in rows:
            self.assertEqual(str(self.author["project"]), row["project_id"])
            self.assertEqual("reports-v3", row["export_version"])
            self.assertTrue(row["source_ids"], row)

    def test_reports_vietnam_month_year_boundaries_are_deterministic(self):
        """The fixture pins server defaults, not fields accepted from API clients."""
        setup = self.certified_basis()
        manager = setup["manager"]
        allocation_id = self.db.execute(
            "SELECT allocation_id FROM certification_certificates WHERE id=%s",
            (setup["certificate_id"],)).fetchone()["allocation_id"]
        key = str(uuid4())
        _, certifier = self.qs_callers()
        cert_dec = self.certify_at(certifier, allocation_id, "2.000",
                                   "2026-12-31T23:30:00+07:00", key=key)
        original = datetime(2026, 12, 31, 16, 30, tzinfo=timezone.utc)
        self.assertEqual(original, self.certificate_audit_time(cert_dec))
        self.assertEqual(original, datetime.fromisoformat(cert_dec["decided_at"]))
        replay = self.certify_at(certifier, allocation_id, "2.000",
                                 "2027-01-01T00:15:00+07:00", key=key)
        self.assertEqual(cert_dec, replay)
        self.assertEqual(original, self.certificate_audit_time(replay))
        audit_columns = (("certification_certificates", "decided_at"),
                         ("claim_decisions", "decided_at"),
                         ("payables", "recognized_at"))

        def column_is_writable(table, column):
            return self.runtime.execute(
                "SELECT has_column_privilege(%s, %s, 'INSERT') AS allowed",
                (table, column)).fetchone()["allowed"]

        for table, column in audit_columns:
            self.assertFalse(column_is_writable(table, column), (table, column))
            # Rehearse owner reconfiguration of a disposable schema with the
            # former column grants. Do not run application writes as that role.
            self.fixture.owner.execute(sql.SQL("GRANT INSERT ({}) ON TABLE {}.{} TO {}").format(
                sql.Identifier(column), sql.Identifier(self.fixture.schema),
                sql.Identifier(table), sql.Identifier(self.fixture.runtime_role)))
            self.assertTrue(column_is_writable(table, column), (table, column))
        self.fixture.configure()
        for table, column in audit_columns:
            self.assertFalse(column_is_writable(table, column), (table, column))
        claim_dec = self.approved_claim(
            setup, 30_000_000, decided_at="2026-12-31T23:45:00+07:00")
        self.recognize(manager, claim_dec,
                       recognized_at="2026-12-31T23:50:00+07:00")
        claim_jan = self.approved_claim(
            setup, 2_000_000, decided_at="2027-01-01T00:30:00+07:00",
            certificate_id=cert_dec["certificate_id"])
        self.recognize(manager, claim_jan,
                       recognized_at="2027-01-01T00:45:00+07:00")

        status, december = self.report(manager, "2026-12-01", "2026-12-31")
        self.assertEqual(200, status, december)
        dec_acceptance = {source for item in december["sections"]["acceptance"]["items"]
                          for source in item["source_ids"]}
        self.assertIn(cert_dec["certificate_id"], dec_acceptance)
        dec_claims = {item["key"] for item in december["sections"]["claims"]["items"]}
        self.assertEqual({claim_dec}, dec_claims)

        status, january = self.report(manager, "2027-01-01", "2027-01-31")
        self.assertEqual(200, status, january)
        jan_acceptance = {source for item in january["sections"]["acceptance"]["items"]
                          for source in item["source_ids"]}
        self.assertNotIn(cert_dec["certificate_id"], jan_acceptance)
        jan_claims = {item["key"] for item in january["sections"]["claims"]["items"]}
        self.assertEqual({claim_jan}, jan_claims)

        # Cash-flow dates expected claims by the approval decision too.
        december_cash = self.read_cashflow(manager, "2026-12-01", "2026-12-31")
        self.assertIn(claim_dec, {row["source_id"] for row in
                                  december_cash["expected_rows"]
                                  if row["kind"] == "claim"})
        self.assertNotIn(claim_jan, {row["source_id"] for row in
                                     december_cash["expected_rows"]
                                     if row["kind"] == "claim"})
        january_cash = self.read_cashflow(manager, "2027-01-01", "2027-01-31")
        self.assertIn(claim_jan, {row["source_id"] for row in
                                  january_cash["expected_rows"]
                                  if row["kind"] == "claim"})
        self.assertNotIn(claim_dec, {row["source_id"] for row in
                                     january_cash["expected_rows"]
                                     if row["kind"] == "claim"})

    def test_portfolio_and_report_pages_are_served(self):
        for asset, media, needle in (("/portfolio", "text/html", "Tổng quan danh mục"),
                                     ("/portfolio.js", "text/javascript", "portfolioBase"),
                                     ("/reports", "text/html", "Báo cáo khối lượng"),
                                     ("/reports.js", "text/javascript", "reportsBase")):
            with urlopen(self.primary + asset) as response:
                self.assertEqual(media + "; charset=utf-8",
                                 response.headers.get("Content-Type"))
                self.assertIn(needle, response.read().decode("utf-8"))
        index = (BASE / "index.html").read_text("utf-8")
        self.assertIn("open-portfolio", index)
        self.assertIn("open-reports", index)

    def test_invalid_queries_are_refused(self):
        manager = self.user(self.manager)
        self.assertEqual(400, self.http(
            manager, "GET", self.reports_path + "?from=2026-12-31&to=2026-12-01")[0])
        self.assertEqual(400, self.http(
            manager, "GET", self.reports_path + "?from=2026-13-01&to=2026-12-31")[0])
        self.assertEqual(400, self.http(
            manager, "GET", self.reports_path
            + "?from=2026-12-01&to=2026-12-31&format=xml")[0])
        self.assertEqual(400, self.http(
            manager, "GET", self.portfolio_path + "?as_of=2026-13-01")[0])
        self.assertEqual(404, self.http(
            manager, "GET", f"{self.portfolio_path}/alerts/not-an-alert")[0])


# The budget/cash-flow file owns those tests; this file reuses only its
# fixture helpers, so the inherited test methods are not collected twice.
for _inherited in [name for name in vars(BudgetCashflowTests) if name.startswith("test_")]:
    setattr(PortfolioReportsTests, _inherited, None)
del BudgetCashflowTests, _inherited
