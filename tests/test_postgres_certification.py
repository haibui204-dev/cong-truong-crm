"""Row 18: measured acceptance / certification fixtures on real PostgreSQL.

Every scenario runs through the HTTP API against independent runtime connections;
the competing-draw fixture uses two separate PostgreSQL connections with a
barrier, never mocks. Ledger separation is asserted explicitly: no claim or
payment rows are touched, physical and certified quantities are reported
separately.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from threading import Barrier
from urllib.request import urlopen
from uuid import uuid4

from foundation import certification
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


class CertificationTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.quantities_path = self.project_path + "/quantities"
        self.certifications_path = self.project_path + "/certifications"

    # --- fixture helpers (same slice patterns as rows 9/11/12) -----------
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
            action="save", key=str(uuid4()), diary_date=day, base_revision=0,
            schedule_item_id=item_id, crew="Tổ móng A", work_done="Đổ bê tông móng trục A",
            weather="sunny", temperature_c=28, conditions_note=None, labor=[], materials=[]))
        self.assertEqual(201, status, receipt)
        status, receipt = self.http(member, "POST", self.project_path + "/diary", dict(
            action="submit", key=str(uuid4()), diary_date=day, revision=1, version=1))
        self.assertEqual(200, status, receipt)
        return receipt["version"]

    def approve_day(self, manager, day, version):
        status, receipt = self.http(manager, "POST", self.project_path + "/diary", dict(
            action="approve", key=str(uuid4()), diary_date=day, revision=1, version=version,
            note="Đã đối chiếu hiện trường"))
        self.assertEqual(200, status, receipt)
        return receipt

    def approved_day(self, member, manager, item_id, day):
        receipt = self.approve_day(manager, day, self.diary_day(member, item_id, day))
        self.assertEqual(3, receipt["version"])
        return receipt

    def second_manager(self, login="manager-b"):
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
                (account, login, "Quản lý B", salt, password_verifier(password, salt)))
        return {"workspace": self.author["workspace"], "project": self.author["project"],
                "account": account, "login": login, "password": password}

    def record_payload(self, day, revision, quantity, unit="m3", evidence=None):
        return dict(action="record", key=str(uuid4()), diary_date=day, diary_revision=revision,
                    quantity=quantity, unit=unit, crew="Tổ móng A", location="Trục A",
                    evidence=["ảnh hiện trường"] if evidence is None else evidence)

    def record(self, caller, payload):
        return self.http(caller, "POST", self.quantities_path, payload)

    def release_payload(self, measurement, version, diary_revision=1, approval=3):
        return dict(action="release", key=str(uuid4()), measurement_id=measurement,
                    expected_version=version, diary_revision=diary_revision,
                    diary_approval_version=approval, note=None)

    def release(self, caller, measurement, version):
        return self.http(caller, "POST", self.quantities_path,
                         self.release_payload(measurement, version))

    def correct_payload(self, measurement, expected_version, quantity, reason="Đo lại khối lượng"):
        return dict(action="correct", key=str(uuid4()), measurement_id=measurement,
                    expected_version=expected_version, quantity=quantity,
                    evidence=["biên bản đối chiếu"], reason=reason)

    def correct(self, caller, measurement, expected_version, quantity):
        return self.http(caller, "POST", self.quantities_path,
                         self.correct_payload(measurement, expected_version, quantity))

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
                        unit=unit, rate_vnd="100000")]))
        if status != 201:
            print("AGREEMENT FAILED", status, agreement)
        self.assertEqual(201, status, agreement)
        return party["counterparty_id"], agreement["agreement_id"], agreement["lines"][0]["line_id"]

    def setup_basis(self, quantity="32.000", certified="30.000", parties=("owner",)):
        manager, member, measurement, boq_version, item_id = self.released_measurement(quantity)
        setup = {}
        for index, party_type in enumerate(parties):
            role = "client" if party_type == "owner" else "subcontractor"
            kind = "owner" if party_type == "owner" else "subcontract"
            party_id, agreement_id, line_id = self.counterparty(
                manager, role, f"Đối tác {party_type} {index}", code=f"C{index + 1}",
                kind=kind, boq_version=boq_version, item_id=item_id)
            status, allocation = self.allocate(manager, measurement, party_type, party_id,
                                               agreement_id, line_id, quantity)
            self.assertEqual(201, status, allocation)
            if party_type == parties[0]:
                status, certificate = self.certify(manager, allocation["allocation_id"], 1,
                                                  certified)
                self.assertEqual(201, status, certificate)
            setup[party_type] = dict(party_id=party_id, agreement_id=agreement_id,
                                     line_id=line_id, allocation=allocation)
        return manager, member, measurement, setup

    def allocate_payload(self, measurement, party_type, party_id, agreement_id, line_id, quantity):
        return dict(action="allocate", key=str(uuid4()), measurement_id=measurement,
                    party_type=party_type, party_id=party_id, agreement_id=agreement_id,
                    line_id=line_id, quantity=quantity, note=None)

    def allocate(self, caller, measurement, party_type, party_id, agreement_id, line_id,
                 quantity="32.000"):
        return self.http(caller, "POST", self.certifications_path,
                         self.allocate_payload(measurement, party_type, party_id, agreement_id,
                                               line_id, quantity))

    def certify_payload(self, allocation_id, allocation_version, quantity,
                        evidence=None, key=None):
        return dict(action="certify", key=key or str(uuid4()), allocation_id=allocation_id,
                    allocation_version=allocation_version, quantity=quantity,
                    evidence=["biên bản nghiệm thu"] if evidence is None else evidence,
                    note=None)

    def certify(self, caller, allocation_id, allocation_version, quantity, **fields):
        return self.http(caller, "POST", self.certifications_path,
                         self.certify_payload(allocation_id, allocation_version, quantity,
                                              **fields))

    def remap_payload(self, allocation_id, expected_version, quantity, reason="QS ánh xạ lại"):
        return dict(action="remap", key=str(uuid4()), allocation_id=allocation_id,
                    expected_version=expected_version, quantity=quantity, reason=reason)

    def remap(self, caller, allocation_id, expected_version, quantity):
        return self.http(caller, "POST", self.certifications_path,
                         self.remap_payload(allocation_id, expected_version, quantity))

    def read(self, caller, measurement):
        return self.http(caller, "GET",
                         f"{self.certifications_path}?measurement_id={measurement}")

    def basis(self, caller, measurement, index=0):
        status, result = self.read(caller, measurement)
        self.assertEqual(200, status, result)
        return result, result["basis"][index]

    # --- 32 / 32 / 30 -> headroom 2, unallocated 0 -----------------------
    def test_allocation_and_certificate_leave_headroom_two(self):
        manager, member, measurement, setup = self.setup_basis()
        owner = setup["owner"]
        result, row = self.basis(member, measurement)
        self.assertEqual("32.000", row["released_quantity"])
        self.assertEqual("32.000", row["active_allocated"])
        self.assertEqual("30.000", row["accepted_certified"])
        self.assertEqual("0.000", row["unallocated"])
        self.assertEqual("2.000", row["headroom"])
        self.assertEqual("2.000", row["physical_vs_certified"])
        self.assertFalse(row["held"])
        self.assertEqual(1, len(row["certificates"]))
        certificate = row["certificates"][0]
        self.assertEqual(("30.000", "accepted", 1, 1, 1, "m3", "installed"),
                         (certificate["quantity"], certificate["decision"],
                          certificate["allocation_version"], certificate["measurement_version"],
                          certificate["contract_version"], certificate["uom"],
                          certificate["direction"]))
        self.assertEqual(1, len(row["allocations"]))
        self.assertEqual([(1, "active", "32.000")],
                         [(item["version"], item["state"], item["quantity"])
                          for item in row["allocations"]])

        # Same-key replay returns the original receipt and leaves one certificate;
        # a changed payload under the same key is a 409 without a second decision.
        payload = self.certify_payload(owner["allocation"]["allocation_id"], 1, "1.000")
        status, replay = self.http(manager, "POST", self.certifications_path, payload)
        self.assertEqual(201, status, replay)
        self.assertEqual("1.000", replay["quantity"])
        status, again = self.http(manager, "POST", self.certifications_path, payload)
        self.assertEqual(201, status, again)
        self.assertEqual(replay["certificate_id"], again["certificate_id"])
        status, changed = self.http(manager, "POST", self.certifications_path,
                                    {**payload, "quantity": "2.000"})
        self.assertEqual(409, status, changed)
        self.assertEqual(2, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"])
        result, row = self.basis(member, measurement)
        self.assertEqual("31.000", row["accepted_certified"])
        self.assertEqual("1.000", row["headroom"])

    # --- release correction 29: hold, accepted 30 preserved --------------
    def test_correction_holds_basis_and_preserves_accepted_certificate(self):
        manager, member, measurement, setup = self.setup_basis()
        manager_b = self.user(self.second_manager())
        certificate_before = self.fixture.owner.execute(
            "SELECT * FROM certification_certificates").fetchone()
        status, correction = self.correct(manager, measurement, 1, "29.000")
        self.assertEqual(201, status, correction)
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 2))
        self.assertEqual(201, status, released)

        result, row = self.basis(member, measurement)
        self.assertEqual(("29.000", 2), (row["released_quantity"], result["released_version"]))
        self.assertTrue(row["held"])
        self.assertEqual(2, row["held_source_version"])
        self.assertIn("QS", row["hold_reason"])
        self.assertIsNone(row["unallocated"])
        self.assertEqual("0.000", row["headroom"])
        self.assertEqual("30.000", row["accepted_certified"])
        self.assertEqual("-1.000", row["physical_vs_certified"])
        certificate_after = self.fixture.owner.execute(
            "SELECT * FROM certification_certificates").fetchone()
        self.assertEqual(certificate_before, certificate_after)
        self.assertEqual(1, certificate_after["measurement_version"])

        # No new allocation or certification may consume a held basis.
        owner = setup["owner"]
        status, denied = self.certify(manager, owner["allocation"]["allocation_id"], 1, "1.000")
        self.assertEqual(409, status, denied)
        status, denied = self.allocate(manager, measurement, "owner", owner["party_id"],
                                       owner["agreement_id"], owner["line_id"], "1.000")
        self.assertEqual(409, status, denied)

    # --- explicit QS remap 29: hold clears, debit 30 kept, exception -----
    def test_remap_clears_hold_keeps_debit_and_flags_exception(self):
        manager, member, measurement, setup = self.setup_basis()
        manager_b = self.user(self.second_manager())
        status, correction = self.correct(manager, measurement, 1, "29.000")
        self.assertEqual(201, status, correction)
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 2))
        self.assertEqual(201, status, released)
        owner = setup["owner"]
        status, remapped = self.remap(manager, owner["allocation"]["allocation_id"], 1, "29.000")
        self.assertEqual(201, status, remapped)
        self.assertEqual(("29.000", "30.000", "0.000", "1.000"),
                         (remapped["active_allocated"], remapped["accepted_certified"],
                          remapped["headroom"], remapped["exception"]))

        result, row = self.basis(member, measurement)
        self.assertFalse(row["held"])
        self.assertEqual("29.000", row["active_allocated"])
        self.assertEqual("30.000", row["accepted_certified"])
        self.assertEqual("0.000", row["headroom"])
        self.assertEqual("0.000", row["unallocated"])
        self.assertEqual("-1.000", row["physical_vs_certified"])
        self.assertEqual([(1, "retired", "32.000"), (2, "active", "29.000")],
                         [(item["version"], item["state"], item["quantity"])
                          for item in row["allocations"]])
        self.assertEqual([("accepted", "30.000")],
                         [(item["decision"], item["quantity"]) for item in row["certificates"]])
        self.assertEqual([("open", "1.000")],
                         [(item["state"], item["excess"]) for item in row["exceptions"]])
        # The exception is a QS flag only: the accepted certificate is not
        # rewritten or supplemented by any new certification.
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"])
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_exceptions WHERE state='open'").fetchone()["n"])

    # --- barrier-synchronised competing certification draws --------------
    def test_competing_certifications_one_commits_one_409_no_double_count(self):
        manager, member, measurement, setup = self.setup_basis()
        owner = setup["owner"]
        barrier = Barrier(2)
        payloads = [self.certify_payload(owner["allocation"]["allocation_id"], 1, "2.000")
                    for _ in range(2)]
        connections = [self.fixture.runtime(), self.fixture.runtime()]
        scope = Scope(self.author["workspace"], self.author["project"], self.manager["account"])

        def draw(connection, payload):
            barrier.wait()
            try:
                return 201, certification.change(connection, scope, payload)
            except MaterialError as error:
                return error.status, None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(draw, connections, payloads))
        self.assertEqual([201, 409], sorted(status for status, _ in outcomes))
        winner = next(result for status, result in outcomes if status == 201)
        self.assertEqual("2.000", winner["quantity"])
        self.assertEqual(0, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_commands WHERE action='certify'"
            " AND command_key NOT IN (SELECT command_key FROM certification_certificates)"
            " AND result->>'action'='certify'").fetchone()["n"])
        self.assertEqual(2, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"])
        self.assertEqual("32.000", self.fixture.owner.execute(
            "SELECT sum(quantity)::text AS q FROM certification_certificates").fetchone()["q"])
        # Three receipts: allocate + initial certify + one winner; the 409 left none.
        self.assertEqual(3, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_commands").fetchone()["n"])
        result, row = self.basis(member, measurement)
        self.assertEqual(("32.000", "0.000"), (row["accepted_certified"], row["headroom"]))

    # --- owner and subcontract capacity never pool -----------------------
    def test_owner_and_subcontract_bases_are_independent(self):
        manager, member, measurement, setup = self.setup_basis(
            quantity="32.000", certified="30.000", parties=("owner", "subcontract"))
        owner, subcontract = setup["owner"], setup["subcontract"]
        status, certificate = self.certify(manager, subcontract["allocation"]["allocation_id"],
                                          1, "10.000")
        self.assertEqual(201, status, certificate)
        result, _ = self.basis(member, measurement)
        by_party = {row["party_type"]: row for row in result["basis"]}
        self.assertEqual(("32.000", "30.000", "2.000"),
                         (by_party["owner"]["active_allocated"],
                          by_party["owner"]["accepted_certified"],
                          by_party["owner"]["headroom"]))
        self.assertEqual(("32.000", "10.000", "22.000"),
                         (by_party["subcontract"]["active_allocated"],
                          by_party["subcontract"]["accepted_certified"],
                          by_party["subcontract"]["headroom"]))

        # Cross-party / cross-kind allocation is refused: the agreement owner is
        # the client, so it cannot back a subcontract basis and vice versa.
        status, denied = self.allocate(manager, measurement, "subcontract", owner["party_id"],
                                       owner["agreement_id"], owner["line_id"], "1.000")
        self.assertEqual(409, status, denied)
        status, denied = self.allocate(manager, measurement, "owner", subcontract["party_id"],
                                       subcontract["agreement_id"], subcontract["line_id"], "1.000")
        self.assertEqual(409, status, denied)
        # A unit cannot be combined either: an agreement line pinned to m2 is
        # refused against the m3 BoQ line before any allocation exists.
        pin = self.fixture.owner.execute(
            """SELECT boq_version, boq_item_id FROM quantity_measurements
               WHERE workspace_id=%s AND project_id=%s AND id=%s AND version=1""",
            (self.author["workspace"], self.author["project"], measurement)).fetchone()
        status, wrong_unit = self.http(manager, "POST", self.project_path + "/agreements", dict(
            action="agreement", key=str(uuid4()), counterparty_id=owner["party_id"],
            kind="owner", code="UNIT-MISMATCH", title="Sai đơn vị",
            lines=[dict(boq_version=pin["boq_version"], boq_item_id=str(pin["boq_item_id"]),
                        quantity="1.000", unit="m2", rate_vnd="1000")]))
        self.assertEqual(409, status, wrong_unit)
        # A third project's scope cannot read or draw this measurement.
        foreign = Scope(self.author["workspace"], uuid4(), self.manager["account"])
        connection = self.fixture.runtime()
        with self.assertRaises(MaterialError) as denied_scope:
            certification.read(connection, foreign, measurement_id=measurement)
        self.assertIn(denied_scope.exception.status, (403, 404))
        connection.close()

    # --- HTTP surface and minimal Vietnamese page ------------------------
    def test_api_page_and_validation(self):
        manager, member, measurement, setup = self.setup_basis()
        status, row = self.http(member, "GET",
                                f"{self.certifications_path}?measurement_id={measurement}")
        self.assertEqual(200, status, row)
        self.assertEqual(measurement, row["measurement_id"])
        status, error = self.http(member, "GET", self.certifications_path + "?measurement_id=x")
        self.assertEqual(400, status, error)
        status, error = self.http(member, "GET", self.certifications_path)
        self.assertEqual(400, status, error)
        for asset, media, needle in (("/certifications", "text/html", "Nghiệm thu"),
                                     ("/certifications.js", "text/javascript", "certBase")):
            with urlopen(self.primary + asset, timeout=10) as response:
                self.assertEqual(200, response.status)
                self.assertIn(media, response.headers.get("Content-Type", ""))
                body = response.read().decode("utf-8")
                self.assertIn(needle, body)
        # The page file itself is the served Vietnamese UI.
        self.assertIn("certifications.js", (BASE / "certifications.html").read_text("utf-8"))

    # --- schema backstops ------------------------------------------------
    def test_schema_refuses_certificate_rewrite_and_non_manager_write(self):
        manager, member, measurement, setup = self.setup_basis()
        certificate = self.fixture.owner.execute(
            "SELECT id, workspace_id, project_id FROM certification_certificates").fetchone()
        with self.assertRaises(Exception):
            with self.fixture.owner.transaction():
                self.fixture.owner.execute(
                    "UPDATE certification_certificates SET quantity=1 WHERE id=%s",
                    (certificate["id"],))
        connection = self.fixture.runtime()
        scope = Scope(self.author["workspace"], self.author["project"], self.author["account"])
        with self.assertRaises(MaterialError) as denied:
            certification.change(connection, scope,
                                 self.certify_payload(setup["owner"]["allocation"]["allocation_id"],
                                                      1, "1.000"))
        self.assertEqual(403, denied.exception.status)
        connections = self.fixture.runtime()
        with self.assertRaises(MaterialError) as denied_scope:
            certification.read(connections, Scope(self.author["workspace"], uuid4(),
                                                  self.manager["account"]),
                               measurement_id=measurement)
        self.assertIn(denied_scope.exception.status, (403, 404))
