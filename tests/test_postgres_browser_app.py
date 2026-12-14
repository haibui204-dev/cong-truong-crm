"""HTTP/browser integration across two independent WSGI listeners and one PostgreSQL."""
from contextlib import ExitStack, contextmanager
from http.client import HTTPConnection
from http.cookiejar import CookieJar
import json
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from threading import Event, Thread
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from waitress import create_server

from foundation.browser_app import App, password_verifier
from foundation.material_requests import Scope, command
from foundation.migrate import MIGRATIONS
from foundation.seed_browser import seed
from postgres_fixture import PostgresFixture, historical_material, historical_snapshot

VIEWPORTS = ({"width":1440,"height":900},{"width":390,"height":844})


class _FixtureListener:
    """One Waitress instance with a private socket map and bounded teardown."""

    def __init__(self, app):
        self.sockets = {}
        self.server = create_server(app, host="127.0.0.1", port=0, threads=4,
                                    map=self.sockets)
        app.host = f"127.0.0.1:{self.server.effective_port}"
        app.origin = "http://" + app.host
        self.failure = None
        self.closed = False
        self.worker = Thread(target=self._run, daemon=True)

    def _run(self):
        try:
            self.server.run()
        except BaseException as error:
            # Unittest otherwise only prints a background traceback and can pass.
            self.failure = error

    def stop(self):
        if self.closed:
            return
        self.server.task_dispatcher.shutdown()
        if self.worker.is_alive():
            # Waitress executes the callback on the polling thread. Empty only
            # this listener's map to end its loop, without invalidating any fd
            # that select() may still be using. Keep-alive sockets are still
            # owned by active_channels and are closed after the thread exits.
            self.server.trigger.pull_trigger(self.sockets.clear)
        self.worker.join(3)
        if self.worker.is_alive():
            raise AssertionError("Waitress listener did not stop")
        try:
            for channel in tuple(self.server.active_channels.values()):
                channel.handle_close()
        finally:
            self.server.close()
            self.closed = True
        if self.failure is not None:
            raise self.failure
        if self.server.task_dispatcher.threads:
            raise AssertionError("Waitress task threads did not stop")


