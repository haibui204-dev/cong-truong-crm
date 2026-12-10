"""Load only allowlisted shape data into a brand-new, local FastCons development fixture."""
import argparse
from contextlib import closing
import csv
import io
import os
from pathlib import Path
import sqlite3
from server import db, init

HEADER = ["kind", "observed_state"]
KINDS = {"settlement", "contract", "technical", "advance", "payment"}
STATES = {"approved", "completed", "cancelled", "rejected"}

def read_shape(source):
    with source.open("rb") as f:
        raw = f.read(4097)
    if len(raw) > 4096:
        raise ValueError("Mẫu cấu trúc vượt giới hạn.")
    r = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    if next(r, None) != HEADER:
        raise ValueError("Chỉ nhận hai cột cấu trúc đã định.")
    result=[]
    for row in r:
        if len(row)!=2 or row[0] not in KINDS or row[1] not in STATES or len(result)>=50:
            raise ValueError("Mẫu chứa giá trị ngoài danh mục hoặc hơn 50 dòng.")
        result.append(tuple(row))
    if not result:
        raise ValueError("Mẫu trống.")
    return result

def make_fixture(source, target):
    shape=read_shape(source)
    fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.close(fd)
    try:
        users=init(target)
        with closing(db(target)) as con, con:
            con.execute("INSERT INTO projects VALUES('C','Dự án tham chiếu ẩn danh')")
            # Current main added members.active; name the written columns so the
            # fixture stays valid as the schema grows.
            con.execute("INSERT INTO members(project,user,role) VALUES('C','pm-a','manager')")
            con.executemany("INSERT INTO intake_samples VALUES('C',?,?,?)",
                            [(idx,*row) for idx,row in enumerate(shape,1)])
        return users,len(shape)
    except BaseException:
        target.unlink(missing_ok=True)
        raise

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("shape", type=Path)
    parser.add_argument("database",type=Path)
    parser.add_argument("--show-demo-passwords", action="store_true",help="In mật khẩu giả một lần trên máy đang chạy.")
    options=parser.parse_args()
    os.umask(0o077)
    try:
        users,count=make_fixture(options.shape,options.database)
    except (ValueError,OSError,csv.Error,sqlite3.Error):
        parser.exit(1,"Không tạo được fixture mới; kiểm tra định dạng, thư mục và tên tệp.\n")
    print(f"Đã tạo {count} dòng mẫu trong dự án C, không ghi hồ sơ thật.")
    if options.show_demo_passwords:
        for username,password in users.items():
            print(f"{username}: {password}")
