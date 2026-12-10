"use strict";

const $ = id => document.getElementById(id);
const states = {submitted:"Chờ duyệt", returned:"Đã trả bổ sung", approved:"Đã duyệt"};
const categories = {drawing:"Bản vẽ", inspection:"Kiểm tra hiện trường", acceptance:"Nghiệm thu", handover:"Bàn giao"};
const actionStates = {submit:"submitted", resubmit:"submitted", return:"returned", approve:"approved"};
const maxFileBytes = 16384;
const revisionFields = ["reference","scope","evidence"];
const uuid = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}";
const uuidPattern = new RegExp("^"+uuid+"$");
const project = new URLSearchParams(location.search).get("project") || "";
const expectedAccount = new URLSearchParams(location.search).get("account") || "";
const projectPattern = new RegExp("^/api/workspaces/"+uuid+"/projects/"+uuid+"/materials$");
const base = projectPattern.test(project) ? project.replace(/materials$/, "dossiers") : null;
const timestamp = new Intl.DateTimeFormat("vi-VN", {dateStyle:"short", timeStyle:"short", timeZone:"Asia/Ho_Chi_Minh"});
const fields = $("editor").elements;
const reviewFields = $("review").elements;

let selected = null, listAfter = null, historyAfter = null;
let accountId = null, operation = null, dirty = false, busy = false, retainedFile = null;

function notice(message = "") {
  $("notice").textContent = message;
  $("notice").hidden = !message;
}

async function api(url, payload) {
  const headers = {};
  const bound = accountId || expectedAccount;
  if (bound) headers["X-CRM-Account"] = bound;
  const options = {headers, cache:"no-store", signal:AbortSignal.timeout(9000)};
  if (payload) {
    headers["Content-Type"] = "application/json";
    Object.assign(options, {method:"POST", body:JSON.stringify(payload)});
  }
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new Error("Không thể kết nối. Hãy thử lại.");
  }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw Object.assign(new Error(problem.message || "Không thể tải hồ sơ."), {status:response.status});
  }
  return response.json().catch(() => { throw new Error("Không thể đọc kết quả. Hãy thử lại."); });
}

function canApplyConflict() {
  return operation?.phase === "conflict" && operation.latest &&
    operation.latest.id === operation.data.dossier && operation.latest.version > operation.data.version &&
    operation.latest.actions.includes(operation.data.action);
}

function controls() {
  const phase = operation?.phase;
  const recovery = Boolean(operation);
  $("workspace").setAttribute("aria-busy", String(busy));
  for (const el of $("workspace").querySelectorAll("button,input,textarea,select")) {
    el.disabled = busy || recovery;
  }
  // The title, category and due date are set when the dossier is created.
  for (const el of $("identity-fields").querySelectorAll("input,select")) el.disabled ||= Boolean(selected);
  if (dirty) {
    for (const id of ["new","reload","record-view","more","older"]) $(id).disabled = true;
    for (const button of $("list").querySelectorAll("button")) button.disabled = true;
  }
  $("discard").hidden = !dirty || recovery;
  $("retry").hidden = phase !== "unknown";
  $("refresh-saved").hidden = phase !== "saved";
  $("conflict").hidden = phase !== "conflict";
  $("latest").hidden = !operation?.data?.dossier;
  $("apply").hidden = !canApplyConflict();
  for (const id of ["retry","refresh-saved","latest","apply","drop-conflict"]) $(id).disabled = busy;
  $("retry-project").hidden = !base || !$("workspace").hidden || busy;
}

function accessDenied(error) {
  return [401,403,404].includes(error.status);
}

function clearPrivate() {
  accountId = selected = listAfter = historyAfter = operation = null;
  dirty = false;
  retainedFile = null;
  $("retained-file").replaceChildren();
  $("retained-file").hidden = true;
  $("remove-retained-file").hidden = true;
  $("workspace").hidden = true;
  $("record-view").value = "mine";
  $("editor").reset();
  $("review").reset();
  for (const id of ["detail","editor","review","more","older"]) $(id).hidden = true;
  for (const id of ["context","account","list","name","summary","events","draft-summary","review-heading",
    "current-reference","current-scope","current-evidence"]) {
    $(id).replaceChildren();
  }
}

