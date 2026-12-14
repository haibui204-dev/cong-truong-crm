"use strict";
const $=id=>document.getElementById(id);
const params=new URLSearchParams(location.search);
const project=params.get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const workspace=base ? base.replace(/\/projects\/[0-9a-f-]{36}\/materials$/, "") : null;
const portfolioBase=workspace ? workspace + "/portfolio" : null;
let accountId=params.get("account") || null, busy=false, asOf="";
const money=value=>Number(value||0).toLocaleString("vi-VN");
const quantity=value=>Number(value||0).toLocaleString("vi-VN",{minimumFractionDigits:3,maximumFractionDigits:3});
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
const LABELS={delay:"Trễ tiến độ",stock_exception:"Bất thường kho",cost_variance:"Chênh lệch chi phí"};
function alertLine(alert) {
  const li=el("li","");
  li.append(el("strong",`${LABELS[alert.kind] || alert.kind} · dự án ${alert.project_id.slice(0,8)}…`));
  if (alert.kind==="delay") {
    li.append(el("p",`Hạng mục ${alert.schedule_item_id.slice(0,8)}… trễ ${alert.value_days} ngày (${alert.reasons.join(", ")}), ngày kết thúc theo kế hoạch hiện hành: ${alert.sources[0].planned_finish_on}.`));
  } else if (alert.kind==="stock_exception") {
    li.append(el("p",`Kho ${alert.site_code} · BoQ v${alert.boq_version} · ${alert.work_item_code} · ${alert.reason}: tồn ${quantity(alert.closing_quantity)} ${alert.unit} trên khối lượng ${quantity(alert.line_quantity)} → vượt ${quantity(alert.value_quantity)} ${alert.unit}.`));
  } else {
    li.append(el("p",`Hạng mục ${alert.work_item_code} · ngân sách hiện hành ${money(alert.budget_vnd)} VND · đã ghi nhận ${money(alert.recognized_cost_vnd ?? alert.actual_vnd)} VND · cam kết ${money(alert.commitments_vnd ?? 0)} VND · chênh lệch ${money(alert.variance_vnd)} VND.`));
  }
  const rows=el("ul",""); rows.setAttribute("aria-label","Dòng nguồn");
  for (const source of alert.sources) {
    const item=source.kind==="stock_movement" ? `${source.kind} ${source.id.slice(0,8)}… ${source.signed_quantity}`
      : source.kind==="boq_line" ? `${source.kind} v${source.boq_version} ${source.work_item_code} ${source.signed_quantity}`
      : source.kind==="schedule_item" ? `${source.kind} ${source.id.slice(0,8)}… ${source.days} ngày`
      : `${source.kind} ${source.id.slice(0,8)}… ${money(source.amount_vnd)} VND`;
    rows.append(el("li",item));
  }
  li.append(rows);
  return li;
}
function render(result) {
  $("context").textContent=`Tổng quan danh mục · ${result.as_of}`;
  $("account").textContent=result.account_name || "";
  const excess=Array.isArray(result.totals.excess_by_unit)
    ? (result.totals.excess_by_unit.length
        ? result.totals.excess_by_unit.map(g=>`${quantity(g.excess_quantity)} ${g.unit}`).join(" · ")
        : "không có")
    : `${quantity(result.totals.excess_quantity)} (gộp không theo đơn vị)`;
  $("portfolio-totals").textContent =
    `${result.counts.alerts} cảnh báo (trễ ${result.counts.delay}, kho ${result.counts.stock_exception}, chi phí ${result.counts.cost_variance}) · ` +
    `tính đến ${result.as_of} · trễ ${result.totals.overdue_days} ngày so với kế hoạch hiện hành · vượt kho theo đơn vị: ${excess} · ` +
    `ngân sách hiện hành ${money(result.totals.budget_vnd)} VND · đã ghi nhận ${money(result.totals.recognized_cost_vnd ?? result.totals.actual_vnd)} VND · cam kết ${money(result.totals.commitments_vnd ?? 0)} VND · chênh lệch ${money(result.totals.variance_vnd)} VND. ` +
    `Mốc đối chiếu là kế hoạch mới nhất và ngân sách được duyệt mới nhất (nếu có), không phải bản chốt cuối kỳ.`;
  const alerts=$("portfolio-alerts"); alerts.replaceChildren();
  if (!result.alerts.length) alerts.append(el("li","Không có cảnh báo trong phạm vi được phép."));
  for (const alert of result.alerts) alerts.append(alertLine(alert));
  const projects=$("portfolio-projects"); projects.replaceChildren();
  for (const row of result.projects) {
    projects.append(el("li",`${row.project_name} · ${row.counts.alerts} cảnh báo (trễ ${row.counts.delay}, kho ${row.counts.stock_exception}, chi phí ${row.counts.cost_variance})`));
  }
}
async function loadPortfolio() {
  await run(async()=>{
    const result=await api(`${portfolioBase}${asOf ? "?as_of=" + encodeURIComponent(asOf) : ""}`);
    $("workspace").hidden=false; accountId ||= result.account_id; render(result);
  });
}
$("reload").addEventListener("click", loadPortfolio);
if (!portfolioBase) { notice("Thiếu dự án trong đường dẫn."); }
else { loadPortfolio(); }
