"""HTTP-level SQLite pilot API regressions (synthetic, loopback-only data).

Ported to API-only current main from legacy PRs:
- #1 39ab428: server-checked login/logout, membership scoping, audit reload, single-writer results.
- #2 b2c8a9f: proposal return/revision/approval snapshots, scoped duties, whole-dong VND and version rules.
- #3 c45a801: finance approval vs booking, reconcile/reopen, project/supplier authorization, overpayment.
- #4 6d621a1: travel privacy/non-financial behavior, correspondence/personal inbox scope.
- #9 2a0ede5: Unicode input handling, returned-proposal inbox ownership, incomplete-body writer independence.

The workflow assertions use the paginated read contract (limit/cursor) introduced
by #11 cec9782 on current main; static UI entry expectations are intentionally not
restored because main ships the pilot as an API-only surface.
"""
import concurrent.futures
from contextlib import closing
import sqlite3
import http.client
import json
from pathlib import Path
import socket
import sys

PILOT = Path(__file__).resolve().parent.parent / "pilot"
if str(PILOT) not in sys.path:
    sys.path.insert(0, str(PILOT))

import tempfile
import threading
import unittest
from urllib.parse import urlencode

import server as P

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

    def collection(self,path,cookie,port=None):
        """Read all explicit pages for a workflow assertion, validating each envelope.

        Pagination bounds and query costs have their own isolated regression suite;
        this helper keeps workflow assertions independent of a record's page.
        """
        items,seen,cursor=[],set(),None
        while True:
            query={"limit":50}
            if cursor:
                query["cursor"]=cursor
            status,page,_=self.request("GET",path+("&" if "?" in path else "?")+urlencode(query),
                                       cookie=cookie,port=port)
            self.assertEqual(status,200,page)
            self.assertIsInstance(page,dict)
            self.assertIsInstance(page["items"],list)
            self.assertEqual(page["limit"],50)
            self.assertLessEqual(len(page["items"]),50)
            items.extend(page["items"])
            cursor=page["next_cursor"]
            if cursor is None:
                return items
            self.assertIsInstance(cursor,str)
            self.assertNotIn(cursor,seen,"A continuation cursor must make progress")
            seen.add(cursor)

    def finance_book(self,cookie,port=None):
        """Reconcile the separate bounded finance resources for existing workflows."""
        obligations=self.collection("/api/projects/A/finance",cookie,port)
        return {
            "obligations":obligations,
            "eligible":self.collection("/api/projects/A/finance/eligible",cookie,port),
            "vouchers":[payment for obligation in obligations
                        for payment in self.collection(
                            "/api/projects/A/finance/"+obligation["id"]+"/payments",cookie,port)],
        }

    def assign(self,cookie,task_title="Nghiệm thu mô phỏng",assignee="site-a",due="2027-01-07"):
        return self.request("POST","/api/projects/A/tasks",{"title":task_title,"scope":"Hệ thống giả","acceptance":"Biên bản giả","due":due,"assignee":assignee},cookie)

    def test_login_and_logout_are_server_checked(self):
        self.assertEqual(self.request("GET","/api/projects")[0],401)
        self.assertEqual(self.request("POST","/api/login",{"user":"pm-a","password":"Sai"})[0],401)
        cookie=self.login("pm-a")
        self.assertEqual(self.request("GET","/api/me",cookie=cookie)[1]["user"],"pm-a")
        self.assertEqual(self.request("POST","/api/logout",{},cookie)[0],200)
        self.assertEqual(self.request("GET","/api/me",cookie=cookie)[0],401)

    def test_json_rejects_unpaired_surrogates_and_accepts_vietnamese_and_emoji(self):
        for fields in ({"user":"pm-a","password":"\ud800"},
                       {"user":"\udfff","password":"synthetic"},
                       {"user":"pm-a","password":"synthetic","\ud800":"invalid key"}):
            with self.subTest(fields=repr(fields)):
                self.assertEqual(self.request("POST","/api/login",fields)[0],400)

        manager=self.login("pm-a")
        path="/api/projects/A/tasks"
        before=len(self.collection(path,manager))
        fields={"title":"Kiểm tra công trình 🏗️ — thử nghiệm","scope":"Đủ phạm vi mẫu",
                "acceptance":"Biên bản đạt ✅","due":"2027-01-07","assignee":"site-a"}
        for invalid in ({**fields,"title":"Hồ sơ \ud800"},
                        {**fields,"scope":"Nội dung \udfff"},
                        {**fields,"extra":{"\udfff":"invalid nested key"}}):
            with self.subTest(fields=repr(invalid)):
                self.assertEqual(self.request("POST",path,invalid,manager)[0],400)
        self.assertEqual(len(self.collection(path,manager)),before)

        # The HTTP helper escapes emoji as paired surrogates; valid pairs must survive.
        status,task,_=self.request("POST",path,fields,manager)
        self.assertEqual(status,201)
        stored=self.request("GET","/api/tasks/"+task["id"],cookie=manager)[1]
        self.assertEqual((stored["title"],stored["acceptance"]),(fields["title"],fields["acceptance"]))

    def test_membership_on_lists_objects_and_audit(self):
        a,b=self.login("pm-a"),self.login("site-b")
        status,task,_=self.assign(a)
        self.assertEqual(status,201)
        self.assertEqual([x["id"] for x in self.collection("/api/projects",b)],["B"])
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
                events=self.collection("/api/projects/A/audit",again,port)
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
        events=self.collection("/api/projects/A/audit",a)
        self.assertEqual(sorted(x["version"] for x in events if x["task"]==task["id"]),[1,2])

    def proposal(self, cookie, **changes):
        fields={"title":"Cát giả","justification":"Thử luồng trình duyệt","amount_vnd":900000}
        return self.request("POST","/api/projects/A/proposals",{**fields,**changes},cookie)

    def proposal_action(self, cookie, item, action, **changes):
        data={"action":action,"version":item["version"]}
        if action in ("save","submit"):
            data.update({k:item[k] for k in ("title","justification","amount_vnd")})
        return self.request("PATCH","/api/proposals/"+item["id"],{**data,**changes},cookie)

    def test_proposal_return_revise_approve_preserves_each_submitted_copy(self):
        pm,worker=self.login("pm-a"),self.login("site-a")
        status,p,_=self.proposal(worker)
        self.assertEqual((status,p["state"],p["history"]),(201,"draft",[]))
        path="/api/proposals/"+p["id"]
        self.assertEqual(self.request("GET",path,cookie=pm)[0],404)
        self.assertNotIn(p["id"],[x["id"] for x in self.collection("/api/projects/A/proposals",pm)])
        _,submitted,_=self.proposal_action(worker,p,"submit")
        self.assertEqual((submitted["state"],submitted["revision"]),("submitted",1))
        self.assertEqual(self.proposal_action(worker,submitted,"save")[0],409)
        self.assertEqual(self.proposal_action(pm,submitted,"return",reason="   ")[0],400)
        _,returned,_=self.proposal_action(pm,submitted,"return",reason="Bổ sung căn cứ")
        self.assertEqual((returned["state"],returned["history"][0]["outcome"]),("returned","returned"))
        _,saved,_=self.proposal_action(worker,returned,"save",title="Cát thử lần 2",amount_vnd=950000)
        visible=self.request("GET",path,cookie=pm)[1]
        self.assertEqual((visible["title"],visible["amount_vnd"]),("Cát giả",900000))
        visible_list=self.collection("/api/projects/A/proposals",pm)
        self.assertEqual(next(x["title"] for x in visible_list if x["id"]==p["id"]),"Cát giả")
        _,new,_=self.proposal_action(worker,saved,"submit")
        status,end,_=self.proposal_action(pm,new,"approve",reason="Đủ căn cứ mẫu")
        self.assertEqual((status,end["state"],end["revision"]),(200,"approved",2))
        self.assertEqual([(x["amount_vnd"],x["outcome"],x["reviewer"],x["reason"]) for x in end["history"]],
                         [(950000,"approved","pm-a","Đủ căn cứ mẫu"),(900000,"returned","pm-a","Bổ sung căn cứ")])
        self.assertEqual(self.proposal_action(worker,end,"submit")[0],409)
        with closing(P.db(self.path)) as con, con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM proposal_decisions WHERE proposal=?",(p["id"],)).fetchone()[0],2)
            for table,col in (("proposal_revisions","amount_vnd"),("proposal_decisions","reason")):
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute(f"UPDATE {table} SET {col}={col} WHERE proposal=?",(p["id"],))
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute(f"DELETE FROM {table} WHERE proposal=?",(p["id"],))

    def test_returned_proposal_moves_between_author_and_reviewer_inboxes(self):
        pm,author,peer,outside=[self.login(u) for u in ("pm-a","site-a","finance-a","site-b")]
        status,item,_=self.proposal(author,title="Đề xuất bổ sung trong hộp việc")
        self.assertEqual(status,201)
        path="/api/proposals/"+item["id"]

        def queued(cookie):
            rows=self.collection("/api/inbox",cookie)
            return [row for row in rows if row["id"]==item["id"]]

        for cookie in (pm,author,peer,outside):
            self.assertEqual(queued(cookie),[])
        status,item,_=self.proposal_action(author,item,"submit")
        self.assertEqual(status,200)
        self.assertEqual(len(queued(pm)),1)
        self.assertEqual(queued(author),[])

        status,item,_=self.proposal_action(pm,item,"return",reason="Bổ sung căn cứ mẫu")
        self.assertEqual((status,item["state"]),(200,"returned"))
        project_name=self.request("GET","/api/projects/A",cookie=author)[1]["name"]
        self.assertEqual(queued(author),[{"kind":"proposal","id":item["id"],"project":"A",
                                         "project_name":project_name,"title":item["title"],"due":None}])
        for cookie in (pm,peer,outside):
            self.assertEqual(queued(cookie),[])
        for cookie in (peer,outside):
            self.assertEqual(self.request("GET",path,cookie=cookie)[0],404)
            self.assertEqual(self.proposal_action(cookie,item,"submit")[0],404)

        status,item,_=self.proposal_action(author,item,"save",title="Đề xuất đã bổ sung mẫu")
        self.assertEqual(status,200)
        self.assertEqual([row["title"] for row in queued(author)],[item["title"]])
        self.assertEqual(queued(pm),[])
        status,item,_=self.proposal_action(author,item,"submit")
        self.assertEqual((status,item["revision"]),(200,2))
        self.assertEqual(queued(author),[])
        self.assertEqual([row["title"] for row in queued(pm)],[item["title"]])
        for cookie in (peer,outside):
            self.assertEqual(queued(cookie),[])

        status,item,_=self.proposal_action(pm,item,"approve",reason="Đủ căn cứ mẫu")
        self.assertEqual(status,200)
        for cookie in (pm,author,peer,outside):
            self.assertEqual(queued(cookie),[])

    def test_proposal_scope_and_separation_of_duties(self):
        pm,worker,outside=[self.login(u) for u in ("pm-a","site-a","site-b")]
        _,p,_=self.proposal(pm)
        _,p,_=self.proposal_action(pm,p,"submit")
        self.assertEqual(self.proposal_action(pm,p,"approve",reason="Không hợp lệ")[0],403)
        self.assertEqual(self.proposal_action(pm,p,"return",reason="Không hợp lệ")[0],403)
        for c in (worker,outside):
            self.assertEqual(self.request("GET","/api/proposals/"+p["id"],cookie=c)[0],404)
            self.assertEqual(self.proposal_action(c,p,"approve",reason="Không hợp lệ")[0],404)
        self.assertEqual(self.request("GET","/api/projects/A/proposals",cookie=outside)[0],404)
        self.assertEqual(self.proposal(outside)[0],404)
        _,w,_=self.proposal(worker)
        self.assertEqual(self.proposal_action(worker,w,"approve",reason="Không hợp lệ")[0],403)

    def test_proposal_validates_whole_dong_and_versions(self):
        worker=self.login("site-a")
        for amount in (0,-2,True,1.5,"100",1_000_000_000_000):
            with self.subTest(amount=amount):
                self.assertEqual(self.proposal(worker,amount_vnd=amount)[0],400)
        _,p,_=self.proposal(worker)
        self.assertEqual(self.proposal_action(worker,p,"submit",amount_vnd=1.5)[0],400)
        self.assertEqual(self.proposal_action(worker,p,"submit",version=True)[0],400)
        self.assertEqual(self.proposal_action(worker,p,"submit",version=999)[0],409)
        self.assertEqual(self.proposal_action(worker,p,["submit"])[0],400)

    def test_only_one_of_two_concurrent_proposal_decisions(self):
        pm,worker=self.login("pm-a"),self.login("site-a")
        _,p,_=self.proposal(worker)
        _,p,_=self.proposal_action(worker,p,"submit")
        barrier=threading.Barrier(2)
        def decide(action):
            barrier.wait(timeout=3)
            return self.proposal_action(pm,p,action,reason="Quyết định thử")[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(decide,["approve","return"])),[200,409])
        self.assertEqual(self.proposal_action(pm,p,"approve",reason="Thử lại")[0],409)
        self.assertEqual(P.init(self.path),{})
        with P.Sandbox(self.path) as other:
            t=threading.Thread(target=other.serve_forever,daemon=True)
            t.start()
            try:
                port=other.server_port
                _,result,_=self.request("GET","/api/proposals/"+p["id"],cookie=pm,port=port)
                self.assertIn(result["state"],("approved","returned"))
                self.assertEqual(len(result["history"]),1)
                self.assertEqual(result["history"][0]["outcome"],result["state"])
            finally:
                other.shutdown()
                t.join(timeout=3)

    def finance_setup(self, name):
        pm,worker=self.login("pm-a"),self.login("site-a")
        _,p,_=self.proposal(worker,title=name)
        _,supplier,_=self.request("POST","/api/projects/A/suppliers",{"name":name+" NCC giả"},pm)
        return pm,worker,p,supplier

    def finance_approve(self, pm, worker, item):
        _,submitted,_=self.proposal_action(worker,item,"submit")
        result=self.proposal_action(pm,submitted,"approve",reason="Đồng ý thử")
        self.assertEqual(result[0],200)
        return result[1]

    def obligation(self, cookie, item, vendor, **changes):
        return self.request("POST","/api/projects/A/finance",{
            "proposal":item["id"],"revision":item["revision"],"supplier":vendor["id"],**changes
        },cookie)

    def payment(self, cookie, oid, voucher, amount):
        return self.request("POST",f"/api/projects/A/finance/{oid}/payments",{
            "voucher":voucher,"amount_vnd":amount
        },cookie)

    def test_finance_approving_does_not_book_then_reconcile_and_reopen(self):
        pm,worker,item,supplier=self.finance_setup("Đối soát 01")
        self.assertEqual(self.obligation(pm,item,supplier,revision=1)[0],409)
        approved=self.finance_approve(pm,worker,item)
        before=self.finance_book(pm)
        self.assertIn(approved["id"],[x["id"] for x in before["eligible"]])
        self.assertNotIn(approved["id"],[x["proposal"] for x in before["obligations"]])
        self.assertEqual(self.obligation(pm,approved,supplier,revision=2)[0],409)
        status,o,_=self.obligation(pm,approved,supplier,amount_vnd=5)
        self.assertEqual((status,o["amount_vnd"],o["paid_vnd"],o["balance_vnd"]),(201,900000,0,900000))
        self.assertEqual(self.obligation(pm,approved,supplier)[0],409)
        status,partial,_=self.payment(pm,o["id"],"KT-517-A",400000)
        self.assertEqual((status,partial["paid_vnd"],partial["balance_vnd"]),(201,400000,500000))
        self.assertEqual(self.payment(pm,o["id"],"kt-517-a",100)[0],409)
        self.assertEqual(self.payment(pm,o["id"],"KT-517-B",500001)[0],409)
        status,paid,_=self.payment(pm,o["id"],"KT-517-B",500000)
        self.assertEqual((status,paid["paid_vnd"],paid["balance_vnd"]),(201,900000,0))
        with P.Sandbox(self.path) as other:
            t=threading.Thread(target=other.serve_forever,daemon=True)
            t.start()
            try:
                port=other.server_port
                book=self.finance_book(pm,port)
                saved=next(x for x in book["obligations"] if x["id"]==o["id"])
                records=[x for x in book["vouchers"] if x["obligation"]==o["id"]]
                self.assertEqual((saved["paid_vnd"],saved["balance_vnd"]),(900000,0))
                self.assertEqual(sorted((x["voucher"],x["amount_vnd"]) for x in records),
                                 [("KT-517-A",400000),("KT-517-B",500000)])
            finally:
                other.shutdown()
                t.join(timeout=3)

    def test_finance_authorization_and_project_scoped_supplier(self):
        pm,worker,item,supplier=self.finance_setup("Đối soát 02")
        outside=self.login("site-b")
        approved=self.finance_approve(pm,worker,item)
        self.assertEqual(self.request("GET","/api/projects/A/finance",cookie=worker)[0],403)
        self.assertEqual(self.request("POST","/api/projects/A/suppliers",{"name":"Thử quyền"},worker)[0],403)
        self.assertEqual(self.request("GET","/api/projects/A/suppliers",cookie=outside)[0],404)
        self.assertEqual(self.obligation(worker,approved,supplier)[0],403)
        self.assertEqual(self.obligation(outside,approved,supplier)[0],404)
        with closing(P.db(self.path)) as con, con:
            con.execute("INSERT INTO suppliers VALUES('B',?,?)",("b"*24,"NCC B giả"))
        self.assertEqual(self.obligation(pm,approved,supplier,supplier="b"*24)[0],400)
        _,o,_=self.obligation(pm,approved,supplier)
        self.assertEqual(self.payment(worker,o["id"],"KT-518",200)[0],403)
        self.assertEqual(self.payment(outside,o["id"],"KT-518",200)[0],404)
        self.assertEqual(self.payment(pm,o["id"],"KT-518",1.5)[0],400)

    def test_finance_two_writes_cannot_overpay(self):
        pm,worker,item,supplier=self.finance_setup("Đối soát 03")
        approved=self.finance_approve(pm,worker,item)
        _,o,_=self.obligation(pm,approved,supplier)
        barrier=threading.Barrier(2)
        def pay(voucher):
            barrier.wait(timeout=3)
            return self.payment(pm,o["id"],voucher,600000)[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(pay,["KT-519-A","KT-519-B"])),[201,409])
        book=self.finance_book(pm)
        stored=next(x for x in book["obligations"] if x["id"]==o["id"])
        self.assertEqual((stored["paid_vnd"],stored["balance_vnd"]),(600000,300000))
        self.assertEqual(len([x for x in book["vouchers"] if x["obligation"]==o["id"]]),1)

    def test_travel_is_nonfinancial_and_private(self):
        pm,w,b=[self.login(u) for u in ("pm-a","site-a","site-b")]
        url="/api/projects/A/travel"
        data={"title":"Khảo sát giả","purpose":"Kiểm tra hiện trường giả","due":"2027-01-03"}
        self.assertEqual(self.request("POST",url,{**data,"amount_vnd":1},w)[0],400)
        status,t,_=self.request("POST",url,data,w)
        self.assertEqual(status,201)
        tid=t["id"]
        path="/api/travel/"+tid
        ok={"outcome":"approved","reason":"Phù hợp kế hoạch"}
        self.assertEqual(self.request("GET",path,cookie=b)[0],404)
        self.assertEqual(self.request("GET",url,cookie=b)[0],404)
        self.assertEqual(self.request("PATCH",path,ok,b)[0],404)
        self.assertEqual(self.request("PATCH",path,ok,w)[0],403)
        _,own,_=self.request("POST",url,data,pm)
        self.assertEqual(self.request("PATCH","/api/travel/"+own["id"],ok,pm)[0],403)
        self.assertIn(tid,[r["id"] for r in self.collection("/api/inbox",pm)])
        self.assertEqual(self.request("PATCH",path,{"outcome":"approved","reason":""},pm)[0],400)
        self.assertEqual(self.request("PATCH",path,ok,pm)[1]["state"],"approved")
        self.assertEqual(self.request("PATCH",path,ok,pm)[0],409)
        self.assertEqual(self.request("GET",path,cookie=w)[1]["reason"],ok["reason"])
        self.assertNotIn(tid,[r["id"] for r in self.collection("/api/inbox",pm)])
        self.assertEqual(self.request("POST","/api/projects/A/finance",{
            "proposal":tid,"revision":1,"supplier":"a"*24},pm)[0],404)

    def test_correspondence_and_personal_inbox(self):
        pm,w,b=[self.login(u) for u in ("pm-a","site-a","site-b")]
        url="/api/projects/A/correspondence"
        data={"title":"Công văn thử","due":"2027-01-02","assignee":"site-a"}
        self.assertEqual(self.request("POST",url,data,w)[0],403)
        self.assertEqual(self.request("POST",url,{**data,"assignee":"site-b"},pm)[0],400)
        status,c,_=self.request("POST",url,data,pm)
        self.assertEqual(status,201)
        path="/api/correspondence/"+c["id"]
        self.assertEqual(self.request("GET",path,cookie=b)[0],404)
        self.assertEqual(self.request("GET",path,cookie=w)[0],200)
        self.assertEqual(self.request("PATCH",path,{"action":"process"},pm)[0],403)
        _,task,_=self.assign(pm,due="2027-01-03")
        _,p,_=self.proposal(w,title="Đề xuất thử inbox")
        _,p,_=self.proposal_action(w,p,"submit")
        ids={task["id"],p["id"],c["id"]}
        def queue(cookie):
            return [x["id"] for x in self.collection("/api/inbox",cookie) if x["id"] in ids]
        self.assertEqual(queue(w),[c["id"],task["id"]])
        self.assertEqual(queue(pm),[p["id"]])
        self.assertEqual(queue(b),[])
        completed=self.request("PATCH",path,{"action":"process"},w)[1]
        self.assertIsInstance(completed["processed_at"],int)
        self.assertEqual(self.request("PATCH",path,{"action":"process"},w)[1]["processed_at"],completed["processed_at"])
        self.assertEqual(queue(w),[task["id"]])
        self.assertEqual(self.request("PATCH","/api/tasks/"+task["id"],{"status":"done","version":1},w)[0],200)
        self.assertEqual(queue(w),[])

    def commercial_fields(self,kind):
        return {"kind":kind,"title":"Hồ sơ mẫu "+kind,"due":"2027-04-12","basis":"MAU-HD-GOC",
                "reference":"MAU-BAN-A","content":"Phạm vi mẫu A","period":"MAU-KY-01",
                "amount_vnd":300}

    def test_incomplete_commercial_body_does_not_hold_database_write_lock(self):
        author,outside=self.login("site-a"),self.login("site-b")
        path="/api/projects/A/commercial"
        self.assertEqual(self.request("POST",path,{},outside)[0],404)
        self.assertEqual(self.request("POST",path,{})[0],401)
        body=json.dumps(self.commercial_fields("contract")).encode()
        reading_body=threading.Event()

        class ProbeHandler(P.Handler):
            def read_json(self):
                if self.path==path:
                    reading_body.set()
                return super().read_json()

        with P.Sandbox(self.path) as other:
            other.RequestHandlerClass=ProbeHandler
            thread=threading.Thread(target=other.serve_forever,daemon=True)
            thread.start()
            try:
                with socket.create_connection(("127.0.0.1",other.server_port),timeout=2) as client:
                    headers=(f"POST {path} HTTP/1.0\r\nHost: 127.0.0.1:{other.server_port}\r\n"
                             f"Cookie: {author}\r\nContent-Type: application/json\r\n"
                             f"Content-Length: {len(body)}\r\n\r\n").encode()
                    client.sendall(headers+body[:1])
                    self.assertTrue(reading_body.wait(timeout=2))
                    lock_error=None
                    try:
                        with closing(sqlite3.connect(self.path,timeout=.2)) as writer, writer:
                            writer.execute("BEGIN IMMEDIATE")
                            writer.execute("UPDATE projects SET name=name WHERE id='B'")
                    except sqlite3.OperationalError as exc:
                        lock_error=str(exc)
                    finally:
                        # Finish the one bounded slow-body request even if the assertion will fail.
                        client.sendall(body[1:])
                    response=http.client.HTTPResponse(client)
                    response.begin()
                    result=json.loads(response.read())
                    self.assertIsNone(lock_error,"Incomplete body blocked an unrelated write: "+str(lock_error))
                    self.assertEqual((response.status,result["state"]),(201,"review"))
                    self.assertEqual(result["history"][0]["reference"],"MAU-BAN-A")
            finally:
                other.shutdown()
                thread.join(timeout=3)

    def test_input_validation_and_api_only_entry_point(self):
        # Current main serves the pilot API-only: the legacy static entry point
        # must answer as JSON 404/401 instead of serving HTML/JS/CSS.
        manager=self.login("pm-a")
        status,body,headers=self.request("GET","/",cookie=manager)
        self.assertEqual(status,404)
        self.assertEqual(headers["Content-Type"],"application/json; charset=utf-8")
        self.assertIn("error",body)
        self.assertIn("frame-ancestors 'none'",headers["Content-Security-Policy"])
        for path in ("/ui.js","/ui.css","/planning.js"):
            self.assertEqual(self.request("GET",path,cookie=manager)[0],404)
            self.assertEqual(self.request("GET",path)[0],401)
        self.assertEqual(self.assign(manager,due="2026-02-30")[0],400)
        self.assertEqual(self.request("POST","/api/logout",{},manager,{"Origin":"https://example.com"})[0],403)
        self.assertEqual(self.request("POST","/api/logout",{},manager,{"Content-Type":"text/plain"})[0],415)

if __name__=="__main__":
    unittest.main()
