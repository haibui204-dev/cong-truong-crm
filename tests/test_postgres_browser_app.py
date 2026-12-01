"""HTTP/browser integration across two independent WSGI listeners and one PostgreSQL."""
from contextlib import ExitStack, contextmanager
from http.cookiejar import CookieJar
import json
from pathlib import Path
from secrets import token_bytes
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from waitress import create_server

from foundation.browser_app import App
from foundation.material_requests import Scope, command
from foundation.migrate import MIGRATIONS
from foundation.seed_browser import seed
from postgres_fixture import PostgresFixture, historical_material, historical_snapshot

VIEWPORTS = ({"width":1440,"height":900},{"width":390,"height":844})


class BrowserFixture(unittest.TestCase):
    def setUp(self):
        self.fixture=PostgresFixture(self,create_schema=False)
        schema=self.fixture.schema
        key = token_bytes(32)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        # Owner connection is only for fixtures, revocation and authoritative assertions.
        self.db=self.fixture.owner
        self.author,self.manager,self.outsider = seed(self.db,schema)
        self.fixture.configure()
        self.runtime=self.fixture.runtime()
        options = self.app_options()
        app = App(self.fixture.runtime_dsn,schema,"http://127.0.0.1:8765",key,**options)
        self.primary = self.start(app)
        self.replica = self.start(App(self.fixture.runtime_dsn,schema,"http://127.0.0.1:8765",key,**options))
        self.path = f"/api/workspaces/{self.author['workspace']}/projects/{self.author['project']}/materials"

    def app_options(self):
        return {}

    def start(self, app):
        server = create_server(app, host="127.0.0.1",port=0,threads=4)
        app.host = f"127.0.0.1:{server.effective_port}"
        app.origin = "http://"+app.host
        worker=Thread(target=server.run,daemon=True)
        worker.start()
        self.stack.callback(self.stop,server,worker)
        return app.origin

    @staticmethod
    def stop(server,worker):
        server.task_dispatcher.shutdown()
        server.close()
        worker.join(3)

    def http(self, client, method, path, data=None, *, base=None, origin=None, headers=None):
        base=base or self.primary
        content=json.dumps(data).encode() if data is not None else None
        headers={"Origin":base if origin is None else origin} | (headers or {})
        if content:
            headers["Content-Type"]="application/json"
        try:
            response=client.open(Request(base+path,method=method,data=content,headers=headers),timeout=10)
        except HTTPError as error:
            response=error
        with response:
            return response.status,json.load(response)

    def user(self, account):
        client=build_opener(HTTPCookieProcessor(CookieJar()))
        self.assertEqual(200,self.http(client,"POST","/api/session",{
            "login": account["login"],"password": account["password"]})[0])
        return client

    @staticmethod
    def purchase(title="Mẫu"):
        return {"action":"submit","key":str(uuid4()),"title":title,"justification":"Lắp đặt","estimate":100}

    @contextmanager
    def chromium(self):
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch()
            try:
                yield browser
            finally:
                browser.close()

    def browser_login(self,page,account,*,base=None):
        page.goto(base or self.primary)
        page.locator("#login-name").fill(account["login"])
        page.locator("#login-password").fill(account["password"])
        page.get_by_role("button",name="Đăng nhập",exact=True).click()
        expect(page.locator("#project")).not_to_have_value("")
        expect(page.locator("#reload")).to_be_enabled()


