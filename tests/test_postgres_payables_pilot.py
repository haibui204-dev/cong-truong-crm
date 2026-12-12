"""One-project, disposable Payables pilot, exercised through loopback HTTP.

Ordinary Preview listeners only bootstrap reference rows and stop before the
pilot starts. No migration, launcher option, live data or payment instruction.
"""
from dataclasses import dataclass
from datetime import datetime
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


_ADJUSTMENT_ACTIONS = frozenset({"propose_adjustment", "approve_adjustment"})
_ACTIONS = MappingProxyType({"recognize": "recognize", "evidence": "verify",
                             "allocate": "allocate", "propose_adjustment": "adjust_propose",
                             "approve_adjustment": "adjust_approve"})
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
    prior_adjustments: frozenset[UUID]

    def __init__(self, workspace, project, principals, *, prior_adjustments):
        principals = dict(principals)
        if (not isinstance(workspace, UUID) or not isinstance(project, UUID) or not principals
                or any(not isinstance(k, UUID) or type(v) is not Principal
                       for k, v in principals.items())
                or type(prior_adjustments) is not frozenset
                or any(not isinstance(i, UUID) for i in prior_adjustments)):
            raise ValueError("Supply explicit fixture project and account identities")
        object.__setattr__(self, "workspace", workspace)
        object.__setattr__(self, "project", project)
        object.__setattr__(self, "principals", MappingProxyType(principals))
        object.__setattr__(self, "prior_adjustments", prior_adjustments)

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
        self.require(scope, _ACTIONS.get(action) if isinstance(action, str) else None)

    def _require_independent(self, scope, capability, participants):
        actor = self.require(scope, capability)
        for account in participants:
            source = self.principals.get(account)
            if source is None or source.person == actor.person:
                raise MaterialError(403, "Independent synthetic Payables actor required")

    def require_allocator(self, scope, related_account):
        self._require_independent(scope, "allocate", (related_account,))

    def preexisting_at_start(self, adjustment_id):
        return adjustment_id in self.prior_adjustments

    def require_adjustment_review(self, scope, adjustment_id, participants):
        if not isinstance(adjustment_id, UUID) or self.preexisting_at_start(adjustment_id):
            raise MaterialError(403, "Pilot approval requires a new synthetic proposal")
        self._require_independent(scope, "adjust_approve", participants)

    def owns(self, action, result):
        if action not in _ACTIONS:
            return False
        if action in _ADJUSTMENT_ACTIONS:
            try:
                return not self.preexisting_at_start(UUID(result["adjustment_id"]))
            except (KeyError, TypeError, ValueError, AttributeError):
                return False
        return True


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
        workspace, project = self.author["workspace"], self.author["project"]
        # Trusted fixture intake after both bootstrap listeners stop. No other
        # listener or out-of-band writer may create adjustments on this schema
        # once the single synthetic listener starts. This is fixture provenance,
        # not a persistent or production approval attestation.
        earlier = self.db.execute("""SELECT id FROM payable_adjustments
                                      WHERE workspace_id=%s AND project_id=%s""",
                                  (workspace, project)).fetchall()
        pilot = PayablesPilot(workspace, project, principals,
                              prior_adjustments=frozenset(row["id"] for row in earlier))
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
        # Visibility alone is not proof of pilot review or a write capability.
        status, detail = self.operation(reader, "GET",
                                        f"{self.payables_path}/{payable['payable_id']}")
        self.assertEqual(200, status, detail)
        self.assertEqual([proposal["reason"]], [row["reason"] for row in detail["adjustments"]])
        self.assertEqual([True], [row["preexisting_at_start"] for row in detail["adjustments"]])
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

    def test_independent_two_step_adjustment_and_stale_balance(self):
        basis = self.setup_basis()
        claim = self.approved_claim(basis, 100)
        rec, rec_alias, prop, prop_alias, app, hidden = (self.actor(label) for label in
            ("adjust-recognizer", "adjust-recognizer-alias", "adjust-proposer",
             "adjust-proposer-alias", "adjust-approver", "adjust-hidden"))
        rec_person, prop_person = uuid4(), uuid4()
        self.switch_to_pilot({
            rec["account"]: Principal(rec_person, frozenset({"recognize"})),
            rec_alias["account"]: Principal(rec_person, frozenset({"adjust_approve", "receipt"})),
            prop["account"]: Principal(prop_person,
                frozenset({"adjust_propose", "verify", "receipt"})),
            prop_alias["account"]: Principal(prop_person,
                frozenset({"adjust_approve", "receipt"})),
            app["account"]: Principal(uuid4(),
                frozenset({"adjust_approve", "read", "receipt", "allocate"})),
        })
        recognizer, recognize_alias, proposer, propose_alias, approver, hidden_manager = (
            self.login(account) for account in (rec, rec_alias, prop, prop_alias, app, hidden))
        status, payable = self.post(recognizer, self.recognize_payload(claim))
        self.assertEqual(201, status, payable)
        payable_id = payable["payable_id"]
        detail_path = f"{self.payables_path}/{payable_id}"
        proposal = dict(action="propose_adjustment", key=str(uuid4()),
                        payable_id=payable_id, delta_vnd=-1, reason="SYNTHETIC: one dong")
        status, pending = self.post(proposer, proposal)
        self.assertEqual(201, status, pending)
        self.assertEqual(("pending", 100, 0, None, None),
            (pending["status"], pending["remaining_vnd"], pending["adjustment_vnd"],
             pending["approved_by"], pending["approved_at"]))
        self.assertEqual(str(prop["account"]), pending["proposed_by"])
        self.assertEqual((201, pending), self.post(proposer, proposal))
        self.assertEqual((200, pending), self.receipt(proposer, proposal["key"]))
        status, before_detail = self.operation(approver, "GET", detail_path)
        self.assertEqual(200, status, before_detail)
        self.assertEqual(100, before_detail["remaining_vnd"])
        self.assertEqual([False], [row["preexisting_at_start"] for row in before_detail["adjustments"]])
        approval = dict(action="approve_adjustment", key=str(uuid4()),
                        adjustment_id=pending["adjustment_id"])
        before = self.snapshot()
        for actor, code in ((propose_alias, 403), (recognize_alias, 403), (proposer, 403),
                            (recognizer, 403), (hidden_manager, 404)):
            attempt = {**approval, "key": str(uuid4())}
            with self.subTest(code=code, distinct_account=actor is not proposer):
                self.assertEqual(code, self.post(actor, attempt)[0])
                self.assertEqual(404, self.receipt(actor, attempt["key"])[0])
                self.assertEqual(before, self.snapshot())
        self.assertEqual(400, self.post(approver, {"action": approval["action"]})[0])
        self.assertEqual(400, self.post(approver,
            {**approval, "approved_at": "2020-01-01T00:00:00Z"})[0])
        other_project = self.payables_path.replace(str(self.author["project"]), str(uuid4()))
        self.assertEqual(404, self.operation(approver, "POST", other_project, approval)[0])
        self.assertEqual(before, self.snapshot())
        def db_clock():
            return self.db.execute("SELECT clock_timestamp() AS instant").fetchone()["instant"]
        earliest = db_clock()
        status, accepted = self.post(approver, approval)
        self.assertEqual(201, status, accepted)
        self.assertEqual(("approved", 99, -1, -1, str(app["account"])),
            (accepted["status"], accepted["remaining_vnd"], accepted["adjustment_vnd"],
             accepted["delta_vnd"], accepted["approved_by"]))
        self.assertLessEqual(earliest, datetime.fromisoformat(accepted["approved_at"]))
        self.assertLessEqual(datetime.fromisoformat(accepted["approved_at"]), db_clock())
        committed = self.snapshot()
        self.assertEqual((201, accepted), self.post(approver, approval))
        self.assertEqual((200, accepted), self.receipt(approver, approval["key"]))
        self.assertEqual(404, self.receipt(propose_alias, approval["key"])[0])
        self.assertEqual(409, self.post(approver,
            {**approval, "adjustment_id": str(uuid4())})[0])
        self.assertEqual(committed, self.snapshot())

        # A later real allocation reduces the capacity of a pending reduction.
        status, stale = self.post(proposer, {**proposal, "key": str(uuid4()), "delta_vnd": -99})
        self.assertEqual(201, status, stale)
        self.assertEqual(99, stale["remaining_vnd"])
        status, evidence = self.post(proposer,
            self.evidence_payload(basis["party_id"], 10, "SYNTHETIC-ADJUST-STALE"))
        self.assertEqual(201, status, evidence)
        status, allocation = self.post(approver,
            self.allocate_payload(evidence["evidence_id"], payable_id, 1))
        self.assertEqual(201, status, allocation)
        failed = dict(action="approve_adjustment", key=str(uuid4()),
                      adjustment_id=stale["adjustment_id"])
        before = self.snapshot()
        self.assertEqual(409, self.post(approver, failed)[0])
        self.assertEqual(404, self.receipt(approver, failed["key"])[0])
        self.assertEqual(before, self.snapshot())
        status, detail = self.operation(approver, "GET", detail_path)
        self.assertEqual(200, status, detail)
        self.assertEqual(98, detail["remaining_vnd"])
        self.assertEqual("pending", next(row["status"] for row in detail["adjustments"]
            if row["adjustment_id"] == stale["adjustment_id"]))
        self.assertEqual(200, self.operation(approver, "DELETE", "/api/session")[0])
        self.assertEqual(401, self.post(approver, approval)[0])
        self.assertEqual(401, self.receipt(approver, approval["key"])[0])
        approver = self.login(app)
        self.assertEqual((200, accepted), self.receipt(approver, approval["key"]))
        self.db.execute("""DELETE FROM project_members
                            WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                        (self.author["workspace"], self.author["project"], app["account"]))
        self.assertEqual(404, self.post(approver, approval)[0])
        self.assertEqual(404, self.receipt(approver, approval["key"])[0])
        self.assertEqual(before, self.snapshot())

    def test_preexisting_adjustments_and_unmapped_recognizer_fail_closed(self):
        basis = self.setup_basis()
        claim, other_claim = (self.approved_claim(basis, 100) for _ in range(2))
        rec, proposer, approver, unmapped = (self.actor(label) for label in
            ("prior-recognizer", "prior-proposer", "prior-approver", "unmapped-recognizer"))
        rec_client, prop_client, app_client, unmapped_client = (
            self.user(actor) for actor in (rec, proposer, approver, unmapped))
        def ordinary(client, payload):
            return self.http(client, "POST", self.payables_path, payload)
        status, payable = ordinary(rec_client, self.recognize_payload(claim))
        self.assertEqual(201, status, payable)
        status, unknown_payable = ordinary(unmapped_client, self.recognize_payload(other_claim))
        self.assertEqual(201, status, unknown_payable)
        one = dict(action="propose_adjustment", key=str(uuid4()),
                   payable_id=payable["payable_id"], delta_vnd=-1, reason="SYNTHETIC prior")
        two = {**one, "key": str(uuid4())}
        status, old_approved = ordinary(prop_client, one)
        self.assertEqual(201, status, old_approved)
        status, old_pending = ordinary(prop_client, two)
        self.assertEqual(201, status, old_pending)
        old_approval = dict(action="approve_adjustment", key=str(uuid4()),
                            adjustment_id=old_approved["adjustment_id"])
        status, approved = ordinary(app_client, old_approval)
        self.assertEqual(201, status, approved)
        self.switch_to_pilot({
            rec["account"]: Principal(uuid4(), frozenset({"recognize"})),
            proposer["account"]: Principal(uuid4(), frozenset({"adjust_propose", "receipt"})),
            approver["account"]: Principal(uuid4(),
                frozenset({"adjust_approve", "read", "receipt"})),
        })
        pilot_proposer, pilot_approver = (self.login(a) for a in (proposer, approver))
        before = self.snapshot()
        for actor, payload in ((pilot_proposer, one), (pilot_proposer, two),
                               (pilot_approver, old_approval)):
            self.assertEqual(404, self.receipt(actor, payload["key"])[0])
            self.assertEqual(409, self.post(actor, payload)[0])
        attempt = dict(action="approve_adjustment", key=str(uuid4()),
                       adjustment_id=old_pending["adjustment_id"])
        self.assertEqual(403, self.post(pilot_approver, attempt)[0])
        self.assertEqual(404, self.receipt(pilot_approver, attempt["key"])[0])
        self.assertEqual(before, self.snapshot())
        status, detail = self.operation(pilot_approver, "GET",
                                        f"{self.payables_path}/{payable['payable_id']}")
        self.assertEqual(200, status, detail)
        self.assertEqual({"approved": True, "pending": True},
            {item["status"]: item["preexisting_at_start"] for item in detail["adjustments"]})
        self.assertEqual(99, detail["remaining_vnd"])

        # A proposal formed after pilot launch may not use an unresolvable
        # recognizer as proof that the approver is independent.
        status, pending = self.post(pilot_proposer,
            {**one, "key": str(uuid4()), "payable_id": unknown_payable["payable_id"]})
        self.assertEqual(201, status, pending)
        before = self.snapshot()
        new_approval = dict(action="approve_adjustment", key=str(uuid4()),
                            adjustment_id=pending["adjustment_id"])
        self.assertEqual(403, self.post(pilot_approver, new_approval)[0])
        self.assertEqual(404, self.receipt(pilot_approver, new_approval["key"])[0])
        self.assertEqual(before, self.snapshot())
