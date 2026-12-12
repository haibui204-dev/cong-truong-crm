"""Disposable OD-6 pilot: PO creation, issue and incoming receipts only.

No allowance approval, cancellations, stock issue/return, launcher, or migration.
Prior synthetic orders are readable history, never eligible for pilot decisions
or command recovery. One listener and no out-of-band writers after intake.
"""
from dataclasses import dataclass
import re
from secrets import token_bytes
from types import MappingProxyType
from uuid import UUID, uuid4

from psycopg.conninfo import conninfo_to_dict

from foundation import stock, supply
from foundation.browser_app import App, DELIVERIES, PURCHASE_ORDERS, uuid
from foundation.material_requests import MaterialError, Scope
from test_postgres_browser_app import BrowserFixture
import test_postgres_stock as legacy_stock
import test_postgres_supply as legacy_supply


_ACTIONS = MappingProxyType({"orders": ("purchase_order", "issue"), "deliveries": ("receipt",)})
_CAPABILITIES = frozenset({"read", "recover", *_ACTIONS["orders"], *_ACTIONS["deliveries"]})


@dataclass(frozen=True)
class Principal:
    person: UUID
    capabilities: frozenset[str]

    def __post_init__(self):
        if (not isinstance(self.person, UUID) or type(self.capabilities) is not frozenset
                or not self.capabilities <= _CAPABILITIES):
            raise ValueError("Expected named synthetic Stores capabilities")


@dataclass(frozen=True, init=False)
class StoresPilot:
    workspace: UUID
    project: UUID
    principals: MappingProxyType
    prior_orders: frozenset[UUID]

    def __init__(self, workspace, project, principals, *, prior_orders):
        principals = dict(principals)
        if (not isinstance(workspace, UUID) or not isinstance(project, UUID) or not principals
                or any(not isinstance(k, UUID) or type(v) is not Principal
                       for k, v in principals.items())
                or type(prior_orders) is not frozenset
                or any(not isinstance(i, UUID) for i in prior_orders)):
            raise ValueError("Expected a single fixture project and explicit identities")
        object.__setattr__(self, "workspace", workspace)
        object.__setattr__(self, "project", project)
        object.__setattr__(self, "principals", MappingProxyType(principals))
        object.__setattr__(self, "prior_orders", prior_orders)

    def require(self, scope, capability):
        principal = self.principals.get(scope.actor)
        if principal is None or (scope.workspace, scope.project) != (self.workspace, self.project):
            raise MaterialError(404, "Outside the synthetic Stores pilot")
        if capability not in principal.capabilities:
            raise MaterialError(404 if capability == "recover" else 403,
                                "Synthetic Stores capability required")

    def require_command(self, scope, family, action):
        if action not in _ACTIONS[family]:
            raise MaterialError(403, "Unsupported pilot action")
        self.require(scope, action)

    def require_independent(self, scope, order, other_account):
        # Called under the PO row lock with the stored creator or issuer,
        # never a person asserted by the request body.
        actor = self.principals.get(scope.actor)
        other = self.principals.get(other_account)
        if (not isinstance(order, UUID) or order in self.prior_orders or actor is None
                or other is None or actor.person == other.person):
            raise MaterialError(403, "Independent synthetic Stores actor required")

    def owns(self, family, result):
        try:
            return (result["action"] in _ACTIONS[family]
                    and UUID(result["purchase_order_id"]) not in self.prior_orders)
        except (KeyError, TypeError, ValueError, AttributeError):
            return False


class SyntheticStoresApp(App):
    # Reuse App's static-page suppression; the actual API allowlist is below.
    _payables_api_only = True

    def __init__(self, dsn, schema, origin, cursor_key, *, pilot):
        match = re.fullmatch(r"crm_test_([0-9a-f]{32})", schema)
        parts = conninfo_to_dict(dsn)
        if (type(pilot) is not StoresPilot or not match or parts.get("host") != "127.0.0.1"
                or set(parts) - {"host", "port", "dbname", "user", "password"}
                or not re.fullmatch(r"[0-9]+", parts.get("port", ""))
                or parts.get("user") != f"crm_test_runtime_{match[1]}"):
            raise ValueError("Use an isolated loopback Stores fixture")
        super().__init__(dsn, schema, origin, cursor_key)
        self._pilot = pilot

    def api(self, env, method, path):
        if (path != "/api/session" and not re.fullmatch(PURCHASE_ORDERS, path)
                and not re.fullmatch(DELIVERIES, path)):
            raise MaterialError(404, "Outside the synthetic Stores pilot")
        return super().api(env, method, path)

    def _stores(self, db, identity, method, match, query, record, family, session_hash=None):
        scope = Scope(uuid(match[1]), uuid(match[2]), identity["id"])
        if record is not None and not match[3]:
            # Shared names (especially 'issue') cannot cross command families.
            change = supply.change if family == "orders" else stock.change
            return 201, change(db, scope, record, session_hash=session_hash, pilot=self._pilot), []
        self._pilot.require(scope, "recover" if match[3] else "read")
        read = super().supply_api if family == "orders" else super().stock_api
        response = read(db, identity, method, match, query, record, family, session_hash)
        if match[3] and not self._pilot.owns(family, response[1]):
            raise MaterialError(404, "Unknown Stores command")
        return response

    supply_api = stock_api = _stores


