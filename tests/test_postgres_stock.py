"""Rows 15-16: deliveries, receipts and site stock."""
from decimal import Decimal
from urllib.request import urlopen
from uuid import uuid4

from psycopg import errors

from foundation import stock
from foundation.material_requests import MaterialError, Scope
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture
from test_postgres_supply import boq_line


class StockTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.sites_path = self.project_path + "/stock-sites"
        self.deliveries_path = self.project_path + "/deliveries"
        self.stock_path = self.project_path + "/stock"
        self.orders_path = self.project_path + "/purchase-orders"
        self.counterparties_path = self.project_path + "/counterparties"

    # --- fixture helpers -------------------------------------------------
    def publish_boq(self, manager, *rows, base_version=0):
        status, receipt = self.http(manager, "POST", self.project_path + "/boq", dict(
            key=str(uuid4()), base_version=base_version, rows=list(rows)))
        self.assertEqual(201, status, receipt)
        status, detail = self.http(manager, "GET",
                                   f"{self.project_path}/boq/{receipt['version']}")
        self.assertEqual(200, status, detail)
        return receipt["version"], {row["code"]: row for row in detail["items"]}

    def create_supplier(self, manager, name):
        status, receipt = self.http(manager, "POST", self.counterparties_path, dict(
            action="counterparty", key=str(uuid4()), role="supplier", name=name,
            tax_code=None, contacts=[]))
        self.assertEqual(201, status, receipt)
        return receipt

    def create_order(self, manager, supplier, *, code=None, version=1, item=None,
                     unit="m3", quantity="10.000", price="1000"):
        payload = dict(action="purchase_order", key=str(uuid4()), supplier_id=supplier,
                       code=code or "PO-" + uuid4().hex[:8].upper(),
                       lines=[dict(boq_version=version, boq_item_id=item, unit=unit,
                                   ordered_quantity=quantity, unit_price_vnd=price)])
        return self.http(manager, "POST", self.orders_path, payload)

    def issue_order(self, manager, order_id, expected_version=1):
        return self.http(manager, "POST", self.orders_path, dict(
            action="issue", key=str(uuid4()), purchase_order_id=order_id,
            expected_version=expected_version))

    def other_manager(self, login):
        """Distinct manager account for OD-6 issuer/reverser actors."""
        client, account_id = self.independent_manager(login)
        return client, account_id

    def create_site(self, manager, code, name=None):
        return self.http(manager, "POST", self.sites_path, dict(
            action="site", key=str(uuid4()), code=code, name=name or "Kho " + code))

    def receipt_payload(self, order_id, site_id, day, lines, *, key=None):
        return dict(action="receipt", key=key or str(uuid4()), purchase_order_id=order_id,
                    site_id=site_id, received_on=day,
                    lines=[dict(order_line_id=line, quantity=quantity)
                           for line, quantity in lines])

    def record_receipt(self, client, order_id, site_id, day, lines, *, key=None):
        return self.http(client, "POST", self.deliveries_path,
                         self.receipt_payload(order_id, site_id, day, lines, key=key))

    def stock_change(self, client, payload):
        return self.http(client, "POST", self.stock_path, payload)

    def issue_payload(self, site_id, item, *, version=1, unit="m3", quantity="1.000",
                      day="2026-12-08", key=None):
        return dict(action="issue", key=key or str(uuid4()), site_id=site_id,
                    boq_version=version, boq_item_id=item, unit=unit,
                    quantity=quantity, occurred_on=day)

    def transfer_payload(self, source, target, item, *, version=1, unit="m3",
                         quantity="1.000", day="2026-12-08", key=None):
        return dict(action="transfer", key=key or str(uuid4()), from_site_id=source,
                    to_site_id=target, boq_version=version, boq_item_id=item,
                    unit=unit, quantity=quantity, occurred_on=day)

    def reverse_payload(self, movement, *, quantity="1.000", reason="Đảo bút toán",
                        day="2026-12-09", key=None):
        return dict(action="reverse", key=key or str(uuid4()), movement_id=movement,
                    quantity=quantity, reason=reason, occurred_on=day)

    def order_by_id(self, client, order_id):
        status, result = self.http(client, "GET", self.orders_path + "?limit=100")
        self.assertEqual(200, status, result)
        return next(row for row in result["items"]
                    if str(row["purchase_order_id"]) == str(order_id))

    def balances(self, client, suffix="?view=balances"):
        status, result = self.http(client, "GET", self.stock_path + suffix)
        self.assertEqual(200, status, result)
        return result

    def movements(self, client, suffix="?view=movements"):
        status, result = self.http(client, "GET", self.stock_path + suffix)
        self.assertEqual(200, status, result)
        return result

    def balance_for(self, client, site_id, item):
        for site in self.balances(client)["items"]:
            if str(site["site_id"]) == str(site_id):
                return next(line for line in site["lines"]
                            if str(line["boq_item_id"]) == str(item))
        raise AssertionError("site balance is missing")

    def assert_invariant(self, client):
        """Every site/line satisfies opening + movements = closing."""
        result = self.balances(client)
        for site in result["items"]:
            for line in site["lines"]:
                opening = Decimal(line["opening_quantity"])
                movement = Decimal(line["movement_quantity"])
                closing = Decimal(line["closing_quantity"])
                self.assertEqual(opening + movement, closing, (site["code"], line))
        return result

    # --- directive fixture: 10 -> 6+4 -> issue 7 -> return 2 => 5 --------
    def test_directive_receipts_issue_return_reconcile_stock(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"))
        item = items["MONG"]["id"]
        supplier = self.create_supplier(manager, "Công ty Vật liệu A")
        status, order = self.create_order(manager, supplier["counterparty_id"], version=version,
                                          item=item, quantity="10.000", price="1000")
        self.assertEqual(201, status, order)
        # OD-6 chain: manager creates, a second manager issues, manager
        # (creator, not issuer) receives, a distinct actor reverses.
        issuer, _ = self.other_manager("manager-issuer")
        self.assertEqual(403, self.issue_order(manager, order["purchase_order_id"])[0])
        self.assertEqual(201, self.issue_order(issuer, order["purchase_order_id"])[0])
        line_id = order["lines"][0]["line_id"]
        status, site = self.create_site(manager, "KHO-A", "Kho công trường A")
        self.assertEqual(201, status, site)
        # The issuer cannot receive their own issued order's goods.
        self.assertEqual(403, self.record_receipt(
            issuer, order["purchase_order_id"], site["site_id"], "2026-12-05",
            [(line_id, "1.000")])[0])
        self.assertEqual(0, self.db.execute(
            "SELECT count(*) AS n FROM stock_movements").fetchone()["n"])

        # Two partial deliveries against one order reconcile the remaining quantity.
        status, first = self.record_receipt(manager, order["purchase_order_id"],
                                            site["site_id"], "2026-12-05",
                                            [(line_id, "6.000")])
        self.assertEqual(201, status, first)
        self.assertEqual(("6.000", "4.000"),
                         (first["lines"][0]["received_quantity"],
                          first["lines"][0]["outstanding_quantity"]))
        status, second = self.record_receipt(manager, order["purchase_order_id"],
                                             site["site_id"], "2026-12-06",
                                             [(line_id, "4.000")])
        self.assertEqual(201, status, second)
        read = self.order_by_id(member, order["purchase_order_id"])
        self.assertEqual(("10.000", "10.000", "0.000", "m3"),
                         (read["lines"][0]["ordered_quantity"],
                          read["lines"][0]["received_quantity"],
                          read["lines"][0]["outstanding_quantity"], read["lines"][0]["unit"]))
        self.assertEqual("10.000", self.balance_for(
            member, site["site_id"], item)["closing_quantity"])

        # Issue 7 to the works, then return 2: closing = 10 - 7 + 2 = 5.
        status, issued = self.stock_change(manager, self.issue_payload(
            site["site_id"], item, version=version, quantity="7.000", day="2026-12-07"))
        self.assertEqual(201, status, issued)
        # OD-6 executor-distinct reversal: the original actor cannot reverse.
        self.assertEqual(403, self.stock_change(manager, self.reverse_payload(
            issued["movement_id"], quantity="2.000", reason="Tự đảo bút toán",
            day="2026-12-08"))[0])
        status, returned = self.stock_change(issuer, self.reverse_payload(
            issued["movement_id"], quantity="2.000", reason="Trả lại công trường",
            day="2026-12-08"))
        self.assertEqual(201, status, returned)
        self.assertEqual(1, len(returned["reverses_movement_ids"]))
        self.assertEqual(issued["movement_id"], returned["reverses_movement_ids"][0])

        line = self.balance_for(member, site["site_id"], item)
        self.assertEqual(("0.000", "5.000", "5.000", "m3"),
                         (line["opening_quantity"], line["movement_quantity"],
                          line["closing_quantity"], line["unit"]))
        self.assert_invariant(member)

        # The ledger keeps both receipts, the issue and the explicit reversal.
        ledger = self.movements(member)["items"]
        self.assertEqual(sorted([("receipt", 1, "6.000"), ("receipt", 1, "4.000"),
                                 ("issue", -1, "7.000"), ("reversal", 1, "2.000")]),
                         sorted([(row["kind"], row["direction"], row["quantity"])
                                 for row in ledger]))
        self.assertEqual({issued["movement_id"]}, {row["reverses_movement_id"] for row in ledger
                                                   if row["kind"] == "reversal"})
        self.assertEqual({"m3"}, {row["unit"] for row in ledger})
        # Deliveries stay readable with their order and site context.
        status, deliveries = self.http(member, "GET", self.deliveries_path)
        self.assertEqual(200, status, deliveries)
        self.assertEqual([("PN", 1), ("PN", 1)],
                         [(row["code"].split("-")[0], len(row["lines"]))
                          for row in deliveries["items"]])
        self.assertEqual({site["code"]}, {row["site_code"] for row in deliveries["items"]})

    # --- two partial deliveries, over-receipt and duplicate commands ----
    def test_two_partial_deliveries_reconcile_and_reject_over_receipt(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"))
        item = items["MONG"]["id"]
        supplier = self.create_supplier(manager, "Công ty Vật liệu A")
        status, order = self.create_order(manager, supplier["counterparty_id"], version=version,
                                          item=item, quantity="10.000")
        self.assertEqual(201, status, order)
        issuer, _ = self.other_manager("manager-issuer")
        self.assertEqual(201, self.issue_order(issuer, order["purchase_order_id"])[0])
        line_id = order["lines"][0]["line_id"]
        site = self.create_site(manager, "KHO-A")[1]

        payload = self.receipt_payload(order["purchase_order_id"], site["site_id"],
                                       "2026-12-05", [(line_id, "6.000")])
        status, first = self.http(manager, "POST", self.deliveries_path, payload)
        self.assertEqual(201, status, first)
        status, second = self.record_receipt(manager, order["purchase_order_id"],
                                             site["site_id"], "2026-12-06",
                                             [(line_id, "4.000")])
        self.assertEqual(201, status, second)
        self.assertEqual("0.000", self.order_by_id(
            member, order["purchase_order_id"])["lines"][0]["outstanding_quantity"])

        # Any further receipt is refused: remaining can never go negative.
        status, denied = self.record_receipt(manager, order["purchase_order_id"],
                                             site["site_id"], "2026-12-07",
                                             [(line_id, "0.001")])
        self.assertEqual(409, status, denied)
        self.assertEqual("10.000", self.order_by_id(
            member, order["purchase_order_id"])["lines"][0]["received_quantity"])

        # Same key and payload replays the stored receipt without a second post.
        before = (self.db.execute("SELECT count(*) AS n FROM delivery_receipts").fetchone()["n"],
                  self.db.execute("SELECT count(*) AS n FROM stock_movements").fetchone()["n"])
        status, replayed = self.http(manager, "POST", self.deliveries_path, payload)
        self.assertEqual(201, status, replayed)
        self.assertEqual(first, replayed)
        after = (self.db.execute("SELECT count(*) AS n FROM delivery_receipts").fetchone()["n"],
                 self.db.execute("SELECT count(*) AS n FROM stock_movements").fetchone()["n"])
        self.assertEqual(before, after)
        self.assertEqual("10.000", self.order_by_id(
            member, order["purchase_order_id"])["lines"][0]["received_quantity"])
        # A different payload under that key is a conflict, not another receipt.
        changed = dict(payload, lines=[dict(order_line_id=line_id, quantity="1.000")])
        self.assertEqual(409, self.http(manager, "POST", self.deliveries_path, changed)[0])
        self.assertEqual(after, (
            self.db.execute("SELECT count(*) AS n FROM delivery_receipts").fetchone()["n"],
            self.db.execute("SELECT count(*) AS n FROM stock_movements").fetchone()["n"]))
        self.assert_invariant(member)

    # --- command receipt lookup (browser reconciliation after a lost reply)
    def test_stock_command_status_returns_committed_receipt_only_to_its_actor(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"))
        item = items["MONG"]["id"]
        supplier = self.create_supplier(manager, "Công ty Vật liệu A")
        status, order = self.create_order(manager, supplier["counterparty_id"], version=version,
                                          item=item, quantity="10.000")
        self.assertEqual(201, status, order)
        issuer, _ = self.other_manager("manager-issuer")
        self.assertEqual(201, self.issue_order(issuer, order["purchase_order_id"])[0])
        site = self.create_site(manager, "KHO-A")[1]
        payload = self.receipt_payload(order["purchase_order_id"], site["site_id"],
                                       "2026-12-05", [(order["lines"][0]["line_id"], "6.000")])
        status, receipt = self.http(manager, "POST", self.deliveries_path, payload)
        self.assertEqual(201, status, receipt)
        commands_before = self.db.execute(
            "SELECT count(*) AS n FROM stock_commands").fetchone()["n"]
        # The browser can reconcile a lost POST reply by its original key.
        status, looked_up = self.http(manager, "GET",
                                      self.deliveries_path + "/commands/" + payload["key"])
        self.assertEqual((200, receipt), (status, looked_up))
        status, looked_up = self.http(manager, "GET", self.stock_path + "/commands/" + payload["key"])
        self.assertEqual((200, receipt), (status, looked_up))
        status, sites_lookup = self.http(manager, "GET",
                                         self.sites_path + "/commands/" + payload["key"])
        self.assertEqual((200, receipt), (status, sites_lookup))
        # Receipts are scoped to their actor: another project member, an
        # unknown key and a malformed key never resolve to this receipt.
        self.assertEqual(404, self.http(member, "GET",
                                        self.deliveries_path + "/commands/" + payload["key"])[0])
        self.assertEqual(404, self.http(manager, "GET",
                                        self.deliveries_path + "/commands/" + str(uuid4()))[0])
        self.assertEqual(400, self.http(manager, "GET",
                                        self.deliveries_path + "/commands/not-a-uuid")[0])
        self.assertEqual(400, self.http(manager, "GET",
                                        self.deliveries_path + "/commands/" + payload["key"] + "?x=1")[0])
        self.assertEqual(400, self.http(manager, "POST",
                                        self.deliveries_path + "/commands/" + payload["key"],
                                        payload)[0])
        # The lookup itself wrote nothing.
        self.assertEqual(commands_before, self.db.execute(
            "SELECT count(*) AS n FROM stock_commands").fetchone()["n"])

    # --- transfer keeps the project total; reversal references original -
    def test_transfer_keeps_project_total_and_reversal_references_original(self):
        manager = self.user(self.manager)
        member = self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"))
        item = items["MONG"]["id"]
        supplier = self.create_supplier(manager, "Công ty Vật liệu A")
        status, order = self.create_order(manager, supplier["counterparty_id"], version=version,
                                          item=item, quantity="10.000")
        self.assertEqual(201, status, order)
        issuer, _ = self.other_manager("manager-issuer")
        self.assertEqual(201, self.issue_order(issuer, order["purchase_order_id"])[0])
        first = self.create_site(manager, "KHO-A")
        second = self.create_site(manager, "KHO-B")
        self.assertEqual((201, 201), (first[0], second[0]))
        self.assertEqual(201, self.record_receipt(
            manager, order["purchase_order_id"], first[1]["site_id"], "2026-12-05",
            [(order["lines"][0]["line_id"], "10.000")])[0])

        status, transfer = self.stock_change(manager, self.transfer_payload(
            first[1]["site_id"], second[1]["site_id"], item, version=version,
            quantity="4.000", day="2026-12-06"))
        self.assertEqual(201, status, transfer)
        self.assertEqual(2, len(transfer["movement_ids"]))
        # Both legs carry the same transfer identity and opposite directions.
        legs = [row for row in self.movements(member)["items"]
                if row["kind"] == "transfer"]
        self.assertEqual({transfer["transfer_id"]}, {row["transfer_id"] for row in legs})
        self.assertEqual({-1, 1}, {row["direction"] for row in legs})
        self.assertEqual({Decimal("4.000")}, {Decimal(row["quantity"]) for row in legs})
        # Transfer keeps the project total: 6 + 4 = 10.
        a = self.balance_for(member, first[1]["site_id"], item)
        b = self.balance_for(member, second[1]["site_id"], item)
        self.assertEqual((("6.000", "4.000"), Decimal("10.000")),
                         ((a["closing_quantity"], b["closing_quantity"]),
                          Decimal(a["closing_quantity"]) + Decimal(b["closing_quantity"])))
        self.assert_invariant(member)

        # A partial reversal references the original legs and moves stock back.
        # OD-6: the transfer actor (manager) cannot reverse their own legs.
        outgoing = next(row for row in legs if row["direction"] == -1)
        self.assertEqual(403, self.stock_change(manager, self.reverse_payload(
            outgoing["movement_id"], quantity="1.500", reason="Tự đảo luân chuyển",
            day="2026-12-07"))[0])
        status, reversal = self.stock_change(issuer, self.reverse_payload(
            outgoing["movement_id"], quantity="1.500", reason="Hủy một phần luân chuyển",
            day="2026-12-07"))
        self.assertEqual(201, status, reversal)
        self.assertEqual(2, len(reversal["reversal_movement_ids"]))
        self.assertEqual({row["movement_id"] for row in legs},
                         set(reversal["reverses_movement_ids"]))
        a = self.balance_for(member, first[1]["site_id"], item)
        b = self.balance_for(member, second[1]["site_id"], item)
        self.assertEqual(("7.500", "2.500"),
                         (a["closing_quantity"], b["closing_quantity"]))
        reversals = [row for row in self.movements(member)["items"]
                     if row["kind"] == "reversal"]
        self.assertEqual({("Hủy một phần luân chuyển", "transfer")},
                         {(row["reason"], row["reverses_kind"]) for row in reversals})
        self.assertEqual({"1.500"}, {row["quantity"] for row in reversals})
        self.assert_invariant(member)

        # Reverse the remainder; the total stays 10 and a full reversal is final.
        status, remainder = self.stock_change(issuer, self.reverse_payload(
            outgoing["movement_id"], quantity="2.500", reason="Đảo hết luân chuyển",
            day="2026-12-08"))
        self.assertEqual(201, status, remainder)
        a = self.balance_for(member, first[1]["site_id"], item)
        b = self.balance_for(member, second[1]["site_id"], item)
        self.assertEqual(("10.000", "0.000"),
                         (a["closing_quantity"], b["closing_quantity"]))
        self.assertEqual(409, self.stock_change(issuer, self.reverse_payload(
            outgoing["movement_id"], quantity="0.500", reason="Đảo quá mức"))[0])
        self.assert_invariant(member)

        # Reversing a reversal is refused; the original movement is untouched.
        reversal_row = next(row for row in self.movements(member)["items"]
                            if row["kind"] == "reversal")
        self.assertEqual(409, self.stock_change(manager, self.reverse_payload(
            reversal_row["movement_id"], quantity="1.000", reason="Đảo ngược đảo"))[0])
        self.assertEqual(1, self.db.execute(
            "SELECT count(*) AS n FROM stock_movements WHERE id=%s",
            (outgoing["movement_id"],)).fetchone()["n"])

    # --- isolation, validation, bounded reads and schema guards ---------
    def test_stock_isolation_validation_bounded_pages_and_schema_guards(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"),
                                          boq_line("THEP", unit="kg", quantity="1000"))
        item = items["MONG"]["id"]
        supplier = self.create_supplier(manager, "Công ty Vật liệu A")
        status, draft = self.create_order(manager, supplier["counterparty_id"],
                                          version=version, item=item, quantity="10.000")
        self.assertEqual(201, status, draft)
        site = self.create_site(manager, "KHO-A")[1]
        line_id = draft["lines"][0]["line_id"]
        # A draft order cannot receive stock.
        self.assertEqual(409, self.record_receipt(
            manager, draft["purchase_order_id"], site["site_id"], "2026-12-05",
            [(line_id, "1.000")])[0])
        issuer, issuer_id = self.other_manager("manager-issuer")
        self.assertEqual(201, self.issue_order(issuer, draft["purchase_order_id"])[0])
        # OD-6 backstop: the issuer cannot receive by direct SQL either.
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute(
                    """INSERT INTO delivery_receipts
                       (workspace_id, project_id, id, purchase_order_id, site_id, code,
                        received_on, created_by)
                       VALUES (%s,%s,%s,%s,%s,'PN-DIRECT','2026-12-05',%s)""",
                    (self.author["workspace"], self.author["project"], uuid4(),
                     draft["purchase_order_id"], site["site_id"], issuer_id))

        # Validation happens before any row is written.
        for payload in (
                self.receipt_payload(draft["purchase_order_id"], str(uuid4()), "2026-12-05",
                                     [(line_id, "1.000")]),
                self.receipt_payload(draft["purchase_order_id"], site["site_id"], "2026-12-05",
                                     [(str(uuid4()), "1.000")]),
                self.receipt_payload(draft["purchase_order_id"], site["site_id"], "2026-13-05",
                                     [(line_id, "1.000")]),
                self.receipt_payload(draft["purchase_order_id"], site["site_id"], "2026-12-05",
                                     [(line_id, "11.000")]),
                self.receipt_payload(draft["purchase_order_id"], site["site_id"], "2026-12-05",
                                     [(line_id, "1.000"), (line_id, "2.000")])):
            status, result = self.http(manager, "POST", self.deliveries_path, payload)
            self.assertIn(status, (400, 404, 409), result)
        for payload in (
                self.issue_payload(str(uuid4()), item),
                self.issue_payload(site["site_id"], item, unit="kg"),
                self.issue_payload(site["site_id"], item, quantity="0.000"),
                self.issue_payload(site["site_id"], item, quantity="1.0001"),
                self.transfer_payload(site["site_id"], site["site_id"], item),
                self.reverse_payload(str(uuid4()), quantity="1.000"),
                self.reverse_payload(str(uuid4()), quantity="1.000", reason=""),
                dict(self.reverse_payload(str(uuid4())), reason=None)):
            status, result = self.stock_change(manager, payload)
            self.assertIn(status, (400, 404, 409), result)
        self.assertEqual(0, self.db.execute(
            "SELECT count(*) AS n FROM stock_movements").fetchone()["n"])
        self.assertEqual(0, self.db.execute(
            "SELECT count(*) AS n FROM delivery_receipts").fetchone()["n"])

        # Only a manager writes; a plain member is refused at the HTTP layer.
        self.assertEqual(403, self.stock_change(member, self.issue_payload(
            site["site_id"], item))[0])
        self.assertEqual(403, self.record_receipt(
            member, draft["purchase_order_id"], site["site_id"], "2026-12-05",
            [(line_id, "1.000")])[0])

        # Another project cannot see or receive against this project's order.
        outsider = self.user(self.outsider)
        self.assertEqual(404, self.http(outsider, "GET", self.stock_path + "?view=balances")[0])
        project_b = uuid4()
        with self.db.transaction():
            self.db.execute("INSERT INTO projects (workspace_id, id, name) VALUES (%s,%s,'Dự án B')",
                            (self.author["workspace"], project_b))
            self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                            (self.author["workspace"], project_b, self.manager["account"]))
        path_b = f"/api/workspaces/{self.author['workspace']}/projects/{project_b}"
        self.assertEqual(404, self.http(manager, "POST", path_b + "/deliveries",
                                        self.receipt_payload(
                                            draft["purchase_order_id"], site["site_id"],
                                            "2026-12-05", [(line_id, "1.000")]))[0])
        status, empty = self.http(manager, "GET", path_b + "/stock?view=balances")
        self.assertEqual((200, []), (status, empty["items"]))
        # Domain scopes are denied before any row is returned.
        crossing = Scope(self.author["workspace"], self.author["project"],
                         self.outsider["account"])
        with self.fixture.runtime() as db:
            for call in (lambda: stock.read(db, crossing, view="balances"),
                         lambda: stock.read(db, crossing, view="movements"),
                         lambda: stock.change(db, crossing,
                                              self.issue_payload(site["site_id"], item))):
                with self.assertRaises(MaterialError) as denied:
                    call()
                self.assertEqual(404, denied.exception.status, str(denied.exception))

        # Valid stock for the bounded-read checks below.
        self.assertEqual(201, self.record_receipt(
            manager, draft["purchase_order_id"], site["site_id"], "2026-12-05",
            [(line_id, "10.000")])[0])
        for code in ("KHO-B", "KHO-C"):
            self.assertEqual(201, self.create_site(manager, code)[0])
        collected, suffix = [], "?view=balances&limit=1"
        for _ in range(10):
            page = self.balances(member, suffix)
            self.assertEqual(1, len(page["items"]))
            collected.append(page["items"][0]["site_id"])
            if page["after"] is None:
                break
            suffix = f"?view=balances&limit=1&after={page['after']}"
        self.assertEqual(3, len(set(collected)))
        first = self.balances(member, "?view=balances&limit=1")
        self.assertIsNotNone(first["after"])
        # A cursor is bound to its view: using a balance cursor for movements fails.
        self.assertEqual(400, self.http(
            member, "GET", self.stock_path + f"?view=movements&after={first['after']}")[0])
        self.assertEqual(400, self.http(
            member, "GET", self.stock_path + f"?view=sites&after={first['after']}")[0])
        for suffix in ("?view=unknown", "?view=balances&limit=0", "?view=balances&limit=101",
                       "?other=1"):
            self.assertEqual(400, self.http(member, "GET", self.stock_path + suffix)[0])
        self.assertEqual(400, self.http(
            member, "GET", self.stock_path + "?view=balances&limit=1&limit=1")[0])
        self.assertEqual(400, self.http(member, "GET", self.sites_path + "?view=balances")[0])

        # The schema refuses a lone transfer leg, a rewrite of posted history and
        # a balance that does not equal the signed ledger sum.
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute(
                    """INSERT INTO stock_movements
                       (workspace_id, project_id, id, kind, direction, quantity, site_id,
                        boq_version, boq_item_id, unit, transfer_id, occurred_on, actor_id)
                       VALUES (%s,%s,%s,'transfer',-1,1.000,%s,%s,%s,'m3',%s,'2026-12-10',%s)""",
                    (self.author["workspace"], self.author["project"], uuid4(),
                     site["site_id"], version, item, uuid4(), self.manager["account"]))
        movement_id = self.db.execute(
            "SELECT id FROM stock_movements WHERE kind='issue' UNION ALL "
            "SELECT id FROM stock_movements WHERE kind='receipt' LIMIT 1").fetchone()["id"]
        # OD-6 backstop: the original actor cannot reverse by direct SQL.
        original = self.db.execute(
            "SELECT direction, site_id, boq_version, boq_item_id, unit, actor_id "
            "FROM stock_movements WHERE id=%s", (movement_id,)).fetchone()
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute(
                    """INSERT INTO stock_movements
                       (workspace_id, project_id, id, kind, direction, quantity, site_id,
                        boq_version, boq_item_id, unit, reverses_movement_id, reason,
                        occurred_on, actor_id)
                       VALUES (%s,%s,%s,'reversal',%s,1.000,%s,%s,%s,%s,%s,'Tự đảo trực tiếp',
                               '2026-12-10',%s)""",
                    (self.author["workspace"], self.author["project"], uuid4(),
                     -original["direction"], original["site_id"], original["boq_version"],
                     original["boq_item_id"], original["unit"], movement_id,
                     original["actor_id"]))
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("UPDATE stock_movements SET quantity=1.000 WHERE id=%s",
                                (movement_id,))
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("DELETE FROM stock_movements WHERE id=%s", (movement_id,))
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute(
                    "UPDATE stock_balances SET movement_quantity=movement_quantity+1")

        # The minimal UI is served by the same loopback application.
        with urlopen(self.primary + "/stock", timeout=10) as response:
            body = response.read()
            self.assertEqual(200, response.status)
        self.assertIn("Kho công trường".encode(), body)
        self.assertIn(b"/stock.js", body)
