"""Loopback-only construction CRM sandbox. Synthetic data only."""
import argparse
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import commercial
import read_pages
from payment_flow import INITIAL_STATE, ROLE_FOR_STATE, TransitionError, transition

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT NOT NULL, salt BLOB NOT NULL, secret BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members(project TEXT REFERENCES projects(id), user TEXT REFERENCES users(id),
 role TEXT NOT NULL CHECK(role IN ('manager','worker')), active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)), PRIMARY KEY(project,user));
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
 title TEXT NOT NULL, scope TEXT NOT NULL, acceptance TEXT NOT NULL, due TEXT NOT NULL, assignee TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('todo','doing','blocked','done')), version INTEGER NOT NULL CHECK(version>0),
 FOREIGN KEY(project,assignee) REFERENCES members(project,user));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
 task TEXT NOT NULL REFERENCES tasks(id), actor TEXT NOT NULL REFERENCES users(id), action TEXT NOT NULL,
 old_status TEXT, new_status TEXT NOT NULL, version INTEGER NOT NULL, at INTEGER NOT NULL, UNIQUE(task,version));
CREATE TABLE IF NOT EXISTS sessions(token BLOB PRIMARY KEY, user TEXT NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS tasks_project ON tasks(project,due);
CREATE INDEX IF NOT EXISTS tasks_due_page ON tasks(project,due,id);
CREATE INDEX IF NOT EXISTS audit_project ON audit(project,id);
CREATE TABLE IF NOT EXISTS proposals(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL,
 title TEXT NOT NULL, justification TEXT NOT NULL, amount_vnd INTEGER NOT NULL CHECK(amount_vnd BETWEEN 1 AND 999999999999),
 state TEXT NOT NULL CHECK(state IN ('draft','submitted','returned','approved')), version INTEGER NOT NULL CHECK(version>0),
 revision INTEGER NOT NULL CHECK(revision>=0), FOREIGN KEY(project,author) REFERENCES members(project,user));
CREATE INDEX IF NOT EXISTS proposals_project ON proposals(project,author,id);
CREATE TABLE IF NOT EXISTS proposal_revisions(
 proposal TEXT NOT NULL REFERENCES proposals(id), revision INTEGER NOT NULL CHECK(revision>0),
 title TEXT NOT NULL, justification TEXT NOT NULL, amount_vnd INTEGER NOT NULL,
 submitted_at INTEGER NOT NULL, PRIMARY KEY(proposal,revision));
CREATE TABLE IF NOT EXISTS proposal_decisions(
 proposal TEXT NOT NULL, revision INTEGER NOT NULL, reviewer TEXT NOT NULL REFERENCES users(id),
 outcome TEXT NOT NULL CHECK(outcome IN ('returned','approved')), reason TEXT NOT NULL,
 decided_at INTEGER NOT NULL, PRIMARY KEY(proposal,revision),
 FOREIGN KEY(proposal,revision) REFERENCES proposal_revisions(proposal,revision));
CREATE TABLE IF NOT EXISTS suppliers(
 project TEXT NOT NULL REFERENCES projects(id), id TEXT NOT NULL, name TEXT NOT NULL,
 PRIMARY KEY(project,id), UNIQUE(project,name));
CREATE TABLE IF NOT EXISTS obligations(
 project TEXT NOT NULL, id TEXT NOT NULL, proposal TEXT NOT NULL UNIQUE, revision INTEGER NOT NULL,
 supplier TEXT NOT NULL, amount_vnd INTEGER NOT NULL CHECK(amount_vnd BETWEEN 1 AND 999999999999),
 actor TEXT NOT NULL REFERENCES users(id), at INTEGER NOT NULL, PRIMARY KEY(project,id),
 FOREIGN KEY(project,supplier) REFERENCES suppliers(project,id),
 FOREIGN KEY(proposal,revision) REFERENCES proposal_decisions(proposal,revision));
CREATE TABLE IF NOT EXISTS payment_records(
 project TEXT NOT NULL, obligation TEXT NOT NULL, voucher TEXT NOT NULL,
 amount_vnd INTEGER NOT NULL CHECK(amount_vnd BETWEEN 1 AND 999999999999),
 actor TEXT NOT NULL REFERENCES users(id), at INTEGER NOT NULL, PRIMARY KEY(project,voucher),
 FOREIGN KEY(project,obligation) REFERENCES obligations(project,id));
CREATE INDEX IF NOT EXISTS payments_obligation ON payment_records(project,obligation);
CREATE INDEX IF NOT EXISTS payment_voucher_page ON payment_records(project,obligation,at DESC,voucher);
CREATE TABLE IF NOT EXISTS travel_requests(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL, title TEXT NOT NULL,
 purpose TEXT NOT NULL, due TEXT NOT NULL, submitted_at INTEGER NOT NULL,
 FOREIGN KEY(project,author) REFERENCES members(project,user));
CREATE TABLE IF NOT EXISTS travel_decisions(
 request TEXT PRIMARY KEY REFERENCES travel_requests(id), reviewer TEXT NOT NULL REFERENCES users(id),
 outcome TEXT NOT NULL CHECK(outcome IN ('returned','approved')), reason TEXT NOT NULL, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS correspondence(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, title TEXT NOT NULL, due TEXT NOT NULL,
 assignee TEXT NOT NULL, assigned_by TEXT NOT NULL, assigned_at INTEGER NOT NULL,
 processed_at INTEGER, FOREIGN KEY(project,assignee) REFERENCES members(project,user),
 FOREIGN KEY(project,assigned_by) REFERENCES members(project,user));
CREATE INDEX IF NOT EXISTS travel_project ON travel_requests(project,author,due);
CREATE INDEX IF NOT EXISTS correspondence_project ON correspondence(project,assignee,due);
CREATE TABLE IF NOT EXISTS intake_samples(
 project TEXT NOT NULL REFERENCES projects(id), ordinal INTEGER NOT NULL CHECK(ordinal BETWEEN 1 AND 50),
 kind TEXT NOT NULL CHECK(kind IN ('settlement','contract','technical','advance','payment')),
 observed_state TEXT NOT NULL CHECK(observed_state IN ('approved','completed','cancelled','rejected')),
 PRIMARY KEY(project,ordinal));
CREATE TABLE IF NOT EXISTS technical_cases(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL, title TEXT NOT NULL,
 category TEXT NOT NULL CHECK(category IN ('drawing','inspection','acceptance','handover')),
 due TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0), version INTEGER NOT NULL CHECK(version>0),
 state TEXT NOT NULL CHECK(state IN ('submitted','returned','approved')),
 FOREIGN KEY(project,author) REFERENCES members(project,user));
CREATE INDEX IF NOT EXISTS technical_cases_project ON technical_cases(project,state,due);
CREATE INDEX IF NOT EXISTS technical_due_page ON technical_cases(project,due,id);
CREATE TABLE IF NOT EXISTS technical_revisions(
 dossier TEXT NOT NULL REFERENCES technical_cases(id), revision INTEGER NOT NULL CHECK(revision>0),
 reference TEXT NOT NULL, scope TEXT NOT NULL, evidence TEXT NOT NULL, submitted_at INTEGER NOT NULL,
 PRIMARY KEY(dossier,revision));
CREATE TABLE IF NOT EXISTS technical_decisions(
 dossier TEXT NOT NULL, revision INTEGER NOT NULL, reviewer TEXT NOT NULL REFERENCES users(id),
 outcome TEXT NOT NULL CHECK(outcome IN ('returned','approved')), reason TEXT NOT NULL, at INTEGER NOT NULL,
 PRIMARY KEY(dossier,revision), FOREIGN KEY(dossier,revision) REFERENCES technical_revisions(dossier,revision));
CREATE TRIGGER IF NOT EXISTS technical_revision_no_update BEFORE UPDATE ON technical_revisions
 BEGIN SELECT RAISE(ABORT,'Technical revision is immutable'); END;
CREATE TRIGGER IF NOT EXISTS technical_revision_no_delete BEFORE DELETE ON technical_revisions
 BEGIN SELECT RAISE(ABORT,'Technical revision is immutable'); END;
CREATE TRIGGER IF NOT EXISTS technical_decision_no_update BEFORE UPDATE ON technical_decisions
 BEGIN SELECT RAISE(ABORT,'Technical decision is immutable'); END;
CREATE TRIGGER IF NOT EXISTS technical_decision_no_delete BEFORE DELETE ON technical_decisions
 BEGIN SELECT RAISE(ABORT,'Technical decision is immutable'); END;
CREATE TABLE IF NOT EXISTS payment_roles(
  project TEXT NOT NULL,user TEXT NOT NULL,role TEXT NOT NULL CHECK(role IN
  ('technical_reviewer','finance_reviewer','final_approver','completion_recorder')),
  PRIMARY KEY(project,user,role),FOREIGN KEY(project,user) REFERENCES members(project,user));
CREATE TABLE IF NOT EXISTS payment_cases(
  id TEXT PRIMARY KEY,project TEXT NOT NULL,author TEXT NOT NULL,title TEXT NOT NULL,
  invoice_ref TEXT NOT NULL,period_ref TEXT NOT NULL,due TEXT NOT NULL,submitted_at INTEGER NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('technical_review','finance_review','approval','approved',
  'completed','returned','rejected','cancelled')),version INTEGER NOT NULL CHECK(version>0),
  FOREIGN KEY(project,author) REFERENCES members(project,user));