async function work(fn) {
  if (busy) return;
  busy = true;
  controls();
  notice();
  try {
    await fn();
  } catch (error) {
    const saved = operation?.phase === "saved";
    const uncertain = operation?.wasUnknown;
    if (accessDenied(error)) {
      clearPrivate();
      if (saved) notice("Đã lưu hồ sơ. Hiện tại bạn không thể mở hồ sơ.");
      else notice(error.message + (uncertain ? " Kết quả của lần gửi trước chưa được xác nhận." : ""));
    } else if (saved) {
      notice("Đã lưu hồ sơ. Hãy tải hồ sơ đã lưu để xem kết quả.");
    } else if (operation?.phase === "unknown") {
      notice("Chưa xác nhận được kết quả. Hãy thử lại cùng lần gửi.");
    } else if (operation?.phase === "conflict") {
      notice("Chưa tải được phiên bản mới nhất. Nội dung đang sửa vẫn được giữ.");
    } else {
      notice(error.message || "Không thể kết nối. Hãy thử lại.");
    }
  } finally {
    busy = false;
    controls();
    if (operation?.phase === "unknown") $("retry").focus();
    if (operation?.phase === "saved") $("refresh-saved").focus();
    if (operation?.phase === "conflict" && !$("conflict").contains(document.activeElement)) $("conflict-heading").focus();
  }
}

function element(tag, text) {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function time(value) {
  const node = element("time", timestamp.format(new Date(value)));
  node.dateTime = value;
  return node;
}

function listUrl(after) {
  const query = new URLSearchParams();
  if ($("record-view").value === "mine") query.set("view", "mine");
  if (after) query.set("after", after);
  const search = query.toString();
  return search ? base+"?"+search : base;
}

function detailUrl(id, after) {
  const url = base+"/"+id;
  return after ? url+"?after="+encodeURIComponent(after) : url;
}

function markSelected() {
  for (const button of $("list").querySelectorAll("button")) {
    button.setAttribute("aria-current", String(button.dataset.id === selected?.id));
  }
}

function renderList(page, append = false) {
  if (typeof page.account_id !== "string" || !uuidPattern.test(page.account_id)) {
    throw new Error("Không thể xác nhận tài khoản. Hãy tải lại.");
  }
  if (expectedAccount && page.account_id !== expectedAccount) {
    throw Object.assign(new Error("Tài khoản đã thay đổi. Hãy mở lại từ danh sách dự án."), {status:403});
  }
  accountId = page.account_id;
  $("context").textContent = page.project_name;
  $("account").textContent = page.account_name;
  if (!append) $("list").replaceChildren();
  for (const row of page.items) {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.id = row.id;
    const status = element("span", states[row.state]);
    status.className = "badge";
    button.append(element("span", row.title), status);
    button.onclick = () => {
      if (dirty || operation) return;
      void work(async () => {
        await openDetail(row.id);
        $("name").focus();
      });
    };
    li.append(button);
    $("list").append(li);
  }
  if (!$("list").children.length) {
    const mine = $("record-view").value === "mine";
    $("list").append(element("li", mine ? "Bạn chưa có hồ sơ cần xử lý." : "Chưa có hồ sơ."));
  }
  listAfter = page.after;
  $("more").hidden = !listAfter;
  markSelected();
}

async function loadList(append = false) {
  renderList(await api(listUrl(append ? listAfter : null)), append);
}


async function downloadFile(dossier, revision, file) {
  const url = base+"/"+encodeURIComponent(dossier)+"/revisions/"+encodeURIComponent(revision)+"/files/"+encodeURIComponent(file.id);
  let response;
  try { response = await fetch(url, {headers:{"X-CRM-Account":accountId}, cache:"no-store", signal:AbortSignal.timeout(9000)}); }
  catch { throw new Error("Không thể tải tệp. Hãy thử lại."); }
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw Object.assign(new Error(problem.message || "Không thể tải tệp."), {status:response.status});
  }
  // Read at most the advertised limit, even if the server returns a bad response.
  if (!response.body) throw new Error("Không thể đọc tệp. Hãy thử lại.");
  const reader = response.body.getReader(), chunks = [];
  let total = 0;
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > maxFileBytes) { await reader.cancel(); throw new Error("Tệp vượt quá kích thước cho phép."); }
      chunks.push(value);
    }
  } finally { reader.releaseLock(); }
  if (total !== file.size) throw new Error("Tệp tải về không đầy đủ. Hãy thử lại.");
  const urlObject = URL.createObjectURL(new Blob(chunks, {type:"application/octet-stream"}));
  const link = document.createElement("a");
  link.href = urlObject;
  link.download = file.filename;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(urlObject), 1000);
}

