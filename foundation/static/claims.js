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
const REJECTED_WRITE=[400,401,403,404,405,409,422];
const PENDING_WRITE_NOTICE="Chưa xác nhận lệnh đã được ghi. Kiểm tra kết quả ghi hoặc gửi lại lệnh gốc trong thẻ này. Không tải lại trang hoặc tạo lệnh mới.";
const money=value=>Number(value||0).toLocaleString("vi-VN");
const LABEL={draft:"nháp", submitted:"đã gửi", returned:"bị trả lại", approved:"đã duyệt"};
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
function el(tag,text) { const node=document.createElement(tag); if (text!==undefined) node.textContent=text; return node; }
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
  if (!result || typeof result!=="object" || Array.isArray(result)) {
    throw new Error("Phản hồi không hợp lệ. Vui lòng thử lại.");
  }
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
  $("check-write").hidden=pendingWrites.size===0;
  $("check-write").disabled=busy;
  for (const [id,url] of [["retry-advance",advancesBase],["retry-settlement",settlementsBase]]) {
    $(id).hidden=!pendingWrites.has(url);
    $(id).disabled=busy;
  }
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
function matchesWrite(result, payload) {
  const sameId=(actual,expected)=>typeof actual==="string" && UUID.test(actual)
    && actual.toLowerCase()===expected.toLowerCase();
  if (result.action!==payload.action || !sameId(result.counterparty_id,payload.counterparty_id)
      || !sameId(result.agreement_id,payload.agreement_id) || result.amount_vnd!==payload.amount_vnd) return false;
  if (payload.action==="advance") {
    return typeof result.advance_id==="string" && UUID.test(result.advance_id)
      && result.received_on===payload.received_on && result.applied_vnd===0
      && result.outstanding_vnd===payload.amount_vnd;
  }
  const applied=payload.applications[0];
  const recorded=Array.isArray(result.applied) && result.applied.length===1 && result.applied[0];
  return typeof result.settlement_id==="string" && UUID.test(result.settlement_id)
    && result.settled_on===payload.settled_on && result.applied_vnd===applied.amount_vnd
    && recorded && sameId(recorded.advance_id,applied.advance_id) && recorded.amount_vnd===applied.amount_vnd
    && Number.isSafeInteger(recorded.outstanding_vnd) && recorded.outstanding_vnd>=0;
}
function finishWrite(url, pending) {
  pendingWrites.delete(url);
  invalidateClaimsPage();
  if (pending.inputs.every(([id,value])=>$(id).value===value)) {
    for (const id of pending.clearIds) $(id).value="";
  }
  return pending.success;
}
async function refreshAfterWrite(message) {
  try {
    await refreshLists();
    $("workspace").hidden=false;
    notice(message);
  } catch (error) {
    hideIfAccessLost(error);
    notice(message+" Chưa tải lại được danh sách. Bấm Tải bản mới nhất khi có quyền truy cập, không ghi lại lệnh đã xác nhận.");
  }
}
async function checkWrites() {
  await run(async()=>{
    const confirmed=[];
    for (const [url,pending] of pendingWrites) {
      try {
        // Scoped by workspace, project, account, and the original key. A missing receipt
        // can race an in-flight POST, so only a matching positive result resolves it.
        const result=await api(`${claimsBase}/commands/${encodeURIComponent(pending.key)}`);
        if (matchesWrite(result,pending.payload)) confirmed.push(finishWrite(url,pending));
      } catch (error) {
        if ([401,403].includes(error.status)) hideIfAccessLost(error);
      }
    }
    const remaining=pendingWrites.size ? PENDING_WRITE_NOTICE : "";
    if (confirmed.length) await refreshAfterWrite([...confirmed,remaining].filter(Boolean).join(" "));
    else notice(remaining);
  });
}
async function saveWrite(url, payload, clearIds, success) {
  const fingerprint=JSON.stringify(payload);
  const prior=pendingWrites.get(url);
  if (prior && prior.fingerprint!==fingerprint) {
    notice(PENDING_WRITE_NOTICE);
    return;
  }
  const formIds=payload.action==="advance" ? ["advance-party","advance-agreement"] : ["settle-party","settle-agreement"];
  const pending=prior || {key:crypto.randomUUID(),fingerprint,payload,clearIds,success,
    inputs:[...formIds,...clearIds].map(id=>[id,$(id).value])};
  pendingWrites.set(url,pending);
  await sendWrite(url,pending,Boolean(prior));
}
async function retryWrite(url) {
  await run(async()=>{
    const pending=pendingWrites.get(url);
    if (pending) await sendWrite(url,pending,true);
  });
}
async function sendWrite(url,pending,retrying) {
  try {
    // Use the original command, not form fields that may have changed since the timeout.
    const result=await api(url,"POST",{...pending.payload,key:pending.key});
    if (!matchesWrite(result,pending.payload)) throw new Error("Phản hồi ghi không hợp lệ.");
  } catch (error) {
    // A subsequent rejection does not resolve an earlier lost response. In particular,
    // the server can reject authorization before checking any existing command receipt.
    if (!retrying && error.definitive) {
      pendingWrites.delete(url);
      if ([401,403].includes(error.status)) hideIfAccessLost(error);
      notice(error.message);
      return;
    }
    if ([401,403].includes(error.status)) hideIfAccessLost(error);
    notice((error.status===401 || error.status===403
      ? "Chưa đủ quyền kiểm tra. Khôi phục quyền rồi tiếp tục trong thẻ này. " : "")+PENDING_WRITE_NOTICE);
    return;
  }
  const message=finishWrite(url,pending);
  await refreshAfterWrite(message);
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
  $("check-write").addEventListener("click",checkWrites);
  $("retry-advance").addEventListener("click",()=>retryWrite(advancesBase));
  $("retry-settlement").addEventListener("click",()=>retryWrite(settlementsBase));
  $("claims-filter").addEventListener("submit",applyClaimsFilter);
  $("claim-filter-clear").addEventListener("click",clearClaimsFilter);
  $("claim-prev").addEventListener("click",()=>stepClaims("prev"));
  $("claim-next").addEventListener("click",()=>stepClaims("next"));
  $("record-advance").addEventListener("click",recordAdvance);
  $("record-settlement").addEventListener("click",recordSettlement);
  accountId=new URLSearchParams(location.search).get("account");
  return loadAll();
});
