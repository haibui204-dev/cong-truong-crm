"""Internal synthetic dossier reviews. Never writes contracts, vouchers or ledgers."""
import json
import re
import secrets
import time
from datetime import date

KINDS=("contract","advance","settlement")
SCHEMA="""
CREATE TABLE IF NOT EXISTS commercial_cases(
 id TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL, kind TEXT NOT NULL
 CHECK(kind IN ('contract','advance','settlement')),
 title TEXT NOT NULL, due TEXT NOT NULL, basis TEXT NOT NULL, state TEXT NOT NULL
 CHECK(state IN ('review','approval','returned','approved','completed')),
 revision INTEGER NOT NULL CHECK(revision>0), version INTEGER NOT NULL CHECK(version>0),
 FOREIGN KEY(project,author) REFERENCES members(project,user));
CREATE INDEX IF NOT EXISTS commercial_project ON commercial_cases(project,due,id);
CREATE TABLE IF NOT EXISTS commercial_revisions(
 dossier TEXT NOT NULL REFERENCES commercial_cases(id), revision INTEGER NOT NULL,
 payload TEXT NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(dossier,revision));
CREATE TABLE IF NOT EXISTS commercial_events(
 dossier TEXT NOT NULL, version INTEGER NOT NULL, revision INTEGER NOT NULL,
 actor TEXT NOT NULL REFERENCES users(id), action TEXT NOT NULL, reason TEXT NOT NULL,
 state TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(dossier,version),
 FOREIGN KEY(dossier,revision) REFERENCES commercial_revisions(dossier,revision));
CREATE TRIGGER IF NOT EXISTS commercial_revision_no_update BEFORE UPDATE ON commercial_revisions
 BEGIN SELECT RAISE(ABORT,'Commercial revision is immutable'); END;
CREATE TRIGGER IF NOT EXISTS commercial_revision_no_delete BEFORE DELETE ON commercial_revisions
 BEGIN SELECT RAISE(ABORT,'Commercial revision is immutable'); END;
CREATE TRIGGER IF NOT EXISTS commercial_event_no_update BEFORE UPDATE ON commercial_events
 BEGIN SELECT RAISE(ABORT,'Commercial event is immutable'); END;
CREATE TRIGGER IF NOT EXISTS commercial_event_no_delete BEFORE DELETE ON commercial_events
 BEGIN SELECT RAISE(ABORT,'Commercial event is immutable'); END;
"""
class Error(Exception):
    def __init__(self,status,message):
        super().__init__(message)
        self.status,self.message=status,message

def invalid(message="Dữ liệu hồ sơ mẫu không hợp lệ."):
    raise Error(400,message)

def info(data,key,length):
    value=data.get(key)
    if not isinstance(value,str) or not value.strip() or len(value.strip())>length or "\x00" in value:
        invalid("Nhập đầy đủ thông tin bắt buộc.")
    return value.strip()

def ref(data,key):
    v=data.get(key)
    if not isinstance(v,str) or re.fullmatch(r"MAU-[A-Z0-9_-]{2,44}",v) is None:
        invalid("Chỉ dùng mã tham chiếu giả dạng MAU-…")
    return v

def valid_amount(data,key):
    v=data.get(key)
    if type(v) is not int or not 1<=v<=999_999_999_999:
        invalid("Giá trị mẫu phải là số nguyên dương.")
    return v

def accessible_technical(con,project,uid,role):
    return [dict(r) for r in con.execute("""
        SELECT t.id,t.title,t.revision,r.reference FROM technical_cases t
        JOIN technical_revisions r ON r.dossier=t.id AND r.revision=t.revision
        JOIN technical_decisions d ON d.dossier=t.id AND d.revision=t.revision AND d.outcome='approved'
        WHERE t.project=? AND t.category='acceptance' AND t.state='approved' AND (t.author=? OR ?='manager')
        ORDER BY t.title,t.id
    """,(project,uid,role))]

def payload(con,row,data,uid,role):
    out={"reference":ref(data,"reference"),"content":info(data,"content",1500)}
    kind=row["kind"]
    if kind=="advance":
        out.update(period=ref(data,"period"),amount_vnd=valid_amount(data,"amount_vnd"))
    if kind=="settlement":
        candidate=data.get("technical_id")
        rev=data.get("technical_revision")
        if not isinstance(candidate,str) or type(rev) is not int:
            invalid("Chọn đúng bản nghiệm thu đã duyệt trong dự án.")
        approved=next((v for v in accessible_technical(con,row["project"],uid,role)
                       if v["id"]==candidate and v["revision"]==rev),None)
        if approved is None:
            invalid("Không xác minh được đúng bản nghiệm thu đã duyệt trong dự án.")
        original=ref(data,"invoice_ref")
        original_amount=valid_amount(data,"amount_vnd")
        out.update(period=ref(data,"period"),acceptance=approved,invoice_ref=original,
                   amount_vnd=original_amount,review_amount_vnd=original_amount)
        if data.get("replacement_ref") not in (None,"") or data.get("replacement_amount") not in (None,""):
            replacement=ref(data,"replacement_ref")
            if replacement==original:
                invalid("Mã hóa đơn thay thế phải khác mã gốc.")
            amount=valid_amount(data,"replacement_amount")
            out.update(replacement_ref=replacement,replacement_amount=amount,review_amount_vnd=amount)
    return out

def roles(con,project,uid):
    return {row["role"] for row in con.execute("SELECT role FROM payment_roles WHERE project=? AND user=?",(project,uid))}

