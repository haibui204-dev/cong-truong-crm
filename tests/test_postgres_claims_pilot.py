"""One-project, synthetic Claims-only slice, exercised over loopback HTTP."""
from datetime import datetime
from http.cookiejar import CookieJar
from secrets import token_bytes, token_urlsafe
from urllib.request import HTTPCookieProcessor, build_opener
from uuid import uuid4

from foundation.browser_app import SyntheticClaimsApp, password_verifier
from foundation.claims_pilot import ClaimsPilot, Principal
from test_postgres_browser_app import BrowserFixture
from test_postgres_claims import ClaimsTests as _ClaimsFixtures


class ClaimsPilotTests(BrowserFixture):
    # Reuse the certified-basis fixture, not the unconfigured Claims tests.
    publish_boq = _ClaimsFixtures.publish_boq
    publish_schedule = _ClaimsFixtures.publish_schedule
    setup_work = _ClaimsFixtures.setup_work
    diary_day = _ClaimsFixtures.diary_day
    approved_day = _ClaimsFixtures.approved_day
    record_payload = _ClaimsFixtures.record_payload
    record = _ClaimsFixtures.record
    release = _ClaimsFixtures.release
    released_measurement = _ClaimsFixtures.released_measurement
    counterparty = _ClaimsFixtures.counterparty
    qs_callers = _ClaimsFixtures.qs_callers
    setup_basis = _ClaimsFixtures.setup_basis
    create_payload = _ClaimsFixtures.create_payload
    amend_payload = _ClaimsFixtures.amend_payload

    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.quantities_path = self.project_path + "/quantities"
        self.certifications_path = self.project_path + "/certifications"
        self.claims_path = self.project_path + "/claims"
        self.advances_path = self.project_path + "/advances"

    # The configured harness is new; the shipped Preview launcher is unchanged.
    def pilot_actor(self):
        account, salt, password = uuid4(), token_bytes(16), token_urlsafe(18)
        login = f"fixture-{account.hex[:16]}"
        self.fixture.owner.execute("INSERT INTO accounts VALUES (%s)", (account,))
        self.fixture.owner.execute(
            "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
            (self.author["workspace"], self.author["project"], account))
        self.fixture.owner.execute("""INSERT INTO sandbox_credentials
            (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
            (account, login, "Synthetic Claims actor", salt, password_verifier(password, salt)))
        return dict(account=account, login=login, password=password)

    def pilot_origin(self, principals):
        pilot = ClaimsPilot(self.author["workspace"], self.author["project"], principals)
        return self.start(SyntheticClaimsApp(
            self.fixture.runtime_dsn, self.fixture.schema, "http://127.0.0.1:8765",
            token_bytes(32), pilot=pilot))

    def pilot_login(self, origin, actor):
        client = build_opener(HTTPCookieProcessor(CookieJar()))
        self.assertEqual(200, self.http(client, "POST", "/api/session",
            dict(login=actor["login"], password=actor["password"]), base=origin)[0])
        return client

    def test_synthetic_pilot_claims_distinct_person_even_for_one_dong(self):
        setup = self.setup_basis()
        creator = self.manager
        alias, submitter, reviewer, generic = (self.pilot_actor() for _ in range(4))
        author_person, submitter_person, reviewer_person = uuid4(), uuid4(), uuid4()
        origin = self.pilot_origin({
            creator["account"]: Principal(author_person, frozenset({"read","prepare","review","receipt"})),
            alias["account"]: Principal(author_person, frozenset({"read","review","receipt"})),
            submitter["account"]: Principal(submitter_person, frozenset({"read","prepare","review"})),
            reviewer["account"]: Principal(reviewer_person, frozenset({"read","review","receipt"})),
        })
        author, alias_user, contributor, review_user, generic_user = (
            self.pilot_login(origin, account)
            for account in (creator, alias, submitter, reviewer, generic))

        def command(client, payload):
            return self.http(client, "POST", self.claims_path, payload, base=origin)
        def decide(action, claim, revision):
            extra = ({"reason":"Đối chiếu giả lập"} if action == "return"
                     else {"note": None} if action == "approve" else {})
            return dict(action=action, key=str(uuid4()), claim_id=claim, revision=revision, **extra)
        def counts():
            return tuple(self.fixture.owner.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
                         for table in ("claim_revisions", "claim_decisions", "commercial_commands"))

        create = self.create_payload(setup["party_id"], 1, setup["certificate_id"])
        self.assertEqual(404, command(generic_user, create)[0])
        self.assertEqual(403, command(review_user, create)[0])
        status, draft = command(author, create)
        self.assertEqual(201, status, draft)
        cid = draft["claim_id"]
        self.assertEqual(201, command(contributor, decide("submit", cid, 1))[0])
        initial = counts()
        for actor in (author, alias_user, contributor):
            for action in ("return", "approve"):
                with self.subTest(actor=actor is alias_user, action=action):
                    self.assertEqual(403, command(actor, decide(action, cid, 1))[0])
                    self.assertEqual(initial, counts())
        self.assertEqual(201, command(review_user, decide("return", cid, 1))[0])

        # Use a different current preparer from the original creator. Both
        # persons are still excluded from reviewing the subsequent revision.
        self.assertEqual(201, command(contributor, self.amend_payload(
            cid, 1, 1, setup["certificate_id"]))[0])
        self.assertEqual(201, command(author, decide("submit", cid, 2))[0])
        before_approval = counts()
        for actor in (author, alias_user, contributor):
            self.assertEqual(403, command(actor, decide("approve", cid, 2))[0])
            self.assertEqual(before_approval, counts())
        approve = decide("approve", cid, 2)
        status, accepted = command(review_user, approve)
        self.assertEqual(201, status, accepted)
        self.assertEqual(("approved", 2, 1), (accepted["state"], accepted["revision"],
                                              accepted["amount_vnd"]))
        self.assertIsNotNone(datetime.fromisoformat(accepted["approved_at"]).utcoffset())
        receipt = f"{self.claims_path}/commands/{approve['key']}"
        self.assertEqual((201, accepted), command(review_user, approve))
        self.assertEqual((200, accepted), self.http(review_user, "GET", receipt, base=origin))
        self.assertEqual(404, self.http(author, "GET", receipt, base=origin)[0])
        self.assertEqual(404, self.http(alias_user, "GET", receipt, base=origin)[0])
        self.assertEqual(404, self.http(contributor, "GET", receipt, base=origin)[0])

        # Revocation still denies the original reviewer and their own receipt.
        self.fixture.owner.execute("""DELETE FROM project_members
            WHERE (workspace_id,project_id,account_id)=(%s,%s,%s)""",
            (self.author["workspace"], self.author["project"], reviewer["account"]))
        self.assertEqual(404, self.http(review_user, "GET", receipt, base=origin)[0])
        self.assertEqual(404, command(review_user, approve)[0])
        self.assertEqual((before_approval[0], before_approval[1]+1, before_approval[2]+1), counts())

    def test_synthetic_pilot_claims_independence_spans_all_revisions(self):
        setup = self.setup_basis()
        creator = self.manager
        early_submitter, early_amender, submitter_alias, amender_alias, reviewer = (
            self.pilot_actor() for _ in range(5))
        submitter_person, amender_person = uuid4(), uuid4()
        preparer = frozenset({"read", "prepare"})
        decider = frozenset({"read", "review", "receipt"})
        origin = self.pilot_origin({
            creator["account"]: Principal(uuid4(), preparer),
            early_submitter["account"]: Principal(submitter_person, preparer),
            early_amender["account"]: Principal(amender_person, preparer),
            submitter_alias["account"]: Principal(submitter_person, decider),
            amender_alias["account"]: Principal(amender_person, decider),
            reviewer["account"]: Principal(uuid4(), decider),
        })
        owner, prior_submit, prior_amend, prior_submit_alias, prior_amend_alias, independent = (
            self.pilot_login(origin, actor) for actor in (
                creator, early_submitter, early_amender, submitter_alias, amender_alias, reviewer))

        def command(client, payload):
            return self.http(client, "POST", self.claims_path, payload, base=origin)

        code, created = command(owner, self.create_payload(
            setup["party_id"], 1, setup["certificate_id"]))
        self.assertEqual(201, code, created)
        claim_id = created["claim_id"]

        def decision(action, revision):
            details = {"return": {"reason": "Đối chiếu giả lập"}, "approve": {"note": None}}
            return dict(action=action, key=str(uuid4()), claim_id=claim_id,
                        revision=revision, **details.get(action, {}))

        self.assertEqual(201, command(prior_submit, decision("submit", 1))[0])
        self.assertEqual(201, command(independent, decision("return", 1))[0])
        self.assertEqual(201, command(prior_amend, self.amend_payload(
            claim_id, 1, 1, setup["certificate_id"]))[0])
        self.assertEqual(201, command(owner, decision("submit", 2))[0])
        self.assertEqual(201, command(independent, decision("return", 2))[0])
        self.assertEqual(201, command(owner, self.amend_payload(
            claim_id, 2, 1, setup["certificate_id"]))[0])
        self.assertEqual(201, command(owner, decision("submit", 3))[0])

        def counts():
            return tuple(self.fixture.owner.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
                         for table in ("claim_revisions", "claim_decisions", "commercial_commands"))

        before = counts()
        # Both aliases differ from the current preparer and submitter account.
        # The person rule must still cover the prior submit and amend records.
        for actor in (prior_submit_alias, prior_amend_alias):
            for action in ("return", "approve"):
                with self.subTest(actor=actor is prior_submit_alias, action=action):
                    record = decision(action, 3)
                    self.assertEqual(403, command(actor, record)[0])
                    self.assertEqual(before, counts())
                    self.assertEqual(404, self.http(actor, "GET",
                        f"{self.claims_path}/commands/{record['key']}", base=origin)[0])

        accepted_record = decision("approve", 3)
        code, accepted = command(independent, accepted_record)
        self.assertEqual(201, code, accepted)
        self.assertEqual(("approved", 3, 1),
                         (accepted["state"], accepted["revision"], accepted["amount_vnd"]))
        self.assertEqual((201, accepted), command(independent, accepted_record))
        self.assertEqual((before[0], before[1] + 1, before[2] + 1), counts())

    def test_synthetic_pilot_claims_single_project_and_no_legacy_receipt_aliases(self):
        setup = self.setup_basis()
        manager = setup["manager"]
        advance = dict(action="advance", key=str(uuid4()), counterparty_id=setup["party_id"],
                       agreement_id=setup["agreement_id"], amount_vnd=1,
                       received_on="2026-12-05", note=None)
        self.assertEqual(201, self.http(manager, "POST", self.advances_path, advance)[0])
        family_receipt = f"{self.claims_path}/commands/{advance['key']}"
        self.assertEqual(200, self.http(manager, "GET", family_receipt)[0])

        other_project = uuid4()
        self.fixture.owner.execute("INSERT INTO projects VALUES (%s,%s,%s)",
                (self.author["workspace"], other_project, "Second synthetic project"))
        self.fixture.owner.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                (self.author["workspace"], other_project, self.manager["account"]))
        origin = self.pilot_origin({
            self.manager["account"]: Principal(uuid4(), frozenset({"read","prepare","receipt"})),
        })
        client = self.pilot_login(origin, self.manager)
        self.assertEqual(200, self.http(client, "GET", self.claims_path, base=origin)[0])
        for outside in ("/api/projects", "/claims", "/claims.js"):
            self.assertEqual(404, self.http(client, "GET", outside, base=origin)[0])
        other_path = self.claims_path.replace(str(self.author["project"]), str(other_project))
        self.assertEqual(404, self.http(client, "GET", other_path, base=origin)[0])
        self.assertEqual(404, self.http(client, "GET", family_receipt, base=origin)[0])
        for route in ("/budget/commands/", "/payables/commands/"):
            self.assertEqual(404, self.http(client, "GET",
                self.project_path + route + advance["key"], base=origin)[0])
        self.assertEqual(404, self.http(client, "GET", self.advances_path, base=origin)[0])
        self.assertEqual(403, self.http(client, "POST", self.claims_path, advance, base=origin)[0])
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM commercial_commands").fetchone()["n"])
        # The historical Preview, which does not accept a pilot policy, has not changed.
        self.assertEqual(200, self.http(client, "GET", family_receipt, base=self.primary)[0])


del _ClaimsFixtures