async function encodeFile(file) {
  if (!file) return null;
  if (!file.size || file.size > maxFileBytes) throw new Error("Tệp phải có nội dung và không vượt quá 16 KB.");
  const ext = file.name.toLowerCase().endsWith(".txt") ? "text/plain" : file.name.toLowerCase().endsWith(".png") ? "image/png" : null;
  if (!ext) throw new Error("Chỉ hỗ trợ tệp .txt hoặc .png.");
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return {filename:file.name, media_type:ext, content:btoa(binary)};
}

function renderHistory(row, append = false) {
  if (!append) $("events").replaceChildren();
  for (const revision of row.history) {
    const li = document.createElement("li");
    const submission = element("p", "Ngày trình: ");
    submission.append(time(revision.submitted_at));
    li.append(element("strong", "Bản "+revision.revision+" · "+revision.reference), submission,
      element("p", "Phạm vi: "+revision.scope), element("p", "Minh chứng: "+revision.evidence),
      element("p", "Phiên bản quy trình duyệt: "+revision.policy_version));
    if (revision.file) {
      const file = revision.file;
      const attachment = element("p", "Tệp đính kèm: "+file.filename+" · "+file.size+" byte ");
      const button = element("button", "Tải xuống");
      button.type = "button";
      button.setAttribute("aria-label", "Tải xuống "+file.filename+" của bản "+revision.revision);
      button.onclick = () => void work(() => downloadFile(row.id, revision.revision, file));
      attachment.append(button);
      li.append(attachment);
    } else li.append(element("p", "Không có tệp đính kèm."));
    if (revision.outcome) {
      const decision = element("p", states[revision.outcome]+" · "+revision.reviewer+" · ");
      decision.append(time(revision.decided_at));
      li.append(decision, element("p", "Ý kiến: "+revision.reason));
    }
    $("events").append(li);
  }
  historyAfter = row.after;
  $("older").hidden = !historyAfter;
}

function showDetail(row) {
  selected = row;
  $("detail").hidden = !row;
  if (row) {
    $("name").textContent = row.title;
    $("summary").textContent = categories[row.category]+" · Bản "+row.revision+" · "+states[row.state]+" · Hạn "+row.due;
    for (const name of revisionFields) $("current-"+name).textContent = row[name];
    renderHistory(row);
  } else {
    for (const id of ["events","name","summary","current-reference","current-scope","current-evidence"]) $(id).replaceChildren();
    historyAfter = null;
    $("older").hidden = true;
  }
  markSelected();
}

function setForms() {
  retainedFile = null;
  $("retained-file").replaceChildren();
  $("retained-file").hidden = true;
  $("remove-retained-file").hidden = true;
  $("editor").reset();
  $("review").reset();
  dirty = false;
  const actions = selected?.actions || [];
  $("editor").hidden = Boolean(selected && !actions.includes("resubmit"));
  $("review").hidden = !actions.some(action => action === "return" || action === "approve");
  $("return").hidden = !actions.includes("return");
  $("approve").hidden = !actions.includes("approve");
  $("identity-fields").hidden = Boolean(selected);
  $("editor-heading").textContent = selected ? "Bổ sung hồ sơ" : "Lập hồ sơ mới";
  $("review-heading").textContent = selected ? "Xử lý bản "+selected.revision : "";
  $("submit").textContent = selected ? "Trình lại" : "Trình hồ sơ";
  if (actions.includes("resubmit")) {
    for (const name of revisionFields) fields[name].value = selected[name];
  }
}

