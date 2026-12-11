"""Rows 11-12: project counterparties and revisioned owner/subcontract agreements."""
from uuid import uuid4

from psycopg import errors

from foundation import counterparties
from foundation.material_requests import MaterialError, Scope
from test_postgres_browser_app import BrowserFixture
from test_postgres_processes import LoopbackProcessFixture


def boq_line(code, *, unit="m3", quantity="10.125", rate="1000"):
    return dict(code=code, parent_code="", name="Hạng mục " + code, unit=unit,
                quantity=quantity, rate_vnd=rate)


def contact(name="Nguyễn Văn A", *, position=None, phone=None, email=None):
    return dict(name=name, position=position, phone=phone, email=email)


class CounterpartyTests(LoopbackProcessFixture, BrowserFixture):
    def setUp(self):
        super().setUp()
        self.project_path = self.path.removesuffix("/materials")
        self.counterparties_path = self.project_path + "/counterparties"
        self.agreements_path = self.project_path + "/agreements"

    # --- fixture helpers -------------------------------------------------
    def publish_boq(self, manager, *rows, base_version=0):
        status, receipt = self.http(manager, "POST", self.project_path + "/boq", dict(
            key=str(uuid4()), base_version=base_version, rows=list(rows)))
        self.assertEqual(201, status, receipt)
        status, detail = self.http(manager, "GET",
                                   f"{self.project_path}/boq/{receipt['version']}")
        self.assertEqual(200, status, detail)
        return receipt["version"], {row["code"]: row for row in detail["items"]}

    def counterparty_payload(self, role, name, *, tax_code=None, contacts=None):
        return dict(action="counterparty", key=str(uuid4()), role=role, name=name,
                    tax_code=tax_code, contacts=contacts if contacts is not None
                    else [contact()])

    def create_counterparty(self, client, role, name, **kwargs):
        return self.http(client, "POST", self.counterparties_path,
                         self.counterparty_payload(role, name, **kwargs))

    def agreement_payload(self, counterparty_id, lines, *, kind="subcontract", code=None,
                          title="Hợp đồng giao khoán"):
        return dict(action="agreement", key=str(uuid4()), counterparty_id=counterparty_id,
                    kind=kind, code=code or "HD-" + uuid4().hex[:8].upper(),
                    title=title, lines=lines)

    def create_agreement(self, client, counterparty_id, lines, **kwargs):
        return self.http(client, "POST", self.agreements_path,
                         self.agreement_payload(counterparty_id, lines, **kwargs))

    def line(self, version, item, *, quantity="5.500", unit="m3", rate="1000"):
        return dict(boq_version=version, boq_item_id=item, quantity=quantity, unit=unit,
                    rate_vnd=rate)

    def revise_payload(self, agreement, line, *, expected_version=1, quantity="6.250",
                       unit=None, rate="1200", reason="Điều chỉnh khối lượng"):
        return dict(action="revise", key=str(uuid4()), agreement_id=agreement,
                    line_id=line, expected_version=expected_version, quantity=quantity,
                    unit=unit or "m3", rate_vnd=rate, reason=reason)

    def list_counterparties(self, client, path=None, suffix=""):
        return self.http(client, "GET", (path or self.counterparties_path) + suffix)

    def list_agreements(self, client, suffix=""):
        return self.http(client, "GET", self.agreements_path + suffix)

    def version_count(self):
        return self.fixture.owner.execute(
            "SELECT count(*) AS n FROM agreement_line_versions").fetchone()["n"]

    # --- row 11-12 fixture ----------------------------------------------
    def test_supplier_and_subcontractor_revision_keeps_previous_values(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"),
                                          boq_line("THEP", unit="kg", quantity="1000"))

        # One supplier and one subcontractor live on the same project.
        status, supplier = self.create_counterparty(
            manager, "supplier", "Công ty Vật liệu A", tax_code="0101234567",
            contacts=[contact("Trần Thị B", position="Kinh doanh",
                              phone="0901234567", email="b@example.test")])
        self.assertEqual(201, status, supplier)
        status, subcontractor = self.create_counterparty(
            manager, "subcontractor", "Công ty Thi công B",
            contacts=[contact("Nguyễn Văn C", phone="0912345678")])
        self.assertEqual(201, status, subcontractor)
        self.assertNotEqual(supplier["organization_id"], subcontractor["organization_id"])

        status, listed = self.list_counterparties(member)
        self.assertEqual(200, status, listed)
        self.assertEqual(sorted(["supplier", "subcontractor"]),
                         sorted(row["role"] for row in listed["items"]))
        supplier_row = next(row for row in listed["items"]
                            if row["counterparty_id"] == supplier["counterparty_id"])
        self.assertEqual(("Công ty Vật liệu A", "0101234567", 1),
                         (supplier_row["name"], supplier_row["tax_code"],
                          len(supplier_row["contacts"])))
        self.assertEqual(("Trần Thị B", "Kinh doanh", "0901234567", "b@example.test"),
                         (supplier_row["contacts"][0]["name"],
                          supplier_row["contacts"][0]["position"],
                          supplier_row["contacts"][0]["phone"],
                          supplier_row["contacts"][0]["email"]))

        # Agreement lines pin the exact BoQ version/work item and published unit.
        status, agreement = self.create_agreement(
            manager, subcontractor["counterparty_id"],
            [self.line(version, items["MONG"]["id"]),
             self.line(version, items["THEP"]["id"], quantity="100.000", unit="kg",
                       rate="2000")])
        self.assertEqual(201, status, agreement)
        mong = next(row for row in agreement["lines"]
                    if row["boq_item_id"] == items["MONG"]["id"])
        self.assertEqual((1, "5.500", "m3", 1000),
                         (mong["version"], mong["quantity"], mong["unit"], mong["rate_vnd"]))
        status, listed = self.list_agreements(member)
        self.assertEqual(200, status, listed)
        listed_line = next(row for row in listed["items"][0]["lines"]
                           if row["boq_item_id"] == items["MONG"]["id"])
        self.assertEqual(("MONG", "Hạng mục MONG", 1, "5.500", "m3"),
                         (listed_line["boq_code"], listed_line["boq_name"],
                          listed_line["version"], listed_line["quantity"],
                          listed_line["unit"]))
        self.assertEqual([(1, "5.500", 1000)],
                         [(row["version"], row["quantity"], row["rate_vnd"])
                          for row in listed_line["history"]])

        # Revising a line appends a version; the previous awarded values stay visible.
        payload = self.revise_payload(agreement["agreement_id"], mong["line_id"],
                                      reason="Điều chỉnh theo phụ lục 01")
        status, revision = self.http(manager, "POST", self.agreements_path, payload)
        self.assertEqual(201, status, revision)
        self.assertEqual((2, 1, "6.250", 1200, "m3"),
                         (revision["version"], revision["supersedes_version"],
                          revision["quantity"], revision["rate_vnd"], revision["unit"]))
        status, listed = self.list_agreements(member)
        revised = next(row for row in listed["items"][0]["lines"]
                       if row["boq_item_id"] == items["MONG"]["id"])
        self.assertEqual((2, "6.250", 1200, "Điều chỉnh theo phụ lục 01"),
                         (revised["version"], revised["quantity"], revised["rate_vnd"],
                          revised["reason"]))
        self.assertEqual([(1, "5.500", 1000, None, "Quản lý A"),
                          (2, "6.250", 1200, "Điều chỉnh theo phụ lục 01", "Quản lý A")],
                         [(row["version"], row["quantity"], row["rate_vnd"], row["reason"],
                           row["actor"]) for row in revised["history"]])
        self.assertFalse(revised["history_truncated"])

        # A stale revision (prepared against version 1) is refused without a write.
        before = self.version_count()
        stale = dict(payload, key=str(uuid4()))
        self.assertEqual(409, self.http(manager, "POST", self.agreements_path, stale)[0])
        self.assertEqual(before, self.version_count())
        # The exact same key and payload replays the stored receipt.
        status, again = self.http(manager, "POST", self.agreements_path, payload)
        self.assertEqual(201, status, again)
        self.assertEqual({key: revision[key] for key in revision}, again)
        self.assertEqual(before, self.version_count())
        # A different payload under the same key is a conflict, not a second write.
        changed = dict(payload, quantity="7.000")
        self.assertEqual(409, self.http(manager, "POST", self.agreements_path, changed)[0])
        self.assertEqual(before, self.version_count())

        # A plain member can read but never creates counterparties or agreements.
        self.assertEqual(403, self.create_counterparty(
            member, "supplier", "Công ty Khác")[0])
        self.assertEqual(403, self.create_agreement(
            member, supplier["counterparty_id"],
            [self.line(version, items["MONG"]["id"], quantity="1.000", unit="m3")])[0])

    def test_cross_project_denial_and_role_reuse_across_projects(self):
        manager, member, outsider = (self.user(self.manager), self.user(self.author),
                                     self.user(self.outsider))
        status, supplier = self.create_counterparty(manager, "supplier", "Công ty Vật liệu A")
        self.assertEqual(201, status, supplier)

        # The same organization takes the client role on another project.
        project_b = uuid4()
        with self.fixture.owner.transaction():
            self.fixture.owner.execute(
                "INSERT INTO projects (workspace_id, id, name) VALUES (%s,%s,'Dự án B')",
                (self.author["workspace"], project_b))
            self.fixture.owner.execute(
                "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                (self.author["workspace"], project_b, self.manager["account"]))
        path_b = (f"/api/workspaces/{self.author['workspace']}/projects/{project_b}"
                  "/counterparties")
        status, client = self.http(manager, "POST", path_b,
                                   self.counterparty_payload("client", "Công ty Vật liệu A"))
        self.assertEqual(201, status, client)
        self.assertEqual(supplier["organization_id"], client["organization_id"])
        self.assertNotEqual(supplier["counterparty_id"], client["counterparty_id"])
        status, listed_b = self.list_counterparties(manager, path=path_b)
        self.assertEqual(200, status, listed_b)
        self.assertEqual([("client", "Công ty Vật liệu A")],
                         [(row["role"], row["name"]) for row in listed_b["items"]])
        # Project A still sees only its own supplier assignment.
        status, listed_a = self.list_counterparties(member)
        self.assertEqual([("supplier", "Công ty Vật liệu A")],
                         [(row["role"], row["name"]) for row in listed_a["items"]])

        # A project outsider cannot read or write project A's counterparties.
        self.assertEqual(404, self.list_counterparties(outsider)[0])
        self.assertEqual(404, self.create_counterparty(outsider, "supplier",
                                                       "Công ty Ngoài")[0])
        self.assertEqual(404, self.http(outsider, "GET", self.agreements_path)[0])
        # Domain-level cross-project scope is denied before any row is returned.
        crossing = Scope(self.author["workspace"], self.author["project"],
                         self.outsider["account"])
        with self.fixture.runtime() as db:
            for call in (lambda: counterparties.read(db, crossing),
                         lambda: counterparties.change(
                             db, crossing, self.counterparty_payload("supplier", "Công ty Ngoài"))):
                with self.assertRaises(MaterialError) as denied:
                    call()
                self.assertEqual(404, denied.exception.status, str(denied.exception))

    def test_boq_pin_unit_mismatch_validation_and_bounded_pages(self):
        manager, member = self.user(self.manager), self.user(self.author)
        version, items = self.publish_boq(manager, boq_line("MONG"),
                                          boq_line("THEP", unit="kg", quantity="1000"))
        status, subcontractor = self.create_counterparty(
            manager, "subcontractor", "Công ty Thi công B")
        self.assertEqual(201, status, subcontractor)
        counterparty = subcontractor["counterparty_id"]

        # Unit/BoQ pin mismatches are rejected before any agreement row exists.
        for lines in (
                [self.line(version, items["MONG"]["id"], unit="kg")],
                [self.line(version, str(uuid4()))],
                [self.line(version + 99, items["MONG"]["id"])]):
            status, result = self.create_agreement(manager, counterparty, lines)
            self.assertIn(status, (400, 409), result)
        self.assertEqual(0, self.fixture.owner.execute(
            "SELECT count(*) AS n FROM agreements").fetchone()["n"])

        # Quantity/rate/unit grammar mirrors the BoQ decimal rules.
        for bad in (self.line(version, items["MONG"]["id"], quantity="1.0001"),
                    self.line(version, items["MONG"]["id"], quantity="0"),
                    self.line(version, items["MONG"]["id"], quantity="-1.00"),
                    self.line(version, items["MONG"]["id"], rate="1.5"),
                    self.line(version, items["MONG"]["id"], unit="litre")):
            self.assertEqual(400, self.create_agreement(manager, counterparty, [bad])[0],
                             bad)
        # Owner agreements cannot target a subcontractor; codes stay unique.
        self.assertEqual(409, self.create_agreement(
            manager, counterparty, [self.line(version, items["MONG"]["id"])],
            kind="owner")[0])
        status, agreement = self.create_agreement(
            manager, counterparty, [self.line(version, items["MONG"]["id"])],
            code="HD-001")
        self.assertEqual(201, status, agreement)
        self.assertEqual(409, self.create_agreement(
            manager, counterparty, [self.line(version, items["MONG"]["id"])],
            code="HD-001")[0])
        line = agreement["lines"][0]

        # A revision cannot change the pinned BoQ line or unit.
        before = self.version_count()
        self.assertEqual(400, self.http(manager, "POST", self.agreements_path,
                                        self.revise_payload(
                                            agreement["agreement_id"], line["line_id"],
                                            unit="kg"))[0])
        self.assertEqual(before, self.version_count())
        # A direct insert that bypasses the domain is stopped by the schema trigger.
        with self.assertRaises(errors.CheckViolation):
            with self.fixture.owner.transaction():
                self.fixture.owner.execute(
                    """INSERT INTO agreement_line_versions
                       (workspace_id, project_id, agreement_id, line_id, version,
                        supersedes_version, boq_version, boq_item_id, unit, quantity,
                        rate_vnd, reason, actor_id)
                       VALUES (%s,%s,%s,%s,2,1,%s,%s,'kg',1.000,1000,'Sai đơn vị',%s)""",
                    (self.author["workspace"], self.author["project"],
                     agreement["agreement_id"], line["line_id"], version,
                     items["MONG"]["id"], self.manager["account"]))

        # Lists are bounded and continue with an opaque cursor.
        for suffix in ("Một", "Hai", "Ba"):
            self.assertEqual(201, self.create_counterparty(
                manager, "supplier", "Công ty " + suffix)[0])
        collected, suffix = [], "?limit=1"
        for _ in range(10):
            status, page = self.list_counterparties(member, suffix=suffix)
            self.assertEqual(200, status, page)
            self.assertEqual(1, len(page["items"]))
            collected.append(page["items"][0]["counterparty_id"])
            if page["after"] is None:
                break
            suffix = f"?limit=1&after={page['after']}"
        # One subcontractor plus three suppliers; each page is one distinct row.
        self.assertEqual(4, len(set(collected)))
        self.assertEqual(4, len(collected))
        # A cursor minted for one project/account/view cannot be replayed elsewhere.
        status, page = self.list_counterparties(member, suffix="?limit=1")
        self.assertEqual(200, status, page)
        self.assertIsNotNone(page["after"])
        self.assertEqual(400, self.http(
            member, "GET", self.agreements_path + f"?limit=1&after={page['after']}")[0])
        status, first = self.list_agreements(member, suffix="?limit=1")
        self.assertEqual(200, status, first)
        self.assertEqual(400, self.http(member, "GET",
                                        self.agreements_path + "?limit=abc")[0])
        self.assertEqual(400, self.http(member, "GET",
                                        self.counterparties_path + "?other=1")[0])
