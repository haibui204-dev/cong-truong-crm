#!/usr/bin/env python3
"""Build a disposable, local-only CRM copy from a minimized structural CSV."""
import argparse, csv, io, json, os, re, shutil, sys, tempfile
from pathlib import Path

HEADER = ["entity", "type", "status", "role", "due_bucket"]
SPECS = {
    "project": ({"project"}, {"active", "planned", "done"}, {"pm"}),
    "task": ({"task"}, {"todo", "doing", "blocked", "done"}, {"pm", "site", "finance", "director"}),
    "request": ({"payment","purchase","change","letter"}, {"draft","submitted","reviewed","returned","approved","rejected"}, {"pm","site","finance","director"}),
}
OFFSETS = {"overdue": -2, "today": 0, "this_week": 3, "later": 14}
LIMITS = {"project": 1, "task": 50, "request": 50}

def structural_rows(path):
    with path.open("rb") as f:
        raw = f.read(65_537)
    if len(raw) > 65_536:
        raise ValueError("CSV vượt 64 KiB.")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if next(reader, None) != HEADER:
        raise ValueError("Tiêu đề CSV không đúng mẫu hoặc có cột thừa.")
    data = {k: [] for k in LIMITS}
    for number, fields in enumerate(reader, 2):
        if len(fields) != len(HEADER):
            raise ValueError(f"Số cột không hợp lệ tại dòng {number}.")
        entity, kind, status, role, bucket = fields
        spec = SPECS.get(entity)
        if not spec or kind not in spec[0] or status not in spec[1] or role not in spec[2] or bucket not in OFFSETS:
            raise ValueError(f"Giá trị không nằm trong danh mục cho phép tại dòng {number}.")
        data[entity].append((kind,status,role,OFFSETS[bucket]))
        if len(data[entity]) > LIMITS[entity]:
            raise ValueError(f"Vượt giới hạn số dòng tại dòng {number}.")
    if len(data["project"]) != 1 or not (data["task"] or data["request"]):
        raise ValueError("Cần đúng một dự án và ít nhất một dòng công việc hoặc hồ sơ.")
    return data

OVERLAY = """
(() => {
 const original=CRM, rows=__ROWS__;
 const assignment=(kind,actor)=>{
   if(kind==='payment'){
      const pair={site:['finance','pm'],pm:['finance','director'],finance:['director','pm'],director:['finance','pm']};
      return pair[actor];
   }
   return actor==='pm'?['site','director']:['pm','pm'];
 };
 function seed(){
  const due=(d)=>original.shift(original.today(),d);
  const project={id:'DA-MAU-01',name:'Công trường mẫu',customer:'KH-MAU-01',location:'',
    due:due(rows.project[0][3]),manager:'pm',phase:rows.project[0][1],scope:'Phạm vi minh họa; không sao chép nội dung nghiệp vụ.',color:'mint'};
  return {version:1,sequence:1000,customers:[{id:project.customer,name:'Chủ đầu tư mẫu',type:'Chủ đầu tư',contact:'',next:'',stage:'active'}],
    projects:[project],
    tasks:rows.task.map(([,status,owner,offset],i)=>({id:'CV-MAU-'+(i+1),title:'Công việc mẫu '+(i+1),project:project.id,
      owner,due:due(offset),priority:'normal',status,note:'Phạm vi minh họa',acceptance:'Kết quả minh họa',workstream:'Hạng mục mẫu'})),
    proposals:rows.request.map(([kind,status,owner,offset],i)=>{
      const [reviewer,approver]=assignment(kind,owner);
      return {id:'HS-MAU-'+(i+1),title:'Hồ sơ mẫu '+(i+1),project:project.id,kind,amount:0,status,owner,reviewer,approver,
        due:due(offset),detail:'Mẫu trạng thái. Không sao chép nội dung, số tiền hay chứng từ.',evidence:'',history:[]};
    }),obligations:[],settlements:[]};
 }
 window.CRM={...original,seed};
})();
"""

def build(data):
    app = Path(__file__).resolve().parent.parent / "site"
    html = (app / "index.html").read_text(encoding="utf-8")
    js = (app / "app.js").read_text(encoding="utf-8")
    script = '<script src="app.js" defer></script>'
    # Isolate storage even if a developer uses the same localhost origin as the demo.
    key = re.search(r"const STORE='[^']+';", js)
    if html.count(script) != 1 or key is None:
        raise ValueError("Phiên bản CRM không tương thích; không tạo bản clone.")
    dest = Path(tempfile.mkdtemp(prefix="cong-truong-crm-dev-", dir="/tmp"))
    try:
        for f in ("model.js", "styles.css"):
            shutil.copyfile(app / f, dest / f)
        (dest / "app.js").write_text(js[:key.start()]+"const STORE='dev-snapshot-"+dest.name+"';"+js[key.end():],encoding="utf-8")
        (dest / "index.html").write_text(html.replace(script,'<script src="dev-seed.js" defer></script>\n'+script),encoding="utf-8")
        (dest / "dev-seed.js").write_text(OVERLAY.replace("__ROWS__", json.dumps(data, separators=(",",":"))),encoding="utf-8")
    except BaseException:
        shutil.rmtree(dest)
        raise
    return dest

def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("csv", type=Path)
    args.add_argument("--check-only", action="store_true")
    options=args.parse_args()
    os.umask(0o077)
    try:
        data=structural_rows(options.csv)
        result={"counts":{k:len(v) for k,v in data.items()}}
        if not options.check_only:
            result["temporary_folder"]=str(build(data))
        print(json.dumps(result))
        return 0
    except (OSError, ValueError, csv.Error):
        print("Không tạo bản dev: CSV không hợp lệ, không đọc được hoặc không tương thích. Chỉ dùng đúng cấu trúc mẫu.", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