async function openDetail(id) {
  showDetail(await api(detailUrl(id)));
  setForms();
}

async function reload(id) {
  if (!id) {
    await loadList();
    return;
  }
  const [page, row] = await Promise.allSettled([api(listUrl()), api(detailUrl(id))]);
  const errors = [page,row].filter(result => result.status === "rejected").map(result => result.reason);
  if (errors.length) throw errors.find(accessDenied) || errors[0];
  renderList(page.value);
  showDetail(row.value);
  setForms();
}

async function refreshSaved() {
  await reload(operation.dossier);
  operation = null;
  notice("Đã lưu hồ sơ.");
  $("name").focus();
}

async function loadOlder() {
  const row = await api(detailUrl(selected.id, historyAfter));
  if (row.version !== selected.version || row.actions.join() !== selected.actions.join()) {
    await openDetail(selected.id);
    notice("Hồ sơ đã thay đổi. Đang hiển thị phiên bản mới nhất.");
    return;
  }
  renderHistory(row, true);
}

function renderConflictDraft() {
  const {data, revision} = operation;
  const heading = data.dossier ? "Nội dung đã nhập cho bản "+revision : "Nội dung đã nhập";
  const draft = $("draft-summary");
  draft.replaceChildren(element("h3", heading));
  if (data.file) draft.append(element("p", "Tệp đính kèm: "+data.file.filename));
  if (data.reason !== undefined) draft.append(element("p", "Ý kiến: "+data.reason));
  if (data.title !== undefined) {
    draft.append(element("p", data.title+" · "+categories[data.category]+" · Hạn "+data.due));
  }
  if (data.reference !== undefined) {
    draft.append(element("p", "Mã tham chiếu: "+data.reference),
      element("p", "Phạm vi: "+data.scope), element("p", "Minh chứng: "+data.evidence));
  }
}

async function reviewConflict() {
  operation.latest = null;
  if (!operation.data.dossier) {
    notice("Mã gửi đã được dùng. Hãy kiểm tra danh sách trước khi lập hồ sơ mới.");
    return;
  }
  const row = await api(detailUrl(operation.data.dossier));
  showDetail(row);
  operation.latest = row;
  notice(canApplyConflict()
    ? "Hồ sơ đã thay đổi. Hãy xem phiên bản mới nhất trước khi dùng lại nội dung đã nhập."
    : "Lần gửi chưa được chấp nhận. Hãy kiểm tra phiên bản và thao tác được phép.");
}

function acknowledge(receipt) {
  const {data, revision} = operation;
  const nextRevision = data.action === "submit" || data.action === "resubmit" ? revision+1 : revision;
  if (!receipt || typeof receipt.id !== "string" || !uuidPattern.test(receipt.id) ||
      (data.dossier && receipt.id !== data.dossier) || receipt.state !== actionStates[data.action] ||
      receipt.version !== (data.version || 0)+1 || receipt.revision !== nextRevision) {
    throw new Error("Chưa xác nhận được kết quả.");
  }
}

async function send() {
  operation.phase = "sending";
  notice("Đang gửi hồ sơ…");
  let receipt;
  try {
    receipt = await api(base, operation.data);
    acknowledge(receipt);
  } catch (error) {
    if (accessDenied(error)) throw error;
    if (error.status === 409) {
      operation.phase = "conflict";
      $("editor").hidden = true;
      $("review").hidden = true;
      renderConflictDraft();
      await reviewConflict();
      return;
    }
    if ([400,405,413].includes(error.status) && !operation.wasUnknown) {
      operation = null;
    } else {
      operation.phase = "unknown";
      operation.wasUnknown = true;
    }
    throw error;
  }
  // The receipt confirms the mutation even when the post-write read fails.
  operation = {phase:"saved", dossier:receipt.id};
  dirty = false;
  $("editor").reset();
  $("review").reset();
  $("editor").hidden = true;
  $("review").hidden = true;
  notice("Đã lưu hồ sơ. Đang tải kết quả.");
  await refreshSaved();
}

