"use strict";
const $ = id => document.getElementById(id);
const states = {submitted:"Chờ duyệt", returned:"Đã trả lại", approved:"Đã duyệt nội bộ"};
const vnd = value => new Intl.NumberFormat("vi-VN",{style:"currency",currency:"VND"}).format(value);
const date = value => new Intl.DateTimeFormat("vi-VN",{dateStyle:"short",timeStyle:"short",timeZone:"Asia/Ho_Chi_Minh"}).format(new Date(value));
let selection, projectsAfter, recordsAfter, selected, pending, loading = false;
const show = (id, on) => { $(id).hidden = !on; };
function notice(message="") { $("notice").textContent = message; show("notice", Boolean(message)); }
function element(tag, text) { const node = document.createElement(tag); node.textContent = text; return node; }
async function api(path, method="GET", data) {
  const options = {method, cache:"no-store", signal:AbortSignal.timeout(9000)};
  if (data) { options.headers={"Content-Type":"application/json"}; options.body=JSON.stringify(data); }
  const response = await fetch(path,options);
  if (!response.ok) {
    const message = await response.json().then(result => result.message).catch(() => null);
    throw Object.assign(new Error(message || "Không thể kết nối. Hãy thử lại."),{status:response.status});
  }
  return response.json();
}
function controls() {
  for (const id of ["project","projects-more","logout","reload","more","new","retry"]) {
    $(id).disabled = loading || (Boolean(pending) && id !== "retry");
  }
  for (const node of document.querySelectorAll("form button, form input, form textarea, #records button")) {
    node.disabled = loading || Boolean(pending);
  }
  show("retry-panel",Boolean(pending) && !loading);
}
async function work(action) {
  if (loading) return;
  loading = true;
  controls();
  notice();
  try { await action(); }
  catch (error) {
    if (error.status === 401 && !$("workspace").hidden) signout();
    notice(error.message || "Không thể kết nối. Hãy thử lại.");
  } finally {
    loading = false;
    controls();
  }
}
function signout() {
  selection = selected = pending = projectsAfter = recordsAfter = undefined;
  $("records").replaceChildren();
  $("detail").replaceChildren();
  $("project").replaceChildren(new Option("Chọn dự án",""));
  $("account").textContent = "";
  $("purchase").reset();
  $("decision").reset();
  $("login").reset();
  show("workspace",false);
  show("project-content",false);
  show("login-panel",true);
}
async function openSession(identity) {
  $("account").textContent = identity.display_name;
  show("login-panel",false); show("workspace",true);
  await loadProjects();
}
async function loadProjects() {
  const url = "/api/projects" + (projectsAfter ? "?after="+encodeURIComponent(projectsAfter) : "");
  const page = await api(url);
  for (const project of page.items) {
    const path = "/api/workspaces/"+project.workspace_id+"/projects/"+project.id+"/materials";
    const label = project.name + (project.role==="manager" ? " · Quản lý" : " · Thành viên");
    $("project").append(new Option(label,path));
  }
  projectsAfter = page.after;
  show("projects-more",Boolean(projectsAfter));
  if (!selection && $("project").options.length > 1) {
    $("project").selectedIndex = 1;
    await setProject($("project").value);
  } else if (!selection) notice("Tài khoản chưa có dự án được cấp quyền.");
}
async function setProject(path) {
  selection = path;
  $("purchase").reset(); $("decision").reset();
  display(null);
  $("records").replaceChildren();
  recordsAfter = undefined;
  show("more",false);
  show("project-content",Boolean(path));
  if (path) await records(false);
}
async function records(append) {
  let page;
  try { page = await api(selection + (append ? "?after="+encodeURIComponent(recordsAfter) : "")); }
  catch (error) {
    if (error.status===404) {
      $("records").replaceChildren(); display(null); show("project-content",false); show("more",false);
    }
    throw error;
  }
  if (!append) $("records").replaceChildren();
  for (const row of page.items) {
    const li = element("li","");
    const button = element("button","");
    button.type = "button";
    button.dataset.id = row.id;
    button.setAttribute("aria-current",String(selected?.id===row.id));
    const status = element("span",states[row.state]); status.className = "badge";
    button.append(element("span",row.title),status);
    button.addEventListener("click",() => { if (!pending) void work(() => loadDetail(row.id,true)); });
    li.append(button); $("records").append(li);
  }
  if (!$("records").children.length) $("records").append(element("li","Chưa có hồ sơ."));
  recordsAfter = page.after;
  show("more",Boolean(recordsAfter));
}
async function loadDetail(id, focus = false) {
  try { display(await api(selection+"/"+id)); }
  catch (error) { if (error.status===404) display(null); throw error; }
  if (focus) $("detail").querySelector("h2").focus();
}
function display(row) {
  selected = row;
  for (const button of $("records").querySelectorAll("button")) button.setAttribute("aria-current",String(button.dataset.id===row?.id));
  const panel = $("detail"); panel.replaceChildren();
  show("detail",Boolean(row)); show("new",Boolean(row));
  show("decision",Boolean(row?.actions.includes("approve")));
  show("purchase",!row || row.actions.includes("resubmit"));
  $("purchase").reset(); $("decision").reset();
  $("form-title").textContent = row ? "Sửa và nộp lại" : "Lập đề xuất mới";
  if (!row) return;
  const heading = element("h2",row.title); heading.tabIndex=-1;
  panel.append(heading,element("p",states[row.state]+" · Phiên bản "+row.revision+" · "+vnd(row.estimate_vnd)),element("p",row.justification));
  const history = element("details","");
  history.append(element("summary","Lịch sử xử lý"));
  for (const event of row.history) {
    const item = element("article","");
    item.append(element("p",states[event.state]+" · Bản "+event.revision+" · "+date(event.occurred_at)),element("p",event.actor),
      element("p",event.title+" · "+vnd(event.estimate_vnd)),element("p",event.justification));
    if (event.reason) item.append(element("p",event.reason));
    history.append(item);
  }
  if (row.history_truncated) history.append(element("p","Hiển thị 20 lần xử lý gần nhất."));
  panel.append(history);
  if (row.actions.includes("resubmit")) {
    $("title").value=row.title; $("justification").value=row.justification; $("estimate").value=String(row.estimate_vnd);
  }
}
async function sendPending() {
  const intent = pending;
  let receipt;
  try {
    receipt = await api(intent.path,"POST",intent.data);
  } catch (error) {
    if (error.status && error.status < 500) {
      pending = undefined;
      if (error.status===409 && selected) await loadDetail(selected.id).catch(() => {});
    }
    throw error;
  }
  pending = undefined;
  notice("Đã lưu "+states[receipt.state].toLowerCase()+".");
  await records(false);
  await loadDetail(receipt.id,true);
}
function send(data) {
  if (pending || loading) return;
  pending = {path:selection,data:{...data,key:crypto.randomUUID()}};
  void work(sendPending);
}
$("login").addEventListener("submit",event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.currentTarget));
  void work(async () => { await api("/api/session","POST",data); await openSession(await api("/api/session")); $("login").reset(); });
});
$("project").addEventListener("change",() => void work(() => setProject($("project").value)));
$("projects-more").addEventListener("click",() => void work(loadProjects));
$("more").addEventListener("click",() => void work(() => records(true)));
$("reload").addEventListener("click",() => void work(async () => { await records(false); if (selected) await loadDetail(selected.id); }));
$("new").addEventListener("click",() => { display(null); $("title").focus(); });
$("logout").addEventListener("click",() => void work(async () => { await api("/api/session","DELETE"); signout(); }));
$("retry").addEventListener("click",() => void work(sendPending));
$("purchase").addEventListener("submit",event => {
  event.preventDefault();
  const value = Number($("estimate").value);
  if (!Number.isSafeInteger(value) || value < 1) { notice("Dự toán phải là số nguyên VND dương."); return; }
  const changes = {title:$("title").value,justification:$("justification").value,estimate:value};
  send(selected ? {...changes,action:"resubmit",request:selected.id,version:selected.version} : {...changes,action:"submit"});
});
$("decision").addEventListener("submit",event => {
  event.preventDefault();
  if (!selected || !event.submitter) return;
  send({action:event.submitter.value,request:selected.id,version:selected.version,reason:$("reason").value});
});
void work(async () => {
  try { await openSession(await api("/api/session")); }
  catch (error) { if (error.status !== 401) throw error; }
});
