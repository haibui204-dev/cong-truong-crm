"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project) ? project.replace(/materials$/, "diary") : null;
const projectBase=base ? base.replace(/\/diary$/, "") : null;
const quantityBase=projectBase ? projectBase + "/quantities" : null;
const STATES={draft:"Nháp",submitted:"Đã trình",approved:"Đã duyệt",reopened:"Mở lại"};
const ACTIONS={save:"Lưu bản",submit:"Trình duyệt",approve:"Duyệt",reopen:"Mở lại"};
const WEATHERS={sunny:"Nắng",cloudy:"Nhiều mây",rain:"Mưa",storm:"Mưa lớn / bão"};
const UNITS={m:"m",m2:"m²",m3:"m³",kg:"kg",t:"tấn",cai:"cái",bo:"bộ",cong:"công",ls:"lô"};
const QUANTITY_UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const REJECTED_WRITE=[400,401,403,404,405,409,422];
// Match the diary body limit and its application-level structured rejection.
const DAY_MAX_BODY_BYTES=64*1024;
const DAY_BODY_LIMIT_MESSAGE="Dữ liệu gửi vượt giới hạn.";
const QUANTITY_PENDING_NOTICE="Chưa xác nhận lệnh khối lượng đã được ghi. Kiểm tra kết quả ghi hoặc gửi lại lệnh gốc trong thẻ này. Không tải lại trang hoặc tạo lệnh khối lượng mới.";
function quantityPendingNotice() { return quantityReceiptOnly ? "Chưa xác nhận lệnh. Chỉ kiểm tra biên nhận; không gửi lại hoặc tạo lệnh mới." : QUANTITY_PENDING_NOTICE; }
let busy=false, pending=null, saved=null, conflict=false, accountId=null;
let dayReceiptOnly=false, resumeDate=null;
function dayPendingNotice() {
  return dayReceiptOnly
    ? "Chưa xác nhận lệnh nhật ký. Chỉ kiểm tra biên nhận; không gửi lại hoặc tạo lệnh mới."
    : "Chưa xác nhận lệnh nhật ký. Kiểm tra biên nhận trước khi tạo lệnh mới.";
}
const quantityPendingWrites=new Map();
let quantityReceiptOnly=false;
let today=null, days=[], daysAfter=null, day=null, scheduleItems=[], mode=null, dayRole=null, quantityContext=null, quantityItems=[];
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
function el(tag,text="") { const node=document.createElement(tag); node.textContent=text; return node; }
function dateText(value) { const [y,m,d]=value.split("-"); return `${d}/${m}/${y}`; }
function timeText(value) { const date=new Date(value); return Number.isNaN(date.valueOf()) ? value : new Intl.DateTimeFormat("vi-VN",{dateStyle:"short",timeStyle:"short"}).format(date); }
async function api(url, record) {
  const options={cache:"no-store",signal:AbortSignal.timeout(9000),headers:{}};
  if (accountId) options.headers["X-CRM-Account"]=accountId;
  if (record) Object.assign(options,{method:"POST",headers:{...options.headers,"Content-Type":"application/json"},body:JSON.stringify(record)});
  const response=await fetch(url,options); let result;
  try { result=await response.json(); } catch (_) { /* handled below */ }
  const failure=typeof result?.message==="string" && result.message;
  if (!response.ok) throw Object.assign(new Error(failure || "Không tải được dữ liệu."),{
    status:response.status, definitive:Boolean(failure) && REJECTED_WRITE.includes(response.status),
    dayBodyLimit:response.status===413 && failure===DAY_BODY_LIMIT_MESSAGE &&
      response.headers?.get("content-type")?.split(";")[0].trim().toLowerCase()==="application/json" &&
      Object.keys(result).length===1
  });
  // A malformed response is not an acknowledgement: an unreadable 2xx may
  // have committed, so callers must treat it as an unknown outcome.
  if (!result || typeof result!=="object" || Array.isArray(result)) {
    throw new Error("Phản hồi không hợp lệ. Vui lòng thử lại.");
  }
  return result;
}
function controls() {
  for (const node of $("workspace").querySelectorAll("input,select,button,textarea")) node.disabled=busy || Boolean(pending && node.id!=="retry") || Boolean(saved && node.id!=="refresh-saved") || Boolean(conflict && node.id!=="latest");
  $("older-history").hidden=!day?.history_after;
  $("older-history").disabled=busy || !day?.history_after || Boolean(pending || saved || conflict);
  $("older-days").hidden=!daysAfter;
  $("older-days").disabled=busy || !daysAfter || Boolean(pending || saved || conflict);
  $("retry-panel").hidden=!pending; $("saved-panel").hidden=!saved; $("conflict").hidden=!conflict;
  $("check-day-write").disabled=busy || !pending;
  $("retry").hidden=Boolean(pending && dayReceiptOnly);
  $("retry").disabled=busy || !pending || dayReceiptOnly || $("workspace").hidden;
  $("day-receipt-only").hidden=!pending || !dayReceiptOnly;
  $("refresh-saved").disabled=busy || !saved;
  if (!quantityPendingWrites.size) quantityReceiptOnly=false;
  $("quantity-pending-panel").hidden=quantityPendingWrites.size===0;
  const recoveryBusy=busy || Boolean(pending || saved || conflict);
  // Reconciliation is read-only; a simultaneous day write must not hide it.
  $("quantity-check-write").disabled=busy || !quantityPendingWrites.size;
  $("quantity-retry-write").disabled=recoveryBusy || quantityReceiptOnly || $("workspace").hidden;
  $("quantity-receipt-only").hidden=!quantityReceiptOnly;
  $("project-recovery").hidden=!$("workspace").hidden;
  $("retry-project").hidden=$("project-recovery").hidden;
  $("retry-project").disabled=busy;
  if (quantityPendingWrites.size) {
    for (const node of $("quantities").querySelectorAll("input,select,button,textarea")) {
      if (!["quantity-check-write","quantity-retry-write"].includes(node.id)) node.disabled=true;
    }
  }
  if (busy || pending || saved || conflict) return;
  const editable=Boolean(day && (day.actions||[]).includes("save") && day.selected_revision===day.revision);
  $("editor").hidden=!(mode==="new" || editable);
  if (mode==="new") {
    $("save").hidden=false; $("submit").hidden=true;
  } else {
    $("save").hidden=!editable; $("submit").hidden=!editable;
  }
  if (day) {
    $("diary-date").disabled=true; $("schedule-item").disabled=true;
  }
  const decisions=day && day.selected_revision===day.revision ? (day.actions||[]) : [];
  $("decision").hidden=!decisions.some(action=>action==="approve" || action==="reopen");
  $("approve").hidden=!decisions.includes("approve"); $("reopen").hidden=!decisions.includes("reopen");
  $("decision-note-label").firstChild.textContent=decisions.includes("approve") ? "Ý kiến duyệt" : "Lý do mở lại";
  $("add-labor").disabled=$("labor-rows").children.length>=10;
  $("add-material").disabled=$("material-rows").children.length>=20;
}
function checkDiaryAccess(result) {
  if (!result.account_id || typeof result.account_id!=="string" || (accountId && result.account_id!==accountId))
    throw Object.assign(new Error("Phiên đăng nhập đã thay đổi. Hãy chọn lại dự án."),{status:403});
  // A signed cursor may still be valid after a project role change. Do not
  // mix a fresh member page with a manager's old decisions, notes or drafts.
  const known=result.role==="member" || result.role==="manager";
  if (!known || (dayRole && result.role!==dayRole))
    throw Object.assign(new Error("Quyền dự án đã thay đổi. Hãy tải lại dự án."),{
      status:403, resumeDate:known ? day?.diary_date : null
    });
}
function clearPrivate(selected=null) {
  resumeDate=selected;
  $("workspace").hidden=true; $("context").textContent=""; $("account").textContent="";
  $("days").replaceChildren(); $("day-content").replaceChildren(); $("history").replaceChildren();
  $("day-view").hidden=true; $("empty").hidden=true; $("editor").reset(); $("editor").hidden=true;
  $("quantities").hidden=true; $("quantity-list").replaceChildren(); $("quantity-form").reset();
  $("quantity-form").hidden=true; $("quantity-total").textContent="";
  $("labor-rows").replaceChildren(); $("material-rows").replaceChildren();
  $("decision-note").value="";
  $("decision").hidden=true; $("approve").hidden=true; $("reopen").hidden=true;
  $("revision-picker").hidden=true; $("revision").value=""; $("revision").max="";
  $("schedule-item").replaceChildren();
  for (const id of ["day-heading","day-state","day-pins","editor-title","editor-help"]) $(id).textContent="";
  conflict=false; day=null; days=[]; daysAfter=null; mode=null; scheduleItems=[]; today=null;
  dayRole=null; quantityContext=null; quantityItems=[];
  // An access error does not establish the result of an earlier lost write.
  // Keep its original binding only in this document's memory.
  if (pending) dayReceiptOnly=true;
  if (quantityPendingWrites.size) quantityReceiptOnly=true;
}
async function run(fn) {
  if (busy) return; busy=true; controls(); notice();
  try { await fn(); } catch (error) {
    if ([401,403,404].includes(error.status)) { clearPrivate(error.resumeDate); }
    notice((saved ? "Đã lưu nhật ký. Hãy tải lại để xem kết quả." : pending ? dayPendingNotice() : error.message || "Không kết nối được. Vui lòng thử lại.")
      +(!pending && !saved && quantityPendingWrites.size ? " "+quantityPendingNotice() : ""));
  } finally { busy=false; controls(); }
}
function renderDays(start=0) {
  if (!start) $("days").replaceChildren();
  for (const row of days.slice(start)) {
    const item=el("li"), button=el("button");
    button.type="button"; button.dataset.date=row.diary_date;
    button.setAttribute("aria-current",String(day?.diary_date===row.diary_date));
    button.append(el("span",`${dateText(row.diary_date)} · ${row.crew}`), el("span",`${STATES[row.state]} · bản ${row.revision}`));
    button.onclick=()=>run(()=>openDay(row.diary_date));
    item.append(button); $("days").append(item);
  }
}
function addRow(container, row) {
  if (row) container.append(row);
  controls();
}
function contentField(label, value) {
  const wrapper=el("div",""), term=el("dt",label), detail=el("dd", value==="" || value===null || value===undefined ? "—" : String(value));
  wrapper.append(term,detail); return wrapper;
}
function appendHistory(rows) {
  const history=$("history");
  for (const row of rows) {
    const item=el("li","");
    item.dataset.version=String(row.version);
    item.append(el("strong",`Bản ${row.revision} · ${ACTIONS[row.action]} · ${STATES[row.state]}`));
    item.append(el("span",` · ${row.actor} · ${timeText(row.occurred_at)}`));
    if (row.reason) item.append(el("p",row.reason));
    history.append(item);
  }
}
function validateHistory(page, first, cursor=null) {
  const {history:rows,history_after:next,history_truncated:more}=page;
  // Today's day event stream is contiguous even when a revision repeats.
  if (!Number.isSafeInteger(first) || first<1 || !Array.isArray(rows) ||
      rows.length!==Math.min(first,20) || more!==(first>20) ||
      (more ? typeof next!=="string" || !next || next===cursor : next!==null) ||
      rows.some((row,i)=>row?.version!==first-i || !Number.isSafeInteger(row.revision) ||
        row.revision<1 || !Object.hasOwn(ACTIONS,row.action) || !Object.hasOwn(STATES,row.state) ||
        typeof row.actor!=="string" || !Number.isFinite(Date.parse(row.occurred_at)))) {
    throw new Error("Lịch sử không hợp lệ. Vui lòng thử lại.");
  }
}
async function olderHistory() {
  const current=day, cursor=current?.history_after;
  if (!cursor || pending || saved || conflict || $("workspace").hidden) return;
  const path=base+"/"+current.diary_date+"/history?revision="+current.selected_revision;
  let page;
  try {
    page=await api(path+"&after="+encodeURIComponent(cursor));
  } catch (error) {
    if (day!==current || cursor!==current.history_after) return;
    // A replacement session can belong to the same account but cannot
    // resume this signed snapshot. Never continue under stale authority.
    if (error.status===400) {
      clearPrivate();
      throw new Error("Lịch sử đã hết hiệu lực. Hãy tải lại dự án.");
    }
    throw error;
  }
  if (day!==current || cursor!==current.history_after || $("workspace").hidden) return;
  checkDiaryAccess(page);
  if (page.diary_date!==current.diary_date || page.selected_revision!==current.selected_revision ||
      page.history_upper_version!==current.version) {
    throw Object.assign(new Error("Phạm vi lịch sử đã thay đổi. Hãy tải lại dự án."),{status:403});
  }
  validateHistory(page,current.history.at(-1).version-1,cursor);
  appendHistory(page.history);
  current.history.push(...page.history);
  current.history_after=page.history_after;
  current.history_truncated=page.history_truncated;
}
function renderDay(data) {
  day=data; mode="view"; dayRole=data.role;
  $("day-view").hidden=false; $("empty").hidden=true;
  $("day-heading").textContent=`Ngày ${dateText(data.diary_date)} · bản ${data.selected_revision}`;
  $("day-state").textContent=STATES[data.state];
  const revision=data.revision_detail;
  $("day-pins").textContent=`${revision.schedule_title} · BoQ ${revision.boq_code} ${revision.boq_name} · Kế hoạch ${dateText(revision.planned_start_on)} → ${dateText(revision.planned_finish_on)} (bản tiến độ ${revision.schedule_revision})`;
  const content=$("day-content"); content.replaceChildren();
  const list=el("dl","");
  list.append(contentField("Tổ / đội",revision.crew),
              contentField("Công việc đã làm",revision.work_done),
              contentField("Thời tiết",`${WEATHERS[revision.weather]}${revision.temperature_c===null ? "" : ` · ${revision.temperature_c}°C`}`),
              contentField("Điều kiện",revision.conditions_note));
  content.append(list);
  content.append(el("h3","Nhân công"));
  const labor=el("ul","");
  if (!data.labor.length) labor.append(el("li","Không ghi nhân công."));
  for (const row of data.labor) labor.append(el("li",`${row.trade} · ${row.workers} người · ${row.hours} giờ`));
  content.append(labor, el("h3","Vật tư đã dùng"));
  const materials=el("ul","");
  if (!data.materials.length) materials.append(el("li","Không ghi vật tư."));
  for (const row of data.materials) materials.append(el("li",`${row.name} · ${row.quantity} ${UNITS[row.unit]}`));
  content.append(materials);
  $("revision").max=String(data.revision); $("revision-picker").hidden=data.revision<=1;
  $("revision").value=String(data.selected_revision);
  $("history").replaceChildren();
  appendHistory(data.history);
  $("revision-picker").hidden=data.revision<=1;
  $("account").textContent=data.account_name;
  buildEditor(data);
}
function field(label,name,type,value="",maxLength) {
  const wrapper=el("label",label), input=document.createElement("input");
  input.name=name; input.type=type; input.value=value ?? "";
  if (maxLength) input.maxLength=maxLength;
  wrapper.append(input); return wrapper;
}
function entryRow(kind,row={}) {
  const fs=document.createElement("fieldset"); fs.dataset.kind=kind;
  if (kind==="labor") {
    fs.append(field("Tổ / nghề","trade","text",row.trade,100),
              field("Số người","workers","number",row.workers),
              field("Số giờ","hours","number",row.hours));
    const workers=fs.querySelector('[name="workers"]'); workers.min="1"; workers.max="500"; workers.step="1";
    const hours=fs.querySelector('[name="hours"]'); hours.min="0.5"; hours.max="24"; hours.step="0.5";
  } else {
    fs.append(field("Tên vật tư","name","text",row.name,150));
    const unitLabel=el("label","Đơn vị"), unit=document.createElement("select"); unit.name="unit";
    for (const [value,text] of Object.entries(UNITS)) unit.add(new Option(text,value));
    unit.value=row.unit || "m3"; unitLabel.append(unit); fs.append(unitLabel);
    fs.append(field("Khối lượng","quantity","text",row.quantity,20));
  }
  const remove=el("button","Xóa dòng"); remove.type="button";
  remove.onclick=()=>{ fs.remove(); controls(); };
  fs.append(remove); return fs;
}
function buildEditor(data) {
  const editable=data.selected_revision===data.revision && (data.actions||[]).includes("save");
  if (!editable) { mode="view"; $("editor").hidden=true; $("labor-rows").replaceChildren(); $("material-rows").replaceChildren(); return; }
  mode="edit";
  $("editor-title").textContent=`Bổ sung ngày ${dateText(data.diary_date)}`;
  $("editor-help").textContent=`Công việc và BoQ đã ghim theo bản tiến độ ${data.revision_detail.schedule_revision}. Bản sửa hiện tại là ${data.revision}.`;
  $("diary-date").value=data.diary_date; $("diary-date").disabled=true;
  const item=$("schedule-item"); item.replaceChildren(new Option(`${data.revision_detail.schedule_title} · BoQ ${data.revision_detail.boq_code}`,data.revision_detail.schedule_item_id));
  item.value=data.revision_detail.schedule_item_id; item.disabled=true;
  $("crew").value=data.revision_detail.crew;
  $("weather").value=data.revision_detail.weather;
  $("temperature").value=data.revision_detail.temperature_c ?? "";
  $("work-done").value=data.revision_detail.work_done;
  $("conditions").value=data.revision_detail.conditions_note ?? "";
  $("labor-rows").replaceChildren(); $("material-rows").replaceChildren();
  for (const row of data.labor) $("labor-rows").append(entryRow("labor",row));
  for (const row of data.materials) $("material-rows").append(entryRow("material",row));
  $("editor").hidden=false;
}
const validQuantityId=value=>typeof value==="string" && QUANTITY_UUID.test(value);
function matchesQuantity(receipt,payload) {
  if (!receipt || receipt.action!==payload.action || !validQuantityId(receipt.measurement_id)
      || !Number.isInteger(receipt.version) || receipt.version<1
      || !Number.isInteger(receipt.event_version) || receipt.event_version<1
      || typeof receipt.occurred_at!=="string" || !receipt.occurred_at) return false;
  if (payload.action==="record") return receipt.state==="draft" && receipt.version===1 && receipt.event_version===1;
  if (receipt.measurement_id.toLowerCase()!==String(payload.measurement_id).toLowerCase()) return false;
  if (payload.action==="correct") return receipt.state==="draft" && receipt.version===payload.expected_version+1;
  if (payload.action==="release") return receipt.state==="released" && receipt.version===payload.expected_version;
  return false;
}
function quantityRecordPayload() {
  const evidence=$("quantity-evidence").value.split("\n").map(value=>value.trim()).filter(Boolean);
  return {action:"record",diary_date:day.diary_date,diary_revision:day.selected_revision,
    quantity:$("quantity-value").value.trim(),unit:$("quantity-unit").value,crew:$("quantity-crew").value.trim(),
    location:$("quantity-location").value.trim(),evidence};
}
function finishQuantity(slot,command) {
  quantityPendingWrites.delete(slot); controls();
  if (slot==="record") {
    // Only clear the form when it still holds the confirmed payload.
    let unchanged=false;
    try { unchanged=JSON.stringify(quantityRecordPayload())===command.fingerprint; } catch (_) {}
    if (unchanged) { $("quantity-value").value=""; $("quantity-evidence").value=""; }
  }
}
async function refreshQuantitiesAfterWrite() {
  try {
    await loadQuantities();
    notice("Đã cập nhật khối lượng thi công.");
  } catch (error) {
    // The quantity write itself is confirmed; only the refresh failed.
    if ([401,403].includes(error.status)) { clearPrivate(); }
    $("quantity-list-stale").hidden=false;
    notice("Đã cập nhật khối lượng thi công. Chưa tải lại được danh sách khối lượng. Bấm Tải lại, không ghi lại lệnh đã xác nhận.");
  } finally { controls(); }
}
async function sendQuantity(slot,command,retrying) {
  try {
    // Use the original command, not form fields that may have changed since.
    const receipt=await api(quantityBase,{...command.payload,key:command.key});
    if (!matchesQuantity(receipt,command.payload)) throw new Error("Phản hồi ghi khối lượng không hợp lệ.");
  } catch (error) {
    const accessLost=[401,403].includes(error.status);
    // A subsequent rejection does not resolve an earlier lost response. In
    // particular, the server checks manager authorization before any
    // existing quantity receipt, so a demoted retry must stay pending here
    // in-page (access loss itself clears the workspace, as for diary writes).
    if (!retrying && error.definitive) {
      quantityPendingWrites.delete(slot);
      if (accessLost) { clearPrivate(); }
      controls();
      notice(error.message);
      return;
    }
    if (accessLost) { clearPrivate(); notice(error.message); return; }
    notice(quantityPendingNotice());
    controls();
    return;
  }
  finishQuantity(slot,command);
  await refreshQuantitiesAfterWrite();
  if (quantityPendingWrites.size) notice("Đã cập nhật khối lượng thi công. "+quantityPendingNotice());
}
// Quantity writes keep their original payload and key until a matching
// receipt confirms them, mirroring the stock/attendance pending helper.
async function quantityCommand(payload) {
  if (quantityReceiptOnly) { notice("Chỉ kiểm tra biên nhận; chưa tạo hoặc gửi lại lệnh."); return; }
  const slot=payload.action==="record" ? "record" : `${payload.action}:${payload.measurement_id}`;
  const fingerprint=JSON.stringify(payload);
  const prior=quantityPendingWrites.get(slot);
  if (prior && prior.fingerprint!==fingerprint) {
    // A changed command while its outcome is unknown is a new intent:
    // refuse it instead of minting a second key for the same slot.
    notice(quantityPendingNotice());
    controls();
    return;
  }
  const command=prior || {key:crypto.randomUUID(),fingerprint,payload};
  quantityPendingWrites.set(slot,command); controls();
  await sendQuantity(slot,command,Boolean(prior));
}
async function retryQuantityWrites() {
  await run(async()=>{
    if (pending || saved || conflict) return;
    for (const [slot,command] of [...quantityPendingWrites]) {
      if (quantityReceiptOnly || $("workspace").hidden) break;
      await sendQuantity(slot,command,true);
    }
  });
}
async function checkQuantityWrites() {
  await run(async()=>{
    if (!accountId) return;
    let confirmed=false;
    for (const [slot,command] of [...quantityPendingWrites]) {
      try {
        // Scoped by workspace, project, account, and the original key. A
        // missing receipt can race an in-flight POST, so only a matching
        // positive result resolves the pending write.
        const receipt=await api(`${quantityBase}/commands/${encodeURIComponent(command.key)}`);
        if (matchesQuantity(receipt,command.payload)) { finishQuantity(slot,command); confirmed=true; }
      } catch (error) {
        if ([401,403].includes(error.status)) {
          clearPrivate(); notice(error.message); return;
        }
        // 404/malformed is never evidence that the POST did not commit.
      }
    }
    if (confirmed) {
      $("quantity-list-stale").hidden=false;
      notice("Đã cập nhật khối lượng thi công."
        +(quantityPendingWrites.size ? " "+quantityPendingNotice() : ""));
    } else if (quantityPendingWrites.size) notice(quantityPendingNotice());
  });
}
async function correctQuantity(item) {
  const value=window.prompt("Khối lượng đúng (tối đa 3 chữ số thập phân):",item.quantity);
  if (value===null) return;
  const reason=window.prompt("Lý do sửa khối lượng:","");
  if (!reason || !reason.trim()) throw new Error("Hãy nhập lý do sửa khối lượng.");
  await quantityCommand({action:"correct",measurement_id:item.measurement_id,
    expected_version:item.version,quantity:value.trim(),evidence:item.evidence||[],reason:reason.trim()});
}
function renderQuantities() {
  const list=$("quantity-list"); list.replaceChildren();
  $("quantities").hidden=false;
  if (!quantityItems.length) list.append(el("li","Chưa ghi khối lượng cho ngày này."));
  const totals={};
  for (const item of quantityItems) {
    const state=item.state==="released"?"đã duyệt":item.state==="superseded"?"bản cũ đã thay thế":"bản nháp";
    const lines=el("div","");
    lines.append(el("strong",`${item.quantity} ${UNITS[item.unit] || item.unit} · ${state}`),
                 el("span",` · BoQ ${item.boq_code} · tổ ${item.crew} · ${item.author}`));
    if (!item.uom_matches) lines.append(el("p","Đơn vị không khớp dòng BoQ đã ghim nên khối lượng bị giữ, không thể duyệt."));
    if (item.reason) lines.append(el("p","Lý do sửa: "+item.reason));
    if (item.released_by_name) lines.append(el("p",`Duyệt: ${item.released_by_name} · ${timeText(item.released_at)}`));
    if (item.evidence && item.evidence.length) lines.append(el("p","Minh chứng: "+item.evidence.join(", ")));
    if (dayRole==="manager" && item.state==="draft"
        && day.state==="approved" && day.selected_revision===day.revision) {
      const release=el("button","Duyệt khối lượng"); release.type="button";
      release.onclick=()=>run(()=>quantityCommand({action:"release",
        measurement_id:item.measurement_id,expected_version:item.version,
        diary_revision:item.diary_revision,diary_approval_version:day.version,note:null}));
      lines.append(release);
    }
    if (dayRole==="manager" && item.state==="released") {
      const fix=el("button","Sửa khối lượng"); fix.type="button";
      fix.onclick=()=>run(()=>correctQuantity(item));
      lines.append(fix);
    }
    if (item.state==="released") totals[item.unit]=(totals[item.unit]||0)+Number(item.quantity);
    const li=el("li",""); li.append(lines); list.append(li);
  }
  $("quantity-total").textContent=Object.keys(totals).length
    ? "Tổng đã duyệt theo ngày: "+Object.entries(totals).map(([unit,value])=>`${value.toFixed(3)} ${UNITS[unit] || unit}`).join(" · ")
    : "";
  const form=$("quantity-form");
  form.hidden=!quantityContext || day.selected_revision!==day.revision;
  if (!form.hidden) {
    $("quantity-unit").value=quantityContext.boq_unit || "";
    if (!$("quantity-crew").value) $("quantity-crew").value=day.revision_detail.crew || "";
  }
}
async function loadQuantities() {
  let result;
  try {
    result=await api(quantityBase+"?diary_date="+day.diary_date+"&revision="+day.selected_revision);
  } catch (error) {
    // The panel is secondary to the diary read: an unknown/removed pin hides it
    // rather than clearing an already-authorized day. Auth failures still surface.
    if (error.status!==404) throw error;
    quantityContext=null; quantityItems=[]; $("quantities").hidden=true; $("quantity-form").hidden=true;
    return;
  }
  checkDiaryAccess(result);
  quantityContext=result; quantityItems=result.items||[];
  renderQuantities();
  $("quantity-list-stale").hidden=true;
}
async function loadScheduleItems() {
  const result=await api(projectBase+"/schedule");
  scheduleItems=(result.items||[]).filter(item=>item.kind==="task" && item.boq_item_id && item.boq_code);
  return result;
}
function newDay() {
  mode="new"; day=null;
  $("editor").reset(); $("editor").hidden=false; $("day-view").hidden=true; $("empty").hidden=true;
  $("quantities").hidden=true; $("quantity-form").hidden=true;
  $("editor-title").textContent="Ghi ngày mới";
  $("editor-help").textContent="Ngày làm việc dùng giờ Việt Nam và phải nằm trong khoảng ngày của công việc đã lập tiến độ.";
  $("diary-date").value=today || ""; $("diary-date").disabled=false;
  const item=$("schedule-item"); item.replaceChildren(); item.disabled=false;
  if (!scheduleItems.length) item.add(new Option("Chưa có công việc đã lập tiến độ",""));
  for (const row of scheduleItems) item.add(new Option(`${row.title} · BoQ ${row.boq_code} · ${dateText(row.start_on)} → ${dateText(row.finish_on)}`,row.id));
  $("crew").value=""; $("weather").value="sunny"; $("temperature").value="";
  $("work-done").value=""; $("conditions").value="";
  $("labor-rows").replaceChildren(entryRow("labor"));
  $("material-rows").replaceChildren();
  controls();
}
function integerOrNull(value) { return value === "" ? null : Number(value); }
function collectRows(container, fields, keyField) {
  const rows=[];
  for (const fs of container.children) {
    const values={};
    for (const name of fields) values[name]=fs.querySelector(`[name="${name}"]`).value.trim();
    if (values[keyField]==="") continue;
    rows.push(values);
  }
  return rows;
}
function savePayload() {
  const payload={action:"save",key:crypto.randomUUID(),diary_date:$("diary-date").value,
    base_revision: mode==="new" ? 0 : day.revision,
    version: mode==="new" ? 0 : day.version,
    schedule_item_id: mode==="new" ? $("schedule-item").value : day.revision_detail.schedule_item_id,
    crew:$("crew").value.trim(),work_done:$("work-done").value.trim(),weather:$("weather").value,
    temperature_c:integerOrNull($("temperature").value),conditions_note:$("conditions").value.trim() || null,
    labor:collectRows($("labor-rows"),["trade","workers","hours"],"trade"),
    materials:collectRows($("material-rows"),["name","unit","quantity"],"name")};
  if (!payload.schedule_item_id) throw new Error("Hãy chọn công việc đã lập tiến độ.");
  payload.labor=payload.labor.map(row=>({trade:row.trade,workers:Number(row.workers),hours:row.hours}));
  return payload;
}
function decisionPayload(action) {
  const note=$("decision-note").value.trim();
  if (day.selected_revision!==day.revision) throw new Error("Bản cũ chỉ để xem. Hãy chọn bản hiện tại trước khi quyết định.");
  if (action==="reopen" && !note) throw new Error("Hãy nhập lý do mở lại ngày đã duyệt.");
  const target={diary_date:day.diary_date,revision:day.selected_revision,version:day.version};
  if (action==="reopen") return {action,key:crypto.randomUUID(),...target,reason:note};
  return {action,key:crypto.randomUUID(),...target,note:note || null};
}
function dayCommand(record) {
  const save=record.action==="save";
  return {record:Object.freeze(record),account:accountId,scope:base,version:record.version+1,
    revision:save ? record.base_revision+1 : record.revision,
    state:save ? (record.base_revision===0 ? "draft" : day?.state) :
      {submit:"submitted",approve:"approved",reopen:"reopened"}[record.action]};
}
function matchesDayWrite(receipt,command) {
  return receipt?.diary_date===command.record.diary_date && receipt.action===command.record.action &&
    receipt.version===command.version && receipt.revision===command.revision &&
    receipt.state===command.state && typeof receipt.occurred_at==="string" &&
    Number.isFinite(Date.parse(receipt.occurred_at));
}
function boundDayWrite(command) {
  return Boolean(command && command.account && command.account===accountId && command.scope===base);
}
function confirmDayWrite(receipt) {
  pending=null; dayReceiptOnly=false; saved=receipt;
}
async function checkDayWrite() {
  const command=pending;
  if (!boundDayWrite(command)) return;
  try {
    const receipt=await api(command.scope+"/commands/"+encodeURIComponent(command.record.key));
    if (matchesDayWrite(receipt,command)) {
      confirmDayWrite(receipt);
      notice("Đã lưu nhật ký. Hãy tải lại để xem kết quả.");
      return;
    }
  } catch (error) {
    if (error.status!==404) throw error;
    // A missing receipt is not a failed write or authority to resend.
  }
  notice(dayPendingNotice());
}
async function send(build=null) {
  const retry=build===null;
  if (retry) {
    if (!boundDayWrite(pending) || dayReceiptOnly || $("workspace").hidden) return;
  } else {
    if (pending || saved || conflict || !base || !accountId || $("workspace").hidden) return;
    pending=dayCommand(build());
  }
  const command=pending; controls();
  try {
    const receipt=await api(command.scope,command.record);
    if (!matchesDayWrite(receipt,command)) throw new Error("Chưa xác nhận được kết quả.");
    confirmDayWrite(receipt);
  } catch (error) {
    const rejectedFirstBody=!retry && command.record.action==="save" && error.dayBodyLimit &&
      new TextEncoder().encode(JSON.stringify(command.record)).length>DAY_MAX_BODY_BYTES;
    if (rejectedFirstBody || (!retry && error.definitive && [400,409].includes(error.status))) {
      pending=null;
      if (error.status===409) { conflict=true; notice("Nhật ký đã thay đổi. Hãy tải bản mới nhất và kiểm tra."); return; }
    }
    throw error;
  }
  await refreshSaved();
}
async function loadList(openFirst=false, after=null) {
  const previous=days;
  const result=await api(base+"?limit=50"+(after ? "&after="+encodeURIComponent(after) : ""));
  checkDiaryAccess(result);
  // Never attach a late page to a cleared or replaced list.
  if (after && (previous!==days || after!==daysAfter || $("workspace").hidden)) return;
  const rows=result.items, next=result.after;
  // The server pages by strictly descending project date. Validate the whole
  // page before committing either the new rows or the next opaque cursor.
  let newer=after ? previous.at(-1)?.diary_date : null;
  const invalid=()=>new Error("Danh sách ngày không hợp lệ. Vui lòng thử lại.");
  if (!Array.isArray(rows) || rows.length>50 ||
      (next!==null && (typeof next!=="string" || !next.trim() || next===after || !rows.length))) throw invalid();
  for (const row of rows) {
    const date=row?.diary_date;
    if (typeof date!=="string" || !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
        !Number.isFinite(Date.parse(date)) || new Date(date).toISOString().slice(0,10)!==date ||
        (newer && date>=newer)) throw invalid();
    newer=date;
  }
  daysAfter=next;
  if (after) {
    days=previous.concat(rows);
    renderDays(previous.length);
    return;
  }
  accountId=result.account_id; dayRole=result.role; today=result.today; days=rows;
  $("context").textContent=result.project_name; $("account").textContent=result.account_name;
  renderDays(); $("workspace").hidden=false;
  if (openFirst && days.length) await openDay(days[0].diary_date);
  else if (!days.length) { $("day-view").hidden=true; $("day-content").replaceChildren(); $("history").replaceChildren(); $("editor").hidden=true; $("empty").hidden=false; mode="view"; }
}
async function openDay(value, revision=null) {
  const result=await api(base+"/"+value+(revision===null ? "" : "?revision="+revision));
  checkDiaryAccess(result);
  if (result.diary_date!==value || result.selected_revision!==(revision ?? result.revision) ||
      result.history_upper_version!==result.version) {
    throw Object.assign(new Error("Phạm vi nhật ký đã thay đổi. Hãy tải lại dự án."),{status:403});
  }
  validateHistory(result,result.version);
  renderDay(result); renderDays(); controls();
  await loadQuantities();
}
async function refreshSaved() {
  if (!saved) return;
  const target=saved.diary_date;
  await loadList();
  if (target) await openDay(target);
  saved=null;
  notice("Đã lưu nhật ký.");
}
$("add-labor").onclick=()=>{ if ($("labor-rows").children.length<10) $("labor-rows").append(entryRow("labor")); controls(); };
$("add-material").onclick=()=>{ if ($("material-rows").children.length<20) $("material-rows").append(entryRow("material")); controls(); };
$("quantity-form").onsubmit=e=>{ e.preventDefault(); void run(()=>quantityCommand(quantityRecordPayload())); };
$("quantity-check-write").onclick=()=>checkQuantityWrites();
$("quantity-retry-write").onclick=()=>retryQuantityWrites();
$("new").onclick=()=>run(async()=>{ const result=await loadScheduleItems(); newDay(); if (!scheduleItems.length) notice(result.current_revision ? "Chưa có công việc nào gắn BoQ trong tiến độ hiện tại." : "Hãy lập tiến độ có BoQ trước khi ghi nhật ký."); });
$("editor").onsubmit=e=>{ e.preventDefault(); void run(()=>send(savePayload)); };
$("submit").onclick=()=>run(()=>send(()=>({action:"submit",key:crypto.randomUUID(),diary_date:day.diary_date,revision:day.selected_revision,version:day.version})));
$("approve").onclick=()=>run(()=>send(()=>decisionPayload("approve")));
$("reopen").onclick=()=>run(()=>send(()=>decisionPayload("reopen")));
$("retry").onclick=()=>run(()=>send());
$("check-day-write").onclick=()=>run(checkDayWrite);
$("refresh-saved").onclick=()=>run(refreshSaved);
$("latest").onclick=()=>run(async()=>{ conflict=false; await loadList(); if (day) await openDay(day.diary_date); notice("Đã tải bản mới nhất. Nội dung cũ không được ghi đè."); });
$("older-history").onclick=()=>run(olderHistory);
$("older-days").onclick=()=>run(async()=>{
  if (!daysAfter || pending || saved || conflict || $("workspace").hidden) return;
  await loadList(false,daysAfter);
});
$("reload").onclick=()=>run(async()=>{ const selected=day?.diary_date; await loadList(); if (selected) await openDay(selected); });
$("retry-project").onclick=()=>run(async()=>{
  if (!base) return;
  await loadList();
  const selected=resumeDate; resumeDate=null;
  if (selected && !pending && !saved) await openDay(selected);
});
$("revision-picker").onsubmit=e=>{ e.preventDefault(); void run(()=>openDay(day.diary_date,Number($("revision").value))); };
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await loadList(true); }
void run(start);
