"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const allowancesBase=base ? base.replace(/materials$/, "allowances") : null;
const ordersBase=base ? base.replace(/materials$/, "purchase-orders") : null;
const counterpartiesBase=base ? base.replace(/materials$/, "counterparties") : null;
const STATES={draft:"Nháp",issued:"Đã phát hành",cancelled:"Đã hủy"};
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const REJECTED_WRITE=[400,401,403,404,405,409,422];
const PENDING_WRITE_NOTICE="Chưa xác nhận lệnh đã được ghi. Kiểm tra kết quả ghi hoặc gửi lại lệnh gốc trong thẻ này. Không tải lại trang hoặc tạo lệnh mới.";
function pendingWriteNotice() { return receiptOnly ? "Chưa xác nhận lệnh. Chỉ kiểm tra biên nhận; không gửi lại hoặc tạo lệnh mới." : PENDING_WRITE_NOTICE; }
let accountId=null, busy=false, allowancesAfter=null, ordersAfter=null;
let allowances=[], orders=[], counterparties=[], revising=null, cancelling=null;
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
function allowanceRow(item) {
  const li=el("li","");
  li.append(el("strong",`${item.boq_code} — ${item.boq_name} · tối đa ${item.limit_quantity} ${item.unit} · v${item.version}`));
  li.append(el("p",`Đã thi công (cơ sở định mức) ${item.consumption.installed_quantity} ${item.unit} · còn lại ${item.remaining_quantity} ${item.unit}`));
  li.append(el("p",`Kho đã xuất ròng (cơ sở riêng, chưa cộng vào định mức) ${item.consumption.stock_issued_quantity ?? "chưa rõ"} ${item.unit}`));
  if (item.status==="pending_approval") li.append(el("p","Chưa có định mức hiệu lực — đang chờ phê duyệt."));
  else if (item.over_limit) li.append(el("p","⚠ Vượt định mức — đã gắn cờ, không tự cắt bớt."));
  else li.append(el("p","Trong định mức."));
  const hasPending=item.pending_version!==null && item.pending_version!==undefined;
  if (hasPending) li.append(el("p",`Chờ phê duyệt (chưa hiệu lực): v${item.pending_version} · tối đa ${item.pending_limit_quantity ?? item.limit_quantity} ${item.unit}`));
  const history=el("ul","");
  for (const version of item.history) {
    history.append(el("li",`v${version.version}: ${version.limit_quantity} ${item.unit}`+
      (version.reason ? ` · ${version.reason}` : "")+` · ${version.actor}`+
      (version.status==="pending" ? " · chờ duyệt" : version.status ? " · đã duyệt" : "")));
  }
  li.append(history);
  if (hasPending) {
    const approve=el("button","Phê duyệt định mức"); approve.type="button";
    approve.onclick=()=>run(()=>supplyCommand({action:"approve_allowance",
      allowance_id:item.allowance_id,version:item.pending_version}));
    li.append(approve);
  } else {
    const edit=el("button","Sửa định mức"); edit.type="button";
    edit.onclick=()=>{ if (pendingWrites.has(`revise_allowance:${item.allowance_id}`)) { notice(pendingWriteNotice()); return; }
      revising={item}; $("revise-allowance-target").textContent=`${item.boq_code} v${item.version}`;
      $("revise-allowance-limit").value=item.limit_quantity; $("revise-allowance-reason").value="";
      $("revise-allowance-form").hidden=false; $("revise-allowance-reason").focus(); };
    li.append(edit);
  }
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
    issue.onclick=()=>run(()=>supplyCommand({action:"issue",
      purchase_order_id:item.purchase_order_id,expected_version:item.version}));
    li.append(issue);
  }
  if (item.state==="draft" || item.state==="issued") {
    const cancel=el("button","Hủy đơn"); cancel.type="button";
    cancel.onclick=()=>{ if (pendingWrites.has(`cancel:${item.purchase_order_id}`)) { notice(pendingWriteNotice()); return; }
      cancelling={item}; $("cancel-order-target").textContent=item.code;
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
    $("list-stale").hidden=true;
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
    case "allowance":
      return validId(result.allowance_id) && result.version===1 && result.boq_version===payload.boq_version
        && sameId(result.boq_item_id,payload.boq_item_id) && result.unit===payload.unit
        && quantityText(result.limit_quantity)===quantityText(payload.limit_quantity);
    case "revise_allowance":
      return sameId(result.allowance_id,payload.allowance_id)
        && result.version===payload.expected_version+1 && result.supersedes_version===payload.expected_version
        && Number.isInteger(result.boq_version) && typeof result.unit==="string"
        && quantityText(result.limit_quantity)===quantityText(payload.limit_quantity)
        && result.reason===payload.reason;
    case "approve_allowance":
      return sameId(result.allowance_id,payload.allowance_id)
        && result.version===payload.version && result.status==="approved";
    case "purchase_order":
      return validId(result.purchase_order_id) && sameId(result.supplier_id,payload.supplier_id)
        && result.code===payload.code && result.state==="draft" && result.version===1
        && Array.isArray(result.lines) && result.lines.length===payload.lines.length
        && result.lines.every((line,index)=>validId(line.line_id)
          && line.boq_version===payload.lines[index].boq_version
          && sameId(line.boq_item_id,payload.lines[index].boq_item_id) && line.unit===payload.lines[index].unit
          && quantityText(line.ordered_quantity)===quantityText(payload.lines[index].ordered_quantity)
          && Number.isInteger(Number(line.unit_price_vnd))
          && Number(line.unit_price_vnd)===Number(payload.lines[index].unit_price_vnd));
    case "issue":
      return sameId(result.purchase_order_id,payload.purchase_order_id)
        && result.state==="issued" && result.version===payload.expected_version+1;
    case "cancel":
      return sameId(result.purchase_order_id,payload.purchase_order_id)
        && result.state==="cancelled" && result.version===payload.expected_version+1
        && result.reason===payload.reason;
  }
  return false;
}
// One reusable pending-write helper for every supply form: the payload and
// key are minted once and kept until a matching receipt is confirmed.
const WRITES={
  allowance:{url:allowancesBase,form:"allowance-form",success:"Đã đề xuất định mức (chờ phê duyệt).",
    build:()=>({action:"allowance",boq_version:Number($("allowance-boq-version").value),
      boq_item_id:$("allowance-boq-item").value,unit:$("allowance-unit").value,
      limit_quantity:$("allowance-limit").value})},
  revise_allowance:{url:allowancesBase,form:"revise-allowance-form",success:"Đã đề xuất phiên bản định mức mới (chờ phê duyệt).",
    build:()=>{ if (!revising) throw new Error("Hãy chọn định mức cần sửa.");
      return {action:"revise_allowance",allowance_id:revising.item.allowance_id,
        expected_version:revising.item.version,limit_quantity:$("revise-allowance-limit").value,
        reason:commandText($("revise-allowance-reason").value)}; }},
  purchase_order:{url:ordersBase,form:"order-form",success:"Đã lưu đơn nháp.",
    build:()=>({action:"purchase_order",supplier_id:$("order-supplier").value,code:$("order-code").value,
      lines:[{boq_version:Number($("order-boq-version").value),boq_item_id:$("order-boq-item").value,
        unit:$("order-unit").value,ordered_quantity:$("order-quantity").value,
        unit_price_vnd:$("order-price").value}]})},
  cancel:{url:ordersBase,form:"cancel-order-form",success:"Đã hủy đơn mua.",
    build:()=>{ if (!cancelling) throw new Error("Hãy chọn đơn cần hủy.");
      return {action:"cancel",purchase_order_id:cancelling.item.purchase_order_id,
        expected_version:cancelling.item.version,reason:commandText($("cancel-order-reason").value)}; }}
};
function slotFor(payload) {
  if (payload.action==="issue" || payload.action==="cancel") return `${payload.action}:${payload.purchase_order_id}`;
  if (payload.action==="revise_allowance") return `revise_allowance:${payload.allowance_id}`;
  if (payload.action==="approve_allowance") return `approve_allowance:${payload.allowance_id}:${payload.version}`;
  return payload.action;
}
const ACTION_SUCCESS={issue:"Đã phát hành đơn mua.",approve_allowance:"Đã phê duyệt định mức."};
function finishWrite(slot,command) {
  pendingWrites.delete(slot); syncPendingControls();
  const spec=WRITES[command.spec];
  // Only clear a form when it still holds the confirmed payload; edits made
  // while the outcome was unknown belong to the user, not the receipt.
  // The issue button has no form to rebuild or clear.
  let unchanged=false;
  if (spec) {
    try { unchanged=JSON.stringify(spec.build())===command.fingerprint; } catch (_) {}
    if (unchanged && (command.spec==="allowance" || command.spec==="purchase_order")) {
      $(spec.form).reset();
      if (command.spec==="purchase_order") fillSupplierSelect();
    }
  }
  if (command.spec==="revise_allowance" && revising && revising.item.allowance_id===command.payload.allowance_id) {
    revising=null; $("revise-allowance-form").hidden=true;
  }
  if (command.spec==="cancel" && cancelling && cancelling.item.purchase_order_id===command.payload.purchase_order_id) {
    cancelling=null; $("cancel-order-form").hidden=true;
  }
  return spec ? spec.success : (ACTION_SUCCESS[command.spec] || "Đã ghi.");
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
async function sendWrite(slot,command,retrying) {
  try {
    // Use the original command, not form fields that may have changed since.
    const result=await api(command.url,"POST",{...command.payload,key:command.key});
    if (!matchesWrite(result,command.payload)) throw new Error("Phản hồi ghi không hợp lệ.");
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
  const message=finishWrite(slot,command);
  await refreshAfterWrite(message+(pendingWrites.size ? " "+pendingWriteNotice() : ""));
}
async function supplyCommand(payload) {
  if (receiptOnly) { notice("Chỉ kiểm tra biên nhận; chưa tạo hoặc gửi lại lệnh."); return; }
  const slot=slotFor(payload);
  const fingerprint=JSON.stringify(payload);
  const prior=pendingWrites.get(slot);
  if (prior && prior.fingerprint!==fingerprint) {
    notice(pendingWriteNotice());
    return;
  }
  const url=payload.action==="allowance" || payload.action==="revise_allowance" || payload.action==="approve_allowance" ? allowancesBase : ordersBase;
  const command=prior || {key:crypto.randomUUID(),fingerprint,payload,url,spec:payload.action};
  pendingWrites.set(slot,command); syncPendingControls();
  await sendWrite(slot,command,Boolean(prior));
}
async function saveWrite(slot) {
  await supplyCommand(WRITES[slot].build());
}
async function retryWrites() {
  await run(async()=>{
    if (receiptOnly || $("workspace").hidden) return;
    for (const [slot,command] of [...pendingWrites]) {
      if (receiptOnly || $("workspace").hidden) break;
      await sendWrite(slot,command,true);
    }
  });
}
async function checkWrites() {
  await run(async()=>{
    if (!accountId) return;
    const confirmed=[];
    for (const [slot,command] of [...pendingWrites]) {
      try {
        // Scoped by workspace, project, account, and the original key. A
        // missing receipt can race an in-flight POST, so only a matching
        // positive result resolves the pending write.
        const result=await api(`${command.url}/commands/${encodeURIComponent(command.key)}`);
        if (matchesWrite(result,command.payload)) confirmed.push(finishWrite(slot,command));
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
$("more-allowances").onclick=()=>run(loadMoreAllowances);
$("more-orders").onclick=()=>run(loadMoreOrders);
$("revise-allowance-cancel").onclick=()=>{
  if (revising && pendingWrites.has(`revise_allowance:${revising.item.allowance_id}`)) { notice(pendingWriteNotice()); return; }
  revising=null; $("revise-allowance-form").hidden=true;
};
$("cancel-order-dismiss").onclick=()=>{
  if (cancelling && pendingWrites.has(`cancel:${cancelling.item.purchase_order_id}`)) { notice(pendingWriteNotice()); return; }
  cancelling=null; $("cancel-order-form").hidden=true;
};
$("allowance-form").onsubmit=event=>run(async()=>{ event.preventDefault(); await saveWrite("allowance"); });
$("revise-allowance-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!revising) return;
  await saveWrite("revise_allowance");
});
$("order-form").onsubmit=event=>run(async()=>{ event.preventDefault(); await saveWrite("purchase_order"); });
$("cancel-order-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!cancelling) return;
  await saveWrite("cancel");
});
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await load(false); }
void run(start);
