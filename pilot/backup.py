"""Copy an isolated synthetic pilot database to a new SQLite file and verify it."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3

REQUIRED = {"users", "projects", "members", "tasks", "audit", "proposals",
            "proposal_revisions", "proposal_decisions", "obligations", "payment_records",
            "travel_requests", "travel_decisions", "correspondence", "sessions", "suppliers", "intake_samples",
            "payment_roles", "payment_cases", "payment_case_events",
            "technical_cases", "technical_revisions", "technical_decisions",
            "commercial_cases", "commercial_revisions", "commercial_events"}

def verify(con):
    tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not REQUIRED.issubset(tables):
        raise ValueError("Thiếu bảng CRM M1; hãy kiểm tra nguồn.")
    if list(con.execute("PRAGMA integrity_check")) != [("ok",)]:
        raise ValueError("Bản sao không đạt kiểm tra SQLite.")
    if con.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise ValueError("Bản sao có liên kết dữ liệu không hợp lệ.")
    if con.execute("""
        SELECT 1 FROM obligations o LEFT JOIN payment_records p
        ON o.project=p.project AND o.id=p.obligation
        GROUP BY o.project,o.id HAVING COALESCE(SUM(p.amount_vnd),0)>o.amount_vnd
    """).fetchone() is not None:
        raise ValueError("Bản sao có chứng từ vượt nghĩa vụ.")

def copy_database(source, target):
    """Never overwrite. The target directory must be private and already exist."""
    source = Path(source).resolve(strict=True)
    target = Path(target)
    if not source.is_file():
        raise ValueError("Nguồn không phải tệp.")
    with closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True,timeout=5)) as src:
        # Refuse a non-CRM/partial source before creating an output.
        verify(src)
        fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(target,timeout=5)) as dst, dst:
                src.backup(dst,pages=128, sleep=.05)
                # A restored copy must not revive sessions from before the incident.
                dst.execute("DELETE FROM sessions")
                verify(dst)
        except BaseException:
            target.unlink(missing_ok=True)
            raise

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("target",type=Path)
    args=parser.parse_args()
    try:
        copy_database(args.source,args.target)
    except (ValueError,OSError,sqlite3.Error) as exc:
        parser.exit(1,f"Không ghi bản sao: {exc}\n")
    print("Bản sao CRM M1 đạt kiểm tra; phiên đăng nhập cũ không được khôi phục.")
