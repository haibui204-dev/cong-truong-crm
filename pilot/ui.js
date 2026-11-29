"use strict";
const $=id=>document.getElementById(id);
const states={todo:"Chưa bắt đầu",doing:"Đang thực hiện",blocked:"Có vướng mắc",done:"Hoàn tất"};
const timeVN=new Intl.DateTimeFormat("vi-VN",{dateStyle:"short",timeStyle:"short",timeZone:"Asia/Ho_Chi_Minh"});
let identity=null,projects=[],generation=0,sessionGeneration=0,inboxRows=[],activeSection="inbox-box";
let viewProject=null,openedProposal=null;
const pendingForms=new WeakSet(),drafts=new Map();
function el(tag,text){const e=document.createElement(tag);e.textContent=text;return e;}
function notice(text=""){ $("notice").textContent=text; }
function rememberDrafts(scope=$("desk")){
 for(const form of scope.querySelectorAll("form[data-draft-key]")){
  const key=form.dataset.draftKey;
  if(pendingForms.has(form)){drafts.delete(key);continue;}
  const values=[...form.querySelectorAll("input[name],textarea[name],select[name]")]
   .filter(input=>!["password","file","hidden"].includes(input.type))
   .map(input=>({name:input.name,value:input.value}));
  drafts.set(key,{values,open:form.closest("details")?.open});
 }
}
function restoreDrafts(scope=$("desk")){
 for(const form of scope.querySelectorAll("form[data-draft-key]")){
  const key=form.dataset.draftKey,draft=drafts.get(key);
  if(!draft)continue;
  for(const {name,value} of draft.values){
   const input=form.elements.namedItem(name);
   if(input&&"value" in input&&!["password","file","hidden"].includes(input.type))input.value=value;
  }
  const details=form.closest("details");
  if(details&&draft.open!==undefined)details.open=draft.open;
 }
 // Keep other record/version drafts until the project or session changes.
 // Selecting another detail must not discard the unfinished previous record.
}
function loadState(text="",retry=false){
 if($("load-state")){$("load-state").textContent=text;$("load-state").hidden=!text;}
 if($("retry-load"))$("retry-load").hidden=!retry;
 $("desk").setAttribute("aria-busy",String(Boolean(text)&&!retry));
}
function showError(error){
 if(error.stale)return;
 if(error.status===401&&error.path!=="/api/login"){loggedOut();notice("Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.");}
 else notice(error.message||"Không thể hoàn tất thao tác. Hãy thử lại.");
}
async function api(path,method="GET",body){
 const session=sessionGeneration,view=generation;
 try{
  let r;
  try{r=await fetch(path,{method,credentials:"same-origin",...(body===undefined?{}:{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})});}
  catch(_){throw new Error("Không kết nối được với máy chủ. Kiểm tra kết nối rồi thử lại.");}
  let payload;
  try{payload=await r.json();}
  catch(_){const e=new Error("Máy chủ trả về dữ liệu không hợp lệ. Hãy thử lại.");e.status=r.status;throw e;}
  if(!r.ok){const e=new Error(payload.error||"Không thể hoàn tất thao tác.");e.status=r.status;throw e;}
  return payload;
 }catch(error){error.path=path;error.stale=session!==sessionGeneration||view!==generation;throw error;}
}
async function work(e,fn){
 const buttons=e.type==="submit"?[...e.target.querySelectorAll("button")]:[e.currentTarget];
 const session=sessionGeneration,isLogin=e.target.id==="login-form",form=e.type==="submit"?e.target:null;
 if(form)pendingForms.add(form);
 e.preventDefault();notice();buttons.forEach(b=>{b.disabled=true;});
 try{await fn();}catch(err){if(isLogin||session===sessionGeneration)showError(err);}
 finally{buttons.forEach(b=>{b.disabled=false;});if(form)pendingForms.delete(form);}
}
function loggedOut(){
 generation++;sessionGeneration++;identity=null;projects=[];inboxRows=[];activeSection="inbox-box";
 viewProject=null;openedProposal=null;drafts.clear();
 $("desk").hidden=true;$("login").hidden=false;
 $("identity").textContent="";$("project").replaceChildren();
 $("assign-form").reset();$("assign").hidden=true;$("audit-box").hidden=true;
 if($("inbox-search"))$("inbox-search").value="";
 if($("inbox-filter"))$("inbox-filter").value="all";
 if($("project-role"))$("project-role").textContent="";
 loadState();syncNavigation();
 $("tasks").replaceChildren();$("audit").replaceChildren();clearProposals();clearFinance();clearOffice();
}
async function login(user){
 identity=user;sessionGeneration++;const mine=++generation;
 $("login").hidden=true;$("desk").hidden=false;
 $("identity").textContent=user.name;
 loadState("Đang tải công trường…");
 try{
  const accessible=await api("/api/projects");
  if(mine!==generation)return;
  projects=accessible;
  $("project").replaceChildren(...projects.map(p=>new Option(p.name,p.id)));
 }catch(error){
  if(mine!==generation)return;
  loadState("Chưa tải được danh sách công trường.",true);showError(error);return;
 }
 await render().catch(showError);
}
function taskCard(task,role){
 const article=el("article","");article.className="task";article.id="task-"+task.id;
 const status=el("span",states[task.status]);status.className="task-status status-"+task.status;
 article.append(el("h3",task.title),status,el("p",`Hạn: ${task.due} · ${task.assignee}`),
   el("p","Phạm vi: "+task.scope),el("p","Hoàn thành khi: "+task.acceptance));
 if(role==="manager"||(task.assignee===identity.user&&task.status!=="done")){
  const form=el("form",""),label=el("label","Trạng thái"),choice=el("select",""),button=el("button","Cập nhật");
  form.dataset.draftKey=`task:${task.id}:${task.version}`;choice.name="status";
  choice.setAttribute("aria-label","Trạng thái");
  choice.replaceChildren(...Object.entries(states).map(([key,value])=>new Option(value,key,false,key===task.status)));
  label.append(choice);form.append(label,button);article.append(form);
  form.addEventListener("submit",e=>work(e,async()=>{
   const active=generation;
   try{await api("/api/tasks/"+task.id,"PATCH",{status:choice.value,version:task.version});if(active!==generation)return;if(await render())notice("Đã cập nhật.");}
   catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
  }));
 }
 return article;
}
async function render(selectedProposal){
 const request=++generation,project=projects.find(p=>p.id===$("project").value);
 const sameProject=viewProject===project?.id;
 if(sameProject)rememberDrafts();
 else{drafts.clear();openedProposal=null;$("assign-form").reset();}
 const proposalToOpen=selectedProposal||(sameProject?openedProposal:null);
 viewProject=project?.id||null;
 $("assign-form").dataset.draftKey="assign:"+viewProject;
 $("assign").hidden=true;$("audit-box").hidden=true;$("tasks").replaceChildren();$("audit").replaceChildren();
 clearProposals();clearFinance();clearOffice();
 if(!project){
  loadState();syncNavigation("inbox-box");$("tasks").replaceChildren(el("p","Bạn chưa được phân công vào công trường nào."));return;
 }
 loadState("Đang tải dữ liệu công trường…");
 if($("project-role"))$("project-role").textContent=project.role==="manager"?"Quản lý dự án":"Thành viên dự án";
 const path="/api/projects/"+project.id;
 const manager=project.role==="manager";
 let data;
 try{data=await Promise.all([api(path+"/tasks"),manager?api(path+"/members"):[],manager?api(path+"/audit"):[],api(path+"/proposals"),manager?api(path+"/finance"):null,manager?api(path+"/suppliers"):[],api(path+"/travel"),api(path+"/correspondence"),api("/api/inbox"),manager?api(path+"/intake-samples"):[],api(path+"/payment-cases"),api(path+"/technical"),api(path+"/commercial"),api(path+"/acceptance-options")]);}
 catch(error){
  if(request!==generation)return;
  loadState("Chưa tải được dữ liệu. Bạn có thể thử lại.",true);throw error;
 }
 if(request!==generation)return;
 const [tasks,members,audit,proposals,finance,suppliers,travel,correspondence,inbox,intake,cases,technical,commercial,acceptance]=data;
 loadState();
 $("tasks").replaceChildren(...(tasks.length?tasks.map(t=>taskCard(t,project.role)):[el("p","Chưa có công việc.")]));
 if(manager){
  $("assign").hidden=false;$("audit-box").hidden=false;
  $("assign-form").elements.assignee.replaceChildren(...members.map(m=>new Option(m.name,m.user)));
  $("audit").replaceChildren(...audit.map(a=>el("li",[
    a.actor, a.action==="assigned"?"giao việc":"đổi trạng thái",
    a.old_status?states[a.old_status]+" → "+states[a.new_status]:states[a.new_status],
    "v"+a.version,timeVN.format(a.at*1000)
  ].join(" · "))));
 }
 renderProposals(proposals,project);
 if(manager)renderFinance(finance,suppliers,project);
 renderOffice(travel,correspondence,project,members);renderInbox(inbox);renderIntake(intake);renderCases(cases,project);renderTechnical(technical,project);renderCommercial(commercial,acceptance,project);
 syncNavigation(selectedProposal?"proposals-box":undefined);
 if(proposalToOpen&&proposals.some(p=>p.id===proposalToOpen))await openProposal(proposalToOpen,project,false);
 else openedProposal=null;
 if(request===generation)restoreDrafts();
 return request===generation;
}
const proposalStates={draft:"Nháp",submitted:"Chờ duyệt",returned:"Trả bổ sung",approved:"Đã duyệt"};
const vnd=new Intl.NumberFormat("vi-VN",{style:"currency",currency:"VND"});
let detailGeneration=0;
function clearProposals(){
 detailGeneration++;
 $("proposals-box").hidden=true;
 for(const id of ["proposal-new","proposal-list","proposal-detail"])$(id).replaceChildren();
}
function field(form,title,name,tag,value,limit){
 const label=el("label",title),input=el(tag,"");
 input.name=name;input.required=true;
 if(name==="amount_vnd"){
  input.type="number";input.min="1";input.max="999999999999";input.step="1";input.inputMode="numeric";
 }else{input.maxLength=limit;}
 if(value!==undefined)input.value=value;
 label.append(input);form.append(label);return input;
}
function proposalForm(project,proposal){
 const form=el("form","");
 form.dataset.draftKey=`proposal:${project.id}:${proposal?.id||"new"}:${proposal?.version||0}`;
 field(form,"Tên đề xuất","title","input",proposal?.title,150);
 field(form,"Nhu cầu và căn cứ","justification","textarea",proposal?.justification,2000);
 field(form,"Số tiền dự kiến (đồng)","amount_vnd","input",proposal?.amount_vnd);
 const save=el("button",proposal?"Lưu nội dung":"Tạo bản nháp");save.value="save";form.append(save);
 if(proposal){
  const send=el("button","Gửi duyệt");send.value="submit";form.append(send);
 }
 form.addEventListener("submit",e=>work(e,async()=>{
  const data=Object.fromEntries(new FormData(form));
  data.amount_vnd=Number(data.amount_vnd);
  const applicable=generation, action=e.submitter?.value||"save";
  try{
   const next=proposal
    ?await api("/api/proposals/"+proposal.id,"PATCH",{...data,action,version:proposal.version})
    :await api("/api/projects/"+project.id+"/proposals","POST",data);
   if(applicable!==generation)return;
   $("proposal-new").parentElement.open=false;
   if(await render(next.id))notice(action==="submit"?"Đã gửi quản lý duyệt.":"Đã lưu.");
  }catch(err){if(err.status===409&&applicable===generation&&!(await render(proposal?.id)))return;throw err;}
 }));
 return form;
}
function renderProposals(proposals,project){
 $("proposals-box").hidden=false;
 $("proposal-new").parentElement.open=false;
 $("proposal-new").replaceChildren(proposalForm(project));
 const list=el("ul","");
 for(const p of proposals){
  const li=el("li",""),btn=el("button",p.title+" · "+proposalStates[p.state]);
  btn.type="button";
  btn.addEventListener("click",e=>work(e,()=>openProposal(p.id,project)));
  li.append(btn);list.append(li);
 }
 $("proposal-list").replaceChildren(proposals.length?list:el("p","Chưa có đề xuất trong phạm vi của bạn."));
}
async function openProposal(id,project,reveal=true){
 if(reveal)syncNavigation("proposals-box");
 const request=++detailGeneration, active=generation;
 rememberDrafts($("proposal-detail"));
 $("proposal-detail").replaceChildren(el("p","Đang tải đề xuất…"));
 let p;
 try{p=await api("/api/proposals/"+id);}
 catch(err){
  if(request!==detailGeneration||active!==generation)return;
  $("proposal-detail").replaceChildren();
  throw err;
 }
 if(request!==detailGeneration||active!==generation)return;
 openedProposal=id;
 const box=el("article","");box.className="task";
 box.append(el("h3",p.title),el("p",proposalStates[p.state]+" · Người lập: "+p.author),
  el("p",p.justification),el("p",vnd.format(p.amount_vnd)));
 const author=p.author===identity.user;
 if(author&&(p.state==="draft"||p.state==="returned"))box.append(proposalForm(project,p));
 if(project.role==="manager"&&!author&&p.state==="submitted"){
  const form=el("form","");
  form.dataset.draftKey=`proposal-decision:${p.id}:${p.version}`;
  const reason=field(form,"Lý do quyết định (bắt buộc)","reason","textarea",undefined,1000);
  for(const [value,label] of [["return","Trả bổ sung"],["approve","Duyệt đề xuất"]]){
   const btn=el("button",label);btn.value=value;form.append(btn);
  }
  form.addEventListener("submit",e=>work(e,async()=>{
   const action=e.submitter?.value;
   if(!action)return;
   try{
    await api("/api/proposals/"+id,"PATCH",{action,reason:reason.value,version:p.version});
    if(active!==generation)return;
    if(await render(id))notice(action==="approve"?"Đã ghi nhận quyết định duyệt.":"Đã trả bổ sung.");
   }catch(err){if(err.status===409&&active===generation&&!(await render(id)))return;throw err;}
  }));
  box.append(form);
 }
 if(p.history.length){
  box.append(el("h4","Các bản đã trình"));
  for(const entry of p.history){
   const item=el("details","");item.open=entry.revision===p.revision;
   item.append(el("summary","Bản "+entry.revision+" · "+timeVN.format(entry.submitted_at*1000)),
    el("p",entry.title+" · "+vnd.format(entry.amount_vnd)),el("p",entry.justification));
   if(entry.outcome)item.append(el("p",proposalStates[entry.outcome]+" · "+entry.reviewer+" · "+
    timeVN.format(entry.decided_at*1000)+": "+entry.reason));
   box.append(item);
  }
 }
 $("proposal-detail").replaceChildren(box);
 restoreDrafts($("proposal-detail"));
}
function clearFinance(){
 $("finance-box").hidden=true;
 $("finance").replaceChildren();
}
function selectField(form,title,name,options){
 const label=el("label",title),select=el("select","");
 select.name=name;select.required=true;select.setAttribute("aria-label",title);
 const blank=new Option("Chọn…","",true,true);blank.disabled=true;
 select.replaceChildren(blank,...options);
 label.append(select);form.append(label);return select;
}
function recordForm(label,submitLabel,path,encode,fields,message="Đã lưu vào sổ đối soát thử."){
 const details=el("details",""),form=el("form","");
 form.dataset.draftKey=`record:${path}:${submitLabel}`;
 fields(form);
 form.append(el("button",submitLabel));
 details.append(el("summary",label),form);
 form.addEventListener("submit",e=>work(e,async()=>{
  const active=generation;
  const data=encode(Object.fromEntries(new FormData(form)));
  try{
   await api(path,"POST",data);
   if(active!==generation)return;
   if(await render())notice(message);
  }catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
 }));
 return details;
}
function renderFinance(data,suppliers,project){
 $("finance-box").hidden=false;
 const root=$("finance"),path="/api/projects/"+project.id;
 root.append(recordForm("Thêm nhà cung cấp","Lưu nhà cung cấp",path+"/suppliers",x=>x,
  form=>field(form,"Nhà cung cấp mẫu","name","input",undefined,150)));
 if(data.eligible.length&&suppliers.length){
  root.append(recordForm("Ghi nghĩa vụ theo bản được duyệt","Ghi nhận nghĩa vụ",path+"/finance",
   x=>({proposal:x.proposal,supplier:x.supplier,revision:data.eligible.find(r=>r.id===x.proposal).revision}),
   form=>{
    selectField(form,"Bản duyệt","proposal",data.eligible.map(r=>new Option(
     r.title+" · Bản "+r.revision+" · "+vnd.format(r.amount_vnd),r.id)));
    selectField(form,"Nhà cung cấp","supplier",suppliers.map(s=>new Option(s.name,s.id)));
   }));
 } else if(data.eligible.length){
  root.append(el("p","Thêm nhà cung cấp trước khi ghi nghĩa vụ."));
 }
 if(!data.obligations.length)root.append(el("p","Chưa ghi nhận nghĩa vụ nào."));
 for(const row of data.obligations){
  const article=el("article","");article.className="task";
  article.append(el("h3",row.title),el("p",row.supplier_name+" · Bản "+row.revision),
   el("p","Nghĩa vụ: "+vnd.format(row.amount_vnd)),
   el("p","Đã ghi thực chi: "+vnd.format(row.paid_vnd)),
   el("p","Còn phải trả: "+vnd.format(row.balance_vnd)));
  const vouchers=data.vouchers.filter(v=>v.obligation===row.id);
  if(vouchers.length){
   const list=el("ul","");
   for(const p of vouchers)list.append(el("li",p.voucher+" · "+vnd.format(p.amount_vnd)+" · "+p.actor+
    " · "+timeVN.format(p.at*1000)));
   article.append(el("h4","Chứng từ đã ghi"),list);
  }
  if(row.balance_vnd>0)article.append(recordForm("Ghi thực chi theo chứng từ","Ghi nhận thực chi",
   path+"/finance/"+row.id+"/payments",x=>({...x,amount_vnd:Number(x.amount_vnd)}),form=>{
    field(form,"Mã chứng từ thử","voucher","input",undefined,64);
    const amount=field(form,"Số thực chi (đồng)","amount_vnd","input");
    amount.max=String(row.balance_vnd);
   }));
  root.append(article);
 }
}
function clearOffice(){
 $("office-box").hidden=true;
 $("office").replaceChildren();
 $("inbox").replaceChildren();
 inboxRows=[];
 for(const id of ["metric-total","metric-overdue","metric-today"])if($(id))$(id).textContent="—";
 if($("inbox-count"))$("inbox-count").textContent="";
 $("commercial-box").hidden=true;
 $("commercial").replaceChildren();
 $("technical-box").hidden=true;
 $("technical").replaceChildren();
 $("payment-cases-box").hidden=true;
 $("payment-cases").replaceChildren();
 $("intake-box").hidden=true;
 $("intake-samples").replaceChildren();
}
const caseStates={technical_review:"Chờ rà soát kỹ thuật",finance_review:"Chờ kiểm tra tài chính",
 approval:"Chờ phê duyệt",approved:"Đã phê duyệt, chưa hoàn thành",completed:"Hoàn thành",
 returned:"Trả bổ sung",rejected:"Đã từ chối",cancelled:"Đã hủy"};
