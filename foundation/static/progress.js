"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project) ? project.replace(/materials$/, "progress") : null;
const REASONS={"no_diary_activity":"Không có nhật ký được duyệt","insufficient_quantity":"Thiếu khối lượng",
  "milestone_overdue":"Mốc đã quá hạn","unverified_completion":"Chưa có bằng chứng hoàn thành"};
let busy=false, after=null, accountId=null, page=null;
function notice(message="") { $("notice").textContent=message; $("notice").hidden=!message; }
async function api(url) {
  const options={cache:"no-store",signal:AbortSignal.timeout(9000),headers:{}};
  if (accountId) options.headers["X-CRM-Account"]=accountId;
  const response=await fetch(url,options); let result={};
  try { result=await response.json(); } catch (_) { /* A malformed response is not progress. */ }
  if (!response.ok) throw Object.assign(new Error(result.message || "Không tải được dữ liệu."),{status:response.status});
  return result;
}
function el(tag,text) { const node=document.createElement(tag); node.textContent=text; return node; }
function quantityText(item) {
  const q=item.quantity;
  if (q.state==="no_data") return `${item.boq_code || "BoQ"}: Chưa có dữ liệu khối lượng đã duyệt (không phải 0%, không phải 100%)`;
  if (q.state==="reported") return `${item.boq_code || "BoQ"}: ${q.installed_quantity} / ${q.line_quantity} ${q.unit || ""} · ${q.progress_percent}% khối lượng BoQ line`;
  if (q.state==="unmeasured") return "Dòng BoQ không có khối lượng đo";
  return "Chưa liên kết dòng BoQ";
}
function row(item) {
  const article=el("article",""); article.className="progress-item"; article.setAttribute("role","listitem");
  article.append(el("strong",item.title+(item.kind==="milestone" ? " · Mốc" : " · Công việc")));
  article.append(el("p",`Kế hoạch: ${item.planned_start_on} → ${item.planned_finish_on}`));
  article.append(el("p",quantityText(item)));
  const activity=item.activity;
  article.append(el("p",activity.approved_days
    ? `Nhật ký đã duyệt: ${activity.approved_days} ngày · ${activity.first_on} → ${activity.last_on}`
    : "Chưa có nhật ký được duyệt"));
  if (item.delay.delayed) article.append(el("p",
    `Chậm ${item.delay.days_overdue} ngày: ${item.delay.reasons.map(code=>REASONS[code] || code).join(", ")}`));
  return article;
}
function render(data) {
  page=data; $("context").textContent=data.project_name; $("account").textContent=data.account_name;
  $("summary").textContent=`Kế hoạch phiên bản ${data.schedule_revision ?? "—"} · BoQ ${data.boq_version ?? "—"} · Tính đến hết ngày ${data.as_of}`;
  $("empty").hidden=Boolean(data.items.length);
  $("empty").textContent=data.schedule_revision
    ? "Trang này chưa có hạng mục; dùng Tải thêm để xem tiếp."
    : "Chưa có kế hoạch tiến độ. Quản lý có thể lập kế hoạch gốc.";
  $("delay-list").replaceChildren(...data.delays.map(item=>el("li",
    `${item.title} · chậm ${item.delay.days_overdue} ngày · ${item.delay.reasons.map(code=>REASONS[code] || code).join(", ")}`)));
  $("no-delay").hidden=Boolean(data.delays.length);
  after=data.after; $("more").hidden=!after;
  $("workspace").hidden=false; $("retry-project").hidden=true;
}
async function load(more=false) {
  const result=await api(base+(more && after ? `?after=${encodeURIComponent(after)}` : ""));
  if (typeof result.account_id!=="string" || (accountId && result.account_id!==accountId)) {
    throw Object.assign(new Error("Phiên đăng nhập đã thay đổi. Hãy chọn lại dự án."),{status:403});
  }
  accountId=result.account_id;
  if (!more) {
    // First load and reload replace the whole list: the response's own page must
    // be rendered, not only its continuation appended later.
    $("items").replaceChildren(...result.items.map(item=>row(item)));
    render(result);
    return;
  }
  page.items.push(...result.items); page.delays.push(...result.delays);
  for (const item of result.items) $("items").append(row(item));
  render({...page, after:result.after});
}
async function run(fn) {
  if (busy) return; busy=true; $("reload").disabled=true; notice();
  try { await fn(); } catch (error) {
    if ([401,403,404].includes(error.status)) {
      $("workspace").hidden=true; $("items").replaceChildren(); $("delay-list").replaceChildren();
      $("retry-project").hidden=false;
    }
    notice(error.message || "Không kết nối được. Vui lòng thử lại.");
  } finally { busy=false; $("reload").disabled=false; }
}
$("reload").onclick=()=>run(()=>load(false));
$("more").onclick=()=>run(()=>load(true));
$("retry-project").onclick=()=>run(()=>load(false));
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await load(false); }
void run(start);
