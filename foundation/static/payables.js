"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const payablesBase=base ? base.replace(/materials$/, "payables") : null;
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
let accountId=null, busy=false;
const money=value=>Number(value||0).toLocaleString("vi-VN");
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
function el(tag,text) { const node=document.createElement(tag); if (text!==undefined) node.textContent=text; return node; }
async function api(url,method="GET",payload=null) {
  const options={cache:"no-store",signal:AbortSignal.timeout(9000),headers:{},method};
  if (accountId) options.headers["X-CRM-Account"]=accountId;
  if (payload!==null) { options.headers["Content-Type"]="application/json"; options.body=JSON.stringify(payload); }
  const response=await fetch(url,options); let result={};
  try { result=await response.json(); } catch (_) { /* generic message below */ }
  if (!response.ok) throw Object.assign(new Error(result.message || "Không thực hiện được."),{status:response.status});
  return result;
}
async function run(fn) {
  if (busy) return; busy=true; notice();
  try { await fn(); } catch (error) {
    if ([401,403,404].includes(error.status)) { $("workspace").hidden=true; }
    notice(error.message || "Không kết nối được. Vui lòng thử lại.");
  } finally { busy=false; }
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
    adjustments.append(el("li",`Điều chỉnh ${money(row.delta_vnd)} VND · ${row.reason}`));
  }
}
async function loadAll() {
  await run(async()=>{
    const result=await api(payablesBase);
    renderPayables(result);
    renderEvidence(result);
  });
}
async function loadPayable() {
  const id=$("payable-id").value.trim();
  if (!UUID.test(id)) { notice("Mã công nợ không hợp lệ."); return; }
  await run(async()=>{ renderPayable(await api(`${payablesBase}/${encodeURIComponent(id)}`)); });
}
async function recognize() {
  const claim=$("recognize-claim").value.trim(), revision=Number($("recognize-revision").value);
  if (!UUID.test(claim) || !Number.isSafeInteger(revision) || revision<1) {
    notice("Kiểm tra lại mã đề nghị và bản đề nghị."); return;
  }
  await run(async()=>{
    await api(payablesBase,"POST",{action:"recognize",key:crypto.randomUUID(),
      claim_id:claim,revision});
    await loadAll();
  });
}
async function recordEvidence() {
  const party=$("evidence-party").value.trim(), amount=Number($("evidence-amount").value);
  const paid=$("evidence-date").value, reference=$("evidence-reference").value.trim();
  if (!UUID.test(party) || !Number.isSafeInteger(amount) || amount<1 || !paid || !reference) {
    notice("Kiểm tra lại đối tác, số tiền, ngày và số chứng từ."); return;
  }
  await run(async()=>{
    await api(payablesBase,"POST",{action:"evidence",key:crypto.randomUUID(),
      counterparty_id:party,amount_vnd:amount,paid_on:paid,reference,note:null});
    await loadAll();
  });
}
async function allocate() {
  const evidence=$("allocate-evidence").value.trim(), payable=$("allocate-payable").value.trim();
  const amount=Number($("allocate-amount").value);
  if (!UUID.test(evidence) || !UUID.test(payable) || !Number.isSafeInteger(amount) || amount<1) {
    notice("Kiểm tra lại chứng từ, công nợ và số tiền phân bổ."); return;
  }
  await run(async()=>{
    await api(payablesBase,"POST",{action:"allocate",key:crypto.randomUUID(),
      evidence_id:evidence,allocations:[{payable_id:payable,amount_vnd:amount}]});
    await loadAll();
  });
}
async function adjust() {
  const payable=$("adjust-payable").value.trim(), delta=Number($("adjust-delta").value);
  const reason=$("adjust-reason").value.trim();
  if (!UUID.test(payable) || !Number.isSafeInteger(delta) || delta===0 || !reason) {
    notice("Kiểm tra lại công nợ, chênh lệch và lý do điều chỉnh."); return;
  }
  await run(async()=>{
    await api(payablesBase,"POST",{action:"adjust",key:crypto.randomUUID(),
      payable_id:payable,delta_vnd:delta,reason});
    await loadAll();
  });
}
document.addEventListener("DOMContentLoaded",()=>{
  $("workspace").hidden=!payablesBase;
  if (!payablesBase) { notice("Thiếu tham số dự án hợp lệ."); return; }
  $("reload").addEventListener("click",loadAll);
  $("load-payable").addEventListener("click",loadPayable);
  $("recognize").addEventListener("click",recognize);
  $("record-evidence").addEventListener("click",recordEvidence);
  $("allocate").addEventListener("click",allocate);
  $("adjust").addEventListener("click",adjust);
  accountId=new URLSearchParams(location.search).get("account");
  loadAll();
  api(base).then(context=>{
    $("context").textContent=context.project_name || "Dự án";
    $("account").textContent=context.account_name || "";
    $("workspace").hidden=false;
  }).catch(error=>notice(error.message || "Không tải được dự án."));
});
