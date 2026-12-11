"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const claimsBase=base ? base.replace(/materials$/, "claims") : null;
const advancesBase=base ? base.replace(/materials$/, "advances") : null;
const settlementsBase=base ? base.replace(/materials$/, "settlements") : null;
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const CLAIM_PAGE_SIZE=50;
const PARTY_TYPE_LABEL={owner:"Chủ đầu tư",subcontract:"Nhà thầu phụ"};
let accountId=null, busy=false;
let claimsPage={filter:null, cursor:null, history:[], after:null, loaded:false, stale:false};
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
function hideIfAccessLost(error) {
  if ([401,403,404].includes(error.status)) $("workspace").hidden=true;
}
function syncClaimControls() {
  const disabled=busy || claimsPage.stale || !claimsPage.loaded;
  $("claim-prev").disabled=disabled || claimsPage.history.length===0;
  $("claim-next").disabled=disabled || claimsPage.after===null;
  $("claim-filter-apply").disabled=busy;
  $("claim-filter-clear").disabled=busy;
}
async function run(fn) {
  if (busy) return;
  busy=true; syncClaimControls(); notice();
  try { await fn(); } catch (error) {
    hideIfAccessLost(error);
    notice(error.message || "Không kết nối được. Vui lòng thử lại.");
  } finally { busy=false; syncClaimControls(); }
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
function renderClaims(rows, filter, history, cursor, after) {
  const nodes=rows.map(row=>el("li",`${row.claim_id} · ${row.party_name} · bản ${row.revision} · ${money(row.amount_vnd)} VND · ${LABEL[row.state]||row.state}`));
  if (!nodes.length) nodes.push(el("li",history.length ? "Không còn đề nghị trên trang này." : "Không tìm thấy đề nghị thanh toán."));
  const scope=filter ? `${PARTY_TYPE_LABEL[filter.type]} · ${filter.id}` : "Tất cả đối tác";
  $("claim-list").replaceChildren(...nodes);
  $("claim-page-info").textContent=`Trang ${history.length+1} · ${rows.length} đề nghị · ${scope}`;
  claimsPage={filter, history, cursor, after, loaded:true, stale:false};
}
async function showClaimsPage(filter=claimsPage.filter, history=[], cursor=null) {
  const query=new URLSearchParams({limit:String(CLAIM_PAGE_SIZE)});
  if (filter) {
    query.set("party_type",filter.type); query.set("party_id",filter.id);
  }
  if (cursor!==null) query.set("after",cursor);
  const list=$("claim-list");
  list.setAttribute("aria-busy","true");
  try {
    const result=await api(`${claimsBase}?${query}`);
    if (!Array.isArray(result.claims) || result.claims.length>CLAIM_PAGE_SIZE ||
        (result.after!==null && (typeof result.after!=="string" || !result.after ||
           result.after===cursor || history.includes(result.after)))) {
      throw new Error("Danh sách trả về không hợp lệ. Vui lòng thử lại.");
    }
    renderClaims(result.claims,filter,history,cursor,result.after);
  } finally {
    list.removeAttribute("aria-busy");
  }
}
async function applyClaimsFilter(event) {
  event.preventDefault();
  if (busy) return;
  const type=$("claim-party-type").value,id=$("claim-party-id").value.trim();
  if ((type || id) && (!Object.hasOwn(PARTY_TYPE_LABEL,type) || !UUID.test(id))) {
    notice("Chọn loại đối tác và nhập mã đối tác hợp lệ."); return;
  }
  await run(()=>showClaimsPage(type ? {type,id} : null));
}
async function clearClaimsFilter() {
  await run(async()=>{
    await showClaimsPage(null);
    $("claim-party-type").value=""; $("claim-party-id").value="";
  });
}
async function stepClaims(direction) {
  if (busy || claimsPage.stale || !claimsPage.loaded) return;
  const {filter,history,cursor,after}=claimsPage;
  if ((direction==="next" && after===null) || (direction==="prev" && !history.length)) return;
  await run(async()=>{
    if (direction==="next") await showClaimsPage(filter,[...history,cursor],after);
    else await showClaimsPage(filter,history.slice(0,-1),history.at(-1));
    $("claim-list").focus({preventScroll:true});
  });
}
function invalidateClaimsPage() {
  claimsPage={...claimsPage,history:[],cursor:null,after:null,stale:true};
  if (claimsPage.loaded) $("claim-page-info").textContent="Danh sách chưa cập nhật sau khi ghi. Bấm Tải bản mới nhất để về trang đầu.";
  syncClaimControls();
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
  await showClaimsPage();
  renderAdvances(await api(advancesBase));
  renderSettlements(await api(settlementsBase));
}
async function loadAll() {
  await run(async()=>{
    if (!$("context").textContent) {
      const context=await api(base);
      $("context").textContent=context.project_name || "Dự án";
      $("account").textContent=context.account_name || "";
    }
    await refreshLists();
  });
}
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
  invalidateClaimsPage();
  for (const id of clearIds) $(id).value="";
  try {
    await refreshLists();
    notice(success);
  } catch (error) {
    hideIfAccessLost(error);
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
  $("claims-filter").addEventListener("submit",applyClaimsFilter);
  $("claim-filter-clear").addEventListener("click",clearClaimsFilter);
  $("claim-prev").addEventListener("click",()=>stepClaims("prev"));
  $("claim-next").addEventListener("click",()=>stepClaims("next"));
  $("record-advance").addEventListener("click",recordAdvance);
  $("record-settlement").addEventListener("click",recordSettlement);
  accountId=new URLSearchParams(location.search).get("account");
  return loadAll();
});