def may_view(row,role,uid,rs):
    if row["author"]==uid:
        return True
    return role=="manager" if row["kind"]=="contract" else bool(
        rs & {"finance_reviewer","final_approver","completion_recorder"})

def actions(row,role,uid,rs,prior):
    state=row["state"]
    if row["author"]==uid:
        return ["resubmit"] if state=="returned" else []
    if row["kind"]=="contract":
        return ["return","approve"] if state=="review" and role=="manager" else []
    if uid in prior:
        return []
    if state=="review" and "finance_reviewer" in rs:
        return ["return","review"]
    if state=="approval" and "final_approver" in rs:
        return ["return","approve"]
    if state=="approved" and "completion_recorder" in rs:
        return ["complete"]
    return []

def current_actions(con,row,role,uid,rs):
    prior={v["actor"] for v in con.execute("SELECT actor FROM commercial_events WHERE dossier=? AND revision=?",
                                            (row["id"],row["revision"]))}
    return actions(row,role,uid,rs,prior)

def view(con,row,role,uid,rs):
    out=dict(row)
    out["actions"]=current_actions(con,row,role,uid,rs)
    out["history"]=[{"revision":r["revision"],"created_at":r["created_at"],**json.loads(r["payload"])}
                    for r in con.execute("SELECT * FROM commercial_revisions WHERE dossier=? ORDER BY revision DESC",(row["id"],))]
    out["events"]=[dict(r) for r in con.execute(
        "SELECT version,revision,actor,action,reason,state,at FROM commercial_events WHERE dossier=? ORDER BY version DESC",(row["id"],))]
    return out

def list_cases(con,project,role,uid):
    rs=roles(con,project,uid)
    return [view(con,r,role,uid,rs) for r in con.execute(
        "SELECT * FROM commercial_cases WHERE project=? ORDER BY due,id",(project,)) if may_view(r,role,uid,rs)]

def inbox_rows(con,uid):
    # Only actionable rows (including a return to the author) may appear in any inbox.
    rows=con.execute("""
        SELECT c.*,m.role FROM commercial_cases c
        JOIN members m ON m.project=c.project AND m.user=?
        WHERE c.state IN ('review','approval','returned','approved')
    """,(uid,))
    return [{"kind":r["kind"],"id":r["id"],"project":r["project"],"title":r["title"],"due":r["due"]}
            for r in rows if current_actions(con,r,r["role"],uid,roles(con,r["project"],uid))]

def save_revision(con,row,data,uid,role,at):
    material=payload(con,row,data,uid,role)
    con.execute("INSERT INTO commercial_revisions VALUES(?,?,?,?)",
                (row["id"],row["revision"],json.dumps(material,ensure_ascii=False),at))

def event(con,row,uid,action,reason,at):
    con.execute("INSERT INTO commercial_events VALUES(?,?,?,?,?,?,?,?)",
                (row["id"],row["version"],row["revision"],uid,action,reason,row["state"],at))

def create(con,project,role,uid,data):
    kind=data.get("kind")
    if kind not in KINDS:
        invalid()
    due=data.get("due")
    try:
        if date.fromisoformat(due).isoformat()!=due:
            invalid("Hạn không hợp lệ.")
    except (ValueError,TypeError):
        invalid("Hạn không hợp lệ.")
    row={"id":secrets.token_hex(12),"project":project,"author":uid,"kind":kind,"title":info(data,"title",150),
         "due":due,"basis":ref(data,"basis"),"state":"review","revision":1,"version":1}
    at=int(time.time())
    con.execute("""INSERT INTO commercial_cases VALUES(:id,:project,:author,:kind,:title,:due,
                   :basis,:state,:revision,:version)""",row)
    save_revision(con,row,data,uid,role,at)
    event(con,row,uid,"submit","Trình bản mẫu",at)
    return view(con,row,role,uid,roles(con,project,uid))

def dossier(con,rid,uid,data):
    r=con.execute("""
        SELECT c.*,m.role FROM commercial_cases c JOIN members m ON m.project=c.project AND m.user=?
        WHERE c.id=?
    """,(uid,rid)).fetchone()
    if r is None:
        raise Error(404,"Không tìm thấy hồ sơ.")
    row=dict(r)
    role=row.pop("role")
    rs=roles(con,row["project"],uid)
    if not may_view(row,role,uid,rs):
        raise Error(404,"Không tìm thấy hồ sơ.")
    if data is None:
        return view(con,row,role,uid,rs)
    version=data.get("version")
    action=data.get("action")
    if type(version) is not int or version<1 or action not in ("resubmit","return","review","approve","complete"):
        invalid()
    if version!=row["version"]:
        raise Error(409,"Hồ sơ đã thay đổi. Tải lại trước khi xử lý.")
    if action not in current_actions(con,row,role,uid,rs):
        raise Error(403,"Không có quyền thực hiện bước này.")
    if "basis" in data and data["basis"]!=row["basis"]:
        invalid("Không đổi được tham chiếu gốc của hồ sơ.")
    at=int(time.time())
    row["version"]+=1
    if action=="resubmit":
        row["revision"]+=1
        row["state"]="review"
        save_revision(con,row,data,uid,role,at)
        reason="Trình bản mẫu mới"
    else:
        reason=info(data,"reason",1000)
        row["state"]={"return":"returned","review":"approval","approve":"approved","complete":"completed"}[action]
    con.execute("UPDATE commercial_cases SET state=?,version=?,revision=? WHERE id=?",
                (row["state"],row["version"],row["revision"],rid))
    event(con,row,uid,action,reason,at)
    return view(con,row,role,uid,rs)
