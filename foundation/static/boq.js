"use strict";
const $ = id => document.getElementById(id);
const project = new URLSearchParams(location.search).get("project") || "";
const base = /^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project) ? project.replace(/materials$/, "boq") : null;
const fields = ["code", "parent_code", "name", "unit", "quantity", "rate_vnd"];
const labels = {code:"Mã", parent_code:"Mã cha", name:"Tên công việc", unit:"Đơn vị", quantity:"Khối lượng", rate_vnd:"Đơn giá", rows:"Danh sách"};
const errorNames={row_shape:"Dòng phải có đủ sáu trường",invalid_code:"Mã không hợp lệ",invalid_parent:"Mã cha không hợp lệ",invalid_name:"Tên không hợp lệ",invalid_unit:"Đơn vị không hợp lệ",invalid_quantity:"Khối lượng không hợp lệ",invalid_rate:"Đơn giá không hợp lệ",duplicate_code:"Mã bị trùng",missing_parent:"Không tìm thấy mã cha",parent_not_group:"Mã cha phải là dòng nhóm",cycle:"Cơ cấu có vòng lặp",depth_limit:"Cơ cấu quá nhiều cấp",missing_line:"Cần ít nhất một dòng khối lượng",row_limit:"Số dòng vượt giới hạn",unit_changed:"Không thể đổi đơn vị hoặc loại của mã đã có"};
let busy=false, pending=null, saved=null, conflict=false, currentVersion=0, selected=null, nextVersions=null, nextRows=null, role=null, accountId=null, draftBase=null, previewRows=null;
function notice(message) { $("notice").textContent=message; $("notice").hidden=!message; }
async function api(url, record) {
  const options={cache:"no-store",signal:AbortSignal.timeout(9000),headers:{}};
  if (accountId) options.headers["X-CRM-Account"]=accountId;
  if (record) Object.assign(options,{method:"POST",headers:{...options.headers,"Content-Type":"application/json"},body:JSON.stringify(record)});
  const response=await fetch(url,options);
  let body={}; try { body=await response.json(); } catch (_) { /* Network/protocol failures remain retryable. */ }
  if (!response.ok) throw Object.assign(new Error(body.message || "Không tải được dữ liệu."),{status:response.status,errors:body.errors});
  return body;
}
function controls() {
  for (const el of $("workspace").querySelectorAll("input, textarea, select, button")) {
    el.disabled=busy || Boolean(pending && el.id!=="retry") || Boolean(saved && el.id!=="refresh-saved") || Boolean(conflict && !["latest"].includes(el.id));
  }
  $("retry-panel").hidden=!pending; $("saved-panel").hidden=!saved; $("conflict").hidden=!conflict;
}
function clearPrivate() {
  $("workspace").hidden=true; $("context").textContent=""; $("account").textContent="";
  for (const id of ["list","rows","summary","detail-heading","row-errors"]) $(id).replaceChildren();
  $("editor").reset(); $("csv").readOnly=false; $("submit").hidden=false; $("preview-summary").textContent=""; $("row-errors").hidden=true; $("detail").hidden=true; pending=saved=null; conflict=false; selected=null; currentVersion=0; role=null; accountId=null; draftBase=null; previewRows=null; $("preview").hidden=true;
}
async function run(fn) {
  if (busy) return;
  busy=true; controls(); notice("");
  try { await fn(); }
  catch (error) {
    if ([401,403,404].includes(error.status)) { clearPrivate(); $("retry-project").hidden=false; }
    if ($("workspace").hidden) $("retry-project").hidden=false;
    notice(saved ? "Đã lưu phiên bản. Hãy tải lại để xem kết quả." : pending ? "Chưa xác nhận được kết quả. Hãy thử lại cùng lần gửi." : (error.message || "Không kết nối được. Vui lòng thử lại."));
  } finally { busy=false; controls(); if (!$("preview").hidden && !pending && !saved && !conflict) $("confirm-import").focus(); }
}
const pageUrl=(url,after)=>after ? url+"?after="+encodeURIComponent(after) : url;
function formatMoney(value) { return value == null ? "—" : String(value).replace(/\B(?=(\d{3})+(?!\d))/g, "."); }
async function list(append=false) {
  const page=await api(pageUrl(base,append && nextVersions));
  if (typeof page.account_id!=="string" || !/^[0-9a-f-]{36}$/.test(page.account_id) || (accountId && page.account_id!==accountId)) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi. Hãy chọn lại dự án."),{status:403});
  accountId=page.account_id;
  $("context").textContent=page.project_name; $("account").textContent=page.account_name;
  role=page.role; currentVersion=page.current_version || 0;
  $("editor").hidden=role!=="manager";
  if (role!=="manager") { $("editor").reset(); $("csv").readOnly=false; $("submit").hidden=false; $("preview").hidden=true; $("preview-summary").textContent=""; previewRows=null; draftBase=null; showErrors([]); }
  if (!append) $("list").replaceChildren();
  for (const item of page.items) {
    const li=document.createElement("li"), button=document.createElement("button");
    button.type="button"; button.textContent="Phiên bản " + item.version + " · " + item.row_count + " dòng · " + formatMoney(item.total_vnd) + " VND";
    button.dataset.version=item.version; button.setAttribute("aria-current",String(item.version===selected));
    button.onclick=()=>run(()=>detail(item.version)); li.append(button); $("list").append(li);
  }
  nextVersions=page.after; $("more").hidden=!nextVersions;
}
async function cumulative(version) {
  const url=base.replace(/\/boq$/, "/quantities")+"?version="+version+"&limit=100";
  const installed=new Map();
  let after=null;
  // At most three bounded pages (200 BoQ rows) keep this read proportional to the baseline.
  for (let page=0; page<3; page+=1) {
    const result=await api(url+(after ? "&after="+encodeURIComponent(after) : ""));
    for (const row of result.items) installed.set(row.work_item_id,row.installed_quantity);
    after=result.after;
    if (!after) break;
  }
  return installed;
}
async function detail(version, append=false) {
  const page=await api(pageUrl(base+"/"+version,append && nextRows));
  const installed=await cumulative(version);
  if (!append) { $("rows").replaceChildren(); selected=version; }
  $("detail").hidden=false; $("detail-heading").textContent="Phiên bản " + page.baseline.version;
  $("summary").textContent=page.baseline.row_count + " dòng · Tổng " + formatMoney(page.baseline.total_vnd) + " VND · " + new Date(page.baseline.imported_at).toLocaleString("vi-VN",{timeZone:"Asia/Ho_Chi_Minh"});
  for (const item of page.items) {
    const tr=document.createElement("tr");
    const done=item.unit ? (installed.get(item.id) ?? "0.000") : null;
    for (const value of [item.code,item.parent_code,item.name,item.unit,item.quantity,done,item.rate_vnd == null ? null : formatMoney(item.rate_vnd),item.amount_vnd == null ? null : formatMoney(item.amount_vnd)]) {
      const td=document.createElement("td"); td.textContent=value == null || value==="" ? "—" : value; tr.append(td);
    }
    $("rows").append(tr);
  }
  nextRows=page.after; $("more-rows").hidden=!nextRows;
  for (const button of $("list").querySelectorAll("button")) button.setAttribute("aria-current",String(Number(button.dataset.version)===Number(version)));
}
// Parse RFC-style quoted fields, including commas, escaped quotes and line breaks.
function csvRows(text) {
  if (new TextEncoder().encode(text).length>262144) throw new Error("CSV vượt quá 256 KiB.");
  const records=[]; let row=[], value="", quoted=false, closed=false;
  for (let i=0;i<text.length;i++) {
    const c=text[i];
    if (quoted) { if (c==='"') { if (text[i+1]==='"') { value+='"'; i++; } else { quoted=false; closed=true; } } else value+=c; continue; }
    if (c==='"' && value==="" && !closed) { quoted=true; continue; }
    if (c==="," || c==='\n' || c==='\r') {
      row.push(value); value=""; closed=false;
      if (c!==",") { records.push(row); row=[]; if (c==='\r' && text[i+1]==='\n') i++; }
    } else { if (closed || c==='"') throw new Error("CSV có dấu ngoặc kép không hợp lệ."); value+=c; }
  }
  if (quoted) throw new Error("CSV có ô chưa đóng dấu ngoặc kép.");
  if (value!=="" || row.length) { row.push(value); records.push(row); }
  if (!records.length || records[0].length!==fields.length || !fields.every((field,i)=>records[0][i]===field)) throw new Error("Dòng đầu CSV phải là: " + fields.join(","));
  const data=records.slice(1);
  if (!data.length || data.length>200) throw new Error("CSV cần từ 1 đến 200 dòng dữ liệu.");
  return data.map((cells,i)=>{ if (cells.length!==fields.length) throw new Error("Dòng dữ liệu " + (i+1) + " phải có 6 cột."); return Object.fromEntries(fields.map((field,j)=>[field,cells[j]])); });
}
function showErrors(errors) {
  const box=$("row-errors"); box.replaceChildren();
  if (!Array.isArray(errors) || !errors.length) { box.hidden=true; return; }
  const heading=document.createElement("strong"); heading.textContent="Kiểm tra các dòng sau:"; const list=document.createElement("ul");
  for (const error of errors) { const li=document.createElement("li"); li.textContent=(error.row ? "Dòng dữ liệu " + error.row : "Toàn bộ danh sách") + " · " + (labels[error.field] || error.field || "Dữ liệu") + " · " + (errorNames[error.code] || "không hợp lệ"); list.append(li); }
  box.append(heading,list); box.hidden=false; box.focus();
}
async function refreshSaved() {
  const version=saved.version; await list(); await detail(version); saved=null; $("editor").reset(); draftBase=null; previewRows=null; $("preview").hidden=true; $("csv").readOnly=false; $("submit").hidden=false; showErrors([]); notice("Đã lưu phiên bản " + version + ".");
}
async function send() {
  try { const receipt=await api(base,pending); if (!receipt || !Number.isInteger(receipt.version) || receipt.version!==pending.base_version+1 || receipt.row_count!==pending.rows.length) throw new Error("Chưa xác nhận được kết quả."); saved=receipt; }
  catch (error) {
    if ([400,401,403,404,409,413].includes(error.status)) {
      pending=null;
      if (error.status===400) showErrors(error.errors);
      if (error.status===409) { conflict=true; notice("Phiên bản đã thay đổi. Hãy tải phiên bản mới nhất và kiểm tra trước khi gửi lại."); return; }
    }
    throw error;
  }
  pending=null; await refreshSaved();
}
$("editor").onsubmit=e=>{ e.preventDefault(); void run(async()=>{ showErrors([]); const rows=csvRows($("csv").value); const baseVersion=draftBase ?? currentVersion;
  try { const result=await api(base+"/preview",{base_version:baseVersion,rows});
    if (!Number.isInteger(result.row_count) || result.row_count!==rows.length || result.total_vnd==null) throw new Error("Không xác nhận được dữ liệu kiểm tra. Hãy thử lại.");
    previewRows=rows; draftBase=baseVersion; $("preview-summary").textContent=result.row_count+" dòng · Tổng "+formatMoney(result.total_vnd)+" VND · Dựa trên phiên bản "+baseVersion;
    $("preview").hidden=false; $("csv").readOnly=true; $("submit").hidden=true; $("confirm-import").focus();
  } catch (error) { if (error.status===400) showErrors(error.errors); if (error.status===409) { conflict=true; notice("Phiên bản đã thay đổi. Hãy tải phiên bản mới nhất và kiểm tra trước khi gửi lại."); return; } throw error; }
}); };
$("confirm-import").onclick=()=>run(async()=>{ if (!previewRows) return; pending={key:crypto.randomUUID(),base_version:draftBase,rows:previewRows}; await send(); });
$("edit-import").onclick=()=>{ previewRows=null; $("preview").hidden=true; $("csv").readOnly=false; $("submit").hidden=false; $("csv").focus(); };
$("csv").addEventListener("input",()=>{ if (draftBase===null) draftBase=currentVersion; });
$("retry").onclick=()=>run(send); $("refresh-saved").onclick=()=>run(refreshSaved);
$("latest").onclick=()=>run(async()=>{ await list(); if (currentVersion) await detail(currentVersion); draftBase=currentVersion; previewRows=null; $("preview").hidden=true; $("csv").readOnly=false; $("submit").hidden=false; conflict=false; notice("Đã tải phiên bản mới nhất. Kiểm tra CSV trước khi nhập lại."); });
$("reload").onclick=()=>run(async()=>{ await list(); if (selected) await detail(selected); });
$("more").onclick=()=>run(()=>list(true)); $("more-rows").onclick=()=>run(()=>detail(selected,true));
$("retry-project").onclick=()=>run(start);
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await list(); if (currentVersion) await detail(currentVersion); $("workspace").hidden=false; $("retry-project").hidden=true; }
void run(start);