class BrowserTests(BrowserFixture):
    @staticmethod
    def fill_purchase(page,title,justification="Nội dung đang sửa",estimate="1250"):
        page.locator("#title").fill(title)
        page.locator("#justification").fill(justification)
        page.locator("#estimate").fill(estimate)

    @staticmethod
    def assert_unavailable(control):
        # Either hidden or disabled is acceptable; the action must not be usable.
        if control.is_visible():
            expect(control).to_be_disabled()

    def watch_posts(self,page):
        posts=[]
        def observe(request):
            if request.method=="POST" and request.url==self.primary+self.path:
                posts.append(request.post_data_json)
        page.on("request",observe)
        return posts

    def domain(self,account,**payload):
        return command(self.runtime,Scope(account["workspace"],account["project"],account["account"]),
                       key=payload.pop("key",uuid4()),**payload)

    def fixture_request(self,*,returned=False,key=None):
        title="Hồ sơ thử "+uuid4().hex[:12]
        key=key or uuid4()
        receipt=self.domain(self.author,key=key,action="submit",title=title,
                            justification="Bản đã lưu",estimate=1000)
        if returned:
            receipt=self.domain(self.manager,action="return",request=receipt["id"],
                                version=receipt["version"],reason="Cần bổ sung")
        return {**receipt,"title":title,"key":str(key)}

    def later_returned_revision(self,record):
        receipt=self.domain(self.author,action="resubmit",request=record["id"],
                            version=record["version"],title="Bản khác đã lưu",justification="Một lần sửa khác",
                            estimate=2000)
        return self.domain(self.manager,action="return",request=record["id"],
                           version=receipt["version"],reason="Đối chiếu lần nữa")

    def stored_request(self,request_id):
        return self.db.execute("""SELECT r.state,r.version,r.revision,v.title,v.justification,v.estimate_vnd,
            (SELECT count(*) FROM material_events e WHERE e.request_id=r.id) AS events,
            (SELECT count(*) FROM material_commands c WHERE c.request_id=r.id) AS commands
            FROM material_requests r JOIN material_revisions v ON
            (v.workspace_id,v.project_id,v.request_id,v.revision)=(r.workspace_id,r.project_id,r.id,r.revision)
            WHERE r.id=%s""",(request_id,)).fetchone()

    def open_record(self,page,record):
        page.locator("#records").get_by_role("button",name=record["title"],exact=False).click()
        expect(page.locator("#detail")).to_contain_text(record["title"])

    def test_acknowledged_refresh_failures_never_repeat_post(self):
        with self.chromium() as browser:
            for viewport in VIEWPORTS:
                for failure in ("list","detail","lost-response-then-list"):
                    with self.subTest(viewport=viewport,failure=failure), browser.new_context(viewport=viewport) as context:
                        page=context.new_page()
                        self.browser_login(page,self.author)
                        title="Một lần gửi "+uuid4().hex[:12]
                        self.fill_purchase(page,title)
                        posts=self.watch_posts(page)
                        receipts=[]
                        fault={"armed":False,"injected":False}

                        def intercept(route):
                            request=route.request
                            if request.method=="POST":
                                response=route.fetch()
                                self.assertEqual(201,response.status)
                                receipts.append(response.json())
                                if failure=="lost-response-then-list" and len(receipts)==1:
                                    route.abort()
                                    return
                                fault["armed"]=True
                                route.fulfill(response=response)
                                return
                            detail=request.url.startswith(self.primary+self.path+"/")
                            selected_failure=detail if failure=="detail" else not detail
                            if request.method=="GET" and fault["armed"] and not fault["injected"] and selected_failure:
                                fault["injected"]=True
                                route.fulfill(status=503,content_type="application/json",
                                              body=json.dumps({"message":"Lỗi tải giả lập"}))
                                return
                            route.continue_()

                        page.route(self.primary+self.path+"**",intercept)
                        page.get_by_role("button",name="Gửi đề xuất",exact=True).click()
                        if failure=="lost-response-then-list":
                            expect(page.locator("#retry")).to_be_visible()
                            expect(page.locator("#retry")).to_be_enabled()
                            page.locator("#retry").click()
                        expect(page.locator("#saved-panel")).to_be_visible()
                        expect(page.locator("#saved-message")).to_contain_text("Đã lưu")
                        expect(page.locator("#refresh-saved")).to_be_enabled()
                        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                                        "Visible saved-operation recovery must fit the viewport")
                        self.assertTrue(fault["injected"])
                        expect(page.locator("#retry-panel")).to_be_hidden()
                        self.assert_unavailable(page.locator("#purchase button[type=submit]"))
                        self.assertEqual(2 if failure=="lost-response-then-list" else 1,len(posts))
                        if len(posts)==2:
                            self.assertEqual(posts[0],posts[1],"Uncertain retry must preserve the complete intent")
                            self.assertEqual(receipts[0],receipts[1])
                        saved=self.stored_request(receipts[0]["id"])
                        self.assertEqual((1,1,1),(saved["version"],saved["events"],saved["commands"]))
                        post_count=len(posts)
                        page.locator("#refresh-saved").click()
                        expect(page.locator("#detail")).to_contain_text(title)
                        expect(page.locator("#records").get_by_role("button",name=title,exact=False)).to_have_count(1)
                        expect(page.locator("#new")).to_be_enabled()
                        self.assertEqual(post_count,len(posts),"Refreshing a receipt must issue only GETs")
                        self.assertEqual(1,self.stored_request(receipts[0]["id"])["events"])
                        self.assertEqual(1,self.db.execute(
                            "SELECT count(*) AS n FROM material_revisions WHERE title=%s AND revision=1",(title,)).fetchone()["n"])
                        if failure=="detail":
                            page.locator("#new").click()
                            expect(page.locator("#title")).to_have_value("")
                            next_title="Yêu cầu mới có chủ ý "+uuid4().hex[:12]
                            self.fill_purchase(page,next_title)
                            page.get_by_role("button",name="Gửi đề xuất",exact=True).click()
                            expect(page.locator("#detail")).to_contain_text(next_title)
                            self.assertEqual(post_count+1,len(posts))
                            self.assertNotEqual(posts[0]["key"],posts[-1]["key"])
                            self.assertNotEqual(receipts[0]["id"],receipts[-1]["id"])

    def test_resubmit_conflict_preserves_draft_and_requires_explicit_new_intent(self):
        with self.chromium() as browser:
            for viewport in VIEWPORTS:
                with self.subTest(viewport=viewport), browser.new_context(viewport=viewport) as context:
                    record=self.fixture_request(returned=True)
                    page=context.new_page()
                    self.browser_login(page,self.author)
                    self.open_record(page,record)
                    draft_title="Chỉnh sửa chưa gửi "+str(viewport["width"])
                    draft_reason="Giữ nguyên phần giải trình đang sửa"
                    self.fill_purchase(page,draft_title,draft_reason)
                    latest=self.later_returned_revision(record)
                    self.assertEqual(4,latest["version"])
                    posts=self.watch_posts(page)
                    fault={"armed":False,"injected":False,"saved_armed":False,"saved_injected":False}

                    def fail_first_conflict_read(route):
                        if route.request.method=="POST":
                            response=route.fetch()
                            if response.status==409:
                                fault["armed"]=True
                            elif response.status==200:
                                fault["saved_armed"]=True
                            route.fulfill(response=response)
                            return
                        if fault["saved_armed"] and not fault["saved_injected"] and route.request.url.endswith("/"+str(record["id"])):
                            fault["saved_injected"]=True
                            route.fulfill(status=503,content_type="application/json",
                                          body=json.dumps({"message":"Đã lưu nhưng chưa tải được chi tiết"}))
                            return
                        if fault["armed"] and not fault["injected"] and route.request.url.endswith("/"+str(record["id"])):
                            fault["injected"]=True
                            route.fulfill(status=503,content_type="application/json",
                                          body=json.dumps({"message":"Chưa tải được bản mới"}))
                            return
                        route.continue_()

                    page.route(self.primary+self.path+"**",fail_first_conflict_read)
                    page.get_by_role("button",name="Gửi đề xuất",exact=True).click()
                    expect(page.locator("#conflict-panel")).to_be_visible()
                    expect(page.locator("#refresh-conflict")).to_be_enabled()
                    self.assertTrue(fault["injected"])
                    expect(page.locator("#conflict-draft")).to_contain_text(draft_title)
                    expect(page.locator("#conflict-draft")).to_contain_text(draft_reason)
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"),
                                    "Visible retained-draft recovery must fit the viewport")
                    self.assert_unavailable(page.locator("#apply-conflict"))
                    self.assert_unavailable(page.locator("#purchase button[type=submit]"))
                    self.assertEqual(1,len(posts))
                    self.assertEqual(2,posts[0]["version"])
                    page.locator("#refresh-conflict").click()
                    expect(page.locator("#apply-conflict")).to_be_enabled()
                    expect(page.locator("#detail")).to_contain_text("Bản khác đã lưu")
                    expect(page.locator("#conflict-draft")).to_contain_text(draft_title)
                    self.assertEqual(1,len(posts),"Reading a newer revision must not rebase or submit")
                    page.locator("#apply-conflict").click()
                    expect(page.locator("#title")).to_have_value(draft_title)
                    expect(page.locator("#justification")).to_have_value(draft_reason)
                    expect(page.locator("#estimate")).to_have_value("1250")
                    expect(page.locator("#purchase button[type=submit]")).to_be_enabled()
                    self.assertEqual(1,len(posts),"Applying reviewed values must not itself submit")
                    self.assertEqual(4,self.stored_request(record["id"])["version"])
                    page.get_by_role("button",name="Gửi đề xuất",exact=True).click()
                    expect(page.locator("#saved-panel")).to_be_visible()
                    expect(page.locator("#saved-message")).to_contain_text("Đã lưu")
                    expect(page.locator("#refresh-saved")).to_be_enabled()
                    self.assertTrue(fault["saved_injected"],"Exercise a read failure after the successful HTTP 200")
                    self.assert_unavailable(page.locator("#purchase button[type=submit]"))
                    self.assertEqual(2,len(posts))
                    before_refresh=self.stored_request(record["id"])
                    self.assertEqual((5,3,5,5),(before_refresh["version"],before_refresh["revision"],
                                               before_refresh["events"],before_refresh["commands"]))
                    page.locator("#refresh-saved").click()
                    expect(page.locator("#detail")).to_contain_text(draft_title)
                    expect(page.locator("#detail")).to_contain_text("Phiên bản 3")
                    self.assertEqual(2,len(posts),"Recovering an acknowledged resubmission must issue only GETs")
                    self.assertEqual(4,posts[1]["version"])
                    self.assertNotEqual(posts[0]["key"],posts[1]["key"])
                    self.assertEqual((draft_title,draft_reason,1250),
                                     (posts[1]["title"],posts[1]["justification"],posts[1]["estimate"]))
                    saved=self.stored_request(record["id"])
                    self.assertEqual(before_refresh,saved,"Read recovery must not create a revision, event or command")
                    self.assertEqual(("submitted",5,3,5,5),
                                     (saved["state"],saved["version"],saved["revision"],saved["events"],saved["commands"]))
                    self.assertEqual((draft_title,draft_reason,1250),
                                     (saved["title"],saved["justification"],saved["estimate_vnd"]))

    def test_decision_conflict_requires_review_and_never_reopens_terminal_state(self):
        with self.chromium() as browser:
            for state in ("approved","submitted"):
                with self.subTest(latest_state=state), browser.new_context(viewport=VIEWPORTS[0]) as context:
                    record=self.fixture_request()
                    page=context.new_page()
                    self.browser_login(page,self.manager)
                    self.open_record(page,record)
                    reason="Ý kiến người dùng chưa được ghi"
                    page.locator("#reason").fill(reason)
                    if state=="approved":
                        current=self.domain(self.manager,action="approve",request=record["id"],version=1,
                                            reason="Quyết định đã ghi từ phiên khác")
                    else:
                        self.domain(self.manager,action="return",request=record["id"],version=1,reason="Bổ sung bản mới")
                        current=self.domain(self.author,action="resubmit",request=record["id"],version=2,
                                            title="Bản mới cần đọc lại",justification="Nội dung đã đổi",estimate=2500)
                    posts=self.watch_posts(page)
                    page.get_by_role("button",name="Duyệt nội bộ",exact=True).click()
                    expect(page.locator("#conflict-panel")).to_be_visible()
                    expect(page.locator("#refresh-conflict")).to_be_enabled()
                    expect(page.locator("#conflict-draft")).to_contain_text(reason)
                    self.assert_unavailable(page.locator("#decision button[value=approve]"))
                    page.locator("#refresh-conflict").click()
                    expect(page.locator("#refresh-conflict")).to_be_enabled()
                    self.assertEqual(1,len(posts))
                    self.assertEqual((1,"approve",reason),(posts[0]["version"],posts[0]["action"],posts[0]["reason"]))
                    saved=self.stored_request(record["id"])
                    self.assertEqual((state,current["version"],current["version"]),
                                     (saved["state"],saved["version"],saved["events"]))
                    if state=="approved":
                        expect(page.locator("#detail")).to_contain_text("Đã duyệt nội bộ")
                        self.assert_unavailable(page.locator("#apply-conflict"))
                        page.locator("#discard-conflict").click()
                        self.assertEqual(1,len(posts),"Discarding a draft must not execute a decision")
                    else:
                        expect(page.locator("#detail")).to_contain_text("Bản mới cần đọc lại")
                        expect(page.locator("#apply-conflict")).to_be_enabled()
                        page.locator("#apply-conflict").click()
                        expect(page.locator("#reason")).to_have_value(reason)
                        expect(page.locator("#decision button[value=approve]")).to_be_enabled()
                        self.assertEqual(1,len(posts),"Reviewing a newer revision must not itself approve it")
                        self.assertEqual("submitted",self.stored_request(record["id"])["state"])
                        page.get_by_role("button",name="Duyệt nội bộ",exact=True).click()
                        expect(page.locator("#detail")).to_contain_text("Đã duyệt nội bộ")
                        self.assertEqual(2,len(posts))
                        self.assertEqual((3,"approve",reason),(posts[1]["version"],posts[1]["action"],posts[1]["reason"]))
                        self.assertNotEqual(posts[0]["key"],posts[1]["key"])
                        saved=self.stored_request(record["id"])
                        self.assertEqual(("approved",4,4),(saved["state"],saved["version"],saved["events"]))

    def test_create_and_same_version_conflicts_do_not_automatically_rekey(self):
        with self.chromium() as browser:
            for kind in ("create","same-version"):
                with self.subTest(kind=kind), browser.new_context(viewport=VIEWPORTS[0]) as context:
                    collision=uuid4()
                    record=self.fixture_request(returned=kind=="same-version",key=collision)
                    # Force a real idempotency collision, rather than fabricating an HTTP 409.
                    context.add_init_script("Object.defineProperty(crypto,'randomUUID',{value:()=>"+
                                            json.dumps(str(collision))+"});")
                    page=context.new_page()
                    self.browser_login(page,self.author)
                    if kind=="same-version":
                        self.open_record(page,record)
                    title="Giữ bản xung đột "+kind
                    self.fill_purchase(page,title)
                    posts=self.watch_posts(page)
                    page.get_by_role("button",name="Gửi đề xuất",exact=True).click()
                    expect(page.locator("#conflict-panel")).to_be_visible()
                    expect(page.locator("#discard-conflict")).to_be_enabled()
                    expect(page.locator("#conflict-draft")).to_contain_text(title)
                    self.assert_unavailable(page.locator("#apply-conflict"))
                    self.assert_unavailable(page.locator("#purchase button[type=submit]"))
                    self.assertEqual(1,len(posts))
                    self.assertEqual(str(collision),posts[0]["key"])
                    if kind=="same-version":
                        page.locator("#refresh-conflict").click()
                        expect(page.locator("#refresh-conflict")).to_be_enabled()
                        self.assert_unavailable(page.locator("#apply-conflict"))
                    self.assertEqual(1,len(posts))
                    saved=self.stored_request(record["id"])
                    self.assertEqual(record["version"],saved["version"])
                    self.assertEqual(0,self.db.execute(
                        "SELECT count(*) AS n FROM material_revisions WHERE title=%s",(title,)).fetchone()["n"])

    def test_recovery_access_changes_and_401_clear_account_state(self):
        with self.chromium() as browser:
            for phase in ("acknowledged","conflict"):
                with self.subTest(phase=phase), browser.new_context(viewport=VIEWPORTS[0]) as context:
                    # The previous subcase deliberately revoked this membership.
                    self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'member')
                        ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='member'""",
                                    (self.author["workspace"],self.author["project"],self.author["account"]))
                    record=self.fixture_request(returned=True) if phase=="conflict" else None
                    page=context.new_page()
                    self.browser_login(page,self.author)
                    if record:
                        self.open_record(page,record)
                    title="Bản riêng cần xóa "+phase
                    self.fill_purchase(page,title)
                    if record:
                        self.later_returned_revision(record)
                    posts=self.watch_posts(page)
                    responses=[]

                    def revoke_after_outcome(route):
                        if route.request.method=="POST":
                            response=route.fetch()
                            self.assertEqual(409 if phase=="conflict" else 201,response.status)
                            responses.append(response.json())
                            self.db.execute("DELETE FROM project_members WHERE account_id=%s",(self.author["account"],))
                            route.fulfill(response=response)
                            return
                        route.continue_()

                    page.route(self.primary+self.path+"**",revoke_after_outcome)
                    page.get_by_role("button",name="Gửi đề xuất",exact=True).click()
                    refresh="#refresh-saved" if phase=="acknowledged" else "#reload"
                    if phase=="acknowledged":
                        expect(page.locator("#saved-panel")).to_be_visible()
                    else:
                        # A known access loss clears private draft/detail content;
                        # only an authorized project reload may reopen a form.
                        expect(page.locator("#conflict-panel")).to_be_hidden()
                        expect(page.locator("#conflict-draft")).to_be_empty()
                    expect(page.locator(refresh)).to_be_enabled()
                    self.assert_unavailable(page.locator("#purchase button[type=submit]"))
                    self.assert_unavailable(page.locator("#apply-conflict"))
                    self.assert_unavailable(page.locator("#new"))
                    expect(page.locator("#detail")).to_be_empty()
                    self.assertEqual(1,len(posts))
                    if phase=="acknowledged":
                        expect(page.locator("#saved-message")).to_contain_text("Đã lưu")
                        self.assertEqual(1,self.stored_request(responses[0]["id"])["events"])
                    page.locator(refresh).click()
                    expect(page.locator(refresh)).to_be_enabled()
                    self.assertEqual(1,len(posts),"An authorization failure must not become a new POST")
                    self.db.execute("DELETE FROM sandbox_sessions WHERE account_id=%s",(self.author["account"],))
                    page.locator(refresh).click()
                    expect(page.locator("#login-panel")).to_be_visible()
                    expect(page.locator("#workspace")).to_be_hidden()
                    for private_panel in ("#saved-panel","#conflict-panel","#retry-panel"):
                        expect(page.locator(private_panel)).to_be_hidden()
                    for field in ("#title","#justification","#estimate","#reason"):
                        expect(page.locator(field)).to_have_value("")
                    expect(page.locator("#conflict-draft")).to_be_empty()
                    page.locator("#login-name").fill(self.outsider["login"])
                    page.locator("#login-password").fill(self.outsider["password"])
                    page.get_by_role("button",name="Đăng nhập",exact=True).click()
                    expect(page.locator("#workspace")).to_be_visible()
                    expect(page.locator("#reload")).to_be_enabled()
                    expect(page.locator("#title")).to_have_value("")
                    expect(page.locator("body")).not_to_contain_text(title)

    def test_project_personal_queue_and_older_history(self):
        record = self.fixture_request(returned=True)
        for _ in range(10):
            record.update(self.later_returned_revision(record))
        path = self.path + "/" + str(record["id"])
        author = self.user(self.author)
        first = self.http(author,"GET",path)[1]
        self.assertEqual(list(range(22,2,-1)), [e["version"] for e in first["history"]])
        older = path + "?before=" + first["history_after"]
        self.assertEqual([2,1], [e["version"] for e in self.http(author,"GET",older)[1]["history"]])
        manager = self.user(self.manager)
        self.assertEqual(400, self.http(manager,"GET",older)[0])
        self.assertEqual([], self.http(manager,"GET",self.path+"?view=mine")[1]["items"])
        # A manager may also author requests. Their own submission never becomes a review task.
        self.assertEqual(201, self.http(manager,"POST",self.path,self.purchase())[0])
        with self.chromium() as browser:
            page = browser.new_page(viewport=VIEWPORTS[1])
            self.browser_login(page,self.author)
            page.locator("#record-view").select_option("mine")
            page.locator("#records button").click()
            page.locator("#detail summary").click()
            page.get_by_role("button",name="Xem lịch sử trước đó").click()
            expect(page.locator("#detail article")).to_have_count(22)
            page.locator("#purchase button").click()
            expect(page.locator("#detail")).to_contain_text("Chờ duyệt")
            expect(page.locator("#records button")).to_have_count(0)
        manager_items = self.http(manager,"GET",self.path+"?view=mine")[1]["items"]
        self.assertEqual([str(record["id"])], [item["id"] for item in manager_items])
        author = self.user(self.author)
        self.db.execute("DELETE FROM project_members WHERE account_id=%s",(self.author["account"],))
        self.assertEqual(404,self.http(author,"GET",older)[0])
        self.assertEqual(404,self.http(author,"GET",self.path+"?view=mine")[0])

    def test_assign_update_and_reopen_task_in_browser(self):
        with self.chromium() as browser:
            for viewport in VIEWPORTS:
                manager=browser.new_page(viewport=viewport)
                worker=browser.new_page(viewport=viewport)
                title="Kiểm tra "+uuid4().hex[:8]
                self.browser_login(manager,self.manager)
                manager.get_by_role("link",name="Công việc dự án").click()
                manager.get_by_label("Tên công việc").fill(title)
                manager.get_by_label("Người nhận").select_option(str(self.author["account"]))
                manager.get_by_label("Phạm vi").fill("Tầng 2")
                manager.get_by_label("Tiêu chí hoàn thành").fill("Có biên bản")
                manager.get_by_label("Hạn hoàn thành").fill("2026-12-02")
                manager.get_by_role("button",name="Giao công việc").click()
                expect(manager.locator("#summary")).to_contain_text("Chưa bắt đầu")
                self.browser_login(worker,self.author)
                worker.get_by_role("link",name="Công việc dự án").click()
                worker.get_by_role("button",name=title,exact=False).click()
                worker.get_by_label("Trạng thái mới").select_option("done")
                worker.get_by_role("button",name="Cập nhật trạng thái").click()
                expect(worker.locator("#summary")).to_contain_text("Hoàn tất")
                expect(worker.locator("#update")).to_be_hidden()
                manager.reload()
                manager.get_by_role("button",name=title,exact=False).click()
                expect(manager.locator("#events li")).to_have_count(2)
                expect(manager.locator("#events")).to_contain_text("Hiện trường A")
                manager.get_by_label("Trạng thái mới").select_option("doing")
                manager.get_by_role("button",name="Cập nhật trạng thái").click()
                expect(manager.locator("#events li")).to_have_count(3)
                manager.close()
                worker.close()

    def test_task_access_replay_and_competing_status_changes(self):
        from concurrent.futures import ThreadPoolExecutor
        manager,author,outside=map(self.user,(self.manager,self.author,self.outsider))
        path=self.path.replace("/materials","/tasks")
        assign=dict(key=str(uuid4()),assignee=str(self.author["account"]),title="Test",
                    scope="Zone A",acceptance="Report",due="2026-12-02")
        self.assertEqual(403,self.http(author,"POST",path,assign)[0])
        self.assertEqual(404,self.http(manager,"POST",path,{**assign,"assignee":str(self.outsider["account"])})[0])
        first=self.http(manager,"POST",path,assign)
        self.assertEqual(200,first[0])
        self.assertEqual(first,self.http(manager,"POST",path,assign,base=self.replica))
        task=first[1]["id"]
        self.assertEqual(404,self.http(outside,"GET",path+"/"+task)[0])
        # Join as a teammate of the assignee; reading a team task does not confer write authority.
        self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                        (self.author["workspace"],self.author["project"],self.outsider["account"]))
        code,visible = self.http(outside,"GET",path+"/"+task)
        self.assertEqual(200,code)
        self.assertFalse(visible["can_update"])
        self.assertIn(task,[r["id"] for r in self.http(outside,"GET",path)[1]["items"]])
        self.assertNotEqual(200,self.http(outside,"POST",path,
            dict(key=str(uuid4()),task=task,version=1,status="doing"))[0])
        self.assertEqual(409,self.http(manager,"POST",path,{**assign,"title":"Changed"})[0])
        changes=[dict(key=str(uuid4()),task=task,version=1,status=status) for status in ("done","doing")]
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs=[pool.submit(self.http,author,"POST",path,row,base=base)
                  for row,base in zip(changes,(self.primary,self.replica))]
            results=[run.result(timeout=8) for run in runs]
        self.assertEqual([200,409],sorted(result[0] for result in results))
        winner=next(i for i,result in enumerate(results) if result[0]==200)
        self.assertEqual(results[winner],self.http(author,"POST",path,changes[winner]))
        self.assertEqual(2,len(self.http(manager,"GET",path+"/"+task)[1]["history"]))
        self.db.execute("DELETE FROM project_members WHERE account_id=%s",(self.author["account"],))
        self.assertEqual(404,self.http(author,"POST",path,changes[winner])[0])

    def test_current_auth_scope_and_signed_cursor_on_second_listener(self):
        author,manager,outsider=map(self.user,(self.author,self.manager,self.outsider))
        anonymous=build_opener()
        self.assertEqual(401,self.http(anonymous,"GET",self.path)[0])
        self.assertEqual(403,self.http(author,"POST",self.path,self.purchase(),origin="http://127.0.0.1:9999")[0])
        self.assertEqual(404,self.http(outsider,"GET",self.path)[0])
        code,first=self.http(author,"POST",self.path,self.purchase("Mẫu một"))
        self.assertEqual(201,code)
        self.assertEqual(201,self.http(author,"POST",self.path,self.purchase("Mẫu hai"))[0])
        self.assertEqual(200,self.http(manager,"GET",self.path+"/"+first["id"],base=self.replica)[0])
        self.assertEqual(404,self.http(outsider,"GET",self.path+"/"+first["id"])[0])
        page=self.http(manager,"GET",self.path+"?limit=1")[1]
        cursor=self.path+"?limit=1&after="+page["after"]
        code,next_page=self.http(manager,"GET",cursor,base=self.replica)
        self.assertEqual(200,code)
        self.assertNotEqual(page["items"][0]["id"],next_page["items"][0]["id"])
        self.assertEqual(400,self.http(author,"GET",cursor)[0])
        self.assertEqual(400,self.http(manager,"GET",cursor.replace("limit=1","limit=2"))[0])
        self.db.execute("DELETE FROM project_members WHERE account_id=%s",(self.manager["account"],))
        self.assertEqual(404,self.http(manager,"GET",cursor,base=self.replica)[0])
        self.assertEqual(200,self.http(author,"DELETE","/api/session",base=self.replica)[0])
        self.assertEqual(401,self.http(author,"GET","/api/session")[0])

    def test_session_rotates_and_expiry_is_shared(self):
        older=self.user(self.author)
        newer=self.user(self.author)
        self.assertEqual(401,self.http(older,"GET","/api/session",base=self.replica)[0])
        self.assertEqual(200,self.http(newer,"GET","/api/session",base=self.replica)[0])
        self.db.execute("UPDATE sandbox_sessions SET expires_at=now() WHERE account_id=%s",(self.author["account"],))
        self.assertEqual(401,self.http(newer,"GET",self.path,base=self.replica)[0])

    def test_populated_001_upgrade_preserves_request(self):
        from tempfile import TemporaryDirectory
        from shutil import copy
        fixture=PostgresFixture(self)
        with TemporaryDirectory() as directory:
            copy(MIGRATIONS/"001_material_requests.sql",directory)
            fixture.migrate(Path(directory))
        _,_,historical=historical_material(fixture.owner)
        before=historical_snapshot(fixture.owner)
        fixture.migrate()
        fixture.configure()
        runtime=fixture.runtime()
        for scope,payload,receipt in historical:
            self.assertEqual(receipt,command(runtime,scope,**payload))
        self.assertEqual(before,historical_snapshot(fixture.owner))
        self.assertEqual("Dự án",runtime.execute("SELECT name FROM projects").fetchone()["name"])

    def test_browser_desktop_and_mobile_complete_flow(self):
        with sync_playwright() as playwright:
            browser=playwright.chromium.launch()
            try:
                for viewport in ({"width":1440,"height":900},{"width":390,"height":844}):
                    with self.subTest(viewport=viewport):
                        self.browser_flow(browser,viewport)
            finally:
                browser.close()

    def browser_flow(self,browser,viewport):
        with browser.new_context(viewport=viewport) as authored, browser.new_context(viewport=viewport) as reviewing:
            page=authored.new_page()
            review=reviewing.new_page()

            def login(tab,address,user):
                tab.goto(address)
                tab.locator("#login-name").fill(user["login"])
                tab.locator("#login-password").fill(user["password"])
                tab.get_by_role("button",name="Đăng nhập").click()
                expect(tab.get_by_role("heading",name="Hồ sơ",exact=True)).to_be_visible()
                expect(tab.locator("#project")).not_to_have_value("")

            login(page,self.primary,self.author)
            login(review,self.replica,self.manager)
            suffix=str(viewport["width"])
            title="Đề nghị mua ống "+suffix
            expect(page.get_by_role("heading", name="Lập đề xuất mới")).to_be_visible()
            page.locator("#title").fill(title)
            page.locator("#justification").fill("Dùng cho khu A")
            page.locator("#estimate").fill("1000")

            # First POST commits but its response is unavailable to the browser.
            sent=[]
            def lose_response(route):
                if route.request.method!="POST" or sent:
                    route.continue_()
                    return
                response=route.fetch()
                sent.append(response.status)
                route.abort()
            page.route(self.primary+self.path,lose_response)
            page.get_by_role("button",name="Gửi đề xuất").click()
            retry = page.get_by_role("button",name="Thử lại lần gửi")
            expect(retry).to_be_visible()
            expect(retry).to_be_enabled()
            self.assertEqual([201],sent)
            page.get_by_role("button",name="Thử lại lần gửi").click()
            expect(page.locator("#records").get_by_role("button",name=title,exact=False)).to_have_count(1)
            review.get_by_role("button",name="Tải lại",exact=True).click()
            review.locator("#records").get_by_role("button",name=title).click()
            review.locator("#reason").fill("Bổ sung căn cứ")
            review.get_by_role("button",name="Trả lại",exact=True).click()
            expect(review.locator("#detail")).to_contain_text("Đã trả lại")
            page.get_by_role("button",name="Tải lại",exact=True).click()
            expect(page.get_by_role("heading",name="Sửa và nộp lại")).to_be_visible()
            page.locator("#estimate").fill("1250")
            page.get_by_role("button",name="Gửi đề xuất").click()
            expect(page.locator("#detail")).to_contain_text("Phiên bản 2")
            review.get_by_role("button",name="Tải lại",exact=True).click()
            review.locator("#reason").fill("Đã đối chiếu")
            review.get_by_role("button",name="Duyệt nội bộ",exact=True).click()
            expect(review.locator("#detail")).to_contain_text("Đã duyệt nội bộ")
            review.get_by_text("Lịch sử xử lý",exact=True).click()
            expect(review.locator("#detail")).to_contain_text("Bổ sung căn cứ")
            expect(review.locator("#detail article")).to_have_count(4)
            self.assertTrue(review.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            self.db.execute("DELETE FROM sandbox_sessions WHERE account_id=%s",(self.author["account"],))
            page.get_by_role("button",name="Tải lại",exact=True).click()
            expect(page.get_by_role("button",name="Đăng nhập")).to_be_visible()
            expect(page.locator("#workspace")).to_be_hidden()


if __name__=="__main__":
    unittest.main()
