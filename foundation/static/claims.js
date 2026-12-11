"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const claimsBase=base ? base.replace(/materials$/, "claims") : null;
const advancesBase=base ? base.replace(/materials$/, "advances") : null;
const settlementsBase=base ? base.replace(/materials$/, "settlements") : null;
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
let accountId=null, busy=false;
const pendingWrites=new Map();
const money=value=>Number(value||0).toLocaleString("vi-VN");
const LABEL={draft:"nháp", submitted:"đã gửi", returned:"bị trả lại", approved:"đã duyệt"};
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
function claimCard(row) {
  const li=el("li","");
  li.append(el("strong",`Bản ${row.revision} · ${money(row.amount_vnd)} VND · ${LABEL[row.state]||row.state}`));
  if (row.reason) li.append(el("p",`Lý do sửa: ${row.reason}`));
  for (const decision of row.decisions || []) {
    li.append(el("p",`${decision.action} · ${decision.actor_id.slice(0,8)}… · ${decision.decided_at}`));
    if (decision.reason) li.append(el("p",`Ý kiến: ${decision.reason}`));
  }
  for (const certificate of row.certificates || []) {
    li.append(el("p",`Chứng nhận ${certificate.certificate_id.slice(0,8)}…: ${money(certificate.amount_vnd)} VND · đã nghiệm thu ${money(certificate.certified_vnd)} · đã đề nghị ${money(certificate.claimed_vnd)} · còn ${money(certificate.remaining_vnd)}`));
  }
  return li;
}
function renderClaim(result) {
  $("claim-summary").textContent=`${result.claim_id} · ${result.party_name} · ${LABEL[result.state]||result.state} · ${money(result.amount_vnd)} VND`;
  const list=$("claim-revisions"); list.replaceChildren();
  for (const row of result.revisions) list.append(claimCard(row));
}
function renderClaims(result) {
  const list=$("claim-list"); list.replaceChildren();
  if (!result.claims.length) list.append(el("li","Chưa có đề nghị thanh toán nào."));
  for (const row of result.claims) {
    list.append(el("li",`${row.claim_id} · ${row.party_name} · bản ${row.revision} · ${money(row.amount_vnd)} VND · ${LABEL[row.state]||row.state}`));
  }
}
function renderAdvances(result) {
  const list=$("advance-list"); list.replaceChildren();
  if (!result.advances.length) list.append(el("li","Chưa ghi tạm ứng nào."));
  for (const row of result.advances) {
    list.append(el("li",`${row.advance_id} · ${money(row.amount_vnd)} VND · đã cấn trừ ${money(row.applied_vnd)} · còn thu hồi ${money(row.outstanding_vnd)}`));
  }
}
function renderSettlements(result) {
  const list=$("settlement-list"); list.replaceChildren();
  if (!result.settlements.length) list.append(el("li","Chưa có quyết toán nào."));
  for (const row of result.settlements) {
    const detail=(row.applications||[]).map(item=>`${item.advance_id.slice(0,8)}… −${money(item.amount_vnd)}`).join(", ");
    list.append(el("li",`${row.settlement_id} · ${money(row.amount_vnd)} VND · đã cấn trừ ${money(row.applied_vnd)}${detail?` (${detail})`:""}`));
  }
}
async function loadClaim() {
  const id=$("claim-id").value.trim();
  if (!UUID.test(id)) { notice("Mã đề nghị không hợp lệ."); return; }
  await run(async()=>{ renderClaim(await api(`${claimsBase}/${encodeURIComponent(id)}`)); });
}
async function refreshLists() {
  renderClaims(await api(claimsBase));
  renderAdvances(await api(advancesBase));
  renderSettlements(await api(settlementsBase));
}
async function loadAll() { await run(refreshLists); }
async function saveWrite(url, payload, clearIds, success) {
  const fingerprint=JSON.stringify(payload);
  const prior=pendingWrites.get(url);
  if (prior && prior.fingerprint!==fingerprint) {
    notice("Chưa xác nhận kết quả lệnh trước. Kiểm tra danh sách hoặc thử lại với nội dung cũ trước khi ghi lệnh khác.");
    return;
  }
  const key=prior?.key || crypto.randomUUID();
  pendingWrites.set(url,{key,fingerprint});
  try {
    await api(url,"POST",{...payload,key});
  } catch (error) {
    // A timeout or server error may arrive after commit. Retry with the same key.
    if ([400,401,403,404,409,422].includes(error.status)) {
      pendingWrites.delete(url);
      throw error;
    }
    notice("Chưa xác nhận lệnh đã được ghi. Giữ nguyên nội dung và thử lại; không nhập lại thành lệnh mới.");
    return;
  }
  pendingWrites.delete(url);
  for (const id of clearIds) $(id).value="";
  try {
    await refreshLists();
    notice(success);
  } catch (_) {
    notice(success+" Chưa tải lại được danh sách. Bấm Tải bản mới nhất, không ghi lại.");
  }
}
async function recordAdvance() {
  const party=$("advance-party").value.trim(), agreement=$("advance-agreement").value.trim();
  const amount=Number($("advance-amount").value), received=$("advance-date").value;
  if (!UUID.test(party) || !UUID.test(agreement) || !Number.isSafeInteger(amount) || amount<1 || !received) {
    notice("Kiểm tra lại đối tác, hợp đồng, số tiền và ngày nhận."); return;
  }
  await run(async()=>{
    await saveWrite(advancesBase,{action:"advance",counterparty_id:party,
      agreement_id:agreement,amount_vnd:amount,received_on:received,note:null},
      ["advance-amount","advance-date"],"Đã ghi tạm ứng.");
  });
}
async function recordSettlement() {
  const party=$("settle-party").value.trim(), agreement=$("settle-agreement").value.trim();
  const amount=Number($("settle-amount").value), settled=$("settle-date").value;
  const advance=$("settle-advance").value.trim(), applied=Number($("settle-apply").value);
  if (!UUID.test(party) || !UUID.test(agreement) || !Number.isSafeInteger(amount) || amount<1
      || !settled || !UUID.test(advance) || !Number.isSafeInteger(applied) || applied<1) {
    notice("Kiểm tra lại đối tác, hợp đồng, giá trị và tạm ứng cấn trừ."); return;
  }
  await run(async()=>{
    await saveWrite(settlementsBase,{action:"settlement",
      counterparty_id:party,agreement_id:agreement,amount_vnd:amount,settled_on:settled,note:null,
      applications:[{advance_id:advance,amount_vnd:applied}]},
      ["settle-amount","settle-date","settle-advance","settle-apply"],"Đã ghi quyết toán.");
  });
}
document.addEventListener("DOMContentLoaded",()=>{
  $("workspace").hidden=!claimsBase;
  if (!claimsBase) { notice("Thiếu tham số dự án hợp lệ."); return; }
  $("load-claim").addEventListener("click",loadClaim);
  $("reload").addEventListener("click",loadAll);
  $("record-advance").addEventListener("click",recordAdvance);
  $("record-settlement").addEventListener("click",recordSettlement);
  accountId=new URLSearchParams(location.search).get("account");
  loadAll();
  api(base).then(context=>{
    $("context").textContent=context.project_name || "Dự án";
    $("account").textContent=context.account_name || "";
    $("workspace").hidden=false;
  }).catch(error=>notice(error.message || "Không tải được dự án."));
});
