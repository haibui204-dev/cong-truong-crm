"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const cashflowBase=base ? base.replace(/materials$/, "cashflow") : null;
let accountId=null, busy=false;
const money=value=>Number(value||0).toLocaleString("vi-VN");
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
function el(tag,text) { const node=document.createElement(tag); if (text!==undefined) node.textContent=text; return node; }
async function api(url) {
  const options={cache:"no-store",signal:AbortSignal.timeout(9000),headers:{}};
  if (accountId) options.headers["X-CRM-Account"]=accountId;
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
function renderParty(row) {
  const li=el("li","");
  li.append(el("strong",`${row.name || row.counterparty_id.slice(0,8)} · ${row.role || "đối tác"}`));
  li.append(el("p",`Thu dự kiến ${money(row.expected_inflow_vnd ?? 0)} VND · chi dự kiến ${money(row.expected_outflow_vnd ?? 0)} VND · dòng tiền ròng ${money(row.signed_net_movement_vnd ?? row.net_position_vnd)} VND · tổng ghi nhận ${money(row.gross_recorded_volume_vnd ?? row.recorded_vnd)} VND`));
  li.append(el("p",`Đề nghị đã duyệt ${money(row.expected_claims_vnd)} · đơn mua ${money(row.expected_purchase_orders_vnd)} · đã nhận ${money(row.receipts_vnd)} · đã chi ${money(row.disbursements_vnd)}`));
  return li;
}
function renderRow(row) {
  const li=el("li","");
  const source=row.kind==="claim" ? `đề nghị ${row.source_id.slice(0,8)}… bản ${row.revision}`
    : row.kind==="purchase_order" ? `đơn mua ${row.code}`
    : row.kind==="advance" ? `tạm ứng ${row.source_id.slice(0,8)}…`
    : `chứng từ ${row.reference}`;
  li.append(el("p",`${row.business_date} · ${source} · ${money(row.amount_vnd)} VND · ${row.direction}`));
  return li;
}
function render(result) {
  const parties=$("cashflow-parties"); parties.replaceChildren();
  if (!result.counterparties.length) parties.append(el("li","Không có dòng nào trong kỳ."));
  for (const row of result.counterparties) parties.append(renderParty(row));
  const expected=$("cashflow-expected"); expected.replaceChildren();
  for (const row of result.expected_rows) expected.append(renderRow(row));
  const recorded=$("cashflow-recorded"); recorded.replaceChildren();
  for (const row of result.recorded_rows) recorded.append(renderRow(row));
  const totals=result.totals;
  $("cashflow-totals").textContent =
    `Kỳ ${result.period.from} → ${result.period.to} · thu dự kiến ${money(totals.expected_inflow_vnd ?? 0)} VND · chi dự kiến ${money(totals.expected_outflow_vnd ?? 0)} VND ` +
    `(đề nghị ${money(totals.expected_claims_vnd)} + đơn mua ${money(totals.expected_purchase_orders_vnd)}) · ` +
    `đã nhận ${money(totals.receipts_vnd)} VND · đã chi ${money(totals.disbursements_vnd)} VND · ` +
    `dòng tiền ròng ${money(totals.signed_net_movement_vnd ?? totals.net_position_vnd)} VND · ` +
    `tổng ghi nhận ${money(totals.gross_recorded_volume_vnd ?? totals.recorded_vnd)} VND`;
}
async function loadPeriod() {
  const from=$("from").value, to=$("to").value;
  if (!from || !to) { notice("Chọn ngày bắt đầu và kết thúc kỳ."); return; }
  await run(async()=>{
    render(await api(`${cashflowBase}?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`));
  });
}
document.addEventListener("DOMContentLoaded",()=>{
  $("workspace").hidden=!cashflowBase;
  if (!cashflowBase) { notice("Thiếu tham số dự án hợp lệ."); return; }
  $("reload").addEventListener("click",loadPeriod);
  $("load").addEventListener("click",loadPeriod);
  accountId=new URLSearchParams(location.search).get("account");
  api(base).then(context=>{
    $("context").textContent=context.project_name || "Dự án";
    $("account").textContent=context.account_name || "";
    $("workspace").hidden=false;
  }).catch(error=>notice(error.message || "Không tải được dự án."));
});
