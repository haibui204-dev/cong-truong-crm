"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const sitesBase=base ? base.replace(/materials$/, "stock-sites") : null;
const deliveriesBase=base ? base.replace(/materials$/, "deliveries") : null;
const stockBase=base ? base.replace(/materials$/, "stock") : null;
const ordersBase=base ? base.replace(/materials$/, "purchase-orders") : null;
const KINDS={receipt:"Nhập kho",issue:"Xuất kho",transfer:"Luân chuyển",reversal:"Đảo bút toán"};
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const REJECTED_WRITE=[400,401,403,404,405,409,422];
const PENDING_WRITE_NOTICE="Chưa xác nhận lệnh đã được ghi. Kiểm tra kết quả ghi hoặc gửi lại lệnh gốc trong thẻ này. Không tải lại trang hoặc tạo lệnh mới.";
function pendingWriteNotice() { return receiptOnly ? "Chưa xác nhận lệnh. Chỉ kiểm tra biên nhận; không gửi lại hoặc tạo lệnh mới." : PENDING_WRITE_NOTICE; }
let accountId=null, busy=false, balancesAfter=null, movementsAfter=null, deliveriesAfter=null;
let sites=[], orders=[], reversing=null;
const pendingWrites=new Map();
let receiptOnly=false;
function hideProject() {
  if (pendingWrites.size) receiptOnly=true;
  $("workspace").hidden=true;
}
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
  // An unreadable successful response is never an empty success: the write
  // may have committed, so it stays an unknown outcome for the caller.
  if (!result || typeof result!=="object" || Array.isArray(result)) {
    throw new Error("Phản hồi không hợp lệ. Vui lòng thử lại.");
  }
  return result;
}
function syncPendingControls() {
  if (!pendingWrites.size) receiptOnly=false;
  $("pending-panel").hidden=pendingWrites.size===0;
  $("check-write").disabled=busy;
  $("retry-write").disabled=busy || receiptOnly || $("workspace").hidden;
  $("receipt-only").hidden=!receiptOnly;
  $("project-recovery").hidden=!accountId || !$("workspace").hidden;
  $("refresh-project").disabled=busy;
}
async function run(fn) {
  if (busy) return; busy=true; syncPendingControls(); notice();
  try { await fn(); } catch (error) {
    if ([401,403,404].includes(error.status)) { hideProject(); }
    notice((error.message || "Không kết nối được. Vui lòng thử lại.")+(pendingWrites.size ? " "+pendingWriteNotice() : ""));
  } finally { busy=false; syncPendingControls(); }
}
function balanceRow(site) {
  const li=el("li","");
  li.append(el("strong",`${site.code} — ${site.name}`));
  if (!site.lines.length) li.append(el("p", "Chưa có bút toán kho."));
  for (const line of site.lines) {
    li.append(el("p", `${line.boq_code} — ${line.boq_name} · tồn đầu ${line.opening_quantity} ${line.unit}`+
      ` · phát sinh ${line.movement_quantity} · tồn cuối ${line.closing_quantity} ${line.unit}`));
  }
  return li;
}
function movementRow(item) {
  const li=el("li","");
  const sign=item.direction===1 ? "+" : "−";
  li.append(el("strong",`${KINDS[item.kind] || item.kind} · ${sign}${item.quantity} ${item.unit} · ${item.site_code}`));
  li.append(el("p",`${item.boq_code} — ${item.boq_name} · ngày ${item.occurred_on} · ${item.actor}`));
  if (item.kind==="reversal") {
    li.append(el("p",`Đảo bút toán ${item.reverses_movement_id} (${item.reverses_kind} ${item.reverses_quantity} ${item.unit}) · lý do: ${item.reason}`));
  }
  if (item.kind!=="reversal") {
    const reverse=el("button","Đảo bút toán"); reverse.type="button";
    reverse.onclick=()=>{ if (pendingWrites.has("reverse")) { notice(pendingWriteNotice()); return; }
      reversing={item}; $("reverse-target").textContent=`${KINDS[item.kind] || item.kind} ${item.quantity} ${item.unit} · ${item.site_code}`;
      $("reverse-quantity").value=item.quantity; $("reverse-reason").value=""; $("reverse-date").value=new Date().toISOString().slice(0,10);
      $("reverse-form").hidden=false; $("reverse-reason").focus(); };
    li.append(reverse);
  }
  return li;
}
function deliveryRow(item) {
  const li=el("li","");
  li.append(el("strong",`${item.code} · đơn ${item.order_code} · ${item.site_code} · ${item.received_on}`));
  for (const line of item.lines) {
    li.append(el("p",`${line.boq_code} — ${line.boq_name}: nhận ${line.quantity} ${line.unit}`));
  }
  li.append(el("p",`Người ghi nhận: ${item.actor}`));
  return li;
}
function fillSiteSelects() {
  for (const id of ["receipt-site","issue-site","transfer-from","transfer-to"]) {
    const select=$(id); const previous=select.value;
    select.replaceChildren(...sites.map(item=>{ const option=el("option",`${item.code} — ${item.name}`); option.value=item.site_id; return option; }));
    if (previous) select.value=previous;
  }
}
function fillOrderSelect() {
  const select=$("receipt-order"); const previous=select.value;
  const open=orders.filter(item=>item.state==="issued" && item.lines.some(line=>Number(line.outstanding_quantity)>0));
  select.replaceChildren(...open.map(item=>{ const option=el("option",`${item.code} · ${item.supplier_name}`); option.value=item.purchase_order_id; return option; }));
  if (previous) select.value=previous;
  renderReceiptLines();
}
function renderReceiptLines() {
  const order=orders.find(item=>item.purchase_order_id===$("receipt-order").value);
  const container=$("receipt-lines");
  if (!order) { container.replaceChildren(el("p","Chọn đơn đã phát hành còn hàng cần nhận.")); return; }
  const rows=order.lines.map(line=>{
    const label=el("label",`${line.boq_code} — ${line.boq_name} · còn lại ${line.outstanding_quantity} ${line.unit}`);
    const input=el("input"); input.type="text"; input.inputMode="decimal";
    input.required=true; input.maxLength=13; input.dataset.lineId=line.line_id;
    input.placeholder="0.000";
    label.append(input); return label;
  });
  container.replaceChildren(...rows);
}
function renderBalances(result,append) {
  const items=result.items;
  if (append) for (const item of items) $("balances").append(balanceRow(item));
  else $("balances").replaceChildren(...items.map(balanceRow));
  balancesAfter=result.after; $("more-balances").hidden=!balancesAfter;
}
function renderMovements(result,append) {
  const items=result.items;
  if (append) for (const item of items) $("movements").append(movementRow(item));
  else $("movements").replaceChildren(...items.map(movementRow));
  movementsAfter=result.after; $("more-movements").hidden=!movementsAfter;
}
function renderDeliveries(result,append) {
  const items=result.items;
  if (append) for (const item of items) $("deliveries").append(deliveryRow(item));
  else $("deliveries").replaceChildren(...items.map(deliveryRow));
  deliveriesAfter=result.after; $("more-deliveries").hidden=!deliveriesAfter;
}
async function load(more=false) {
  const balances=await api(stockBase+(more && balancesAfter ? `?view=balances&after=${encodeURIComponent(balancesAfter)}` : "?view=balances"));
  if (typeof balances.account_id!=="string" || (accountId && balances.account_id!==accountId)) {
    throw Object.assign(new Error("Phiên đăng nhập đã thay đổi. Hãy chọn lại dự án."),{status:403});
  }
  accountId=balances.account_id; $("context").textContent=balances.project_name; $("account").textContent=balances.account_name;
  $("workspace").hidden=false;
  renderBalances(balances,more);
  if (!more) {
    const movements=await api(stockBase+"?view=movements");
    if (movements.account_id!==accountId) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi."),{status:403});
    renderMovements(movements,false);
    const deliveries=await api(deliveriesBase);
    if (deliveries.account_id!==accountId) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi."),{status:403});
    renderDeliveries(deliveries,false);
    const siteList=await api(sitesBase+"?limit=100");
    if (siteList.account_id!==accountId) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi."),{status:403});
    sites=siteList.items; fillSiteSelects();
    const orderList=await api(ordersBase+"?limit=100");
    if (orderList.account_id!==accountId) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi."),{status:403});
    orders=orderList.items; fillOrderSelect();
    $("list-stale").hidden=true;
  }
}
async function loadMoreBalances() {
  const balances=await api(stockBase+(balancesAfter ? `?view=balances&after=${encodeURIComponent(balancesAfter)}` : "?view=balances"));
  renderBalances(balances,true);
}
async function loadMoreMovements() {
  const movements=await api(stockBase+(movementsAfter ? `?view=movements&after=${encodeURIComponent(movementsAfter)}` : "?view=movements"));
  renderMovements(movements,true);
}
async function loadMoreDeliveries() {
  const deliveries=await api(deliveriesBase+(deliveriesAfter ? `?after=${encodeURIComponent(deliveriesAfter)}` : ""));
  renderDeliveries(deliveries,true);
}
const validId=value=>typeof value==="string" && UUID.test(value);
const sameId=(actual,expected)=>validId(actual) && typeof expected==="string"
  && actual.toLowerCase()===expected.toLowerCase();