class StoresPilotTests(BrowserFixture):
    publish_boq = legacy_stock.StockTests.publish_boq
    create_supplier = legacy_stock.StockTests.create_supplier
    receipt_payload = legacy_stock.StockTests.receipt_payload
    order_payload = legacy_supply.SupplyTests.order_payload
    allowance_payload = legacy_supply.SupplyTests.allowance_payload

    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.counterparties_path = self.project_path + "/counterparties"
        self.orders = self.project_path + "/purchase-orders"
        self.deliveries = self.project_path + "/deliveries"
        self.creator = self.user(self.manager)
        self.issuer, issuer_id = self.independent_manager("issuer")
        self.receiver, receiver_id = self.independent_manager("receiver")
        self.creator_alias, ca = self.independent_manager("creator-alias")
        self.issuer_alias, ia = self.independent_manager("issuer-alias")
        self.reader, reader_id = self.independent_manager("reader")
        self.unlisted, _ = self.independent_manager("unlisted")
        creator, issuer = uuid4(), uuid4()
        self.principals = {
            self.manager["account"]: Principal(creator, _CAPABILITIES),
            ca: Principal(creator, frozenset({"issue"})),
            issuer_id: Principal(issuer, _CAPABILITIES),
            ia: Principal(issuer, frozenset({"receipt"})),
            receiver_id: Principal(uuid4(), frozenset({"receipt", "read", "recover"})),
            reader_id: Principal(uuid4(), frozenset({"read"})),
            self.author["account"]: Principal(uuid4(), _CAPABILITIES),
        }
        version, items = self.publish_boq(self.creator, legacy_supply.boq_line("MONG"))
        supplier = self.create_supplier(self.creator, "Synthetic supplier")
        self.order = self.order_payload(supplier["counterparty_id"], version=version,
                                        item=items["MONG"]["id"])
        self.site = dict(action="site", key=str(uuid4()), code="KHO-A", name="Kho A")
        self.site_id = self.post(self.creator, self.project_path + "/stock-sites",
                                 self.site)["site_id"]
        self.allowance = self.allowance_payload(version, items["MONG"]["id"])
        self.post(self.creator, self.project_path + "/allowances", self.allowance)

    def start_pilot(self):
        self.stack.close()
        workspace, project = self.author["workspace"], self.author["project"]
        rows = self.db.execute("""SELECT id FROM purchase_orders
            WHERE workspace_id=%s AND project_id=%s""", (workspace, project)).fetchall()
        pilot = StoresPilot(workspace, project, self.principals,
                            prior_orders=frozenset(row["id"] for row in rows))
        self.primary = self.start(SyntheticStoresApp(self.fixture.runtime_dsn,
            self.fixture.schema, "http://127.0.0.1:8765", token_bytes(32), pilot=pilot))
        self.principals.clear()  # Caller mutation must not change active assignments.

    def post(self, client, path, payload):
        status, result = self.http(client, "POST", path, payload)
        self.assertEqual(201, status, result)
        return result

    def issue(self, order):
        return dict(action="issue", key=str(uuid4()), purchase_order_id=order["purchase_order_id"],
                    expected_version=order["version"])

    def receive(self, order, quantity):
        return self.receipt_payload(order["purchase_order_id"], self.site_id, "2026-12-05",
                                    [(order["lines"][0]["line_id"], quantity)])

    def snapshot(self):
        return [self.db.execute(f"SELECT row_to_json(x)::text AS snapshot FROM {table} x ORDER BY 1"
                               ).fetchall()
                for table in ("purchase_orders", "purchase_order_lines", "supply_commands",
                              "supply_allowances", "supply_allowance_versions", "stock_commands",
                              "stock_sites", "delivery_receipts", "delivery_receipt_lines",
                              "stock_movements", "stock_balances")]

    def test_independent_issue_and_receive_exact_replays(self):
        self.start_pilot()
        draft = self.post(self.creator, self.orders, self.order)
        issue = self.issue(draft)
        before = self.snapshot()
        for actor in (self.creator, self.creator_alias, self.reader, self.receiver):
            self.assertEqual(403, self.http(actor, "POST", self.orders, issue)[0])
        self.assertEqual(before, self.snapshot())
        issued = self.post(self.issuer, self.orders, issue)
        six, four = self.receive(draft, "6.000"), self.receive(draft, "4.000")
        before = self.snapshot()
        for actor in (self.issuer, self.issuer_alias, self.reader):
            self.assertEqual(403, self.http(actor, "POST", self.deliveries, six)[0])
        self.assertEqual(before, self.snapshot())
        first = self.post(self.receiver, self.deliveries, six)
        self.assertEqual("4.000", first["lines"][0]["outstanding_quantity"])
        # OD-6 does not prohibit the creator from receiving an independently issued PO.
        last = self.post(self.creator, self.deliveries, four)
        self.assertEqual("0.000", last["lines"][0]["outstanding_quantity"])
        before = self.snapshot()
        for actor, path, payload, original in (
                (self.creator, self.orders, self.order, draft),
                (self.issuer, self.orders, issue, issued),
                (self.receiver, self.deliveries, six, first),
                (self.creator, self.deliveries, four, last)):
            self.assertEqual(original, self.post(actor, path, payload))
            route = path + "/commands/" + payload["key"]
            self.assertEqual((200, original), self.http(actor, "GET", route))
            self.assertEqual(404, self.http(self.reader, "GET", route)[0])
            other = self.issuer if actor == self.creator else self.creator
            self.assertEqual(404, self.http(other, "GET", route)[0])
        self.assertEqual(409, self.http(self.receiver, "POST", self.deliveries,
                                       self.receive(draft, "0.001"))[0])
        self.assertEqual(409, self.http(self.creator, "POST", self.orders,
                                       dict(self.order, code="PO-NEW"))[0])
        status, page = self.http(self.reader, "GET", self.orders)
        self.assertEqual(200, status)
        self.assertEqual("10.000", page["items"][0]["lines"][0]["received_quantity"])
        self.assertEqual(200, self.http(self.reader, "GET", self.deliveries)[0])
        self.assertEqual(before, self.snapshot())

    def test_history_does_not_become_pilot_authority(self):
        prior = self.post(self.creator, self.orders, self.order)
        issued = self.post(self.creator, self.orders, dict(self.order, key=str(uuid4()), code="PO-B"))
        decision = self.issue(issued)
        self.post(self.issuer, self.orders, decision)
        receipt = self.receive(issued, "1.000")
        self.post(self.receiver, self.deliveries, receipt)
        self.start_pilot()
        before = self.snapshot()
        for actor, path, payload in ((self.creator, self.orders, self.order),
                                     (self.issuer, self.orders, decision),
                                     (self.receiver, self.deliveries, receipt)):
            self.assertEqual(404, self.http(actor, "POST", path, payload)[0])
            self.assertEqual(404, self.http(actor, "GET", path + "/commands/" + payload["key"])[0])
        self.assertEqual(403, self.http(self.issuer, "POST", self.orders, self.issue(prior))[0])
        self.assertEqual(403, self.http(self.receiver, "POST", self.deliveries,
                                       self.receive(issued, "2.000"))[0])
        self.assertEqual(2, len(self.http(self.reader, "GET", self.orders)[1]["items"]))
        self.assertEqual(before, self.snapshot())

    def test_named_access_cannot_broaden_legacy_authority(self):
        self.start_pilot()
        member = self.user(self.author)
        before = self.snapshot()
        self.assertEqual(403, self.http(member, "POST", self.orders, self.order)[0])
        self.assertEqual(404, self.http(self.unlisted, "GET", self.orders)[0])
        self.assertEqual(404, self.http(self.unlisted, "POST", self.orders, self.order)[0])
        wrong = self.orders.replace(str(self.author["project"]), str(uuid4()))
        self.assertEqual(404, self.http(self.creator, "GET", wrong)[0])
        self.assertEqual(403, self.http(self.creator_alias, "GET", self.orders)[0])
        self.assertEqual(403, self.http(self.reader, "POST", self.orders, {"action": "issue"})[0])
        self.assertEqual(400, self.http(self.creator, "POST", self.orders, {"action": "issue"})[0])
        for path in ("/", "/supply", "/stock", self.project_path + "/allowances",
                     self.project_path + "/stock", self.project_path + "/stock-sites"):
            self.assertEqual(404, self.http(self.creator, "GET", path)[0])
        for path, payload in ((self.orders, self.allowance), (self.deliveries, self.site)):
            self.assertEqual(404, self.http(self.creator, "GET",
                                           path + "/commands/" + payload["key"])[0])
        for path, action in ((self.orders, "cancel"), (self.orders, "allowance"),
                             (self.deliveries, "issue"), (self.deliveries, "reverse"),
                             (self.deliveries, "site"), (self.deliveries, [])):
            self.assertEqual(403, self.http(self.creator, "POST", path, dict(action=action))[0])
        self.assertEqual(before, self.snapshot())
        self.post(self.creator, self.orders, self.order)
        before = self.snapshot()
        route = self.orders + "/commands/" + self.order["key"]
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.manager["account"],))
        self.assertEqual(404, self.http(self.creator, "GET", route)[0])
        self.assertEqual(404, self.http(self.creator, "POST", self.orders, self.order)[0])
        self.db.execute("DELETE FROM sandbox_sessions WHERE account_id=%s", (self.manager["account"],))
        self.assertEqual(401, self.http(self.creator, "GET", route)[0])
        self.assertEqual(401, self.http(self.creator, "POST", self.orders, self.order)[0])
        self.assertEqual(before, self.snapshot())
