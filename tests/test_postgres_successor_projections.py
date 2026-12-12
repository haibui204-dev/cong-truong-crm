"""Synthetic fresh-draft A28 physical replacement read controls."""
from csv import DictReader
from datetime import date, timedelta
from decimal import Decimal
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from foundation.progress import VIETNAM, business_today
import test_postgres_certification as fixtures


class SuccessorProjectionTests(TestCase):
    def test_fresh_successor_switches_physical_reads_without_changing_acceptance(self):
        case = fixtures.CertificationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        manager, task, boq = case.setup_work(fixtures.boq_line(quantity="5.000"))
        member = case.user(case.author)
        case.approved_day(member, manager, task, fixtures.DIARY_DAY)
        status, draft = case.record(member, case.record_payload(fixtures.DIARY_DAY, 1, "4.000"))
        self.assertEqual(201, status, draft)
        first = draft["measurement_id"]
        status, released = case.release(manager, first, 1)
        self.assertEqual(201, status, released)
        db = case.fixture.owner
        row = db.execute("SELECT boq_item_id, released_at FROM quantity_measurements WHERE id=%s",
                         (first,)).fetchone()
        party, agreement, line = case.counterparty(manager, "client", "Chủ đầu tư giả lập",
            code="A28-PROJ", kind="owner", boq_version=boq, item_id=str(row["boq_item_id"]),
            quantity="5.000")
        status, allocation = case.allocate(case.allocator_manager(), first, "owner", party, agreement, line, "4.000")
        self.assertEqual(201, status, allocation)
        status, cert = case.certify(case.certifier_manager(), allocation["allocation_id"], 1, "4.000")
        self.assertEqual(201, status, cert)
        certificate = db.execute("SELECT * FROM certification_certificates WHERE id=%s",
                                 (cert["certificate_id"],)).fetchone()
        physical_before = db.execute("SELECT * FROM quantity_measurements WHERE id=%s",
                                     (first,)).fetchone()
        manager, member, second = case.successor_work("3.000")
        status, pending = case.http(manager, "POST", case.certifications_path,
                                   case.replacement_payload(first,second))
        self.assertEqual(201, status, pending)
        self.assertEqual("pending", pending["state"])

        diary = date.fromisoformat(fixtures.DIARY_DAY)
        certified_day = certificate["decided_at"].astimezone(VIETNAM).date()
        query = urlencode({"from":min(diary,certified_day), "to":max(diary,certified_day)})
        as_of = max(diary,business_today())
        def report():
            status, reply = case.http(member, "GET", case.project_path + "/reports?" + query)
            self.assertEqual(200, status, reply)
            return reply["sections"]
        def progress():
            status, reply = case.http(member, "GET",
                                      case.project_path + "/progress?" + urlencode({"as_of":as_of}))
            self.assertEqual(200, status, reply)
            [item] = reply["items"]
            self.assertEqual("5.000", item["quantity"]["line_quantity"])
            return item["quantity"]["installed_quantity"], item["completion"]
        def quantity_totals(section, quantity):
            # Grouped totals only: no cross-unit/scalar quantity total (A1).
            self.assertNotIn("quantity", section["totals"])
            return {"source_count":1,
                    "by_boq_version_unit":[{"boq_version":boq,"unit":"m3",
                                            "quantity":quantity,"source_count":1}]}
        # Allowance against limit 5 on the same pinned line (A2): the shared
        # effective-measurement selector must agree with BoQ/Progress/Reports.
        status, allowance = case.http(manager, "POST", case.project_path + "/allowances",
            dict(action="allowance", key=str(uuid4()), boq_version=boq,
                 boq_item_id=str(row["boq_item_id"]), unit="m3", limit_quantity="5.000"))
        self.assertEqual(201, status, allowance)
        def allowance_row():
            status, reply = case.http(member, "GET",
                                      case.project_path + "/allowances?limit=100")
            self.assertEqual(200, status, reply)
            [item] = reply["items"]
            return item
        provisional = report()
        self.assertEqual(quantity_totals(provisional["quantities"], "4.000"),
                         provisional["quantities"]["totals"])
        self.assertEqual([first], provisional["quantities"]["items"][0]["source_ids"])
        self.assertEqual(quantity_totals(provisional["acceptance"], "4.000"),
                         provisional["acceptance"]["totals"])
        self.assertEqual([cert["certificate_id"]], provisional["acceptance"]["items"][0]["source_ids"])
        self.assertEqual(("4.000","unverified"), progress())
        pending_row = allowance_row()
        self.assertEqual(("4.000","1.000",False),
                         (pending_row["consumption"]["installed_quantity"],
                          pending_row["remaining_quantity"], pending_row["over_limit"]))

        status, released = case.release(manager, second, 1)
        self.assertEqual(201, status, released)
        witness = db.execute("""SELECT r.committed_at, q.released_at, r.declared_at
            FROM measurement_replacements r JOIN quantity_measurements q
              ON (q.workspace_id,q.project_id,q.id,q.version)
               = (r.workspace_id,r.project_id,r.successor_measurement_id,1)
            WHERE r.predecessor_measurement_id=%s AND r.successor_measurement_id=%s""",
            (first,second)).fetchone()
        at = witness["released_at"]
        self.assertLess(row["released_at"], witness["declared_at"])
        self.assertLess(witness["declared_at"], at)
        with self.subTest(check="shared persisted boundary"):
            self.assertEqual(at, witness["committed_at"])
        eps = timedelta(microseconds=1)
        with self.subTest(check="BoQ inclusive as-of"):
            self.assertEqual(Decimal("4.000"), case.installed(member, boq, at-eps))
            self.assertEqual(Decimal("3.000"), case.installed(member, boq, at))
            self.assertEqual(Decimal("3.000"), case.installed(member, boq, at+eps))
            self.assertEqual(Decimal("3.000"), case.installed(member, boq))
        # The synthetic release can occur across Vietnam midnight. Exercise
        # the real current-date cutoff on a period including the release day.
        release_day = at.astimezone(VIETNAM).date()
        query = urlencode({"from":min(diary,certified_day),
                           "to":max(diary,certified_day,release_day)})
        as_of = max(as_of, release_day)
        current = report()
        with self.subTest(check="current report uses successor only"):
            self.assertEqual(quantity_totals(current["quantities"], "3.000"),
                             current["quantities"]["totals"])
            self.assertEqual([second], current["quantities"]["items"][0]["source_ids"])
        with self.subTest(check="current progress does not falsely complete plan 5"):
            self.assertEqual(("3.000","unverified"), progress())
        with self.subTest(check="allowance follows committed successor, no false breach"):
            committed_row = allowance_row()
            self.assertEqual(("3.000","0.000","2.000",False,"within_limit"),
                             (committed_row["consumption"]["installed_quantity"],
                              committed_row["consumption"]["stock_issued_quantity"],
                              committed_row["remaining_quantity"],
                              committed_row["over_limit"], committed_row["status"]))
        # Change only the clock parameter in the test. Production takes the
        # exclusive cutoff from the next Vietnam midnight; no DB timestamps are edited.
        with self.subTest(check="progress cutoff excludes exact switch, includes one microsecond later"):
            with patch("foundation.progress.cutoff_at",return_value=at):
                self.assertEqual(("4.000","unverified"), progress())
            with patch("foundation.progress.cutoff_at",return_value=at+eps):
                self.assertEqual(("3.000","unverified"), progress())
        # Both release and replacement use the same exclusive cutoff. Keep
        # the original diary date when the successor is released later.
        for cutoff, source, quantity in (
                (at-eps, first, "4.000"), (at, first, "4.000"),
                (at+eps, second, "3.000")):
            with self.subTest(check="Reports cutoff", cutoff=cutoff):
                with patch("foundation.reports.cutoff_at", return_value=cutoff):
                    snapshot = report()
                [item] = snapshot["quantities"]["items"]
                self.assertEqual((quantity, [source]), (item["quantity"], item["source_ids"]))
                self.assertEqual(quantity_totals(snapshot["quantities"], quantity),
                                 snapshot["quantities"]["totals"])
                self.assertEqual(provisional["acceptance"], snapshot["acceptance"])
                url = case.primary + case.project_path + "/reports?" + query + "&format=csv"
                with patch("foundation.reports.cutoff_at", return_value=cutoff):
                    with member.open(url, timeout=10) as response:
                        self.assertEqual(200, response.status)
                        csv_rows = list(DictReader(response.read().decode("utf-8-sig").splitlines()))
                quantity_rows = [row for row in csv_rows if row["section"] == "quantities"]
                self.assertEqual([(quantity, source), (quantity, source)],
                    [(row["quantity"], row["source_ids"]) for row in quantity_rows])
        self.assertEqual(provisional["acceptance"],current["acceptance"])
        self.assertEqual(certificate, db.execute("SELECT * FROM certification_certificates WHERE id=%s",
                         (cert["certificate_id"],)).fetchone())
        self.assertEqual(physical_before, db.execute("SELECT * FROM quantity_measurements WHERE id=%s",
                         (first,)).fetchone())

    def test_reports_selects_latest_released_version_per_identity_at_cutoff(self):
        case = fixtures.CertificationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        manager, member, measurement, _, _ = case.released_measurement("4.000")
        db = case.fixture.owner
        first_at = db.execute(
            "SELECT released_at FROM quantity_measurements WHERE id=%s AND version=1",
            (measurement,)).fetchone()["released_at"]
        manager_b = case.user(case.second_manager())
        status, draft = case.correct(manager, measurement, 1, "3.000")
        self.assertEqual(201, status, draft)
        query = urlencode({"from":fixtures.DIARY_DAY, "to":fixtures.DIARY_DAY})

        def items_at(cutoff):
            with patch("foundation.reports.cutoff_at", return_value=cutoff):
                status, reply = case.http(member, "GET", case.project_path + "/reports?" + query)
            self.assertEqual(200, status, reply)
            return reply["sections"]["quantities"]["items"]

        def assert_version(cutoff, quantity):
            [item] = items_at(cutoff)
            self.assertEqual((quantity, [measurement], 1),
                             (item["quantity"], item["source_ids"], item["source_count"]))

        eps = timedelta(microseconds=1)
        with self.subTest(check="first release equals exclusive cutoff"):
            self.assertEqual([], items_at(first_at))
        assert_version(first_at+eps, "4.000")
        status, released = case.release(manager_b, measurement, 2)
        self.assertEqual(201, status, released)
        second_at = db.execute(
            "SELECT released_at FROM quantity_measurements WHERE id=%s AND version=2",
            (measurement,)).fetchone()["released_at"]
        self.assertLess(first_at, second_at)
        for cutoff, quantity in ((second_at-eps, "4.000"), (second_at, "4.000"),
                                 (second_at+eps, "3.000")):
            with self.subTest(cutoff=cutoff):
                assert_version(cutoff, quantity)


