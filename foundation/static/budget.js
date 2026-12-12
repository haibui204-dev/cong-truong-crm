"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const budgetBase=base ? base.replace(/materials$/, "budget") : null;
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
function renderLine(row) {
  const li=el("li","");
  li.append(el("strong",`${row.work_item_code || row.work_item_id.slice(0,8)} · ${row.work_item_name || "Hạng mục"} · ${row.unit || ""}`));
  li.append(el("p",`Ngân sách ${money(row.budget_vnd)} VND · thực tế ${money(row.actual_vnd)} VND · chênh lệch ${money(row.variance_vnd)} VND`));
  li.append(el("p",`Công nợ đã ghi nhận ${money(row.recognized_payables_vnd)} VND · đơn mua đã phát hành ${money(row.committed_purchase_orders_vnd)} VND`));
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
  const list=$("budget-list"); list.replaceChildren();
  if (!result.lines.length) list.append(el("li","Chưa có dòng ngân sách nào."));
  for (const row of result.lines) list.append(renderLine(row));
  const totals=result.totals;
  $("budget-totals").textContent =
    `Ngân sách ${money(totals.budget_vnd)} VND · thực tế ${money(totals.actual_vnd)} VND ` +
    `(công nợ ${money(totals.recognized_payables_vnd)} + đơn mua ${money(totals.committed_purchase_orders_vnd)}) ` +
    `· chênh lệch ${money(totals.variance_vnd)} VND`;
}
async function loadAll() {
  await run(async()=>{ render(await api(budgetBase)); });
}
async function create() {
  const item=$("create-item").value.trim();
  const version=Number($("create-version").value);
  const amount=Number($("create-amount").value);
  if (!UUID.test(item) || !Number.isSafeInteger(version) || version<1 ||
      !Number.isSafeInteger(amount) || amount<0) {
    notice("Kiểm tra lại hạng mục, bản BoQ và số tiền."); return;
  }
  await run(async()=>{
    await api(budgetBase,"POST",{action:"budget",key:crypto.randomUUID(),
      boq_version:version,work_item_id:item,amount_vnd:amount});
    await loadAll();
  });
}
async function revise() {
  const line=$("revise-line").value.trim();
  const expected=Number($("revise-version").value);
  const amount=Number($("revise-amount").value);
  const reason=$("revise-reason").value.trim();
  if (!UUID.test(line) || !Number.isSafeInteger(expected) || expected<1 ||
      !Number.isSafeInteger(amount) || amount<0 || !reason) {
    notice("Kiểm tra lại dòng ngân sách, bản hiện tại, số tiền và lý do."); return;
  }
  await run(async()=>{
    await api(budgetBase,"POST",{action:"revise",key:crypto.randomUUID(),
      budget_line_id:line,expected_version:expected,amount_vnd:amount,reason});
    await loadAll();
  });
}
document.addEventListener("DOMContentLoaded",()=>{
  $("workspace").hidden=!budgetBase;
  if (!budgetBase) { notice("Thiếu tham số dự án hợp lệ."); return; }
  $("reload").addEventListener("click",loadAll);
  $("create").addEventListener("click",create);
  $("revise").addEventListener("click",revise);
  accountId=new URLSearchParams(location.search).get("account");
  loadAll();
  api(base).then(context=>{
    $("context").textContent=context.project_name || "Dự án";
    $("account").textContent=context.account_name || "";
    $("workspace").hidden=false;
  }).catch(error=>notice(error.message || "Không tải được dự án."));
});