const stepLabels={technical_review:"Xác nhận rà soát kỹ thuật",finance_review:"Xác nhận kiểm tra tài chính",
 approval:"Phê duyệt hồ sơ",approved:"Xác nhận hoàn thành"};
function renderCases(rows,project){
 const root=$("payment-cases"),prefix="/api/projects/"+project.id;
 $("payment-cases-box").hidden=false;
 root.append(recordForm("Lập hồ sơ thanh toán mẫu","Gửi rà soát kỹ thuật",prefix+"/payment-cases",x=>x,form=>{
  field(form,"Tên hồ sơ mẫu","title","input",undefined,150);
  field(form,"Mã hóa đơn thử (MAU-…)","invoice_ref","input",undefined,48);
  field(form,"Mã kỳ thử (MAU-…)","period_ref","input",undefined,48);
  datedField(form,"Hạn hồ sơ");
 },"Đã gửi hồ sơ thanh toán mẫu."));
 for(const item of rows){
  const card=el("article","");card.className="task";card.id="payment_case-"+item.id;
  card.append(el("h3",item.title),el("p",caseStates[item.state]),el("p",item.due+" · "+item.invoice_ref+" · "+item.period_ref));
  if(item.actions.length){
   const form=el("form","");
   form.dataset.draftKey=`payment-case:${item.id}:${item.version}`;
   const reason=field(form,"Căn cứ xử lý","reason","textarea",undefined,1000);
   const labels={advance:stepLabels[item.state],return:"Trả bổ sung hồ sơ",reject:"Từ chối hồ sơ",cancel:"Hủy hồ sơ mẫu"};
   for(const action of item.actions){const b=el("button",labels[action]);b.value=action;form.append(b);}
   form.addEventListener("submit",e=>work(e,async()=>{
    if(!e.submitter)return;
    const active=generation;
    try{
     await api("/api/payment-cases/"+item.id,"PATCH",{action:e.submitter.value,version:item.version,reason:reason.value});
     if(active!==generation)return;
     if(await render())notice("Đã ghi nhận bước xử lý.");
    }catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
   }));
   card.append(form);
  }
  const log=el("details",""),list=el("ol","");
  for(const e of item.history)list.append(el("li",caseStates[e.new_state]+" · "+e.actor+" · "+
   timeVN.format(e.at*1000)+": "+e.reason));
  log.append(el("summary","Nhật ký luồng thanh toán"),list);card.append(log);root.append(card);
 }
}
const technicalLabels={drawing:"Bản vẽ",inspection:"Kiểm tra hiện trường",acceptance:"Nghiệm thu",handover:"Bàn giao"};
function technicalFields(form,latest={}){
 field(form,"Mã bản kỹ thuật thử (MAU-…)","reference","input",latest.reference,48);
 field(form,"Phạm vi kỹ thuật","scope","textarea",latest.scope,1500);
 field(form,"Bằng chứng mô phỏng","evidence","textarea",latest.evidence,1500);
}
function renderTechnical(items,project){
 const root=$("technical");
 $("technical-box").hidden=false;
 root.append(recordForm("Lập hồ sơ kỹ thuật","Trình hồ sơ kỹ thuật","/api/projects/"+project.id+"/technical",x=>x,form=>{
  field(form,"Tên hồ sơ kỹ thuật","title","input",undefined,150);
  selectField(form,"Loại hồ sơ kỹ thuật","category",Object.entries(technicalLabels).map(([k,v])=>new Option(v,k)));
  datedField(form,"Hạn hồ sơ kỹ thuật");
  technicalFields(form);
 },"Đã trình hồ sơ kỹ thuật."));
 for(const item of items){
  const card=el("article","");card.className="task";card.id="technical-"+item.id;
  card.append(el("h3",item.title),el("p",technicalLabels[item.category]+" · "+item.due+" · "+proposalStates[item.state]));
  if(item.actions.length){
   const form=el("form","");
   form.dataset.draftKey=`technical:${item.id}:${item.version}`;
   if(item.actions.includes("resubmit"))technicalFields(form,item.history[0]);
   else field(form,"Lý do xét kỹ thuật","reason","textarea",undefined,1000);
   const labels={resubmit:"Trình lại hồ sơ kỹ thuật",return:"Trả bổ sung kỹ thuật",approve:"Duyệt hồ sơ kỹ thuật"};
   for(const action of item.actions){const button=el("button",labels[action]);button.value=action;form.append(button);}
   form.addEventListener("submit",e=>work(e,async()=>{
    if(!e.submitter)return;
    const active=generation;
    const action=e.submitter.value;
    const values=Object.fromEntries(new FormData(form));
    try{
     await api("/api/technical/"+item.id,"PATCH",{...values,action,version:item.version});
     if(active!==generation)return;
     if(await render())notice("Đã cập nhật hồ sơ kỹ thuật.");
    }catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
   }));
   card.append(form);
  }
  for(const v of item.history){
   const snapshot=el("details","");
   snapshot.open=v.revision===item.revision;
   snapshot.append(el("summary","Bản "+v.revision+" · "+v.reference),
    el("p",v.scope),el("p",v.evidence),el("p","Trình lúc "+timeVN.format(v.submitted_at*1000)));
   if(v.outcome)snapshot.append(el("p",proposalStates[v.outcome]+" · "+v.reviewer+" · "+
    timeVN.format(v.decided_at*1000)+": "+v.reason));
   card.append(snapshot);
  }
  root.append(card);
 }
}
const commercialKind={contract:"Hợp đồng/dự toán",advance:"Tạm ứng",settlement:"Quyết toán/hóa đơn"};
function commercialState(kind,state){
 if(state==="review")return kind==="contract"?"Chờ quản lý rà soát":"Chờ kiểm tra tài chính";
 if(state==="approved")return kind==="contract"?"Đã duyệt nội bộ":kind==="advance"?"Đã duyệt nội bộ · Cần đối soát":"Đã duyệt nội bộ · Chờ xác nhận";
 if(state==="completed")return kind==="advance"?"Đã xác nhận đối soát hồ sơ":"Đã hoàn tất xét hồ sơ";
 return {approval:"Chờ duyệt nội bộ",returned:"Trả bổ sung"}[state];
}
function commercialAmount(form,label,name,value,required=true){
 const input=field(form,label,name,"input",value,12);
 input.type="number";input.min=1;input.max=999999999999;input.step=1;input.required=required;
}
function commercialFields(form,kind,options,current={}){
 field(form,"Mã phiên bản thử","reference","input",current.reference,48);
 field(form,kind==="contract"?"Phạm vi và điều khoản mẫu":kind==="advance"?"Mục đích tạm ứng mẫu":"Căn cứ quyết toán mẫu",
  "content","textarea",current.content,1500);
 if(kind==="contract")return;
 field(form,"Mã kỳ hoặc mốc thử","period","input",current.period,48);
 commercialAmount(form,kind==="advance"?"Giá trị tạm ứng mẫu":"Giá trị hóa đơn gốc mẫu","amount_vnd",current.amount_vnd);
 if(kind==="settlement"){
  const select=selectField(form,"Bản nghiệm thu đã duyệt","technical",
   options.map(v=>new Option(v.title+" · Bản "+v.revision+" · "+v.reference,v.id+":"+v.revision)));
  if(current.acceptance)select.value=current.acceptance.id+":"+current.acceptance.revision;
  const id=field(form,"Mã hóa đơn thay thế thử","replacement_ref","input",current.replacement_ref,48);
  id.required=false;
  field(form,"Mã hóa đơn gốc thử","invoice_ref","input",current.invoice_ref,48);
  commercialAmount(form,"Giá trị hóa đơn thay thế mẫu","replacement_amount",current.replacement_amount,false);
 }
}
function commercialWire(data){
 if("amount_vnd" in data)data.amount_vnd=Number(data.amount_vnd);
 if(data.replacement_amount)data.replacement_amount=Number(data.replacement_amount);
 if(data.technical){
  const [id,revision]=data.technical.split(":");data.technical_id=id;data.technical_revision=Number(revision);
  delete data.technical;
 }
 return data;
}
function renderCommercial(items,options,project){
 const root=$("commercial"),base="/api/projects/"+project.id+"/commercial";
 $("commercial-box").hidden=false;
 for(const [kind,label] of Object.entries(commercialKind)){
  if(kind==="settlement"&&!options.length){root.append(el("p","Cần bản nghiệm thu đã duyệt để trình quyết toán/hóa đơn."));continue;}
  root.append(recordForm("Lập "+label,"Trình "+label,base,x=>commercialWire({...x,kind}),form=>{
   field(form,"Tên hồ sơ "+label.toLowerCase()+" mẫu","title","input",undefined,150);
   field(form,kind==="contract"?"Mã hợp đồng gốc thử":"Mã căn cứ gốc thử","basis","input",undefined,48);
   datedField(form,"Hạn hồ sơ mẫu");
   commercialFields(form,kind,options);
  },"Đã trình hồ sơ mẫu."));
 }
 for(const item of items){
  const card=el("article","");card.className="task";card.id=item.kind+"-"+item.id;
  card.append(el("h3",item.title),el("p",commercialKind[item.kind]+" · "+item.due),
   el("p","Căn cứ gốc: "+item.basis),el("p",commercialState(item.kind,item.state)));
  if(item.actions.length){
   const form=el("form","");
   form.dataset.draftKey=`commercial:${item.id}:${item.version}`;
   if(item.actions.includes("resubmit"))commercialFields(form,item.kind,options,item.history[0]);
   else field(form,"Ý kiến xử lý nội bộ","reason","textarea",undefined,1000);
   const labels={resubmit:"Trình lại bản mẫu",return:"Trả bổ sung bản mẫu",review:"Xác nhận kiểm tra tài chính",
    approve:"Duyệt bản mẫu nội bộ",complete:"Xác nhận hoàn tất hồ sơ mẫu"};
   for(const action of item.actions){const button=el("button",labels[action]);button.value=action;form.append(button);}
   form.addEventListener("submit",e=>work(e,async()=>{
    if(!e.submitter)return;
    const active=generation;
    const data=commercialWire(Object.fromEntries(new FormData(form)));
    try{
     await api("/api/commercial/"+item.id,"PATCH",{...data,version:item.version,action:e.submitter.value});
     if(active!==generation)return;
     if(await render())notice("Đã cập nhật hồ sơ mẫu.");
    }catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
   }));
   card.append(form);
  }
  for(const v of item.history){
   const d=el("details","");d.open=v.revision===item.revision;
   d.append(el("summary","Bản "+v.revision+" · "+v.reference),el("p",v.content));
   if(v.period)d.append(el("p","Kỳ/mốc: "+v.period));
   if(v.acceptance){
    d.append(el("p","Nghiệm thu: Bản "+v.acceptance.revision+" · "+v.acceptance.reference),
      el("p","Hóa đơn gốc: "+v.invoice_ref+" · "+vnd.format(v.amount_vnd)));
    if(v.replacement_ref)d.append(el("p","Hóa đơn thay thế: "+v.replacement_ref+" · "+vnd.format(v.replacement_amount)));
    d.append(el("p","Giá trị được xét: "+vnd.format(v.review_amount_vnd)));
   }else if(v.amount_vnd)d.append(el("p","Giá trị mẫu: "+vnd.format(v.amount_vnd)));
   for(const event of item.events.filter(e=>e.revision===v.revision))
    d.append(el("p",commercialState(item.kind,event.state)+" · "+event.actor+" · "+timeVN.format(event.at*1000)+": "+event.reason));
   card.append(d);
  }
  root.append(card);
 }
}
function renderIntake(rows){
 if(!rows.length)return;
 const kinds={settlement:"Thanh quyết toán và hóa đơn",contract:"Hợp đồng hoặc dự toán",
  technical:"Hồ sơ kỹ thuật",advance:"Tạm ứng",payment:"Thanh toán dự án"};
 const states={approved:"Đã phê duyệt",completed:"Hoàn thành",cancelled:"Hủy",rejected:"Đã từ chối"};
 $("intake-samples").replaceChildren(...rows.map(r=>el("li",kinds[r.kind]+" · "+states[r.observed_state])));
 $("intake-box").hidden=false;
}
const inboxLabels={task:"Công việc",correspondence:"Công văn",travel:"Đơn công tác",proposal:"Đề xuất vật tư",payment_case:"Hồ sơ thanh toán",technical:"Hồ sơ kỹ thuật",contract:"Hợp đồng/dự toán",advance:"Tạm ứng",settlement:"Quyết toán/hóa đơn"};
const inboxSections={task:"tasks-box",correspondence:"office-box",travel:"office-box",proposal:"proposals-box",payment_case:"payment-cases-box",technical:"technical-box",contract:"commercial-box",advance:"commercial-box",settlement:"commercial-box"};
function vietnamToday(now=new Date()){
 const parts=new Intl.DateTimeFormat("en",{timeZone:"Asia/Ho_Chi_Minh",year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(now);
 const get=type=>parts.find(part=>part.type===type).value;
 return `${get("year")}-${get("month")}-${get("day")}`;
}
function deadlineMatches(due,filter,today){
 if(filter==="all")return true;
 if(filter==="undated")return !due;
 if(!due)return false;
 if(filter==="overdue")return due<today;
 if(filter==="today")return due===today;
 if(filter==="week"){
  const days=(Date.parse(due+"T00:00:00Z")-Date.parse(today+"T00:00:00Z"))/86400000;
  return days>=0&&days<7;
 }
 return false;
}
function searchText(text){return text.toLocaleLowerCase("vi").normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/đ/g,"d");}
function renderInbox(rows=inboxRows){
 inboxRows=rows;
 const today=vietnamToday(),query=searchText($("inbox-search")?.value.trim()||""),filter=$("inbox-filter")?.value||"all";
 const selected=rows.filter(r=>deadlineMatches(r.due,filter,today)&&searchText([
  r.title,inboxLabels[r.kind],projects.find(p=>p.id===r.project)?.name||r.project
 ].join(" ")).includes(query));
 for(const [id,count] of [["metric-total",rows.length],["metric-overdue",rows.filter(r=>deadlineMatches(r.due,"overdue",today)).length],
  ["metric-today",rows.filter(r=>deadlineMatches(r.due,"today",today)).length]])if($(id))$(id).textContent=String(count);
 if($("inbox-count"))$("inbox-count").textContent=`${selected.length} / ${rows.length} mục cần xử lý`;
 $("inbox").replaceChildren(...(selected.length?selected.map(r=>{
  const li=el("li",""),button=el("button","");
  const name=inboxLabels[r.kind]+" · "+r.title+" · "+r.project+(r.due?" · "+r.due:" · Chưa có hạn riêng");
  button.type="button";button.setAttribute("aria-label",name);
  const title=el("span",r.title),meta=el("span",inboxLabels[r.kind]+" · "+(projects.find(p=>p.id===r.project)?.name||r.project));
  title.className="inbox-title";meta.className="inbox-meta";
  const deadline=el("span",!r.due?"Chưa có hạn riêng":r.due<today?"Quá hạn · "+r.due:r.due===today?"Hôm nay":r.due);
  deadline.className="due-badge"+(r.due&&r.due<today?" is-overdue":r.due===today?" is-today":"");
  deadline.setAttribute("aria-hidden","true");button.append(title,meta,deadline);
  button.addEventListener("click",e=>work(e,async()=>{
   $("project").value=r.project;
   if(!await render(r.kind==="proposal"?r.id:undefined))return;
   syncNavigation(inboxSections[r.kind]);
   const target=$(r.kind==="proposal"?"proposal-detail":r.kind+"-"+r.id);
   if(target){target.tabIndex=-1;target.focus();}
  }));
  li.append(button);return li;
 }):[el("li",rows.length?"Không có mục phù hợp. Thử đổi bộ lọc hoặc từ khóa.":"Không có mục cần xử lý.")]));
}
function syncNavigation(active){
 if(active)activeSection=active;
 const links=[...document.querySelectorAll("[data-section]")];
 for(const link of links){const section=$(link.dataset.section);link.hidden=!identity||!section||section.hidden;}
 const current=links.find(link=>!link.hidden&&link.dataset.section===activeSection)||links.find(link=>!link.hidden);
 activeSection=current?.dataset.section||"inbox-box";
 for(const panel of document.querySelectorAll(".workspace-content > .panel"))panel.classList.toggle("is-active",Boolean(current)&&panel.id===activeSection);
 for(const link of links){if(link===current)link.setAttribute("aria-current","location");else link.removeAttribute("aria-current");}
 const labelFor=link=>[...link.childNodes].filter(node=>node.nodeType===3).map(node=>node.textContent).join("").trim()||link.textContent.trim();
 if($("workspace-title"))$("workspace-title").textContent=current?labelFor(current):"Không gian làm việc";
 const switcher=$("section-switcher");
 if(switcher){
  switcher.replaceChildren(...links.filter(link=>!link.hidden).map(link=>{
   return new Option(labelFor(link),link.dataset.section,false,link===current);
  }));
  switcher.disabled=!current;
 }
}
function navigateSection(id){
 const link=[...document.querySelectorAll("[data-section]")].find(item=>item.dataset.section===id&&!item.hidden),target=$(id);
 if(!identity||!link||!target||target.hidden)return;
 syncNavigation(id);target.tabIndex=-1;target.focus({preventScroll:true});target.scrollIntoView({block:"start"});
}
function datedField(form,label){
 const date=field(form,label,"due","input",undefined,10);
 date.type="date";
 return date;
}
function renderOffice(travel,correspondence,project,members){
 const root=$("office"),path="/api/projects/"+project.id,manager=project.role==="manager";
 $("office-box").hidden=false;
 root.append(el("h3","Đơn đi công tác"),recordForm("Lập đơn không kèm chi phí","Gửi đơn",path+"/travel",x=>x,
  form=>{
   field(form,"Tên đơn","title","input",undefined,150);
   field(form,"Mục đích","purpose","textarea",undefined,1500);
   datedField(form,"Ngày công tác");
  },"Đã gửi đơn."));
 for(const t of travel){
  const card=el("article","");card.className="task";card.id="travel-"+t.id;
  card.append(el("h4",t.title),el("p",t.due+" · "+t.author+" · "+proposalStates[t.state]),el("p",t.purpose));
  if(t.reason)card.append(el("p","Quyết định của "+t.reviewer+": "+t.reason));
  if(manager&&t.author!==identity.user&&t.state==="submitted"){
   const form=el("form","");
   form.dataset.draftKey=`travel:${t.id}:${t.state}`;
   const reason=field(form,"Lý do","reason","textarea",undefined,1000);
   for(const [outcome,label] of [["returned","Trả bổ sung"],["approved","Duyệt đơn"]]){
    const btn=el("button",label);btn.value=outcome;form.append(btn);
   }
   form.addEventListener("submit",e=>work(e,async()=>{
    if(!e.submitter)return;
    const active=generation;
    await api("/api/travel/"+t.id,"PATCH",{outcome:e.submitter.value,reason:reason.value});
    if(active!==generation)return;
    if(await render())notice("Đã lưu quyết định về đơn.");
   }));
   card.append(form);
  }
  root.append(card);
 }
 root.append(el("h3","Công văn đến"));
 if(manager)root.append(recordForm("Giao công văn","Giao xử lý",path+"/correspondence",x=>x,
  form=>{
   field(form,"Tên công văn","title","input",undefined,150);
   datedField(form,"Hạn xử lý");
   selectField(form,"Người xử lý","assignee",members.map(m=>new Option(m.name,m.user)));
  },"Đã giao công văn."));
 for(const item of correspondence){
  const card=el("article","");card.className="task";card.id="correspondence-"+item.id;
  card.append(el("h4",item.title),el("p",item.due+" · "+item.assignee+" · "+
   (item.processed_at?"Đã xử lý lúc "+timeVN.format(item.processed_at*1000):"Cần xử lý")));
  if(item.assignee===identity.user&&!item.processed_at){
   const done=el("button","Xác nhận đã xử lý");done.type="button";
   done.addEventListener("click",e=>work(e,async()=>{
    const active=generation;
    await api("/api/correspondence/"+item.id,"PATCH",{action:"process"});
    if(active!==generation)return;
    if(await render())notice("Đã đánh dấu công văn xử lý xong.");
   }));
   card.append(done);
  }
  root.append(card);
 }
}
function initTemplates(){
 const root=$("templates");
 for(const [heading,items,generate] of [
  ["Lập phạm vi công việc",[["installation","Lắp đặt"],["inspection","Kiểm tra chất lượng"],["handover","Bàn giao"]],crmTemplates.planningPrompt],
  ["Rà soát hồ sơ",[["materials","Mua vật tư"],["travel","Đi công tác"]],crmTemplates.reviewPrompt]
 ]){
  const section=el("section",""),label=el("label",heading),select=el("select","");
  select.setAttribute("aria-label",heading);
  select.replaceChildren(...items.map(([v,t])=>new Option(t,v)));label.append(select);
  const preview=el("textarea","");preview.readOnly=true;preview.rows=4;
  preview.setAttribute("aria-label","Xem trước mẫu: "+heading);
  const sync=()=>{preview.value=generate({category:select.value})||"";};
  select.addEventListener("change",sync);sync();
  const copy=el("button","Chọn nội dung để sao chép");copy.type="button";
  copy.addEventListener("click",()=>{preview.focus();preview.select();notice("Đã chọn mẫu. Hãy sao chép rồi tự dán trên ChatGPT.");});
  section.append(label,preview,copy);root.append(section);
 }
}
initTemplates();
$("login-form").addEventListener("submit",e=>work(e,async()=>{
 const attempt=++sessionGeneration;generation++;
 const data=Object.fromEntries(new FormData(e.target));const user=await api("/api/login","POST",data);
 if(attempt!==sessionGeneration)return;
 e.target.reset();await login(user);
}));
$("logout").addEventListener("click",e=>work(e,async()=>{
 const active=sessionGeneration;await api("/api/logout","POST",{});if(active===sessionGeneration)loggedOut();
}));
$("project").addEventListener("change",()=>{notice();render().catch(showError);});
$("assign-form").addEventListener("submit",e=>work(e,async()=>{
 const active=generation;
 const project=$("project").value, data=Object.fromEntries(new FormData(e.target));
 await api("/api/projects/"+project+"/tasks","POST",data);
 if(active!==generation)return;
 e.target.reset();if(await render())notice("Đã giao việc.");
}));
$("retry-load")?.addEventListener("click",e=>work(e,()=>projects.length?render():login(identity)));
$("inbox-search")?.addEventListener("input",()=>renderInbox());
$("inbox-filter")?.addEventListener("change",()=>renderInbox());
for(const link of document.querySelectorAll("[data-section]"))link.addEventListener("click",event=>{event.preventDefault();navigateSection(link.dataset.section);});
$("section-switcher")?.addEventListener("change",event=>navigateSection(event.target.value));
const startupSession=sessionGeneration;
api("/api/me").then(user=>{if(startupSession===sessionGeneration)return login(user);}).catch(error=>{
 if(startupSession===sessionGeneration&&error.status!==401)showError(error);
});
