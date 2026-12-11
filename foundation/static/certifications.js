"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project : null;
const certBase=base ? base.replace(/materials$/, "certifications") : null;
const UUID=/^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
let accountId=null, busy=false, current=null;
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
function basisCard(row) {
  const li=el("li","");
  const state=row.held ? "ĐANG GIỮ (chờ QS ánh xạ lại)" : "đang mở";
  li.append(el("strong",`${row.party_type==="owner"?"Chủ đầu tư":"Nhà thầu phụ"} · ${row.party_name} · ${row.uom} · ${state}`));
  li.append(el("p",`Nguồn đã phát hành: ${row.released_quantity} · Phân bổ hiệu lực: ${row.active_allocated} · Đã nghiệm thu: ${row.accepted_certified}`));
  li.append(el("p",`Chưa phân bổ: ${row.unallocated===null?"— (đang giữ)":row.unallocated} · Hạn mức còn dùng được: ${row.headroom}`));
  li.append(el("p",`Chênh lệch phân bổ hiệu lực − nghiệm thu: ${row.allocation_vs_certified===null?"— (đang giữ)":row.allocation_vs_certified} · Chênh lệch hiện trường − nghiệm thu: ${row.physical_vs_certified}`));
  if (row.held && row.hold_reason) li.append(el("p",`Lý do giữ: ${row.hold_reason} (bản nguồn ${row.held_source_version})`));
  if (row.held && row.stale_links) li.append(el("p",`Còn ${row.stale_links} phân bổ chưa ánh xạ lại bản nguồn hiện hành; số lượng của các phân bổ đó không còn là hạn mức hiệu lực.`));
  for (const allocation of row.allocations || []) {
    const allocState=allocation.state!=="active" ? "đã thay thế"
      : (allocation.stale ? "chờ QS ánh xạ lại" : "hiệu lực");
    li.append(el("p",`Phân bổ ${allocation.id.slice(0,8)}… bản ${allocation.version}: ${allocation.quantity} ${allocation.uom} · ${allocState} · đã nghiệm thu ${allocation.certified_quantity} · còn lại ${allocation.remaining_quantity} · hợp đồng bản ${allocation.contract_version}`));
  }
  for (const certificate of row.certificates || []) {
    li.append(el("p",`Chứng nhận ${certificate.id.slice(0,8)}…: ${certificate.quantity} ${certificate.uom} · ${certificate.decision} · phân bổ bản ${certificate.allocation_version} · đo bản ${certificate.measurement_version}`));
  }
  for (const debit of row.debit_assignments || []) {
    const where=debit.allocation_id ? `phân bổ ${debit.allocation_id.slice(0,8)}…` : "giữ chờ QS gán bản kế nhiệm";
    li.append(el("p",`Nợ nghiệm thu ${debit.debit_id.slice(0,8)}…: ${debit.quantity} · ${where}`));
  }
  for (const exception of row.exceptions || []) {
    li.append(el("p",`Ngoại lệ ${exception.state==="open"?"hiện tại":"đã xử lý"}: vượt ${exception.excess} (đã nghiệm thu ${exception.accepted_quantity} / phân bổ ${exception.eligible_quantity}) — QS cần xử lý, không tự điều chỉnh tiền.`));
  }
  return li;
}
function render(result) {
  current=result;
  $("summary").textContent=`Bản đo ${result.measurement_id} · bản phát hành ${result.released_version} · ${result.released_quantity} ${result.uom}`;
  const list=$("basis"); list.replaceChildren();
  for (const link of result.succession || []) {
    const state=link.committed_at ? "đã chuyển giao" : "chờ phát hành bản kế nhiệm";
    list.append(el("p",`Thay thế M1 ${link.predecessor_measurement_id.slice(0,8)}… → M2 ${link.successor_measurement_id.slice(0,8)}… · ${state}`));
  }
  if (!result.basis.length) list.append(el("li","Chưa có phân bổ nào cho bản đo này."));
  for (const row of result.basis) list.append(basisCard(row));
}
async function load() {
  const id=$("measurement-id").value.trim();
  if (!UUID.test(id)) { notice("Mã bản đo không hợp lệ."); return; }
  await run(async()=>{ render(await api(`${certBase}?measurement_id=${encodeURIComponent(id)}`)); });
}
document.addEventListener("DOMContentLoaded",()=>{
  $("workspace").hidden=!certBase;
  if (!certBase) { notice("Thiếu tham số dự án hợp lệ."); return; }
  $("load").addEventListener("click",load);
  $("reload").addEventListener("click",load);
  accountId= new URLSearchParams(location.search).get("account");
  api(`${base}`).then(context=>{
    $("context").textContent=context.project_name || "Dự án";
    $("account").textContent=context.account_name || "";
    $("workspace").hidden=false;
  }).catch(error=>notice(error.message || "Không tải được dự án."));
});
