"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const payablesBase=base ? base.replace(/materials$/, "payables") : null;
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const WRITES={
  recognize:{button:"recognize",fields:["recognize-claim","recognize-revision"],clear:["recognize-claim"],label:"ghi nhận công nợ",success:"Đã ghi nhận công nợ."},
  evidence:{button:"record-evidence",fields:["evidence-party","evidence-amount","evidence-date","evidence-reference"],clear:["evidence-amount","evidence-date","evidence-reference"],label:"ghi chứng từ",success:"Đã ghi chứng từ thanh toán."},
  allocate:{button:"allocate",fields:["allocate-evidence","allocate-payable","allocate-amount"],clear:["allocate-amount"],label:"phân bổ",success:"Đã phân bổ thanh toán."},
  propose_adjustment:{button:"propose-adjustment",fields:["adjust-payable","adjust-delta","adjust-reason"],clear:["adjust-delta","adjust-reason"],label:"đề xuất điều chỉnh",success:"Đã đề xuất điều chỉnh, chờ phê duyệt độc lập."},
  approve_adjustment:{button:"approve-adjustment",fields:["approve-adjustment-id"],clear:["approve-adjustment-id"],label:"phê duyệt điều chỉnh",success:"Đã phê duyệt điều chỉnh."}
};
const PENDING_NOTICE="Chưa xác nhận lệnh đã được ghi. Kiểm tra kết quả ghi hoặc gửi lại lệnh gốc trong thẻ này. Không tải lại trang hoặc tạo lệnh mới.";
let accountId=null, busy=false, pending=null, currentDetail=null;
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
    status:response.status, definitive:Boolean(message) && [400,401,403,404,405,409,422].includes(response.status)
  });
  if (!result || typeof result!=="object" || Array.isArray(result)) throw new Error("Phản hồi không hợp lệ.");
  return result;
}
function loseAccess(error,scopeRead=false) {
  if ([401,403].includes(error.status) || (scopeRead && error.status===404)) $("workspace").hidden=true;
}
function syncControls() {
  $("reload").disabled=busy;
  $("load-payable").disabled=busy;
  for (const {button} of Object.values(WRITES)) $(button).disabled=busy || pending!==null;
  for (const id of ["check-write","retry-write"]) {
    $(id).hidden=pending===null;
    $(id).disabled=busy;
  }
  if (pending) $("retry-write").textContent="Gửi lại lệnh gốc: "+WRITES[pending.payload.action].label;
}
async function run(fn) {
  if (busy) return;
  busy=true; syncControls(); notice();
  try { await fn(); } catch (error) {
    loseAccess(error);
    notice((error.message || "Không kết nối được. Vui lòng thử lại.")+(pending ? " "+PENDING_NOTICE : ""));
  } finally { busy=false; syncControls(); }
}
function renderPayables(result) {
  const list=$("payable-list"); list.replaceChildren();
  if (!result.payables.length) list.append(el("li","Chưa ghi nhận công nợ nào."));
  for (const row of result.payables) {
    list.append(el("li",`${row.payable_id} · đề nghị ${row.claim_id.slice(0,8)}… bản ${row.claim_revision} · ghi nhận ${money(row.recognized_vnd)} · điều chỉnh ${money(row.adjustment_vnd)} · đã phân bổ ${money(row.allocated_vnd)} · còn lại ${money(row.remaining_vnd)} VND`));
  }
}
function renderEvidence(result) {
  const list=$("evidence-list"); list.replaceChildren();
  if (!result.evidence.length) list.append(el("li","Chưa có chứng từ thanh toán nào."));
  for (const row of result.evidence) {
    list.append(el("li",`${row.evidence_id} · ${row.reference} · ${money(row.amount_vnd)} VND · đã phân bổ ${money(row.allocated_vnd)} · chưa phân bổ ${money(row.unallocated_vnd)}`));
  }
}
function renderPayable(result) {
  $("payable-summary").textContent=`${result.payable_id} · ${money(result.recognized_vnd)} VND · điều chỉnh ${money(result.adjustment_vnd)} · đã phân bổ ${money(result.allocated_vnd)} · còn lại ${money(result.remaining_vnd)} VND`;
  const allocations=$("payable-allocations"); allocations.replaceChildren();
  for (const row of result.allocations || []) {
    allocations.append(el("li",`Chứng từ ${row.reference} · ${money(row.amount_vnd)} VND · ${row.paid_on}`));
  }
  const adjustments=$("payable-adjustments"); adjustments.replaceChildren();
  for (const row of result.adjustments || []) {
    const detail=`${money(row.delta_vnd)} VND · ${row.reason}`;
    if (row.status==="approved" && row.legacy_single_step===true) {
      adjustments.append(el("li",`Điều chỉnh lịch sử (trước quy trình hai bước) · ${detail}`));
      continue;
    }
    const status=row.status==="pending" ? "chờ phê duyệt" :
      row.status==="approved" ? "đã duyệt" : "chưa rõ trạng thái";
    adjustments.append(el("li",`Điều chỉnh ${detail} · ${status}`));
  }
}
function resetDetail(message="") {
  $("payable-summary").textContent=message;
  $("payable-allocations").replaceChildren();
  $("payable-adjustments").replaceChildren();
}
async function refreshWorkspace() {
  try {
    const context=await api(base);
    const result=await api(payablesBase);
    if (!Array.isArray(result.payables) || !Array.isArray(result.evidence)) throw new Error("Danh sách trả về không hợp lệ.");
    renderPayables(result);
    renderEvidence(result);
    $("list-stale").hidden=true;
    $("context").textContent=context.project_name || "Dự án";
    $("account").textContent=context.account_name || "";
    $("workspace").hidden=false;
  } catch (error) {
    loseAccess(error,true);
    throw error;
  }
  if (currentDetail) await showPayable(currentDetail);
}
async function loadAll() {
  await run(async()=>{
    await refreshWorkspace();
    if (pending) notice(PENDING_NOTICE);
  });
}
async function showPayable(id) {
  try {
    const result=await api(`${payablesBase}/${encodeURIComponent(id)}`);
    if (!sameId(result.payable_id,id)) throw new Error("Chi tiết công nợ không hợp lệ.");
    renderPayable(result);
    currentDetail=id;
  } catch (error) {
    resetDetail("Chưa tải được chi tiết công nợ.");
    throw error;
  }
}
async function loadPayable() {
  const id=$("payable-id").value.trim();
  if (!UUID.test(id)) { notice("Mã công nợ không hợp lệ."); return; }
  await run(async()=>{
    currentDetail=null;
    await showPayable(id);
    if (pending) notice(PENDING_NOTICE);
  });
}
const validId=value=>typeof value==="string" && UUID.test(value);
const sameId=(actual,expected)=>validId(actual) && actual.toLowerCase()===expected.toLowerCase();
const nonNegative=value=>Number.isInteger(value) && value>=0;
// Match the server's text trimming before sending the same immutable value.
const commandText=value=>value.replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu,"");
function matchesReceipt(r,p) {
  if (r.action!==p.action) return false;
  switch (p.action) {
    case "recognize":
      return validId(r.payable_id) && sameId(r.claim_id,p.claim_id) && r.claim_revision===p.revision
        && Number.isInteger(r.recognized_vnd) && r.recognized_vnd>0 && r.adjustment_vnd===0
        && r.allocated_vnd===0 && r.adjusted_vnd===r.recognized_vnd && r.remaining_vnd===r.recognized_vnd;
    case "evidence":
      return validId(r.evidence_id) && sameId(r.counterparty_id,p.counterparty_id)
        && r.amount_vnd===p.amount_vnd && r.paid_on===p.paid_on && r.reference===p.reference
        && r.note===p.note && r.allocated_vnd===0 && r.unallocated_vnd===p.amount_vnd;
    case "allocate": {
      const target=p.allocations[0];
      const a=Array.isArray(r.allocations) && r.allocations.length===1 && r.allocations[0];
      return sameId(r.evidence_id,p.evidence_id) && validId(r.counterparty_id)
        && r.allocated_vnd===target.amount_vnd && nonNegative(r.unallocated_vnd) && a
        && validId(a.allocation_id) && sameId(a.payable_id,target.payable_id)
        && a.amount_vnd===target.amount_vnd && nonNegative(a.payable_allocated_vnd) && nonNegative(a.payable_remaining_vnd);
    }
    case "propose_adjustment":
      return validId(r.adjustment_id) && sameId(r.payable_id,p.payable_id) && r.delta_vnd===p.delta_vnd
        && r.reason===p.reason && r.status==="pending" && validId(r.proposed_by)
        && r.approved_by==null && Number.isInteger(r.adjustment_vnd) && nonNegative(r.remaining_vnd);
    case "approve_adjustment":
      return validId(r.adjustment_id) && sameId(r.adjustment_id,p.adjustment_id) && validId(r.payable_id)
        && Number.isInteger(r.delta_vnd) && r.delta_vnd!==0 && typeof r.reason==="string" && r.reason
        && r.status==="approved" && validId(r.proposed_by) && validId(r.approved_by)
        && Number.isInteger(r.adjustment_vnd) && nonNegative(r.remaining_vnd);
  }
  return false;
}
async function confirmWrite(command) {
  const {success,clear}=WRITES[command.payload.action];
  pending=null;
  if (command.inputs.every(([id,value])=>$(id).value===value)) {
    for (const id of clear) $(id).value="";
  }
  $("list-stale").hidden=false;
  if (currentDetail) resetDetail("Đang tải bản mới nhất.");
  try {
    await refreshWorkspace();
    notice(success);
  } catch (error) {
    loseAccess(error);
    if (currentDetail) resetDetail("Chi tiết chưa cập nhật sau khi ghi.");
    notice(success+" Chưa tải lại được dữ liệu. Bấm Tải bản mới nhất, không ghi lại.");
  }
}
async function submitWrite(retrying) {
  const command=pending;
  try {
    const result=await api(payablesBase,"POST",{...command.payload,key:command.key});
    if (!matchesReceipt(result,command.payload)) throw new Error("Phản hồi ghi không hợp lệ.");
  } catch (error) {
    loseAccess(error);
    // A retry can be rejected before the server checks for an earlier committed receipt.
    if (!retrying && error.definitive) {
      pending=null;
      notice(error.message);
      return;
    }
    notice(([401,403].includes(error.status) ? "Khôi phục quyền rồi tiếp tục trong thẻ này. " : "")+PENDING_NOTICE);
    return;
  }
  await confirmWrite(command);
}
async function saveWrite(payload) {
  await run(async()=>{
    if (pending) { notice(PENDING_NOTICE); return; }
    pending={key:crypto.randomUUID(),payload,inputs:WRITES[payload.action].fields.map(id=>[id,$(id).value])};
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
      const result=await api(`${payablesBase}/commands/${encodeURIComponent(command.key)}`);
      if (matchesReceipt(result,command.payload)) { await confirmWrite(command); return; }
    } catch (error) {
      loseAccess(error);
    }
    // Missing or malformed receipt is never evidence that the original POST did not commit.
    notice(PENDING_NOTICE);
  });
}
async function recognize() {
  const claim=$("recognize-claim").value.trim(), revision=Number($("recognize-revision").value);
  if (!UUID.test(claim) || !Number.isSafeInteger(revision) || revision<1) {
    notice("Kiểm tra lại mã đề nghị và bản đề nghị."); return;
  }
  await saveWrite({action:"recognize",claim_id:claim,revision});
}
async function recordEvidence() {
  const party=$("evidence-party").value.trim(), amount=Number($("evidence-amount").value);
  const paid=$("evidence-date").value, reference=commandText($("evidence-reference").value);
  if (!UUID.test(party) || !Number.isSafeInteger(amount) || amount<1 || !paid || !reference) {
    notice("Kiểm tra lại đối tác, số tiền, ngày và số chứng từ."); return;
  }
  await saveWrite({action:"evidence",counterparty_id:party,amount_vnd:amount,paid_on:paid,reference,note:null});
}
async function allocate() {
  const evidence=$("allocate-evidence").value.trim(), payable=$("allocate-payable").value.trim();
  const amount=Number($("allocate-amount").value);
  if (!UUID.test(evidence) || !UUID.test(payable) || !Number.isSafeInteger(amount) || amount<1) {
    notice("Kiểm tra lại chứng từ, công nợ và số tiền phân bổ."); return;
  }
  await saveWrite({action:"allocate",evidence_id:evidence,allocations:[{payable_id:payable,amount_vnd:amount}]});
}
async function proposeAdjustment() {
  const payable=$("adjust-payable").value.trim(), delta=Number($("adjust-delta").value);
  const reason=commandText($("adjust-reason").value);
  if (!UUID.test(payable) || !Number.isSafeInteger(delta) || delta===0 || !reason) {
    notice("Kiểm tra lại công nợ, chênh lệch và lý do điều chỉnh."); return;
  }
  await saveWrite({action:"propose_adjustment",payable_id:payable,delta_vnd:delta,reason});
}
async function approveAdjustment() {
  const adjustment=$("approve-adjustment-id").value.trim();
  if (!UUID.test(adjustment)) {
    notice("Kiểm tra lại mã điều chỉnh đã đề xuất."); return;
  }
  await saveWrite({action:"approve_adjustment",adjustment_id:adjustment});
}
document.addEventListener("DOMContentLoaded",()=>{
  if (!payablesBase) {
    $("reload").hidden=true;
    notice("Thiếu tham số dự án hợp lệ."); return;
  }
  $("reload").addEventListener("click",loadAll);
  $("check-write").addEventListener("click",checkWrite);
  $("retry-write").addEventListener("click",retryWrite);
  $("load-payable").addEventListener("click",loadPayable);
  $("recognize").addEventListener("click",recognize);
  $("record-evidence").addEventListener("click",recordEvidence);
  $("allocate").addEventListener("click",allocate);
  $("propose-adjustment").addEventListener("click",proposeAdjustment);
  $("approve-adjustment").addEventListener("click",approveAdjustment);
  accountId=new URLSearchParams(location.search).get("account");
  return loadAll();
});
