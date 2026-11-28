"use strict";
const $=id=>document.getElementById(id);
const states={todo:"Chưa bắt đầu",doing:"Đang thực hiện",blocked:"Có vướng mắc",done:"Hoàn tất"};
const timeVN=new Intl.DateTimeFormat("vi-VN",{dateStyle:"short",timeStyle:"short",timeZone:"Asia/Ho_Chi_Minh"});
let identity=null,projects=[],generation=0;
function el(tag,text){const e=document.createElement(tag);e.textContent=text;return e;}
function notice(text=""){ $("notice").textContent=text; }
async function api(path,method="GET",body){
 const r=await fetch(path,{method,credentials:"same-origin",...(body===undefined?{}:{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})});
 const payload=await r.json();
 if(!r.ok){const e=new Error(payload.error);e.status=r.status;throw e;}
 return payload;
}
async function work(e,fn){
 const buttons=e.type==="submit"?[...e.target.querySelectorAll("button")]:[e.currentTarget];
 e.preventDefault();notice();buttons.forEach(b=>{b.disabled=true;});
 try{await fn();}catch(err){notice(err.message);if(err.status===401)loggedOut();}
 finally{buttons.forEach(b=>{b.disabled=false;});}
}
function loggedOut(){
 generation++;identity=null;projects=[];
 $("desk").hidden=true;$("login").hidden=false;
 $("tasks").replaceChildren();$("audit").replaceChildren();clearProposals();clearFinance();
}
async function login(user){
 identity=user; const mine=++generation;
 $("login").hidden=true;$("desk").hidden=false;
 $("identity").textContent=user.name;
 const accessible=await api("/api/projects");
 if(mine!==generation)return;
 projects=accessible;
 $("project").replaceChildren(...projects.map(p=>new Option(p.name,p.id)));
 await render();
}
function taskCard(task,role){
 const article=el("article","");article.className="task";
 article.append(el("h3",task.title),el("p",`Hạn: ${task.due} · ${task.assignee} · ${states[task.status]}`),
   el("p","Phạm vi: "+task.scope),el("p","Hoàn thành khi: "+task.acceptance));
 if(role==="manager"||(task.assignee===identity.user&&task.status!=="done")){
  const form=el("form",""),label=el("label","Trạng thái"),choice=el("select",""),button=el("button","Cập nhật");
  choice.replaceChildren(...Object.entries(states).map(([key,value])=>new Option(value,key,false,key===task.status)));
  label.append(choice);form.append(label,button);article.append(form);
  form.addEventListener("submit",e=>work(e,async()=>{
   try{await api("/api/tasks/"+task.id,"PATCH",{status:choice.value,version:task.version});await render();notice("Đã cập nhật.");}
   catch(err){if(err.status===409) await render();throw err;}
  }));
 }
 return article;
}
async function render(selectedProposal){
 const request=++generation,project=projects.find(p=>p.id===$("project").value);
 $("assign").hidden=true;$("audit-box").hidden=true;$("tasks").replaceChildren();$("audit").replaceChildren();
 clearProposals();clearFinance();
 if(!project)return;
 const path="/api/projects/"+project.id;
 const manager=project.role==="manager";
 const [tasks,members,audit,proposals,finance,suppliers]=await Promise.all([api(path+"/tasks"),manager?api(path+"/members"):[],manager?api(path+"/audit"):[],api(path+"/proposals"),manager?api(path+"/finance"):null,manager?api(path+"/suppliers"):[]]);
 if(request!==generation)return;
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
 if(selectedProposal && proposals.some(p=>p.id===selectedProposal))await openProposal(selectedProposal,project);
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
   await render(next.id);notice(action==="submit"?"Đã gửi quản lý duyệt.":"Đã lưu.");
  }catch(err){if(err.status===409 && applicable===generation)await render(proposal?.id);throw err;}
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
async function openProposal(id,project){
 const request=++detailGeneration, active=generation;
 $("proposal-detail").replaceChildren(el("p","Đang tải đề xuất…"));
 let p;
 try{p=await api("/api/proposals/"+id);}
 catch(err){
  if(request!==detailGeneration||active!==generation)return;
  $("proposal-detail").replaceChildren();
  throw err;
 }
 if(request!==detailGeneration||active!==generation)return;
 const box=el("article","");box.className="task";
 box.append(el("h3",p.title),el("p",proposalStates[p.state]+" · Người lập: "+p.author),
  el("p",p.justification),el("p",vnd.format(p.amount_vnd)));
 const author=p.author===identity.user;
 if(author&&(p.state==="draft"||p.state==="returned"))box.append(proposalForm(project,p));
 if(project.role==="manager"&&!author&&p.state==="submitted"){
  const form=el("form","");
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
    await render(id);notice(action==="approve"?"Đã ghi nhận quyết định duyệt.":"Đã trả bổ sung.");
   }catch(err){if(err.status===409&&active===generation)await render(id);throw err;}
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
}
function clearFinance(){
 $("finance-box").hidden=true;
 $("finance").replaceChildren();
}
function selectField(form,title,name,options){
 const label=el("label",title),select=el("select","");
 select.name=name;select.required=true;
 const blank=new Option("Chọn…","",true,true);blank.disabled=true;
 select.replaceChildren(blank,...options);
 label.append(select);form.append(label);return select;
}
function recordForm(label,submitLabel,path,encode,fields){
 const details=el("details",""),form=el("form","");
 fields(form);
 form.append(el("button",submitLabel));
 details.append(el("summary",label),form);
 form.addEventListener("submit",e=>work(e,async()=>{
  const active=generation;
  const data=encode(Object.fromEntries(new FormData(form)));
  try{
   await api(path,"POST",data);
   if(active!==generation)return;
   await render();notice("Đã lưu vào sổ đối soát thử.");
  }catch(err){if(err.status===409&&active===generation)await render();throw err;}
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
$("login-form").addEventListener("submit",e=>work(e,async()=>{
 const data=Object.fromEntries(new FormData(e.target));const user=await api("/api/login","POST",data);
 e.target.reset();await login(user);
}));
$("logout").addEventListener("click",e=>work(e,async()=>{await api("/api/logout","POST",{});loggedOut();}));
$("project").addEventListener("change",()=>{notice();render().catch(e=>notice(e.message));});
$("assign-form").addEventListener("submit",e=>work(e,async()=>{
 const project=$("project").value, data=Object.fromEntries(new FormData(e.target));
 await api("/api/projects/"+project+"/tasks","POST",data);e.target.reset();await render();notice("Đã giao việc.");
}));
api("/api/me").then(login).catch(e=>{if(e.status!==401)notice(e.message);});