CREATE INDEX IF NOT EXISTS payment_cases_project ON payment_cases(project,state,due);
CREATE INDEX IF NOT EXISTS payment_cases_due_page ON payment_cases(project,due,id);
CREATE TABLE IF NOT EXISTS payment_case_events(
  claim TEXT NOT NULL REFERENCES payment_cases(id),version INTEGER NOT NULL,actor TEXT NOT NULL REFERENCES users(id),
  old_state TEXT,new_state TEXT NOT NULL,reason TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(claim,version));
CREATE INDEX IF NOT EXISTS payment_case_actors ON payment_case_events(claim,actor);
CREATE TRIGGER IF NOT EXISTS payment_case_event_no_update BEFORE UPDATE ON payment_case_events
  BEGIN SELECT RAISE(ABORT,'Payment case event is immutable'); END;
CREATE TRIGGER IF NOT EXISTS payment_case_event_no_delete BEFORE DELETE ON payment_case_events
  BEGIN SELECT RAISE(ABORT,'Payment case event is immutable'); END;
CREATE TRIGGER IF NOT EXISTS revision_no_update BEFORE UPDATE ON proposal_revisions
 BEGIN SELECT RAISE(ABORT,'Submitted revision is immutable'); END;
CREATE TRIGGER IF NOT EXISTS revision_no_delete BEFORE DELETE ON proposal_revisions
 BEGIN SELECT RAISE(ABORT,'Submitted revision is immutable'); END;
CREATE TRIGGER IF NOT EXISTS decision_no_update BEFORE UPDATE ON proposal_decisions
 BEGIN SELECT RAISE(ABORT,'Decision is immutable'); END;
CREATE TRIGGER IF NOT EXISTS decision_no_delete BEFORE DELETE ON proposal_decisions
 BEGIN SELECT RAISE(ABORT,'Decision is immutable'); END;

