"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project) ? project.replace(/materials$/, "schedule") : null;
const DAY_MS=86400000;
let busy=false, pending=null, saved=null, conflict=false, accountId=null, page=null, draftBase=null, stale=false, boqOptions=[];
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
async function api(url, record) {
  const options={cache:"no-store",signal:AbortSignal.timeout(9000),headers:{}};
  if (accountId) options.headers["X-CRM-Account"]=accountId;
  if (record) Object.assign(options,{method:"POST",headers:{...options.headers,"Content-Type":"application/json"},body:JSON.stringify(record)});
  const response=await fetch(url,options); let result={};
  try { result=await response.json(); } catch (_) { /* A malformed response is not an acknowledgement. */ }
  if (!response.ok) throw Object.assign(new Error(result.message || "Không tải được dữ liệu."),{status:response.status});
  return result;
}
function controls() {
  for (const el of $("workspace").querySelectorAll("input,select,button")) el.disabled=busy || Boolean(pending && el.id!=="retry") || Boolean(saved && el.id!=="refresh-saved") || Boolean(conflict && el.id!=="latest");
  $("retry-panel").hidden=!pending; $("saved-panel").hidden=!saved; $("conflict").hidden=!conflict;
  $("add-row").hidden=Boolean(page?.current_revision);
  if (stale) for (const el of $("editor").querySelectorAll("input,select,button")) el.disabled=true;
  if (!busy && !pending && !saved && !conflict && !$("add-row").hidden) $("add-row").disabled=$("edit-rows").children.length>=100;
}
function clearPrivate() {
  $("workspace").hidden=true; $("schedule-plot").hidden=true; $("context").textContent=""; $("account").textContent="";
  for (const id of ["chart","timeline","edit-rows","summary"]) $(id).replaceChildren();
  $("editor").reset(); $("editor").hidden=true; pending=saved=null; conflict=false; accountId=page=draftBase=null; stale=false; boqOptions=[];
}
async function run(fn) {
  if (busy) return; busy=true; controls(); notice();
  try { await fn(); } catch (error) {
    if ([401,403,404].includes(error.status)) { clearPrivate(); $("retry-project").hidden=false; }
    notice(saved ? "Đã lưu tiến độ. Hãy tải lại để xem kết quả." : pending ? "Chưa xác nhận được kết quả. Hãy thử lại cùng lần gửi." : error.message || "Không kết nối được. Vui lòng thử lại.");
  } finally { busy=false; controls(); }
}
function el(tag,text) { const node=document.createElement(tag); node.textContent=text; return node; }
function day(value) { return Date.parse(value+"T00:00:00Z"); }
function drawSchedule(items) {
  const chart=$("chart"), timeline=$("timeline");
  chart.replaceChildren(); timeline.replaceChildren();
  $("schedule-plot").hidden=!items.length;
  if (!items.length) return;

  const names=new Map(items.map(item=>[item.id,item.title]));
  const dates=items.flatMap(item=>[item.start_on,item.finish_on,item.baseline_start_on,item.baseline_finish_on]).map(day);
  const min=Math.min(...dates), max=Math.max(...dates);
  const days=(max-min)/DAY_MS+1;
  const labels=[min];
  if (days>2 && days%2) labels.push(min+(days-1)/2*DAY_MS);
  if (days>1) labels.push(max);
  for (const value of labels) {
    const date=new Date(value).toISOString().slice(0,10);
    const label=el("time",date); label.dateTime=date; timeline.append(label);
  }
  for (const item of items) {
    const row=el("article",""); row.className="schedule-item"; row.setAttribute("role","listitem");
    const milestone=item.kind==="milestone";
    row.append(el("strong",item.title+(milestone ? " · Mốc" : " · Công việc")));
    row.append(el("p",`Bản đang xem: ${item.start_on} → ${item.finish_on} · Gốc: ${item.baseline_start_on} → ${item.baseline_finish_on}`));
    row.append(el("p",`Chênh lệch so với gốc: bắt đầu ${item.start_delta_days >= 0 ? "+" : ""}${item.start_delta_days} ngày, kết thúc ${item.finish_delta_days >= 0 ? "+" : ""}${item.finish_delta_days} ngày`));
    const dependency=el("p","Phụ thuộc: "+(item.predecessor_ids.map(id=>names.get(id)).join(", ") || "Không"));
    if (item.predecessor_ids.length) dependency.className="schedule-dependency";
    row.append(dependency);
    if (item.boq_code) row.append(el("p","BoQ: "+item.boq_code));
    const track=el("div",""); track.className="track"; track.setAttribute("aria-hidden","true");
    const ranges=[[item.start_on,item.finish_on,"selected"],[item.baseline_start_on,item.baseline_finish_on,"baseline"]];
    for (const [start,finish,kind] of ranges) {
      const mark=el("span",""); mark.className=`schedule-mark ${kind} ${milestone ? "milestone" : "task"}`;
      const offset=(day(start)-min)/DAY_MS;
      mark.style.left=((offset+(milestone ? .5 : 0))/days*100)+"%";
      if (!milestone) mark.style.width=((day(finish)-day(start))/DAY_MS+1)/days*100+"%";
      track.append(mark);
    }
    row.append(track); chart.append(row);
  }
}
function render(data) {
  page=data; $("context").textContent=data.project_name; $("account").textContent=data.account_name;
  $("revision").max=String(data.current_revision || 1); $("revision-picker").hidden=!data.current_revision;
  $("summary").textContent=data.revision ? `Phiên bản ${data.revision} / ${data.current_revision} · BoQ ${data.boq_version}` : `Chưa có kế hoạch · BoQ hiện tại: ${data.current_boq_version}`;
  $("empty").hidden=Boolean(data.items.length);
  $("empty").textContent=data.current_boq_version ? "Chưa có tiến độ. Quản lý có thể lập kế hoạch gốc." : "Hãy nhập một phiên bản BoQ trước khi lập kế hoạch gốc.";
  drawSchedule(data.items);
}
function field(label,name,type,value="",maxLength) {
  const wrapper=el("label",label), input=document.createElement("input"); input.name=name; input.type=type; input.value=value || "";
  if (maxLength) input.maxLength=maxLength; wrapper.append(input); return wrapper;
}
function editorRow(item={}, index=0, revision=false) {
  const fs=document.createElement("fieldset"); fs.dataset.id=item.id || crypto.randomUUID(); fs.append(el("legend",`Dòng ${index+1}`));
  if (!revision) {
    const title=field("Tên công việc / mốc","title","text",item.title,150); title.querySelector("input").required=true; fs.append(title);
    const kind=el("label","Loại"), select=document.createElement("select"); select.name="kind"; select.add(new Option("Công việc","task")); select.add(new Option("Mốc","milestone")); select.value=item.kind || "task"; kind.append(select); fs.append(kind);
    const boqLabel=el("label","Dòng BoQ (không bắt buộc)"), boq=document.createElement("select"); boq.name="boq_item_id";
    boq.add(new Option("Không liên kết", "")); for (const option of boqOptions) boq.add(new Option(option.code+" · "+option.name,option.id));
    boqLabel.append(boq); fs.append(boqLabel);
    fs.append(field("Dòng phụ thuộc trước (số dòng, cách nhau bằng dấu phẩy; tối đa 10)","predecessors","text","",40));
  } else fs.append(el("strong",item.title+(item.kind==="milestone" ? " · Mốc" : "")));
  for (const [label,name] of [["Bắt đầu","start_on"],["Kết thúc","finish_on"]]) { const f=field(label,name,"date",item[name]); f.querySelector("input").required=true; fs.append(f); }
  if (!revision) { const remove=el("button","Xóa dòng"); remove.type="button"; remove.onclick=()=>{ if ([...$("edit-rows").querySelectorAll('[name="predecessors"]')].some(input=>input.value.trim())) { notice("Xóa các số dòng phụ thuộc trước khi xóa một dòng."); return; } fs.remove(); renumber(); controls();}; fs.append(remove); }
  return fs;
}
function renumber() { [...$("edit-rows").children].forEach((row,i)=>{row.querySelector("legend").textContent=`Dòng ${i+1}`;}); }
function buildEditor(data) {
  stale=false; $("editor").hidden=data.role!=="manager" || (!data.current_revision && !data.current_boq_version) || (data.revision && data.revision!==data.current_revision);
  if ($("editor").hidden) { $("edit-rows").replaceChildren(); return; }
  const revision=Boolean(data.current_revision); draftBase=data.current_revision;
  $("editor-title").textContent=revision ? "Điều chỉnh ngày tiến độ" : "Lập kế hoạch gốc";
  $("editor-help").textContent=revision ? "Các ngày gốc và liên kết công việc được giữ nguyên. Kiểm tra tất cả ngày trước khi lưu." : `Tối đa 100 dòng. Mốc có ngày bắt đầu và kết thúc giống nhau. Kế hoạch gắn với BoQ hiện tại (${data.current_boq_version}).`;
  $("edit-rows").replaceChildren();
  (revision ? data.items : [{}]).forEach((item,i)=>$("edit-rows").append(editorRow(item,i,revision)));
}
async function load(version, rebuild=true) {
  const result=await api(base+(version ? "/"+version : ""));
  if (typeof result.account_id!=="string" || (accountId && result.account_id!==accountId)) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi. Hãy chọn lại dự án."),{status:403});
  accountId=result.account_id;
  if (rebuild && result.role==="manager" && !result.current_revision && result.current_boq_version) {
    const options=[]; let after=null, count=0;
    do {
      const boq=await api(base.replace(/schedule$/, "boq")+"/"+result.current_boq_version+(after ? "?after="+encodeURIComponent(after) : ""));
      options.push(...boq.items.filter(item=>item.unit)); count+=boq.items.length; after=boq.after;
      if (count>200 || (count>=200 && after)) throw new Error("Danh sách BoQ vượt giới hạn.");
    } while (after);
    boqOptions=options;
  }
  render(result); if (rebuild || result.role!=="manager") buildEditor(result);
  $("workspace").hidden=false; $("retry-project").hidden=true;
}
function payload() {
  const rows=[...$("edit-rows").children]; if (!rows.length || rows.length>100) throw new Error("Cần từ 1 đến 100 dòng.");
  const items=rows.map(row=>{
    const get=name=>row.querySelector(`[name="${name}"]`)?.value.trim() || "";
    const result={id:row.dataset.id,start_on:get("start_on"),finish_on:get("finish_on")};
    if (!draftBase) {
      const raw=get("predecessors"); const numbers=raw ? raw.split(",").map(v=>v.trim()) : [];
      if (numbers.length>10 || numbers.some(v=>!/^\d+$/.test(v) || +v<1 || +v>rows.length)) throw new Error("Số dòng phụ thuộc không hợp lệ (tối đa 10).");
      Object.assign(result,{title:get("title"),kind:get("kind"),boq_item_id:get("boq_item_id") || null,predecessor_ids:numbers.map(v=>rows[+v-1].dataset.id)});
    }
    return result;
  });
  const result={key:crypto.randomUUID(),base_revision:draftBase,items}; if (!draftBase) result.boq_version=page.current_boq_version; return result;
}
async function refreshSaved() { await load(); saved=null; notice("Đã lưu tiến độ."); }
async function send() {
  try {
    const receipt=await api(base,pending);
    if (!receipt || receipt.revision!==pending.base_revision+1 || !Number.isInteger(receipt.boq_version)) throw new Error("Chưa xác nhận được kết quả.");
    saved=receipt;
  } catch (error) {
    if ([401,403,404].includes(error.status)) { pending=null; throw error; }
    if ([400,409,413].includes(error.status)) {
      pending=null; if (error.status===409) { conflict=true; notice("Tiến độ đã thay đổi. Hãy tải bản mới nhất và kiểm tra."); return; }
    }
    throw error;
  }
  pending=null; await refreshSaved();
}
$("add-row").onclick=()=>{ if ($("edit-rows").children.length<100) $("edit-rows").append(editorRow({},$("edit-rows").children.length)); controls(); };
$("editor").onsubmit=e=>{ e.preventDefault(); void run(async()=>{ pending=payload(); await send(); }); };
$("retry").onclick=()=>run(send); $("refresh-saved").onclick=()=>run(refreshSaved);
$("latest").onclick=()=>run(async()=>{ await load(null,false); conflict=false; stale=true; notice("Đã tải bản mới nhất. Nội dung cũ được giữ trong biểu mẫu để đối chiếu; chọn Tải bản mới nhất để bắt đầu chỉnh sửa trên bản mới."); });
$("reload").onclick=()=>run(()=>load()); $("retry-project").onclick=()=>run(start);
$("revision-picker").onsubmit=e=>{ e.preventDefault(); void run(()=>load(Number($("revision").value))); };
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await load(); }
void run(start);
