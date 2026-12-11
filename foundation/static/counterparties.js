"use strict";
const $=id=>document.getElementById(id);
const project=new URLSearchParams(location.search).get("project") || "";
const base=/^\/api\/workspaces\/[0-9a-f-]{36}\/projects\/[0-9a-f-]{36}\/materials$/.test(project)
  ? project.replace(/materials$/, "counterparties") : null;
const agreementsBase=base ? base.replace(/counterparties$/, "agreements") : null;
let accountId=null, busy=false, after=null, agreementsAfter=null;
let counterparties=[], agreements=[], revising=null;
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
function contactLine(contact) {
  const parts=[contact.name,contact.position,contact.phone,contact.email].filter(Boolean);
  return parts.join(" · ");
}
function counterpartyRow(item) {
  const li=el("li","");
  li.append(el("strong",`${item.name} · ${item.role}`));
  if (item.tax_code) li.append(el("span",` · MST ${item.tax_code}`));
  for (const contact of item.contacts) li.append(el("p",contactLine(contact)));
  return li;
}
function agreementRow(item) {
  const li=el("li","");
  li.append(el("strong",`${item.code} · ${item.title} · ${item.kind==="owner" ? "Chủ đầu tư" : "Giao khoán"} · ${item.organization_name}`));
  for (const line of item.lines) {
    li.append(el("p",`${line.boq_code} — ${line.boq_name}: ${line.quantity} ${line.unit} × ${line.rate_vnd} VND · v${line.version}`));
    const history=el("ul","");
    for (const version of line.history) {
      history.append(el("li",`v${version.version}: ${version.quantity} ${version.unit} × ${version.rate_vnd} VND`+
        (version.reason ? ` · ${version.reason}` : "")+` · ${version.actor}`));
    }
    li.append(history);
    const edit=el("button","Sửa dòng");
    edit.type="button";
    edit.onclick=()=>{ revising={agreement:item,line}; $("revise-target").textContent=`${item.code} ${line.boq_code}`;
      $("revise-quantity").value=line.quantity; $("revise-rate").value=line.rate_vnd;
      $("revise-reason").value=""; $("revise-form").hidden=false; $("revise-reason").focus(); };
    li.append(edit);
  }
  return li;
}
function fillCounterpartySelect() {
  const select=$("agreement-counterparty"); const previous=select.value;
  select.replaceChildren(...counterparties.map(item=>{
    const option=el("option",`${item.name} · ${item.role}`); option.value=item.counterparty_id; return option;
  }));
  if (previous) select.value=previous;
}
function renderCounterparties(result,append) {
  if (append) counterparties.push(...result.items); else counterparties=result.items;
  if (append) for (const item of result.items) $("counterparties").append(counterpartyRow(item));
  else $("counterparties").replaceChildren(...counterparties.map(counterpartyRow));
  after=result.after; $("more-counterparties").hidden=!after; fillCounterpartySelect();
}
function renderAgreements(result,append) {
  if (!append) agreements=result.items; else agreements.push(...result.items);
  if (!append) $("agreements").replaceChildren(...agreements.map(agreementRow));
  else for (const item of result.items) $("agreements").append(agreementRow(item));
  agreementsAfter=result.after; $("more-agreements").hidden=!agreementsAfter;
}
async function load(more=false) {
  const cp=await api(base+(more && after ? `?after=${encodeURIComponent(after)}` : ""));
  if (typeof cp.account_id!=="string" || (accountId && cp.account_id!==accountId)) {
    throw Object.assign(new Error("Phiên đăng nhập đã thay đổi. Hãy chọn lại dự án."),{status:403});
  }
  accountId=cp.account_id; $("context").textContent=cp.project_name; $("account").textContent=cp.account_name;
  $("workspace").hidden=false;
  renderCounterparties(cp,more);
  if (!more) {
    const ag=await api(agreementsBase);
    if (ag.account_id!==accountId) throw Object.assign(new Error("Phiên đăng nhập đã thay đổi."),{status:403});
    renderAgreements(ag,false);
  }
}
async function loadMoreAgreements() {
  const ag=await api(agreementsBase+(agreementsAfter ? `?after=${encodeURIComponent(agreementsAfter)}` : ""));
  renderAgreements(ag,true);
}
$("reload").onclick=()=>run(()=>load(false));
$("more-counterparties").onclick=()=>run(()=>load(true));
$("more-agreements").onclick=()=>run(loadMoreAgreements);
$("revise-cancel").onclick=()=>{ revising=null; $("revise-form").hidden=true; };
$("counterparty-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  await api(base,"POST",{action:"counterparty",key:crypto.randomUUID(),
    role:$("counterparty-role").value,name:$("counterparty-name").value,
    tax_code:$("counterparty-tax").value || null,
    contacts:[{name:$("contact-name").value,position:$("contact-position").value || null,
      phone:$("contact-phone").value || null,email:$("contact-email").value || null}]});
  event.target.reset(); await load(false);
});
$("agreement-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  await api(agreementsBase,"POST",{action:"agreement",key:crypto.randomUUID(),
    counterparty_id:$("agreement-counterparty").value,kind:$("agreement-kind").value,
    code:$("agreement-code").value,title:$("agreement-title").value,
    lines:[{boq_version:Number($("line-boq-version").value),boq_item_id:$("line-boq-item").value,
      quantity:$("line-quantity").value,unit:$("line-unit").value,rate_vnd:$("line-rate").value}]});
  event.target.reset(); await load(false);
});
$("revise-form").onsubmit=event=>run(async()=>{
  event.preventDefault();
  if (!revising) return;
  await api(agreementsBase,"POST",{action:"revise",key:crypto.randomUUID(),
    agreement_id:revising.agreement.id,line_id:revising.line.line_id,
    expected_version:revising.line.version,quantity:$("revise-quantity").value,
    unit:revising.line.unit,rate_vnd:$("revise-rate").value,reason:$("revise-reason").value});
  revising=null; $("revise-form").hidden=true; await load(false);
});
async function start() { if (!base) throw new Error("Hãy chọn dự án tại màn hình đề xuất mua vật tư."); await load(false); }
void run(start);
