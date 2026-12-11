"use strict";
const $ = id => document.getElementById(id);
const states = {submitted:"Chờ duyệt", returned:"Đã trả lại", approved:"Đã duyệt nội bộ"};
const vnd = value => new Intl.NumberFormat("vi-VN",{style:"currency",currency:"VND"}).format(value);
const date = value => new Intl.DateTimeFormat("vi-VN",{dateStyle:"short",timeStyle:"short",timeZone:"Asia/Ho_Chi_Minh"}).format(new Date(value));
let selection, projectsAfter, recordsAfter, selected, operation, loading = false;
let accountId = null;
const show = (id, on) => { $(id).hidden = !on; };
function notice(message="") { $("notice").textContent = message; show("notice", Boolean(message)); }
function element(tag, text) { const node = document.createElement(tag); node.textContent = text; return node; }
async function api(path, method="GET", data, account) {
  const options = {method, cache:"no-store", signal:AbortSignal.timeout(9000)};
  const bound = account || accountId;
  if (bound) options.headers = {"X-CRM-Account": bound};
  if (data) { options.headers = Object.assign(options.headers || {}, {"Content-Type":"application/json"}); options.body=JSON.stringify(data); }
  const response = await fetch(path,options);
  if (!response.ok) {
    const message = await response.json().then(result => result.message).catch(() => null);
    throw Object.assign(new Error(message || "Không thể kết nối. Hãy thử lại."),{status:response.status});
  }
  return response.json();
}
function canApplyConflict() {
  const op = operation;
  return op?.phase === "conflict" && op.latest &&
    op.latest.id === op.intent.data.request &&
    op.latest.version > op.intent.data.version &&
    op.latest.actions.includes(op.intent.data.action);
}
function controls() {
  const phase = operation?.phase;
  const navigationLocked = loading || Boolean(operation && phase !== "saved" && phase !== "blocked");
  for (const id of ["project","projects-more","logout"]) $(id).disabled = navigationLocked;
  $("reload").disabled = loading || Boolean(operation && phase !== "blocked");
  $("more").disabled = loading || Boolean(operation);
  $("record-view").disabled = loading || Boolean(operation);
  for (const button of $("detail").querySelectorAll("button")) button.disabled = loading || Boolean(operation);
  $("new").disabled = loading || Boolean(operation && (phase !== "saved" || operation.accessLost));
  $("retry").disabled = loading || phase !== "unknown";
  $("refresh-saved").disabled = loading || phase !== "saved";
  $("refresh-conflict").disabled = loading || phase !== "conflict" || !operation?.intent.data.request;
  $("apply-conflict").disabled = loading || !canApplyConflict();
  $("discard-conflict").disabled = loading || phase !== "conflict";
  for (const node of document.querySelectorAll("form button, form input, form textarea, #records button")) {
    node.disabled = loading || Boolean(operation);
  }
  show("retry-panel",phase === "unknown" && !loading);
  show("saved-panel",phase === "saved");
  show("conflict-panel",phase === "conflict");
  if (["saved","conflict","blocked"].includes(phase)) {
    show("purchase",false); show("decision",false);
  }
  if (phase === "saved") show("new",!operation.accessLost);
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
function clearOperation() {
  operation = undefined;
  $("conflict-draft").replaceChildren();
  $("conflict-message").textContent = "";
  $("saved-message").textContent = "";
}
function signout() {
  selection = selected = projectsAfter = recordsAfter = accountId = undefined;
  setReportLinks();
  clearOperation();
  $("records").replaceChildren();
  $("detail").replaceChildren();
  $("project").replaceChildren(new Option("Chọn dự án",""));
  $("account").textContent = "";
  $("purchase").reset();
  $("decision").reset();
  $("login").reset();
  show("workspace",false);
  show("project-content",false);
  show("projects-more",false);
  show("login-panel",true);
}
async function openSession(identity) {
  accountId = identity.id || null;
  $("account").textContent = identity.display_name;
  show("login-panel",false); show("workspace",true);
  await loadProjects();
}
async function loadProjects() {
  let page;
  try {
    const url = "/api/projects" + (projectsAfter ? "?after="+encodeURIComponent(projectsAfter) : "");
    page = await api(url);
  } catch (error) {
    if (error.status===403 || error.status===404) {
      projectsAfter = undefined;
      selection = undefined;
      setReportLinks();
      $("project").replaceChildren(new Option("Chọn dự án",""));
      show("project-content",false);
      show("projects-more",false);
      unavailable();
    }
    throw error;
  }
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
function setReportLinks(path) {
  // Both UI URLs carry the selected project. Portfolio extracts only its workspace.
  const query = path && accountId ? new URLSearchParams({project:path,account:accountId}).toString() : "";
  for (const page of ["reports","portfolio"]) {
    const link = $("open-"+page);
    if (query) link.href = "/"+page+"?"+query;
    else link.removeAttribute("href");
    link.hidden = !query;
  }
}
async function setProject(path) {
  clearOperation();
  selection = path;
  setReportLinks(path);
  const account = accountId ? "&account="+encodeURIComponent(accountId) : "";
  $("open-tasks").href = "/tasks?project="+encodeURIComponent(path || "")+account;
  $("open-dossiers").href = "/dossiers?project="+encodeURIComponent(path || "")+account;
  $("open-boq").href = "/boq?project="+encodeURIComponent(path || "")+account;
  $("open-schedule").href = "/schedule?project="+encodeURIComponent(path || "")+account;
  $("open-diary").href = "/diary?project="+encodeURIComponent(path || "")+account;
  $("open-counterparties").href = "/counterparties?project="+encodeURIComponent(path || "")+account;
  $("open-supply").href = "/supply?project="+encodeURIComponent(path || "")+account;
  $("open-stock").href = "/stock?project="+encodeURIComponent(path || "")+account;
  $("open-attendance").href = "/attendance?project="+encodeURIComponent(path || "")+account;
  $("open-certifications").href = "/certifications?project="+encodeURIComponent(path || "")+account;
  $("open-claims").href = "/claims?project="+encodeURIComponent(path || "")+account;
  $("open-payables").href = "/payables?project="+encodeURIComponent(path || "")+account;
  $("open-budget").href = "/budget?project="+encodeURIComponent(path || "")+account;
  $("open-cashflow").href = "/cashflow?project="+encodeURIComponent(path || "")+account;
  $("record-view").value = "all";
  display(null);
  $("records").replaceChildren();
  recordsAfter = undefined;
  show("more",false);
  show("project-content",Boolean(path));
  if (path) await records(false);
}
function renderRecords(page, append) {
  if (!append) $("records").replaceChildren();
  for (const row of page.items) {
    const li = element("li","");
    const button = element("button","");
    button.type = "button";
    button.dataset.id = row.id;
    button.setAttribute("aria-current",String(selected?.id===row.id));
    const status = element("span",states[row.state]); status.className = "badge";
    button.append(element("span",row.title),status);
    button.addEventListener("click",() => { if (!operation) void work(() => loadDetail(row.id,true)); });
    li.append(button); $("records").append(li);
  }
  if (!$("records").children.length) $("records").append(element("li","Chưa có hồ sơ."));
  recordsAfter = page.after;
  show("more",Boolean(recordsAfter));
  controls();
}
function unavailable(saved) {
  selected = recordsAfter = undefined;
  $("records").replaceChildren(); $("detail").replaceChildren();
  $("purchase").reset(); $("decision").reset();
  $("conflict-draft").replaceChildren();
  $("conflict-message").textContent = "";
  for (const id of ["detail","purchase","decision","more","new"]) show(id,false);
  if (saved) {
    // Keep only the acknowledged receipt and read target, not inaccessible input.
    operation = {phase:"saved",intent:{path:saved.intent.path},receipt:saved.receipt,accessLost:true};
    $("saved-message").textContent = "Đã lưu. Hiện không thể truy cập hồ sơ. Hãy kiểm tra quyền hoặc tải lại.";
  } else {
    clearOperation();
    operation = {phase:"blocked"};
  }
  controls();
}
function recordsUrl(path, after) {
  const params = new URLSearchParams();
  if ($("record-view").value === "mine") params.set("view","mine");
  if (after) params.set("after",after);
  return path + (params.size ? "?" + params : "");
}
async function records(append) {
  try {
    const page = await api(recordsUrl(selection,append ? recordsAfter : null));
    renderRecords(page,append);
  } catch (error) {
    if (error.status===403 || error.status===404) unavailable();
    throw error;
  }
}
async function loadDetail(id, focus = false) {
  try { display(await api(selection+"/"+id)); }
  catch (error) {
    if (error.status===403 || error.status===404) unavailable();
    throw error;
  }
  if (focus) $("detail").querySelector("h2").focus();
}
function renderDetail(row) {
  selected = row;
  for (const button of $("records").querySelectorAll("button")) button.setAttribute("aria-current",String(button.dataset.id===row?.id));
  const panel = $("detail"); panel.replaceChildren();
  show("detail",Boolean(row)); show("new",Boolean(row));
  if (!row) return;
  const heading = element("h2",row.title); heading.tabIndex=-1;
  panel.append(heading,element("p",states[row.state]+" · Phiên bản "+row.revision+" · "+vnd(row.estimate_vnd)),element("p",row.justification));
  const history = element("details","");
  history.append(element("summary","Lịch sử xử lý"));
  appendHistory(history, row);
  panel.append(history);
}
function appendHistory(history, row) {
  for (const event of row.history) {
    const item = element("article","");
    item.append(element("p",states[event.state]+" · Bản "+event.revision+" · "+date(event.occurred_at)),element("p",event.actor),
      element("p",event.title+" · "+vnd(event.estimate_vnd)),element("p",event.justification));
    if (event.reason) item.append(element("p",event.reason));
    history.append(item);
  }
  if (row.history_after) {
    const more = element("button","Xem lịch sử trước đó");
    more.type = "button";
    more.addEventListener("click",() => void work(async () => {
      try {
        const page = await api(selection+"/"+row.id+"?before="+row.history_after);
        more.remove();
        appendHistory(history,page);
      } catch (error) {
        if (error.status===403 || error.status===404) unavailable(operation?.phase==="saved" ? operation : undefined);
        throw error;
      }
    }));
    history.append(more);
  }
}
function initializeForm(row) {
  $("purchase").reset(); $("decision").reset();
  show("decision",Boolean(row?.actions.includes("approve")));
  show("purchase",!row || row.actions.includes("resubmit"));
  $("form-title").textContent = row ? "Sửa và nộp lại" : "Lập đề xuất mới";
  if (row?.actions.includes("resubmit")) {
    $("title").value=row.title; $("justification").value=row.justification; $("estimate").value=String(row.estimate_vnd);
  }
}
function display(row) {
  renderDetail(row);
  initializeForm(row);
  controls();
}
function captureDraft(action) {
  const kind = ["submit","resubmit"].includes(action) ? "purchase" : "decision";
  const ids = kind === "purchase" ? ["title","justification","estimate"] : ["reason"];
  return Object.freeze({
    kind, request:selected?.id, baseVersion:selected?.version,
    values:Object.freeze(Object.fromEntries(ids.map(id => [id,$(id).value])))
  });
}
function restoreDraft(draft) {
  for (const [id,value] of Object.entries(draft.values)) $(id).value = value;
}
function renderConflictDraft(op) {
  const panel = $("conflict-draft"); panel.replaceChildren();
  panel.append(element("h3","Nội dung bạn đã nhập"));
  if (op.draft.kind === "purchase") {
    panel.append(element("p",op.draft.values.title),element("p",op.draft.values.justification),
      element("p","Dự toán: "+op.draft.values.estimate+" VND"));
  } else panel.append(element("p","Ý kiến xử lý: "+op.draft.values.reason));
}
async function refreshConflict() {
  const op = operation;
  if (op?.phase !== "conflict") return;
  op.latest = undefined;
  controls();
  if (!op.intent.data.request) {
    $("conflict-message").textContent = "Mã gửi bị xung đột. Nội dung đã nhập được giữ; hệ thống không tự gửi lại bằng mã khác.";
    return;
  }
  try {
    const row = await api(op.intent.path+"/"+op.intent.data.request);
    if (operation !== op) return;
    op.latest = row;
    renderDetail(row);
    $("conflict-message").textContent = canApplyConflict()
      ? "Hồ sơ đã thay đổi. Nội dung bạn sửa vẫn được giữ. Hãy xem bản mới nhất trước khi dùng lại nội dung đang sửa."
      : "Không thể áp dụng lần gửi này vào hồ sơ hiện tại. Nội dung đã nhập được giữ; hãy kiểm tra phiên bản và thao tác được phép.";
  } catch (error) {
    if (error.status===401) throw error;
    if (error.status===403 || error.status===404) {
      unavailable();
      throw error;
    }
    $("conflict-message").textContent = "Chưa tải được hồ sơ mới nhất. Nội dung bạn sửa vẫn được giữ. Hãy thử tải lại trước khi tiếp tục.";
  }
  controls();
}
function applyConflict() {
  if (loading || !canApplyConflict()) return;
  const {draft,latest} = operation;
  clearOperation();
  display(latest);
  restoreDraft(draft);
  notice("Đã dùng nội dung đang sửa trên bản vừa xem. Kiểm tra lại và chủ động gửi hoặc quyết định.");
  $(draft.kind === "purchase" ? "title" : "reason").focus();
}
async function discardConflict() {
  if (operation?.phase !== "conflict") return;
  const latest = operation.latest;
  clearOperation();
  if (latest) display(latest);
  else {
    // Establish current project access before opening a fresh form.
    unavailable();
    await records(false);
    clearOperation();
    display(null);
  }
  notice("Đã bỏ nội dung đang sửa.");
}
async function refreshSaved() {
  const op = operation;
  if (op?.phase !== "saved") return;
  const outcomes = await Promise.allSettled([
    api(op.intent.path+"/"+op.receipt.id),
    api(recordsUrl(op.intent.path,null))
  ]);
  if (operation !== op) return;
  const errors = outcomes.filter(result => result.status === "rejected").map(result => result.reason);
  const expired = errors.find(error => error.status===401);
  if (expired) throw expired;
  if (errors.some(error => error.status===403 || error.status===404)) {
    unavailable(op);
    return;
  }
  if (outcomes[0].status === "fulfilled") renderDetail(outcomes[0].value);
  if (outcomes[1].status === "fulfilled") renderRecords(outcomes[1].value,false);
  if (errors.length) {
    $("saved-message").textContent = "Đã lưu đề xuất. Chưa tải đủ thông tin mới nhất. Hãy tải lại hồ sơ.";
  } else {
    const row = outcomes[0].value;
    clearOperation();
    display(row);
    notice("Đã lưu. Đang hiển thị hồ sơ mới nhất.");
    $("detail").querySelector("h2").focus();
  }
  controls();
}
async function sendOperation() {
  const op = operation;
  if (!op || !["sending","unknown"].includes(op.phase)) return;
  op.phase = "sending";
  controls();
  let receipt;
  try {
    receipt = await api(op.intent.path,"POST",op.intent.data,op.intent.account);
    if (!receipt || typeof receipt.id !== "string" || !states[receipt.state] ||
        !Number.isInteger(receipt.version) || !Number.isInteger(receipt.revision)) {
      throw new Error("Chưa xác nhận được kết quả gửi. Hãy thử lại lần gửi.");
    }
  } catch (error) {
    if (error.status===401) throw error;
    if (error.status===403 || error.status===404) {
      unavailable();
      throw error;
    }
    if (error.status===409) {
      op.phase = "conflict";
      renderConflictDraft(op);
      await refreshConflict();
      return;
    }
    if ([400,413,405].includes(error.status) && !op.wasUnknown) {
      const draft = op.draft;
      clearOperation();
      initializeForm(selected);
      restoreDraft(draft);
    } else {
      // A later refusal cannot establish that an earlier uncertain attempt rolled back.
      op.phase = "unknown";
      op.wasUnknown = true;
    }
    throw error;
  }
  // Acknowledgement is final even if any following read fails.
  op.phase = "saved";
  op.receipt = Object.freeze({...receipt});
  op.draft = undefined;
  $("purchase").reset(); $("decision").reset();
  $("saved-message").textContent = "Đã lưu. Đang tải thông tin mới nhất.";
  controls();
  await refreshSaved();
}
function send(data) {
  if (operation || loading || !selection) return;
  operation = {
    phase:"sending", wasUnknown:false, draft:captureDraft(data.action),
    intent:Object.freeze({path:selection,account:accountId,data:Object.freeze({...data,key:crypto.randomUUID()})})
  };
  void work(sendOperation);
}
$("login").addEventListener("submit",event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.currentTarget));
  void work(async () => {
    const authenticated = await api("/api/session","POST",data);
    accountId = authenticated.id || null;
    let identity;
    try {
      identity = await api("/api/session");
    } catch (error) {
      if (error.status === 403) signout();
      throw error;
    }
    if (identity.id !== accountId) {
      signout();
      throw Object.assign(new Error("Tài khoản đã thay đổi. Hãy đăng nhập lại."),{status:403});
    }
    try {
      await openSession(identity);
    } catch (error) {
      if (error.status === 403) signout();
      throw error;
    }
    $("login").reset();
  });
});
$("record-view").addEventListener("change",() => void work(async () => {
  $("records").replaceChildren();
  recordsAfter = undefined;
  show("more",false);
  await records(false);
}));
$("project").addEventListener("change",() => void work(() => setProject($("project").value)));
$("projects-more").addEventListener("click",() => void work(loadProjects));
$("more").addEventListener("click",() => void work(() => records(true)));
$("reload").addEventListener("click",() => void work(async () => {
  const blocked = operation?.phase === "blocked";
  if (operation && !blocked) return;
  await records(false);
  if (blocked) { clearOperation(); display(null); }
  else if (selected) await loadDetail(selected.id);
}));
$("new").addEventListener("click",() => {
  if (loading || (operation && (operation.phase !== "saved" || operation.accessLost))) return;
  clearOperation(); display(null); $("title").focus();
});
$("logout").addEventListener("click",() => void work(async () => {
  try { await api("/api/session","DELETE"); }
  catch (error) { if (error.status !== 403) throw error; }
  signout();
}));
$("retry").addEventListener("click",() => void work(sendOperation));
$("refresh-saved").addEventListener("click",() => void work(refreshSaved));
$("refresh-conflict").addEventListener("click",() => void work(refreshConflict));
$("apply-conflict").addEventListener("click",applyConflict);
$("discard-conflict").addEventListener("click",() => void work(discardConflict));
$("purchase").addEventListener("submit",event => {
  event.preventDefault();
  if (operation || loading) return;
  const value = Number($("estimate").value);
  if (!Number.isSafeInteger(value) || value < 1) { notice("Dự toán phải là số nguyên VND dương."); return; }
  const changes = {title:$("title").value,justification:$("justification").value,estimate:value};
  send(selected ? {...changes,action:"resubmit",request:selected.id,version:selected.version} : {...changes,action:"submit"});
});
$("decision").addEventListener("submit",event => {
  event.preventDefault();
  if (operation || loading || !selected || !event.submitter) return;
  send({action:event.submitter.value,request:selected.id,version:selected.version,reason:$("reason").value});
});
void work(async () => {
  try { await openSession(await api("/api/session")); }
  catch (error) { if (error.status !== 401) throw error; }
});
