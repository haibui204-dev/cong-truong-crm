"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const allowancesBase=base ? base.replace(/materials$/, "allowances") : null;
const ordersBase=base ? base.replace(/materials$/, "purchase-orders") : null;
const counterpartiesBase=base ? base.replace(/materials$/, "counterparties") : null;
const STATES={draft:"Nháp",issued:"Đã phát hành",cancelled:"Đã hủy"};
let accountId=null, busy=false, allowancesAfter=null, ordersAfter=null;
let allowances=[], orders=[], counterparties=[], revising=null, cancelling=null;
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
function allowanceRow(item) {
  const li=el("li","");
  li.append(el("strong",`${item.boq_code} — ${item.boq_name} · tối đa ${item.limit_quantity} ${item.unit} · v${item.version}`));
  li.append(el("p",`Đã thi công (cơ sở định mức) ${item.consumption.installed_quantity} ${item.unit} · còn lại ${item.remaining_quantity} ${item.unit}`));
  li.append(el("p",`Kho đã xuất ròng (cơ sở riêng, chưa cộng vào định mức) ${item.consumption.stock_issued_quantity ?? "chưa rõ"} ${item.unit}`));
  if (item.over_limit) li.append(el("p","⚠ Vượt định mức — đã gắn cờ, không tự cắt bớt."));
  else li.append(el("p","Trong định mức."));
  const history=el("ul","");
  for (const version of item.history) {
    history.append(el("li",`v${version.version}: ${version.limit_quantity} ${item.unit}`+
      (version.reason ? ` · ${version.reason}` : "")+` · ${version.actor}`));
  }
  li.append(history);
  const edit=el("button","Sửa định mức"); edit.type="button";
  edit.onclick=()=>{ revising={item}; $("revise-allowance-target").textContent=`${item.boq_code} v${item.version}`;
    $("revise-allowance-limit").value=item.limit_quantity; $("revise-allowance-reason").value="";
    $("revise-allowance-form").hidden=false; $("revise-allowance-reason").focus(); };
  li.append(edit);
  return li;
}
function orderRow(item) {
  const li=el("li","");
  li.append(el("strong",`${item.code} · ${item.supplier_name} · ${STATES[item.state] || item.state}`));
  for (const line of item.lines) {
    li.append(el("p",`${line.boq_code} — ${line.boq_name}: đặt ${line.ordered_quantity} ${line.unit} × ${line.unit_price_vnd} VND · đã nhận ${line.received_quantity} · còn lại ${line.outstanding_quantity} ${line.unit}`));
  }
  if (item.state==="draft") {
    const issue=el("button","Phát hành"); issue.type="button";
    issue.onclick=()=>run(async()=>{ await api(ordersBase,"POST",{action:"issue",key:crypto.randomUUID(),
      purchase_order_id:item.purchase_order_id,expected_version:item.version}); await load(false); });
    li.append(issue);
  }
  if (item.state==="draft" || item.state==="issued") {
    const cancel=el("button","Hủy đơn"); cancel.type="button";
    cancel.onclick=()=>{ cancelling={item}; $("cancel-order-target").textContent=item.code;
      $("cancel-order-reason").value=""; $("cancel-order-form").hidden=false; $("cancel-order-reason").focus(); };
    li.append(cancel);
  }
  if (item.issued_at) li.append(el("p",`Phát hành: ${item.issued_at}${item.issued_by_name ? " · "+item.issued_by_name : ""}`));
  if (item.cancelled_at) li.append(el("p",`Hủy: ${item.cancelled_at} · ${item.cancel_reason || ""}`));
  return li;
}
function fillSupplierSelect() {
  const select=$("order-supplier"); const previous=select.value;
  const suppliers=counterparties.filter(item=>item.role==="supplier");
  select.replaceChildren(...suppliers.map(item=>{
    const option=el("option",`${item.name} · ${item.role}`); option.value=item.counterparty_id; return option;
  }));
  if (previous) select.value=previous;
}
function renderAllowances(result,append) {
  if (append) allowances.push(...result.items); else allowances=result.items;
  if (append) for (const item of result.items) $("allowances").append(allowanceRow(item));
  else $("allowances").replaceChildren(...allowances.map(allowanceRow));
  allowancesAfter=result.after; $("more-allowances").hidden=!allowancesAfter;
}
function renderOrders(result,append) {
  if (append) orders.push(...result.items); else orders=result.items;
  if (append) for (const item of result.items) $("orders").append(orderRow(item));
  else $("orders").replaceChildren(...orders.map(orderRow));
  ordersAfter=result.after; $("more-orders").hidden=!ordersAfter;
}
async function load(more=false) {
  const al=await api(allowancesBase+(more && allowancesAfter ? `?after=${encodeURIComponent(allowancesAfter)}` : ""));
  if (typeof al.account_id!=="string" || (accountId && al.account_id!==accountId)) {
    throw Object.assign(new Error("Phiên đăng nhập đã thay đổi. Hãy chọn lại dự án."),{status:403});
  }
  accountId=al.account_id; $("context").textContent=al.project_name; $("account").textContent=al.account_name;
  $("workspace").hidden=false;
  renderAllowances(al,more);
  if (!more) {
    const or=await api(ordersBase);
    if (or.account_id!==accountId) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi."),{status:403});
    renderOrders(or,false);
    const cp=await api(counterpartiesBase+"?limit=100");
    if (cp.account_id!==accountId) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi."),{status:403});
    counterparties=cp.items; fillSupplierSelect();
  }
}
async function loadMoreAllowances() {
  const al=await api(allowancesBase+(allowancesAfter ? `?after=${encodeURIComponent(allowancesAfter)}` : ""));
  renderAllowances(al,true);
}
async function loadMoreOrders() {
  const or=await api(ordersBase+(ordersAfter ? `?after=${encodeURIComponent(ordersAfter)}` : ""));
  renderOrders(or,true);
}
$("reload").onclick=()=>run(()=>load(false));
$("more-allowances").onclick=()=>run(loadMoreAllowances);
$("more-orders").onclick=()=>run(loadMoreOrders);
$("revise-allowance-cancel").onclick=()=>{ revising=null; $("revise-allowance-form").hidden=true; };
$("cancel-order-dismiss").onclick=()=>{ cancelling=null; $("cancel-order-form").hidden=true; };
$("allowance-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  await api(allowancesBase,"POST",{action:"allowance",key:crypto.randomUUID(),
    boq_version:Number($("allowance-boq-version").value),boq_item_id:$("allowance-boq-item").value,
    unit:$("allowance-unit").value,limit_quantity:$("allowance-limit").value});
  event.target.reset(); await load(false);
});
$("revise-allowance-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!revising) return;
  await api(allowancesBase,"POST",{action:"revise_allowance",key:crypto.randomUUID(),
    allowance_id:revising.item.allowance_id,expected_version:revising.item.version,
    limit_quantity:$("revise-allowance-limit").value,reason:$("revise-allowance-reason").value});
  revising=null; $("revise-allowance-form").hidden=true; await load(false);
});
$("order-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  await api(ordersBase,"POST",{action:"purchase_order",key:crypto.randomUUID(),
    supplier_id:$("order-supplier").value,code:$("order-code").value,
    lines:[{boq_version:Number($("order-boq-version").value),boq_item_id:$("order-boq-item").value,
      unit:$("order-unit").value,ordered_quantity:$("order-quantity").value,
      unit_price_vnd:$("order-price").value}]});
  event.target.reset(); fillSupplierSelect(); await load(false);
});
$("cancel-order-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!cancelling) return;
  await api(ordersBase,"POST",{action:"cancel",key:crypto.randomUUID(),
    purchase_order_id:cancelling.item.purchase_order_id,expected_version:cancelling.item.version,
    reason:$("cancel-order-reason").value});
  cancelling=null; $("cancel-order-form").hidden=true; await load(false);
});
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await load(false); }
void run(start);
