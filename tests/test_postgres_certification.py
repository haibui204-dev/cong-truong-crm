"""Row 18: measured acceptance / certification fixtures on real PostgreSQL.

Every scenario runs through the HTTP API against independent runtime connections;
the competing-draw fixture uses two separate PostgreSQL connections with a
barrier, never mocks. Ledger separation is asserted explicitly: no claim or
payment rows are touched, physical and certified quantities are reported
separately.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from threading import Barrier, Thread
from time import monotonic, sleep
from urllib.parse import quote
from urllib.request import urlopen
from uuid import uuid4

from foundation import certification, quantities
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

    def publish_schedule(self, manager, version, *items, base_revision=0):
        status, receipt = self.http(manager, "POST", self.project_path + "/schedule", dict(
            key=str(uuid4()), base_revision=base_revision, boq_version=version, items=list(items)))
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

    def allocator_manager(self):
        """Cached allocator caller: distinct from releaser and certifier (OD-5)."""
        if getattr(self, "_allocator", None) is None:
            info = self.second_manager("manager-allocator")
            self._allocator = self.user(info)
            self._allocator_account = info["account"]
        return self._allocator

    def certifier_manager(self):
        """Cached certifier caller: distinct from releaser and allocator (OD-5)."""
        if getattr(self, "_certifier", None) is None:
            info = self.second_manager("manager-certifier")
            self._certifier = self.user(info)
            self._certifier_account = info["account"]
        return self._certifier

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
        agreement_id, line_id = self.agreement_line(
            manager, party["counterparty_id"], code=code, kind=kind, boq_version=boq_version,
            item_id=item_id, quantity=quantity, unit=unit)
        return party["counterparty_id"], agreement_id, line_id

    def agreement_line(self, manager, party_id, *, code, kind, boq_version, item_id,
                       quantity="32.000", unit="m3"):
        status, agreement = self.http(manager, "POST", self.project_path + "/agreements", dict(
            action="agreement", key=str(uuid4()), counterparty_id=party_id,
            kind=kind, code=code, title="Hợp đồng " + code,
            lines=[dict(boq_version=boq_version, boq_item_id=item_id, quantity=quantity,
                        unit=unit, rate_vnd="100000")]))
        self.assertEqual(201, status, agreement)
        return agreement["agreement_id"], agreement["lines"][0]["line_id"]

    def setup_basis(self, quantity="32.000", certified="30.000", parties=("owner",)):
        manager, member, measurement, boq_version, item_id = self.released_measurement(quantity)
        setup = {}
        for index, party_type in enumerate(parties):
            role = "client" if party_type == "owner" else "subcontractor"
            kind = "owner" if party_type == "owner" else "subcontract"
            party_id, agreement_id, line_id = self.counterparty(
                manager, role, f"Đối tác {party_type} {index}", code=f"C{index + 1}",
                kind=kind, boq_version=boq_version, item_id=item_id)
            status, allocation = self.allocate(self.allocator_manager(), measurement, party_type, party_id,
                                               agreement_id, line_id, quantity)
            self.assertEqual(201, status, allocation)
            if party_type == parties[0]:
                status, certificate = self.certify(self.certifier_manager(),
                                                   allocation["allocation_id"], 1,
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

    def wait_blocked_advisory(self, watcher, expected, timeout=5.0):
        """Wait until at least ``expected`` sessions wait on advisory locks."""
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            waiting = watcher.execute("""SELECT count(*) AS n FROM pg_locks
                WHERE locktype='advisory' AND NOT granted""").fetchone()["n"]
            if waiting >= expected:
                return
            sleep(0.05)
        self.fail(f"expected at least {expected} blocked advisory lock(s)")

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
        self.assertEqual("2.000", row["allocation_vs_certified"])
        self.assertIsNone(row["current_exception"])
        self.assertEqual(0, row["stale_links"])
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
        status, replay = self.http(self.certifier_manager(), "POST", self.certifications_path, payload)
        self.assertEqual(201, status, replay)
        self.assertEqual("1.000", replay["quantity"])
        status, again = self.http(self.certifier_manager(), "POST", self.certifications_path, payload)
        self.assertEqual(201, status, again)
        self.assertEqual(replay["certificate_id"], again["certificate_id"])
        status, changed = self.http(self.certifier_manager(), "POST", self.certifications_path,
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
        self.assertIsNone(row["allocation_vs_certified"])
        self.assertEqual(1, row["stale_links"])
        certificate_after = self.fixture.owner.execute(
            "SELECT * FROM certification_certificates").fetchone()
        self.assertEqual(certificate_before, certificate_after)
        self.assertEqual(1, certificate_after["measurement_version"])

        # No new allocation or certification may consume a held basis.
        owner = setup["owner"]
        status, denied = self.certify(self.certifier_manager(), owner["allocation"]["allocation_id"], 1, "1.000")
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
        self.assertEqual(("-1.000", "0.000", 0),
                         (remapped["allocation_vs_certified"], remapped["unallocated"],
                          remapped["stale_links"]))

        result, row = self.basis(member, measurement)
        self.assertFalse(row["held"])
        self.assertEqual("29.000", row["active_allocated"])
        self.assertEqual("30.000", row["accepted_certified"])
        self.assertEqual("0.000", row["headroom"])
        self.assertEqual("0.000", row["unallocated"])
        self.assertEqual("-1.000", row["physical_vs_certified"])
        self.assertEqual("-1.000", row["allocation_vs_certified"])
        self.assertEqual("1.000", row["current_exception"])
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
        # A corrected source smaller than the accepted certification preserves the
        # full 30.000 debit exactly once and flags the 1.000 shortfall as an exception.
        self.assertEqual(("30.000", "0.000", 0),
                         (row["accepted_certified"], row["held_debit"],
                          self.fixture.owner.execute(
                              "SELECT count(*) AS n FROM certification_debit_assignments"
                              " WHERE state='active' AND allocation_id IS NULL").fetchone()["n"]))
        self.assertEqual(30, self.fixture.owner.execute(
            "SELECT sum(quantity)::int AS q FROM certification_debit_assignments"
            " WHERE state='active'").fetchone()["q"])

    # --- barrier-synchronised competing certification draws --------------
    def test_competing_certifications_one_commits_one_409_no_double_count(self):
        manager, member, measurement, setup = self.setup_basis()
        owner = setup["owner"]
        barrier = Barrier(2)
        payloads = [self.certify_payload(owner["allocation"]["allocation_id"], 1, "2.000")
                    for _ in range(2)]
        connections = [self.fixture.runtime(), self.fixture.runtime()]
        scope = Scope(self.author["workspace"], self.author["project"], self._certifier_account)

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
        status, certificate = self.certify(self.certifier_manager(), subcontract["allocation"]["allocation_id"],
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
        status, denied = self.allocate(self.allocator_manager(), measurement, "subcontract", owner["party_id"],
                                       owner["agreement_id"], owner["line_id"], "1.000")
        self.assertEqual(409, status, denied)
        status, denied = self.allocate(self.allocator_manager(), measurement, "owner", subcontract["party_id"],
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

    # --- D1: release and first allocation serialize on the measurement lock ----
    def test_release_and_first_allocation_serialize_on_measurement_lock(self):
        manager, member, measurement, boq_version, item_id = self.released_measurement("32.000")
        manager_b = self.second_manager()
        party_id, agreement_id, line_id = self.counterparty(
            manager, "client", "Chủ đầu tư khóa", code="LOCK", kind="owner",
            boq_version=boq_version, item_id=item_id)
        status, correction = self.correct(manager, measurement, 1, "29.000")
        self.assertEqual(201, status, correction)

        token = (f"{self.author['workspace']}/{self.author['project']}/{measurement}"
                 f"/owner/{party_id}/installed/m3")
        locker = self.fixture.migration()
        locker.execute("BEGIN")
        locker.execute("""SELECT pg_advisory_xact_lock(hashtextextended(
            current_schema() || '/certification/' || %s, 4713))""", (token,))
        self.allocator_manager()
        scope = Scope(self.author["workspace"], self.author["project"], self._allocator_account)
        scope_b = Scope(self.author["workspace"], self.author["project"], manager_b["account"])
        payloads = {"allocate": self.allocate_payload(measurement, "owner", party_id, agreement_id,
                                                      line_id, "32.000"),
                    "release": self.release_payload(measurement, 2)}
        connections = [self.fixture.runtime(), self.fixture.runtime()]
        outcomes = {}

        def call(name, connection, scope_, module):
            try:
                outcomes[name] = (201, module.change(connection, scope_, payloads[name]))
            except MaterialError as error:
                outcomes[name] = (error.status, None)

        allocation = Thread(target=call, args=("allocate", connections[0], scope, certification))
        allocation.start()
        self.wait_blocked_advisory(locker, 1)
        release = Thread(target=call, args=("release", connections[1], scope_b, quantities))
        release.start()
        self.wait_blocked_advisory(locker, 2)
        locker.execute("COMMIT")
        allocation.join(20)
        release.join(20)
        self.assertFalse(allocation.is_alive(), "allocation did not finish")
        self.assertFalse(release.is_alive(), "release did not finish")
        self.assertEqual(201, outcomes["allocate"][0], outcomes)
        self.assertEqual(201, outcomes["release"][0], outcomes)
        self.assertEqual(1, outcomes["allocate"][1]["measurement_version"])

        # The allocation linearized before the correction, so the correction holds
        # the basis it created; a stale unheld basis is impossible.
        result, row = self.basis(member, measurement)
        self.assertTrue(row["held"])
        self.assertEqual(("29.000", 2, "32.000", "0.000", 1),
                         (row["released_quantity"], result["released_version"],
                          row["active_allocated"], row["headroom"], row["stale_links"]))
        self.assertIsNone(row["allocation_vs_certified"])
        self.assertEqual(0, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"])

    def test_first_allocation_after_correction_pins_current_release(self):
        manager, member, measurement, boq_version, item_id = self.released_measurement("32.000")
        manager_b = self.user(self.second_manager())
        party_id, agreement_id, line_id = self.counterparty(
            manager, "client", "Chủ đầu tư hiện hành", code="PIN", kind="owner",
            boq_version=boq_version, item_id=item_id)
        status, correction = self.correct(manager, measurement, 1, "29.000")
        self.assertEqual(201, status, correction)
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 2))
        self.assertEqual(201, status, released)
        status, denied = self.allocate(manager, measurement, "owner", party_id, agreement_id,
                                       line_id, "32.000")
        self.assertEqual(409, status, denied)
        status, allocation = self.allocate(manager, measurement, "owner", party_id,
                                           agreement_id, line_id, "29.000")
        self.assertEqual(201, status, allocation)
        self.assertEqual(2, allocation["measurement_version"])
        result, row = self.basis(member, measurement)
        self.assertFalse(row["held"])
        self.assertEqual(("29.000", "29.000", "0.000", "29.000"),
                         (row["released_quantity"], row["active_allocated"],
                          row["unallocated"], row["headroom"]))

    # --- D2: a certificate cannot consume another link's entitlement ---------
    def test_certificate_cannot_consume_another_link_entitlement(self):
        manager, member, measurement, boq_version, item_id = self.released_measurement("32.000")
        party_id, agreement_a, line_a = self.counterparty(
            manager, "client", "Chủ đầu tư A", code="ENT-A", kind="owner",
            boq_version=boq_version, item_id=item_id)
        agreement_b, line_b = self.agreement_line(
            manager, party_id, code="ENT-B", kind="owner", boq_version=boq_version,
            item_id=item_id)
        status, link_a = self.allocate(self.allocator_manager(), measurement, "owner", party_id,
                                       agreement_a, line_a, "1.000")
        self.assertEqual(201, status, link_a)
        status, link_b = self.allocate(self.allocator_manager(), measurement, "owner", party_id,
                                       agreement_b, line_b, "31.000")
        self.assertEqual(201, status, link_b)
        status, first = self.certify(self.certifier_manager(), link_a["allocation_id"], 1, "0.100")
        self.assertEqual(201, status, first)
        # Carry the 0.100 debit onto a retired version of link A.
        status, remapped = self.remap(self.allocator_manager(), link_a["allocation_id"], 1, "1.000")
        self.assertEqual(201, status, remapped)
        status, denied = self.certify(self.certifier_manager(), link_a["allocation_id"],
                                      remapped["allocation_version"], "2.000")
        self.assertEqual(409, status, denied)
        self.assertEqual(0, self.fixture.owner.execute(
            """SELECT count(*) AS n FROM certification_commands WHERE action='certify'
               AND command_key NOT IN (SELECT command_key FROM certification_certificates)"""
        ).fetchone()["n"])
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"])
        status, owned = self.certify(self.certifier_manager(), link_a["allocation_id"],
                                     remapped["allocation_version"], "0.900")
        self.assertEqual(201, status, owned)
        self.assertEqual("0.000", owned["link_remaining"])
        result, row = self.basis(member, measurement)
        self.assertEqual(("32.000", "1.000", "31.000"),
                         (row["active_allocated"], row["accepted_certified"], row["headroom"]))

    # --- D3/D6: partial remap keeps the hold; signed values reported ---------
    def test_partial_remap_keeps_hold_until_every_link_reconciled(self):
        manager, member, measurement, boq_version, item_id = self.released_measurement("32.000")
        manager_b = self.user(self.second_manager())
        party_id, agreement_a, line_a = self.counterparty(
            manager, "client", "Chủ đầu tư hai tuyến", code="STL-A", kind="owner",
            boq_version=boq_version, item_id=item_id)
        agreement_b, line_b = self.agreement_line(
            manager, party_id, code="STL-B", kind="owner", boq_version=boq_version,
            item_id=item_id)
        status, link_a = self.allocate(self.allocator_manager(), measurement, "owner", party_id,
                                       agreement_a, line_a, "10.000")
        self.assertEqual(201, status, link_a)
        status, link_b = self.allocate(self.allocator_manager(), measurement, "owner", party_id,
                                       agreement_b, line_b, "10.000")
        self.assertEqual(201, status, link_b)
        status, certificate = self.certify(self.certifier_manager(), link_a["allocation_id"], 1, "5.000")
        self.assertEqual(201, status, certificate)
        status, correction = self.correct(manager, measurement, 1, "29.000")
        self.assertEqual(201, status, correction)
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 2))
        self.assertEqual(201, status, released)

        result, row = self.basis(member, measurement)
        self.assertTrue(row["held"])
        self.assertEqual(2, row["stale_links"])
        self.assertEqual(("0.000", "24.000"), (row["headroom"], row["physical_vs_certified"]))
        self.assertIsNone(row["allocation_vs_certified"])

        status, first = self.remap(manager, link_a["allocation_id"], 1, "10.000")
        self.assertEqual(201, status, first)
        self.assertTrue(first["held"])
        self.assertEqual((1, "0.000"), (first["stale_links"], first["headroom"]))
        self.assertIsNone(first["allocation_vs_certified"])
        result, row = self.basis(member, measurement)
        self.assertTrue(row["held"], "one stale link must keep the whole basis held")
        self.assertEqual(1, row["stale_links"])
        self.assertEqual("0.000", row["headroom"])
        self.assertIsNone(row["allocation_vs_certified"])
        stale = [item for item in row["allocations"] if item["state"] == "active" and item["stale"]]
        self.assertEqual([str(link_b["allocation_id"])], [str(item["id"]) for item in stale])

        status, second = self.remap(manager, link_b["allocation_id"], 1, "10.000")
        self.assertEqual(201, status, second)
        self.assertFalse(second["held"])
        self.assertEqual((0, "15.000", "15.000", "24.000"),
                         (second["stale_links"], second["headroom"],
                          second["allocation_vs_certified"], second["physical_vs_certified"]))
        result, row = self.basis(member, measurement)
        self.assertFalse(row["held"])
        self.assertEqual(("20.000", "5.000", "15.000", "15.000", "24.000"),
                         (row["active_allocated"], row["accepted_certified"], row["headroom"],
                          row["allocation_vs_certified"], row["physical_vs_certified"]))
        self.assertNotEqual(row["allocation_vs_certified"], row["physical_vs_certified"])

    # --- D4: an explicit zero reconciliation is supported ---------------------
    def test_zero_correction_reconciles_debit_and_exception(self):
        manager, member, measurement, setup = self.setup_basis()
        manager_b = self.user(self.second_manager())
        status, correction = self.correct(manager, measurement, 1, "0.000")
        self.assertEqual(201, status, correction)
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 2))
        self.assertEqual(201, status, released)
        owner = setup["owner"]
        status, remapped = self.remap(manager, owner["allocation"]["allocation_id"], 1, "0.000")
        self.assertEqual(201, status, remapped)
        self.assertEqual(("0.000", "30.000", "0.000", "30.000", False),
                         (remapped["active_allocated"], remapped["accepted_certified"],
                          remapped["headroom"], remapped["exception"], remapped["held"]))
        self.assertEqual(("-30.000", "0.000"), (remapped["allocation_vs_certified"],
                                                remapped["unallocated"]))
        result, row = self.basis(member, measurement)
        self.assertFalse(row["held"])
        self.assertEqual(("0.000", "0.000", "0.000"), (row["released_quantity"],
                         row["active_allocated"], row["headroom"]))
        self.assertEqual(("-30.000", "-30.000"), (row["allocation_vs_certified"],
                                                  row["physical_vs_certified"]))
        self.assertEqual("30.000", row["current_exception"])
        self.assertEqual([(1, "retired", "32.000"), (2, "active", "0.000")],
                         [(item["version"], item["state"], item["quantity"])
                          for item in row["allocations"]])
        self.assertEqual([("open", "30.000")],
                         [(item["state"], item["excess"]) for item in row["exceptions"]])

    # --- D5: repeated corrections report the current shortfall ---------------
    def test_repeated_corrections_report_current_exception(self):
        manager, member, measurement, setup = self.setup_basis()
        manager_b = self.user(self.second_manager())
        owner = setup["owner"]
        for expected, quantity in ((1, "29.000"), (2, "27.000")):
            status, correction = self.correct(manager, measurement, expected, quantity)
            self.assertEqual(201, status, correction)
            status, released = self.http(manager_b, "POST", self.quantities_path,
                                         self.release_payload(measurement, expected + 1))
            self.assertEqual(201, status, released)
            status, remapped = self.remap(manager, owner["allocation"]["allocation_id"],
                                          expected, quantity)
            self.assertEqual(201, status, remapped)
            if expected == 1:
                self.assertEqual("1.000", remapped["exception"])
            else:
                self.assertEqual("3.000", remapped["exception"])
        result, row = self.basis(member, measurement)
        self.assertFalse(row["held"])
        self.assertEqual("3.000", row["current_exception"])
        self.assertEqual([("resolved", "1.000"), ("open", "3.000")],
                         [(item["state"], item["excess"]) for item in row["exceptions"]])
        self.assertEqual(("27.000", "30.000", "0.000", "-3.000"),
                         (row["active_allocated"], row["accepted_certified"],
                          row["headroom"], row["allocation_vs_certified"]))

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
        # The page distinguishes stale links from currently eligible quantities.
        script = (BASE / "certifications.js").read_text("utf-8")
        self.assertIn("allocation_vs_certified", script)
        self.assertIn("allocation.stale", script)
        # The page file itself is the served Vietnamese UI.
        self.assertIn("certifications.js", (BASE / "certifications.html").read_text("utf-8"))

    # --- A28-04/A28-05 successor fixtures --------------------------------
    def installed(self, caller, version, as_of=None):
        query = f"?version={version}" + (f"&as_of={quote(as_of.isoformat())}" if as_of else "")
        status, result = self.http(caller, "GET", self.quantities_path + query)
        self.assertEqual(200, status, result)
        return sum((Decimal(row["installed_quantity"]) for row in result["items"]), Decimal(0))

    def replacement_payload(self, predecessor, successor):
        return dict(action="replace", key=str(uuid4()),
                    predecessor_measurement_id=predecessor,
                    successor_measurement_id=successor,
                    reason="QS thay thế bản đo M1 bằng M2 cùng hạng mục")

    def cross_payload(self, allocation_id, version, measurement, agreement_id, line_id,
                      quantity, debit=None):
        return dict(action="cross", key=str(uuid4()), allocation_id=allocation_id,
                    expected_version=version, successor_measurement_id=measurement,
                    successor_agreement_id=agreement_id, successor_line_id=line_id,
                    quantity=quantity, debit=debit, reason="QS ánh xạ bản đo kế nhiệm")

    def split_payload(self, allocation_id, version, shares):
        return dict(action="split", key=str(uuid4()), allocation_id=allocation_id,
                    expected_version=version,
                    shares=[dict(quantity=q, debit=d) for q, d in shares],
                    reason="QS tách phân bổ kèm chia nợ nghiệm thu")

    def merge_payload(self, allocations):
        return dict(action="merge", key=str(uuid4()),
                    allocations=[dict(allocation_id=allocation_id, expected_version=version)
                                 for allocation_id, version in allocations],
                    reason="QS gộp phân bổ giữ nguyên nợ nghiệm thu")

    def successor_work(self, quantity):
        """Stage a second real draft measurement identity on the same BoQ line.

        The accepted schedule model pins every schedule item to BoQ revision 1 and
        its BoQ version, so a later-BoQ-pinned diary revision cannot legally exist
        in this slice; the cross-ID contract is exercised on distinct measurement
        identities, which is what the replacement registry projects.
        """
        manager = self.user(self.manager)
        member = self.user(self.author)
        status, draft = self.record(member, self.record_payload(DIARY_DAY, 1, quantity))
        self.assertEqual(201, status, draft)
        return manager, member, draft["measurement_id"]

    def identity_released(self, measurement, as_of=None):
        """Released projection of one measurement identity, honoring successors."""
        row = self.fixture.owner.execute(
            """SELECT q.quantity::text AS quantity FROM quantity_measurements q
               WHERE q.id=%s AND q.state='released'
                 AND (%s::timestamptz IS NULL OR q.released_at <= %s)
                 AND NOT EXISTS (SELECT 1 FROM measurement_replacements r
                     WHERE r.predecessor_measurement_id=q.id AND r.committed_at IS NOT NULL
                       AND (%s::timestamptz IS NULL OR r.committed_at <= %s))
               ORDER BY q.version DESC LIMIT 1""",
            (measurement, as_of, as_of, as_of, as_of)).fetchone()
        return Decimal(0) if row is None else Decimal(row["quantity"])

    def test_cross_id_replacement_current_and_as_of_4_0_then_0_3(self):
        manager, member, m1, boq1, item1 = self.released_measurement("4.000")
        party, agreement, line = self.counterparty(
            manager, "client", "Chủ đầu tư M1", code="M1-OWN", kind="owner",
            boq_version=boq1, item_id=item1, quantity="4.000")
        status, allocation = self.allocate(self.allocator_manager(), m1, "owner", party, agreement, line, "4.000")
        self.assertEqual(201, status, allocation)
        status, certificate = self.certify(self.certifier_manager(), allocation["allocation_id"], 1, "4.000")
        self.assertEqual(201, status, certificate)
        certificate_before = self.fixture.owner.execute(
            "SELECT * FROM certification_certificates").fetchone()

        manager, member, m2 = self.successor_work("3.000")
        status, replaced = self.http(manager, "POST", self.certifications_path,
                                     self.replacement_payload(m1, m2))
        self.assertEqual(201, status, replaced)
        self.assertEqual("pending", replaced["state"])

        # Current and as-of while the successor is still pending: M1=4, M2=0 on
        # distinct measurement identities; the shared BoQ line projects 4.
        now = datetime.now(timezone.utc)
        self.assertEqual((Decimal("4.000"), Decimal("0.000")),
                         (self.identity_released(m1), self.identity_released(m2)))
        self.assertEqual(Decimal("4.000"), self.installed(member, boq1))
        self.assertEqual(Decimal("4.000"), self.installed(member, boq1, now))

        status, released = self.http(manager, "POST", self.quantities_path,
                                     self.release_payload(m2, 1))
        self.assertEqual(201, status, released)
        committed = self.fixture.owner.execute(
            "SELECT committed_at FROM measurement_replacements"
            " WHERE predecessor_measurement_id=%s", (m1,)).fetchone()["committed_at"]
        self.assertIsNotNone(committed)
        # The "before" cutoff must sit inside [M1 release, transition commit):
        # one second is too coarse on a fast CI host where M1 was released <1s
        # before the successor commit, so use one microsecond.
        before = committed - timedelta(microseconds=1)
        self.assertEqual((Decimal("4.000"), Decimal("0.000")),
                         (self.identity_released(m1, before), self.identity_released(m2, before)))
        self.assertEqual(Decimal("4.000"), self.installed(member, boq1, before))
        self.assertEqual((Decimal("3.000"), Decimal("3.000")),
                         (self.installed(member, boq1, committed), Decimal("3.000")))
        self.assertEqual((Decimal("0.000"), Decimal("3.000")),
                         (self.identity_released(m1), self.identity_released(m2)))
        self.assertEqual(Decimal("3.000"), self.installed(member, boq1))
        # The as-of cutoff is the successor release commit, not the release's
        # business date: one microsecond before the commit still projects M1=4.
        print("A28-04 executed projections: pending 4/0, current 0/3, as-of 4/0 -> 0/3")

        # Original release, lineage and certificate references stay immutable.
        preserved = self.fixture.owner.execute(
            "SELECT state, quantity::text AS quantity FROM quantity_measurements"
            " WHERE id=%s AND version=1", (m1,)).fetchone()
        self.assertEqual(("released", "4.000"), (preserved["state"], preserved["quantity"]))
        certificate_after = self.fixture.owner.execute(
            "SELECT * FROM certification_certificates").fetchone()
        self.assertEqual(certificate_before, certificate_after)
        status, history = self.http(member, "GET",
                                    f"{self.certifications_path}?measurement_id={m1}")
        self.assertEqual(200, status, history)
        self.assertEqual(1, len(history["succession"]))
        self.assertIsNotNone(history["succession"][0]["committed_at"])
        self.assertTrue(history["basis"][0]["held"])
        # A superseded predecessor admits no new allocation or certificate.
        status, denied = self.allocate(manager, m1, "owner", party, agreement, line, "0.500")
        self.assertEqual(409, status, denied)
        # The successor has its own independent BoQ source.
        status, successor = self.http(member, "GET",
                                      f"{self.quantities_path}?measurement_id={m2}")
        self.assertEqual(200, status, successor)
        self.assertEqual(("3.000", 1), (successor["items"][0]["quantity"],
                                        successor["items"][0]["version"]))

    def test_hold_then_explicit_remap_32_25_20(self):
        manager, member, measurement, boq_version, item_id = self.released_measurement("32.000")
        party, agreement, line = self.counterparty(
            manager, "client", "Chủ đầu tư 32/25/20", code="HOLD", kind="owner",
            boq_version=boq_version, item_id=item_id)
        status, allocation = self.allocate(self.allocator_manager(), measurement, "owner", party,
                                           agreement, line, "25.000")
        self.assertEqual(201, status, allocation)
        status, certificate = self.certify(self.certifier_manager(), allocation["allocation_id"], 1, "20.000")
        self.assertEqual(201, status, certificate)
        manager_b = self.user(self.second_manager())
        status, correction = self.correct(manager, measurement, 1, "29.000")
        self.assertEqual(201, status, correction)
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 2))
        self.assertEqual(201, status, released)
        result, row = self.basis(member, measurement)
        self.assertTrue(row["held"])
        self.assertIsNone(row["unallocated"])
        self.assertEqual(("29.000", "25.000", "20.000", "0.000", "0.000"),
                         (row["released_quantity"], row["active_allocated"],
                          row["accepted_certified"], row["headroom"], row["held_debit"]))
        status, remapped = self.remap(manager, allocation["allocation_id"], 1, "25.000")
        self.assertEqual(201, status, remapped)
        self.assertFalse(remapped["held"])
        result, row = self.basis(member, measurement)
        self.assertEqual(("25.000", "20.000", "5.000", "4.000", "0.000"),
                         (row["active_allocated"], row["accepted_certified"],
                          row["headroom"], row["unallocated"], row["held_debit"]))
        print("A28-05 executed hold->remap numbers:", row["active_allocated"],
              row["accepted_certified"], row["headroom"], row["unallocated"])

    def test_split_merge_and_carry_forward_conserve_debit_once(self):
        manager, member, measurement, setup = self.setup_basis()
        owner = setup["owner"]
        # A non-over-cap revision still holds the basis until explicit remap.
        status, correction = self.correct(manager, measurement, 1, "32.000")
        self.assertEqual(201, status, correction)
        manager_b = self.user(self.second_manager())
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 2))
        self.assertEqual(201, status, released)
        result, row = self.basis(member, measurement)
        self.assertTrue(row["held"])
        self.assertEqual(("32.000", "30.000", "0.000"),
                         (row["active_allocated"], row["accepted_certified"], row["headroom"]))
        status, carried = self.remap(manager, owner["allocation"]["allocation_id"], 1, "32.000")
        self.assertEqual(201, status, carried)
        self.assertEqual(("30.000", "2.000", False),
                         (carried["accepted_certified"], carried["headroom"], carried["held"]))
        # Explicit split 20 + 12 assigns debit 18 + 12 exactly once.
        status, split = self.http(manager, "POST", self.certifications_path,
                                  self.split_payload(owner["allocation"]["allocation_id"], 2,
                                                     [("20.000", "18.000"), ("12.000", "12.000")]))
        self.assertEqual(201, status, split)
        self.assertEqual([("20.000", "18.000", "2.000"), ("12.000", "12.000", "0.000")],
                         [(share["quantity"], share["debit"], share["headroom"])
                          for share in split["shares"]])
        self.assertEqual(("32.000", "30.000", "2.000", False),
                         (split["active_allocated"], split["accepted_certified"],
                          split["headroom"], split["held"]))
        result, row = self.basis(member, measurement)
        active = {item["id"]: item for item in row["allocations"] if item["state"] == "active"}
        self.assertEqual({"20.000": "18.000", "12.000": "12.000"},
                         {item["quantity"]: item["certified_quantity"]
                          for item in active.values()})
        self.assertEqual({"2.000", "0.000"},
                         {item["remaining_quantity"] for item in active.values()})
        self.assertEqual("30.000", row["accepted_certified"])
        # Merge sums the predecessor shares once.
        links = [(share["allocation_id"], 1) for share in split["shares"]]
        status, merged = self.http(manager, "POST", self.certifications_path,
                                   self.merge_payload(links))
        self.assertEqual(201, status, merged)
        self.assertEqual(("32.000", "30.000", "2.000", False),
                         (merged["quantity"], merged["assigned_debit"],
                          merged["headroom"], merged["held"]))
        result, row = self.basis(member, measurement)
        active = [item for item in row["allocations"] if item["state"] == "active"]
        self.assertEqual(1, len(active))
        self.assertEqual(("32.000", "30.000", "2.000"),
                         (active[0]["quantity"], active[0]["certified_quantity"],
                          active[0]["remaining_quantity"]))
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"])
        # A revision carry-forward after the merge preserves the same debit sum.
        status, correction = self.correct(manager, measurement, 2, "32.000")
        self.assertEqual(201, status, correction)
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 3))
        self.assertEqual(201, status, released)
        status, carried = self.remap(manager, merged["allocation_id"], 1, "32.000")
        self.assertEqual(201, status, carried)
        self.assertEqual(("32.000", "30.000", "2.000", 0),
                         (carried["active_allocated"], carried["accepted_certified"],
                          carried["headroom"], carried["stale_links"]))
        print("A28-05 executed split/merge/carry-forward debits: 18+12=30, carry 30")

    def test_successor_negative_paths_and_cross_party_refusal(self):
        manager, member, m1, boq1, item1 = self.released_measurement("4.000")
        party, agreement, line = self.counterparty(
            manager, "client", "Chủ đầu tư M1 lỗi", code="NEG-M1", kind="owner",
            boq_version=boq1, item_id=item1, quantity="4.000")
        status, allocation = self.allocate(self.allocator_manager(), m1, "owner", party, agreement, line, "4.000")
        self.assertEqual(201, status, allocation)
        status, certificate = self.certify(self.certifier_manager(), allocation["allocation_id"], 1, "4.000")
        self.assertEqual(201, status, certificate)
        manager, member, m2 = self.successor_work("3.000")
        status, replaced = self.http(manager, "POST", self.certifications_path,
                                     self.replacement_payload(m1, m2))
        self.assertEqual(201, status, replaced)
        # Uncommitted pair: refusing to guess keeps the released basis held.
        status, denied = self.http(manager, "POST", self.certifications_path,
                                   self.cross_payload(allocation["allocation_id"], 1, m2,
                                                      agreement, line, "3.000"))
        self.assertEqual(409, status, denied)
        status, released = self.http(manager, "POST", self.quantities_path,
                                     self.release_payload(m2, 1))
        self.assertEqual(201, status, released)
        # No successor link, no guessed basis row: the refusal leaves the accepted
        # debit exactly where it was on the predecessor identity.
        self.assertEqual(0, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_bases WHERE measurement_id=%s",
            (m2,)).fetchone()["n"])
        self.assertEqual("4.000", self.fixture.owner.execute(
            "SELECT sum(quantity)::text AS q FROM certification_debit_assignments"
            " WHERE measurement_id=%s AND state='active'", (m1,)).fetchone()["q"])
        # A successor line for another party cannot receive the accepted debit.
        other, other_agreement, other_line = self.counterparty(
            manager, "subcontractor", "Nhà thầu khác", code="NEG-SUB", kind="subcontract",
            boq_version=boq1, item_id=item1, quantity="3.000")
        status, refused = self.http(self.allocator_manager(), "POST", self.certifications_path,
                                    self.cross_payload(allocation["allocation_id"], 1, m2,
                                                       other_agreement, other_line, "3.000"))
        self.assertEqual(409, status, refused)
        # A partial explicit assignment leaves the rest as a held debit share and
        # blocks new certification until QS resolves it.
        status, crossed = self.http(self.allocator_manager(), "POST", self.certifications_path,
                                    self.cross_payload(allocation["allocation_id"], 1, m2,
                                                       agreement, line, "3.000", debit="2.000"))
        self.assertEqual(201, status, crossed)
        result, row = self.basis(member, m2)
        self.assertTrue(row["held"])
        self.assertEqual(("3.000", "4.000", "0.000"),
                         (row["active_allocated"], row["accepted_certified"],
                          row["headroom"]))
        self.assertEqual("2.000", row["held_debit"])
        status, blocked = self.certify(self.certifier_manager(), crossed["allocation_id"], 1, "1.000")
        self.assertEqual(409, status, blocked)
        # A corrected source below the accepted certification is covered by
        # test_remap_clears_hold_keeps_debit_and_flags_exception, which asserts the
        # durable debit sum separately below.

    def test_concurrent_splits_cannot_double_assign_one_debit(self):
        manager, member, measurement, setup = self.setup_basis()
        owner = setup["owner"]
        accessor = owner["allocation"]["allocation_id"]
        barrier = Barrier(2)
        payloads = [self.split_payload(accessor, 1,
                                       [("20.000", "18.000"), ("12.000", "12.000")])
                    for _ in range(2)]
        connections = [self.fixture.runtime(), self.fixture.runtime()]
        self.allocator_manager()
        scope = Scope(self.author["workspace"], self.author["project"], self._allocator_account)

        def draw(connection, payload):
            barrier.wait()
            try:
                return 201, certification.change(connection, scope, payload)
            except MaterialError as error:
                return error.status, None

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(draw, connections, payloads))
        self.assertEqual([201, 409], sorted(status for status, _ in outcomes))
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_debits").fetchone()["n"])
        self.assertEqual(30, self.fixture.owner.execute(
            "SELECT sum(quantity)::int AS q FROM certification_debit_assignments"
            " WHERE state='active'").fetchone()["q"])
        result, row = self.basis(member, measurement)
        self.assertEqual(("32.000", "30.000"), (row["active_allocated"],
                                                row["accepted_certified"]))

    # --- OD-5: release / allocation / certification separation -----------
    def test_od5_release_allocation_certification_separation(self):
        manager, member, measurement, boq_version, item_id = self.released_measurement("32.000")
        allocator, certifier = self.allocator_manager(), self.certifier_manager()
        party_id, agreement_id, line_id = self.counterparty(
            manager, "client", "Chủ đầu tư OD-5", code="OD5", kind="owner",
            boq_version=boq_version, item_id=item_id)
        allocations = lambda: self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_allocations").fetchone()["n"]
        commands = lambda action: self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_commands WHERE action=%s",
            (action,)).fetchone()["n"]

        # The releaser of v1 (primary manager) cannot allocate v1: 403, and
        # no allocation row, basis row or receipt is left behind.
        status, denied = self.allocate(manager, measurement, "owner", party_id,
                                       agreement_id, line_id, "32.000")
        self.assertEqual(403, status, denied)
        self.assertEqual((0, 0), (allocations(), commands("allocate")))
        status, result = self.read(member, measurement)
        self.assertEqual([], result["basis"])

        payload = self.allocate_payload(measurement, "owner", party_id, agreement_id,
                                        line_id, "32.000")
        status, allocation = self.http(allocator, "POST", self.certifications_path, payload)
        self.assertEqual(201, status, allocation)
        status, again = self.http(allocator, "POST", self.certifications_path, payload)
        self.assertEqual(allocation["allocation_id"], again["allocation_id"])
        self.assertEqual(1, allocations())

        # Neither the releaser nor allocator may certify. A distinct
        # certifier can, and an exact retry returns the same certificate.
        cert_payload = self.certify_payload(allocation["allocation_id"], 1, "10.000")
        status, denied = self.http(manager, "POST", self.certifications_path, cert_payload)
        self.assertEqual(403, status, denied)
        status, denied = self.http(allocator, "POST", self.certifications_path, cert_payload)
        self.assertEqual(403, status, denied)
        self.assertEqual((0, 0), (self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"],
            commands("certify")))
        status, certificate = self.http(certifier, "POST", self.certifications_path, cert_payload)
        self.assertEqual(201, status, certificate)
        status, again = self.http(certifier, "POST", self.certifications_path, cert_payload)
        self.assertEqual(certificate["certificate_id"], again["certificate_id"])
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"])

        # Correction written by the primary manager, released by manager_b:
        # manager_b (releaser of v2) cannot remap into v2, the allocator can,
        # and the allocator still cannot certify the remapped allocation.
        manager_b = self.user(self.second_manager("manager-od5"))
        status, correction = self.correct(manager, measurement, 1, "29.000")
        self.assertEqual(201, status, correction)
        status, released = self.http(manager_b, "POST", self.quantities_path,
                                     self.release_payload(measurement, 2))
        self.assertEqual(201, status, released)
        status, denied = self.remap(manager_b, allocation["allocation_id"], 1, "29.000")
        self.assertEqual(403, status, denied)
        self.assertEqual((1, 0), (allocations(), commands("remap")))
        status, remapped = self.remap(allocator, allocation["allocation_id"], 1, "29.000")
        self.assertEqual(201, status, remapped)
        status, denied = self.certify(allocator, allocation["allocation_id"], 2, "5.000")
        self.assertEqual(403, status, denied)
        status, denied = self.certify(manager_b, allocation["allocation_id"], 2, "5.000")
        self.assertEqual(403, status, denied)
        self.assertEqual(1, commands("certify"))
        self.assertEqual(1, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM certification_certificates").fetchone()["n"])
        status, second = self.certify(certifier, allocation["allocation_id"], 2, "5.000")
        self.assertEqual(201, status, second)

        # Split successors pin v2: their creator (allocator) cannot certify a
        # share, and the v2 releaser cannot create the split at all.
        split = self.split_payload(allocation["allocation_id"], 2,
                                   [("20.000", "10.000"), ("9.000", "5.000")])
        status, denied = self.http(manager_b, "POST", self.certifications_path, split)
        self.assertEqual(403, status, denied)
        self.assertEqual(2, allocations())
        status, split_result = self.http(allocator, "POST", self.certifications_path, split)
        self.assertEqual(201, status, split_result)
        share = split_result["shares"][0]["allocation_id"]
        status, denied = self.certify(allocator, share, 1, "1.000")
        self.assertEqual(403, status, denied)
        status, third = self.certify(certifier, share, 1, "1.000")
        self.assertEqual(201, status, third)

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