// Align command text with the server's strip operation.
const commandText=value=>value.replace(/^[\p{White_Space}\u001c-\u001f]+|[\p{White_Space}\u001c-\u001f]+$/gu,"");
// Server quantities are rendered with exactly three decimals.
const quantityText=value=>{ const [whole,frac=""]=String(value).split("."); return whole+"."+(frac+"000").slice(0,3); };
function matchesWrite(result,payload) {
  if (!result || result.action!==payload.action) return false;
  switch (payload.action) {
    case "site":
      return validId(result.site_id) && result.code===payload.code && result.name===payload.name;
    case "receipt":
      return validId(result.receipt_id) && sameId(result.purchase_order_id,payload.purchase_order_id)
        && sameId(result.site_id,payload.site_id) && result.received_on===payload.received_on
        && Array.isArray(result.lines) && result.lines.length===payload.lines.length
        && result.lines.every((line,index)=>validId(line.receipt_line_id)
          && sameId(line.order_line_id,payload.lines[index].order_line_id)
          && quantityText(line.quantity)===quantityText(payload.lines[index].quantity));
    case "issue":
      return validId(result.movement_id) && sameId(result.site_id,payload.site_id)
        && result.boq_version===payload.boq_version && sameId(result.boq_item_id,payload.boq_item_id)
        && result.unit===payload.unit && quantityText(result.quantity)===quantityText(payload.quantity)
        && result.occurred_on===payload.occurred_on;
    case "transfer":
      return validId(result.transfer_id) && sameId(result.from_site_id,payload.from_site_id)
        && sameId(result.to_site_id,payload.to_site_id) && result.boq_version===payload.boq_version
        && sameId(result.boq_item_id,payload.boq_item_id) && result.unit===payload.unit
        && quantityText(result.quantity)===quantityText(payload.quantity)
        && result.occurred_on===payload.occurred_on
        && Array.isArray(result.movement_ids) && result.movement_ids.length===2
        && result.movement_ids.every(validId);
    case "reverse":
      return Array.isArray(result.reversal_movement_ids) && result.reversal_movement_ids.length>0
        && result.reversal_movement_ids.every(validId)
        && Array.isArray(result.reverses_movement_ids)
        && result.reverses_movement_ids.some(id=>sameId(id,payload.movement_id))
        && quantityText(result.quantity)===quantityText(payload.quantity)
        && result.reason===payload.reason && result.occurred_on===payload.occurred_on;
  }
  return false;
}
// One reusable pending-write helper for every stock form (site, receipt,
// issue, transfer, reversal): the payload and key are minted once and kept
// until a matching receipt is confirmed. Supply/quantity forms can adopt
// the same shape by supplying url, form, success text and a build().
const WRITES={
  site:{url:sitesBase,form:"site-form",success:"Đã lưu công trường.",
    build:()=>({action:"site",code:$("site-code").value,name:commandText($("site-name").value)})},
  receipt:{url:deliveriesBase,form:"receipt-form",success:"Đã ghi nhận giao hàng.",
    build:()=>({action:"receipt",purchase_order_id:$("receipt-order").value,site_id:$("receipt-site").value,
      received_on:$("receipt-date").value,
      lines:[...$("receipt-lines").querySelectorAll("input")].filter(input=>input.value.trim()!=="")
        .map(input=>({order_line_id:input.dataset.lineId,quantity:input.value.trim()}))})},
  issue:{url:stockBase,form:"issue-form",success:"Đã ghi xuất kho.",
    build:()=>({action:"issue",site_id:$("issue-site").value,boq_version:Number($("issue-boq-version").value),
      boq_item_id:$("issue-boq-item").value,unit:$("issue-unit").value,
      quantity:$("issue-quantity").value,occurred_on:$("issue-date").value})},
  transfer:{url:stockBase,form:"transfer-form",success:"Đã ghi luân chuyển.",
    build:()=>({action:"transfer",from_site_id:$("transfer-from").value,to_site_id:$("transfer-to").value,
      boq_version:Number($("transfer-boq-version").value),boq_item_id:$("transfer-boq-item").value,
      unit:$("transfer-unit").value,quantity:$("transfer-quantity").value,
      occurred_on:$("transfer-date").value})},
  reverse:{url:stockBase,form:"reverse-form",success:"Đã ghi đảo bút toán.",
    build:()=>{ if (!reversing) throw new Error("Hãy chọn bút toán cần đảo.");
      return {action:"reverse",movement_id:reversing.item.movement_id,quantity:$("reverse-quantity").value,
        reason:commandText($("reverse-reason").value),occurred_on:$("reverse-date").value}; }}
};
function finishWrite(slot,pending) {
  pendingWrites.delete(slot); syncPendingControls();
  const spec=WRITES[slot];
  // Only clear the form when it still holds the confirmed payload; edits
  // made while the outcome was unknown belong to the user, not the receipt.
  let unchanged=false;
  try { unchanged=JSON.stringify(spec.build())===pending.fingerprint; } catch (_) {}
  if (unchanged) $(spec.form).reset();
  if (slot==="reverse") { reversing=null; $("reverse-form").hidden=true; }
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
      pendingWrites.delete(slot); syncPendingControls();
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
    // A changed form while its outcome is unknown is a new intent: refuse
    // it instead of silently minting a second command for the same slot.
    notice(pendingWriteNotice());
    return;
  }
  const pending=prior || {key:crypto.randomUUID(),fingerprint,payload,url:WRITES[slot].url};
  pendingWrites.set(slot,pending); syncPendingControls();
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
$("refresh-project").onclick=()=>run(async()=>{ if (accountId) await load(false); });
$("check-write").onclick=()=>checkWrites();
$("retry-write").onclick=()=>retryWrites();
$("more-balances").onclick=()=>run(loadMoreBalances);
$("more-movements").onclick=()=>run(loadMoreMovements);
$("more-deliveries").onclick=()=>run(loadMoreDeliveries);
$("receipt-order").onchange=renderReceiptLines;
$("reverse-dismiss").onclick=()=>{
  if (pendingWrites.has("reverse")) { notice(pendingWriteNotice()); return; }
  reversing=null; $("reverse-form").hidden=true;
};
$("site-form").onsubmit=event=>run(async()=>{ event.preventDefault(); await saveWrite("site"); });
$("receipt-form").onsubmit=event=>run(async()=>{ event.preventDefault(); await saveWrite("receipt"); });
$("issue-form").onsubmit=event=>run(async()=>{ event.preventDefault(); await saveWrite("issue"); });
$("transfer-form").onsubmit=event=>run(async()=>{ event.preventDefault(); await saveWrite("transfer"); });
$("reverse-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!reversing) return;
  await saveWrite("reverse");
});
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await load(false); }
void run(start);
