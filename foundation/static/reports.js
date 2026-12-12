"use strict";
const $=id=>document.getElementById(id);
const params=new URLSearchParams(location.search);
const project=params.get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const reportsBase=base ? base.replace(/materials$/, "reports") : null;
let accountId=params.get("account") || null, busy=false;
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
function quantityRows(rows) {
  return rows.map(row => el("li",`BoQ v${row.boq_version} · ${row.work_item_id.slice(0,8)}… · ${row.unit} · ${quantity(row.quantity)} (${row.source_count} dòng nguồn)` +
    (row.party_type ? ` · ${row.party_type} ${(row.party_id||"").slice(0,8)}… · hợp đồng ${row.agreement_id ? row.agreement_id.slice(0,8)+"…" : ""} v${row.contract_version ?? ""}` : "")));
}
function amountRows(rows,label) {
  return rows.map(row => el("li",`${row.paid_on ? row.paid_on + " · " : ""}${label} ${row.key.slice(0,8)}… · ${money(row.amount_vnd)} VND` +
    (row.party_type ? ` · ${row.party_type} ${(row.party_id||"").slice(0,8)}…` : "") +
    (row.outstanding_vnd!==undefined ? ` · còn nợ ${money(row.outstanding_vnd)} VND` : "") +
    (row.unallocated_vnd!==undefined ? ` · chưa phân bổ ${money(row.unallocated_vnd)} VND` : "")));
}
function quantityGroups(section) {
  const groups=section.totals?.by_boq_version_unit || section.by_boq_version_unit;
  if (Array.isArray(groups)) return groups.length
    ? groups.map(g=>`BoQ v${g.boq_version} ${quantity(g.quantity)} ${g.unit}`).join(" · ")
    : "không có";
  return section.totals?.quantity!==undefined ? `${quantity(section.totals.quantity)} (gộp không theo đơn vị)` : "không có";
}
function fill(id,rows,empty) {
  const list=$(id); list.replaceChildren();
  if (!rows.length) { list.append(el("li",empty)); return; }
  for (const row of rows) list.append(row);
}
function render(result) {
  const sections=result.sections;
  $("context").textContent=`Báo cáo ${result.date_from} → ${result.date_to}`;
  $("account").textContent=result.account_name || "";
  $("reports-totals").textContent =
    `Khối lượng theo đơn vị: ${quantityGroups(sections.quantities)} · ` +
    `nghiệm thu theo đơn vị: ${quantityGroups(sections.acceptance)} · ` +
    `đã ghi nhận ${money(sections.claims.totals.recognized_vnd ?? sections.claims.totals.amount_vnd)} VND ` +
    `(còn nợ ${money(sections.claims.totals.outstanding_vnd ?? sections.claims.totals.recognized_vnd ?? sections.claims.totals.amount_vnd)} VND) · ` +
    `đã xác minh chi ${money(sections.payments.totals.verified_vnd ?? sections.payments.totals.amount_vnd)} VND.` +
    (result.effective_at ? ` Hiệu lực đến ${result.effective_at}.` : "");
  fill("reports-quantities", quantityRows(sections.quantities.items), "Không có khối lượng trong kỳ.");
  fill("reports-acceptance", quantityRows(sections.acceptance.items), "Không có nghiệm thu trong kỳ.");
  fill("reports-claims", amountRows(sections.claims.items,"đề nghị"), "Không có đề nghị thanh toán trong kỳ.");
  fill("reports-payments", amountRows(sections.payments.items,"chứng từ"), "Không có chứng từ chi trong kỳ.");
}
async function loadPeriod() {
  const from=$("from").value, to=$("to").value;
  if (!from || !to) { notice("Chọn ngày bắt đầu và kết thúc kỳ."); return; }
  await run(async()=>{
    const query=`?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`;
    const result=await api(reportsBase + query);
    $("workspace").hidden=false; accountId ||= result.account_id; render(result);
    $("csv").href=reportsBase + query + "&format=csv"; $("csv").hidden=false;
  });
}
function defaultPeriod(now=new Date()) {
  const parts=new Intl.DateTimeFormat("en-GB",{
    timeZone:"Asia/Ho_Chi_Minh",calendar:"gregory",numberingSystem:"latn",
    year:"numeric",month:"2-digit",day:"2-digit"
  }).formatToParts(now);
  const {year,month,day}=Object.fromEntries(parts.map(part=>[part.type,part.value]));
  const currentMonth=year+"-"+month;
  return {from:currentMonth+"-01",to:currentMonth+"-"+day};
}
$("load").addEventListener("click", loadPeriod);
$("reload").addEventListener("click", loadPeriod);
if (!reportsBase) { notice("Thiếu dự án trong đường dẫn."); }
else {
  const period=defaultPeriod();
  $("from").value=period.from; $("to").value=period.to;
  loadPeriod();
}
