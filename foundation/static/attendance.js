"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const attendanceBase=base ? base.replace(/materials$/, "attendance") : null;
let accountId=null, busy=false, after=null, loadedRange=null, correcting=null;
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
function el(tag,text) { const node=document.createElement(tag); if (text!==undefined) node.textContent=text; return node; }
const vietnamDate=new Intl.DateTimeFormat("en-GB",{
  timeZone:"Asia/Ho_Chi_Minh",calendar:"gregory",numberingSystem:"latn",
  year:"numeric",month:"2-digit",day:"2-digit"
});
async function api(url,method="GET",payload=null) {
  const options={cache:"no-store",signal:AbortSignal.timeout(9000),headers:{},method};
  if (accountId) options.headers["X-CRM-Account"]=accountId;
  if (payload!==null) { options.headers["Content-Type"]="application/json"; options.body=JSON.stringify(payload); }
  const response=await fetch(url,options); let result={};
  try { result=await response.json(); } catch (_) { /* keep the generic message */ }
  if (!response.ok) throw Object.assign(new Error(result.message || "Không thực hiện được."),{status:response.status});
  return result;
}
async function run(fn) {
  if (busy) return; busy=true; syncPaging(); notice();
  try { await fn(); } catch (error) {
    if ([401,403,404].includes(error.status)) { $("workspace").hidden=true; }
    notice(error.message || "Không kết nối được. Vui lòng thử lại.");
  } finally { busy=false; syncPaging(); }
}
function entryRow(item) {
  const li=el("li","");
  li.append(el("strong",`${item.business_date} · ${item.crew} · ${item.member} · ${item.hours} giờ`));
  li.append(el("p",`Vai trò: ${item.role} · bản ${item.version} · ${item.state==="active"?"đang hiệu lực":"đã sửa"} · ${item.actor}`));
  for (const version of item.versions || []) {
    if (version.version===item.version) continue;
    li.append(el("p",`Bản ${version.version} (${version.state==="corrected"?"đã sửa":"hiệu lực"}): ${version.hours} giờ · ${version.role} · lý do: ${version.reason || "—"}`));
  }
  if (item.state==="active") {
    const correct=el("button","Sửa ngày công"); correct.type="button";
    correct.onclick=()=>{
      correcting={item};
      $("correct-target").textContent=`${item.business_date} · ${item.crew} · ${item.member} (bản ${item.version})`;
      $("correct-role").value=item.role; $("correct-hours").value=item.hours; $("correct-reason").value="";
      $("correct-form").hidden=false; $("correct-reason").focus();
    };
    li.append(correct);
  }
  return li;
}
function totalRows(result) {
  const items=[];
  for (const total of result.totals) {
    items.push(el("li",`${total.business_date} · ${total.crew}: ${total.hours} giờ · ${total.member_count} người`));
  }
  items.push(el("li",`Tổng đang hiệu lực: ${result.active_hours_total} giờ · ${result.active_entries} dòng`));
  return items;
}
function readRange() {
  return {from:$("range-from").value,to:$("range-to").value};
}
function hasUnappliedRange() {
  const {from,to}=readRange();
  return !loadedRange || from!==loadedRange.from || to!==loadedRange.to;
}
function syncPaging() {
  const more=$("more");
  more.hidden=!after;
  more.disabled=busy || hasUnappliedRange();
}
async function load(append=false) {
  if (append && (!after || hasUnappliedRange())) return;
  const {from,to}=append ? loadedRange : readRange();
  const query=`?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`
    +(append ? `&after=${encodeURIComponent(after)}` : "");
  const result=await api(attendanceBase+query);
  if (typeof result.account_id!=="string" || (accountId && result.account_id!==accountId)) {
    throw Object.assign(new Error("Phiên đăng nhập đã thay đổi. Hãy chọn lại dự án."),{status:403});
  }
  const invalidPage="Không đọc được dữ liệu chấm công. Vui lòng thử lại.";
  if (!Array.isArray(result.items) || (!append && !Array.isArray(result.totals))
      || (result.after!==null && typeof result.after!=="string")) throw new Error(invalidPage);
  // Build detached rows before replacing totals, entries or the cursor.
  let rows, totals;
  try {
    rows=result.items.map(entryRow);
    if (!append) totals=totalRows(result);
  } catch (_) { throw new Error(invalidPage); }
  accountId=result.account_id; $("context").textContent=result.project_name; $("account").textContent=result.account_name;
  $("workspace").hidden=false;
  if (append) $("entries").append(...rows);
  else {
    $("totals").replaceChildren(...totals);
    $("entries").replaceChildren(...rows);
  }
  after=result.after;
  if (!append) {
    loadedRange={from,to};
    $("loaded-range").textContent=`Đang xem: ${from} → ${to}`;
  }
}
function prefillDates() {
  const {year,month,day}=Object.fromEntries(
    vietnamDate.formatToParts(new Date()).map(({type,value})=>[type,value]));
  const today=`${year}-${month}-${day}`;
  // UTC is used only for calendar arithmetic on the Vietnam date.
  const start=new Date(today+"T00:00:00Z");
  start.setUTCDate(start.getUTCDate()-6);
  if (!$("range-from").value) $("range-from").value=start.toISOString().slice(0,10);
  if (!$("range-to").value) $("range-to").value=today;
  if (!$("record-date").value) $("record-date").value=today;
}
$("reload").onclick=()=>run(()=>load(false));
$("range-load").onclick=()=>run(()=>load(false));
$("more").onclick=()=>run(()=>load(true));
$("range-from").oninput=$("range-to").oninput=syncPaging;
$("correct-dismiss").onclick=()=>{ correcting=null; $("correct-form").hidden=true; };
$("record-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  await api(attendanceBase,"POST",{action:"record",key:crypto.randomUUID(),
    business_date:$("record-date").value,crew:$("record-crew").value,
    member:$("record-member").value,role:$("record-role").value,hours:$("record-hours").value});
  event.target.reset(); prefillDates(); await load(false);
});
$("correct-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!correcting) return;
  await api(attendanceBase,"POST",{action:"correct",key:crypto.randomUUID(),
    entry_id:correcting.item.entry_id,expected_version:correcting.item.version,
    role:$("correct-role").value,hours:$("correct-hours").value,reason:$("correct-reason").value});
  correcting=null; $("correct-form").hidden=true; await load(false);
});
async function start() {
  if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư.");
  prefillDates(); await load(false);
}
void run(start);
