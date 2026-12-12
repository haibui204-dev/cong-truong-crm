"""Row 21: payables recognition, payment evidence and allocation fixtures.

Every finance scenario runs on real PostgreSQL through the HTTP API on
independent runtime connections; the concurrency probes call the service on two
separate PostgreSQL connections behind a barrier, never mocks. The executed
card fixture is: approve a 30,000,000 claim -> 0 unapproved remainder;
recognize -> payable 30,000,000; record verified unallocated evidence
10,000,000 -> payable still 30,000,000; allocate -> 20,000,000 remaining; exact
replays unchanged. Concurrent split evidence 4,000,000 + 6,000,000 then rejects
a further 1 VND with no over-allocation, negative balance or rounding drift.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from threading import Barrier
from urllib.request import urlopen
from uuid import uuid4

from foundation import payables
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


class PayablesTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.quantities_path = self.project_path + "/quantities"
        self.certifications_path = self.project_path + "/certifications"
        self.claims_path = self.project_path + "/claims"
        self.payables_path = self.project_path + "/payables"

    # --- fixture helpers (rows 9/11/12/18/19-20 patterns) ----------------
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
                     quantity="32.000", unit="m3", rate="1000000"):
        status, party = self.http(manager, "POST", self.project_path + "/counterparties", dict(
            action="counterparty", key=str(uuid4()), role=role, name=name, tax_code=None,
            contacts=[]))
        self.assertEqual(201, status, party)
        status, agreement = self.http(manager, "POST", self.project_path + "/agreements", dict(
            action="agreement", key=str(uuid4()), counterparty_id=party["counterparty_id"],
            kind=kind, code=code, title="Hợp đồng " + code,
            lines=[dict(boq_version=boq_version, boq_item_id=item_id, quantity=quantity,
                        unit=unit, rate_vnd=rate)]))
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

    # --- claim helpers ---------------------------------------------------
    def create_payload(self, party_id, amount, certificate_id, *, key=None):
        return dict(action="create", key=key or str(uuid4()), party_type="owner",
                    party_id=party_id, amount_vnd=amount,
                    certificates=[dict(certificate_id=certificate_id, amount_vnd=amount)],
                    note=None)

    def post_claim(self, caller, payload):
        return self.http(caller, "POST", self.claims_path, payload)

    def approved_claim(self, setup, amount=30_000_000):
        status, draft = self.post_claim(
            setup["manager"], self.create_payload(setup["party_id"], amount,
                                                  setup["certificate_id"]))
        self.assertEqual(201, status, draft)
        claim_id = draft["claim_id"]
        status, submitted = self.post_claim(setup["manager"], dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(201, status, submitted)
        # OD-3: approval must come from a manager independent of the
        # creator/submitter above.
        reviewer, _ = self.independent_manager()
        status, approved = self.post_claim(reviewer, dict(
            action="approve", key=str(uuid4()), claim_id=claim_id, revision=1, note="Đã duyệt"))
        self.assertEqual(201, status, approved)
        self.assertEqual("approved", approved["state"])
        return claim_id

    # --- payable helpers -------------------------------------------------
    def extra_manager(self, login, display_name):
        """A further eligible manager account for OD-4 distinct actors."""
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
                (account, login, display_name, salt,
                 password_verifier(password, salt)))
        account_row = {"workspace": self.author["workspace"],
                       "project": self.author["project"], "account": account,
                       "login": login, "password": password}
        return account_row, self.user(account_row)

    def finance_actors(self, setup):
        """Distinct allocator + approver managers alongside the recognizer."""
        allocator_account, allocator = self.extra_manager(
            "allocator", "Người phân bổ")
        approver_account, approver = self.extra_manager(
            "approver", "Người phê duyệt điều chỉnh")
        setup.update(allocator=allocator, allocator_account=allocator_account,
                     approver=approver, approver_account=approver_account)
        return setup

    def post_payable(self, caller, payload):
        return self.http(caller, "POST", self.payables_path, payload)

    def read_payable(self, caller, payable_id):
        return self.http(caller, "GET", f"{self.payables_path}/{payable_id}")

    def recognize_payload(self, claim_id, revision=1, *, key=None):
        return dict(action="recognize", key=key or str(uuid4()), claim_id=claim_id,
                    revision=revision)

    def evidence_payload(self, party_id, amount, reference, *, key=None,
                         paid_on="2026-12-09"):
        return dict(action="evidence", key=key or str(uuid4()), counterparty_id=party_id,
                    amount_vnd=amount, paid_on=paid_on, reference=reference, note=None)

    def allocate_payload(self, evidence_id, payable_id, amount, *, key=None):
        return dict(action="allocate", key=key or str(uuid4()), evidence_id=evidence_id,
                    allocations=[dict(payable_id=payable_id, amount_vnd=amount)])

    def recognized_basis(self, amount=30_000_000):
        setup = self.setup_basis()
        claim_id = self.approved_claim(setup, amount)
        status, payable = self.post_payable(
            setup["manager"], self.recognize_payload(claim_id))
        self.assertEqual(201, status, payable)
        setup.update(claim_id=claim_id, payable_id=payable["payable_id"],
                     payable=payable)
        # Recognizer stays setup["manager"]; allocator/approver are distinct.
        return self.finance_actors(setup)

    def count(self, table):
        return self.fixture.owner.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]

    # --- card fixture ----------------------------------------------------
    def test_finance_fixture_recognize_evidence_allocate_replay(self):
        setup = self.finance_actors(self.setup_basis())
        manager, party = setup["manager"], setup["party_id"]
        allocator = setup["allocator"]

        # Approve 30,000,000 -> 0 unapproved remainder. Approval alone is not an
        # obligation: a submitted (unapproved) revision can never be recognized.
        status, draft = self.post_claim(
            manager, self.create_payload(party, 30_000_000, setup["certificate_id"]))
        self.assertEqual(201, status, draft)
        claim_id = draft["claim_id"]
        status, error = self.post_payable(manager, self.recognize_payload(claim_id))
        self.assertEqual(409, status, error)
        self.assertEqual(0, self.count("payables"))
        status, submitted = self.post_claim(manager, dict(
            action="submit", key=str(uuid4()), claim_id=claim_id, revision=1))
        self.assertEqual(201, status, submitted)
        status, error = self.post_payable(manager, self.recognize_payload(claim_id))
        self.assertEqual(409, status, error)
        self.assertEqual(0, self.count("payables"))
        reviewer, _ = self.independent_manager()
        status, approved = self.post_claim(reviewer, dict(
            action="approve", key=str(uuid4()), claim_id=claim_id, revision=1, note="Đã duyệt"))
        self.assertEqual(201, status, approved)
        self.assertEqual("approved", approved["state"])
        # No unapproved remainder: every latest claim decision is an approval.
        self.assertEqual(0, self.fixture.owner.execute(
            """WITH latest AS (
                   SELECT DISTINCT ON (claim_id, revision) claim_id, revision, action
                   FROM claim_decisions ORDER BY claim_id, revision, seq DESC)
               SELECT count(*) AS n FROM payment_claims c
               JOIN claim_revisions r
                 ON (r.workspace_id, r.project_id, r.claim_id)
                  = (c.workspace_id, c.project_id, c.id)
               JOIN latest d ON d.claim_id=r.claim_id AND d.revision=r.revision
               WHERE c.workspace_id=%s AND c.project_id=%s AND d.action<>'approve'""",
            (self.author["workspace"], self.author["project"])).fetchone()["n"])

        # Recognize -> payable 30,000,000.
        recognize = self.recognize_payload(claim_id)
        status, payable = self.post_payable(manager, recognize)
        self.assertEqual(201, status, payable)
        self.assertEqual(("recognize", 30_000_000, 0, 30_000_000),
                         (payable["action"], payable["recognized_vnd"],
                          payable["allocated_vnd"], payable["remaining_vnd"]))
        self.assertEqual(1, self.count("payables"))
        payable_id = payable["payable_id"]

        # Record verified unallocated evidence 10,000,000 -> payable still 30,000,000.
        evidence_command = self.evidence_payload(party, 10_000_000, "UNC-2026-001")
        status, evidence = self.post_payable(manager, evidence_command)
        self.assertEqual(201, status, evidence)
        self.assertEqual((10_000_000, 0, 10_000_000),
                         (evidence["amount_vnd"], evidence["allocated_vnd"],
                          evidence["unallocated_vnd"]))
        self.assertTrue(evidence["verified_by"])
        self.assertTrue(evidence["verified_at"])
        status, detail = self.read_payable(manager, payable_id)
        self.assertEqual(200, status, detail)
        self.assertEqual((30_000_000, 0, 30_000_000),
                         (detail["recognized_vnd"], detail["allocated_vnd"],
                          detail["remaining_vnd"]))
        evidence_id = evidence["evidence_id"]

        # Explicit allocation 10,000,000 -> payable 20,000,000; evidence consumed exactly.
        # OD-4: the allocator is a distinct manager from recognizer/verifier.
        allocate = self.allocate_payload(evidence_id, payable_id, 10_000_000)
        status, allocation = self.post_payable(allocator, allocate)
        self.assertEqual(201, status, allocation)
        self.assertEqual((10_000_000, 0),
                         (allocation["allocated_vnd"], allocation["unallocated_vnd"]))
        self.assertEqual(20_000_000, allocation["allocations"][0]["payable_remaining_vnd"])
        status, detail = self.read_payable(manager, payable_id)
        self.assertEqual((30_000_000, 10_000_000, 20_000_000),
                         (detail["recognized_vnd"], detail["allocated_vnd"],
                          detail["remaining_vnd"]))
        self.assertEqual(1, len(detail["allocations"]))
        status, listing = self.http(manager, "GET", self.payables_path)
        self.assertEqual(200, status, listing)
        self.assertEqual([(30_000_000, 10_000_000, 20_000_000)],
                         [(row["recognized_vnd"], row["allocated_vnd"],
                           row["remaining_vnd"]) for row in listing["payables"]])
        self.assertEqual([(10_000_000, 10_000_000, 0)],
                         [(row["amount_vnd"], row["allocated_vnd"],
                           row["unallocated_vnd"]) for row in listing["evidence"]])

        # Exact replay of every command returns the original receipt unchanged.
        status, again = self.post_payable(manager, recognize)
        self.assertEqual(201, status, again)
        self.assertEqual(payable, again)
        status, again = self.post_payable(manager, evidence_command)
        self.assertEqual(201, status, again)
        self.assertEqual(evidence, again)
        status, again = self.post_payable(allocator, allocate)
        self.assertEqual(201, status, again)
        self.assertEqual(allocation, again)
        self.assertEqual((1, 1, 1),
                         (self.count("payables"), self.count("payment_evidence"),
                          self.count("payable_allocations")))
        status, detail = self.read_payable(manager, payable_id)
        self.assertEqual((10_000_000, 20_000_000),
                         (detail["allocated_vnd"], detail["remaining_vnd"]))

        # A new key cannot recognize the same claim or re-fund consumed evidence.
        self.assertEqual(409, self.post_payable(
            manager, self.recognize_payload(claim_id))[0])
        self.assertEqual(409, self.post_payable(
            allocator, self.allocate_payload(evidence_id, payable_id, 1))[0])
        self.assertEqual((1, 1), (self.count("payables"), self.count("payable_allocations")))

    def test_allocate_independence_denials_leave_no_state_or_receipt(self):
        # OD-4: verifier != allocator and recognizer != allocator, each 403
        # (visible-but-forbidden) with no allocation row and no receipt.
        setup = self.recognized_basis()
        manager, allocator, approver = (setup["manager"], setup["allocator"],
                                        setup["approver"])
        party, payable_id = setup["party_id"], setup["payable_id"]

        status, evidence = self.post_payable(
            manager, self.evidence_payload(party, 10_000_000, "UNC-IND-1"))
        self.assertEqual(201, status, evidence)
        denied = self.allocate_payload(evidence["evidence_id"], payable_id, 10_000_000)
        status, error = self.post_payable(manager, denied)
        self.assertEqual(403, status, error)
        self.assertEqual(0, self.count("payable_allocations"))
        self.assertEqual(404, self.http(
            manager, "GET", f"{self.payables_path}/commands/{denied['key']}")[0])

        # Evidence verified by the allocator: allocator (verifier) and the
        # recognizer are each forbidden; a third manager may allocate.
        status, evidence2 = self.post_payable(
            allocator, self.evidence_payload(party, 10_000_000, "UNC-IND-2"))
        self.assertEqual(201, status, evidence2)
        for caller in (manager, allocator):
            attempt = self.allocate_payload(evidence2["evidence_id"], payable_id, 10_000_000)
            self.assertEqual(403, self.post_payable(caller, attempt)[0])
            self.assertEqual(404, self.http(
                caller, "GET", f"{self.payables_path}/commands/{attempt['key']}")[0])
            self.assertEqual(0, self.count("payable_allocations"))
        status, allocation = self.post_payable(
            approver, self.allocate_payload(evidence2["evidence_id"], payable_id, 10_000_000))
        self.assertEqual(201, status, allocation)
        self.assertEqual(1, self.count("payable_allocations"))

    def test_concurrent_split_evidence_exhaustion_and_same_evidence_race(self):
        setup = self.recognized_basis()
        manager, party = setup["manager"], setup["party_id"]
        payable_id = setup["payable_id"]

        status, first = self.post_payable(
            manager, self.evidence_payload(party, 4_000_000, "UNC-SPLIT-4"))
        self.assertEqual(201, status, first)
        status, second = self.post_payable(
            manager, self.evidence_payload(party, 6_000_000, "UNC-SPLIT-6"))
        self.assertEqual(201, status, second)

        # Two independent connections allocate the split evidence concurrently,
        # as the distinct allocator (never the verifier/recognizer manager).
        scope = Scope(self.author["workspace"], self.author["project"],
                      setup["allocator_account"]["account"])
        commands = [self.allocate_payload(first["evidence_id"], payable_id, 4_000_000),
                    self.allocate_payload(second["evidence_id"], payable_id, 6_000_000)]
        connections = [self.fixture.runtime(), self.fixture.runtime()]
        barrier = Barrier(2)

        def allocate(connection, command):
            barrier.wait()
            try:
                return 201, payables.change(connection, scope, command)
            except MaterialError as error:
                return error.status, None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(allocate, connections, commands))
        self.assertEqual([201, 201], sorted(status for status, _ in outcomes))

        status, detail = self.read_payable(manager, payable_id)
        self.assertEqual((10_000_000, 20_000_000),
                         (detail["allocated_vnd"], detail["remaining_vnd"]))
        # No rounding drift: exact integer totals, no negative values anywhere.
        self.assertEqual(10_000_000, self.fixture.owner.execute(
            "SELECT COALESCE(sum(amount_vnd),0)::bigint AS s FROM payable_allocations"
        ).fetchone()["s"])
        self.assertEqual(0, self.fixture.owner.execute(
            """SELECT count(*) AS n FROM payable_allocations WHERE amount_vnd <= 0"""
        ).fetchone()["n"])

        # Consumed evidence cannot fund a further 1 VND allocation.
        status, error = self.post_payable(
            setup["allocator"], self.allocate_payload(first["evidence_id"], payable_id, 1))
        self.assertEqual(409, status, error)
        self.assertEqual(10_000_000, self.fixture.owner.execute(
            "SELECT COALESCE(sum(amount_vnd),0)::bigint AS s FROM payable_allocations"
        ).fetchone()["s"])

        # Same evidence, two independent connections: exactly one commits.
        status, third = self.post_payable(
            manager, self.evidence_payload(party, 4_000_000, "UNC-RACE-4"))
        self.assertEqual(201, status, third)
        race = [self.allocate_payload(third["evidence_id"], payable_id, 4_000_000)
                for _ in range(2)]
        connections = [self.fixture.runtime(), self.fixture.runtime()]
        barrier = Barrier(2)

        def race_allocate(connection, command):
            barrier.wait()
            try:
                return 201, payables.change(connection, scope, command)
            except MaterialError as error:
                return error.status, None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(race_allocate, connections, race))
        self.assertEqual([201, 409], sorted(status for status, _ in outcomes))
        status, detail = self.read_payable(manager, payable_id)
        self.assertEqual((14_000_000, 16_000_000),
                         (detail["allocated_vnd"], detail["remaining_vnd"]))
        used = self.fixture.owner.execute(
            """SELECT COALESCE(sum(amount_vnd),0)::bigint AS s FROM payable_allocations
               WHERE evidence_id=%s""", (third["evidence_id"],)).fetchone()["s"]
        self.assertEqual(4_000_000, used)

    def test_isolation_other_party_and_project(self):
        setup = self.recognized_basis()
        manager, payable_id = setup["manager"], setup["payable_id"]

        # Another counterparty's payment cannot fund this obligation.
        other_party, _, _ = self.counterparty(
            manager, "subcontractor", "Nhà thầu phụ B", code="S1", kind="subcontract",
            boq_version=setup["boq_version"], item_id=setup["item_id"])
        status, foreign = self.post_payable(
            manager, self.evidence_payload(other_party, 10_000_000, "UNC-FOREIGN-1"))
        self.assertEqual(201, status, foreign)
        status, error = self.post_payable(
            setup["allocator"], self.allocate_payload(
                foreign["evidence_id"], payable_id, 10_000_000))
        self.assertEqual(409, status, error)
        self.assertEqual(0, self.count("payable_allocations"))

        # The same rejection holds for a direct service call on a runtime connection.
        connection = self.fixture.runtime()
        scope = Scope(self.author["workspace"], self.author["project"],
                      setup["allocator_account"]["account"])
        with self.assertRaises(MaterialError) as denied:
            payables.change(connection, scope, self.allocate_payload(
                foreign["evidence_id"], payable_id, 10_000_000))
        self.assertEqual(409, denied.exception.status)

        # Another tenant sees nothing and cannot recognize this claim.
        outsider = self.user(self.outsider)
        self.assertEqual(404, self.http(outsider, "GET", self.payables_path)[0])
        self.assertEqual(404, self.http(
            outsider, "GET", f"{self.payables_path}/{payable_id}")[0])
        self.assertEqual(404, self.http(
            outsider, "POST", self.payables_path,
            self.recognize_payload(setup["claim_id"]))[0])

        # A second project in the same workspace cannot reference this claim.
        project_b = uuid4()
        self.fixture.owner.execute("INSERT INTO projects VALUES (%s,%s,%s)",
                                   (self.author["workspace"], project_b, "Công trường C"))
        self.fixture.owner.execute(
            "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
            (self.author["workspace"], project_b, self.manager["account"]))
        path_b = f"/api/workspaces/{self.author['workspace']}/projects/{project_b}/payables"
        status, listing = self.http(manager, "GET", path_b)
        self.assertEqual(200, status, listing)
        self.assertEqual(([], []), (listing["payables"], listing["evidence"]))
        self.assertEqual(404, self.http(
            manager, "POST", path_b, self.recognize_payload(setup["claim_id"]))[0])
        self.assertEqual(1, self.count("payables"))

        # Party-scoped filters only expose that party's obligations/evidence.
        status, listing = self.http(
            manager, "GET", f"{self.payables_path}?party_type=owner&party_id={setup['party_id']}")
        self.assertEqual(200, status, listing)
        self.assertEqual([payable_id], [row["payable_id"] for row in listing["payables"]])
        status, listing = self.http(
            manager, "GET",
            f"{self.payables_path}?party_type=subcontract&party_id={other_party}")
        self.assertEqual(200, status, listing)
        self.assertEqual([], listing["payables"])
        self.assertEqual(1, len(listing["evidence"]))

    def test_adjustments_replay_and_schema_backstops(self):
        setup = self.recognized_basis()
        manager, party = setup["manager"], setup["party_id"]
        allocator, approver = setup["allocator"], setup["approver"]
        payable_id = setup["payable_id"]
        status, evidence = self.post_payable(
            manager, self.evidence_payload(party, 20_000_000, "UNC-ADJ-1"))
        self.assertEqual(201, status, evidence)
        status, allocation = self.post_payable(
            allocator, self.allocate_payload(
                evidence["evidence_id"], payable_id, 20_000_000))
        self.assertEqual(201, status, allocation)

        # OD-4 two-step: the allocator proposes (pending, no balance effect);
        # a second tiny proposal is valid now but stale after the first lands.
        propose = dict(action="propose_adjustment", key=str(uuid4()),
                       payable_id=payable_id, delta_vnd=-10_000_000,
                       reason="Giảm theo biên bản đối chiếu")
        status, proposed = self.post_payable(allocator, propose)
        self.assertEqual(201, status, proposed)
        self.assertEqual(("propose_adjustment", "pending", None),
                         (proposed["action"], proposed["status"],
                          proposed["approved_by"]))
        self.assertEqual(str(setup["allocator_account"]["account"]),
                         proposed["proposed_by"])
        self.assertEqual((30_000_000, 20_000_000, 10_000_000),
                         (proposed["adjusted_vnd"], proposed["allocated_vnd"],
                          proposed["remaining_vnd"]))
        status, proposed_b = self.post_payable(allocator, dict(
            action="propose_adjustment", key=str(uuid4()), payable_id=payable_id,
            delta_vnd=-1, reason="Không được âm"))
        self.assertEqual(201, status, proposed_b)
        status, detail = self.read_payable(manager, payable_id)
        self.assertEqual((0, 10_000_000),
                         (detail["adjustment_vnd"], detail["remaining_vnd"]))
        self.assertEqual([("pending", None), ("pending", None)],
                         [(row["status"], row["approved_by"])
                          for row in detail["adjustments"]])

        # Proposer and recognizer may not approve: 403, no state, no receipt.
        for caller in (allocator, manager):
            attempt = dict(action="approve_adjustment", key=str(uuid4()),
                           adjustment_id=proposed["adjustment_id"])
            self.assertEqual(403, self.post_payable(caller, attempt)[0])
            self.assertEqual(404, self.http(
                caller, "GET", f"{self.payables_path}/commands/{attempt['key']}")[0])
        self.assertEqual(2, self.count("payable_adjustments"))

        # The independent approver lands the first proposal exactly once.
        approve = dict(action="approve_adjustment", key=str(uuid4()),
                       adjustment_id=proposed["adjustment_id"])
        status, approved = self.post_payable(approver, approve)
        self.assertEqual(201, status, approved)
        self.assertEqual(("approve_adjustment", "approved",
                          str(setup["approver_account"]["account"])),
                         (approved["action"], approved["status"],
                          approved["approved_by"]))
        self.assertEqual((20_000_000, 20_000_000, 0),
                         (approved["adjusted_vnd"], approved["allocated_vnd"],
                          approved["remaining_vnd"]))
        # Exact replays return the committed receipts (receipt lookup precedes
        # independence/state checks): approve again by the approver, propose
        # again by the proposer, both unchanged instead of 409/403.
        status, replay = self.post_payable(approver, approve)
        self.assertEqual(201, status, replay)
        self.assertEqual(approved, replay)
        status, replay = self.post_payable(allocator, propose)
        self.assertEqual(201, status, replay)
        self.assertEqual(proposed, replay)
        self.assertEqual(2, self.count("payable_adjustments"))

        # The stale second proposal would take the balance negative at
        # approval time: 409, still pending, and no receipt for the attempt.
        stale = dict(action="approve_adjustment", key=str(uuid4()),
                     adjustment_id=proposed_b["adjustment_id"])
        self.assertEqual(409, self.post_payable(approver, stale)[0])
        self.assertEqual(404, self.http(
            approver, "GET", f"{self.payables_path}/commands/{stale['key']}")[0])
        status, detail = self.read_payable(manager, payable_id)
        self.assertEqual({proposed["adjustment_id"]: "approved",
                          proposed_b["adjustment_id"]: "pending"},
                         {row["adjustment_id"]: row["status"]
                          for row in detail["adjustments"]})

        # History is immutable even for the schema owner.
        for statement, params in (
                ("UPDATE payables SET amount_vnd=1 WHERE id=%s", (payable_id,)),
                ("DELETE FROM payment_evidence WHERE id=%s", (evidence["evidence_id"],)),
                ("UPDATE payable_allocations SET amount_vnd=1 WHERE payable_id=%s",
                 (payable_id,)),
                ("UPDATE payable_adjustments SET delta_vnd=1 WHERE payable_id=%s",
                 (payable_id,))):
            with self.assertRaises(Exception):
                with self.fixture.owner.transaction():
                    self.fixture.owner.execute(statement, params)
        self.assertEqual(30_000_000, self.fixture.owner.execute(
            "SELECT amount_vnd FROM payables WHERE id=%s", (payable_id,)
        ).fetchone()["amount_vnd"])

        # Direct SQL cannot recognize an unapproved claim or over-consume evidence.
        status, draft = self.post_claim(
            manager, self.create_payload(party, 1_000_000, setup["certificate_id"]))
        self.assertEqual(201, status, draft)
        with self.assertRaises(Exception):
            with self.fixture.owner.transaction():
                self.fixture.owner.execute(
                    """INSERT INTO payables (workspace_id, project_id, id, claim_id,
                        claim_revision, party_type, party_id, amount_vnd, recognized_by)
                       VALUES (%s,%s,%s,%s,1,'owner',%s,1000000,%s)""",
                    (self.author["workspace"], self.author["project"], uuid4(),
                     draft["claim_id"], party, self.manager["account"]))
        with self.assertRaises(Exception):
            with self.fixture.owner.transaction():
                self.fixture.owner.execute(
                    """INSERT INTO payable_allocations (workspace_id, project_id, id,
                        evidence_id, payable_id, amount_vnd, actor_id)
                       VALUES (%s,%s,%s,%s,%s,20000001,%s)""",
                    (self.author["workspace"], self.author["project"], uuid4(),
                     evidence["evidence_id"], payable_id, setup["allocator_account"]["account"]))

        # Manager authority and integer-only money at both API and service layers.
        member = setup["member"]
        self.assertEqual(403, self.post_payable(member, dict(
            action="evidence", key=str(uuid4()), counterparty_id=party,
            amount_vnd=1_000_000, paid_on="2026-12-09", reference="UNC-M", note=None))[0])
        connection = self.fixture.runtime()
        scope = Scope(self.author["workspace"], self.author["project"],
                      self.author["account"])
        with self.assertRaises(MaterialError) as denied:
            payables.change(connection, scope, self.evidence_payload(
                party, 1_000_000, "UNC-M2"))
        self.assertEqual(403, denied.exception.status)
        for amount in ("1000000", 1.0, True):
            payload = self.evidence_payload(party, 1_000_000, "UNC-BAD")
            payload.update(amount_vnd=amount)
            self.assertEqual(400, self.post_payable(manager, payload)[0], amount)
        self.assertEqual(400, self.post_payable(manager, dict(
            action="evidence", key=str(uuid4()), counterparty_id=party,
            amount_vnd=1000, paid_on="2026-12-09", reference="", note=None))[0])
        self.assertEqual(400, self.post_payable(manager, dict(
            action="allocate", key=str(uuid4()), evidence_id=evidence["evidence_id"],
            allocations=[dict(payable_id=payable_id, amount_vnd=1),
                         dict(payable_id=payable_id, amount_vnd=1)]))[0])
        self.assertEqual(400, self.post_payable(manager, dict(
            action="propose_adjustment", key=str(uuid4()), payable_id=payable_id,
            delta_vnd=0, reason="Không đổi"))[0])
        self.assertEqual(400, self.post_payable(manager, dict(
            action="adjust", key=str(uuid4()), payable_id=payable_id,
            delta_vnd=-1, reason="Lệnh một bước cũ"))[0])
        self.assertEqual(400, self.post_payable(manager, {"action": "unknown"})[0])
        self.assertEqual(404, self.http(manager, "GET",
                                        f"{self.payables_path}/{uuid4()}")[0])
        self.assertEqual(404, self.http(manager, "GET",
                                        f"{self.payables_path}/commands/{uuid4()}")[0])
        self.assertEqual(400, self.http(manager, "GET",
                                        self.payables_path + "?party_type=owner")[0])

    def test_api_pages_and_unapproved_recognition_is_impossible(self):
        for asset, media, needle in (("/payables", "text/html", "Công nợ phải trả"),
                                     ("/payables.js", "text/javascript", "payablesBase")):
            with urlopen(self.primary + asset, timeout=10) as response:
                self.assertEqual(200, response.status)
                self.assertIn(media, response.headers.get("Content-Type", ""))
                self.assertIn(needle, response.read().decode("utf-8"))
        self.assertIn("payables.js", (BASE / "payables.html").read_text("utf-8"))
        self.assertIn("open-payables", (BASE / "index.html").read_text("utf-8"))
        manager = self.user(self.manager)
        status, listing = self.http(manager, "GET", self.payables_path)
        self.assertEqual(200, status, listing)
        self.assertEqual(([], []), (listing["payables"], listing["evidence"]))
        self.assertEqual(400, self.http(manager, "POST", self.payables_path,
                                        {"action": "recognize"})[0])
        self.assertEqual(405, self.http(manager, "PUT", self.payables_path)[0])
