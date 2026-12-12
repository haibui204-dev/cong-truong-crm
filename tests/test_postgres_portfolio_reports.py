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
from datetime import date
from decimal import Decimal
import csv
from io import StringIO
from pathlib import Path
from urllib.request import urlopen
from uuid import uuid4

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

    def portfolio(self, caller, as_of="2026-12-20"):
        status, result = self.http(caller, "GET", self.portfolio_path + f"?as_of={as_of}")
        self.assertEqual(200, status, result)
        return result

    def drill(self, caller, alert_id, as_of="2026-12-20"):
        status, result = self.http(
            caller, "GET", f"{self.portfolio_path}/alerts/{alert_id}?as_of={as_of}")
        self.assertEqual(200, status, result)
        return result

    def report(self, caller, date_from, date_to, fmt="json"):
        suffix = "&format=csv" if fmt == "csv" else ""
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
        status, allocation = self.http(
            manager, "POST", self.certifications_path, dict(
                action="allocate", key=str(uuid4()), measurement_id=draft["measurement_id"],
                party_type="owner", party_id=party_id, agreement_id=agreement_id,
                line_id=line_id, quantity="32.000", note=None))
        self.assertEqual(201, status, allocation)
        status, certificate = self.http(
            manager, "POST", self.certifications_path, dict(
                action="certify", key=str(uuid4()),
                allocation_id=allocation["allocation_id"], allocation_version=1,
                quantity="30.000", evidence=["biên bản nghiệm thu"], note=None))
        self.assertEqual(201, status, certificate)
        setup = {"manager": manager, "member": member, "party_id": party_id,
                 "agreement_id": agreement_id, "line_id": line_id,
                 "certificate_id": certificate["certificate_id"],
                 "boq_version": version, "item_id": item_id, "boq_ids": ids}
        claim_id = self.approved_claim(setup, 30_000_000)
        payable = self.recognize(manager, claim_id)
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

    def assert_section_sums(self, section, quantity=False):
        if quantity:
            total = sum((Decimal(item["quantity"]) for item in section["items"]),
                        Decimal(0))
            self.assertEqual(Decimal(section["totals"]["quantity"]), total)
            by_item = {}
            by_unit = {}
            for item in section["items"]:
                by_item[item["work_item_id"]] = (
                    by_item.get(item["work_item_id"], Decimal(0))
                    + Decimal(item["quantity"]))
                by_unit[item["unit"]] = by_unit.get(item["unit"], Decimal(0)) + Decimal(item["quantity"])
            self.assertEqual({row["work_item_id"]: Decimal(row["quantity"])
                              for row in section["by_work_item"]}, by_item)
            self.assertEqual({row["unit"]: Decimal(row["quantity"])
                              for row in section["by_unit"]}, by_unit)
            self.assertEqual(sum(by_item.values(), Decimal(0)), total)
            self.assertEqual(sum(by_unit.values(), Decimal(0)), total)
        else:
            self.assertEqual(section["totals"]["amount_vnd"],
                             sum(item["amount_vnd"] for item in section["items"]))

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
        self.assertEqual(15, detail["value_days"])  # 2026-12-05 -> 2026-12-20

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
        self.assertEqual(Decimal("45000000"), Decimal(detail["variance_vnd"]))
        self.assertEqual(55_000_000, detail["actual_vnd"])
        self.assertEqual(100_000_000, detail["budget_vnd"])
        self.assertEqual(55_000_000,
                         sum(row["amount_vnd"] for row in detail["sources"]))
        self.assertEqual(55_000_000, detail["source_total_vnd"])
        self.assertEqual(detail["budget_vnd"] - detail["source_total_vnd"],
                         detail["variance_vnd"])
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
        self.assert_section_sums(sections["claims"])
        self.assert_section_sums(sections["payments"])
        self.assertEqual(Decimal("32.000"),
                         Decimal(sections["quantities"]["totals"]["quantity"]))
        self.assertEqual(Decimal("30.000"),
                         Decimal(sections["acceptance"]["totals"]["quantity"]))
        self.assertEqual(30_000_000, sections["claims"]["totals"]["amount_vnd"])
        self.assertEqual(10_000_000, sections["payments"]["totals"]["amount_vnd"])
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
             "party_id", "quantity", "amount_vnd", "source_count"],
            list(rows[0].keys()))
        for name in ("quantities", "acceptance", "claims", "payments"):
            section = sections[name]
            section_rows = [row for row in rows if row["section"] == name]
            self.assertEqual(len(section["items"]) + 1, len(section_rows))
            for item, row in zip(section["items"], section_rows):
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
            total_row = section_rows[-1]
            self.assertEqual("TOTAL", total_row["key"])
            if name in ("quantities", "acceptance"):
                self.assertEqual(section["totals"]["quantity"], total_row["quantity"])
            else:
                self.assertEqual(str(section["totals"]["amount_vnd"]),
                                 total_row["amount_vnd"])

        # --- empty period: headers, zero totals, no other project's rows --
        status, empty = self.report(manager, "2020-01-01", "2020-01-31")
        self.assertEqual(200, status, empty)
        for name in ("quantities", "acceptance", "claims", "payments"):
            self.assertEqual([], empty["sections"][name]["items"])
        self.assertEqual("0.000", empty["sections"]["quantities"]["totals"]["quantity"])
        self.assertEqual("0.000", empty["sections"]["acceptance"]["totals"]["quantity"])
        self.assertEqual(0, empty["sections"]["claims"]["totals"]["amount_vnd"])
        self.assertEqual(0, empty["sections"]["payments"]["totals"]["amount_vnd"])
        status, payload = self.report(manager, "2020-01-01", "2020-01-31", fmt="csv")
        self.assertEqual(200, status, payload)
        rows = self.parse_csv(payload)
        self.assertEqual(4, len(rows))
        for name in ("quantities", "acceptance", "claims", "payments"):
            total_row = next(row for row in rows if row["section"] == name)
            self.assertEqual("TOTAL", total_row["key"])
            self.assertEqual("", total_row["work_item_id"])
        self.assertEqual("0.000", next(row for row in rows
                                       if row["section"] == "quantities")["quantity"])
        self.assertEqual("0", next(row for row in rows
                                   if row["section"] == "claims")["amount_vnd"])

        # --- project B never leaks into project A's report ----------------
        b_reports = (f"/api/workspaces/{self.author['workspace']}/projects/{project_b}"
                     "/reports?from=2026-12-01&to=2026-12-31")
        status, foreign_report = self.http(b_user, "GET", b_reports)
        self.assertEqual(200, status, foreign_report)
        self.assertEqual([], foreign_report["sections"]["quantities"]["items"])
        self.assertEqual([], foreign_report["sections"]["claims"]["items"])
        status, _ = self.http(manager, "GET", b_reports)
        self.assertEqual(404, status)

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
