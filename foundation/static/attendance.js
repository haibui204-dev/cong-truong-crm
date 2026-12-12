"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const attendanceBase=base ? base.replace(/materials$/, "attendance") : null;
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const REJECTED_WRITE=[400,401,403,404,405,409,422];
const PENDING_WRITE_NOTICE="Chưa xác nhận lệnh đã được ghi. Kiểm tra kết quả ghi hoặc gửi lại lệnh gốc trong thẻ này. Không tải lại trang hoặc tạo lệnh mới.";
function pendingWriteNotice() { return receiptOnly ? "Chưa xác nhận lệnh. Chỉ kiểm tra biên nhận; không gửi lại hoặc tạo lệnh mới." : PENDING_WRITE_NOTICE; }
let accountId=null, busy=false, after=null, loadedRange=null, correcting=null;
const pendingWrites=new Map();
let receiptOnly=false;
function hideProject() {
  if (pendingWrites.size) receiptOnly=true;
  $("workspace").hidden=true;
}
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
  const response=await fetch(url,options); let result;
  try { result=await response.json(); } catch (_) { /* handled below */ }
  const failure=typeof result?.message==="string" && result.message;
  if (!response.ok) throw Object.assign(new Error(failure || "Không thực hiện được."),{
    status:response.status, definitive:Boolean(failure) && REJECTED_WRITE.includes(response.status)
  });
  // An unreadable successful response is never an empty success: the write
  // may have committed, so it stays an unknown outcome for the caller.
  if (!result || typeof result!=="object" || Array.isArray(result)) {
    throw new Error("Phản hồi không hợp lệ. Vui lòng thử lại.");
  }
  return result;
}
async function run(fn) {
  if (busy) return; busy=true; syncPaging(); notice();
  try { await fn(); } catch (error) {
    if ([401,403,404].includes(error.status)) { hideProject(); }
    notice((error.message || "Không kết nối được. Vui lòng thử lại.")+(pendingWrites.size ? " "+pendingWriteNotice() : ""));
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
      if (pendingWrites.has("correct")) { notice(pendingWriteNotice()); return; }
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
  if (!pendingWrites.size) receiptOnly=false;
  $("pending-panel").hidden=pendingWrites.size===0;
  $("check-write").disabled=busy;
  $("retry-write").disabled=busy || receiptOnly || $("workspace").hidden;
  $("receipt-only").hidden=!receiptOnly;
  $("project-recovery").hidden=!accountId || !$("workspace").hidden;
  $("refresh-project").disabled=busy;
}
async function load(append=false, recoveryRange=null) {
  if (append && (!after || hasUnappliedRange())) return;
  const {from,to}=append ? loadedRange : recoveryRange || readRange();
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
    $("list-stale").hidden=true;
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
const validId=value=>typeof value==="string" && UUID.test(value);
const sameId=(actual,expected)=>validId(actual) && typeof expected==="string"
  && actual.toLowerCase()===expected.toLowerCase();
// Align command text with the server's strip operation.
const commandText=value=>value.replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu,"");
// Server hours are rendered with exactly two decimals.
const hoursText=value=>{ const [whole,frac=""]=String(value).split("."); return whole+"."+(frac+"00").slice(0,2); };
function matchesWrite(result,payload) {
  if (!result || result.action!==payload.action) return false;
  if (payload.action==="record") {
    return validId(result.entry_id) && result.business_date===payload.business_date
      && result.crew===payload.crew && result.member===payload.member && result.role===payload.role
      && hoursText(result.hours)===hoursText(payload.hours) && result.version===1 && result.state==="active";
  }
  return validId(result.entry_id) && sameId(result.supersedes_id,payload.entry_id)
    && result.version===payload.expected_version+1 && result.state==="active"
    && result.role===payload.role && hoursText(result.hours)===hoursText(payload.hours)
    && result.reason===payload.reason;
}
// One reusable pending-write helper for both attendance forms: the payload
// and key are minted once and kept until a matching receipt is confirmed.
const WRITES={
  record:{url:attendanceBase,form:"record-form",success:"Đã ghi nhận ngày công.",
    build:()=>({action:"record",business_date:$("record-date").value,crew:commandText($("record-crew").value),
      member:commandText($("record-member").value),role:commandText($("record-role").value),
      hours:$("record-hours").value})},
  correct:{url:attendanceBase,form:"correct-form",success:"Đã ghi bản sửa ngày công.",
    build:()=>{ if (!correcting) throw new Error("Hãy chọn ngày công cần sửa.");
      return {action:"correct",entry_id:correcting.item.entry_id,expected_version:correcting.item.version,
        role:commandText($("correct-role").value),hours:$("correct-hours").value,
        reason:commandText($("correct-reason").value)}; }}
};
function finishWrite(slot,pending) {
  pendingWrites.delete(slot); syncPaging();
  const spec=WRITES[slot];
  // Only clear the record form when it still holds the confirmed payload;
  // edits made while the outcome was unknown belong to the user.
  let unchanged=false;
  try { unchanged=JSON.stringify(spec.build())===pending.fingerprint; } catch (_) {}
  if (slot==="record" && unchanged) { $(spec.form).reset(); prefillDates(); }
  if (slot==="correct") { correcting=null; $("correct-form").hidden=true; }
  return spec.success;
}
async function refreshAfterWrite(message) {
  try {
    await load(false);
    notice(message);
  } catch (error) {
    // The write itself is confirmed; only the refresh failed. This is a
    // saved outcome, distinct from an unknown pending outcome.
    if ([401,403,404].includes(error.status)) hideProject();
    $("list-stale").hidden=false;
    notice(message+" Chưa tải lại được dữ liệu. Bấm Tải bản mới nhất, không ghi lại lệnh đã xác nhận.");
  }
}
async function sendWrite(slot,pending,retrying) {
  try {
    // Use the original command, not form fields that may have changed since.
    const result=await api(pending.url,"POST",{...pending.payload,key:pending.key});
    if (!matchesWrite(result,pending.payload)) throw new Error("Phản hồi ghi không hợp lệ.");
  } catch (error) {
    // A subsequent rejection does not resolve an earlier lost response. In
    // particular, the server can reject authorization before checking any
    // existing command receipt.
    if (!retrying && error.definitive) {
      pendingWrites.delete(slot); syncPaging();
      if ([401,403,404].includes(error.status)) hideProject();
      notice(error.message);
      return;
    }
    if ([401,403].includes(error.status)) hideProject();
    notice(([401,403].includes(error.status) ? "Khôi phục quyền rồi tiếp tục trong thẻ này. " : "")+pendingWriteNotice());
    return;
  }
  const message=finishWrite(slot,pending);
  await refreshAfterWrite(message+(pendingWrites.size ? " "+pendingWriteNotice() : ""));
}
async function saveWrite(slot) {
  if (receiptOnly) { notice("Chỉ kiểm tra biên nhận; chưa tạo hoặc gửi lại lệnh."); return; }
  const payload=WRITES[slot].build();
  const fingerprint=JSON.stringify(payload);
  const prior=pendingWrites.get(slot);
  if (prior && prior.fingerprint!==fingerprint) {
    notice(pendingWriteNotice());
    return;
  }
  const pending=prior || {key:crypto.randomUUID(),fingerprint,payload,url:WRITES[slot].url};
  pendingWrites.set(slot,pending); syncPaging();
  await sendWrite(slot,pending,Boolean(prior));
}
async function retryWrites() {
  await run(async()=>{
    if (receiptOnly || $("workspace").hidden) return;
    for (const [slot,pending] of [...pendingWrites]) {
      if (receiptOnly || $("workspace").hidden) break;
      await sendWrite(slot,pending,true);
    }
  });
}
async function checkWrites() {
  await run(async()=>{
    if (!accountId) return;
    const confirmed=[];
    for (const [slot,pending] of [...pendingWrites]) {
      try {
        // Scoped by workspace, project, account, and the original key. A
        // missing receipt can race an in-flight POST, so only a matching
        // positive result resolves the pending write.
        const result=await api(`${pending.url}/commands/${encodeURIComponent(pending.key)}`);
        if (matchesWrite(result,pending.payload)) confirmed.push(finishWrite(slot,pending));
      } catch (error) {
        if ([401,403].includes(error.status)) hideProject();
      }
    }
    const remaining=pendingWrites.size ? pendingWriteNotice() : "";
    if (confirmed.length) {
      $("list-stale").hidden=false;
      notice([...confirmed,remaining].filter(Boolean).join(" "));
    } else notice(remaining);
  });
}
$("reload").onclick=()=>run(async()=>{ await load(false); if (pendingWrites.size) notice(pendingWriteNotice()); });
$("range-load").onclick=()=>run(async()=>{ await load(false); if (pendingWrites.size) notice(pendingWriteNotice()); });
$("refresh-project").onclick=()=>run(async()=>{ if (accountId) await load(false, loadedRange); });
$("check-write").onclick=()=>checkWrites();
$("retry-write").onclick=()=>retryWrites();
$("more").onclick=()=>run(()=>load(true));
$("range-from").oninput=$("range-to").oninput=syncPaging;
$("correct-dismiss").onclick=()=>{
  if (pendingWrites.has("correct")) { notice(pendingWriteNotice()); return; }
  correcting=null; $("correct-form").hidden=true;
};
$("record-form").onsubmit=event=>run(async()=>{ event.preventDefault(); await saveWrite("record"); });
$("correct-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!correcting) return;
  await saveWrite("correct");
});
async function start() {
  if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư.");
  prefillDates(); await load(false);
}
void run(start);
