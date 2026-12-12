"""One-project, disposable Payables pilot, exercised through loopback HTTP.

Ordinary Preview listeners only bootstrap reference rows and stop before the
pilot starts. No migration, launcher option, live data or payment instruction.
"""
from dataclasses import dataclass
from http.cookiejar import CookieJar
import re
from secrets import token_bytes, token_urlsafe
from types import MappingProxyType
from urllib.request import HTTPCookieProcessor, build_opener
from uuid import UUID, uuid4

from psycopg.conninfo import conninfo_to_dict

from foundation.browser_app import App, PAYABLES, password_verifier
from foundation.material_requests import MaterialError
from test_postgres_browser_app import BrowserFixture
import test_postgres_payables as legacy_payables


_ACTIONS = MappingProxyType({"recognize": "recognize", "evidence": "verify",
                             "allocate": "allocate"})
_CAPABILITIES = frozenset({"read", "receipt", *_ACTIONS.values()})


@dataclass(frozen=True)
class Principal:
    person: UUID
    capabilities: frozenset[str]

    def __post_init__(self):
        if (not isinstance(self.person, UUID)
                or type(self.capabilities) is not frozenset
                or not self.capabilities <= _CAPABILITIES):
            raise ValueError("Supply named synthetic people and Payables capabilities")


@dataclass(frozen=True, init=False)
class PayablesPilot:
    workspace: UUID
    project: UUID
    principals: MappingProxyType

    def __init__(self, workspace, project, principals):
        principals = dict(principals)
        if (not isinstance(workspace, UUID) or not isinstance(project, UUID) or not principals
                or any(not isinstance(k, UUID) or type(v) is not Principal
                       for k, v in principals.items())):
            raise ValueError("Supply explicit fixture project and account identities")
        object.__setattr__(self, "workspace", workspace)
        object.__setattr__(self, "project", project)
        object.__setattr__(self, "principals", MappingProxyType(principals))

    def visible(self, scope):
        principal = self.principals.get(scope.actor)
        if principal is None or (scope.workspace, scope.project) != (self.workspace, self.project):
            raise MaterialError(404, "Outside the synthetic Payables pilot")
        return principal

    def require(self, scope, capability):
        principal = self.visible(scope)
        if capability not in principal.capabilities:
            status = 404 if capability == "receipt" else 403
            raise MaterialError(status, "Synthetic Payables capability required")
        return principal

    def require_command(self, scope, action):
        self.require(scope, _ACTIONS.get(action))

    def require_allocator(self, scope, related_account):
        allocator = self.require(scope, "allocate")
        source = self.principals.get(related_account)
        if source is None or source.person == allocator.person:
            raise MaterialError(403, "Independent synthetic Payables allocator required")

    def owns(self, action):
        return action in _ACTIONS


class SyntheticPayablesApp(App):
    """Fixture-only explicit adapter; the shipped App never constructs it."""

    _payables_api_only = True

    def __init__(self, dsn, schema, origin, cursor_key, *, pilot):
        match = re.fullmatch(r"crm_test_([0-9a-f]{32})", schema)
        parts = conninfo_to_dict(dsn)
        if (type(pilot) is not PayablesPilot or not match or parts.get("host") != "127.0.0.1"
                or set(parts) - {"host", "port", "dbname", "user", "password"}
                or not re.fullmatch(r"[0-9]+", parts.get("port", ""))
                or parts.get("user") != f"crm_test_runtime_{match[1]}"):
            raise ValueError("Use the explicit isolated loopback Payables fixture")
        super().__init__(dsn, schema, origin, cursor_key)
        self._pilot = pilot

    def api(self, env, method, path):
        if path != "/api/session" and not re.fullmatch(PAYABLES, path):
            raise MaterialError(404, "Outside the synthetic Payables pilot")
        return super().api(env, method, path)

    def payables_api(self, db, identity, method, match, query, record, session_hash=None):
        return super().payables_api(db, identity, method, match, query, record,
                                    session_hash=session_hash, pilot=self._pilot)