"""
DEMO_USERS = {"pm-a":"Quản lý A","site-a":"Hiện trường A","site-b":"Hiện trường B","finance-a":"Rà soát tài chính A",
              "director-a":"Người duyệt cuối A","archive-a":"Người ghi hoàn thành A"}
STATES = {"todo","doing","blocked","done"}
LIFETIME = 3600
# Slice contract: pilot is API-only; no M0 site/ copy is shipped.
# There are no static assets to serve, so every non-API GET must 404 as JSON.
ASSETS = {}

def vietnam_today():
    return datetime.now(timezone(timedelta(hours=7))).date().isoformat()

def db(path):
    con=sqlite3.connect(path, timeout=5)
    con.row_factory=sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.create_function("search_fold",1,read_pages.folded,deterministic=True)
    ensure_members_active(con)
    return con

def ensure_members_active(con):
    # Disposable rebuild: existing pilot files created before the active flag
    # keep their rows; new files get the flag from SCHEMA. Revocation is a
    # soft update (active=0) so history survives while reads/writes deny.
    try:
        cols={r["name"] for r in con.execute("PRAGMA table_info(members)")}
    except sqlite3.OperationalError:
        return
    if cols and "active" not in cols:
        con.execute("ALTER TABLE members ADD COLUMN active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))")
        con.execute("UPDATE members SET active=1 WHERE active IS NULL")

def digest(password,salt):
    return hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1)

def init(path):
    with closing(db(path)) as con, con:
        con.executescript(SCHEMA + commercial.SCHEMA)
        ensure_members_active(con)
        if con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return {}
        creds = {u: secrets.token_urlsafe(21) for u in DEMO_USERS}
        for u,p in creds.items():
            salt=secrets.token_bytes(16)
            con.execute("INSERT INTO users VALUES (?,?,?,?)",(u,DEMO_USERS[u],salt,digest(p,salt)))
        con.executemany("INSERT INTO projects VALUES(?,?)",[("A","Công trường mẫu A"),("B","Công trường mẫu B")])
        con.executemany("INSERT INTO members(project,user,role) VALUES(?,?,?)",[("A","pm-a","manager"),("A","site-a","worker"),("B","site-b","worker"),
                           ("A","finance-a","worker"),("A","director-a","worker"),("A","archive-a","worker")])
        con.executemany("INSERT INTO payment_roles VALUES(?,?,?)",[("A","pm-a","technical_reviewer"),
                           ("A","finance-a","finance_reviewer"),("A","director-a","final_approver"),
                           ("A","archive-a","completion_recorder")])
        return creds

class Denied(Exception):
    def __init__(self,status,message):
        self.status=status
        self.message=message

def bad(message="Thông tin không hợp lệ."):
    raise Denied(400,message)

def not_found():
    raise Denied(404,"Không tìm thấy trong phạm vi được cấp.")

def member(con, uid, project):
    role=con.execute("SELECT role FROM members WHERE user=? AND project=? AND active=1",(uid,project)).fetchone()
    if role is None:
        not_found()
    return role["role"]

def text_value(obj, key, limit):
    v=obj.get(key)
    if not isinstance(v,str) or not v.strip() or len(v.strip())>limit or "\x00" in v:
        bad(f"Trường {key} thiếu hoặc vượt giới hạn.")
    return v.strip()

def due_date(value):
    try:
        return isinstance(value,str) and date.fromisoformat(value).isoformat()==value
    except ValueError:
        return False

def record(con, task, uid, action, old=None):
    con.execute("INSERT INTO audit(project,task,actor,action,old_status,new_status,version,at) VALUES(?,?,?,?,?,?,?,?)",
                (task["project"],task["id"],uid,action,old,task["status"],task["version"],int(time.time())))

def positive_vnd(data):
    amount=data.get("amount_vnd")
    if type(amount) is not int or not 1<=amount<=999_999_999_999:
        bad("Số tiền phải là số nguyên dương (đồng).")
    return amount

def proposal_fields(data):
    return text_value(data,"title",150),text_value(data,"justification",2000),positive_vnd(data)

def finance_view(con,project,obligation=None):
    args=(project,) if obligation is None else (project,obligation)
    rows=con.execute("""
        SELECT o.*,s.name AS supplier_name,r.title,
            COALESCE((SELECT SUM(p.amount_vnd) FROM payment_records p
                      WHERE p.project=o.project AND p.obligation=o.id),0) AS paid_vnd
        FROM obligations o JOIN suppliers s ON s.project=o.project AND s.id=o.supplier
        JOIN proposal_revisions r USING(proposal,revision)
        WHERE o.project=?""" + ("" if obligation is None else " AND o.id=?") + " ORDER BY o.at DESC,o.id",
        args)
    return [{**r,"balance_vnd":r["amount_vnd"]-r["paid_vnd"]} for r in rows]

def require_manager(con,uid,project):
    if member(con,uid,project)!="manager":
        raise Denied(403,"Chỉ quản lý dự án được ghi nhận và đối soát tiền trong sandbox.")


def proposal_history(con, rid, page):
    return page.select(con,"""
        SELECT r.revision,r.title,r.justification,r.amount_vnd,r.submitted_at,
               d.reviewer,d.outcome,d.reason,d.decided_at
        FROM proposal_revisions r LEFT JOIN proposal_decisions d USING(proposal,revision)
        WHERE r.proposal=?
    """,(rid,),(("revision",True),))

def proposal_view(con,row,uid,key=None):
    page=read_pages.Page({},uid,"/api/proposals/"+row["id"]+"/history",key,allowed=())
    return {**row,**read_pages.history_fields(proposal_history(con,row["id"],page))}

def proposal_change(con,row,role,uid,data,key=None):
    action=data.get("action")
    if not isinstance(action,str) or action not in ("save","submit","return","approve"):
        bad("Hành động không hợp lệ.")
    decision=action in ("return","approve")
    if decision:
        if role!="manager" or row["author"]==uid:
            raise Denied(403,"Phải do quản lý khác người lập quyết định.")
    elif row["author"]!=uid:
        raise Denied(403,"Chỉ người lập được sửa hoặc gửi đề xuất.")
    version=data.get("version")
    if type(version) is not int or version<1:
        bad("Phiên bản không hợp lệ.")
    if version!=row["version"]:
        raise Denied(409,"Đề xuất vừa thay đổi. Hãy tải lại.")
    if row["state"] not in (("submitted",) if decision else ("draft","returned")):
        raise Denied(409,"Trạng thái hiện tại không cho phép thao tác này.")

    pid=row["id"]
    title,why,amount=row["title"],row["justification"],row["amount_vnd"]
    state,revision=row["state"],row["revision"]
    now=int(time.time())
    if decision:
        reason=text_value(data,"reason",1000)
        state="approved" if action=="approve" else "returned"
        con.execute("INSERT INTO proposal_decisions VALUES(?,?,?,?,?,?)",(pid,revision,uid,state,reason,now))
    else:
        title,why,amount=proposal_fields(data)
        if action=="submit":
            revision+=1
            state="submitted"
            con.execute("INSERT INTO proposal_revisions VALUES(?,?,?,?,?,?)",(pid,revision,title,why,amount,now))
    con.execute("""UPDATE proposals SET title=?,justification=?,amount_vnd=?,state=?,version=?,revision=? WHERE id=?""",
                (title,why,amount,state,version+1,revision,pid))
    return proposal_view(con,con.execute("SELECT * FROM proposals WHERE id=?",(pid,)).fetchone(),uid,key)

INBOX_SQL="""
        SELECT 'task' AS kind,id,project,title,due FROM tasks
        WHERE assignee=:uid AND status<>'done' AND
            EXISTS(SELECT 1 FROM members WHERE project=tasks.project AND user=:uid AND active=1)
        UNION ALL
        SELECT 'correspondence',id,project,title,due FROM correspondence
        WHERE assignee=:uid AND processed_at IS NULL AND
            EXISTS(SELECT 1 FROM members WHERE project=correspondence.project AND user=:uid AND active=1)
        UNION ALL
        SELECT 'travel',id,project,title,due FROM travel_requests
        WHERE author<>:uid AND EXISTS(SELECT 1 FROM members WHERE project=travel_requests.project
            AND user=:uid AND role='manager' AND active=1) AND
            NOT EXISTS(SELECT 1 FROM travel_decisions WHERE request=travel_requests.id)
        UNION ALL
        SELECT 'payment_case',id,project,title,due FROM payment_cases p
        WHERE p.author<>:uid AND NOT EXISTS(SELECT 1 FROM payment_case_events e WHERE e.claim=p.id AND e.actor=:uid) AND
            EXISTS(SELECT 1 FROM payment_roles r WHERE r.project=p.project AND r.user=:uid AND r.role=
                CASE p.state WHEN 'technical_review' THEN 'technical_reviewer' WHEN 'finance_review' THEN 'finance_reviewer'
                WHEN 'approval' THEN 'final_approver' WHEN 'approved' THEN 'completion_recorder' END)
            AND EXISTS(SELECT 1 FROM members WHERE project=p.project AND user=:uid AND active=1)
        UNION ALL
        SELECT 'technical',id,project,title,due FROM technical_cases t
        WHERE (t.author<>:uid AND t.state='submitted' AND EXISTS(SELECT 1 FROM members
               WHERE project=t.project AND user=:uid AND role='manager' AND active=1))
           OR (t.author=:uid AND t.state='returned' AND EXISTS(SELECT 1 FROM members
               WHERE project=t.project AND user=:uid AND active=1))
        UNION ALL
        SELECT 'proposal',id,project,title,NULL FROM proposals
        WHERE (author<>:uid AND state='submitted' AND EXISTS(SELECT 1 FROM members
               WHERE project=proposals.project AND user=:uid AND role='manager' AND active=1))
           OR (author=:uid AND state='returned' AND EXISTS(SELECT 1 FROM members
               WHERE project=proposals.project AND user=:uid AND active=1))
    """+" UNION ALL "+commercial.INBOX_SQL

def inbox(con,uid,page,today):
    # All sources have one visibility/action predicate and one shared live snapshot.
    union=INBOX_SQL.replace(":uid","?")
    base="""SELECT i.*,p.name AS project_name,
        CASE i.kind WHEN 'task' THEN 'Công việc' WHEN 'correspondence' THEN 'Công văn'
          WHEN 'travel' THEN 'Đơn công tác' WHEN 'payment_case' THEN 'Hồ sơ thanh toán'
          WHEN 'technical' THEN 'Hồ sơ kỹ thuật' WHEN 'proposal' THEN 'Đề xuất vật tư'
          WHEN 'contract' THEN 'Hợp đồng/dự toán' WHEN 'advance' THEN 'Tạm ứng'
          WHEN 'settlement' THEN 'Quyết toán/hóa đơn' END AS _cursor_label,
        CASE WHEN i.due IS NULL THEN 1 ELSE 0 END AS _cursor_undated,
        COALESCE(i.due,'') AS _cursor_due
        FROM ("""+union+") i JOIN projects p ON p.id=i.project"
    args=(uid,)*INBOX_SQL.count(":uid")
    conditions=[]
    filtered=[]
    if page.q:
        conditions.append("instr(search_fold(title || ' ' || _cursor_label || ' ' || project_name || ' ' || project),?)>0")
        filtered.append(read_pages.folded(page.q))
    if page.due=="undated":
        conditions.append("due IS NULL")
    elif page.due=="overdue":
        conditions.append("due<?")
        filtered.append(today)
    elif page.due=="today":
        conditions.append("due=?")
        filtered.append(today)
    elif page.due=="week":
        conditions.append("due>=? AND due<?")
        filtered.extend((today,(date.fromisoformat(today)+timedelta(days=7)).isoformat()))
    condition=" AND ".join(conditions) or "1"
    counts=con.execute("WITH inbox AS ("+base+") SELECT COUNT(*) AS total,"
                       "COALESCE(SUM(due<?),0) AS overdue,COALESCE(SUM(due=?),0) AS today,"
                       "COALESCE(SUM(CASE WHEN "+condition+" THEN 1 ELSE 0 END),0) AS matched FROM inbox",
                       (*args,today,today,*filtered)).fetchone()
    result=page.select(con,"SELECT * FROM ("+base+") WHERE "+condition,(*args,*filtered),
                       (("_cursor_undated",False),("_cursor_due",False),("kind",False),("id",False)))
    result.update(summary={key:counts[key] for key in ("total","overdue","today")},
                  matched=counts["matched"],business_date=today)
    return result

def case_roles(con,project,uid):
    return {r["role"] for r in con.execute("SELECT r.role FROM payment_roles r JOIN members m ON m.project=r.project AND m.user=r.user AND m.active=1 WHERE r.project=? AND r.user=?",(project,uid))}

def case_history(con,cid,page):
    return page.select(con,"""
        SELECT version,actor,old_state,new_state,reason,at FROM payment_case_events
        WHERE claim=?
    """,(cid,),(("version",False),))

def case_actions(data,uid,roles,acted):
    state=data["state"]
    available=ROLE_FOR_STATE.get(state) in roles and not acted and uid!=data["author"]
    data["actions"]=(["advance"]+(["return"] if state!="approved" else [])+
                     (["reject"] if state=="approval" else [])) if available else (
                     ["cancel"] if state==INITIAL_STATE and uid==data["author"] else [])
    return data

def case_view(con,row,uid,key=None):
    data=dict(row)
    # Separation of duties checks all events, independently of the displayed page.
    acted=con.execute("SELECT 1 FROM payment_case_events WHERE claim=? AND actor=? LIMIT 1",(data["id"],uid)).fetchone()
    case_actions(data,uid,case_roles(con,data["project"],uid),acted is not None)
    page=read_pages.Page({},uid,"/api/payment-cases/"+data["id"]+"/history",key,allowed=())
    data.update(read_pages.history_fields(case_history(con,data["id"],page)))
    return data

def sample_ref(data,key):
    ref=text_value(data,key,48)
    if not re.fullmatch(r"MAU-[A-Z0-9_-]{2,44}",ref):
        bad("Dùng mã thử dạng MAU-…, không dùng mã chứng từ thật.")
    return ref

def technical_history(con,rid,page):
    return page.select(con,"""
        SELECT r.revision,r.reference,r.scope,r.evidence,r.submitted_at,d.reviewer,d.outcome,d.reason,d.at AS decided_at
        FROM technical_revisions r LEFT JOIN technical_decisions d USING(dossier,revision)
        WHERE r.dossier=?
    """,(rid,),(("revision",True),))

def technical_actions(data,role,uid):
    data["actions"]=(
        ["return","approve"] if data["author"]!=uid and role=="manager" and data["state"]=="submitted"
        else ["resubmit"] if data["author"]==uid and data["state"]=="returned" else []
    )
    return data

def technical_view(con,row,role,uid,key=None):
    data=technical_actions(dict(row),role,uid)
    page=read_pages.Page({},uid,"/api/technical/"+data["id"]+"/history",key,allowed=())
    data.update(read_pages.history_fields(technical_history(con,data["id"],page)))
    return data

def technical_revision(con,rid,revision,data,now):
    con.execute("INSERT INTO technical_revisions VALUES(?,?,?,?,?,?)",
                (rid,revision,sample_ref(data,"reference"),text_value(data,"scope",1500),
                 text_value(data,"evidence",1500),now))

def collection_view(con,uid,path,params,key,business_date):
    """Read bounded pages with visibility applied before pagination."""
    def page(allowed=("q",),extra_scope=None):
        return read_pages.Page(params,uid,path,key,allowed,extra_scope)
    def searched(p,sql,args,fields,order,transform=None):
        sql,extra=read_pages.search(sql,fields,p.q)
        return p.select(con,sql,(*args,*extra),order,transform)
    if path=="/api/projects":
        p=page()
        return searched(p,"""SELECT p.id,p.name,m.role FROM projects p
            JOIN members m ON m.project=p.id AND m.active=1 WHERE m.user=?""",(uid,),
            ("name","id"),(("id",False),))
    if path=="/api/inbox":
        today=business_date()
        p=page(("q","due"),today)
        con.execute("BEGIN")
        return inbox(con,uid,p,today)
    m=re.fullmatch(r"/api/projects/([A-Z])",path)
    if m:
        if params:
            raise read_pages.Error()
        row=con.execute("""SELECT p.id,p.name,m.role FROM projects p JOIN members m ON m.project=p.id AND m.active=1
            WHERE p.id=? AND m.user=?""",(m[1],uid)).fetchone()
        if row is None:
            not_found()
        return dict(row)
    m=re.fullmatch(r"/api/projects/([A-Z])/finance/([a-f0-9]{24})(/payments)?",path)
    if m:
        project,oid,payments=m.groups()
        # Begin the read txn before the authority lookup so policy and
        # data share one snapshot; a revocation/demotion just before
        # BEGIN must not read with stale authority.
        con.execute("BEGIN")
        require_manager(con,uid,project)
        if not payments:
            if params:
                raise read_pages.Error()
            rows=finance_view(con,project,oid)
            if not rows:
                not_found()
            return rows[0]
        if con.execute("SELECT 1 FROM obligations WHERE project=? AND id=?",(project,oid)).fetchone() is None:
            not_found()
        p=page()
        return searched(p,"""SELECT obligation,voucher,amount_vnd,actor,at FROM payment_records
            WHERE project=? AND obligation=?""",(project,oid),("voucher","actor"),
            (("at",True),("voucher",False)))
    m=re.fullmatch(r"/api/projects/([A-Z])/(tasks|members|audit|proposals|technical|payment-cases|travel|correspondence|suppliers|finance|finance/eligible|commercial|acceptance-options|intake-samples)",path)
    if m is None:
        return None
    project,resource=m.groups()
    # Begin the read txn before the authority lookup so policy and data
    # share one snapshot (incl. manager finance/roster reads).
    con.execute("BEGIN")
    role=member(con,uid,project)
    if resource in ("members","audit","suppliers","finance","finance/eligible","intake-samples") and role!="manager":
        raise Denied(403,"Chỉ quản lý dự án có quyền này.")
    p=page()
    # Multi-query summary/role reads share one snapshot within this response.
    dated=(("due",False),("id",False))
    if resource=="tasks":
        return searched(p,"SELECT * FROM tasks WHERE project=?",(project,),
                        ("title","assignee"),dated)
    if resource=="members":
        return searched(p,"""SELECT m.user,u.name FROM members m JOIN users u ON u.id=m.user
            WHERE m.project=? AND m.active=1""",(project,),("name","user"),(("user",False),))
    if resource=="audit":
        return searched(p,"SELECT * FROM audit WHERE project=?",(project,),
                        ("actor","action"),(("id",True),))
    if resource=="proposals":
        sql="""SELECT p.id,p.project,p.author,CASE WHEN p.author=? THEN p.title ELSE r.title END AS title,
            p.state,p.revision,CASE WHEN p.state='submitted' THEN 0 ELSE 1 END AS _cursor_priority,
            p.rowid AS _cursor_rowid FROM proposals p
            LEFT JOIN proposal_revisions r ON r.proposal=p.id AND r.revision=p.revision
            WHERE p.project=? AND (p.author=? OR (?='manager' AND p.state<>'draft'))"""
        return searched(p,sql,(uid,project,uid,role),("title",),
                        (("_cursor_priority",False),("_cursor_rowid",True)))
    if resource=="technical":
        sql="""SELECT t.*,r.reference,r.scope,r.evidence,r.submitted_at,
            d.reviewer,d.outcome,d.reason,d.at AS decided_at
            FROM technical_cases t JOIN technical_revisions r ON r.dossier=t.id AND r.revision=t.revision
            LEFT JOIN technical_decisions d ON d.dossier=t.id AND d.revision=t.revision
            WHERE t.project=? AND (t.author=? OR ?='manager')"""
        def summary(row):
            row["latest"]={"revision":row["revision"],**{name:row.pop(name) for name in
                ("reference","scope","evidence","submitted_at","reviewer","outcome","reason","decided_at")}}
            return technical_actions(row,role,uid)
        return searched(p,sql,(project,uid,role),("title","reference"),dated,summary)
    if resource=="payment-cases":
        roles=case_roles(con,project,uid)
        sql="""SELECT p.*,EXISTS(SELECT 1 FROM payment_case_events e WHERE e.claim=p.id AND e.actor=?) AS acted
            FROM payment_cases p WHERE p.project=? AND (p.author=? OR
                EXISTS(SELECT 1 FROM payment_roles r WHERE r.project=p.project AND r.user=?))"""
        return searched(p,sql,(uid,project,uid,uid),("title","invoice_ref","period_ref"),dated,
                        lambda row:case_actions(row,uid,roles,bool(row.pop("acted"))))
    if resource=="travel":
        return searched(p,"""SELECT t.*,COALESCE(d.outcome,'submitted') AS state,d.reviewer,d.reason,d.at AS decided_at
            FROM travel_requests t LEFT JOIN travel_decisions d ON d.request=t.id
            WHERE t.project=? AND (t.author=? OR ?='manager')""",(project,uid,role),("title",),dated)
    if resource=="correspondence":
        return searched(p,"SELECT * FROM correspondence WHERE project=? AND (assignee=? OR ?='manager')",
                        (project,uid,role),("title","assignee"),dated)
    if resource=="suppliers":
        return searched(p,"SELECT id,name FROM suppliers WHERE project=?",(project,),
                        ("name","id"),(("name",False),("id",False)))
    if resource=="finance/eligible":
        return searched(p,"""SELECT p.id,p.revision,r.title,r.amount_vnd,p.rowid AS _cursor_rowid
            FROM proposals p JOIN proposal_revisions r ON r.proposal=p.id AND r.revision=p.revision
            WHERE p.project=? AND p.state='approved' AND NOT EXISTS
                (SELECT 1 FROM obligations o WHERE o.proposal=p.id)""",(project,),
            ("title","id"),(("_cursor_rowid",True),))
    if resource=="finance":
        # The page restricts obligations, never the allocations used for a balance.
        sql="""SELECT o.*,s.name AS supplier_name,r.title,
            COALESCE((SELECT SUM(p.amount_vnd) FROM payment_records p
              WHERE p.project=o.project AND p.obligation=o.id),0) AS paid_vnd
            FROM obligations o JOIN suppliers s ON s.project=o.project AND s.id=o.supplier
            JOIN proposal_revisions r USING(proposal,revision) WHERE o.project=?"""
        return searched(p,sql,(project,),("title","supplier_name","id"),(("at",True),("id",False)),
                        lambda row:{**row,"balance_vnd":row["amount_vnd"]-row["paid_vnd"]})
    if resource=="commercial":
        return commercial.list_cases(con,project,role,uid,p)
    if resource=="acceptance-options":
        return commercial.accessible_technical(con,project,uid,role,p)
    if resource=="intake-samples":
        return searched(p,"SELECT ordinal,kind,observed_state FROM intake_samples WHERE project=?",
                        (project,),("kind","observed_state"),(("ordinal",False),))

def history_view(con,uid,path,params,key):
    m=re.fullmatch(r"/api/(proposals|technical|payment-cases|commercial)/([a-f0-9]{24})/(history|events)",path)
    if m is None:
        return None
    resource,rid,part=m.groups()
    if part=="events" and resource!="commercial":
        not_found()
    con.execute("BEGIN")
    p=read_pages.Page(params,uid,path,key,allowed=())
    if resource=="commercial":
        commercial.authorized(con,rid,uid)
        return commercial.history(con,rid,p) if part=="history" else commercial.events(con,rid,p)
    table={"proposals":"proposals","technical":"technical_cases","payment-cases":"payment_cases"}[resource]
    condition=("(r.author=? OR (m.role='manager' AND r.state<>'draft'))" if resource=="proposals" else
               "(r.author=? OR m.role='manager')" if resource=="technical" else
               "(r.author=? OR EXISTS(SELECT 1 FROM payment_roles pr WHERE pr.project=r.project AND pr.user=?))")
    args=(uid,rid,uid,uid) if resource=="payment-cases" else (uid,rid,uid)
    row=con.execute("SELECT r.id FROM "+table+" r JOIN members m ON m.project=r.project AND m.user=? AND m.active=1 WHERE r.id=? AND "+condition,args).fetchone()
    if row is None:
        not_found()
    functions={"proposals":proposal_history,"technical":technical_history,"payment-cases":case_history}
    return functions[resource](con,rid,p)

def authenticate(con, headers):
    try:
        c=SimpleCookie(headers.get("Cookie",""))
    except CookieError:
        c={}
    token=c.get("crm_session")
    raw=token.value if token else ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{40,60}",raw):
        raise Denied(401,"Cần đăng nhập.")
    hashed=hashlib.sha256(raw.encode()).digest()
    row=con.execute("SELECT sessions.user, users.name FROM sessions JOIN users ON users.id=sessions.user WHERE token=? AND expires>?",
                    (hashed,int(time.time()))).fetchone()
    if row is None:
        raise Denied(401,"Phiên đã hết hạn. Hãy đăng nhập lại.")
    return row, hashed

def require_session(con, session):
    # Revalidate the already-authenticated token inside the write txn:
    # a logout (DELETE FROM sessions) during the body read must deny
    # with 401 before any authority check or insert.
    row=con.execute("SELECT 1 FROM sessions WHERE token=? AND expires>?",
                    (session,int(time.time()))).fetchone()
    if row is None:
        raise Denied(401,"Phiên đã hết hạn. Hãy đăng nhập lại.")

class Handler(BaseHTTPRequestHandler):
    server_version="CRM-Sandbox"
    sys_version=""
    def log_message(self,*_):
        pass  # do not log credentials, request paths, or synthetic context by default

    def reply(self,status,content,typ="application/json; charset=utf-8",headers=()):
        if not isinstance(content,bytes):
            content=json.dumps(content,ensure_ascii=False).encode()
        self.send_response(status)
        for k,v in (("Content-Type",typ),("Content-Length",str(len(content))),("Cache-Control","no-store"),
                    ("X-Content-Type-Options","nosniff"),("Referrer-Policy","no-referrer"),
                    ("Content-Security-Policy","default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"),*headers):
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(content)

    def read_json(self):
        if self.headers.get_content_type()!="application/json":
            raise Denied(415,"Chỉ nhận JSON.")
        try:
            size=int(self.headers.get("Content-Length","0"))
        except ValueError:
            bad()
        if not 1<=size<=8192:
            raise Denied(413,"Dữ liệu gửi vượt giới hạn hoặc trống.")
        try:
            value=json.loads(self.rfile.read(size))
            # Reject unpaired surrogates in strings or keys before hashing or storage.
            json.dumps(value,ensure_ascii=False).encode("utf-8")
        except (ValueError,UnicodeError,RecursionError):
            bad("JSON không hợp lệ.")
        if not isinstance(value,dict):
            bad()
        return value

    def do_GET(self): self.dispatch("GET")
    def do_POST(self): self.dispatch("POST")
    def do_PATCH(self): self.dispatch("PATCH")

    def dispatch(self, method):
        host=self.headers.get("Host","")
        local={f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}
        try:
            if host not in local:
                raise Denied(421,"Chỉ chạy trên localhost.")
            origin=self.headers.get("Origin")
            if origin is not None and origin!="http://"+host:
                raise Denied(403,"Nguồn yêu cầu không được phép.")
            if method=="GET" and self.path in ASSETS:
                file,typ=ASSETS[self.path]
                try:
                    payload=(Path(__file__).parent/file).read_bytes()
                except OSError:
                    raise Denied(404,"Không tìm thấy tài nguyên tĩnh.")
                return self.reply(200,payload,typ)
            with closing(db(self.server.database)) as con, con:
                result=self.route(con,method,self.path)
            # Commit persistence before reporting success.
            return self.reply(*result)
        except (Denied,commercial.Error,read_pages.Error) as e:
            return self.reply(e.status,{"error":e.message})
        except sqlite3.OperationalError:
            return self.reply(503,{"error":"Dữ liệu tạm bận; thử lại."})

    def route(self,con,method,path):
        ok=lambda status,data,headers=(): (status,data,"application/json; charset=utf-8",headers)
        path,params=read_pages.request_target(path)
        if method!="GET" and params:
            raise read_pages.Error()
        if method=="POST" and path=="/api/login":
            data=self.read_json()
            uid=text_value(data,"user",80)
            password=text_value(data,"password",200)
            row=con.execute("SELECT * FROM users WHERE id=?",(uid,)).fetchone()
            calculated=digest(password,row["salt"] if row else b"\0"*16)
            if not row or not hmac.compare_digest(calculated,row["secret"]):
                raise Denied(401,"Thông tin đăng nhập không đúng.")
            token=secrets.token_urlsafe(32)
            con.execute("DELETE FROM sessions WHERE expires<=?",(int(time.time()),))
            con.execute("INSERT INTO sessions VALUES(?,?,?)",(hashlib.sha256(token.encode()).digest(),uid,int(time.time())+LIFETIME))
            return ok(200,{"user":uid,"name":row["name"]},(("Set-Cookie",f"crm_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={LIFETIME}"),))
        identity, session=authenticate(con,self.headers)
        uid=identity["user"]
        if method=="GET":
            result=collection_view(con,uid,path,params,self.server.cursor_key,self.server.business_date)
            if result is not None:
                return ok(200,result)
            result=history_view(con,uid,path,params,self.server.cursor_key)
            if result is not None:
                return ok(200,result)
            if params:
                raise read_pages.Error()
        if method=="GET" and path=="/api/me":
            return ok(200,dict(identity))
        if method=="POST" and path=="/api/logout":
            self.read_json()
            con.execute("DELETE FROM sessions WHERE token=?",(session,))
            return ok(200,{"ok":True},(("Set-Cookie","crm_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"),))
        m=re.fullmatch(r"/api/projects/([A-Z])/(commercial|acceptance-options)",path)
        if m and method in ("GET","POST"):
            project,resource=m.groups()
            if method=="POST" and resource=="commercial":
                member(con,uid,project)
                data=self.read_json()  # Never wait for network input while holding the writer lock.
            con.execute("BEGIN IMMEDIATE" if method=="POST" else "BEGIN")
            if method=="POST":
                # Revalidate the session first: a logout/expiry during the
                # body read deletes/expires the token and must deny with
                # 401 before any authority check or write.
                require_session(con,session)
            # Recheck access inside the transaction after a potentially slow body read.
            role=member(con,uid,project)
            if resource=="commercial":
                return ok(201,commercial.create(con,project,role,uid,data,self.server.cursor_key))
        m=re.fullmatch(r"/api/commercial/([a-f0-9]{24})",path)
        if m and method in ("GET","PATCH"):
            data=self.read_json() if method=="PATCH" else None
            con.execute("BEGIN IMMEDIATE" if data is not None else "BEGIN")
            if data is not None:
                require_session(con,session)
            return ok(200,commercial.dossier(con,m[1],uid,data,self.server.cursor_key))

        m=re.fullmatch(r"/api/projects/([A-Z])/technical",path)
        if m and method in ("GET","POST"):
            project=m[1]
            # Read and validate the body before acquiring the writer lock;
            # never wait for network input while holding BEGIN IMMEDIATE.
            data=self.read_json()
            title=text_value(data,"title",150)
            category=data.get("category")
            if category not in ("drawing","inspection","acceptance","handover") or not due_date(data.get("due")):
                bad("Chọn loại hồ sơ và hạn hợp lệ.")
            reference=sample_ref(data,"reference")
            scope=text_value(data,"scope",1500)
            evidence=text_value(data,"evidence",1500)
            con.execute("BEGIN IMMEDIATE")
            # Recheck membership inside the write txn: a revocation
            # during the body read must deny without inserting new rows.
            # Revalidate the session first: a logout during the body read
            # deletes the token and must deny with 401 before any write.
            require_session(con,session)
            role=member(con,uid,project)
            rid=secrets.token_hex(12)
            now=int(time.time())
            con.execute("INSERT INTO technical_cases VALUES(?,?,?,?,?,?,1,1,'submitted')",
                        (rid,project,uid,title,category,data["due"]))
            technical_revision(con,rid,1,data,now)
            return ok(201,technical_view(con,con.execute("SELECT * FROM technical_cases WHERE id=?",(rid,)).fetchone(),role,uid,self.server.cursor_key))

        m=re.fullmatch(r"/api/technical/([a-f0-9]{24})",path)
        if m and method in ("GET","PATCH"):
            rid=m[1]
            data=self.read_json() if method=="PATCH" else None
            con.execute("BEGIN IMMEDIATE" if data is not None else "BEGIN")
            if data is not None:
                require_session(con,session)
            row=con.execute("""
                SELECT t.*,m.role FROM technical_cases t JOIN members m ON m.project=t.project AND m.user=? AND m.active=1
                WHERE t.id=? AND (t.author=? OR m.role='manager')
            """,(uid,rid,uid)).fetchone()
            if row is None:
                not_found()
            row=dict(row)
            role=row.pop("role")
            if method=="GET":
                return ok(200,technical_view(con,row,role,uid,self.server.cursor_key))
            action=data.get("action")
            if action not in ("resubmit","return","approve"):
                bad("Hành động hồ sơ kỹ thuật không hợp lệ.")
            author=row["author"]==uid
            if (action=="resubmit" and not author) or (action!="resubmit" and (author or role!="manager")):
                raise Denied(403,"Người lập trình lại; quản lý khác người lập mới được xét.")
            version=data.get("version")
            if type(version) is not int or version<1:
                bad("Phiên bản không hợp lệ.")
            if version!=row["version"] or row["state"]!=("returned" if action=="resubmit" else "submitted"):
                raise Denied(409,"Hồ sơ đã thay đổi hoặc không còn ở bước này. Hãy tải lại.")
            revision=row["revision"]
            now=int(time.time())
            if action=="resubmit":
                revision+=1
                technical_revision(con,rid,revision,data,now)
                state="submitted"
            else:
                state="approved" if action=="approve" else "returned"
                reason=text_value(data,"reason",1000)
                con.execute("INSERT INTO technical_decisions VALUES(?,?,?,?,?,?)",(rid,revision,uid,state,reason,now))
            con.execute("UPDATE technical_cases SET state=?,version=?,revision=? WHERE id=?",
                        (state,version+1,revision,rid))
            row.update(state=state,version=version+1,revision=revision)
            return ok(200,technical_view(con,row,role,uid,self.server.cursor_key))

        m=re.fullmatch(r"/api/projects/([A-Z])/payment-cases",path)
        if m and method in ("GET","POST"):
            project=m[1]
            # Read and validate the body before acquiring the writer lock;
            # never wait for network input while holding BEGIN IMMEDIATE.
            data=self.read_json()
            title=text_value(data,"title",150)
            invoice,period=sample_ref(data,"invoice_ref"),sample_ref(data,"period_ref")
            due=data.get("due")
            if not due_date(due):
                bad("Hạn không hợp lệ.")
            con.execute("BEGIN IMMEDIATE")
            # Recheck membership inside the write txn: a revocation
            # during the body read must deny without inserting new rows.
            # Revalidate the session first: a logout during the body read
            # deletes the token and must deny with 401 before any write.
            require_session(con,session)
            member(con,uid,project)
            cid=secrets.token_hex(12)
            now=int(time.time())
            con.execute("INSERT INTO payment_cases VALUES(?,?,?,?,?,?,?,?,?,1)",
                        (cid,project,uid,title,invoice,period,due,now,INITIAL_STATE))
            con.execute("INSERT INTO payment_case_events VALUES(?,1,?,NULL,?,?,?)",
                        (cid,uid,INITIAL_STATE,"Gửi hồ sơ thử",now))
            return ok(201,case_view(con,con.execute("SELECT * FROM payment_cases WHERE id=?",(cid,)).fetchone(),uid,self.server.cursor_key))

        m=re.fullmatch(r"/api/payment-cases/([a-f0-9]{24})",path)
        if m and method in ("GET","PATCH"):
            cid=m[1]
            data=self.read_json() if method=="PATCH" else None
            con.execute("BEGIN IMMEDIATE" if method=="PATCH" else "BEGIN")
            if method=="PATCH":
                require_session(con,session)
            row=con.execute("""
                SELECT p.* FROM payment_cases p JOIN members m ON m.project=p.project AND m.user=? AND m.active=1
                WHERE p.id=? AND (p.author=? OR EXISTS(
                    SELECT 1 FROM payment_roles r WHERE r.project=p.project AND r.user=?))
            """,(uid,cid,uid,uid)).fetchone()
            if row is None:
                not_found()
            if method=="GET":
                return ok(200,case_view(con,row,uid,self.server.cursor_key))
            version=data.get("version")
            if type(version) is not int or version<1:
                bad("Phiên bản không hợp lệ.")
            if version!=row["version"]:
                raise Denied(409,"Hồ sơ đã thay đổi. Hãy tải lại.")
            prior={r["actor"] for r in con.execute("SELECT actor FROM payment_case_events WHERE claim=?",(cid,))}
            reason=text_value(data,"reason",1000)
            try:
                state=transition(state=row["state"],roles=case_roles(con,row["project"],uid),author=row["author"],
                                 actor=uid,prior_actors=prior,action=data.get("action"),reason=reason)
            except TransitionError as error:
                raise Denied(error.status,str(error)) from error
            con.execute("UPDATE payment_cases SET state=?,version=? WHERE id=?",(state,version+1,cid))
            con.execute("INSERT INTO payment_case_events VALUES(?,?,?,?,?,?,?)",
                        (cid,version+1,uid,row["state"],state,reason,int(time.time())))
            return ok(200,case_view(con,con.execute("SELECT * FROM payment_cases WHERE id=?",(cid,)).fetchone(),uid,self.server.cursor_key))

        m=re.fullmatch(r"/api/projects/([A-Z])/(travel|correspondence)",path)
        if m and method in ("GET","POST"):
            project, resource=m.groups()
            # Read and validate the body before acquiring the writer lock;
            # never wait for network input while holding BEGIN IMMEDIATE.
            data=self.read_json()
            title=text_value(data,"title",150)
            due=data.get("due")
            if not due_date(due):
                bad("Ngày không hợp lệ.")
            if resource=="travel":
                if "amount_vnd" in data:
                    bad("Đơn này không dùng cho tạm ứng hoặc chi phí.")
                purpose=text_value(data,"purpose",1500)
            else:
                assignee=text_value(data,"assignee",80)
            rid=secrets.token_hex(12)
            now=int(time.time())
            con.execute("BEGIN IMMEDIATE")
            # Revalidate the session first: a logout/expiry during the body
            # read must deny with 401 before any authority check or insert.
            require_session(con,session)
            # Recheck membership/role inside the write txn: a demotion
            # during the body read must deny without inserting new rows.
            role=member(con,uid,project)
            if resource=="travel":
                con.execute("INSERT INTO travel_requests VALUES(?,?,?,?,?,?,?)",(rid,project,uid,title,purpose,due,now))
                return ok(201,{"id":rid,"state":"submitted"})
            if role!="manager":
                raise Denied(403,"Chỉ quản lý được giao công văn.")
            if not con.execute("SELECT 1 FROM members WHERE project=? AND user=? AND active=1",(project,assignee)).fetchone():
                bad("Người xử lý phải thuộc dự án.")
            con.execute("INSERT INTO correspondence VALUES(?,?,?,?,?,?,?,NULL)",(rid,project,title,due,assignee,uid,now))
            return ok(201,{"id":rid,"processed_at":None})

        m=re.fullmatch(r"/api/(travel|correspondence)/([a-f0-9]{24})",path)
        if m and method in ("GET","PATCH"):
            resource,rid=m.groups()
            data=self.read_json() if method=="PATCH" else None
            con.execute("BEGIN IMMEDIATE" if method=="PATCH" else "BEGIN")
            if method=="PATCH":
                require_session(con,session)
            if resource=="travel":
                row=con.execute("""
                    SELECT t.*,m.role,COALESCE(d.outcome,'submitted') AS state,d.reviewer,d.reason,d.at AS decided_at
                    FROM travel_requests t JOIN members m ON m.project=t.project AND m.user=? AND m.active=1
                    LEFT JOIN travel_decisions d ON d.request=t.id
                    WHERE t.id=? AND (t.author=? OR m.role='manager')
                """,(uid,rid,uid)).fetchone()
                if not row:
                    not_found()
                result=dict(row)
                role=result.pop("role")
                if method=="GET":
                    return ok(200,result)
                if role!="manager" or row["author"]==uid:
                    raise Denied(403,"Quản lý khác người lập mới được quyết định.")
                if result["state"]!="submitted":
                    raise Denied(409,"Đơn này đã có quyết định.")
                outcome=data.get("outcome")
                if outcome not in ("approved","returned"):
                    bad("Quyết định không hợp lệ.")
                reason=text_value(data,"reason",1000)
                now=int(time.time())
                con.execute("INSERT INTO travel_decisions VALUES(?,?,?,?,?)",(rid,uid,outcome,reason,now))
                return ok(200,{**result,"state":outcome,"reviewer":uid,"reason":reason,"decided_at":now})
            row=con.execute("""
                SELECT c.* FROM correspondence c JOIN members m ON m.project=c.project AND m.user=? AND m.active=1
                WHERE c.id=? AND (c.assignee=? OR m.role='manager')
            """,(uid,rid,uid)).fetchone()
            if not row:
                not_found()
            result=dict(row)
            if method=="GET":
                return ok(200,result)
            if result["assignee"]!=uid:
                raise Denied(403,"Chỉ người được giao mới được xác nhận đã xử lý.")
            if data.get("action")!="process":
                bad("Hành động không hợp lệ.")
            if result["processed_at"] is None:
                result["processed_at"]=int(time.time())
                con.execute("UPDATE correspondence SET processed_at=? WHERE id=?",(result["processed_at"],rid))
            return ok(200,result)

        m=re.fullmatch(r"/api/projects/([A-Z])/(suppliers|finance)",path)
        if m and method in ("GET","POST"):
            project, resource=m.groups()
            # Read and validate the body before acquiring the writer lock;
            # never wait for network input while holding BEGIN IMMEDIATE.
            data=self.read_json()
            if resource=="suppliers":
                name=text_value(data,"name",150)
            else:
                pid=text_value(data,"proposal",24)
                supplier=text_value(data,"supplier",24)
                revision=data.get("revision")
                if type(revision) is not int or revision<1:
                    bad("Chọn đúng bản đã duyệt.")
            con.execute("BEGIN IMMEDIATE")
            # Revalidate the session first: a logout/expiry during the body
            # read must deny with 401 before any authority check or insert.
            require_session(con,session)
            # Recheck membership/role inside the write txn: a demotion
            # during the body read must deny without inserting new rows.
            require_manager(con,uid,project)
            if resource=="suppliers":
                sid=secrets.token_hex(12)
                if con.execute("INSERT OR IGNORE INTO suppliers VALUES(?,?,?)",(project,sid,name)).rowcount!=1:
                    raise Denied(409,"Nhà cung cấp đã tồn tại.")
                return ok(201,{"id":sid,"name":name})
            proposal=con.execute("""
                SELECT p.state,p.revision,r.amount_vnd FROM proposals p
                LEFT JOIN proposal_revisions r ON r.proposal=p.id AND r.revision=p.revision
                WHERE p.project=? AND p.id=?
            """,(project,pid)).fetchone()
            if proposal is None:
                not_found()
            if proposal["state"]!="approved" or revision!=proposal["revision"]:
                raise Denied(409,"Chỉ được ghi theo đúng bản đã duyệt.")
            if not con.execute("SELECT 1 FROM suppliers WHERE project=? AND id=?",(project,supplier)).fetchone():
                bad("Nhà cung cấp phải thuộc công trường này.")
            if con.execute("SELECT 1 FROM obligations WHERE proposal=?",(pid,)).fetchone():
                raise Denied(409,"Đề xuất này đã được ghi nhận.")
            oid=secrets.token_hex(12)
            con.execute("INSERT INTO obligations VALUES(?,?,?,?,?,?,?,?)",
                        (project,oid,pid,revision,supplier,proposal["amount_vnd"],uid,int(time.time())))
            return ok(201,finance_view(con,project,oid)[0])

        m=re.fullmatch(r"/api/projects/([A-Z])/finance/([a-f0-9]{24})/payments",path)
        if m and method=="POST":
            project, oid=m.groups()
            # Validate the body before acquiring the writer lock.
            data=self.read_json()
            voucher=text_value(data,"voucher",64)
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}",voucher):
                bad("Mã chứng từ chỉ dùng chữ, số, dấu gạch ngang hoặc gạch dưới.")
            voucher=voucher.upper()
            amount=positive_vnd(data)
            con.execute("BEGIN IMMEDIATE")
            # Revalidate the session first: a logout/expiry during the body
            # read must deny with 401 before any authority check or insert.
            require_session(con,session)
            # Recheck inside the write txn so a demotion during the body
            # read denies without inserting a payment row.
            require_manager(con,uid,project)
            current=finance_view(con,project,oid)
            if not current:
                not_found()
            if con.execute("SELECT 1 FROM payment_records WHERE project=? AND voucher=?",(project,voucher)).fetchone():
                raise Denied(409,"Mã chứng từ đã được ghi nhận trong công trường này.")
            if amount>current[0]["balance_vnd"]:
                raise Denied(409,"Số thực chi vượt số còn phải trả.")
            con.execute("INSERT INTO payment_records VALUES(?,?,?,?,?,?)",
                        (project,oid,voucher,amount,uid,int(time.time())))
            return ok(201,finance_view(con,project,oid)[0])

        m=re.fullmatch(r"/api/projects/([A-Z])/proposals",path)
        if m and method in ("GET","POST"):
            project=m[1]
            # Read and validate the body before acquiring the writer lock;
            # never wait for network input while holding BEGIN IMMEDIATE.
            title,why,amount=proposal_fields(self.read_json())
            con.execute("BEGIN IMMEDIATE")
            # Revalidate the session first: a logout/expiry during the body
            # read deletes/expires the token and must deny with 401 before
            # any authority check or insert.
            require_session(con,session)
            # Recheck membership inside the write txn: a revocation
            # during the body read must deny without inserting new rows.
            role=member(con,uid,project)
            row={"id":secrets.token_hex(12),"project":project,"author":uid,"title":title,
                 "justification":why,"amount_vnd":amount,"state":"draft","version":1,"revision":0}
            con.execute("""INSERT INTO proposals(id,project,author,title,justification,amount_vnd,state,version,revision)
                        VALUES(:id,:project,:author,:title,:justification,:amount_vnd,:state,:version,:revision)""",row)
            return ok(201,{**row,"history":[],"history_next_cursor":None,"history_limit":50})

        m=re.fullmatch(r"/api/proposals/([a-f0-9]{24})",path)
        if m and method in ("GET","PATCH"):
            data=self.read_json() if method=="PATCH" else None
            con.execute("BEGIN IMMEDIATE" if method=="PATCH" else "BEGIN")
            if method=="PATCH":
                require_session(con,session)
            row=con.execute("""
                SELECT p.*, m.role FROM proposals p JOIN members m ON m.project=p.project AND m.user=? AND m.active=1
                WHERE p.id=? AND (p.author=? OR (m.role='manager' AND p.state<>'draft'))
            """,(uid,m[1],uid)).fetchone()
            if row is None:
                not_found()
            row=dict(row)
            role=row.pop("role")
            if method=="GET":
                view=proposal_view(con,row,uid,self.server.cursor_key)
                if row["author"]!=uid and row["state"]=="returned":
                    last=view["history"][0]
                    for key in ("title","justification","amount_vnd"):
                        view[key]=last[key]
                return ok(200,view)
            return ok(200,proposal_change(con,row,role,uid,data,self.server.cursor_key))

        m=re.fullmatch(r"/api/projects/([A-Z])/(tasks|members|audit)",path)
        if m:
            pid, resource=m.groups()
            if method=="POST" and resource=="tasks":
                # Read and validate the body before acquiring the writer
                # lock; never wait for network input while holding it.
                data=self.read_json()
                assignee=text_value(data,"assignee",80)
                due=data.get("due")
                if not due_date(due):
                    bad("Hạn không hợp lệ.")
                title=text_value(data,"title",150)
                scope=text_value(data,"scope",2000)
                acceptance=text_value(data,"acceptance",1500)
                con.execute("BEGIN IMMEDIATE")
                # Revalidate the session first: a logout/expiry during the
                # body read must deny with 401 before any authority check.
                require_session(con,session)
                # Recheck membership/role inside the write txn: a demotion
                # during the body read must deny without inserting a task.
                role=member(con,uid,pid)
                if role!="manager":
                    raise Denied(403,"Chỉ quản lý dự án có quyền này.")
                if not con.execute("SELECT 1 FROM members WHERE project=? AND user=? AND active=1",(pid,assignee)).fetchone():
                    bad("Người nhận việc phải thuộc dự án.")
                task={"id":secrets.token_hex(12),"project":pid,"title":title,
                      "scope":scope,"acceptance":acceptance,
                      "due":due,"assignee":assignee,"status":"todo","version":1}
                con.execute("INSERT INTO tasks VALUES(:id,:project,:title,:scope,:acceptance,:due,:assignee,:status,:version)",task)
                record(con,task,uid,"assigned")
                return ok(201,task)
            role=member(con,uid,pid)
            if role!="manager":
                raise Denied(403,"Chỉ quản lý dự án có quyền này.")
        m=re.fullmatch(r"/api/tasks/([a-f0-9]{24})",path)
        if m and method in ("GET","PATCH"):
            tid=m[1]
            data=self.read_json() if method=="PATCH" else None
            if method=="PATCH":
                con.execute("BEGIN IMMEDIATE")
                require_session(con,session)
            task=con.execute("SELECT tasks.*,members.role FROM tasks JOIN members ON tasks.project=members.project AND members.active=1 WHERE tasks.id=? AND members.user=?",(tid,uid)).fetchone()
            if task is None:
                not_found()
            result=dict(task)
            role=result.pop("role")
            if method=="GET":
                return ok(200,result)
            if role!="manager" and task["assignee"]!=uid:
                raise Denied(403,"Chỉ người được giao hoặc quản lý được cập nhật.")
            status, version = data.get("status"),data.get("version")
            if not isinstance(status,str) or status not in STATES or type(version) is not int or version<1:
                bad()
            if version!=task["version"]:
                raise Denied(409,"Công việc vừa đổi; tải lại trước khi cập nhật.")
            if status == task["status"]:
                return ok(200,result)
            if role!="manager" and task["status"]=="done":
                raise Denied(403,"Chỉ quản lý được mở lại việc đã hoàn tất.")
            result.update(status=status,version=version+1)
            con.execute("UPDATE tasks SET status=?,version=? WHERE id=?",(status,version+1,tid))
            record(con,result,uid,"status_changed",task["status"])
            return ok(200,result)
        not_found()

class Sandbox(ThreadingHTTPServer):
    daemon_threads=True
    def __init__(self,path,port=0,business_date=None):
        self.database=path
        self.cursor_key=secrets.token_bytes(32)
        self.business_date=business_date or vietnam_today
        super().__init__(("127.0.0.1",port),Handler)

def main():
    import os
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--database",type=Path,required=True,help="File SQLite cục bộ, chỉ dùng dữ liệu giả.")
    p.add_argument("--port",type=int,default=8090)
    options=p.parse_args()
    if not 0<=options.port<=65535:
        p.error("Cổng không hợp lệ.")
    os.umask(0o077)
    passwords=init(options.database)
    with Sandbox(options.database,options.port) as service:
        print(f"Chỉ dùng dữ liệu giả: http://127.0.0.1:{service.server_port}/",flush=True)
        if passwords:
            for username,password in passwords.items():
                print(f"{username}: {password}",flush=True)
        else:
            print("Dùng thông tin sandbox từ lần khởi tạo đầu, hoặc chọn một file mới.",flush=True)
        try:
            service.serve_forever()
        except KeyboardInterrupt:
            pass

if __name__=="__main__":
    main()