class FixtureListenerTests(unittest.TestCase):
    def listener(self):
        def respond(environ, start_response):
            start_response("200 OK", [("Content-Length", "2")])
            return [b"ok"]

        listener = _FixtureListener(respond)
        self.addCleanup(listener.stop)
        return listener

    def assert_stopped(self, listener):
        listener.stop()
        listener.stop()
        self.assertFalse(listener.worker.is_alive())
        self.assertFalse(listener.server.task_dispatcher.threads)
        self.assertFalse(listener.server.active_channels)
        self.assertFalse(listener.sockets)
        self.assertIsNone(listener.server.socket)

    def test_idle_listener_stops_independently(self):
        first, second = self.listener(), self.listener()
        first.worker.start()
        second.worker.start()
        self.assert_stopped(first)
        self.assertTrue(second.worker.is_alive())
        self.assert_stopped(second)

    def test_stop_during_poll_keeps_descriptors_valid(self):
        # Park Waitress while it assembles the descriptor list. A close
        # from the caller here would leave select() with invalid fds.
        listener = self.listener()
        polling, resume = Event(), Event()
        readable = listener.server.readable
        wake = listener.server.trigger.pull_trigger

        def before_select():
            result = readable()
            polling.set()
            if not resume.wait(5):
                raise AssertionError("Waitress was not woken during stop")
            return result

        def release(thunk=None):
            wake(thunk)
            resume.set()

        listener.server.readable = before_select
        listener.server.trigger.pull_trigger = release
        listener.worker.start()
        self.assertTrue(polling.wait(5))
        self.assert_stopped(listener)

    def test_keep_alive_connection_does_not_outlive_listener(self):
        listener = self.listener()
        listener.worker.start()
        client = HTTPConnection("127.0.0.1", int(listener.server.effective_port), timeout=5)
        self.addCleanup(client.close)
        client.connect()
        connection = client.sock
        for _ in range(2):
            client.request("GET", "/")
            with client.getresponse() as response:
                self.assertEqual(200, response.status)
                self.assertEqual(b"ok", response.read())
                self.assertIs(connection, client.sock)
        self.assert_stopped(listener)
        self.assertEqual(b"", connection.recv(1))

    def test_listener_error_fails_cleanup(self):
        def fail():
            raise RuntimeError("fixture listener failed")

        listener = self.listener()
        listener.server.run = fail
        listener.worker.start()
        with self.assertRaisesRegex(RuntimeError, "fixture listener failed"):
            listener.stop()
        self.assert_stopped(listener)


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
        listener = _FixtureListener(app)
        listener.worker.start()
        self.stack.callback(listener.stop)
        return app.origin

    def http(self, client, method, path, data=None, *, base=None, origin=None, headers=None):
        base=base or self.primary
        content=json.dumps(data).encode() if data is not None else None
        headers={"Origin":base if origin is None else origin, **(headers or {})}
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

    def independent_manager(self, login="manager-b"):
        """One extra project-manager account for this test, created once per login.

        Returns (client, account_id). OD-2/OD-3 fixtures use it as the
        independent decider (and, with distinct logins, as distinct
        creator/amender/submitter actors) instead of one manager doing
        every step. Each test runs on a fresh schema, so logins are
        unique within the test by construction.
        """
        cache=getattr(self,"_independent_managers",None)
        if cache is None:
            cache=self._independent_managers={}
        if login not in cache:
            account_id=uuid4()
            password=token_urlsafe(18)
            salt=token_bytes(16)
            self.db.execute("INSERT INTO accounts VALUES (%s)",(account_id,))
            self.db.execute(
                "INSERT INTO project_members VALUES (%s,%s,%s,'manager')",
                (self.author["workspace"],self.author["project"],account_id))
            self.db.execute(
                "INSERT INTO sandbox_credentials"
                " (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)",
                (account_id,login,"Quản lý độc lập",salt,password_verifier(password,salt)))
            cache[login]=(self.user({"login":login,"password":password}),account_id)
        return cache[login]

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
                worker.get_by_role("button",name="Việc của tôi").click()
                expect(worker.locator("#mine")).to_have_attribute("aria-pressed","true")
                worker.get_by_role("button",name=title,exact=False).click()
                worker.get_by_label("Trạng thái mới").select_option("done")
                worker.get_by_role("button",name="Cập nhật trạng thái").click()
                expect(worker.locator("#summary")).to_contain_text("Hoàn tất")
                expect(worker.locator("#update")).to_be_hidden()
                expect(worker.locator("#list")).not_to_contain_text(title)
                worker.locator("#mine").click()
                expect(worker.locator("#list")).to_contain_text(title)
                manager.reload()
                manager.get_by_role("button",name=title,exact=False).click()
                expect(manager.locator("#events li")).to_have_count(2)
                expect(manager.locator("#events")).to_contain_text("Hiện trường A")
                manager.get_by_label("Trạng thái mới").select_option("doing")
                manager.get_by_role("button",name="Cập nhật trạng thái").click()
                expect(manager.locator("#events li")).to_have_count(3)
                manager.close()
                worker.close()

    def test_personal_tasks_are_open_assignments_not_management_rights(self):
        manager, worker, outsider = map(self.user, (self.manager, self.author, self.outsider))
        path = self.path.replace("/materials", "/tasks")
        mine = path + "?view=mine"

        def post(client, **fields):
            code, data = self.http(client, "POST", path, dict(key=str(uuid4()), **fields))
            self.assertEqual(200, code)
            return data

        def listed(client):
            code, page = self.http(client, "GET", mine)
            self.assertEqual(200, code)
            return {row["id"]: row["status"] for row in page["items"]}

        common = dict(title="Kiểm tra", scope="A", acceptance="Biên bản", due="2026-12-02")
        own = post(manager, assignee=str(self.manager["account"]), **common)["id"]
        task = post(manager, assignee=str(self.author["account"]), **common)["id"]
        self.assertEqual({own: "todo"}, listed(manager))
        self.assertEqual(404, self.http(outsider, "GET", mine)[0])
        self.assertEqual(403, self.http(worker, "GET", mine,
                         headers={"X-CRM-Account": str(self.manager["account"])})[0])
        for version, state in enumerate(("todo", "doing", "blocked", "done"), 1):
            if version > 1:
                post(worker, task=task, version=version-1, status=state)
            self.assertEqual({} if state == "done" else {task: state}, listed(worker))
        self.assertEqual([4, 3, 2, 1], [e["version"] for e in
                         self.http(worker, "GET", path + "/" + task)[1]["history"]])
        self.assertEqual({task, own}, {r["id"] for r in self.http(worker, "GET", path)[1]["items"]})
        reopen = dict(task=task, version=4, status="doing")
        self.assertEqual(403, self.http(worker, "POST", path, dict(key=str(uuid4()), **reopen))[0])
        post(manager, **reopen)
        self.assertEqual({task: "doing"}, listed(worker))
        self.assertEqual({own: "todo"}, listed(manager))
        for suffix in ("?view=all", "?view=", "?view=mine&view=mine", "?view=mine&after=",
                       "?view=mine&assignee=x", "/members?view=mine", f"/{task}?view=mine"):
            self.assertEqual(400, self.http(manager, "GET", path + suffix)[0], suffix)
        self.assertEqual(405, self.http(manager, "POST", mine, dict(key=str(uuid4()), **reopen))[0])
        self.assertEqual(6, self.db.execute("SELECT count(*) AS n FROM task_events").fetchone()["n"])

    def test_personal_task_pages_filter_before_limit_and_bind_scope(self):
        manager, worker = map(self.user, (self.manager, self.author))
        path = self.path.replace("/materials", "/tasks")
        mine = path + "?view=mine"
        account = str(self.author["account"])

        def assign(route, actor):
            body = dict(key=str(uuid4()), assignee=actor, title="Việc", scope="A",
                        acceptance="Biên bản", due="2026-12-02")
            code, row = self.http(manager, "POST", route, body)
            self.assertEqual(200, code)
            return row["id"]

        # The earliest personal id is done: limiting before filtering will lose a row.
        closed, *expected = sorted(assign(path, account) for _ in range(52))
        self.assertEqual(200, self.http(worker, "POST", path,
                         dict(key=str(uuid4()), task=closed, version=1, status="done"))[0])
        unrelated = assign(path, str(self.manager["account"]))
        other_paths = []
        for ws, project in ((self.author["workspace"], uuid4()),
                            (self.outsider["workspace"], self.author["project"])):
            self.db.execute("INSERT INTO projects VALUES (%s,%s)", (ws, project))
            for actor, role in ((account, "member"), (self.manager["account"], "manager")):
                self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,%s)", (ws, project, actor, role))
            other = f"/api/workspaces/{ws}/projects/{project}/tasks"
            assign(other, account)
            other_paths.append(other)

        code, first = self.http(worker, "GET", mine)
        self.assertEqual(200, code)
        self.assertEqual(("mine", account, 50), (first["view"], first["account_id"], len(first["items"])))
        cursor = first["after"]
        self.assertTrue(cursor)
        more = mine + "&after=" + cursor
        code, second = self.http(worker, "GET", more, base=self.replica)
        self.assertEqual((200, 1, None), (code, len(second["items"]), second["after"]))
        self.assertEqual(expected, [r["id"] for r in first["items"] + second["items"]])
        self.assertEqual(second, self.http(worker, "GET", path + "?after=" + cursor + "&view=mine")[1])
        all_page = self.http(worker, "GET", path)[1]
        self.assertEqual({"role", "project_name", "items", "after"}, set(all_page))
        all_more = self.http(worker, "GET", path + "?after=" + all_page["after"])[1]
        self.assertEqual(sorted(expected + [unrelated, closed]),
                         [r["id"] for r in all_page["items"] + all_more["items"]])
        self.assertEqual(400, self.http(manager, "GET", more)[0])
        self.assertEqual(400, self.http(worker, "GET", mine + "&after=" + all_page["after"])[0])
        self.assertEqual(400, self.http(worker, "GET", path + "?after=" + cursor)[0])
        for other in other_paths:
            self.assertEqual(400, self.http(worker, "GET", other + "?view=mine&after=" + cursor)[0])
        fresh = self.user(self.author)
        self.assertEqual(401, self.http(worker, "GET", more)[0])
        self.assertEqual(400, self.http(fresh, "GET", more)[0])
        renewed = self.http(fresh, "GET", mine)[1]["after"]
        self.db.execute("DELETE FROM project_members WHERE account_id=%s", (account,))
        self.assertEqual(404, self.http(fresh, "GET", mine + "&after=" + renewed)[0])
        self.assertEqual(56, self.db.execute("SELECT count(*) AS n FROM task_events").fetchone()["n"])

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

    def test_task_reload_during_revocation_returns_404_and_clears(self):
        from time import monotonic, sleep
        manager = self.user(self.manager)
        manager_id, author_id = str(self.manager["account"]), str(self.author["account"])
        task_path = self.path.replace("/materials","/tasks")
        assign = dict(key=str(uuid4()),assignee=author_id,title="Tải lại khi thu hồi",
                      scope="Zone A",acceptance="Report",due="2026-12-02")
        status, _ = self.http(manager,"POST",task_path,assign,
                              headers={"X-CRM-Account": manager_id})
        self.assertEqual(200,status)
        # Open the task detail first so the same page holds rendered private
        # state, then reload from that page while the membership row is locked.
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[0]) as context:
            page = context.new_page()
            self.browser_login(page,self.author)
            href = page.locator("#open-tasks").get_attribute("href")
            self.assertIn("account=" + author_id,href)
            page.goto(self.primary + href)
            expect(page.locator("#workspace")).to_be_visible()
            page.get_by_role("button",name="Tải lại khi thu hồi",exact=False).click()
            expect(page.locator("#detail")).to_be_visible()
            expect(page.locator("#title")).to_contain_text("Tải lại khi thu hồi")
            # Hold the membership row lock so the same-page reload blocks inside
            # the FOR SHARE membership helper, then commit revocation on release.
            blocker = self.fixture.migration()
            blocker.execute("BEGIN")
            try:
                blocker.execute("""SELECT role FROM project_members
                    WHERE workspace_id=%s AND project_id=%s AND account_id=%s FOR UPDATE""",
                                (self.author["workspace"],self.author["project"],self.author["account"]))
                blocker_pid = blocker.info.backend_pid
                # Reload from the same detail page; observe the PostgreSQL
                # row-lock ordering (not a timing guess) before revoking.
                with page.expect_response(lambda response: response.url.startswith(self.primary + task_path)
                                           and response.request.method == "GET") as denied:
                    page.locator("#reload").click()
                    deadline = monotonic() + 5
                    while True:
                        waiting = self.db.execute(
                            "SELECT pid FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))",
                            (blocker_pid,)).fetchall()
                        if waiting:
                            break
                        if monotonic() > deadline:
                            self.fail("task reload did not block on the held membership lock")
                        sleep(0.01)
                    blocker.execute("""DELETE FROM project_members
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                    (self.author["workspace"],self.author["project"],self.author["account"]))
                    blocker.execute("COMMIT")
                self.assertEqual(404,denied.value.status,
                                 "concurrent revocation during task reload must read as 404, not 503/serialization")
                # Same page clears private state and drops the rendered detail.
                expect(page.locator("#workspace")).to_be_hidden()
                self.assertEqual("",(page.locator("#context").text_content() or "").strip())
                self.assertEqual("",(page.locator("#title").text_content() or "").strip())
                expect(page.locator("#detail")).to_be_hidden()
            finally:
                try:
                    blocker.execute("ROLLBACK")
                except Exception:
                    pass

    def test_task_reload_during_demotion_keeps_list_but_clears_assignment(self):
        from secrets import token_bytes as _token_bytes
        manager = self.user(self.manager)
        manager_id = str(self.manager["account"])
        task_path = self.path.replace("/materials", "/tasks")
        assign = dict(key=str(uuid4()), assignee=str(self.author["account"]), title="Giữ danh sách khi hạ quyền",
                      scope="Zone A", acceptance="Report", due="2026-12-02")
        status, _ = self.http(manager, "POST", task_path, assign,
                              headers={"X-CRM-Account": manager_id})
        self.assertEqual(200, status)
        # Populate the roster so assignment pagination is visible before demotion.
        for i in range(55):
            extra = uuid4()
            self.db.execute("INSERT INTO accounts VALUES (%s)", (extra,))
            self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                            (self.author["workspace"], self.author["project"], extra))
            self.db.execute("""INSERT INTO sandbox_credentials
                (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
                            (extra, f"extra-{i:04d}-{uuid4().hex[:6]}",
                             f"Extra {i}", _token_bytes(16), _token_bytes(32)))
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[0]) as context:
            page = context.new_page()
            self.browser_login(page, self.manager)
            href = page.locator("#open-tasks").get_attribute("href")
            self.assertIn("account=" + manager_id, href)
            page.goto(self.primary + href)
            expect(page.locator("#workspace")).to_be_visible()
            expect(page.locator("#list").get_by_role("button", name="Giữ danh sách khi hạ quyền")).to_have_count(1)
            expect(page.locator("#assign")).to_be_visible()
            expect(page.locator("#more-members")).to_be_visible()
            self.assertGreater(
                page.locator("#assign select[name=assignee] option").count(), 1,
                "populated roster must offer assignees before demotion")
            page.locator("#assign input[name=title]").fill("Bản nháp hạ quyền")
            # Demote the same manager to member, then reload the same page.
            self.db.execute("""UPDATE project_members SET role='member'
                WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                            (self.manager["workspace"], self.manager["project"], self.manager["account"]))
            with page.expect_response(lambda response: response.url.startswith(self.primary + task_path)
                                       and response.request.method == "GET") as listed:
                page.locator("#reload").click()
            self.assertEqual(200, listed.value.status)
            # List stays visible for a remaining member while assignment controls clear.
            expect(page.locator("#workspace")).to_be_visible()
            expect(page.locator("#list").get_by_role("button", name="Giữ danh sách khi hạ quyền")).to_have_count(1)
            expect(page.locator("#assign")).to_be_hidden()
            self.assertEqual("", page.locator("#assign input[name=title]").input_value())
            self.assertEqual(0, page.locator("#assign select[name=assignee] option").count(),
                             "demotion must clear the roster, not keep stale assignees")
            expect(page.locator("#more-members")).to_be_hidden()
            self.assertTrue(page.evaluate("document.getElementById('more-members').hidden"),
                            "demotion must clear roster pagination, not only hide the form")
            # browser_login rotated the manager session (002 unique account_id),
            # so re-auth a fresh client; the pre-login T-A would 401.
            manager = self.user(self.manager)
            # HTTP view matches the same-page state: tasks read as member, members forbidden.
            self.assertEqual(200, self.http(manager, "GET", task_path,
                                            headers={"X-CRM-Account": manager_id})[0])
            self.assertEqual("member", self.http(manager, "GET", task_path,
                                                 headers={"X-CRM-Account": manager_id})[1]["role"])
            self.assertEqual(403, self.http(manager, "GET", task_path + "/members",
                                            headers={"X-CRM-Account": manager_id})[0])

    def test_task_roster_demotion_between_list_and_members_keeps_list(self):
        from secrets import token_bytes as _token_bytes
        manager = self.user(self.manager)
        manager_id = str(self.manager["account"])
        task_path = self.path.replace("/materials", "/tasks")
        assign = dict(key=str(uuid4()), assignee=str(self.author["account"]), title="Hạ quyền giữa discovery và roster",
                      scope="Zone A", acceptance="Report", due="2026-12-02")
        status, _ = self.http(manager, "POST", task_path, assign,
                              headers={"X-CRM-Account": manager_id})
        self.assertEqual(200, status)
        for i in range(55):
            extra = uuid4()
            self.db.execute("INSERT INTO accounts VALUES (%s)", (extra,))
            self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                            (self.author["workspace"], self.author["project"], extra))
            self.db.execute("""INSERT INTO sandbox_credentials
                (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
                            (extra, f"extra-r-{i:04d}-{uuid4().hex[:6]}",
                             f"Extra R {i}", _token_bytes(16), _token_bytes(32)))
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[0]) as context:
            page = context.new_page()
            self.browser_login(page, self.manager)
            href = page.locator("#open-tasks").get_attribute("href")
            self.assertIn("account=" + manager_id, href)
            demoted = {"done": False}

            def demote_between_list_and_roster(route):
                if (route.request.method == "GET"
                        and "/tasks/members" in route.request.url
                        and not demoted["done"]):
                    demoted["done"] = True
                    self.db.execute("""UPDATE project_members SET role='member'
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                    (self.manager["workspace"], self.manager["project"], self.manager["account"]))
                route.continue_()

            page.route(self.primary + task_path + "/members**", demote_between_list_and_roster)
            page.goto(self.primary + href)
            expect(page.locator("#workspace")).to_be_visible()
            expect(page.locator("#list").get_by_role(
                "button", name="Hạ quyền giữa discovery và roster")).to_have_count(1)
            self.assertTrue(demoted["done"], "roster request must run after demotion")
            # A surviving member keeps the discovery list while roster clears.
            expect(page.locator("#workspace")).to_be_visible()
            expect(page.locator("#assign")).to_be_hidden()
            self.assertEqual("", page.locator("#assign input[name=title]").input_value())
            self.assertEqual(0, page.locator("#assign select[name=assignee] option").count(),
                             "demotion between list and roster must clear stale assignees, not the list")
            expect(page.locator("#more-members")).to_be_hidden()
            self.assertTrue(page.evaluate("document.getElementById('more-members').hidden"),
                            "demotion must clear roster pagination, not only hide the form")
            manager = self.user(self.manager)
            self.assertEqual(200, self.http(manager, "GET", task_path,
                                            headers={"X-CRM-Account": manager_id})[0])
            self.assertEqual(403, self.http(manager, "GET", task_path + "/members",
                                            headers={"X-CRM-Account": manager_id})[0])

    def test_task_roster_pagination_403_recheck_503_clears_roster(self):
        from secrets import token_bytes as _token_bytes
        manager = self.user(self.manager)
        manager_id = str(self.manager["account"])
        task_path = self.path.replace("/materials", "/tasks")
        assign = dict(key=str(uuid4()), assignee=str(self.author["account"]), title="Hạ quyền 403+503",
                      scope="Zone A", acceptance="Report", due="2026-12-02")
        status, _ = self.http(manager, "POST", task_path, assign,
                              headers={"X-CRM-Account": manager_id})
        self.assertEqual(200, status)
        for i in range(55):
            extra = uuid4()
            self.db.execute("INSERT INTO accounts VALUES (%s)", (extra,))
            self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                            (self.author["workspace"], self.author["project"], extra))
            self.db.execute("""INSERT INTO sandbox_credentials
                (account_id,login,display_name,salt,verifier) VALUES (%s,%s,%s,%s,%s)""",
                            (extra, f"extra-p-{i:04d}-{uuid4().hex[:6]}",
                             f"Extra P {i}", _token_bytes(16), _token_bytes(32)))
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[0]) as context:
            page = context.new_page()
            self.browser_login(page, self.manager)
            href = page.locator("#open-tasks").get_attribute("href")
            self.assertIn("account=" + manager_id, href)
            page.goto(self.primary + href)
            expect(page.locator("#workspace")).to_be_visible()
            expect(page.locator("#list").get_by_role("button", name="Hạ quyền 403+503")).to_have_count(1)
            expect(page.locator("#assign")).to_be_visible()
            expect(page.locator("#more-members")).to_be_visible()
            self.assertGreater(
                page.locator("#assign select[name=assignee] option").count(), 1,
                "populated roster must offer assignees before pagination fault")
            page.locator("#assign input[name=title]").fill("Bản nháp 403+503")
            # Demote so roster pagination naturally 403s; fail the bound list
            # recheck once with 503 to prove roster-only state clears even
            # when the recheck cannot confirm membership (run() only clears
            # on 401/403/404 and would otherwise re-enable stale state).
            self.db.execute("""UPDATE project_members SET role='member'
                WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                            (self.manager["workspace"], self.manager["project"], self.manager["account"]))
            fault = {"recheck_503": False}

            def fail_recheck_once(route):
                url = route.request.url
                if (route.request.method == "GET" and url.startswith(self.primary + task_path)
                        and "/members" not in url and not fault["recheck_503"]):
                    fault["recheck_503"] = True
                    route.fulfill(status=503, content_type="application/json",
                                  body=json.dumps({"message": "Lỗi tải giả lập"}))
                    return
                route.continue_()

            page.route(self.primary + task_path + "**", fail_recheck_once)
            with page.expect_response(lambda response: response.url == self.primary + task_path
                                       and response.request.method == "GET"
                                       and response.status == 503) as recheck:
                page.locator("#more-members").click()
            self.assertEqual(503, recheck.value.status)
            self.assertTrue(fault["recheck_503"], "roster 403 must trigger a bound list recheck")
            # Roster cleared immediately on 403, even though the recheck 503s.
            expect(page.locator("#assign")).to_be_hidden()
            self.assertEqual("", page.locator("#assign input[name=title]").input_value())
            self.assertEqual(0, page.locator("#assign select[name=assignee] option").count(),
                             "403 pagination with failed recheck must not keep stale assignees")
            expect(page.locator("#more-members")).to_be_hidden()
            self.assertTrue(page.evaluate("document.getElementById('more-members').hidden"),
                            "403 pagination must clear roster pagination, not only hide the form")
            # List retained: the 503 recheck proves nothing, so the surviving
            # member keeps the discovery list.
            expect(page.locator("#workspace")).to_be_visible()
            expect(page.locator("#list").get_by_role("button", name="Hạ quyền 403+503")).to_have_count(1)
            manager = self.user(self.manager)
            self.assertEqual(200, self.http(manager, "GET", task_path,
                                            headers={"X-CRM-Account": manager_id})[0])
            self.assertEqual("member", self.http(manager, "GET", task_path,
                                                 headers={"X-CRM-Account": manager_id})[1]["role"])
            self.assertEqual(403, self.http(manager, "GET", task_path + "/members",
                                            headers={"X-CRM-Account": manager_id})[0])
            # Revocation clears the retained list on the next bound read.
            self.db.execute("""DELETE FROM project_members
                WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                            (self.manager["workspace"], self.manager["project"], self.manager["account"]))
            page.locator("#reload").click()
            expect(page.locator("#workspace")).to_be_hidden()
            self.assertEqual("", (page.locator("#context").text_content() or "").strip())
            self.assertEqual(0, page.locator("#list").get_by_role("button").count())

    def test_lost_response_retry_rejected_after_account_switch(self):
        author,manager=map(self.user,(self.author,self.manager))
        author_id, manager_id = str(self.author["account"]), str(self.manager["account"])
        # Material submit prepared as the author: a lost response may be retried with the same key.
        payload=dict(action="submit",key=str(uuid4()),title="Chuyển tài khoản",
                     justification="Lắp đặt",estimate=100)
        status, receipt = self.http(author,"POST",self.path,payload,
                                    headers={"X-CRM-Account":author_id})
        self.assertEqual(201,status)
        self.assertEqual(receipt,
                         self.http(author,"POST",self.path,payload,
                                   headers={"X-CRM-Account":author_id},base=self.replica)[1])
        # Retrying the author's pending intent with the manager's current cookie must not
        # execute as a new manager-authored request: the bound preparing account mismatches.
        self.assertEqual(403,self.http(manager,"POST",self.path,payload,
                                       headers={"X-CRM-Account":author_id})[0])
        self.assertEqual(1,self.db.execute(
            "SELECT count(*) AS n FROM material_revisions WHERE title=%s",("Chuyển tài khoản",)).fetchone()["n"])
        # Task update prepared as the assignee: same key under a different account is a new
        # receipt, so the stale bound account must be rejected instead of writing again.
        task_path=self.path.replace("/materials","/tasks")
        assign=dict(key=str(uuid4()),assignee=author_id,title="Chuyển tài khoản",
                    scope="Zone A",acceptance="Report",due="2026-12-02")
        status, assigned = self.http(manager,"POST",task_path,assign,
                                     headers={"X-CRM-Account":manager_id})
        self.assertEqual(200,status)
        update=dict(key=str(uuid4()),task=assigned["id"],version=1,status="doing")
        status, updated = self.http(author,"POST",task_path,update,
                                    headers={"X-CRM-Account":author_id})
        self.assertEqual(200,status)
        self.assertEqual(403,self.http(manager,"POST",task_path,update,
                                       headers={"X-CRM-Account":author_id})[0])
        self.assertEqual(2,self.db.execute(
            "SELECT count(*) AS n FROM task_events WHERE task_id=%s",(assigned["id"],)).fetchone()["n"])

    def test_stale_read_after_account_switch_is_rejected_and_clears(self):
        author, manager = map(self.user, (self.author, self.manager))
        author_id = str(self.author["account"])
        # Seed one material and one task so list and detail reads are exercised.
        status, receipt = self.http(author, "POST", self.path, self.purchase("Mẫu đọc cũ"))
        self.assertEqual(201, status)
        material_id = receipt["id"]
        task_path = self.path.replace("/materials", "/tasks")
        assign = dict(key=str(uuid4()), assignee=author_id, title="Đọc cũ",
                      scope="Zone A", acceptance="Report", due="2026-12-02")
        status, assigned = self.http(manager, "POST", task_path, assign,
                                     headers={"X-CRM-Account": str(self.manager["account"])})
        self.assertEqual(200, status)
        # Headerless reads stay compatible for back-compat clients.
        self.assertEqual(200, self.http(author, "GET", self.path)[0])
        self.assertEqual(200, self.http(author, "GET", self.path + "/" + material_id)[0])
        self.assertEqual(200, self.http(author, "GET", task_path)[0])
        self.assertEqual(200, self.http(author, "GET", task_path + "/" + assigned["id"])[0])
        # Correct binding still passes.
        self.assertEqual(200, self.http(author, "GET", self.path,
                                        headers={"X-CRM-Account": author_id})[0])
        self.assertEqual(200, self.http(author, "GET", task_path,
                                        headers={"X-CRM-Account": author_id})[0])
        self.assertEqual(200, self.http(author, "GET", "/api/projects")[0])
        self.assertEqual(200, self.http(author, "GET", "/api/projects",
                                        headers={"X-CRM-Account": author_id})[0])
        # Stale bound account with the switched cookie must not read.
        self.assertEqual(403, self.http(manager, "GET", self.path,
                                        headers={"X-CRM-Account": author_id})[0])
        self.assertEqual(403, self.http(manager, "GET", self.path + "/" + material_id,
                                        headers={"X-CRM-Account": author_id})[0])
        self.assertEqual(403, self.http(manager, "GET", task_path,
                                        headers={"X-CRM-Account": author_id})[0])
        self.assertEqual(403, self.http(manager, "GET", task_path + "/" + assigned["id"],
                                        headers={"X-CRM-Account": author_id})[0])
        self.assertEqual(403, self.http(manager, "GET", "/api/projects",
                                        headers={"X-CRM-Account": author_id})[0])
        # Two tabs share the cookie: switching account in one tab makes the
        # stale tab's next read fail closed and clear visible private state.
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            older = context.new_page()
            self.browser_login(older, self.author)
            expect(older.locator("#records").get_by_role("button", name="Mẫu đọc cũ")).to_have_count(1)
            self.open_record(older, {"title": "Mẫu đọc cũ"})
            expect(older.locator("#detail")).to_contain_text("Mẫu đọc cũ")
            newer = context.new_page()
            newer.goto(self.primary)
            expect(newer.locator("#account")).to_have_text("Hiện trường A")
            newer.locator("#logout").click()
            expect(newer.locator("#login-name")).to_be_visible()
            self.browser_login(newer, self.manager)
            expect(newer.locator("#account")).to_have_text("Quản lý A")
            with older.expect_response(lambda response: response.url.startswith(self.primary + self.path)
                                        and response.request.method == "GET") as denied:
                older.locator("#reload").click()
            self.assertEqual(403, denied.value.status)
            expect(older.locator("#records")).to_be_empty()
            expect(older.locator("#detail")).to_be_empty()

    def test_stale_detail_after_account_switch_is_rejected_and_clears(self):
        author, manager = map(self.user, (self.author, self.manager))
        status, receipt = self.http(author, "POST", self.path, self.purchase("Mẫu chi tiết cũ"))
        self.assertEqual(201, status)
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            older = context.new_page()
            self.browser_login(older, self.author)
            self.open_record(older, {"title": "Mẫu chi tiết cũ"})
            expect(older.locator("#detail")).to_contain_text("Mẫu chi tiết cũ")
            newer = context.new_page()
            newer.goto(self.primary)
            newer.locator("#logout").click()
            expect(newer.locator("#login-name")).to_be_visible()
            self.browser_login(newer, self.manager)
            # Detail GET alone (without a list failure) must fail closed and clear.
            with older.expect_response(lambda response: response.url.startswith(self.primary + self.path + "/")
                                        and response.request.method == "GET") as denied:
                older.locator("#records").get_by_role("button", name="Mẫu chi tiết cũ", exact=False).click()
            self.assertEqual(403, denied.value.status)
            expect(older.locator("#records")).to_be_empty()
            expect(older.locator("#detail")).to_be_empty()

    def test_stale_tasks_and_dossiers_links_enforce_expected_account(self):
        author, manager = map(self.user, (self.author, self.manager))
        author_id = str(self.author["account"])
        manager_id = str(self.manager["account"])
        task_path = self.path.replace("/materials", "/tasks")
        dossier_path = self.path.replace("/materials", "/dossiers")
        assign = dict(key=str(uuid4()), assignee=author_id, title="Liên kết cũ",
                      scope="Zone A", acceptance="Report", due="2026-12-02")
        self.assertEqual(200, self.http(manager, "POST", task_path, assign,
                                        headers={"X-CRM-Account": manager_id})[0])
        submission = dict(action="submit", key=str(uuid4()), category="drawing", due="2026-12-02",
                          title="Hồ sơ liên kết cũ", reference="MAU-LINK01", scope="Tầng 1",
                          evidence="Minh chứng")
        self.assertEqual(201, self.http(author, "POST", dossier_path, submission)[0])
        with self.chromium() as browser:
            for link in ("#open-tasks", "#open-dossiers"):
                with self.subTest(link=link):
                    with browser.new_context(viewport=VIEWPORTS[1]) as context:
                        older = context.new_page()
                        self.browser_login(older, self.author)
                        href = older.locator(link).get_attribute("href")
                        self.assertIn("project=", href)
                        self.assertIn("account=" + author_id, href)
                        newer = context.new_page()
                        newer.goto(self.primary)
                        newer.locator("#logout").click()
                        expect(newer.locator("#login-name")).to_be_visible()
                        self.browser_login(newer, self.manager)
                        expect(newer.locator("#account")).to_have_text("Quản lý A")
                        # Stale tab follows its old bound link after the shared cookie switched.
                        # The first data request must carry the stale expected account so the
                        # server rejects it before any rows are read (not just hidden locally).
                        if link == "#open-dossiers":
                            with older.expect_response(
                                lambda response: response.url.startswith(self.primary + dossier_path)
                                and response.request.method == "GET") as denied:
                                older.goto(self.primary + href)
                            self.assertEqual(403, denied.value.status)
                            sent = {k.lower(): v for k, v in denied.value.request.headers.items()}.get("x-crm-account")
                            self.assertEqual(author_id, sent)
                        else:
                            older.goto(self.primary + href)
                        expect(older.locator("#workspace")).to_be_hidden()
                        self.assertEqual("", (older.locator("#context").text_content() or "").strip())

    def test_stale_project_continuation_after_account_switch_resets_selector(self):
        author_id = self.author["account"]
        workspace = self.author["workspace"]
        for i in range(55):
            project_id = uuid4()
            self.db.execute("INSERT INTO projects VALUES (%s,%s,%s)",
                            (workspace, project_id, f"Du an phan trang {i}"))
            self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                            (workspace, project_id, author_id))
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            older = context.new_page()
            self.browser_login(older, self.author)
            expect(older.locator("#projects-more")).to_be_visible()
            newer = context.new_page()
            newer.goto(self.primary)
            newer.locator("#logout").click()
            expect(newer.locator("#login-name")).to_be_visible()
            self.browser_login(newer, self.manager)
            # Discovery continuation with the stale binding must fail closed and reset.
            with older.expect_response(lambda response: response.url.startswith(self.primary + "/api/projects")
                                        and response.request.method == "GET") as denied:
                older.locator("#projects-more").click()
            self.assertEqual(403, denied.value.status)
            expect(older.locator("#project")).to_have_value("")
            expect(older.locator("#projects-more")).to_be_hidden()
            expect(older.locator("#project-content")).to_be_hidden()
            expect(older.locator("#records")).to_be_empty()
            expect(older.locator("#detail")).to_be_empty()

    def test_stale_logout_is_rejected_and_preserves_replacement(self):
        author = self.user(self.author)
        status, receipt = self.http(author, "POST", self.path, self.purchase("Mẫu giữ phiên"))
        self.assertEqual(201, status)
        material_id = receipt["id"]
        # Two tabs share one cookie jar: author login then manager login overwrites it.
        shared = build_opener(HTTPCookieProcessor(CookieJar()))
        self.assertEqual(200, self.http(shared, "POST", "/api/session",
                                        {"login": self.author["login"],
                                         "password": self.author["password"]})[0])
        self.assertEqual(200, self.http(shared, "POST", "/api/session",
                                        {"login": self.manager["login"],
                                         "password": self.manager["password"]})[0])
        author_id = str(self.author["account"])
        manager_id = str(self.manager["account"])
        # Stale logout with the replaced account binding must not sign out the replacement.
        self.assertEqual(403, self.http(shared, "DELETE", "/api/session",
                                        headers={"X-CRM-Account": author_id})[0])
        # Replacement session still reads list and detail.
        self.assertEqual(200, self.http(shared, "GET", self.path,
                                        headers={"X-CRM-Account": manager_id})[0])
        self.assertEqual(200, self.http(shared, "GET", self.path + "/" + material_id,
                                        headers={"X-CRM-Account": manager_id})[0])
        self.assertEqual(200, self.http(shared, "GET", "/api/projects",
                                        headers={"X-CRM-Account": manager_id})[0])
        # Legitimate logout with the current binding still signs out.
        self.assertEqual(200, self.http(shared, "DELETE", "/api/session",
                                        headers={"X-CRM-Account": manager_id})[0])
        self.assertEqual(401, self.http(shared, "GET", "/api/session")[0])
        # Bound logout revokes without clearing the browser cookie; headerless keeps clear.
        def delete_headers(client, headers=None):
            base = self.primary
            request = Request(base + "/api/session", method="DELETE",
                              headers={"Origin": base, **(headers or {})})
            try:
                response = client.open(request, timeout=10)
            except HTTPError as error:
                response = error
            with response:
                try:
                    payload = json.load(response)
                except Exception:
                    payload = None
                return response.status, payload, response.headers.get("Set-Cookie")
        bound_probe = build_opener(HTTPCookieProcessor(CookieJar()))
        self.assertEqual(200, self.http(bound_probe, "POST", "/api/session",
                                        {"login": self.author["login"],
                                         "password": self.author["password"]})[0])
        status, _, bound_cookie = delete_headers(bound_probe, {"X-CRM-Account": author_id})
        self.assertEqual(200, status)
        self.assertIsNone(bound_cookie, "Bound logout must not emit Set-Cookie clear")
        self.assertEqual(401, self.http(bound_probe, "GET", "/api/session")[0])
        headerless_probe = build_opener(HTTPCookieProcessor(CookieJar()))
        self.assertEqual(200, self.http(headerless_probe, "POST", "/api/session",
                                        {"login": self.author["login"],
                                         "password": self.author["password"]})[0])
        status, _, cleared = delete_headers(headerless_probe, None)
        self.assertEqual(200, status)
        self.assertIsNotNone(cleared)
        self.assertIn("Max-Age=0", cleared)
        self.assertEqual(401, self.http(headerless_probe, "GET", "/api/session")[0])
        # In-flight logout sent with the old cookie succeeds after replacement
        # login but must not clear the replacement cookie (SQL delete is token-scoped).
        race_jar = CookieJar()
        race_shared = build_opener(HTTPCookieProcessor(race_jar))
        self.assertEqual(200, self.http(race_shared, "POST", "/api/session",
                                        {"login": self.author["login"],
                                         "password": self.author["password"]})[0])
        old_token = next(c.value for c in race_jar if c.name == "crm_sandbox")
        self.assertEqual(200, self.http(race_shared, "POST", "/api/session",
                                        {"login": self.manager["login"],
                                         "password": self.manager["password"]})[0])
        new_token = next(c.value for c in race_jar if c.name == "crm_sandbox")
        self.assertNotEqual(old_token, new_token)
        raw = build_opener()
        stale_request = Request(self.primary + "/api/session", method="DELETE",
                                headers={"Origin": self.primary,
                                         "Cookie": f"crm_sandbox={old_token}",
                                         "X-CRM-Account": author_id})
        try:
            stale_response = raw.open(stale_request, timeout=10)
        except HTTPError as error:
            stale_response = error
        with stale_response:
            self.assertEqual(200, stale_response.status)
            self.assertIsNone(stale_response.headers.get("Set-Cookie"),
                              "In-flight bound logout must not clear replacement cookie")
            json.load(stale_response)
        # Replacement cookie/session still works; old token is revoked.
        self.assertEqual(new_token, next(c.value for c in race_jar if c.name == "crm_sandbox"))
        self.assertEqual(200, self.http(race_shared, "GET", self.path,
                                        headers={"X-CRM-Account": manager_id})[0])
        self.assertEqual(200, self.http(race_shared, "GET", self.path + "/" + material_id,
                                        headers={"X-CRM-Account": manager_id})[0])
        old_only = build_opener()
        old_check = Request(self.primary + "/api/session",
                            headers={"Origin": self.primary,
                                     "Cookie": f"crm_sandbox={old_token}"})
        try:
            old_response = old_only.open(old_check, timeout=10)
        except HTTPError as error:
            old_response = error
        with old_response:
            self.assertEqual(401, old_response.status)
            old_response.read()
        # Paginated fixture so #projects-more is visible before logout.
        # New IDs sort after the material project, keeping it in the first
        # page while the continuation stays visible.
        from uuid import UUID as _UUID
        base_int = self.author["project"].int
        for i in range(55):
            project_id = _UUID(int=(base_int + i + 1) % (1 << 128))
            self.db.execute("INSERT INTO projects VALUES (%s,%s,%s)",
                            (self.author["workspace"], project_id, f"Du an dang xuat {i}"))
            self.db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",
                            (self.author["workspace"], project_id, self.author["account"]))
        # Browser: stale tab logout is rejected, replacement tab still lists and opens detail.
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            older = context.new_page()
            self.browser_login(older, self.author)
            expect(older.locator("#projects-more")).to_be_visible()
            expect(older.locator("#records").get_by_role("button", name="Mẫu giữ phiên")).to_have_count(1)
            self.open_record(older, {"title": "Mẫu giữ phiên"})
            expect(older.locator("#detail")).to_contain_text("Mẫu giữ phiên")
            newer = context.new_page()
            newer.goto(self.primary)
            newer.locator("#logout").click()
            expect(newer.locator("#login-name")).to_be_visible()
            self.browser_login(newer, self.manager)
            expect(newer.locator("#account")).to_have_text("Quản lý A")
            expect(newer.locator("#records").get_by_role("button", name="Mẫu giữ phiên")).to_have_count(1)
            with older.expect_response(lambda response: response.url == self.primary + "/api/session"
                                        and response.request.method == "DELETE") as denied:
                older.locator("#logout").click()
            self.assertEqual(403, denied.value.status)
            expect(older.locator("#login-panel")).to_be_visible()
            expect(older.locator("#workspace")).to_be_hidden()
            expect(older.locator("#records")).to_be_empty()
            expect(older.locator("#detail")).to_be_empty()
            expect(older.locator("#project")).to_have_value("")
            expect(older.locator("#projects-more")).to_be_hidden()
            self.assertTrue(older.evaluate("document.getElementById('projects-more').hidden"),
                            "signout must explicitly hide #projects-more, not only via workspace")
            expect(newer.locator("#records").get_by_role("button", name="Mẫu giữ phiên")).to_have_count(1)
            newer.locator("#records").get_by_role("button", name="Mẫu giữ phiên", exact=False).click()
            expect(newer.locator("#detail")).to_contain_text("Mẫu giữ phiên")

    def test_login_binds_to_post_response_and_rejects_replacement(self):
        author_id = str(self.author["account"])
        manager_id = str(self.manager["account"])
        # POST /api/session returns the authenticated identity for binding.
        shared = build_opener(HTTPCookieProcessor(CookieJar()))
        status, authenticated = self.http(shared, "POST", "/api/session",
                                          {"login": self.author["login"],
                                           "password": self.author["password"]})
        self.assertEqual(200, status)
        self.assertEqual(author_id, authenticated["id"])
        self.assertTrue(authenticated["display_name"])
        self.assertNotIn("ok", authenticated)
        bound = authenticated["id"]
        # A second tab replaces the shared cookie after the first response.
        status, replacement = self.http(shared, "POST", "/api/session",
                                        {"login": self.manager["login"],
                                         "password": self.manager["password"]})
        self.assertEqual(200, status)
        self.assertEqual(manager_id, replacement["id"])
        # The first tab keeps its bound account for discovery: 403, not adoption.
        self.assertEqual(403, self.http(shared, "GET", "/api/projects",
                                       headers={"X-CRM-Account": bound})[0])
        # The session read now reflects the replacement cookie, so the first
        # tab must treat the mismatch as 403 + clear instead of adopting it.
        status, session = self.http(shared, "GET", "/api/session",
                                    headers={"X-CRM-Account": bound})
        self.assertEqual(200, status)
        self.assertEqual(manager_id, session["id"])
        self.assertNotEqual(bound, session["id"])
        # The replacement binding still works.
        self.assertEqual(200, self.http(shared, "GET", "/api/projects",
                                       headers={"X-CRM-Account": manager_id})[0])
        # Browser: two tabs share one cookie jar. Hold the first tab's
        # login-time GET /api/session, replace the cookie from the second tab,
        # then release: the first tab must not open the replacement workspace.
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            older = context.new_page()
            newer = context.new_page()
            older.goto(self.primary)
            expect(older.locator("#login-panel")).to_be_visible()
            held = []
            def hold(route):
                request = route.request
                if request.method == "GET" and request.url == self.primary + "/api/session":
                    held.append(route)
                    return
                route.continue_()
            older.route(self.primary + "/api/session", hold)
            older.locator("#login-name").fill(self.author["login"])
            older.locator("#login-password").fill(self.author["password"])
            older.get_by_role("button", name="Đăng nhập", exact=True).click()
            for _ in range(100):
                if held:
                    break
                older.wait_for_timeout(100)
            self.assertTrue(held, "login-time GET /api/session was not issued")
            newer.goto(self.primary)
            expect(newer.locator("#logout")).to_be_visible()
            newer.locator("#logout").click()
            expect(newer.locator("#login-name")).to_be_visible()
            self.browser_login(newer, self.manager)
            expect(newer.locator("#account")).to_have_text("Quản lý A")
            for route in held:
                route.continue_()
            older.unroute(self.primary + "/api/session")
            # 403 + cleared: no replacement workspace, back to login.
            expect(older.locator("#login-panel")).to_be_visible()
            expect(older.locator("#workspace")).to_be_hidden()
            expect(older.locator("#account")).to_be_empty()
            expect(older.locator("#notice")).to_contain_text("thay đổi")
            self.assertNotEqual("Quản lý A", (older.locator("#account").text_content() or "").strip())
            expect(older.locator("#project")).to_have_value("")
            expect(newer.locator("#account")).to_have_text("Quản lý A")

    def test_inflight_bound_logout_preserves_replacement_cookie(self):
        author = self.user(self.author)
        status, receipt = self.http(author, "POST", self.path, self.purchase("Mẫu bay"))
        self.assertEqual(201, status)
        with self.chromium() as browser, browser.new_context(viewport=VIEWPORTS[1]) as context:
            older = context.new_page()
            self.browser_login(older, self.author)
            expect(older.locator("#records").get_by_role("button", name="Mẫu bay")).to_have_count(1)
            old_token = next(c["value"] for c in context.cookies() if c["name"] == "crm_sandbox")
            newer = context.new_page()
            # In-flight logout: fetch the older tab DELETE while the old cookie is
            # current, hold its response, log in the replacement, then deliver it.
            # route.continue_ cannot override Cookie, and replaying old_token after
            # the replacement logout would 401, so fetch+fulfill is required.
            held = {}
            def hold(route):
                if route.request.method == "DELETE" and route.request.url == self.primary + "/api/session":
                    fetched = route.fetch()
                    held["fetched"] = fetched
                    self.assertEqual(200, fetched.status)
                    lowered = {k.lower(): v for k, v in fetched.headers.items()}
                    self.assertIsNone(lowered.get("set-cookie"),
                                      "Bound logout must not clear replacement cookie")
                    self.browser_login(newer, self.manager)
                    expect(newer.locator("#account")).to_have_text("Quản lý A")
                    held["new_token"] = next(c["value"] for c in context.cookies() if c["name"] == "crm_sandbox")
                    route.fulfill(response=fetched)
                else:
                    route.continue_()
            older.route(self.primary + "/api/session", hold)
            with older.expect_response(lambda response: response.url == self.primary + "/api/session"
                                        and response.request.method == "DELETE") as ok:
                older.locator("#logout").click()
            new_token = held["new_token"]
            self.assertNotEqual(old_token, new_token)
            self.assertEqual(200, ok.value.status)
            # Old tab clears locally with explicit pagination reset.
            expect(older.locator("#login-panel")).to_be_visible()
            expect(older.locator("#workspace")).to_be_hidden()
            self.assertTrue(older.evaluate("document.getElementById('projects-more').hidden"))
            # Replacement cookie/session still works in the shared jar.
            current = [c["value"] for c in context.cookies() if c["name"] == "crm_sandbox"]
            self.assertEqual([new_token], current)
            with newer.expect_response(lambda response: response.url.startswith(self.primary + self.path)
                                        and response.request.method == "GET") as listed:
                newer.locator("#reload").click()
            self.assertEqual(200, listed.value.status)
            expect(newer.locator("#records").get_by_role("button", name="Mẫu bay")).to_have_count(1)
            newer.locator("#records").get_by_role("button", name="Mẫu bay", exact=False).click()
            expect(newer.locator("#detail")).to_contain_text("Mẫu bay")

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

    def test_material_promotion_plus_expiry_denies_without_summary(self):
        """Promotion pending + expiry during membership wait must 401 (synthetic only).

        Materials list/detail lock the session before the membership SHARE lock
        and recheck expiry after the wait. A member promoted to manager while
        blocked must not receive another author's summary under an expired
        token that was never simultaneously valid with the new role.
        """
        from time import monotonic, sleep
        import time
        author, manager = map(self.user, (self.author, self.manager))
        status, receipt = self.http(author, "POST", self.path, self.purchase("Mẫu tóm tắt nhạy cảm"))
        self.assertEqual(201, status)
        material_id = receipt["id"]
        targets = [self.path, self.path + "/" + material_id]
        for target in targets:
            with self.subTest(target=target):
                self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'member')
                    ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='member'""",
                                (self.author["workspace"], self.author["project"], self.outsider["account"]))
                viewer = self.user(self.outsider)
                viewer_id = str(self.outsider["account"])
                if target.endswith(material_id):
                    self.assertEqual(404, self.http(viewer, "GET", target,
                                                    headers={"X-CRM-Account": viewer_id})[0])
                else:
                    code, body = self.http(viewer, "GET", target, headers={"X-CRM-Account": viewer_id})
                    self.assertEqual(200, code)
                    self.assertNotIn("Mẫu tóm tắt nhạy cảm", json.dumps(body, ensure_ascii=False))
                self.db.execute("UPDATE sandbox_sessions SET expires_at=clock_timestamp()+make_interval(secs=>1)"
                                " WHERE account_id=%s", (self.outsider["account"],))
                promoter = self.fixture.migration()
                promoter.execute("BEGIN")
                try:
                    promoter.execute("""SELECT role FROM project_members
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s FOR UPDATE""",
                                     (self.author["workspace"], self.author["project"], self.outsider["account"]))
                    promoter_pid = promoter.info.backend_pid
                    outcome = {}

                    def run():
                        try:
                            outcome["status"], outcome["body"] = self.http(
                                viewer, "GET", target, headers={"X-CRM-Account": viewer_id})
                        except Exception as error:  # noqa: BLE001 - captured for assertion
                            outcome["error"] = error

                    thread = Thread(target=run, daemon=True)
                    thread.start()
                    deadline = monotonic() + 5
                    while True:
                        waiting = self.db.execute(
                            "SELECT pid FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))",
                            (promoter_pid,)).fetchall()
                        if waiting:
                            break
                        if monotonic() > deadline:
                            self.fail("material read never blocked on promotion membership lock")
                        sleep(0.01)
                    time.sleep(1.3)
                    promoter.execute("""UPDATE project_members SET role='manager'
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                     (self.author["workspace"], self.author["project"], self.outsider["account"]))
                    promoter.execute("COMMIT")
                finally:
                    try:
                        promoter.execute("ROLLBACK")
                    except Exception:
                        pass
                thread.join(timeout=8)
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(401, outcome["status"], outcome.get("body"))
                self.assertNotIn("Mẫu tóm tắt nhạy cảm", json.dumps(outcome.get("body"), ensure_ascii=False))
                self.assertEqual({"message": "Vui lòng đăng nhập bằng tài khoản thử nghiệm."}, outcome["body"])
                fresh = self.user(self.outsider)
                code, body = self.http(fresh, "GET", target, headers={"X-CRM-Account": viewer_id})
                self.assertEqual(200, code, body)
                self.assertIn("Mẫu tóm tắt nhạy cảm", json.dumps(body, ensure_ascii=False))
                self.db.execute("""UPDATE project_members SET role='member'
                    WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                (self.author["workspace"], self.author["project"], self.outsider["account"]))

    def test_task_promotion_plus_expiry_denies_without_roster(self):
        """Promotion pending + expiry during membership wait must 401 (synthetic only).

        Tasks list/detail/members lock the session before the membership SHARE
        lock and recheck expiry after the wait. A member promoted to manager
        while blocked must not receive the manager roster (or another task
        summary) under an expired token that was never simultaneously valid
        with the new role.
        """
        from time import monotonic, sleep
        import time
        manager = self.user(self.manager)
        manager_id = str(self.manager["account"])
        task_path = self.path.replace("/materials", "/tasks")
        assign = dict(key=str(uuid4()), assignee=str(self.author["account"]),
                      title="Tóm tắt công việc nhạy cảm", scope="Zone A",
                      acceptance="Report", due="2026-12-02")
        status, assigned = self.http(manager, "POST", task_path, assign,
                                     headers={"X-CRM-Account": manager_id})
        self.assertEqual(200, status)
        task_id = assigned["id"]
        targets = [task_path, task_path + "/" + task_id, task_path + "/members"]
        for target in targets:
            with self.subTest(target=target):
                self.db.execute("""INSERT INTO project_members VALUES (%s,%s,%s,'member')
                    ON CONFLICT (workspace_id,project_id,account_id) DO UPDATE SET role='member'""",
                                (self.author["workspace"], self.author["project"], self.outsider["account"]))
                viewer = self.user(self.outsider)
                viewer_id = str(self.outsider["account"])
                if target.endswith("/members"):
                    self.assertEqual(403, self.http(viewer, "GET", target,
                                                    headers={"X-CRM-Account": viewer_id})[0])
                else:
                    code, body = self.http(viewer, "GET", target, headers={"X-CRM-Account": viewer_id})
                    self.assertEqual(200, code)
                self.db.execute("UPDATE sandbox_sessions SET expires_at=clock_timestamp()+make_interval(secs=>1)"
                                " WHERE account_id=%s", (self.outsider["account"],))
                promoter = self.fixture.migration()
                promoter.execute("BEGIN")
                try:
                    promoter.execute("""SELECT role FROM project_members
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s FOR UPDATE""",
                                     (self.author["workspace"], self.author["project"], self.outsider["account"]))
                    promoter_pid = promoter.info.backend_pid
                    outcome = {}

                    def run():
                        try:
                            outcome["status"], outcome["body"] = self.http(
                                viewer, "GET", target, headers={"X-CRM-Account": viewer_id})
                        except Exception as error:  # noqa: BLE001 - captured for assertion
                            outcome["error"] = error

                    thread = Thread(target=run, daemon=True)
                    thread.start()
                    deadline = monotonic() + 5
                    while True:
                        waiting = self.db.execute(
                            "SELECT pid FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))",
                            (promoter_pid,)).fetchall()
                        if waiting:
                            break
                        if monotonic() > deadline:
                            self.fail("task read never blocked on promotion membership lock")
                        sleep(0.01)
                    time.sleep(1.3)
                    promoter.execute("""UPDATE project_members SET role='manager'
                        WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                     (self.author["workspace"], self.author["project"], self.outsider["account"]))
                    promoter.execute("COMMIT")
                finally:
                    try:
                        promoter.execute("ROLLBACK")
                    except Exception:
                        pass
                thread.join(timeout=8)
                self.assertNotIn("error", outcome, str(outcome.get("error")))
                self.assertEqual(401, outcome["status"], outcome.get("body"))
                payload = json.dumps(outcome.get("body"), ensure_ascii=False)
                self.assertNotIn("Tóm tắt công việc nhạy cảm", payload)
                self.assertNotIn(str(self.manager["account"]), payload)
                self.assertEqual({"message": "Vui lòng đăng nhập bằng tài khoản thử nghiệm."}, outcome["body"])
                fresh = self.user(self.outsider)
                code, body = self.http(fresh, "GET", target, headers={"X-CRM-Account": viewer_id})
                self.assertEqual(200, code, body)
                self.db.execute("""UPDATE project_members SET role='member'
                    WHERE workspace_id=%s AND project_id=%s AND account_id=%s""",
                                (self.author["workspace"], self.author["project"], self.outsider["account"]))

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
