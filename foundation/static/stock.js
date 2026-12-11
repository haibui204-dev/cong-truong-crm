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
let accountId=null, busy=false, balancesAfter=null, movementsAfter=null, deliveriesAfter=null;
let sites=[], orders=[], reversing=null;
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
function el(tag,text) { const node=document.createElement(tag); if (text!==undefined) node.textContent=text; return node; }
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
  if (busy) return; busy=true; notice();
  try { await fn(); } catch (error) {
    if ([401,403,404].includes(error.status)) { $("workspace").hidden=true; }
    notice(error.message || "Không kết nối được. Vui lòng thử lại.");
  } finally { busy=false; }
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
    reverse.onclick=()=>{ reversing={item}; $("reverse-target").textContent=`${KINDS[item.kind] || item.kind} ${item.quantity} ${item.unit} · ${item.site_code}`;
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
$("reload").onclick=()=>run(()=>load(false));
$("more-balances").onclick=()=>run(loadMoreBalances);
$("more-movements").onclick=()=>run(loadMoreMovements);
$("more-deliveries").onclick=()=>run(loadMoreDeliveries);
$("receipt-order").onchange=renderReceiptLines;
$("reverse-dismiss").onclick=()=>{ reversing=null; $("reverse-form").hidden=true; };
$("site-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  await api(sitesBase,"POST",{action:"site",key:crypto.randomUUID(),
    code:$("site-code").value,name:$("site-name").value});
  event.target.reset(); await load(false);
});
$("receipt-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  const lines=[...$("receipt-lines").querySelectorAll("input")].filter(input=>input.value.trim()!=="")
    .map(input=>({order_line_id:input.dataset.lineId,quantity:input.value.trim()}));
  await api(deliveriesBase,"POST",{action:"receipt",key:crypto.randomUUID(),
    purchase_order_id:$("receipt-order").value,site_id:$("receipt-site").value,
    received_on:$("receipt-date").value,lines});
  event.target.reset(); await load(false);
});
$("issue-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  await api(stockBase,"POST",{action:"issue",key:crypto.randomUUID(),
    site_id:$("issue-site").value,boq_version:Number($("issue-boq-version").value),
    boq_item_id:$("issue-boq-item").value,unit:$("issue-unit").value,
    quantity:$("issue-quantity").value,occurred_on:$("issue-date").value});
  event.target.reset(); await load(false);
});
$("transfer-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  await api(stockBase,"POST",{action:"transfer",key:crypto.randomUUID(),
    from_site_id:$("transfer-from").value,to_site_id:$("transfer-to").value,
    boq_version:Number($("transfer-boq-version").value),boq_item_id:$("transfer-boq-item").value,
    unit:$("transfer-unit").value,quantity:$("transfer-quantity").value,
    occurred_on:$("transfer-date").value});
  event.target.reset(); await load(false);
});
$("reverse-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!reversing) return;
  await api(stockBase,"POST",{action:"reverse",key:crypto.randomUUID(),
    movement_id:reversing.item.movement_id,quantity:$("reverse-quantity").value,
    reason:$("reverse-reason").value,occurred_on:$("reverse-date").value});
  reversing=null; $("reverse-form").hidden=true; await load(false);
});
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await load(false); }
void run(start);
