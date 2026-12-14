"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const cashflowBase=base ? base.replace(/materials$/, "cashflow") : null;
let accountId=null, busy=false;

const vietnamDate=value=>/^\d{4}-\d{2}-\d{2}$/.test(value||"") ? value.slice(8)+"/"+value.slice(5,7)+"/"+value.slice(0,4) : value;
const vietnamTime=value=>new Intl.DateTimeFormat("vi-VN",{timeZone:"Asia/Ho_Chi_Minh",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit",hourCycle:"h23"}).format(new Date(value));
function hasVerificationMetadata(result) {
  return ["original","restatement"].includes(result.payment_view) && /^\d{4}-\d{2}-\d{2}$/.test(result.verified_through||"") && Number.isFinite(Date.parse(result.verification_cutoff));
}
function verificationLabel(result) {
  if (!hasVerificationMetadata(result)) return "Chưa xác định mốc xác minh khoản chi";
  const view=result.payment_view==="restatement" ? "Bản điều chỉnh" : "Bản gốc";
  return `Xác minh khoản chi · ${view} · đến hết ${vietnamDate(result.verified_through)} · trước ${vietnamTime(result.verification_cutoff)} (giờ Việt Nam)`;
}
const filterIds=["from","to","verified-through"];
let filterRevision=0;
const filterSignature=()=>filterIds.map(id=>$(id).value).join("|");
function hideResults() {
  $("period-results").hidden=true;
}
function changedFilters() { filterRevision++; hideResults(); }
function validateResult(result,filters) {
  const expectedView=filters.verified ? "restatement" : "original";
  const verifiedThrough=filters.verified || filters.to;
  const period=result.period;
  const hasMetadata=hasVerificationMetadata(result);
  const cutoff=Date.parse(`${verifiedThrough}T00:00:00+07:00`)+86400000;
  if (period?.from!==filters.from || period?.to!==filters.to ||
      (filters.verified && !hasMetadata) ||
      (result.payment_view && result.payment_view!==expectedView) ||
      (hasMetadata && (result.verified_through!==verifiedThrough || Date.parse(result.verification_cutoff)!==cutoff))) {
    throw new Error("Dữ liệu không khớp kỳ hoặc mốc xác minh đã chọn. Vui lòng tải lại.");
  }
}
function periodQuery() {
  const from=$("from").value, to=$("to").value, verified=$("verified-through").value;
  if (!from || !to) { notice("Chọn ngày bắt đầu và kết thúc kỳ."); return null; }
  if (from>to) { notice("Ngày bắt đầu phải trước hoặc bằng ngày kết thúc kỳ."); return null; }
  if (verified && verified<=to) { notice("Mốc xác minh khoản chi phải sau ngày kết thúc kỳ. Để trống để dùng mốc cuối kỳ."); return null; }
  return `?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}` + (verified ? `&verified_through=${encodeURIComponent(verified)}` : "");
}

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
  li.append(el("p",`${vietnamDate(row.business_date)} · ${source} · ${money(row.amount_vnd)} VND · ${row.direction}`));
  if (row.kind==="payment_evidence" && row.verified_at) li.append(el("p",`Xác minh ${vietnamTime(row.verified_at)} (giờ Việt Nam)`));
  return li;
}
function render(result) {
  $("payment-view").textContent=verificationLabel(result);
  const parties=$("cashflow-parties"); parties.replaceChildren();
  if (!result.counterparties.length) parties.append(el("li","Không có dòng nào trong kỳ."));
  for (const row of result.counterparties) parties.append(renderParty(row));
  const expected=$("cashflow-expected"); expected.replaceChildren();
  for (const row of result.expected_rows) expected.append(renderRow(row));
  const recorded=$("cashflow-recorded"); recorded.replaceChildren();
  for (const row of result.recorded_rows) recorded.append(renderRow(row));
  const totals=result.totals;
  $("cashflow-totals").textContent =
    `Kỳ ${vietnamDate(result.period.from)} → ${vietnamDate(result.period.to)} · thu dự kiến ${money(totals.expected_inflow_vnd ?? 0)} VND · chi dự kiến ${money(totals.expected_outflow_vnd ?? 0)} VND ` +
    `(đề nghị ${money(totals.expected_claims_vnd)} + đơn mua ${money(totals.expected_purchase_orders_vnd)}) · ` +
    `đã nhận ${money(totals.receipts_vnd)} VND · đã chi ${money(totals.disbursements_vnd)} VND · ` +
    `dòng tiền ròng ${money(totals.signed_net_movement_vnd ?? totals.net_position_vnd)} VND · ` +
    `tổng ghi nhận ${money(totals.gross_recorded_volume_vnd ?? totals.recorded_vnd)} VND`;
}
async function loadPeriod() {
  if (busy) return;
  hideResults();
  const query=periodQuery();
  if (!query) return;
  const filters={from:$("from").value,to:$("to").value,verified:$("verified-through").value};
  const signature=filterSignature(), revision=filterRevision;
  const current=()=>signature===filterSignature() && revision===filterRevision;
  await run(async()=>{
    let result;
    try { result=await api(cashflowBase + query); }
    catch (error) { if (current()) throw error; return; }
    if (!current()) return;
    validateResult(result,filters);
    $("workspace").hidden=false; accountId ||= result.account_id; render(result);
    $("period-results").hidden=false;
  });
}
document.addEventListener("DOMContentLoaded",()=>{
  $("workspace").hidden=!cashflowBase;
  if (!cashflowBase) { notice("Thiếu tham số dự án hợp lệ."); return; }
  hideResults();
  for (const id of filterIds) $(id).addEventListener("input",changedFilters);
  $("reload").addEventListener("click",loadPeriod);
  $("load").addEventListener("click",loadPeriod);
  accountId=new URLSearchParams(location.search).get("account");
  api(base).then(context=>{
    $("context").textContent=context.project_name || "Dự án";
    $("account").textContent=context.account_name || "";
    $("workspace").hidden=false;
  }).catch(error=>notice(error.message || "Không tải được dự án."));
});
