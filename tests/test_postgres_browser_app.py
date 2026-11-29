"""HTTP/browser integration across two independent WSGI listeners and one PostgreSQL."""
from contextlib import ExitStack, closing
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
from secrets import token_bytes
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from psycopg import sql
from waitress import create_server

from foundation.browser_app import App
from foundation.migrate import apply, MIGRATIONS
from foundation.seed_browser import seed

DSN = os.environ.get("CRM_TEST_DSN")


class BrowserTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(DSN,"Set CRM_TEST_DSN to a disposable PostgreSQL database")
        schema = "crm_test_" + uuid4().hex
        key = token_bytes(32)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        app = App(DSN,schema,"http://127.0.0.1:8765",key)
        self.db = self.stack.enter_context(closing(app.connect()))
        self.stack.callback(self.db.execute,sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        self.author,self.manager,self.outsider = seed(self.db,schema)
        self.primary = self.start(app)
        self.replica = self.start(App(DSN,schema,"http://127.0.0.1:8765",key))
        self.path = f"/api/workspaces/{self.author['workspace']}/projects/{self.author['project']}/materials"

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

    def http(self, client, method, path, data=None, *, base=None, origin=None):
        base=base or self.primary
        content=json.dumps(data).encode() if data is not None else None
        headers={"Origin":base if origin is None else origin}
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
        schema="crm_test_"+uuid4().hex
        with closing(App(DSN,schema,"http://127.0.0.1:8765",token_bytes(32)).connect()) as db:
            ident=sql.Identifier(schema)
            db.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
            try:
                from tempfile import TemporaryDirectory
                from shutil import copy
                from foundation.material_requests import Scope,command
                a,p,u=uuid4(),uuid4(),uuid4()
                with TemporaryDirectory() as directory:
                    copy(MIGRATIONS/"001_material_requests.sql",directory)
                    apply(db,Path(directory))
                db.execute("INSERT INTO workspaces VALUES (%s)",(a,))
                db.execute("INSERT INTO accounts VALUES (%s)",(u,))
                db.execute("INSERT INTO projects VALUES (%s,%s)",(a,p))
                db.execute("INSERT INTO project_members VALUES (%s,%s,%s,'member')",(a,p,u))
                result=command(db,Scope(a,p,u),key=uuid4(),action="submit",title="Tồn tại",justification="Mẫu",estimate=400)
                apply(db)
                saved=db.execute("SELECT request_id,estimate_vnd FROM material_revisions").fetchone()
                self.assertEqual({"request_id":result["id"],"estimate_vnd":400},saved)
                self.assertEqual("Dự án",db.execute("SELECT name FROM projects").fetchone()["name"])
            finally:
                db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(ident))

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
