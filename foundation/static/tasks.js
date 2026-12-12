"use strict";
const $ = id => document.getElementById(id);
const names = {todo:"Chưa bắt đầu",doing:"Đang làm",blocked:"Bị chặn",done:"Hoàn tất"};
const project = new URLSearchParams(location.search).get("project") || "";
const expectedAccount = new URLSearchParams(location.search).get("account") || "";
const base = /^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project.replace(/materials$/, "tasks") : null;
let busy=false, pending=null, pendingAccount=null, acknowledged=null, current=null, nextList=null, nextMembers=null, nextHistory=null;
let accountId=null, mine=false;

async function api(url, record, account) {
  const options = {cache:"no-store",signal:AbortSignal.timeout(9000)};
  const bound = account || accountId;
  if (bound) options.headers = {"X-CRM-Account": bound};
  if (record) Object.assign(options,{method:"POST",headers:Object.assign(options.headers || {}, {"Content-Type":"application/json"}),body:JSON.stringify(record)});
  const response=await fetch(url,options);
  if (!response.ok) {
    const error=record ? await response.json() : await response.json().catch(()=>null);
    throw Object.assign(new Error(error?.message || "Không tải được công việc."),{status:response.status});
  }
  return response.json();
}
function controls() {
  for (const el of $("workspace").querySelectorAll("input, textarea, select, button")) {
    el.disabled = busy || Boolean(pending && el.id!=="retry") || Boolean(acknowledged && el.id!=="refresh");
  }
  $("retry").hidden=!pending;
  $("refresh").hidden=!acknowledged;
}
function clearDetail() {
  current=nextHistory=null;
  $("detail").hidden=$("update").hidden=$("older").hidden=true;
  $("update").elements.status.replaceChildren();
  for (const id of ["events","title","scope","acceptance","summary"]) $(id).replaceChildren();
}
function clearPrivate() {
  $("workspace").hidden=true;
  $("context").textContent="";
  clearDetail(); clearRoster();
  $("list").replaceChildren(); $("more").hidden=true;
  nextList=pending=pendingAccount=acknowledged=accountId=null;
}
async function run(fn) {
  if (busy) return;
  busy=true; controls(); $("notice").textContent="";
  try { await fn(); }
  catch (error) {
    if ([401,403,404].includes(error.status)) clearPrivate();
    $("notice").textContent=acknowledged ? "Đã lưu. Hãy tải lại công việc." :
      pending ? "Chưa xác nhận được kết quả. Hãy thử lại cùng lần gửi." : error.message;
  } finally { busy=false; controls(); }
}
const pageUrl=(url,after)=>after ? url+"?after="+encodeURIComponent(after) : url;
function clearRoster() {
  $("assign").hidden=true; $("assign").reset();
  $("assign").elements.assignee.replaceChildren();
  nextMembers=null; $("more-members").hidden=true;
}
async function list(append=false, personal=mine) {
  if (append && (!nextList || personal!==mine)) return;
  const params=new URLSearchParams();
  if (personal) params.set("view","mine");
  if (append) params.set("after",nextList);
  const page=await api(params.toString() ? base+"?"+params : base);
  if ((personal ? page.view!=="mine" || page.account_id!==accountId : page.view!==undefined)
      || !["manager","member"].includes(page.role)) {
    throw Object.assign(new Error("Không xác nhận được danh sách. Hãy mở lại dự án."),{status:403});
  }
  if (page.role!=="manager") clearRoster();
  if (current && current.role!==page.role) clearDetail();
  // Build first: a failed switch must not relabel the old list or reuse its cursor.
  if (!Array.isArray(page.items) || (page.after!==null && (typeof page.after!=="string" || !page.after))
      || page.items.some(row=>!row.id || !row.title || !Object.hasOwn(names,row.status)
        || (personal && row.status==="done"))) throw new Error("Danh sách không hợp lệ. Hãy tải lại.");
  const rows=page.items.map(row=>{
    const li=document.createElement("li"), button=document.createElement("button");
    button.textContent=row.title+" · "+names[row.status]; button.onclick=()=>run(()=>detail(row.id));
    li.append(button); return li;
  });
  $("context").textContent=page.project_name;
  if (!append) $("list").replaceChildren();
  $("list").append(...rows);
  mine=personal;
  $("mine").setAttribute("aria-pressed",String(mine));
  $("mine").className=mine ? "primary" : "";
  $("filter").textContent=mine ? "Việc giao cho tôi chưa hoàn tất trong dự án." : "Tất cả công việc trong dự án.";
  $("empty").hidden=$("list").children.length!==0;
  nextList=page.after; $("more").hidden=!nextList;
  return page.role;
}
async function members(append=false) {
  const page=await api(pageUrl(base+"/members",append && nextMembers));
  const select=$("assign").elements.assignee;
  if (!append) select.replaceChildren(new Option("Chọn thành viên",""));
  for (const row of page.items) select.add(new Option(row.name,row.id));
  nextMembers=page.after; $("more-members").hidden=!nextMembers;
}
async function roster(append=false) {
  try {
    await members(append);
    return "manager";
  } catch (error) {
    if (error.status!==403) throw error;
    // Clear roster-only state immediately: a 403 on roster pagination must
    // not leave stale draft/options/cursor while the recheck is in flight.
    // run() only full-clears on 401/403/404, so a 503/timeout recheck would
    // otherwise re-enable stale assignment state.
    clearRoster();
    // Bound recheck: retain the discovery list only after it confirms
    // surviving membership; mismatch or revocation propagates for full clear.
    const current=await list();
    if (current==="manager") throw error;
    return current;
  }
}
function history(row,append) {
  if (!append) $("events").replaceChildren();
  for (const e of row.history) {
    const li=document.createElement("li");
    li.textContent=e.version+". "+e.actor+" · "+(e.previous_status ? names[e.previous_status]+" → " : "")+
      names[e.status]+" · "+new Date(e.occurred_at).toLocaleString("vi-VN",{timeZone:"Asia/Ho_Chi_Minh"});
    $("events").append(li);
  }
  nextHistory=row.after; $("older").hidden=!nextHistory;
}
async function detail(id) {
  const row=await api(base+"/"+id);
  current=row; $("detail").hidden=false; $("title").textContent=row.title;
  $("summary").textContent=names[row.status]+" · "+row.assignee+" · "+row.due;
  $("scope").textContent="Phạm vi: "+row.scope; $("acceptance").textContent="Tiêu chí: "+row.acceptance;
  const select=$("update").elements.status;
  select.replaceChildren(new Option("Chọn trạng thái",""));
  for (const [value,label] of Object.entries(names)) if (value!==row.status) select.add(new Option(label,value));
  select.required=true;
  $("update").hidden=!row.can_update || (row.status==="done" && row.role!=="manager");
  history(row,false);
}
async function refreshSaved() {
  await list(); await detail(acknowledged.id);
  acknowledged=null; $("notice").textContent="Đã lưu công việc.";
}
async function send() {
  try { acknowledged=await api(base,pending,pendingAccount); }
  catch (error) {
    if ([400,401,403,404,409,413].includes(error.status)) {
      const previous=pending; pending=null; pendingAccount=null;
      if (error.status===409 && previous.task) {
        await detail(previous.task);
        $("notice").textContent="Công việc đã thay đổi. Hãy xem phiên bản mới trước khi cập nhật.";
        return;
      }
    }
    throw error;
  }
  if (!pending.task) $("assign").reset();
  pending=null; pendingAccount=null;
  await refreshSaved();
}
$("assign").onsubmit=e=>{e.preventDefault(); const fields=Object.fromEntries(new FormData($("assign"))); void run(async()=>{
  pending={...fields,key:crypto.randomUUID()}; pendingAccount=accountId;
  await send();
});};
$("update").onsubmit=e=>{e.preventDefault(); const status=$("update").elements.status.value; void run(async()=>{
  pending={task:current.id,version:current.version,status,key:crypto.randomUUID()}; pendingAccount=accountId; await send();
});};
$("retry").onclick=()=>run(send); $("refresh").onclick=()=>run(refreshSaved);
$("mine").onclick=()=>run(()=>list(false,!mine));
$("reload").onclick=()=>run(async()=>{await list(); if (current) await detail(current.id);});
$("more").onclick=()=>run(()=>list(true)); $("more-members").onclick=()=>run(()=>roster(true));
$("older").onclick=()=>run(async()=>history(await api(pageUrl(base+"/"+current.id,nextHistory)),true));
void run(async()=>{
  if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư.");
  accountId=(await api("/api/session")).id;
  if (expectedAccount && accountId !== expectedAccount) {
    throw Object.assign(new Error("Tài khoản đã thay đổi. Hãy mở lại từ danh sách dự án."),{status:403});
  }
  const role=await list();
  if (role==="manager") {
    const current=await roster();
    if (current==="manager") $("assign").hidden=false;
  }
  $("workspace").hidden=false;
});