class AllowanceSuccessorTests(TestCase):
    def test_pending_then_committed_replacement_does_not_double_count(self):
        case = fixtures.CertificationTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        manager, task, boq = case.setup_work(fixtures.boq_line(quantity="5.000"))
        member = case.user(case.author)
        case.approved_day(member, manager, task, fixtures.DIARY_DAY)
        status, draft = case.record(member, case.record_payload(fixtures.DIARY_DAY, 1, "4.000"))
        self.assertEqual(201, status, draft)
        first = draft["measurement_id"]
        db = case.fixture.owner
        pin = db.execute("SELECT boq_item_id FROM quantity_measurements WHERE id=%s",
                         (first,)).fetchone()
        status, allowance = case.http(manager, "POST", case.project_path + "/allowances",
            dict(action="allowance", key=str(uuid4()), boq_version=boq,
                 boq_item_id=str(pin["boq_item_id"]), unit="m3", limit_quantity="5.000"))
        self.assertEqual(201, status, allowance)

        def quantities(installed, remaining):
            status, reply = case.http(member, "GET", case.project_path + "/allowances?limit=100")
            self.assertEqual(200, status, reply)
            [row] = reply["items"]
            self.assertEqual(("m3", installed, remaining, False, "within_limit"),
                             (row["unit"], row["consumption"]["installed_quantity"],
                              row["remaining_quantity"], row["over_limit"], row["status"]))

        quantities("0.000", "5.000")
        status, released = case.release(manager, first, 1)
        self.assertEqual(201, status, released)
        party, agreement, line = case.counterparty(manager, "client", "Chủ đầu tư giả lập",
            code="A2-ONLY", kind="owner", boq_version=boq, item_id=str(pin["boq_item_id"]),
            quantity="5.000")
        status, allocation = case.allocate(case.allocator_manager(), first, "owner", party, agreement, line, "4.000")
        self.assertEqual(201, status, allocation)
        status, cert = case.certify(case.certifier_manager(), allocation["allocation_id"], 1, "4.000")
        self.assertEqual(201, status, cert)
        certificate = db.execute("SELECT * FROM certification_certificates WHERE id=%s",
                                 (cert["certificate_id"],)).fetchone()
        physical_before = db.execute("SELECT * FROM quantity_measurements WHERE id=%s",
                                     (first,)).fetchone()

        manager, member, second = case.successor_work("3.000")
        status, pending = case.http(manager, "POST", case.certifications_path,
                                    case.replacement_payload(first, second))
        self.assertEqual((201, "pending"), (status, pending.get("state")), pending)
        quantities("4.000", "1.000")
        self.assertEqual(Decimal("4.000"), case.installed(member, boq))
        status, released = case.release(manager, second, 1)
        self.assertEqual(201, status, released)
        quantities("3.000", "2.000")
        self.assertEqual(Decimal("3.000"), case.installed(member, boq))
        self.assertEqual(certificate, db.execute(
            "SELECT * FROM certification_certificates WHERE id=%s",
            (cert["certificate_id"],)).fetchone())
        self.assertEqual(physical_before, db.execute(
            "SELECT * FROM quantity_measurements WHERE id=%s", (first,)).fetchone())

        # An unrelated released identity on this same line stays effective.
        manager, member, unrelated = case.successor_work("1.000")
        self.assertNotIn(unrelated, {first, second})
        quantities("3.000", "2.000")
        self.assertEqual(201, case.release(manager, unrelated, 1)[0])
        quantities("4.000", "1.000")
        self.assertEqual(Decimal("4.000"), case.installed(member, boq))
