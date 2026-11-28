"""Sprint 1 loopback-only construction CRM sandbox. Synthetic data only."""
import argparse
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import date
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT NOT NULL, salt BLOB NOT NULL, secret BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members(project TEXT REFERENCES projects(id), user TEXT REFERENCES users(id),
 role TEXT NOT NULL CHECK(role IN ('manager','worker')), PRIMARY KEY(project,user));
CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
 title TEXT NOT NULL, scope TEXT NOT NULL, acceptance TEXT NOT NULL, due TEXT NOT NULL, assignee TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('todo','doing','blocked','done')), version INTEGER NOT NULL CHECK(version>0),
 FOREIGN KEY(project,assignee) REFERENCES members(project,user));
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
 task TEXT NOT NULL REFERENCES tasks(id), actor TEXT NOT NULL REFERENCES users(id), action TEXT NOT NULL,
 old_status TEXT, new_status TEXT NOT NULL, version INTEGER NOT NULL, at INTEGER NOT NULL, UNIQUE(task,version));
CREATE TABLE IF NOT EXISTS sessions(token BLOB PRIMARY KEY, user TEXT NOT NULL REFERENCES users(id), expires INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS tasks_project ON tasks(project,due);
CREATE INDEX IF NOT EXISTS audit_project ON audit(project,id);
"""
DEMO_USERS = {"pm-a":"Quản lý A","site-a":"Hiện trường A","site-b":"Hiện trường B"}
STATES = {"todo","doing","blocked","done"}
LIFETIME = 3600
ASSETS = {"/":("index.html","text/html; charset=utf-8"),"/ui.js":("ui.js","text/javascript; charset=utf-8"),
          "/ui.css":("ui.css","text/css; charset=utf-8")}

def db(path):
    con=sqlite3.connect(path, timeout=5)
    con.row_factory=sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con

def digest(password,salt):
    return hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1)

def init(path):
    with closing(db(path)) as con, con:
        con.executescript(SCHEMA)
        if con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return {}
        creds = {u: secrets.token_urlsafe(21) for u in DEMO_USERS}
        for u,p in creds.items():
            salt=secrets.token_bytes(16)
            con.execute("INSERT INTO users VALUES (?,?,?,?)",(u,DEMO_USERS[u],salt,digest(p,salt)))
        con.executemany("INSERT INTO projects VALUES(?,?)",[("A","Công trường mẫu A"),("B","Công trường mẫu B")])
        con.executemany("INSERT INTO members VALUES(?,?,?)",[("A","pm-a","manager"),("A","site-a","worker"),("B","site-b","worker")])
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
    role=con.execute("SELECT role FROM members WHERE user=? AND project=?",(uid,project)).fetchone()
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
                return self.reply(200,(Path(__file__).parent/file).read_bytes(),typ)
            with closing(db(self.server.database)) as con, con:
                result=self.route(con,method,self.path)
            # Commit persistence before reporting success.
            return self.reply(*result)
        except Denied as e:
            return self.reply(e.status,{"error":e.message})
        except sqlite3.OperationalError:
            return self.reply(503,{"error":"Dữ liệu tạm bận; thử lại."})

    def route(self,con,method,path):
        ok=lambda status,data,headers=(): (status,data,"application/json; charset=utf-8",headers)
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
        if method=="GET" and path=="/api/me":
            return ok(200,dict(identity))
        if method=="POST" and path=="/api/logout":
            self.read_json()
            con.execute("DELETE FROM sessions WHERE token=?",(session,))
            return ok(200,{"ok":True},(("Set-Cookie","crm_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"),))
        if method=="GET" and path=="/api/projects":
            rows=con.execute("SELECT projects.id,projects.name,members.role FROM projects JOIN members ON projects.id=members.project WHERE members.user=? ORDER BY projects.id",(uid,))
            return ok(200,[dict(r) for r in rows])
        m=re.fullmatch(r"/api/projects/([A-Z])/(tasks|members|audit)",path)
        if m:
            pid, resource=m.groups()
            role=member(con,uid,pid)
            if method=="GET" and resource=="tasks":
                rows=con.execute("SELECT * FROM tasks WHERE project=? ORDER BY due,id",(pid,))
                return ok(200,[dict(r) for r in rows])
            if role!="manager":
                raise Denied(403,"Chỉ quản lý dự án có quyền này.")
            if method=="GET" and resource=="members":
                rows=con.execute("SELECT members.user,users.name FROM members JOIN users ON users.id=members.user WHERE project=? ORDER BY members.user",(pid,))
                return ok(200,[dict(r) for r in rows])
            if method=="GET" and resource=="audit":
                rows=con.execute("SELECT * FROM audit WHERE project=? ORDER BY id DESC LIMIT 100",(pid,))
                return ok(200,[dict(r) for r in rows])
            if method=="POST" and resource=="tasks":
                data=self.read_json()
                assignee=text_value(data,"assignee",80)
                if not con.execute("SELECT 1 FROM members WHERE project=? AND user=?",(pid,assignee)).fetchone():
                    bad("Người nhận việc phải thuộc dự án.")
                due=data.get("due")
                if not due_date(due):
                    bad("Hạn không hợp lệ.")
                task={"id":secrets.token_hex(12),"project":pid,"title":text_value(data,"title",150),
                      "scope":text_value(data,"scope",2000),"acceptance":text_value(data,"acceptance",1500),
                      "due":due,"assignee":assignee,"status":"todo","version":1}
                con.execute("INSERT INTO tasks VALUES(:id,:project,:title,:scope,:acceptance,:due,:assignee,:status,:version)",task)
                record(con,task,uid,"assigned")
                return ok(201,task)
        m=re.fullmatch(r"/api/tasks/([a-f0-9]{24})",path)
        if m and method in ("GET","PATCH"):
            tid=m[1]
            data=self.read_json() if method=="PATCH" else None
            if method=="PATCH":
                con.execute("BEGIN IMMEDIATE")
            task=con.execute("SELECT tasks.*,members.role FROM tasks JOIN members ON tasks.project=members.project WHERE tasks.id=? AND members.user=?",(tid,uid)).fetchone()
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
    def __init__(self,path,port=0):
        self.database=path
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