class PayablesPilotTests(BrowserFixture):
    # Reuse synthetic reference-data setup, not the legacy Payables test cases.
    publish_boq = legacy_payables.PayablesTests.publish_boq
    publish_schedule = legacy_payables.PayablesTests.publish_schedule
    setup_work = legacy_payables.PayablesTests.setup_work
    diary_day = legacy_payables.PayablesTests.diary_day
    approved_day = legacy_payables.PayablesTests.approved_day
    record_payload = legacy_payables.PayablesTests.record_payload
    record = legacy_payables.PayablesTests.record
    release = legacy_payables.PayablesTests.release
    released_measurement = legacy_payables.PayablesTests.released_measurement
    counterparty = legacy_payables.PayablesTests.counterparty
    qs_callers = legacy_payables.PayablesTests.qs_callers
    setup_basis = legacy_payables.PayablesTests.setup_basis
    create_payload = legacy_payables.PayablesTests.create_payload
    post_claim = legacy_payables.PayablesTests.post_claim
    approved_claim = legacy_payables.PayablesTests.approved_claim
    recognize_payload = legacy_payables.PayablesTests.recognize_payload
    evidence_payload = legacy_payables.PayablesTests.evidence_payload
    allocate_payload = legacy_payables.PayablesTests.allocate_payload

    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.quantities_path = self.project_path + "/quantities"
        self.certifications_path = self.project_path + "/certifications"
        self.claims_path = self.project_path + "/claims"
        self.payables_path = self.project_path + "/payables"

    def switch_to_pilot(self, principals):
        self.stack.close()
        pilot = PayablesPilot(self.author["workspace"], self.author["project"], principals)
        self.origin = self.start(SyntheticPayablesApp(self.fixture.runtime_dsn,
            self.fixture.schema, "http://127.0.0.1:8765", token_bytes(32), pilot=pilot))

    def actor(self, label):
        account, salt, password = uuid4(), token_bytes(16), token_urlsafe(18)
        self.db.execute("INSERT INTO accounts VALUES (%s)", (account,))
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                        (self.author["workspace"], self.author["project"], account))
        self.db.execute("""INSERT INTO sandbox_credentials
            (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
            (account, label, "Synthetic Payables actor", salt,
             password_verifier(password, salt)))
        return {"account": account, "login": label, "password": password}

    def login(self, actor):
        client = build_opener(HTTPCookieProcessor(CookieJar()))
        self.assertEqual(200, self.operation(client, "POST", "/api/session",
            {"login": actor["login"], "password": actor["password"]})[0])
        return client

    def operation(self, client, method, path, payload=None):
        return self.http(client, method, path, payload, base=self.origin)

    def post(self, client, payload):
        return self.operation(client, "POST", self.payables_path, payload)

    def receipt(self, client, key):
        return self.operation(client, "GET", f"{self.payables_path}/commands/{key}")

    def snapshot(self):
        # Exact rows, not mere counts, including any prior receipts/evidence.
        result = []
        for table in ("payables", "payment_evidence", "payable_allocations",
                      "payable_adjustments", "commercial_commands"):
            result.append(self.db.execute(
                f"SELECT row_to_json(x)::text AS snapshot FROM {table} x ORDER BY 1"
            ).fetchall())
        return result

    def test_aliases_and_mixed_batch_deny_atomically_at_one_dong(self):
        basis = self.setup_basis()
        first, second = (self.approved_claim(basis, 10_000_000) for _ in range(2))
        rec, rec_alias, ver, ver_alias, other = (self.actor(label) for label in
            ("recognizer", "recognizer-alias", "verifier", "verifier-alias", "independent"))
        rec_person, ver_person = uuid4(), uuid4()
        self.switch_to_pilot({
            rec["account"]: Principal(rec_person, frozenset({"recognize", "receipt"})),
            rec_alias["account"]: Principal(rec_person, frozenset({"allocate", "receipt"})),
            ver["account"]: Principal(ver_person, frozenset({"verify", "receipt"})),
            ver_alias["account"]: Principal(ver_person, frozenset({"allocate", "receipt"})),
            other["account"]: Principal(uuid4(), frozenset({"recognize", "allocate", "receipt"})),
        })
        recognizer, recognition_alias, verifier, verification_alias, independent = (
            self.login(a) for a in (rec, rec_alias, ver, ver_alias, other))
        first_status, first_pos = self.post(recognizer, self.recognize_payload(first))
        second_status, second_pos = self.post(independent, self.recognize_payload(second))
        status, evidence = self.post(verifier,
            self.evidence_payload(basis["party_id"], 10_000_000, "SYNTHETIC-01"))
        self.assertEqual((201, 201, 201), (first_status, second_status, status),
                         (first_pos, second_pos, evidence))
        self.assertEqual(str(rec["account"]), first_pos["recognized_by"])
        self.assertEqual(str(ver["account"]), evidence["verified_by"])
        payable_a, payable_b = first_pos["payable_id"], second_pos["payable_id"]
        source = evidence["evidence_id"]
        before = self.snapshot()
        mixed = self.allocate_payload(source, payable_b, 1)
        mixed["allocations"].append({"payable_id": payable_a, "amount_vnd": 1})
        for actor, payload in (
                (recognition_alias, self.allocate_payload(source, payable_a, 1)),
                (verification_alias, self.allocate_payload(source, payable_a, 1)),
                (recognition_alias, mixed)):
            with self.subTest(key=payload["key"]):
                self.assertEqual(403, self.post(actor, payload)[0])
                self.assertEqual(404, self.receipt(actor, payload["key"])[0])
                self.assertEqual(before, self.snapshot())
        valid = self.allocate_payload(source, payable_a, 1)
        status, result = self.post(independent, valid)
        self.assertEqual(201, status, result)
        self.assertEqual((1, 9_999_999), (result["allocated_vnd"], result["unallocated_vnd"]))
        committed = self.snapshot()
        self.assertEqual((201, result), self.post(independent, valid))
        self.assertEqual((200, result), self.receipt(independent, valid["key"]))
        self.assertEqual(404, self.receipt(recognition_alias, valid["key"])[0])
        changed = {**valid, "allocations": [{"payable_id": payable_a, "amount_vnd": 2}]}
        self.assertEqual(409, self.post(independent, changed)[0])
        self.assertEqual(committed, self.snapshot())
        self.assertEqual(200, self.operation(independent, "DELETE", "/api/session")[0])
        self.assertEqual(401, self.post(independent, valid)[0])
        self.assertEqual(401, self.receipt(independent, valid["key"])[0])
        independent = self.login(other)
        self.assertEqual((200, result), self.receipt(independent, valid["key"]))
        self.db.execute("""DELETE FROM project_members
                            WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                        (self.author["workspace"], self.author["project"], other["account"]))
        self.assertEqual(404, self.post(independent, valid)[0])
        self.assertEqual(404, self.receipt(independent, valid["key"])[0])
        self.assertEqual(committed, self.snapshot())

    def test_scope_sensitive_read_unknown_history_and_adjustments(self):
        basis = self.setup_basis()
        claim = self.approved_claim(basis, 10_000_000)
        legacy_manager = basis["manager"]
        owner = self.manager
        unlisted, operator, outsider = (self.actor(label) for label in
                                         ("old-verifier", "named-operator", "generic"))
        ordinary = lambda caller, body: self.http(caller, "POST", self.payables_path, body)
        status, payable = ordinary(legacy_manager, self.recognize_payload(claim))
        self.assertEqual(201, status, payable)
        status, ordinary_evidence = ordinary(legacy_manager,
            self.evidence_payload(basis["party_id"], 100, "SYNTHETIC-LEGACY"))
        self.assertEqual(201, status, ordinary_evidence)
        # Ordinary (post-022) paths remain available with their existing
        # account-based separation. Independent proposal/approval is not
        # exposed by the isolated pilot at all.
        ordinary_allocator = self.user(operator)
        ordinary_request = self.allocate_payload(ordinary_evidence["evidence_id"],
                                                  payable["payable_id"], 1)
        self.assertEqual(403, ordinary(legacy_manager, ordinary_request)[0])
        status, ordinary_allocation = ordinary(ordinary_allocator, ordinary_request)
        self.assertEqual(201, status, ordinary_allocation)
        proposal = {"action": "propose_adjustment", "key": str(uuid4()),
                    "payable_id": payable["payable_id"], "delta_vnd": -1,
                    "reason": "Synthetic standard adjustment"}
        pstatus, adjustment = ordinary(legacy_manager, proposal)
        self.assertEqual(201, pstatus, adjustment)
        approval = {"action": "approve_adjustment", "key": str(uuid4()),
                    "adjustment_id": adjustment["adjustment_id"]}
        self.assertEqual(403, ordinary(legacy_manager, approval)[0])
        astatus, changed = ordinary(ordinary_allocator, approval)
        self.assertEqual(201, astatus, changed)
        self.assertEqual("approved", changed["status"])
        status, unidentified = ordinary(self.user(unlisted),
            self.evidence_payload(basis["party_id"], 100, "SYNTHETIC-UNMAPPED"))
        self.assertEqual(201, status, unidentified)
        other_receipt = str(uuid4())
        status, draft = self.post_claim(legacy_manager, self.create_payload(
            basis["party_id"], 1, basis["certificate_id"], key=other_receipt))
        self.assertEqual(201, status, draft)
        self.switch_to_pilot({
            owner["account"]: Principal(uuid4(), frozenset({"read", "receipt"})),
            operator["account"]: Principal(uuid4(), frozenset({"allocate"})),
        })
        reader, allocator, generic = (self.login(a) for a in (owner, operator, outsider))
        status, page = self.operation(reader, "GET", self.payables_path)
        self.assertEqual(200, status, page)
        self.assertIn("SYNTHETIC-LEGACY", {item["reference"] for item in page["evidence"]})
        # Explicitly named read may see existing synthetic ledger history.
        # This is independent of whether adjustment commands/receipts exist
        # on the pilot surface.
        status, detail = self.operation(reader, "GET",
                                        f"{self.payables_path}/{payable['payable_id']}")
        self.assertEqual(200, status, detail)
        self.assertEqual([proposal["reason"]], [row["reason"] for row in detail["adjustments"]])
        self.assertEqual(403, self.operation(allocator, "GET", self.payables_path)[0])
        self.assertEqual(403, self.operation(allocator, "GET",
            f"{self.payables_path}/{payable['payable_id']}")[0])
        self.assertEqual(404, self.operation(generic, "GET", self.payables_path)[0])
        outside = self.payables_path.replace(str(self.author["project"]), str(uuid4()))
        for path in (outside, self.claims_path, self.project_path + "/reports", "/payables"):
            self.assertEqual(404, self.operation(reader, "GET", path)[0])
        self.assertEqual(404, self.receipt(reader, other_receipt)[0])
        self.assertEqual(404, self.receipt(reader, proposal["key"])[0])
        self.assertEqual(403, self.post(reader, proposal)[0])
        before = self.snapshot()
        unknown = self.allocate_payload(unidentified["evidence_id"], payable["payable_id"], 1)
        self.assertEqual(403, self.post(allocator, unknown)[0])
        self.assertEqual(404, self.receipt(allocator, unknown["key"])[0])
        for action in ("adjust", "propose_adjustment", "approve_adjustment"):
            key = str(uuid4())
            for payload in ({"action": action, "key": key}, {"action": action},
                            {"action": action, "key": ["invalid"]}):
                with self.subTest(action=action, key=payload.get("key")):
                    self.assertEqual(403, self.post(reader, payload)[0])
            self.assertEqual(404, self.receipt(reader, key)[0])
            self.assertEqual(404, self.post(generic, {"action": action})[0])
            self.assertEqual(401, self.post(build_opener(), {"action": action})[0])
        self.assertEqual(before, self.snapshot())
