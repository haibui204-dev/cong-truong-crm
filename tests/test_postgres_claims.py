"""Rows 19-20: payment claim and advance/settlement fixtures on real PostgreSQL.

Every scenario runs through the HTTP API on independent runtime connections.
Claims cite certificates only; the certified amount is the certificate quantity
times the exact agreement line rate. The suite asserts the executed card
fixtures: a 30,000,000 claim over one 30,000,000 certificate, 30,000,001
rejected, return -> amend 28,000,000 -> approve revision 2 with revision 1 still
readable, and an advance 10,000,000 applied to a settlement 6,000,000 leaving
4,000,000 outstanding with a replayed receipt and a rejected second application.
"""
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from urllib.request import urlopen
from uuid import UUID, uuid4

from foundation import claims
from foundation.browser_app import password_verifier
from foundation.material_requests import MaterialError, Scope
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture


DIARY_DAY = "2026-12-02"
BASE = Path(__file__).resolve().parent.parent / "foundation" / "static"


def boq_line(code="MONG", *, unit="m3", quantity="10.125"):
    return dict(code=code, parent_code="", name="Hạng mục " + code, unit=unit,
                quantity=quantity, rate_vnd="1000")


def schedule_item(title="Đổ bê tông móng", *, kind="task", boq_id=None, start="2026-12-01",
                  finish="2026-12-31"):
    return dict(id=str(uuid4()), title=title, kind=kind, boq_item_id=boq_id,
                predecessor_ids=[], start_on=start, finish_on=finish)


class ClaimsTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.quantities_path = self.project_path + "/quantities"
        self.certifications_path = self.project_path + "/certifications"
        self.claims_path = self.project_path + "/claims"
        self.advances_path = self.project_path + "/advances"
        self.settlements_path = self.project_path + "/settlements"

    # --- fixture helpers (rows 9/11/12/18 patterns) ----------------------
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
        return manager, task["id"], version

    def diary_day(self, member, item_id, day):
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="save", key=str(uuid4()), diary_date=day, base_revision=0, version=0,
            schedule_item_id=item_id, crew="Tổ móng A", work_done="Đổ bê tông móng trục A",
            weather="sunny", temperature_c=28, conditions_note=None, labor=[], materials=[]))
        self.assertEqual(201, status, receipt)
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="submit", key=str(uuid4()), diary_date=day, revision=1, version=1))
        self.assertEqual(200, status, receipt)
        return receipt["version"]

    def approved_day(self, member, manager, item_id, day):
        version = self.diary_day(member, item_id, day)
        status, receipt = self.http(manager, "POST", self.project_path + "/diary", dict(
            action="approve", key=str(uuid4()), diary_date=day, revision=1, version=version,
            note="Đã đối chiếu hiện trường"))
        self.assertEqual(200, status, receipt)
        self.assertEqual(3, receipt["version"])
        return receipt

    def record_payload(self, day, revision, quantity, unit="m3", evidence=None):
        return dict(action="record", key=str(uuid4()), diary_date=day, diary_revision=revision,
                    quantity=quantity, unit=unit, crew="Tổ móng A", location="Trục A",
                    evidence=["ảnh hiện trường"] if evidence is None else evidence)

    def record(self, caller, payload):
        return self.http(caller, "POST", self.quantities_path, payload)

    def release(self, caller, measurement, version):
        return self.http(caller, "POST", self.quantities_path, dict(
            action="release", key=str(uuid4()), measurement_id=measurement,
            expected_version=version, diary_revision=1, diary_approval_version=3, note=None))

    def released_measurement(self, quantity="32.000"):
        manager, item_id, boq_version = self.setup_work()
        member = self.user(self.author)
        self.approved_day(member, manager, item_id, DIARY_DAY)
        status, draft = self.record(member, self.record_payload(DIARY_DAY, 1, quantity))
        self.assertEqual(201, status, draft)
        status, released = self.release(manager, draft["measurement_id"], 1)
        self.assertEqual(201, status, released)
        pin = self.fixture.owner.execute(
            """SELECT boq_version, boq_item_id FROM quantity_measurements
               WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=1""",
            (self.author["workspace"], self.author["project"],
             draft["measurement_id"])).fetchone()
        return (manager, member, draft["measurement_id"], pin["boq_version"],
                str(pin["boq_item_id"]))

    def counterparty(self, manager, role, name, *, code, kind, boq_version, item_id,
                     quantity="32.000", unit="m3"):
        status, party = self.http(manager, "POST", self.project_path + "/counterparties", dict(
            action="counterparty", key=str(uuid4()), role=role, name=name, tax_code=None,
            contacts=[]))
        self.assertEqual(201, status, party)
        status, agreement = self.http(manager, "POST", self.project_path + "/agreements", dict(
            action="agreement", key=str(uuid4()), counterparty_id=party["counterparty_id"],
            kind=kind, code=code, title="Hợp đồng " + code,
            lines=[dict(boq_version=boq_version, boq_item_id=item_id, quantity=quantity,
                        unit=unit, rate_vnd="1000000")]))
        self.assertEqual(201, status, agreement)
        return party["counterparty_id"], agreement["agreement_id"], agreement["lines"][0]["line_id"]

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

    def setup_basis(self, quantity="32.000", certified="30.000"):
        manager, member, measurement, boq_version, item_id = self.released_measurement(quantity)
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
                action="certify", key=str(uuid4()), allocation_id=allocation["allocation_id"],
                allocation_version=1, quantity=certified,
                evidence=["biên bản nghiệm thu"], note=None))
        self.assertEqual(201, status, certificate)
        return {"manager": manager, "member": member, "measurement": measurement,
                "party_id": party_id, "agreement_id": agreement_id, "line_id": line_id,
                "certificate_id": certificate["certificate_id"],
                "boq_version": boq_version, "item_id": item_id}

    # --- card fixtures ---------------------------------------------------
    def create_payload(self, party_id, amount, certificate_id, *, key=None):
        return dict(action="create", key=key or str(uuid4()), party_type="owner",
                    party_id=party_id, amount_vnd=amount,
                    certificates=[dict(certificate_id=certificate_id, amount_vnd=amount)],
                    note=None)

    def amend_payload(self, claim_id, revision, amount, certificate_id, *, key=None):
        return dict(action="amend", key=key or str(uuid4()), claim_id=claim_id,
                    expected_revision=revision, amount_vnd=amount,
                    certificates=[dict(certificate_id=certificate_id, amount_vnd=amount)],
                    note=None, reason="Điều chỉnh theo biên bản đối chiếu")

    def post_claim(self, caller, payload):
        return self.http(caller, "POST", self.claims_path, payload)

    def read_claim(self, caller, claim_id):
        return self.http(caller, "GET", f"{self.claims_path}/{claim_id}")

    def claim_decision_count(self, claim_id):
        return self.fixture.owner.execute(
            "SELECT count(*) AS n FROM claim_decisions WHERE claim_id=%s",
            (claim_id,)).fetchone()["n"]

    def claim_receipt_count(self, account_id, key):
        return self.fixture.owner.execute(
            "SELECT count(*) AS n FROM commercial_commands"
            " WHERE actor_id=%s AND command_key=%s",
            (account_id, key)).fetchone()["n"]

    def test_claim_ceiling_return_amend_approve_and_history(self):
        setup = self.setup_basis()
        manager, member = setup["manager"], setup["member"]
        reviewer, reviewer_id = self.independent_manager()
        party_id, certificate = setup["party_id"], setup["certificate_id"]

        # 30,000,001 over a 30,000,000 certificate is rejected and leaves no claim.
        status, error = self.post_claim(
            manager, self.create_payload(party_id, 30_000_001, certificate))
        self.assertEqual(409, status, error)
        self.assertEqual(0, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM payment_claims").fetchone()["n"])

        status, draft = self.post_claim(
            manager, self.create_payload(party_id, 30_000_000, certificate))
        self.assertEqual(201, status, draft)
        self.assertEqual(("draft", 30_000_000, 1),
                         (draft["state"], draft["amount_vnd"], draft["revision"]))
        claim_id = draft["claim_id"]

        payload = dict(action="submit", key=str(uuid4()), claim_id=claim_id, revision=1)
        status, submitted = self.post_claim(manager, payload)
        self.assertEqual(201, status, submitted)
        self.assertEqual("submitted", submitted["state"])
        # A second submit cannot silently reuse the revision; a replay without a
        # decision key would be rejected rather than append another decision.
        status, again = self.post_claim(
            manager, dict(action="submit", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(409, status, again)

        # Return requires a mandatory reason.
        status, error = self.post_claim(manager, dict(
            action="return", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(400, status, error)
        # OD-3: the returner must be independent of the creator/submitter.
        status, returned = self.post_claim(reviewer, dict(
            action="return", key=str(uuid4()), claim_id=claim_id, revision=1,
            reason="Thiếu biên bản đối chiếu khối lượng"))
        self.assertEqual(201, status, returned)
        self.assertEqual("returned", returned["state"])
        self.assertEqual("Thiếu biên bản đối chiếu khối lượng",
                         returned["decisions"][-1]["reason"])

        status, amended = self.post_claim(
            manager, self.amend_payload(claim_id, 1, 28_000_000, certificate))
        self.assertEqual(201, status, amended)
        self.assertEqual((2, "draft", 28_000_000),
                         (amended["revision"], amended["state"], amended["amount_vnd"]))
        # The returned revision can never be approved or amended again.
        status, error = self.post_claim(manager, dict(
            action="approve", key=str(uuid4()), claim_id=claim_id, revision=1, note=None))
        self.assertEqual(409, status, error)
        status, error = self.post_claim(
            manager, self.amend_payload(claim_id, 1, 27_000_000, certificate))
        self.assertEqual(409, status, error)

        status, resubmitted = self.post_claim(manager, dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=2))
        self.assertEqual(201, status, resubmitted)
        # OD-3: approval by the independent reviewer, not the author.
        approve_payload = dict(action="approve", key=str(uuid4()), claim_id=claim_id,
                               revision=2, note="Đã duyệt theo bản sửa đổi")
        status, approved = self.post_claim(reviewer, approve_payload)
        self.assertEqual(201, status, approved)
        self.assertEqual("approved", approved["state"])
        self.assertTrue(approved["approved_at"])
        self.assertEqual("Đã duyệt theo bản sửa đổi", approved["decisions"][-1]["reason"])

        # Revision 1 stays readable with its original decision history.
        status, detail = self.read_claim(member, claim_id)
        self.assertEqual(200, status, detail)
        self.assertEqual("approved", detail["state"])
        self.assertEqual(2, detail["revision"])
        revision_one, revision_two = detail["revisions"]
        self.assertEqual((1, "returned", 30_000_000),
                         (revision_one["revision"], revision_one["state"],
                          revision_one["amount_vnd"]))
        self.assertEqual(["submit", "return"],
                         [item["action"] for item in revision_one["decisions"]])
        self.assertEqual("approved", revision_two["state"])
        self.assertEqual(28_000_000, revision_two["amount_vnd"])
        self.assertEqual(["submit", "approve"],
                         [item["action"] for item in revision_two["decisions"]])
        self.assertEqual(30_000_000, revision_two["certificates"][0]["certified_vnd"])
        self.assertEqual(28_000_000, revision_two["certificates"][0]["amount_vnd"])
        self.assertEqual(2_000_000, revision_two["certificates"][0]["remaining_vnd"])
        status, listing = self.http(member, "GET", self.claims_path + "?limit=1")
        self.assertEqual(200, status, listing)
        self.assertIsNone(listing["after"])
        self.assertEqual([(claim_id, 2, "approved", 28_000_000)], [
            (row["claim_id"], row["revision"], row["state"], row["amount_vnd"])
            for row in listing["claims"]
        ])
        # Approval is an immutable decision with its own actor/time.
        decision = self.fixture.owner.execute(
            """SELECT actor_id, decided_at FROM claim_decisions
               WHERE claim_id=%s AND revision=2 AND action='approve'""",
            (claim_id,)).fetchone()
        self.assertEqual(reviewer_id, decision["actor_id"])
        self.assertIsNotNone(decision["decided_at"])
        # Replaying the approve command returns the same receipt and changes nothing.
        status, replay = self.post_claim(reviewer, approve_payload)
        self.assertEqual(201, status, replay)
        self.assertEqual(approved, replay)
        self.assertEqual(4, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM claim_decisions").fetchone()["n"])

    def test_claim_return_and_approve_require_independent_actor(self):
        setup = self.setup_basis()
        manager = setup["manager"]
        reviewer, reviewer_id = self.independent_manager()
        party_id, certificate = setup["party_id"], setup["certificate_id"]
        manager_id = self.manager["account"]

        status, draft = self.post_claim(
            manager, self.create_payload(party_id, 30_000_000, certificate))
        self.assertEqual(201, status, draft)
        claim_id = draft["claim_id"]
        status, submitted = self.post_claim(manager, dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(201, status, submitted)
        self.assertEqual(1, self.claim_decision_count(claim_id))

        # OD-2/OD-3: the creator/submitter may neither return nor approve
        # their own claim, at any amount. Denial is 403 and leaves no
        # decision row and no receipt; the claim stays submitted.
        for payload in (dict(action="return", reason="Tự trả lại"),
                        dict(action="approve", note="Tự duyệt")):
            key = str(uuid4())
            status, error = self.post_claim(manager, dict(
                key=key, claim_id=claim_id, revision=1, **payload))
            self.assertEqual(403, status, error)
            self.assertEqual(1, self.claim_decision_count(claim_id))
            self.assertEqual(0, self.claim_receipt_count(manager_id, key))
            status, detail = self.read_claim(manager, claim_id)
            self.assertEqual(200, status, detail)
            self.assertEqual("submitted", detail["state"])

        # An independent manager returns revision 1; the author amends and
        # resubmits revision 2, but still cannot approve it (cross-revision:
        # creator/submitter/amender of any revision is barred claim-wide).
        status, returned = self.post_claim(reviewer, dict(
            action="return", key=str(uuid4()), claim_id=claim_id, revision=1,
            reason="Cần sửa số tiền"))
        self.assertEqual(201, status, returned)
        status, amended = self.post_claim(
            manager, self.amend_payload(claim_id, 1, 28_000_000, certificate))
        self.assertEqual(201, status, amended)
        status, resubmitted = self.post_claim(manager, dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=2))
        self.assertEqual(201, status, resubmitted)
        self.assertEqual(3, self.claim_decision_count(claim_id))
        key = str(uuid4())
        status, error = self.post_claim(manager, dict(
            action="approve", key=key, claim_id=claim_id, revision=2, note=None))
        self.assertEqual(403, status, error)
        self.assertEqual(3, self.claim_decision_count(claim_id))
        self.assertEqual(0, self.claim_receipt_count(manager_id, key))

        # The independent reviewer approves, and the exact committed retry
        # by the original approver still returns its receipt unchanged.
        approve_payload = dict(action="approve", key=str(uuid4()),
                               claim_id=claim_id, revision=2, note="Đã duyệt")
        status, approved = self.post_claim(reviewer, approve_payload)
        self.assertEqual(201, status, approved)
        self.assertEqual("approved", approved["state"])
        self.assertEqual(str(reviewer_id), approved["approved_by"])
        status, replay = self.post_claim(reviewer, approve_payload)
        self.assertEqual(201, status, replay)
        self.assertEqual(approved, replay)
        self.assertEqual(4, self.claim_decision_count(claim_id))
        self.assertEqual(1, self.claim_receipt_count(
            reviewer_id, approve_payload["key"]))

    def test_claim_deciders_must_differ_from_creator_amender_and_submitter(self):
        setup = self.setup_basis()
        creator, party_id, certificate = (setup["manager"], setup["party_id"],
                                          setup["certificate_id"])
        creator_id = self.manager["account"]
        reviewer, _ = self.independent_manager("manager-b")
        amender, amender_id = self.independent_manager("manager-c")
        submitter, submitter_id = self.independent_manager("manager-d")
        actors = (("creator", creator, creator_id), ("amender", amender, amender_id),
                  ("submitter", submitter, submitter_id))

        status, draft = self.post_claim(
            creator, self.create_payload(party_id, 30_000_000, certificate))
        self.assertEqual(201, status, draft)
        claim_id = draft["claim_id"]
        status, submitted = self.post_claim(creator, dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(201, status, submitted)
        status, returned = self.post_claim(reviewer, dict(
            action="return", key=str(uuid4()), claim_id=claim_id, revision=1,
            reason="Cần bản sửa đổi"))
        self.assertEqual(201, status, returned)
        status, amended = self.post_claim(
            amender, self.amend_payload(claim_id, 1, 28_000_000, certificate))
        self.assertEqual(201, status, amended)
        status, resubmitted = self.post_claim(submitter, dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=2))
        self.assertEqual(201, status, resubmitted)
        self.assertEqual(3, self.claim_decision_count(claim_id))

        # Each preparer role is barred claim-wide from both decisions: the
        # creator (who also submitted revision 1), the amender of revision 2
        # and the submitter of revision 2 -- including the submitter
        # returning their own submission. Every denial leaves state intact.
        for label, caller, account_id in actors:
            for payload in (dict(action="return", reason="Tự trả lại"),
                            dict(action="approve", note="Tự duyệt")):
                with self.subTest(actor=label, action=payload["action"]):
                    key = str(uuid4())
                    status, error = self.post_claim(caller, dict(
                        key=key, claim_id=claim_id, revision=2, **payload))
                    self.assertEqual(403, status, error)
                    self.assertEqual(3, self.claim_decision_count(claim_id))
                    self.assertEqual(0, self.claim_receipt_count(account_id, key))
        status, detail = self.read_claim(reviewer, claim_id)
        self.assertEqual(200, status, detail)
        self.assertEqual("submitted", detail["state"])

        # Only a manager who never created, amended or submitted any
        # revision of this claim may approve it.
        status, approved = self.post_claim(reviewer, dict(
            action="approve", key=str(uuid4()), claim_id=claim_id, revision=2,
            note="Đã duyệt"))
        self.assertEqual(201, status, approved)
        self.assertEqual("approved", approved["state"])
        self.assertEqual(4, self.claim_decision_count(claim_id))

    def test_shared_certificate_capacity_is_released_by_return(self):
        setup = self.setup_basis()
        manager, party_id, certificate = setup["manager"], setup["party_id"], setup["certificate_id"]
        reviewer, _ = self.independent_manager()
        status, first = self.post_claim(
            manager, self.create_payload(party_id, 18_000_000, certificate))
        self.assertEqual(201, status, first)
        status, second = self.post_claim(
            manager, self.create_payload(party_id, 18_000_000, certificate))
        self.assertEqual(201, status, second)
        status, submitted = self.post_claim(manager, dict(
            action="submit", key=str(uuid4()), claim_id=first["claim_id"], revision=1))
        self.assertEqual(201, status, submitted)
        status, error = self.post_claim(manager, dict(
            action="submit", key=str(uuid4()), claim_id=second["claim_id"], revision=1))
        self.assertEqual(409, status, error)
        status, returned = self.post_claim(reviewer, dict(
            action="return", key=str(uuid4()), claim_id=first["claim_id"], revision=1,
            reason="Tách khối lượng cho lần sau"))
        self.assertEqual(201, status, returned)
        status, submitted = self.post_claim(manager, dict(
            action="submit", key=str(uuid4()), claim_id=second["claim_id"], revision=1))
        self.assertEqual(201, status, submitted)

    def test_advance_settlement_recovery_replay_and_double_application(self):
        setup = self.setup_basis()
        manager, party_id, agreement_id = (setup["manager"], setup["party_id"],
                                           setup["agreement_id"])
        advance_payload = dict(action="advance", key=str(uuid4()), counterparty_id=party_id,
                               agreement_id=agreement_id, amount_vnd=10_000_000,
                               received_on="2026-12-05", note="Tạm ứng khởi công")
        status, advance = self.http(manager, "POST", self.advances_path, advance_payload)
        self.assertEqual(201, status, advance)
        self.assertEqual((10_000_000, 0, 10_000_000),
                         (advance["amount_vnd"], advance["applied_vnd"],
                          advance["outstanding_vnd"]))
        status, replay = self.http(manager, "POST", self.advances_path, advance_payload)
        self.assertEqual(201, status, replay)
        self.assertEqual(advance, replay)
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM advances").fetchone()["n"])
        status, error = self.http(manager, "POST", self.advances_path,
                                  {**advance_payload, "amount_vnd": 9_000_000})
        self.assertEqual(409, status, error)

        settlement_payload = dict(
            action="settlement", key=str(uuid4()), counterparty_id=party_id,
            agreement_id=agreement_id, amount_vnd=6_000_000, settled_on="2026-12-08",
            note="Quyết toán đợt 1",
            applications=[dict(advance_id=advance["advance_id"], amount_vnd=6_000_000)])
        status, settlement = self.http(manager, "POST", self.settlements_path,
                                       settlement_payload)
        self.assertEqual(201, status, settlement)
        self.assertEqual((6_000_000, 6_000_000),
                         (settlement["amount_vnd"], settlement["applied_vnd"]))
        self.assertEqual(4_000_000, settlement["applied"][0]["outstanding_vnd"])
        status, replay = self.http(manager, "POST", self.settlements_path, settlement_payload)
        self.assertEqual(201, status, replay)
        self.assertEqual(settlement, replay)
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM settlements").fetchone()["n"])
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM settlement_advance_applications").fetchone()["n"])

        # The explicit outstanding recovery balance is exposed.
        status, listing = self.http(manager, "GET", self.advances_path)
        self.assertEqual(200, status, listing)
        self.assertEqual([(10_000_000, 6_000_000, 4_000_000)],
                         [(row["amount_vnd"], row["applied_vnd"], row["outstanding_vnd"])
                          for row in listing["advances"]])
        status, listing = self.http(manager, "GET", self.settlements_path)
        self.assertEqual(200, status, listing)
        self.assertEqual(4_000_000,
                         listing["settlements"][0]["applications"][0]["outstanding_vnd"])

        # The same advance can never be applied twice, even from a new settlement.
        second = dict(settlement_payload, key=str(uuid4()), amount_vnd=4_000_000,
                      settled_on="2026-12-09",
                      applications=[dict(advance_id=advance["advance_id"],
                                         amount_vnd=4_000_000)])
        status, error = self.http(manager, "POST", self.settlements_path, second)
        self.assertEqual(409, status, error)
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM settlement_advance_applications").fetchone()["n"])

    def test_isolation_across_party_project_and_tenant(self):
        setup = self.setup_basis()
        manager, certificate = setup["manager"], setup["certificate_id"]
        status, created = self.post_claim(
            manager, self.create_payload(setup["party_id"], 30_000_000, certificate))
        self.assertEqual(201, status, created)

        # A different party cannot claim another party's certificate.
        other_party_id, _, _ = self.counterparty(
            manager, "subcontractor", "Nhà thầu phụ B", code="S1", kind="subcontract",
            boq_version=setup["boq_version"], item_id=setup["item_id"])
        status, error = self.post_claim(
            manager, self.create_payload(other_party_id, 30_000_000, certificate))
        self.assertIn(status, (404, 409), error)

        # Another tenant/project cannot read or write this project's claims.
        outsider = self.user(self.outsider)
        self.assertEqual(404, self.http(outsider, "GET", self.claims_path)[0])
        self.assertEqual(404, self.http(outsider, "GET",
                                        f"{self.claims_path}/{created['claim_id']}")[0])
        self.assertEqual(404, self.http(outsider, "POST", self.claims_path,
                                        self.create_payload(setup["party_id"], 30_000_000,
                                                            certificate))[0])

        # A second project in the same workspace sees an empty ledger and cannot
        # reference the first project's certificate.
        project_b = uuid4()
        self.fixture.owner.execute("INSERT INTO projects VALUES (%s,%s,%s)",
                                   (self.author["workspace"], project_b, "Công trường C"))
        self.fixture.owner.execute(
            "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
            (self.author["workspace"], project_b, self.manager["account"]))
        path_b = f"/api/workspaces/{self.author['workspace']}/projects/{project_b}"
        status, listing = self.http(manager, "GET", path_b + "/claims")
        self.assertEqual(200, status, listing)
        self.assertEqual([], listing["claims"])
        status, error = self.http(manager, "POST", path_b + "/claims",
                                  self.create_payload(setup["party_id"], 30_000_000,
                                                      certificate))
        self.assertEqual(404, status, error)
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM payment_claims").fetchone()["n"])

        # Party-scoped listing hides the other party's claims.
        status, listing = self.http(
            manager, "GET", f"{self.claims_path}?party_type=owner&party_id={setup['party_id']}")
        self.assertEqual(200, status, listing)
        self.assertEqual([created["claim_id"]],
                         [item["claim_id"] for item in listing["claims"]])
        status, listing = self.http(
            manager, "GET", f"{self.claims_path}?party_type=subcontract&party_id={other_party_id}")
        self.assertEqual(200, status, listing)
        self.assertEqual([], listing["claims"])

    def test_claim_list_bounds_ties_scopes_and_amounts_over_multiple_pages(self):
        setup = self.setup_basis()
        manager, member = setup["manager"], setup["member"]
        party_id, certificate = setup["party_id"], setup["certificate_id"]
        # Populate 103 valid synthetic drafts in one transaction (the same
        # table constraints and deferred balance as API-created drafts).
        # Deliberate timestamp ties cross both the default and maximum pages.
        stamp = datetime(2026, 12, 11, 10, 12, 8, 130017, tzinfo=timezone.utc)
        project = (self.author["workspace"], self.author["project"])
        claim_ids = [UUID(int=i) for i in range(1, 104)]
        amounts = [100_000 + i for i in range(1, 104)]
        db = self.fixture.owner
        with db.transaction(), db.cursor() as cur:
            cur.executemany("""INSERT INTO payment_claims
                (workspace_id, project_id, id, party_type, party_id, created_by, created_at)
                VALUES (%s,%s,%s,'owner',%s,%s,%s)""",
                            [(*project, c, party_id, self.manager["account"], stamp)
                             for c in reversed(claim_ids)])
            cur.executemany("""INSERT INTO claim_revisions
                (workspace_id, project_id, claim_id, revision, amount_vnd, actor_id)
                VALUES (%s,%s,%s,1,%s,%s)""",
                            [(*project, c, amount, self.manager["account"])
                             for c, amount in zip(claim_ids, amounts)])
            cur.executemany("""INSERT INTO claim_certificate_links
                (workspace_id, project_id, claim_id, revision, certificate_id, amount_vnd)
                VALUES (%s,%s,%s,1,%s,%s)""",
                            [(*project, c, certificate, amount)
                             for c, amount in zip(claim_ids, amounts)])

        status, first = self.http(manager, "GET", self.claims_path)
        self.assertEqual(200, status, first)
        self.assertEqual([str(c) for c in claim_ids[:50]],
                         [r["claim_id"] for r in first["claims"]])
        token = first["after"]
        self.assertIsInstance(token, str)
        status, second = self.http(manager, "GET", f"{self.claims_path}?after={token}")
        self.assertEqual(200, status, second)
        self.assertEqual(50, len(second["claims"]))
        status, third = self.http(manager, "GET",
                                  f"{self.claims_path}?after={second['after']}")
        self.assertEqual(200, status, third)
        self.assertEqual(3, len(third["claims"]))
        self.assertIsNone(third["after"])
        records = first["claims"] + second["claims"] + third["claims"]
        self.assertEqual([str(c) for c in claim_ids], [r["claim_id"] for r in records])
        self.assertEqual(amounts, [r["amount_vnd"] for r in records])
        self.assertEqual(sum(amounts), sum(r["amount_vnd"] for r in records))
        self.assertTrue(all(r["state"] == "draft" and r["revision"] == 1 for r in records))

        filtered = f"{self.claims_path}?limit=100&party_type=owner&party_id={party_id}"
        status, most = self.http(manager, "GET", filtered)
        self.assertEqual(200, status, most)
        self.assertEqual(100, len(most["claims"]))
        status, tail = self.http(manager, "GET", f"{filtered}&after={most['after']}")
        self.assertEqual(200, status, tail)
        self.assertIsNone(tail["after"])
        self.assertEqual(records, most["claims"] + tail["claims"])

        for query in ("limit=0", "limit=101", "limit=01", "limit=", "limit=50&limit=50",
                      "after=", "party_type=owner&party_id=not-a-uuid",
                      f"limit=100&after={token}", f"after={most['after']}"):
            with self.subTest(query=query):
                self.assertEqual(400, self.http(manager, "GET", f"{self.claims_path}?{query}")[0])
        self.assertEqual(400, self.http(member, "GET", f"{self.claims_path}?after={token}")[0])
        self.assertEqual(404, self.http(self.user(self.outsider), "GET", self.claims_path)[0])

        other_project = uuid4()
        with db.transaction():
            db.execute("INSERT INTO projects VALUES (%s,%s,%s)",
                       (project[0], other_project, "Dự án kiểm thử độc lập"))
            db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                       (project[0], other_project, self.manager["account"]))
        other_path = f"/api/workspaces/{project[0]}/projects/{other_project}/claims"
        self.assertEqual(400, self.http(manager, "GET", f"{other_path}?after={token}")[0])

        for index_name in ("payment_claims_project_created", "payment_claims_party_created"):
            index = db.execute("SELECT pg_catalog.to_regclass(%s)::text AS name",
                               (index_name,)).fetchone()
            self.assertEqual(index_name, index["name"])

    # --- schema backstops ------------------------------------------------
    def test_schema_refuses_rewrite_bad_link_and_non_manager_write(self):
        setup = self.setup_basis()
        manager, member = setup["manager"], setup["member"]
        status, draft = self.post_claim(
            manager, self.create_payload(setup["party_id"], 30_000_000,
                                         setup["certificate_id"]))
        self.assertEqual(201, status, draft)
        claim_id = draft["claim_id"]

        with self.assertRaises(Exception):
            with self.fixture.owner.transaction():
                self.fixture.owner.execute(
                    "UPDATE claim_revisions SET amount_vnd=1 WHERE claim_id=%s", (claim_id,))
        with self.assertRaises(Exception):
            with self.fixture.owner.transaction():
                self.fixture.owner.execute(
                    "INSERT INTO claim_certificate_links VALUES (%s,%s,%s,1,%s,1)",
                    (self.author["workspace"], self.author["project"], claim_id,
                     setup["certificate_id"]))
        self.assertEqual(30_000_000, self.fixture.owner.execute(
            "SELECT amount_vnd FROM claim_revisions WHERE claim_id=%s", (claim_id,)
        ).fetchone()["amount_vnd"])

        status, submitted = self.post_claim(manager, dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(201, status, submitted)
        with self.assertRaises(Exception):
            with self.fixture.owner.transaction():
                self.fixture.owner.execute(
                    "DELETE FROM claim_decisions WHERE claim_id=%s", (claim_id,))
        with self.assertRaises(Exception):
            with self.fixture.owner.transaction():
                self.fixture.owner.execute(
                    "UPDATE claim_decisions SET action='approve' WHERE claim_id=%s", (claim_id,))

        # Direct writes still require a manager decision.
        connection = self.fixture.runtime()
        scope = Scope(self.author["workspace"], self.author["project"],
                      self.author["account"])
        with self.assertRaises(MaterialError) as denied:
            claims.change(connection, scope, dict(
                action="submit", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(403, denied.exception.status)

        # A non-manager may read but not write.
        status, error = self.post_claim(member, self.create_payload(
            setup["party_id"], 30_000_000, setup["certificate_id"]))
        self.assertEqual(403, status, error)

    def test_api_page_and_validation(self):
        setup = self.setup_basis()
        manager, member = setup["manager"], setup["member"]
        for asset, media, needle in (("/claims", "text/html", "Đề nghị thanh toán"),
                                     ("/claims.js", "text/javascript", "claimsBase")):
            with urlopen(self.primary + asset, timeout=10) as response:
                self.assertEqual(200, response.status)
                self.assertIn(media, response.headers.get("Content-Type", ""))
                body = response.read().decode("utf-8")
                self.assertIn(needle, body)
        self.assertIn("claims.js", (BASE / "claims.html").read_text("utf-8"))
        status, listing = self.http(member, "GET", self.claims_path)
        self.assertEqual(200, status, listing)
        self.assertEqual([], listing["claims"])
        self.assertEqual(400, self.http(member, "GET", self.claims_path + "?party_type=owner")[0])
        self.assertEqual(404, self.http(member, "GET", f"{self.claims_path}/{uuid4()}")[0])
        self.assertEqual(400, self.http(manager, "POST", self.claims_path, {"action": "create"})[0])
        self.assertEqual(400, self.http(manager, "POST", self.claims_path,
                                        {**self.create_payload(setup["party_id"], 30_000_000,
                                                               setup["certificate_id"]),
                                         "amount_vnd": "30000000"})[0])
        self.assertEqual(400, self.http(manager, "GET",
                                        self.claims_path + "?counterparty_id=x")[0])
