"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const budgetBase=base ? base.replace(/materials$/, "budget") : null;
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const COMMANDS={
  budget:{fields:["create-item","create-version","create-amount"],clear:["create-amount"],
    label:"lập ngân sách",success:"Đã duyệt ngân sách."},
  revise:{fields:["revise-line","revise-version","revise-amount","revise-reason"],clear:["revise-amount","revise-reason"],
    label:"duyệt bản mới",success:"Đã duyệt bản ngân sách mới."}
};
const PENDING="Chưa xác nhận lệnh đã được ghi. Kiểm tra kết quả ghi hoặc gửi lại lệnh gốc trong thẻ này. Không tải lại trang hoặc tạo lệnh mới.";
let accountId=null, busy=false, pending=null;
const money=value=>Number(value||0).toLocaleString("vi-VN");
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
function el(tag,text) { const node=document.createElement(tag); if (text!==undefined) node.textContent=text; return node; }
async function api(url,method="GET",payload=null) {
  const options={cache:"no-store",signal:AbortSignal.timeout(9000),headers:{},method};
  if (accountId) options.headers["X-CRM-Account"]=accountId;
  if (payload!==null) { options.headers["Content-Type"]="application/json"; options.body=JSON.stringify(payload); }
  const response=await fetch(url,options); let result;
  try { result=await response.json(); } catch (_) { /* handled below */ }
  const message=typeof result?.message==="string" && result.message;
  if (!response.ok) throw Object.assign(new Error(message || "Không thực hiện được."),{
    status:response.status,definitive:Boolean(message) && [400,401,403,404,405,409,422].includes(response.status)
  });
  if (!result || typeof result!=="object" || Array.isArray(result)) throw new Error("Phản hồi không hợp lệ.");
  return result;
}
function hideIfAccessLost(error,scopeRead=false) {
  if ([401,403].includes(error.status) || (scopeRead && error.status===404)) $("workspace").hidden=true;
}
function syncControls() {
  $("reload").disabled=busy;
  for (const id of ["create","revise"]) $(id).disabled=busy || pending!==null;
  for (const id of ["check-write","retry-write"]) {
    $(id).hidden=pending===null;
    $(id).disabled=busy;
  }
  if (pending) $("retry-write").textContent="Gửi lại lệnh gốc: "+COMMANDS[pending.payload.action].label;
}
async function run(fn) {
  if (busy) return;
  busy=true; syncControls(); notice();
  try { await fn(); } catch (error) {
    hideIfAccessLost(error);
    notice((error.message || "Không kết nối được. Vui lòng thử lại.")+(pending ? " "+PENDING : ""));
  } finally { busy=false; syncControls(); }
}
function renderLine(row) {
  const li=el("li","");
  li.append(el("strong",`${row.work_item_code || row.work_item_id.slice(0,8)} · ${row.work_item_name || "Hạng mục"} · ${row.unit || ""}`));
  li.append(el("p",`Ngân sách ${money(row.budget_vnd)} VND · chi phí đã ghi nhận ${money(row.recognized_cost_vnd ?? row.actual_vnd)} VND · chênh lệch ${money(row.variance_vnd)} VND`));
  li.append(el("p",`Công nợ đã ghi nhận ${money(row.recognized_payables_vnd)} VND · đơn mua đã phát hành (cam kết, chưa phải chi phí) ${money(row.committed_purchase_orders_vnd)} VND · phần đã ghi nhận + cam kết ${money(row.exposure_vnd ?? ((row.recognized_cost_vnd ?? row.actual_vnd ?? 0)+(row.committed_purchase_orders_vnd || 0)))} VND`));
  if (row.current_version) {
    li.append(el("p",`Bản hiện tại ${row.current_version.version} · duyệt bởi ${row.current_version.approved_by.slice(0,8)}… · ${row.current_version.approved_at}`));
  } else {
    li.append(el("p","Chưa có dòng ngân sách cho hạng mục này."));
  }
  for (const version of row.history || []) {
    li.append(el("p",`Bản ${version.version}${version.reason ? " · lý do: " + version.reason : ""} · ${money(version.amount_vnd)} VND · ${version.approved_by.slice(0,8)}… · ${version.approved_at}`));
  }
  return li;
}
function render(result) {
  const totals=result.totals;
  if (!Array.isArray(result.lines) || !totals || typeof totals!=="object") {
    throw new Error("Danh sách ngân sách trả về không hợp lệ.");
  }
  const nodes=result.lines.map(renderLine);
  if (!nodes.length) nodes.push(el("li","Chưa có dòng ngân sách nào."));
  $("budget-list").replaceChildren(...nodes);
  $("budget-totals").textContent =
    `Ngân sách ${money(totals.budget_vnd)} VND · chi phí đã ghi nhận ${money(totals.recognized_cost_vnd ?? totals.actual_vnd)} VND ` +
    `(công nợ ${money(totals.recognized_payables_vnd)} · đơn mua đã phát hành ${money(totals.committed_purchase_orders_vnd)} · ` +
    `ghi nhận + cam kết ${money(totals.exposure_vnd ?? ((totals.recognized_cost_vnd ?? totals.actual_vnd ?? 0)+(totals.committed_purchase_orders_vnd || 0)))}) ` +
    `· chênh lệch ${money(totals.variance_vnd)} VND`;
}
async function refreshWorkspace() {
  try {
    const context=await api(base);
    render(await api(budgetBase));
    $("context").textContent=context.project_name || "Dự án";
    $("account").textContent=context.account_name || "";
    $("budget-stale").hidden=true;
    $("workspace").hidden=false;
  } catch (error) {
    hideIfAccessLost(error,true);
    throw error;
  }
}
async function loadAll() {
  await run(async()=>{
    await refreshWorkspace();
    if (pending) notice(PENDING);
  });
}
const validId=value=>typeof value==="string" && UUID.test(value);
const sameId=(actual,expected)=>validId(actual) && actual.toLowerCase()===expected.toLowerCase();
// Align command text with the server's strip operation.
const commandText=value=>value.replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu,"");
function matchesReceipt(r,p) {
  if (!validId(r.budget_line_id) || !validId(r.work_item_id) || !validId(r.approved_by)
      || (validId(accountId) && !sameId(r.approved_by,accountId))
      || typeof r.approved_at!=="string" || !Number.isFinite(Date.parse(r.approved_at))
      || r.amount_vnd!==p.amount_vnd) return false;
  if (p.action==="budget") {
    return r.action==="budget" && sameId(r.work_item_id,p.work_item_id) && r.boq_version===p.boq_version
      && r.version===1 && r.supersedes_version===null && r.reason===null;
  }
  // The POST's "revise" command is stored and returned as "revise_budget".
  return r.action==="revise_budget" && sameId(r.budget_line_id,p.budget_line_id)
    && r.version===p.expected_version+1 && r.supersedes_version===p.expected_version && r.reason===p.reason;
}
async function confirmWrite(command) {
  const {clear,success}=COMMANDS[command.payload.action];
  pending=null;
  if (command.inputs.every(([id,value])=>$(id).value===value)) {
    for (const id of clear) $(id).value="";
  }
  $("budget-stale").hidden=false;
  try {
    await refreshWorkspace();
    notice(success);
  } catch (_) {
    notice(success+" Chưa tải lại được dữ liệu. Bấm Tải bản mới nhất, không ghi lại.");
  }
}
async function submitWrite(retrying) {
  const command=pending;
  try {
    const result=await api(budgetBase,"POST",{...command.payload,key:command.key});
    if (!matchesReceipt(result,command.payload)) throw new Error("Phản hồi ghi không hợp lệ.");
  } catch (error) {
    hideIfAccessLost(error);
    // A later rejection can precede the lookup of an already committed receipt.
    if (!retrying && error.definitive) {
      pending=null;
      notice(error.message);
      return;
    }
    notice(([401,403].includes(error.status) ? "Khôi phục quyền rồi tiếp tục trong thẻ này. " : "")+PENDING);
    return;
  }
  await confirmWrite(command);
}
async function saveWrite(payload) {
  await run(async()=>{
    if (pending) { notice(PENDING); return; }
    pending={key:crypto.randomUUID(),payload,inputs:COMMANDS[payload.action].fields.map(id=>[id,$(id).value])};
    await submitWrite(false);
  });
}
async function retryWrite() {
  await run(async()=>{ if (pending) await submitWrite(true); });
}
async function checkWrite() {
  await run(async()=>{
    if (!pending) return;
    const command=pending;
    try {
      const result=await api(`${budgetBase}/commands/${encodeURIComponent(command.key)}`);
      if (matchesReceipt(result,command.payload)) { await confirmWrite(command); return; }
    } catch (error) {
      hideIfAccessLost(error);
    }
    // A missing or unusable receipt does not prove that the original POST did not commit.
    notice(PENDING);
  });
}
async function create() {
  const item=$("create-item").value.trim();
  const version=Number($("create-version").value);
  const input=$("create-amount").value.trim(), amount=Number(input);
  if (!UUID.test(item) || !Number.isSafeInteger(version) || version<1 ||
      !input || !Number.isSafeInteger(amount) || amount<0) {
    notice("Kiểm tra lại hạng mục, bản BoQ và số tiền."); return;
  }
  await saveWrite({action:"budget",boq_version:version,work_item_id:item,amount_vnd:amount});
}
async function revise() {
  const line=$("revise-line").value.trim();
  const expected=Number($("revise-version").value);
  const input=$("revise-amount").value.trim(), amount=Number(input);
  const reason=commandText($("revise-reason").value);
  if (!UUID.test(line) || !Number.isSafeInteger(expected) || expected<1 ||
      !input || !Number.isSafeInteger(amount) || amount<0 || !reason) {
    notice("Kiểm tra lại dòng ngân sách, bản hiện tại, số tiền và lý do."); return;
  }
  await saveWrite({action:"revise",budget_line_id:line,expected_version:expected,amount_vnd:amount,reason});
}
document.addEventListener("DOMContentLoaded",()=>{
  if (!budgetBase) {
    $("reload").hidden=true;
    notice("Thiếu tham số dự án hợp lệ."); return;
  }
  $("reload").addEventListener("click",loadAll);
  $("check-write").addEventListener("click",checkWrite);
  $("retry-write").addEventListener("click",retryWrite);
  $("create").addEventListener("click",create);
  $("revise").addEventListener("click",revise);
  accountId=new URLSearchParams(location.search).get("account");
  return loadAll();
});
