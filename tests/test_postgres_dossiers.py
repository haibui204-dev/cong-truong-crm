"""Synthetic technical dossier contracts over two authenticated PostgreSQL listeners."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from urllib.parse import urlencode
from urllib.request import build_opener
from uuid import uuid4

from playwright.sync_api import expect

from test_postgres_browser_app import BrowserFixture, VIEWPORTS


class DossierTests(BrowserFixture):
    def setUp(self):
        super().setUp()
        self.path = self.path.removesuffix("/materials") + "/dossiers"

    @staticmethod
    def submission(**fields):
        payload = dict(action="submit", key=str(uuid4()), category="drawing", due="2026-12-02",
                       title="Bản vẽ trục A", reference="MAU-BV01", scope="Tầng 1",
                       evidence="Bản kiểm tra giả lập 01")
        return {**payload, **fields}

    @staticmethod
    def transition(record, action, **fields):
        return dict(action=action, dossier=record["id"], version=record["version"],
                    key=str(uuid4()), **fields)

    def write(self, client, payload, **options):
        status, result = self.http(client, "POST", self.path, payload, **options)
        self.assertEqual(201 if payload["action"] == "submit" else 200, status, result)
        return result

    def read(self, client, suffix="", **options):
        status, result = self.http(client, "GET", self.path + suffix, **options)
        self.assertEqual(200, status, result)
        return result

    def add_member(self, account, role, *, project=None):
        project = project or self.author
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,%s)",
                        (project["workspace"], project["project"], account["account"], role))

    def test_current_authority_and_personal_queue(self):
        author, manager, outside = map(self.user, (self.author, self.manager, self.outsider))
        self.assertEqual(401, self.http(build_opener(), "GET", self.path)[0])
        self.assertEqual(403, self.http(author, "POST", self.path, self.submission(),
                                       origin="http://127.0.0.1:9999")[0])
        submission = self.submission()
        first = self.write(author, submission)
        detail = "/" + first["id"]
        send_back = self.transition(first, "return", reason="Làm rõ trục kỹ thuật")
        approve = self.transition(first, "approve", reason="Đã kiểm tra")
        self.assertEqual(404, self.http(outside, "GET", self.path)[0])
        self.assertEqual(404, self.http(outside, "GET", self.path + detail)[0])

        own = self.write(manager, self.submission(title="Hồ sơ của quản lý", reference="MAU-BV02"))
        self.assertEqual([], self.read(manager, "/" + own["id"])["actions"])
        for action in ("return", "approve"):
            self.assertEqual(403, self.http(manager, "POST", self.path,
                                           self.transition(own, action, reason="Tự xử lý"))[0])
        self.assertEqual([], self.read(author, "?view=mine")["items"])
        self.assertEqual([], self.read(author, detail)["actions"])
        self.assertEqual({"return", "approve"}, set(self.read(manager, detail)["actions"]))
        self.assertEqual([first["id"]], [row["id"] for row in self.read(manager, "?view=mine")["items"]])
        self.assertEqual(403, self.http(author, "POST", self.path, send_back)[0])
        self.assertEqual(403, self.http(author, "POST", self.path, approve)[0])

        # A second project membership cannot make an ID portable across scopes.
        self.add_member(self.manager, "manager", project=self.outsider)
        other = f"/api/workspaces/{self.outsider['workspace']}/projects/{self.outsider['project']}/dossiers"
        self.assertEqual(200, self.http(manager, "GET", other)[0])
        self.assertEqual(404, self.http(manager, "GET", other + detail)[0])
        self.assertEqual(404, self.http(manager, "POST", other, approve)[0])
        self.add_member(self.outsider, "member")
        self.assertEqual([], self.read(outside)["items"])
        self.assertEqual(404, self.http(outside, "GET", self.path + detail)[0])
        self.assertEqual(404, self.http(outside, "POST", self.path, approve)[0])

        returned = self.write(manager, send_back, base=self.replica)
        self.assertEqual(["resubmit"], self.read(author, detail)["actions"])
        self.assertEqual([first["id"]], [row["id"] for row in self.read(author, "?view=mine")["items"]])
        self.assertEqual([], self.read(manager, "?view=mine")["items"])
        revised = self.transition(returned, "resubmit", reference="MAU-BV03", scope="Tầng 1 bổ sung",
                                  evidence="Kiểm tra lại")
        self.assertEqual(403, self.http(manager, "POST", self.path, revised)[0])
        self.db.execute("DELETE FROM project_members WHERE account_id=%s AND project_id=%s",
                        (self.manager["account"], self.manager["project"]))
        self.assertEqual(404, self.http(manager, "POST", self.path, send_back, base=self.replica)[0])
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.author["account"],))
        self.assertEqual(404, self.http(author, "POST", self.path, submission)[0])
        self.assertEqual(404, self.http(author, "GET", self.path + "?view=mine")[0])

    def test_database_rejects_non_member_and_non_manager_writes_via_runtime_login(self):
        import psycopg
        from foundation import dossiers as dossier_service
        from foundation.material_requests import MaterialError, Scope
        author_client = self.user(self.author)
        first = self.write(author_client, self.submission())
        workspace, project = self.author["workspace"], self.author["project"]
        author_id, outsider_id = self.author["account"], self.outsider["account"]
        dossier_id = first["id"]
        # Direct dossier row naming a current non-member author must fail at the DB boundary.
        with self.assertRaises(psycopg.errors.CheckViolation):
            with self.runtime.transaction():
                self.runtime.execute(
                    """INSERT INTO technical_dossiers (workspace_id,project_id,id,author_id,title,category,
                        due,state,version,revision) VALUES (%s,%s,%s,%s,'X','drawing','2026-12-02','submitted',1,1)""",
                    (workspace, project, str(uuid4()), outsider_id))
        # Direct decision event naming a non-member actor passes the reviewer<>author CHECK
        # but must fail the membership boundary even over the runtime login.
        # Stage the valid v1->v2 transition first so the history trigger passes and
        # the authority trigger is the one that rejects (same 23514 code, specific message).
        with self.assertRaisesRegex(psycopg.errors.CheckViolation,
                                    "actor is not a project member"):
            with self.runtime.transaction():
                self.runtime.execute(
                    """UPDATE technical_dossiers SET state='returned',version=2
                       WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                    (workspace, project, dossier_id))
                self.runtime.execute(
                    """INSERT INTO technical_events (workspace_id,project_id,dossier_id,version,revision,
                        author_id,actor_id,previous_state,state,policy_version,reason,command_key,fingerprint)
                        VALUES (%s,%s,%s,2,1,%s,%s,'submitted','returned',1,'Xem lại',%s,%s)""",
                    (workspace, project, dossier_id, author_id, outsider_id, str(uuid4()), b"\x00" * 32))
        # A current member without the manager role must not decide, via service or direct DML.
        # Service hides dossiers the caller may not act on (dossiers.py _current), so a
        # member who is neither author nor manager sees 404, not 403.
        self.add_member(self.outsider, "member")
        outsider_scope = Scope(workspace, project, outsider_id)
        with self.assertRaises(MaterialError) as caught:
            dossier_service.change(self.runtime, outsider_scope,
                                   dict(action="return", dossier=dossier_id, version=1,
                                        key=str(uuid4()), reason="Thành viên thường"))
        self.assertEqual(404, caught.exception.status)
        with self.assertRaisesRegex(psycopg.errors.CheckViolation,
                                    "requires a project manager"):
            with self.runtime.transaction():
                self.runtime.execute(
                    """UPDATE technical_dossiers SET state='returned',version=2
                       WHERE workspace_id=%s AND project_id=%s AND id=%s""",
                    (workspace, project, dossier_id))
                self.runtime.execute(
                    """INSERT INTO technical_events (workspace_id,project_id,dossier_id,version,revision,
                        author_id,actor_id,previous_state,state,policy_version,reason,command_key,fingerprint)
                        VALUES (%s,%s,%s,2,1,%s,%s,'submitted','returned',1,'Xem lại',%s,%s)""",
                    (workspace, project, dossier_id, author_id, outsider_id, str(uuid4()), b"\x01" * 32))
        author_scope = Scope(workspace, project, author_id)
        with self.assertRaises(MaterialError) as caught:
            dossier_service.change(self.runtime, author_scope,
                                   dict(action="approve", dossier=dossier_id, version=1,
                                        key=str(uuid4()), reason="Tự duyệt"))
        self.assertEqual(403, caught.exception.status)
        # The eligible manager decision still succeeds through the runtime login.
        manager_client = self.user(self.manager)
        decided = self.write(manager_client, self.transition(first, "approve", reason="Đã kiểm tra"))
        self.assertEqual("approved", decided["state"])

    def test_concurrent_retry_and_competing_decisions_persist_one_outcome(self):
        self.add_member(self.outsider, "manager")
        author, manager, other_manager = map(self.user, (self.author, self.manager, self.outsider))

        def race(clients, payloads):
            ready = Barrier(2, timeout=8)

            def send(client, payload, base):
                ready.wait()
                return self.http(client, "POST", self.path, payload, base=base)

            with ThreadPoolExecutor(max_workers=2) as pool:
                calls = [pool.submit(send, client, payload, base)
                         for client, payload, base in zip(clients, payloads, (self.primary, self.replica))]
                return [call.result(timeout=12) for call in calls]

        submit = self.submission()
        duplicates = race((author, author), (submit, submit))
        self.assertEqual(201, duplicates[0][0], duplicates[0][1])
        self.assertEqual(duplicates[0], duplicates[1])
        first = duplicates[0][1]
        self.assertEqual(409, self.http(author, "POST", self.path, {**submit, "title": "Đổi ý"})[0])
        actors = (manager, other_manager)
        accounts = (self.manager, self.outsider)
        decisions = (self.transition(first, "return", reason="Cần rà lại"),
                     self.transition(first, "approve", reason="Đã rà soát"))
        outcomes = race(actors, decisions)
        self.assertEqual([200, 409], sorted(status for status, _ in outcomes), outcomes)
        winner = next(index for index, result in enumerate(outcomes) if result[0] == 200)
        self.assertEqual(outcomes[winner], self.http(actors[winner], "POST", self.path, decisions[winner]))
        self.assertEqual(409, self.http(actors[winner], "POST", self.path,
                                       {**decisions[winner], "reason": "Đổi nội dung"})[0])
        self.assertEqual(duplicates[0], self.http(author, "POST", self.path, submit, base=self.replica))

        current = self.read(author, "/" + first["id"], base=self.replica)
        outcome = ("returned", "approved")[winner]
        self.assertEqual((outcome, 2, 1), (current["state"], current["version"], current["revision"]))
        events = self.db.execute("""SELECT version,revision,state,actor_id,reason,policy_version
            FROM technical_events WHERE dossier_id=%s ORDER BY version""", (first["id"],)).fetchall()
        self.assertEqual([
            dict(version=1, revision=1, state="submitted", actor_id=self.author["account"], reason=None,
                 policy_version=1),
            dict(version=2, revision=1, state=outcome, actor_id=accounts[winner]["account"],
                 reason=decisions[winner]["reason"], policy_version=1),
        ], events)
        self.assertEqual([first["id"]], [row["id"] for row in self.read(manager)["items"]])

    def test_bounded_commands_and_scoped_collection_continuations(self):
        author, manager = map(self.user, (self.author, self.manager))
        for fields in ({"reference": "SOURCE-01"}, {"category": "other"}, {"due": "2026-02-30"},
                       {"title": "x" * 151}, {"scope": "x" * 1501}, {"evidence": "  "}, {"estimate": 100}):
            with self.subTest(fields=tuple(fields)):
                self.assertEqual(400, self.http(author, "POST", self.path, self.submission(**fields))[0])
        self.assertEqual([], self.read(author)["items"])
        ids = {self.write(author, self.submission(reference=f"MAU-BV{i:02}"))["id"] for i in range(3)}
        ids_seen = []
        next_page = "?limit=1&view=all"
        for index in range(3):
            data = self.read(manager, next_page, base=self.replica if index else self.primary)
            self.assertEqual(1, len(data["items"]))
            ids_seen.append(data["items"][0]["id"])
            if index < 2:
                self.assertTrue(data["after"])
                next_page = "?" + urlencode(dict(limit=1, view="all", after=data["after"]))
                self.assertEqual(400, self.http(author, "GET", self.path + next_page)[0])
                for replacement in (next_page.replace("limit=1", "limit=2"),
                                    next_page.replace("view=all", "view=mine")):
                    self.assertEqual(400, self.http(manager, "GET", self.path + replacement)[0])
            else:
                self.assertIsNone(data["after"])
        self.assertEqual(ids, set(ids_seen))
        self.assertEqual(400, self.http(manager, "GET", self.path + "?limit=101")[0])
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.manager["account"],))
        self.assertEqual(404, self.http(manager, "GET", self.path + next_page, base=self.replica)[0])

    def test_history_pages_preserve_correlated_decisions_and_current_access(self):
        author, manager = map(self.user, (self.author, self.manager))
        record = self.write(author, self.submission(reference="MAU-BV01", scope="Khu 1", evidence="Bản 1"))
        for revision in range(1, 21):
            record = self.write(manager, self.transition(record, "return", reason=f"Bổ sung bản {revision}"))
            next_revision = revision + 1
            record = self.write(author, self.transition(record, "resubmit", reference=f"MAU-BV{next_revision:02}",
                               scope=f"Khu {next_revision}", evidence=f"Bản {next_revision}"))
        record = self.write(manager, self.transition(record, "return", reason="Bổ sung bản 21"))
        detail = "/" + record["id"]
        newest = self.read(author, detail)
        self.assertEqual(list(range(21, 1, -1)), [row["revision"] for row in newest["history"]])
        self.assertTrue(newest["after"])
        older_path = detail + "?" + urlencode({"after": newest["after"]})

        record = self.write(author, self.transition(record, "resubmit", reference="MAU-BV22",
                                                      scope="Khu 22", evidence="Bản 22"))
        record = self.write(manager, self.transition(record, "approve", reason="Đã duyệt bản 22"))
        older = self.read(author, older_path, base=self.replica)
        self.assertEqual([1], [row["revision"] for row in older["history"]])
        self.assertIsNone(older["after"])
        self.assertEqual(400, self.http(manager, "GET", self.path + older_path)[0])
        fresh = self.read(author, detail, base=self.replica)
        self.assertEqual(list(range(22, 2, -1)), [row["revision"] for row in fresh["history"]])
        self.assertEqual(22, older["revision"])
        rows = fresh["history"][:1] + newest["history"] + older["history"]
        for revision, row in zip(range(22, 0, -1), rows, strict=True):
            outcome, reason = ("approved", "Đã duyệt bản 22") if revision == 22 else (
                "returned", f"Bổ sung bản {revision}")
            self.assertEqual((revision, f"MAU-BV{revision:02}", f"Khu {revision}", f"Bản {revision}",
                              outcome, reason, "Quản lý A", 1),
                             tuple(row[key] for key in ("revision", "reference", "scope", "evidence", "outcome",
                                                       "reason", "reviewer", "policy_version")))
            submitted, decided = (datetime.fromisoformat(row[key]) for key in ("submitted_at", "decided_at"))
            self.assertIsNotNone(submitted.tzinfo)
            self.assertLessEqual(submitted, decided)
        self.assertEqual(44, record["version"])
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (self.author["account"],))
        self.assertEqual(404, self.http(author, "GET", self.path + older_path, base=self.replica)[0])
        with self.chromium() as browser:
            page = browser.new_page(viewport=VIEWPORTS[1])
            self.open_dossiers(page, self.manager, base=self.replica)
            page.locator("#record-view").select_option("all")
            page.locator("#list").get_by_role("button", name="Bản vẽ trục A").click()
            versions = page.locator("#events > li")
            expect(versions).to_have_count(20)
            page.locator("#older").click()
            expect(versions).to_have_count(22)
            expect(versions.first).to_contain_text("MAU-BV22")
            expect(versions.last).to_contain_text("MAU-BV01")
            expect(page.locator("#older")).to_be_hidden()

    def open_dossiers(self, page, account, **options):
        self.browser_login(page, account, **options)
        page.get_by_role("link", name="Hồ sơ kỹ thuật", exact=True).click()
        expect(page.locator("#workspace")).to_be_visible()
        expect(page.locator("#context")).to_contain_text("Công trường A · Mẫu")
        expect(page.locator("#record-view")).to_have_value("mine")

    def test_desktop_and_mobile_review_from_the_personal_queue(self):
        with self.chromium() as browser:
            for viewport in VIEWPORTS:
                with (self.subTest(viewport=viewport), browser.new_context(viewport=viewport) as author_context,
                      browser.new_context(viewport=viewport) as manager_context):
                    self.browser_flow(author_context.new_page(), manager_context.new_page(), viewport["width"])

    def fill_draft(self, page, title, reference):
        page.locator("#new").click()
        page.locator("#editor [name=category]").select_option("drawing")
        page.locator("#editor [name=title]").fill(title)
        page.locator("#editor [name=due]").fill("2026-12-02")
        page.locator("#editor [name=reference]").fill(reference)
        page.locator("#editor [name=scope]").fill("Tầng 1 · phạm vi gốc")
        page.locator("#editor [name=evidence]").fill("Chỉ dẫn kiểm tra ban đầu")

    def test_replaced_session_cannot_send_draft_from_older_tab(self):
        with self.chromium() as browser:
            for retry in (False, True):
                with self.subTest(retry=retry), browser.new_context(viewport=VIEWPORTS[1]) as context:
                    older = context.new_page()
                    self.open_dossiers(older, self.author)
                    self.fill_draft(older, "Bản soạn của Hiện trường A", "MAU-SESSION")
                    action = older.locator("#submit")
                    command_url = self.primary + self.path
                    if retry:
                        older.route(command_url, lambda route: route.abort())
                        action.click()
                        action = older.locator("#retry")
                        expect(action).to_be_visible()
                        expect(action).to_be_enabled()
                        older.unroute(command_url)

                    newer = context.new_page()
                    newer.goto(self.primary)
                    expect(newer.locator("#account")).to_have_text("Hiện trường A")
                    newer.locator("#logout").click()
                    expect(newer.locator("#login-name")).to_be_visible()
                    self.browser_login(newer, self.manager)
                    expect(newer.locator("#account")).to_have_text("Quản lý A")

                    with older.expect_response(lambda response: response.url == command_url
                                               and response.request.method == "POST") as denied:
                        action.click()
                    self.assertEqual(403, denied.value.status)
                    expect(older.locator("#workspace")).to_be_hidden()
                    expect(older.locator("#account")).to_be_empty()
                    expect(older.locator("#editor [name=title]")).to_have_value("")
                    expect(older.locator("#retry")).to_be_hidden()
                    self.assertEqual([], self.read(self.user(self.manager))["items"])

    def assert_fits_mobile_viewport(self, page):
        report = page.evaluate("""() => {
            const offenders = [];
            for (const el of document.querySelectorAll("*")) {
                const rect = el.getBoundingClientRect();
                if (rect.right > window.innerWidth + 1 || rect.left < -1) {
                    const style = getComputedStyle(el);
                    const text = (el.textContent || "").trim().replace(/\\s+/g, " ").slice(0, 80);
                    offenders.push(el.tagName + "#" + (el.id || "") + "." +
                        (typeof el.className === "string" ? el.className : "") +
                        " L=" + Math.round(rect.left) + " R=" + Math.round(rect.right) +
                        " wrap=" + style.overflowWrap + " minw=" + style.minWidth + " <" + text + ">");
                }
            }
            return {innerWidth: window.innerWidth,
                    scrollWidth: document.documentElement.scrollWidth,
                    offenders: offenders.slice(0, 12)};
        }""")
        self.assertTrue(report["scrollWidth"] <= report["innerWidth"],
                        f"mobile 390px overflow: {report}")

    def browser_flow(self, author, manager, width):
        self.open_dossiers(author, self.author)
        self.open_dossiers(manager, self.manager, base=self.replica)
        expect(author.locator("#account")).to_have_text("Hiện trường A")
        expect(manager.locator("#account")).to_have_text("Quản lý A")
        title = f"Kiểm tra mặt bằng {width}"
        first_reference = f"MAU-{'BV' * 20}{width}"
        second_reference = f"MAU-NG{width}"
        author_item = author.locator("#list").get_by_role("button", name=title)
        manager_item = manager.locator("#list").get_by_role("button", name=title)
        self.fill_draft(author, title, first_reference)
        self.assert_fits_mobile_viewport(author)

        attempts, receipts = [], []

        def lose_first_response(route):
            if route.request.method != "POST":
                route.continue_()
                return
            attempts.append(route.request.post_data_json)
            response = route.fetch()
            receipts.append((response.status, response.json()))
            if len(attempts) == 1:
                route.abort()
            else:
                route.fulfill(response=response)

        author.route(self.primary + self.path, lose_first_response)
        author.locator("#submit").click()
        expect(author.locator("#retry")).to_be_visible()
        expect(author.locator("#retry")).to_be_enabled()
        author.locator("#retry").click()
        expect(author.locator("#current-reference")).to_have_text(first_reference)
        author.unroute(self.primary + self.path, lose_first_response)
        self.assertEqual(2, len(attempts))
        self.assertEqual(attempts[0], attempts[1])
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual(201, receipts[0][0])
        expect(author.locator("#summary")).to_contain_text("Chờ duyệt")
        expect(author.locator("#summary")).to_contain_text("Bản vẽ")
        expect(author.locator("#review")).to_be_hidden()
        expect(author_item).to_have_count(0)
        author.locator("#record-view").select_option("all")
        expect(author_item).to_have_count(1)
        author.locator("#record-view").select_option("mine")
        expect(author_item).to_have_count(0)

        manager.locator("#reload").click()
        manager_item.click()
        expect(manager.locator("#summary")).to_contain_text("2026-12-02")
        manager.locator("#review [name=reason]").fill("Bổ sung minh chứng kiểm tra")
        manager.locator("#return").click()
        expect(manager.locator("#summary")).to_contain_text("Đã trả bổ sung")
        expect(manager_item).to_have_count(0)
        author.locator("#reload").click()
        author_item.click()
        expect(author.locator("#events")).to_contain_text("Bổ sung minh chứng kiểm tra")
        expect(author.locator("#editor [name=title]")).to_be_hidden()
        author.locator("#editor [name=reference]").fill(second_reference)
        author.locator("#editor [name=scope]").fill("Tầng 1 · phạm vi đã sửa")
        author.locator("#editor [name=evidence]").fill("Chỉ dẫn kiểm tra bổ sung")
        correction_posts = []
        failed_detail_reads = []

        def fail_first_saved_read(route):
            request = route.request
            if request.method == "POST":
                correction_posts.append(request.post_data_json)
            elif request.url.startswith(self.primary + self.path + "/") and not failed_detail_reads:
                failed_detail_reads.append(request.url)
                route.fulfill(status=503, json={"message": "Lỗi tải giả lập"})
                return
            route.continue_()

        author.route(self.primary + self.path + "**", fail_first_saved_read)
        author.locator("#submit").click()
        expect(author.locator("#refresh-saved")).to_be_visible()
        expect(author.locator("#notice")).to_contain_text("Đã lưu hồ sơ")
        expect(author.locator("#retry")).to_be_hidden()
        author.locator("#refresh-saved").click()
        expect(author.locator("#current-reference")).to_have_text(second_reference)
        author.unroute(self.primary + self.path + "**", fail_first_saved_read)
        self.assertEqual(1, len(failed_detail_reads))
        self.assertEqual(["resubmit"], [post["action"] for post in correction_posts])
        expect(author.locator("#summary")).to_contain_text("Bản 2")
        expect(author_item).to_have_count(0)

        manager.locator("#reload").click()
        manager_item.click()
        expect(manager.locator("#current-reference")).to_have_text(second_reference)
        manager.locator("#review [name=reason]").fill("Đã đối chiếu bản bổ sung")
        manager.locator("#approve").click()
        expect(manager.locator("#summary")).to_contain_text("Đã duyệt")
        expect(manager_item).to_have_count(0)
        expect(manager.locator("#review")).to_be_hidden()
        versions = manager.locator("#events > li")
        expect(versions).to_have_count(2)
        for index, fields in enumerate(((second_reference, "Tầng 1 · phạm vi đã sửa", "Chỉ dẫn kiểm tra bổ sung",
                                          "Đã đối chiếu bản bổ sung"),
                                         (first_reference, "Tầng 1 · phạm vi gốc", "Chỉ dẫn kiểm tra ban đầu",
                                          "Bổ sung minh chứng kiểm tra"))):
            for field in (*fields, "Quản lý A", "Phiên bản quy trình duyệt: 1"):
                expect(versions.nth(index)).to_contain_text(field)
            expect(versions.nth(index).locator("time")).to_have_count(2)
        self.assert_fits_mobile_viewport(manager)

    def test_stale_review_requires_reading_new_revision_and_explicit_resend(self):
        self.add_member(self.outsider, "manager")
        author, other_manager = map(self.user, (self.author, self.outsider))
        submission = self.submission()
        first = self.write(author, submission)
        with self.chromium() as browser:
            page = browser.new_page(viewport=VIEWPORTS[1])
            self.open_dossiers(page, self.manager)
            page.locator("#list").get_by_role("button", name=submission["title"]).click()
            expect(page.locator("#review-heading")).to_have_text("Xử lý bản 1")
            reason = "Đã đối chiếu theo ý kiến hiện trường"
            page.locator("#review [name=reason]").fill(reason)
            returned = self.write(other_manager, self.transition(first, "return", reason="Bổ sung bản vẽ"),
                                  base=self.replica)
            revised = self.write(author, self.transition(returned, "resubmit", reference="MAU-BV02",
                                 scope="Trục A đã sửa", evidence="Bản vẽ mới"))
            posts = []

            def watch_command(request):
                if request.method == "POST" and request.url == self.primary + self.path:
                    posts.append(request.post_data_json)

            page.on("request", watch_command)
            page.locator("#approve").click()
            expect(page.locator("#conflict")).to_be_visible()
            expect(page.locator("#draft-summary")).to_contain_text(reason)
            expect(page.locator("#current-reference")).to_have_text("MAU-BV02")
            expect(page.locator("#review")).to_be_hidden()
            self.assertEqual([1], [payload["version"] for payload in posts])
            self.assertEqual("submitted", self.read(author, "/" + first["id"])["state"])

            page.locator("#apply").click()
            expect(page.locator("#review-heading")).to_have_text("Xử lý bản 2")
            expect(page.locator("#review [name=reason]")).to_have_value(reason)
            self.assertEqual(1, len(posts))
            page.locator("#approve").click()
            expect(page.locator("#summary")).to_contain_text("Đã duyệt")
            self.assertEqual([1, revised["version"]], [payload["version"] for payload in posts])
            self.assertNotEqual(posts[0]["key"], posts[1]["key"])
            self.assertEqual(reason, self.read(author, "/" + first["id"])["history"][0]["reason"])
