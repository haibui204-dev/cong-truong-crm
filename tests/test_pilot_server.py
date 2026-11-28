import concurrent.futures
import http.client
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest

SPEC=importlib.util.spec_from_file_location("pilot_server",Path(__file__).resolve().parent.parent/"pilot"/"server.py")
P=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(P)

class PilotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.path=Path(cls.temp.name)/"test.db"
        cls.passwords=P.init(cls.path)
        cls.server=P.Sandbox(cls.path)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.temp.cleanup()

    def request(self,method,path,data=None,cookie=None,headers=None,port=None):
        c=http.client.HTTPConnection("127.0.0.1",port or self.server.server_port,timeout=4)
        h=dict(headers or {})
        if cookie: h["Cookie"]=cookie
        if data is not None: h.setdefault("Content-Type","application/json")
        try:
            c.request(method,path,None if data is None else json.dumps(data),h)
            r=c.getresponse()
            head=dict(r.getheaders())
            raw=r.read()
            return r.status,json.loads(raw) if head["Content-Type"].startswith("application/json") else raw,head
        finally:
            c.close()

    def login(self,user,port=None):
        status,body,head=self.request("POST","/api/login",{"user":user,"password":self.passwords[user]},port=port)
        self.assertEqual((status,body["user"]),(200,user))
        self.assertIn("HttpOnly",head["Set-Cookie"])
        self.assertIn("SameSite=Strict",head["Set-Cookie"])
        return head["Set-Cookie"].split(";")[0]

    def assign(self,cookie,task_title="Nghiệm thu mô phỏng",assignee="site-a",due="2027-01-07"):
        return self.request("POST","/api/projects/A/tasks",{"title":task_title,"scope":"Hệ thống giả","acceptance":"Biên bản giả","due":due,"assignee":assignee},cookie)

    def test_login_and_logout_are_server_checked(self):
        self.assertEqual(self.request("GET","/api/projects")[0],401)
        self.assertEqual(self.request("POST","/api/login",{"user":"pm-a","password":"Sai"})[0],401)
        cookie=self.login("pm-a")
        self.assertEqual(self.request("GET","/api/me",cookie=cookie)[1]["user"],"pm-a")
        self.assertEqual(self.request("POST","/api/logout",{},cookie)[0],200)
        self.assertEqual(self.request("GET","/api/me",cookie=cookie)[0],401)

    def test_membership_on_lists_objects_and_audit(self):
        a,b=self.login("pm-a"),self.login("site-b")
        status,task,_=self.assign(a)
        self.assertEqual(status,201)
        self.assertEqual([x["id"] for x in self.request("GET","/api/projects",cookie=b)[1]],["B"])
        for path in ("/api/projects/A/tasks","/api/projects/A/members","/api/projects/A/audit","/api/tasks/"+task["id"]):
            self.assertEqual(self.request("GET",path,cookie=b)[0],404)
        self.assertEqual(self.request("PATCH","/api/tasks/"+task["id"],{"status":"done","version":1},b)[0],404)
        self.assertEqual(self.assign(a,assignee="site-b")[0],400)
        self.assertEqual(self.assign(self.login("site-a"))[0],403)

    def test_status_audit_and_reload_from_disk(self):
        a,w=self.login("pm-a"),self.login("site-a")
        _,task,_=self.assign(a)
        path="/api/tasks/"+task["id"]
        self.assertEqual(self.request("PATCH",path,{"status":"doing","version":1},w)[1]["version"],2)
        self.assertEqual(self.request("PATCH",path,{"status":"done","version":2},w)[1]["version"],3)
        self.assertEqual(self.request("PATCH",path,{"status":"doing","version":3},w)[0],403)
        self.assertEqual(self.request("PATCH",path,{"status":"doing","version":3},a)[1]["version"],4)
        with P.Sandbox(self.path) as other:
            t=threading.Thread(target=other.serve_forever,daemon=True)
            t.start()
            try:
                port=other.server_port
                again=self.login("pm-a",port)
                self.assertEqual(self.request("GET",path,cookie=again,port=port)[1]["version"],4)
                events=self.request("GET","/api/projects/A/audit",cookie=again,port=port)[1]
                self.assertEqual([(x["actor"],x["version"]) for x in reversed(events) if x["task"]==task["id"]],
                                 [("pm-a",1),("site-a",2),("site-a",3),("pm-a",4)])
            finally:
                other.shutdown()
                t.join(timeout=3)

    def test_only_one_of_two_concurrent_valid_writes(self):
        a,w=self.login("pm-a"),self.login("site-a")
        _,task,_=self.assign(a)
        path="/api/tasks/"+task["id"]
        barrier=threading.Barrier(2)
        def update(status):
            barrier.wait(timeout=3)
            return self.request("PATCH",path,{"status":status,"version":1},w)[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(update,["doing","blocked"])),[200,409])
        events=self.request("GET","/api/projects/A/audit",cookie=a)[1]
        self.assertEqual(sorted(x["version"] for x in events if x["task"]==task["id"]),[1,2])

    def test_validation_and_static_entry_point(self):
        status,body,headers=self.request("GET","/")
        self.assertEqual(status,200)
        self.assertIn(b"login-form",body)
        self.assertIn("frame-ancestors 'none'",headers["Content-Security-Policy"])
        for path in ("/ui.js","/ui.css"):
            self.assertEqual(self.request("GET",path)[0],200)
        a=self.login("pm-a")
        self.assertEqual(self.assign(a,due="2026-02-30")[0],400)
        self.assertEqual(self.request("POST","/api/logout",{},a,{"Origin":"https://example.com"})[0],403)
        self.assertEqual(self.request("POST","/api/logout",{},a,{"Content-Type":"text/plain"})[0],415)

if __name__=="__main__":
    unittest.main()