function begin(data) {
  operation = {
    phase:"sending",
    data:Object.freeze({...data,key:crypto.randomUUID()}),
    revision:selected?.revision || 0,
    wasUnknown:false
  };
  void work(send);
}

$("editor").onsubmit = event => {
  event.preventDefault();
  const action = selected ? "resubmit" : "submit";
  if (busy || operation || event.currentTarget.hidden || (selected && !selected.actions.includes(action))) return;
  const data = Object.fromEntries(new FormData(event.currentTarget));
  const file = data.file;
  delete data.file;
  if (selected) Object.assign(data, {dossier:selected.id,version:selected.version});
  void work(async () => {
    const encoded = file?.name ? await encodeFile(file) : retainedFile;
    if (encoded) data.file = encoded;
    operation = {phase:"sending", data:Object.freeze({...data,action,key:crypto.randomUUID()}),
      revision:selected?.revision || 0, wasUnknown:false};
    await send();
  });
};

$("review").onsubmit = event => {
  event.preventDefault();
  const action = event.submitter?.value;
  if (busy || operation || event.currentTarget.hidden || !selected?.actions.includes(action)) return;
  begin({action,dossier:selected.id,version:selected.version,reason:reviewFields.reason.value});
};

$("remove-retained-file").onclick = () => {
  retainedFile = null;
  $("retained-file").replaceChildren();
  $("retained-file").hidden = true;
  $("remove-retained-file").hidden = true;
  fields.file.focus();
};

fields.file.onchange = () => {
  retainedFile = null;
  $("retained-file").replaceChildren();
  $("retained-file").hidden = true;
  $("remove-retained-file").hidden = true;
};

for (const form of [$("editor"),$("review")]) {
  form.oninput = () => {
    dirty = true;
    controls();
  };
}

$("discard").onclick = () => {
  setForms();
  controls();
};

$("new").onclick = () => {
  showDetail(null);
  setForms();
  controls();
  fields.title.focus();
};

$("record-view").onchange = () => void work(async () => {
  $("list").replaceChildren();
  listAfter = null;
  $("more").hidden = true;
  await loadList();
});

$("reload").onclick = () => void work(() => reload(selected?.id));
$("more").onclick = () => void work(() => loadList(true));
$("older").onclick = () => void work(loadOlder);
$("retry").onclick = () => void work(send);
$("refresh-saved").onclick = () => void work(refreshSaved);
$("latest").onclick = () => void work(reviewConflict);

$("apply").onclick = () => {
  if (busy || !canApplyConflict()) return;
  const {data} = operation;
  operation = null;
  $("draft-summary").replaceChildren();
  setForms();
  if (data.action === "resubmit") {
    for (const name of revisionFields) fields[name].value = data[name];
    retainedFile = data.file || null;
    if (retainedFile) {
      $("retained-file").textContent = "Tệp đã giữ: "+retainedFile.filename+". Chọn tệp khác để thay thế.";
      $("retained-file").hidden = false;
      $("remove-retained-file").hidden = false;
    }
  } else {
    reviewFields.reason.value = data.reason;
  }
  dirty = true;
  controls();
  (data.action === "resubmit" ? fields.reference : reviewFields.reason).focus();
  notice("Đã điền lại nội dung. Kiểm tra phiên bản trước khi gửi.");
};

$("drop-conflict").onclick = () => void work(async () => {
  if (operation.data.dossier) {
    await openDetail(operation.data.dossier);
  } else {
    await loadList();
    showDetail(null);
    setForms();
  }
  operation = null;
  $("draft-summary").replaceChildren();
  notice("Đã bỏ nội dung đang sửa.");
});

async function openProject() {
  if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư.");
  notice("Đang tải danh sách hồ sơ…");
  await loadList();
  setForms();
  $("workspace").hidden = false;
  notice();
}

$("retry-project").onclick = () => void work(openProject);
void work(openProject);
