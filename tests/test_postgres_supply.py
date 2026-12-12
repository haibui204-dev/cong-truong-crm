"""Rows 13-14: material allowances and purchase orders."""
from decimal import Decimal
from urllib.request import urlopen
from uuid import uuid4

from psycopg import errors

from foundation import supply
from foundation.material_requests import MaterialError, Scope
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture


def boq_line(code, *, unit="m3", quantity="10.125", rate="1000"):
    return dict(code=code, parent_code="", name="Hạng mục " + code, unit=unit,
                quantity=quantity, rate_vnd=rate)


def schedule_item(title, *, boq_id, start="2026-12-01", finish="2026-12-31"):
    return dict(id=str(uuid4()), title=title, kind="task", boq_item_id=boq_id,
                predecessor_ids=[], start_on=start, finish_on=finish)


class SupplyTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.allowances_path = self.project_path + "/allowances"
        self.orders_path = self.project_path + "/purchase-orders"
        self.counterparties_path = self.project_path + "/counterparties"
        self.schedule_path = self.project_path + "/schedule"
        self.diary_path = self.project_path + "/diary"
        self.quantities_path = self.project_path + "/quantities"

    # --- fixture helpers -------------------------------------------------
    def publish_boq(self, manager, *rows, base_version=0):
        status, receipt = self.http(manager, "POST", self.project_path + "/boq", dict(
            key=str(uuid4()), base_version=base_version, rows=list(rows)))
        self.assertEqual(201, status, receipt)
        status, detail = self.http(manager, "GET",
                                   f"{self.project_path}/boq/{receipt['version']}")
        self.assertEqual(200, status, detail)
        return receipt["version"], {row["code"]: row for row in detail["items"]}

    def publish_schedule(self, manager, version, *items):
        status, receipt = self.http(manager, "POST", self.schedule_path, dict(
            key=str(uuid4()), base_revision=0, boq_version=version, items=list(items)))
        self.assertEqual(201, status, receipt)
        return receipt

    def released_quantity(self, member, manager, item_id, day, quantity, unit="m3"):
        """Drive the Slice C path: approved diary, recorded and released measurement."""
        status, receipt = self.http(member, "POST", self.diary_path, dict(
            action="save", key=str(uuid4()), diary_date=day, base_revision=0, version=0,
            schedule_item_id=item_id, crew="Tổ móng A", work_done="Thi công hạng mục",
            weather="sunny", temperature_c=28, conditions_note=None, labor=[], materials=[]))
        self.assertEqual(201, status, receipt)
        status, receipt = self.http(member, "POST", self.diary_path, dict(
            action="submit", key=str(uuid4()), diary_date=day, revision=1, version=1))
        self.assertEqual(200, status, receipt)
        status, receipt = self.http(manager, "POST", self.diary_path, dict(
            action="approve", key=str(uuid4()), diary_date=day, revision=1,
            version=receipt["version"], note="Đã đối chiếu hiện trường"))
        self.assertEqual(200, status, receipt)
        status, receipt = self.http(member, "POST", self.quantities_path, dict(
            action="record", key=str(uuid4()), diary_date=day, diary_revision=1,
            quantity=quantity, unit=unit, crew="Tổ móng A", location="Trục A",
            evidence=["ảnh hiện trường"]))
        self.assertEqual(201, status, receipt)
        status, released = self.http(manager, "POST", self.quantities_path, dict(
            action="release", key=str(uuid4()), measurement_id=receipt["measurement_id"],
            expected_version=1, diary_revision=1, diary_approval_version=3, note=None))
        self.assertEqual(201, status, released)
        return released

    def create_supplier(self, manager, name, role="supplier"):
        status, receipt = self.http(manager, "POST", self.counterparties_path, dict(
            action="counterparty", key=str(uuid4()), role=role, name=name, tax_code=None,
            contacts=[]))
        self.assertEqual(201, status, receipt)
        return receipt

    def allowance_payload(self, version, item, *, unit="m3", limit="5.000"):
        return dict(action="allowance", key=str(uuid4()), boq_version=version,
                    boq_item_id=item, unit=unit, limit_quantity=limit)

    def create_allowance(self, manager, version, item, **kwargs):
        return self.http(manager, "POST", self.allowances_path,
                         self.allowance_payload(version, item, **kwargs))

    def revise_allowance(self, manager, allowance, *, expected_version=1, limit="8.000",
                         reason="Điều chỉnh định mức"):
        return self.http(manager, "POST", self.allowances_path, dict(
            action="revise_allowance", key=str(uuid4()), allowance_id=allowance,
            expected_version=expected_version, limit_quantity=limit, reason=reason))

    def approver(self, login="manager-approver"):
        """Distinct manager account for OD-6 allowance approval / PO issue."""
        client, _ = self.independent_manager(login)
        return client

    def approve_allowance(self, client, allowance_id, version, *, key=None):
        return self.http(client, "POST", self.allowances_path, dict(
            action="approve_allowance", key=key or str(uuid4()),
            allowance_id=allowance_id, version=version))

    def order_payload(self, supplier, *, code=None, version=1, item=None, unit="m3",
                      quantity="10.000", price="1000"):
        return dict(action="purchase_order", key=str(uuid4()), supplier_id=supplier,
                    code=code or "PO-" + uuid4().hex[:8].upper(),
                    lines=[dict(boq_version=version, boq_item_id=item, unit=unit,
                                ordered_quantity=quantity, unit_price_vnd=price)])

    def create_order(self, manager, supplier, **kwargs):
        return self.http(manager, "POST", self.orders_path,
                         self.order_payload(supplier, **kwargs))

    def list_allowances(self, client, suffix=""):
        return self.http(client, "GET", self.allowances_path + suffix)

    def list_orders(self, client, suffix=""):
        return self.http(client, "GET", self.orders_path + suffix)

    def allowance_by_item(self, client, item_id):
        status, result = self.list_allowances(client, "?limit=100")
        self.assertEqual(200, status, result)
        return next(row for row in result["items"]
                    if str(row["boq_item_id"]) == str(item_id))

    def order_by_id(self, client, order_id):
        status, result = self.list_orders(client, "?limit=100")
        self.assertEqual(200, status, result)
        return next(row for row in result["items"]
                    if str(row["purchase_order_id"]) == str(order_id))

    # --- row 13 fixture --------------------------------------------------
    def test_allowance_breach_is_flagged_and_revision_keeps_prior_terms(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"),
                                          boq_line("THEP", unit="kg", quantity="1000"))
        item = schedule_item("Đổ bê tông móng", boq_id=items["MONG"]["id"])
        self.publish_schedule(manager, version, item)
        # Six released installed units against a limit of five: over by one.
        self.released_quantity(member, manager, item["id"], "2026-12-08", "6.000")

        status, allowance = self.create_allowance(manager, version, items["MONG"]["id"],
                                                  limit="5.000")
        self.assertEqual(201, status, allowance)
        self.assertEqual((1, "5.000", "m3", "pending"),
                         (allowance["version"], allowance["limit_quantity"], allowance["unit"],
                          allowance["status"]))
        self.assertEqual(str(self.manager["account"]), allowance["proposed_by"])
        self.assertIsNone(allowance["approved_by"])
        # OD-6: a pending proposal is visible but non-effective -- no
        # judgement until a different manager approves it.
        row = self.allowance_by_item(member, items["MONG"]["id"])
        self.assertEqual((None, 1, "pending", "pending_approval", False, None),
                         (row["effective_version"], row["pending_version"],
                          row["approval_status"], row["status"], row["over_limit"],
                          row["remaining_quantity"]))
        approver = self.approver()
        commands_before = self.db.execute(
            "SELECT count(*) AS n FROM supply_commands").fetchone()["n"]
        self.assertEqual(403, self.approve_allowance(
            manager, allowance["allowance_id"], 1)[0])
        self.assertEqual(403, self.approve_allowance(
            member, allowance["allowance_id"], 1)[0])
        self.assertEqual(commands_before, self.db.execute(
            "SELECT count(*) AS n FROM supply_commands").fetchone()["n"])
        self.assertEqual("pending", self.db.execute(
            "SELECT status FROM supply_allowance_versions WHERE version=1"
        ).fetchone()["status"])
        approve_payload = dict(action="approve_allowance", key=str(uuid4()),
                               allowance_id=allowance["allowance_id"], version=1)
        status, approved = self.http(approver, "POST", self.allowances_path, approve_payload)
        self.assertEqual(201, status, approved)
        self.assertEqual(("approved", 1), (approved["status"], approved["version"]))
        # Exact replay of the committed approval returns its stored receipt.
        self.assertEqual((201, approved),
                         self.http(approver, "POST", self.allowances_path, approve_payload))
        self.assertEqual(409, self.approve_allowance(
            approver, allowance["allowance_id"], 1)[0])
        row = self.allowance_by_item(member, items["MONG"]["id"])
        self.assertEqual(("5.000", "6.000", "6.000", "0.000", "-1.000", True, "over_limit"),
                         (row["limit_quantity"], row["consumption"]["installed_quantity"],
                          row["consumption"]["total_quantity"],
                          row["consumption"]["stock_issued_quantity"],
                          row["remaining_quantity"], row["over_limit"], row["status"]))
        self.assertEqual((1, None, "approved"), (row["effective_version"],
                         row["pending_version"], row["approval_status"]))
        # Bases are explicit and separate (A2): the limit is judged on the
        # installed basis; net stock issued is reported alongside, not added.
        self.assertEqual("installed", row["consumption"]["basis"])
        self.assertEqual("net_issues_minus_issue_reversals",
                         row["consumption"]["stock_issued_basis"])
        # The breach is a computed flag, not a clamp: raising the limit clears
        # it, but only once the revision is approved; the pending revision
        # leaves the approved limit effective and cannot stack.
        revise_payload = dict(action="revise_allowance", key=str(uuid4()),
                              allowance_id=allowance["allowance_id"], expected_version=1,
                              limit_quantity="8.000",
                              reason="Bổ sung khối lượng theo phụ lục")
        status, revision = self.http(manager, "POST", self.allowances_path, revise_payload)
        self.assertEqual(201, status, revision)
        self.assertEqual((2, 1, "8.000", "m3", "pending"),
                         (revision["version"], revision["supersedes_version"],
                          revision["limit_quantity"], revision["unit"], revision["status"]))
        row = self.allowance_by_item(member, items["MONG"]["id"])
        self.assertEqual(("5.000", 1, 2, "8.000", True, "over_limit"),
                         (row["limit_quantity"], row["effective_version"],
                          row["pending_version"], row["pending_limit_quantity"],
                          row["over_limit"], row["status"]))
        self.assertEqual(409, self.revise_allowance(
            manager, allowance["allowance_id"], expected_version=2, limit="9.000")[0])
        self.assertEqual(403, self.approve_allowance(
            manager, allowance["allowance_id"], 2)[0])
        status, approved2 = self.approve_allowance(approver, allowance["allowance_id"], 2)
        self.assertEqual(201, status, approved2)
        row = self.allowance_by_item(member, items["MONG"]["id"])
        self.assertEqual(("8.000", "6.000", "2.000", False, "within_limit"),
                         (row["limit_quantity"], row["consumption"]["installed_quantity"],
                          row["remaining_quantity"], row["over_limit"], row["status"]))
        # Prior terms are preserved in the history, including the operator reason.
        self.assertEqual([(1, "5.000", None, "Quản lý A", "approved"),
                          (2, "8.000", "Bổ sung khối lượng theo phụ lục", "Quản lý A", "approved")],
                         [(entry["version"], entry["limit_quantity"], entry["reason"],
                           entry["actor"], entry["status"]) for entry in row["history"]])
        self.assertFalse(row["history_truncated"])

        # A stale revision is refused without a write; the stored command replays.
        stale = dict(revise_payload, key=str(uuid4()), expected_version=1,
                     limit_quantity="9.000", reason="Phiên bản cũ")
        self.assertEqual(409, self.http(manager, "POST", self.allowances_path, stale)[0])
        self.assertEqual(2, self.db.execute(
            "SELECT count(*) AS n FROM supply_allowance_versions").fetchone()["n"])
        # The exact same key and payload replays the original receipt, no third version.
        status, replayed = self.http(manager, "POST", self.allowances_path, revise_payload)
        self.assertEqual(201, status, replayed)
        self.assertEqual({key: revision[key] for key in revision}, replayed)
        # A different payload under that key is a conflict, not another version.
        changed = dict(revise_payload, limit_quantity="7.000")
        self.assertEqual(409, self.http(manager, "POST", self.allowances_path, changed)[0])
        self.assertEqual(2, self.db.execute(
            "SELECT count(*) AS n FROM supply_allowance_versions").fetchone()["n"])

        # OD-6: a plain member may *propose* but never approve; an outsider
        # is denied entirely.
        status, proposed = self.create_allowance(
            member, version, items["THEP"]["id"], unit="kg", limit="1.000")
        self.assertEqual(201, status, proposed)
        self.assertEqual("pending", proposed["status"])
        self.assertEqual(403, self.approve_allowance(
            member, proposed["allowance_id"], 1)[0])
        outsider = self.user(self.outsider)
        self.assertEqual(404, self.list_allowances(outsider)[0])

        # A duplicate allowance for the same BoQ line is a reloadable conflict.
        self.assertEqual(409, self.create_allowance(
            manager, version, items["MONG"]["id"], limit="5.000")[0])

    # --- row 14 fixture --------------------------------------------------
    def test_issued_order_shows_outstanding_until_receipts_arrive(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"),
                                          boq_line("THEP", unit="kg", quantity="1000"))
        supplier = self.create_supplier(manager, "Công ty Vật liệu A")
        status, order = self.create_order(
            manager, supplier["counterparty_id"], version=version,
            item=items["MONG"]["id"], quantity="10.000", price="1000")
        self.assertEqual(201, status, order)
        self.assertEqual(("draft", 1, "10.000", "0.000", "10.000"),
                         (order["state"], order["version"],
                          order["lines"][0]["ordered_quantity"],
                          order["lines"][0]["received_quantity"],
                          order["lines"][0]["outstanding_quantity"]))
        # OD-6: the creator cannot issue their own order (403, no write).
        issuer = self.approver("manager-issuer")
        self.assertEqual(403, self.http(manager, "POST", self.orders_path, dict(
            action="issue", key=str(uuid4()),
            purchase_order_id=order["purchase_order_id"], expected_version=1))[0])
        self.assertEqual(1, self.db.execute(
            "SELECT version FROM purchase_orders WHERE id=%s",
            (order["purchase_order_id"],)).fetchone()["version"])
        issue_payload = dict(action="issue", key=str(uuid4()),
                             purchase_order_id=order["purchase_order_id"],
                             expected_version=1)
        status, issued = self.http(issuer, "POST", self.orders_path, issue_payload)
        self.assertEqual(201, status, issued)
        self.assertEqual(("issued", 2), (issued["state"], issued["version"]))
        read = self.order_by_id(member, order["purchase_order_id"])
        self.assertEqual(("issued", "10.000", "0.000", "10.000", "m3", 1000, 10000),
                         (read["state"], read["lines"][0]["ordered_quantity"],
                          read["lines"][0]["received_quantity"],
                          read["lines"][0]["outstanding_quantity"], read["lines"][0]["unit"],
                          read["lines"][0]["unit_price_vnd"],
                          read["lines"][0]["amount_vnd"]))
        self.assertEqual("Công ty Vật liệu A", read["supplier_name"])

        # Replay and conflict semantics: same key+payload replays, changed payload 409.
        status, replayed = self.http(issuer, "POST", self.orders_path, issue_payload)
        self.assertEqual(201, status, replayed)
        self.assertEqual(issued, replayed)
        self.assertEqual(409, self.http(issuer, "POST", self.orders_path,
                                        dict(issue_payload, expected_version=2))[0])
        self.assertEqual(2, self.db.execute(
            "SELECT version FROM purchase_orders WHERE id=%s",
            (order["purchase_order_id"],)).fetchone()["version"])

        # Browser reconciliation: the committed receipt is readable by its
        # actor under the original key on either supply base, and by nobody else.
        commands_before = self.db.execute(
            "SELECT count(*) AS n FROM supply_commands").fetchone()["n"]
        status, looked_up = self.http(issuer, "GET",
                                      self.orders_path + "/commands/" + issue_payload["key"])
        self.assertEqual((200, issued), (status, looked_up))
        status, looked_up = self.http(issuer, "GET",
                                      self.allowances_path + "/commands/" + issue_payload["key"])
        self.assertEqual((200, issued), (status, looked_up))
        self.assertEqual(404, self.http(member, "GET",
                                        self.orders_path + "/commands/" + issue_payload["key"])[0])
        self.assertEqual(404, self.http(manager, "GET",
                                        self.orders_path + "/commands/" + issue_payload["key"])[0])
        self.assertEqual(404, self.http(issuer, "GET",
                                        self.orders_path + "/commands/" + str(uuid4()))[0])
        self.assertEqual(400, self.http(issuer, "GET",
                                        self.orders_path + "/commands/not-a-uuid")[0])
        self.assertEqual(400, self.http(issuer, "GET", self.orders_path
                                        + "/commands/" + issue_payload["key"] + "?x=1")[0])
        self.assertEqual(400, self.http(issuer, "POST", self.orders_path
                                        + "/commands/" + issue_payload["key"], issue_payload)[0])
        self.assertEqual(commands_before, self.db.execute(
            "SELECT count(*) AS n FROM supply_commands").fetchone()["n"])

        # Slice S4-003 will record deliveries by raising received_quantity; the
        # outstanding delivery already reconciles without a receipt table.
        self.db.execute("UPDATE purchase_order_lines SET received_quantity=4.000"
                        " WHERE order_id=%s", (order["purchase_order_id"],))
        read = self.order_by_id(member, order["purchase_order_id"])
        self.assertEqual(("10.000", "4.000", "6.000"),
                         (read["lines"][0]["ordered_quantity"],
                          read["lines"][0]["received_quantity"],
                          read["lines"][0]["outstanding_quantity"]))
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("UPDATE purchase_order_lines SET received_quantity=11.000"
                                " WHERE order_id=%s", (order["purchase_order_id"],))

        # OD-6: the issuer cannot cancel their own issuance; the creator
        # (independent of the issuer) may. Cancelling keeps line history.
        self.assertEqual(403, self.http(issuer, "POST", self.orders_path, dict(
            action="cancel", key=str(uuid4()),
            purchase_order_id=order["purchase_order_id"], expected_version=2,
            reason="Người phát hành tự hủy"))[0])
        status, cancelled = self.http(manager, "POST", self.orders_path, dict(
            action="cancel", key=str(uuid4()),
            purchase_order_id=order["purchase_order_id"], expected_version=2,
            reason="Nhà cung cấp không giao được"))
        self.assertEqual(201, status, cancelled)
        self.assertEqual(("cancelled", 3), (cancelled["state"], cancelled["version"]))
        read = self.order_by_id(member, order["purchase_order_id"])
        self.assertEqual(("cancelled", "Nhà cung cấp không giao được", 1),
                         (read["state"], read["cancel_reason"], len(read["lines"])))
        self.assertEqual(("4.000", "6.000"),
                         (read["lines"][0]["received_quantity"],
                          read["lines"][0]["outstanding_quantity"]))
        self.assertEqual(409, self.http(issuer, "POST", self.orders_path, dict(
            action="issue", key=str(uuid4()),
            purchase_order_id=order["purchase_order_id"], expected_version=3))[0])
        self.assertEqual(409, self.http(manager, "POST", self.orders_path, dict(
            action="cancel", key=str(uuid4()),
            purchase_order_id=order["purchase_order_id"], expected_version=3,
            reason="Hủy lần hai"))[0])

        # Only a manager writes; a plain member and an outsider cannot.
        self.assertEqual(403, self.create_order(
            member, supplier["counterparty_id"], version=version,
            item=items["THEP"]["id"], unit="kg", quantity="1.000", price="1000")[0])
        outsider = self.user(self.outsider)
        self.assertEqual(404, self.list_orders(outsider)[0])
        self.assertEqual(404, self.http(outsider, "POST", self.orders_path,
                                        self.order_payload(
                                            supplier["counterparty_id"], version=version,
                                            item=items["MONG"]["id"]))[0])

    # --- validation, isolation and bounded reads -----------------------
    def test_cross_project_denial_validation_and_bounded_pages(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"),
                                          boq_line("THEP", unit="kg", quantity="1000"),
                                          boq_line("SON", unit="m2", quantity="5.000"))
        client = self.create_supplier(manager, "Chủ đầu tư X", role="client")
        supplier = self.create_supplier(manager, "Công ty Vật liệu A")

        # Supplier role, BoQ pin and unit must match before any row is written.
        for payload in (
                self.order_payload(client["counterparty_id"], version=version,
                                   item=items["MONG"]["id"]),
                self.order_payload(supplier["counterparty_id"], version=version,
                                   item=items["MONG"]["id"], unit="kg"),
                self.order_payload(supplier["counterparty_id"], version=version,
                                   item=str(uuid4())),
                self.order_payload(supplier["counterparty_id"], version=99,
                                   item=items["MONG"]["id"])):
            status, result = self.http(manager, "POST", self.orders_path, payload)
            self.assertIn(status, (400, 409), result)
        self.assertEqual(0, self.db.execute(
            "SELECT count(*) AS n FROM purchase_orders").fetchone()["n"])
        for payload in (self.allowance_payload(version, items["MONG"]["id"], unit="kg"),
                        self.allowance_payload(version, str(uuid4())),
                        self.allowance_payload(version, items["MONG"]["id"], limit="1.0001"),
                        self.allowance_payload(version, items["MONG"]["id"], limit="-1.000")):
            status, result = self.http(manager, "POST", self.allowances_path, payload)
            self.assertIn(status, (400, 409), result)
        self.assertEqual(0, self.db.execute(
            "SELECT count(*) AS n FROM supply_allowances").fetchone()["n"])
        # A direct insert that bypasses the revision rules is stopped by the schema.
        allowance = self.create_allowance(manager, version, items["MONG"]["id"])[1]
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute(
                    """INSERT INTO supply_allowance_versions
                       (workspace_id, project_id, allowance_id, version, supersedes_version,
                        boq_version, boq_item_id, unit, limit_quantity, actor_id,
                        status, proposed_by)
                       VALUES (%s,%s,%s,2,NULL,%s,%s,'m3',9.000,%s,'pending',%s)""",
                    (self.author["workspace"], self.author["project"],
                     allowance["allowance_id"], version, items["MONG"]["id"],
                     self.manager["account"], self.manager["account"]))
        # OD-6 backstop: the proposer cannot approve their own pending
        # version by direct SQL either.
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute(
                    """UPDATE supply_allowance_versions
                       SET status='approved', approved_by=%s, approved_at=clock_timestamp()
                       WHERE allowance_id=%s AND version=1""",
                    (self.manager["account"], allowance["allowance_id"]))
        # A direct order-state change that skips the issue decision is refused,
        # as is an issue by the order's own creator.
        order = self.create_order(manager, supplier["counterparty_id"], version=version,
                                  item=items["MONG"]["id"])[1]
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute("UPDATE purchase_orders SET state='issued', version=2"
                                " WHERE id=%s", (order["purchase_order_id"],))
        with self.assertRaises(errors.CheckViolation):
            with self.db.transaction():
                self.db.execute(
                    """UPDATE purchase_orders
                       SET state='issued', version=2, issued_by=%s, issued_at=clock_timestamp()
                       WHERE id=%s""",
                    (self.manager["account"], order["purchase_order_id"]))

        # The same organization can supply another project; rows never leak across.
        project_b = uuid4()
        with self.db.transaction():
            self.db.execute(
                "INSERT INTO projects (workspace_id, id, name) VALUES (%s,%s,'Dự án B')",
                (self.author["workspace"], project_b))
            self.db.execute(
                "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                (self.author["workspace"], project_b, self.manager["account"]))
        path_b = f"/api/workspaces/{self.author['workspace']}/projects/{project_b}"
        status, supplier_b = self.http(manager, "POST", path_b + "/counterparties", dict(
            action="counterparty", key=str(uuid4()), role="supplier",
            name="Công ty Vật liệu A", tax_code=None, contacts=[]))
        self.assertEqual(201, status, supplier_b)
        self.assertEqual(supplier["organization_id"], supplier_b["organization_id"])
        self.assertEqual(404, self.http(manager, "POST", path_b + "/purchase-orders",
                                        self.order_payload(
                                            supplier["counterparty_id"], version=version,
                                            item=items["MONG"]["id"]))[0])
        status, listed = self.list_orders(member, "?limit=100")
        self.assertEqual([order["purchase_order_id"]],
                         [str(row["purchase_order_id"]) for row in listed["items"]])

        # Domain scopes are denied before any row is returned, like the other slices.
        crossing = Scope(self.author["workspace"], self.author["project"],
                         self.outsider["account"])
        with self.fixture.runtime() as db:
            for call in (lambda: supply.read(db, crossing, view="allowances"),
                         lambda: supply.read(db, crossing, view="orders"),
                         lambda: supply.change(db, crossing,
                                               self.allowance_payload(
                                                   version, items["MONG"]["id"]))):
                with self.assertRaises(MaterialError) as denied:
                    call()
                self.assertEqual(404, denied.exception.status, str(denied.exception))

        # Lists are bounded, one distinct row per page, and cursors are view-bound.
        # MONG already has an allowance; two more lines make three distinct rows.
        for code in ("THEP", "SON"):
            status, created = self.create_allowance(manager, version, items[code]["id"],
                                                    unit={"MONG": "m3", "THEP": "kg",
                                                          "SON": "m2"}[code])
            self.assertEqual(201, status, created)
        collected, suffix = [], "?limit=1"
        for _ in range(10):
            status, page = self.list_allowances(member, suffix)
            self.assertEqual(200, status, page)
            self.assertEqual(1, len(page["items"]))
            collected.append(page["items"][0]["allowance_id"])
            if page["after"] is None:
                break
            suffix = f"?limit=1&after={page['after']}"
        self.assertEqual(3, len(set(collected)))
        status, first = self.list_allowances(member, "?limit=1")
        self.assertEqual(200, status, first)
        self.assertIsNotNone(first["after"])
        self.assertEqual(400, self.http(
            member, "GET", self.orders_path + f"?limit=1&after={first['after']}")[0])
        for suffix in ("?limit=0", "?limit=101", "?limit=abc", "?other=1"):
            status, _ = self.list_allowances(member, suffix)
            self.assertEqual(400, status, suffix)
        self.assertEqual(400, self.http(member, "GET",
                                        self.allowances_path + "?limit=1&limit=1")[0])

        # The minimal UI is served by the same loopback application.
        with urlopen(self.primary + "/supply", timeout=10) as response:
            body = response.read()
            self.assertEqual(200, response.status)
        self.assertIn("Định mức vật tư".encode(), body)
        self.assertIn(b"/supply.js", body)
