"use strict";
const $=id=>document.getElementById(id);
const states={todo:"Chưa bắt đầu",doing:"Đang thực hiện",blocked:"Có vướng mắc",done:"Hoàn tất"};
const timeVN=new Intl.DateTimeFormat("vi-VN",{dateStyle:"short",timeStyle:"short",timeZone:"Asia/Ho_Chi_Minh"});
let identity=null,projects=[],generation=0,sessionGeneration=0,activeSection="inbox-box";
let viewProject=null,openedProposal=null,renderedSection=null,inboxTimer,draftScope=0,remoteFieldSequence=0;
const pendingForms=new WeakMap(),drafts=new Map(),pages=new Map(),readRequests=new Set();
const remoteFields=new WeakMap(),openedRecords=new Map();
const pageLimit=50;
const moduleLabels={"inbox-box":"hộp việc","tasks-box":"công việc","proposals-box":"đề xuất",
 "technical-box":"hồ sơ kỹ thuật","payment-cases-box":"hồ sơ thanh toán","commercial-box":"hồ sơ thương mại",
 "finance-box":"nghĩa vụ","office-box":"đơn từ và công văn","audit-box":"lịch sử công việc","intake-box":"mẫu cấu trúc"};
function el(tag,text){const e=document.createElement(tag);e.textContent=text;return e;}
function notice(text=""){ $("notice").textContent=text; }
function abortReads(){for(const controller of readRequests)controller.abort();readRequests.clear();}
function currentProject(){return projects.find(project=>project.id===$("project").value);}
function pageState(key){
 if(!pages.has(key))pages.set(key,{cursors:[null],index:0,next:null,q:"",count:0});
 return pages.get(key);
}
function resetPage(state){state.cursors=[null];state.index=0;state.next=null;}
function pageUrl(path,state,extra={}){
 const query=new URLSearchParams({limit:String(pageLimit),...extra});
 if(state.q)query.set("q",state.q);
 const cursor=state.cursors[state.index];if(cursor)query.set("cursor",cursor);
 return path+"?"+query.toString();
}
function acceptPage(data,state){
 if(!data||!Array.isArray(data.items)||!(data.next_cursor===null||typeof data.next_cursor==="string"))
  throw new Error("Máy chủ trả về danh sách không hợp lệ. Hãy thử lại.");
 state.next=data.next_cursor;state.count=data.items.length;
 return data.items;
}
function pager(state,label,load){
 const nav=el("nav","");nav.className="pagination";nav.setAttribute("aria-label",label);
 const previous=el("button","Trang trước"),next=el("button","Trang sau"),position=el("span",`Trang ${state.index+1} · ${state.count} mục`);
 previous.type=next.type="button";previous.className=next.className="button-secondary";
 previous.disabled=state.index===0;next.disabled=!state.next;
 previous.addEventListener("click",e=>work(e,async()=>{state.index--;await load();}));
 next.addEventListener("click",e=>work(e,async()=>{
  state.cursors.splice(state.index+1,Infinity,state.next);state.index++;await load();
 }));
 nav.append(previous,position,next);return nav;
}
function listTools(key,label){
 const state=pageState(key),form=el("form","");form.className="list-search";
 const text=el("label","Tìm trong "+label),input=el("input","");
 input.type="search";input.maxLength=100;input.value=state.q;input.setAttribute("aria-label","Tìm trong "+label);
 text.append(input);const button=el("button","Tìm");button.className="button-secondary";form.append(text,button);
 form.addEventListener("submit",e=>work(e,async()=>{
  state.q=input.value.trim();resetPage(state);openedRecords.delete(activeSection);await render();
 }));
 return form;
}
function listPager(key,label){
 return pager(pageState(key),"Phân trang "+label,async()=>{
  openedRecords.delete(activeSection);if(await render())focusSection(activeSection);
 });
}
function formDraft(form,submission){
 const values=[...form.querySelectorAll("input[name],textarea[name],select[name]")]
  .filter(input=>!["password","file","hidden"].includes(input.type))
  .map(input=>({name:input.name,value:input.value,
   ...(input.matches("select[data-remote]")&&input.selectedOptions[0]
    ?{optionText:input.selectedOptions[0].textContent}:{})}));
 return {values,open:form.closest("details")?.open,submission};
}
function rememberDrafts(scope=$("desk")){
 for(const form of scope.querySelectorAll("form[data-draft-key]")){
  if(scope===$("desk")&&form.closest(".panel")?.id!==renderedSection)continue;
  if(form.id==="assign-form"&&$("assign").hidden)continue;
  const key=form.dataset.draftKey;
  const pending=pendingForms.get(form),submission=pending?.scope===draftScope?pending:undefined;
  if(submission?.status==="succeeded"){
   if(drafts.get(key)?.submission===submission)drafts.delete(key);
   continue;
  }
  drafts.set(key,formDraft(form,submission));
 }
}
function restoreDrafts(scope=$("desk")){
 for(const form of scope.querySelectorAll("form[data-draft-key]")){
  const key=form.dataset.draftKey,draft=drafts.get(key);
  if(!draft)continue;
  for(const {name,value,optionText} of draft.values){
   const input=form.elements.namedItem(name);
   if(input&&"value" in input&&!["password","file","hidden"].includes(input.type)){
    if(optionText&&input.matches("select[data-remote]")&&![...input.options].some(option=>option.value===value))
     input.append(new Option(optionText,value));
    input.value=value;
    remoteFields.get(input)?.updateSelection();
   }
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
async function api(path,method="GET",body,signal){
 const session=sessionGeneration,view=generation;
 const controller=method==="GET"?new AbortController():null;
 const cancel=()=>controller?.abort();
 if(controller){readRequests.add(controller);signal?.addEventListener("abort",cancel,{once:true});if(signal?.aborted)cancel();}
 try{
  let r;
  try{r=await fetch(path,{method,credentials:"same-origin",...(controller?{signal:controller.signal}:{}),...(body===undefined?{}:{headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})});}
  catch(error){if(error.name==="AbortError")throw error;throw new Error("Không kết nối được với máy chủ. Kiểm tra kết nối rồi thử lại.");}
  let payload;
  try{payload=await r.json();}
  catch(error){if(error.name==="AbortError")throw error;const e=new Error("Máy chủ trả về dữ liệu không hợp lệ. Hãy thử lại.");e.status=r.status;throw e;}
  if(!r.ok){const e=new Error(payload.error||"Không thể hoàn tất thao tác.");e.status=r.status;throw e;}
  return payload;
 }catch(error){error.path=path;error.stale=error.name==="AbortError"||session!==sessionGeneration||view!==generation;throw error;}
 finally{if(controller){readRequests.delete(controller);signal?.removeEventListener("abort",cancel);}}
}
async function work(e,fn){
 const buttons=e.type==="submit"?[...e.target.querySelectorAll("button")]:[e.currentTarget];
 const wasDisabled=buttons.map(button=>button.disabled);
 const session=sessionGeneration,isLogin=e.target.id==="login-form",form=e.type==="submit"?e.target:null;
 const submission=form?.dataset.draftKey?{key:form.dataset.draftKey,scope:draftScope,status:"pending"}:null;
 if(submission){pendingForms.set(form,submission);drafts.set(submission.key,formDraft(form,submission));}
 e.preventDefault();notice();buttons.forEach(b=>{b.disabled=true;});
 try{await fn();}catch(err){if(isLogin||session===sessionGeneration)showError(err);}
 finally{
  if(!submission||pendingForms.get(form)===submission){
   buttons.forEach((button,index)=>{button.disabled=wasDisabled[index];});
   if(submission)pendingForms.delete(form);
  }
 }
}
async function mutate(form,path,method,body){
 const submission=pendingForms.get(form);
 try{
  const result=await api(path,method,body);
  if(submission){
   submission.status="succeeded";
   if(submission.scope===draftScope&&drafts.get(submission.key)?.submission===submission)drafts.delete(submission.key);
  }
  return result;
 }catch(error){if(submission)submission.status="failed";throw error;}
}
function loggedOut(){
 generation++;sessionGeneration++;abortReads();clearTimeout(inboxTimer);identity=null;projects=[];activeSection="inbox-box";
 viewProject=null;openedProposal=null;renderedSection=null;draftScope++;drafts.clear();pages.clear();openedRecords.clear();
 $("desk").hidden=true;$("login").hidden=false;
 $("identity").textContent="";$("project").replaceChildren();
 $("assign-form").reset();$("assign").hidden=true;$("audit-box").hidden=true;
 if($("inbox-search"))$("inbox-search").value="";
 if($("inbox-filter"))$("inbox-filter").value="all";
 if($("project-role"))$("project-role").textContent="";
 clearWorkspace();loadState();syncNavigation();
}
async function login(user){
 abortReads();identity=user;sessionGeneration++;const mine=++generation;
 activeSection="inbox-box";viewProject=null;draftScope++;drafts.clear();pages.clear();openedRecords.clear();clearWorkspace();
 $("login").hidden=true;$("desk").hidden=false;
 $("identity").textContent=user.name;
 loadState("Đang tải công trường…");
 try{
  const accessible=await api(pageUrl("/api/projects",pageState("projects")));
  if(mine!==generation)return;
  projects=acceptPage(accessible,pageState("projects"));
  $("project").replaceChildren(...projects.map(p=>new Option(p.name,p.id)));
  initProjectPicker(accessible);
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
   try{await mutate(form,"/api/tasks/"+task.id,"PATCH",{status:choice.value,version:task.version});if(active!==generation)return;if(await render())notice("Đã cập nhật.");}
   catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
  }));
 }
 return recordContext(article,task);
}
function clearModule(section){
 const panel=$(section);if(!panel)return;
 for(const tool of panel.querySelectorAll("[data-module-tools]"))tool.remove();
 for(const select of panel.querySelectorAll("select[data-remote]"))remoteFields.get(select)?.destroy();
 if(section==="tasks-box"){$("assign-form").reset();$("assign-form").elements.assignee.replaceChildren();$("assign").hidden=true;}
 if(section==="proposals-box")detailGeneration++;
 const content={"inbox-box":["inbox"],"tasks-box":["tasks"],"proposals-box":["proposal-new","proposal-list","proposal-detail"],
  "finance-box":["finance"],"office-box":["office"],"commercial-box":["commercial"],"technical-box":["technical"],
  "payment-cases-box":["payment-cases"],"intake-box":["intake-samples"],"audit-box":["audit"]};
 for(const id of content[section]||[])$(id).replaceChildren();
 panel.dataset.loadState="idle";panel.removeAttribute("aria-busy");
}
function clearWorkspace(){
 for(const section of Object.keys(moduleLabels))clearModule(section);
 for(const id of ["metric-total","metric-overdue","metric-today"])$(id).textContent="—";
 $("inbox-count").textContent="";
}
function attachListTools(panel,key,label,content){
 const search=listTools(key,label),nav=listPager(key,label);
 search.dataset.moduleTools="";nav.dataset.moduleTools="";
 content.before(search);content.after(nav);
}
function recordPath(record,project){
 if(record.kind==="obligation")return `/api/projects/${project.id}/finance/${record.id}`;
 const route={task:"tasks",proposal:"proposals",payment_case:"payment-cases",technical:"technical",travel:"travel",correspondence:"correspondence",
  contract:"commercial",advance:"commercial",settlement:"commercial"}[record.kind];
 return "/api/"+route+"/"+record.id;
}
function recordContext(card,item){
 if(item._opened){const context=el("p","Đang mở hồ sơ đã chọn · Ngoài trang danh sách này");context.className="record-context";card.prepend(context);}
 return card;
}
async function render(selectedProposal,selectedRecord){
 const request=++generation;abortReads();clearTimeout(inboxTimer);
 const project=currentProject(),sameProject=viewProject===project?.id;
 if(sameProject)rememberDrafts();
 else{
  draftScope++;drafts.clear();openedProposal=null;openedRecords.clear();
  const projectPage=pages.get("projects");pages.clear();if(projectPage)pages.set("projects",projectPage);
  clearWorkspace();
 }
 const proposalToOpen=selectedProposal||(sameProject?openedProposal:null);
 viewProject=project?.id||null;
 $("assign-form").dataset.draftKey="assign:"+viewProject;
 syncNavigation(selectedProposal?"proposals-box":undefined);
 const section=activeSection,panel=$(section);
 if(selectedRecord)openedRecords.set(section,selectedRecord);
 if(renderedSection&&renderedSection!==section)clearModule(renderedSection);
 clearModule(section);renderedSection=section;
 panel.dataset.loadState="loading";panel.setAttribute("aria-busy","true");
 if($("project-role"))$("project-role").textContent=project?(project.role==="manager"?"Quản lý dự án":"Thành viên dự án"):"";
 if(section==="templates-box"){
  panel.dataset.loadState="ready";panel.removeAttribute("aria-busy");loadState();return true;
 }
 if(!project){
  $("inbox").append(el("li","Bạn chưa được phân công vào công trường nào."));
  for(const id of ["metric-total","metric-overdue","metric-today"])$(id).textContent="0";
  panel.dataset.loadState="ready";panel.removeAttribute("aria-busy");loadState();return true;
 }
 loadState("Đang tải "+moduleLabels[section]+"…");
 const path="/api/projects/"+project.id;
 const routes={"tasks-box":"tasks","proposals-box":"proposals","technical-box":"technical","payment-cases-box":"payment-cases",
  "commercial-box":"commercial","finance-box":"finance","audit-box":"audit","intake-box":"intake-samples"};
 let recordUnavailable=false;
 try{
  if(section==="inbox-box"){
   const state=pageState("inbox");state.q=$("inbox-search").value.trim();
   const data=await api(pageUrl("/api/inbox",state,{due:$("inbox-filter").value}));
   if(request!==generation)return false;
   acceptPage(data,state);renderInbox(data);
  }else{
   const keys=section==="office-box"?["travel","correspondence"]:[routes[section]];
   const responses=await Promise.all(keys.map(key=>api(pageUrl(path+"/"+key,pageState(key)))));
   if(request!==generation)return false;
   const lists=responses.map((data,index)=>acceptPage(data,pageState(keys[index])));
   const selected=openedRecords.get(section);
   if(selected&&!lists.some(rows=>rows.some(row=>row.id===selected.id))){
    try{
     const item=await api(recordPath(selected,project));
     if(request!==generation)return false;
     const index=section==="office-box"&&selected.kind==="correspondence"?1:0;
     lists[index]=[{...item,_opened:true},...lists[index]];
    }catch(error){
     if(request!==generation||error.stale)return false;
     if(error.status!==404)throw error;
     openedRecords.delete(section);recordUnavailable=true;
    }
   }
   const rows=lists[0];
   if(section==="tasks-box"){
    $("tasks").append(listTools("tasks","công việc"),...(rows.length?rows.map(row=>taskCard(row,project.role)):[el("p",pageState("tasks").q?"Chưa có công việc phù hợp.":"Chưa có công việc.")]),listPager("tasks","công việc"));
    if(project.role==="manager"){
     $("assign").hidden=false;
     remoteSelect($("assign-form").elements.assignee,"Người nhận",path+"/members",row=>new Option(row.name,row.user),{eager:true});
    }
   }else if(section==="proposals-box")renderProposals(rows,project);
   else if(section==="technical-box")renderTechnical(rows,project);
   else if(section==="payment-cases-box")renderCases(rows,project);
   else if(section==="commercial-box")renderCommercial(rows,project);
   else if(section==="finance-box")renderFinance(rows,project);
   else if(section==="office-box")renderOffice(rows,lists[1],project);
   else if(section==="intake-box")renderIntake(rows);
   else if(section==="audit-box"){
    $("audit").replaceChildren(...(rows.length?rows.map(a=>el("li",[
     a.actor,a.action==="assigned"?"giao việc":"đổi trạng thái",a.old_status?states[a.old_status]+" → "+states[a.new_status]:states[a.new_status],
     "v"+a.version,timeVN.format(a.at*1000)
    ].join(" · "))):[el("li","Chưa có lịch sử phù hợp.")]));
    attachListTools(panel,"audit","lịch sử công việc",$("audit"));
   }
   if(section==="proposals-box"&&proposalToOpen){
    try{await openProposal(proposalToOpen,project,false);}catch(error){showError(error);}
   }
  }
  if(request!==generation)return false;
  restoreDrafts(panel);activateRemoteFields(panel);
  panel.dataset.loadState="ready";panel.removeAttribute("aria-busy");loadState();syncNavigation();
  if(recordUnavailable)notice("Hồ sơ đã chọn không còn khả dụng. Bạn vẫn có thể làm việc với danh sách hiện tại.");
  return true;
 }catch(error){
  if(request!==generation||error.stale)return false;
  const keys=section==="inbox-box"?["inbox"]:section==="office-box"?["travel","correspondence"]:[routes[section]];
  const expired=error.status===400&&keys.some(key=>pageState(key).index>0);
  if(expired)keys.forEach(key=>resetPage(pageState(key)));
  panel.dataset.loadState="error";panel.removeAttribute("aria-busy");
  loadState(expired?"Trang danh sách đã thay đổi. Thử tải lại để mở trang đầu.":"Chưa tải được mục này. Bạn có thể thử lại.",true);throw error;
 }
}
const proposalStates={draft:"Nháp",submitted:"Chờ duyệt",returned:"Trả bổ sung",approved:"Đã duyệt"};
const vnd=new Intl.NumberFormat("vi-VN",{style:"currency",currency:"VND"});
let detailGeneration=0,detailController;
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
  const applicable=generation,selection=detailGeneration,action=e.submitter?.value||"save";
  let next;
  try{
   next=proposal
    ?await mutate(form,"/api/proposals/"+proposal.id,"PATCH",{...data,action,version:proposal.version})
    :await mutate(form,"/api/projects/"+project.id+"/proposals","POST",data);
  }catch(err){
   if(applicable!==generation||selection!==detailGeneration)return;
   if(err.status===409&&!(await render(proposal?.id)))return;throw err;
  }
  if(applicable!==generation)return;
  if(selection!==detailGeneration){
   if(!proposal&&form.isConnected){form.reset();form.closest("details").open=false;}
   return;
  }
  if(await render(next.id)){notice(action==="submit"?"Đã gửi quản lý duyệt.":"Đã lưu.");focusRecord({kind:"proposal",id:next.id});}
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
 $("proposal-list").replaceChildren(listTools("proposals","đề xuất"),proposals.length?list:el("p",pageState("proposals").q?"Chưa có đề xuất phù hợp trong phạm vi của bạn.":"Chưa có đề xuất trong phạm vi của bạn."),listPager("proposals","đề xuất"));
}
async function openProposal(id,project,reveal=true){
 if(reveal)syncNavigation("proposals-box");
 const request=++detailGeneration, active=generation;
 detailController?.abort();detailController=new AbortController();
 rememberDrafts($("proposal-detail"));
 openedProposal=id;
 $("proposal-detail").replaceChildren(el("p","Đang tải đề xuất…"));
 let p;
 try{p=await api("/api/proposals/"+id,"GET",undefined,detailController.signal);}
 catch(err){
  if(request!==detailGeneration||active!==generation)return;
  const retry=el("button","Thử tải lại đề xuất");retry.type="button";retry.className="button-secondary";
  retry.addEventListener("click",e=>work(e,()=>openProposal(id,project,false)));
  $("proposal-detail").replaceChildren(el("p","Chưa tải được đề xuất."),retry);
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
  form.dataset.draftKey=`proposal-decision:${p.id}:${p.version}`;
  const reason=field(form,"Lý do quyết định (bắt buộc)","reason","textarea",undefined,1000);
  for(const [value,label] of [["return","Trả bổ sung"],["approve","Duyệt đề xuất"]]){
   const btn=el("button",label);btn.value=value;form.append(btn);
  }
  form.addEventListener("submit",e=>work(e,async()=>{
   const action=e.submitter?.value;
   if(!action)return;
   const applicable=generation,selection=detailGeneration;
   try{
    await mutate(form,"/api/proposals/"+id,"PATCH",{action,reason:reason.value,version:p.version});
   }catch(err){
    if(applicable!==generation||selection!==detailGeneration)return;
    if(err.status===409&&!(await render(id)))return;throw err;
   }
   if(applicable!==generation)return;
   if(selection!==detailGeneration)return;
   if(await render(id))notice(action==="approve"?"Đã ghi nhận quyết định duyệt.":"Đã trả bổ sung.");
  }));
  box.append(form);
 }
 box.append(historyDisclosure("Các bản đã trình","/api/proposals/"+id+"/history",entry=>{
   const item=el("details","");item.open=entry.revision===p.revision;
   item.append(el("summary","Bản "+entry.revision+" · "+timeVN.format(entry.submitted_at*1000)),
    el("p",entry.title+" · "+vnd.format(entry.amount_vnd)),el("p",entry.justification));
   if(entry.outcome)item.append(el("p",proposalStates[entry.outcome]+" · "+entry.reviewer+" · "+
    timeVN.format(entry.decided_at*1000)+": "+entry.reason));
   return item;
  },historyPage(p)));
 $("proposal-detail").replaceChildren(box);
 restoreDrafts($("proposal-detail"));
}
function selectField(form,title,name,options){
 const label=el("label",title),select=el("select","");
 select.name=name;select.required=true;select.setAttribute("aria-label",title);
 const blank=new Option("Chọn…","",true,true);blank.disabled=true;
 select.replaceChildren(blank,...options);
 label.append(select);form.append(label);return select;
}
function remoteSelect(select,title,path,optionFor,settings={}){
 remoteFields.get(select)?.destroy();
 select.dataset.remote="true";
 const state=settings.state||{cursors:[null],index:0,next:null,q:"",count:0};
 const controls=el("div","");controls.className="remote-options";
 const selection=el("p","");selection.className="selected-option-summary";selection.id="selected-option-"+(++remoteFieldSequence);
 select.setAttribute("aria-describedby",[select.getAttribute("aria-describedby"),selection.id].filter(Boolean).join(" "));
 const updateSelection=()=>{
  const option=select.selectedOptions[0];selection.hidden=!select.value||!option;
  selection.textContent=selection.hidden?"":"Đã chọn: "+option.textContent;
 };
 const searchRow=el("div",""),search=el("input",""),find=el("button","Tìm lựa chọn"),status=el("p","Mở danh sách hoặc tìm lựa chọn."),navigation=el("div","");
 searchRow.className="remote-search";search.type="search";search.maxLength=100;search.placeholder="Tìm lựa chọn…";
 search.setAttribute("aria-label","Tìm "+title.toLocaleLowerCase("vi"));search.value=state.q;
 find.type="button";find.className="button-secondary";status.className="option-status";status.setAttribute("role","status");
 searchRow.append(search,find);controls.append(selection,searchRow,status,navigation);
 let wrapper;
 if(settings.container)settings.container.append(controls);
 else{
  const label=select.closest("label");wrapper=el("div","");wrapper.className="remote-field";
  label.before(wrapper);wrapper.append(label,controls);
 }
 let loaded=false,loading=false,sequence=0,controller;
 function showOptions(data){
  const rows=acceptPage(data,state),value=select.value,selected=select.selectedOptions[0]?.cloneNode(true);
  const options=rows.map(optionFor);
  if(value&&selected&&!options.some(option=>option.value===value))options.unshift(selected);
  if(settings.placeholder!==false){const blank=new Option("Chọn…","",false,!value);blank.disabled=true;options.unshift(blank);}
  select.replaceChildren(...options);if(value)select.value=value;
  updateSelection();
  settings.onItems?.(rows);loaded=true;
  status.textContent=rows.length?`${rows.length} lựa chọn trên trang ${state.index+1}.`:"Không có lựa chọn phù hợp. Thử đổi từ khóa.";
  navigation.replaceChildren(pager(state,"Lựa chọn "+title,load));
 }
 async function load(){
  const mine=++sequence,session=sessionGeneration,view=generation;controller?.abort();controller=new AbortController();loading=true;
  status.textContent="Đang tải lựa chọn…";find.disabled=true;
  for(const button of navigation.querySelectorAll("button"))button.disabled=true;
  try{
   const data=await api(pageUrl(path,state),"GET",undefined,controller.signal);
   if(mine!==sequence||session!==sessionGeneration||view!==generation||!select.isConnected)return false;
   showOptions(data);return true;
  }catch(error){
   if(mine!==sequence)return false;
   navigation.replaceChildren();
   if(error.stale){if(select.isConnected)status.textContent="Tìm lựa chọn để cập nhật kết quả.";return false;}
   if(error.status===400&&state.index>0)resetPage(state);
   status.textContent="Chưa tải được lựa chọn. Chọn Tìm lựa chọn để thử lại từ trang đầu.";
   throw error;
  }finally{if(mine===sequence){loading=false;find.disabled=false;}}
 }
 const startQuery=()=>{state.q=search.value.trim();resetPage(state);return load();};
 find.addEventListener("click",e=>work(e,startQuery));
 search.addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();startQuery().catch(showError);}});
 const ensure=()=>{if(!loaded&&!loading)load().catch(showError);};
 select.addEventListener("focus",ensure);
 select.addEventListener("change",updateSelection);updateSelection();
 const binding={ensure,updateSelection,eager:Boolean(settings.eager),destroy(){
  sequence++;controller?.abort();select.removeEventListener("focus",ensure);select.removeEventListener("change",updateSelection);controls.remove();
  const descriptions=(select.getAttribute("aria-describedby")||"").split(/\s+/).filter(id=>id&&id!==selection.id);
  if(descriptions.length)select.setAttribute("aria-describedby",descriptions.join(" "));else select.removeAttribute("aria-describedby");
  if(wrapper){const label=select.closest("label");wrapper.before(label);wrapper.remove();}
  delete select.dataset.remote;remoteFields.delete(select);
 }};
 remoteFields.set(select,binding);if(settings.initial)showOptions(settings.initial);
 return select;
}
function remoteSelectField(form,title,name,path,optionFor,current){
 const select=selectField(form,title,name,current?[current]:[]);
 if(current)select.value=current.value;
 return remoteSelect(select,title,path,optionFor);
}
function activateRemoteFields(scope,opened=false){
 for(const select of scope.querySelectorAll("select[data-remote]")){
  const binding=remoteFields.get(select),details=select.closest("details");
  if(binding&&(binding.eager||opened||details?.open))binding.ensure();
 }
}
function initProjectPicker(initial){
 remoteFields.get($("project"))?.destroy();$("project-options")?.remove();
 const details=el("details","");details.id="project-options";details.className="project-options";
 details.hidden=!initial.next_cursor;
 details.append(el("summary","Tìm công trường"));$("project").closest("label").after(details);
 remoteSelect($("project"),"Công trường","/api/projects",row=>new Option(row.name,row.id),{
  initial,state:pageState("projects"),container:details,placeholder:false,
  onItems(rows){const selected=currentProject();projects=rows;if(selected&&!rows.some(row=>row.id===selected.id))projects=[selected,...rows];}
 });
}
function historyPage(record,key="history"){
 return Array.isArray(record[key])?{items:record[key],next_cursor:record[key+"_next_cursor"]??null,limit:record[key+"_limit"]||pageLimit}:null;
}
function historyDisclosure(label,path,draw,initial){
 const details=el("details",""),body=el("div","");details.className="record-history";
 details.append(el("summary",label),body);
 const state={cursors:[null],index:0,next:null,q:"",count:0};let loaded=false,loading=false,sequence=0,controller;
 async function load(){
  const mine=++sequence,view=generation;controller?.abort();controller=new AbortController();loading=true;body.replaceChildren(el("p","Đang tải lịch sử…"));
  try{
   const data=initial&&state.index===0?initial:await api(pageUrl(path,state),"GET",undefined,controller.signal);initial=null;
   if(mine!==sequence||view!==generation||!details.isConnected)return false;
   const rows=acceptPage(data,state),content=el("div","");
   content.append(...(rows.length?rows.map(draw):[el("p","Chưa có mục nào.")]));
   body.replaceChildren(content,pager(state,"Phân trang "+label,load));loaded=true;return true;
  }catch(error){
   if(mine!==sequence||error.stale)return false;
   const expired=error.status===400&&state.index>0;if(expired)resetPage(state);
   const retry=el("button","Thử tải lại lịch sử");retry.type="button";retry.className="button-secondary";
   retry.addEventListener("click",e=>work(e,load));
   body.replaceChildren(el("p",expired?"Trang lịch sử đã thay đổi. Thử tải lại từ trang đầu.":"Chưa tải được lịch sử."),retry);throw error;
  }finally{if(mine===sequence)loading=false;}
 }
 details.addEventListener("toggle",()=>{
  if(details.open&&!loaded&&!loading)load().catch(showError);
  else if(!details.open&&loading){sequence++;controller?.abort();loading=false;loaded=false;}
 });
 return details;
}
function savedRecord(data,path){
 const name=path.split("/").at(-1),kind={tasks:"task",technical:"technical","payment-cases":"payment_case",travel:"travel",correspondence:"correspondence",finance:"obligation",payments:"obligation",commercial:data.kind}[name];
 return data.id&&kind?{kind,id:data.id}:null;
}
function focusRecord(record){
 const target=$(record.kind==="proposal"?"proposal-detail":record.kind+"-"+record.id);
 if(target){target.tabIndex=-1;target.focus({preventScroll:true});target.scrollIntoView({block:"start"});}
}
function recordForm(label,submitLabel,path,encode,fields,message="Đã lưu vào sổ đối soát thử."){
 const details=el("details",""),form=el("form","");
 form.dataset.draftKey=`record:${path}:${submitLabel}`;
 fields(form);
 form.append(el("button",submitLabel));
 details.append(el("summary",label),form);
 details.addEventListener("toggle",()=>{if(details.open)activateRemoteFields(form,true);});
 form.addEventListener("submit",e=>work(e,async()=>{
  const active=generation;
  const data=encode(Object.fromEntries(new FormData(form)));
  try{
   const saved=await mutate(form,path,"POST",data);
   if(active!==generation)return;
   const record=savedRecord(saved,path);
   if(await render(undefined,record)){notice(message);if(record)focusRecord(record);}
  }catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
 }));
 return details;
}
function renderFinance(rows,project){
 $("finance-box").hidden=false;
 const root=$("finance"),path="/api/projects/"+project.id;
 root.append(recordForm("Thêm nhà cung cấp","Lưu nhà cung cấp",path+"/suppliers",x=>x,
  form=>field(form,"Nhà cung cấp mẫu","name","input",undefined,150)));
 root.append(recordForm("Ghi nghĩa vụ theo bản được duyệt","Ghi nhận nghĩa vụ",path+"/finance",
  x=>{const [proposal,revision]=x.proposal.split(":");return {proposal,supplier:x.supplier,revision:Number(revision)};},
  form=>{
   remoteSelectField(form,"Bản duyệt","proposal",path+"/finance/eligible",r=>new Option(
    r.title+" · Bản "+r.revision+" · "+vnd.format(r.amount_vnd),r.id+":"+r.revision));
   remoteSelectField(form,"Nhà cung cấp","supplier",path+"/suppliers",supplier=>new Option(supplier.name,supplier.id));
  }));
 root.append(listTools("finance","nghĩa vụ"));
 if(!rows.length)root.append(el("p",pageState("finance").q?"Chưa ghi nhận nghĩa vụ phù hợp.":"Chưa ghi nhận nghĩa vụ nào."));
 for(const row of rows){
  const article=el("article","");article.className="task";article.id="obligation-"+row.id;
  article.append(el("h3",row.title),el("p",row.supplier_name+" · Bản "+row.revision),
   el("p","Nghĩa vụ: "+vnd.format(row.amount_vnd)),
   el("p","Đã ghi thực chi: "+vnd.format(row.paid_vnd)),
   el("p","Còn phải trả: "+vnd.format(row.balance_vnd)));
  article.append(historyDisclosure("Chứng từ đã ghi",path+"/finance/"+row.id+"/payments",
   payment=>el("p",payment.voucher+" · "+vnd.format(payment.amount_vnd)+" · "+payment.actor+" · "+timeVN.format(payment.at*1000))));
  if(row.balance_vnd>0)article.append(recordForm("Ghi thực chi theo chứng từ","Ghi nhận thực chi",
   path+"/finance/"+row.id+"/payments",x=>({...x,amount_vnd:Number(x.amount_vnd)}),form=>{
    field(form,"Mã chứng từ thử","voucher","input",undefined,64);
    const amount=field(form,"Số thực chi (đồng)","amount_vnd","input");
    amount.max=String(row.balance_vnd);
   }));
  root.append(recordContext(article,row));
 }
 root.append(listPager("finance","nghĩa vụ"));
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
 root.append(listTools("payment-cases","hồ sơ thanh toán"));
 if(!rows.length)root.append(el("p","Chưa có hồ sơ thanh toán phù hợp."));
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
     await mutate(form,"/api/payment-cases/"+item.id,"PATCH",{action:e.submitter.value,version:item.version,reason:reason.value});
     if(active!==generation)return;
     if(await render())notice("Đã ghi nhận bước xử lý.");
    }catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
   }));
   card.append(form);
  }
  card.append(historyDisclosure("Nhật ký luồng thanh toán","/api/payment-cases/"+item.id+"/history",
   event=>el("p",caseStates[event.new_state]+" · "+event.actor+" · "+timeVN.format(event.at*1000)+": "+event.reason),historyPage(item)));
  root.append(recordContext(card,item));
 }
 root.append(listPager("payment-cases","hồ sơ thanh toán"));
}
const technicalLabels={drawing:"Bản vẽ",inspection:"Kiểm tra hiện trường",acceptance:"Nghiệm thu",handover:"Bàn giao"};
function technicalFields(form,latest={}){
 field(form,"Mã bản kỹ thuật thử (MAU-…)","reference","input",latest.reference,48);
 field(form,"Phạm vi kỹ thuật","scope","textarea",latest.scope,1500);
 field(form,"Bằng chứng mô phỏng","evidence","textarea",latest.evidence,1500);
}
function technicalSnapshot(version,current){
 const snapshot=el("details","");snapshot.open=version.revision===current;
 snapshot.append(el("summary","Bản "+version.revision+" · "+version.reference),
  el("p",version.scope),el("p",version.evidence),el("p","Trình lúc "+timeVN.format(version.submitted_at*1000)));
 if(version.outcome)snapshot.append(el("p",proposalStates[version.outcome]+" · "+version.reviewer+" · "+timeVN.format(version.decided_at*1000)+": "+version.reason));
 return snapshot;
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
 root.append(listTools("technical","hồ sơ kỹ thuật"));
 if(!items.length)root.append(el("p","Chưa có hồ sơ kỹ thuật phù hợp."));
 for(const item of items){
  const latest=item.latest||item.history?.[0];
  const card=el("article","");card.className="task";card.id="technical-"+item.id;
  card.append(el("h3",item.title),el("p",technicalLabels[item.category]+" · "+item.due+" · "+proposalStates[item.state]));
  if(item.actions.length){
   const form=el("form","");
   form.dataset.draftKey=`technical:${item.id}:${item.version}`;
   if(item.actions.includes("resubmit"))technicalFields(form,latest);
   else field(form,"Lý do xét kỹ thuật","reason","textarea",undefined,1000);
   const labels={resubmit:"Trình lại hồ sơ kỹ thuật",return:"Trả bổ sung kỹ thuật",approve:"Duyệt hồ sơ kỹ thuật"};
   for(const action of item.actions){const button=el("button",labels[action]);button.value=action;form.append(button);}
   form.addEventListener("submit",e=>work(e,async()=>{
    if(!e.submitter)return;
    const active=generation;
    const action=e.submitter.value;
    const values=Object.fromEntries(new FormData(form));
    try{
     await mutate(form,"/api/technical/"+item.id,"PATCH",{...values,action,version:item.version});
     if(active!==generation)return;
     if(await render())notice("Đã cập nhật hồ sơ kỹ thuật.");
    }catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
   }));
   card.append(form);
  }
  if(latest)card.append(technicalSnapshot(latest,item.revision));
  card.append(historyDisclosure("Các bản đã trình","/api/technical/"+item.id+"/history",version=>technicalSnapshot(version,item.revision),historyPage(item)));
  root.append(recordContext(card,item));
 }
 root.append(listPager("technical","hồ sơ kỹ thuật"));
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
function commercialFields(form,kind,project,current={}){
 field(form,"Mã phiên bản thử","reference","input",current.reference,48);
 field(form,kind==="contract"?"Phạm vi và điều khoản mẫu":kind==="advance"?"Mục đích tạm ứng mẫu":"Căn cứ quyết toán mẫu",
  "content","textarea",current.content,1500);
 if(kind==="contract")return;
 field(form,"Mã kỳ hoặc mốc thử","period","input",current.period,48);
 commercialAmount(form,kind==="advance"?"Giá trị tạm ứng mẫu":"Giá trị hóa đơn gốc mẫu","amount_vnd",current.amount_vnd);
 if(kind==="settlement"){
  const optionFor=version=>new Option(version.title+" · Bản "+version.revision+" · "+version.reference,version.id+":"+version.revision);
  remoteSelectField(form,"Bản nghiệm thu đã duyệt","technical","/api/projects/"+project.id+"/acceptance-options",optionFor,current.acceptance?optionFor(current.acceptance):null);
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
function commercialSnapshot(version,current){
 const details=el("details","");details.open=version.revision===current;
 details.append(el("summary","Bản "+version.revision+" · "+version.reference),el("p",version.content));
 if(version.period)details.append(el("p","Kỳ/mốc: "+version.period));
 if(version.acceptance){
  details.append(el("p","Nghiệm thu: Bản "+version.acceptance.revision+" · "+version.acceptance.reference),
   el("p","Hóa đơn gốc: "+version.invoice_ref+" · "+vnd.format(version.amount_vnd)));
  if(version.replacement_ref)details.append(el("p","Hóa đơn thay thế: "+version.replacement_ref+" · "+vnd.format(version.replacement_amount)));
  details.append(el("p","Giá trị được xét: "+vnd.format(version.review_amount_vnd)));
 }else if(version.amount_vnd)details.append(el("p","Giá trị mẫu: "+vnd.format(version.amount_vnd)));
 return details;
}
function renderCommercial(items,project){
 const root=$("commercial"),base="/api/projects/"+project.id+"/commercial";
 $("commercial-box").hidden=false;
 for(const [kind,label] of Object.entries(commercialKind)){
  root.append(recordForm("Lập "+label,"Trình "+label,base,x=>commercialWire({...x,kind}),form=>{
   field(form,"Tên hồ sơ "+label.toLowerCase()+" mẫu","title","input",undefined,150);
   field(form,kind==="contract"?"Mã hợp đồng gốc thử":"Mã căn cứ gốc thử","basis","input",undefined,48);
   datedField(form,"Hạn hồ sơ mẫu");
   commercialFields(form,kind,project);
  },"Đã trình hồ sơ mẫu."));
 }
 root.append(listTools("commercial","hồ sơ thương mại"));
 if(!items.length)root.append(el("p","Chưa có hồ sơ thương mại phù hợp."));
 for(const item of items){
  const latest=item.latest||item.history?.[0];
  const card=el("article","");card.className="task";card.id=item.kind+"-"+item.id;
  card.append(el("h3",item.title),el("p",commercialKind[item.kind]+" · "+item.due),
   el("p","Căn cứ gốc: "+item.basis),el("p",commercialState(item.kind,item.state)));
  if(item.actions.length){
   const form=el("form","");
   form.dataset.draftKey=`commercial:${item.id}:${item.version}`;
   if(item.actions.includes("resubmit"))commercialFields(form,item.kind,project,latest);
   else field(form,"Ý kiến xử lý nội bộ","reason","textarea",undefined,1000);
   const labels={resubmit:"Trình lại bản mẫu",return:"Trả bổ sung bản mẫu",review:"Xác nhận kiểm tra tài chính",
    approve:"Duyệt bản mẫu nội bộ",complete:"Xác nhận hoàn tất hồ sơ mẫu"};
   for(const action of item.actions){const button=el("button",labels[action]);button.value=action;form.append(button);}
   form.addEventListener("submit",e=>work(e,async()=>{
    if(!e.submitter)return;
    const active=generation;
    const data=commercialWire(Object.fromEntries(new FormData(form)));
    try{
     await mutate(form,"/api/commercial/"+item.id,"PATCH",{...data,version:item.version,action:e.submitter.value});
     if(active!==generation)return;
     if(await render())notice("Đã cập nhật hồ sơ mẫu.");
    }catch(err){if(err.status===409&&active===generation&&!(await render()))return;throw err;}
   }));
   card.append(form);
  }
  if(latest)card.append(commercialSnapshot(latest,item.revision));
  card.append(historyDisclosure("Các bản đã trình","/api/commercial/"+item.id+"/history",version=>commercialSnapshot(version,item.revision),historyPage(item)),
   historyDisclosure("Nhật ký xử lý","/api/commercial/"+item.id+"/events",event=>el("p","Bản "+event.revision+" · "+commercialState(item.kind,event.state)+" · "+event.actor+" · "+timeVN.format(event.at*1000)+": "+event.reason),historyPage(item,"events")));
  root.append(recordContext(card,item));
 }
 root.append(listPager("commercial","hồ sơ thương mại"));
}
function renderIntake(rows){
 const kinds={settlement:"Thanh quyết toán và hóa đơn",contract:"Hợp đồng hoặc dự toán",
  technical:"Hồ sơ kỹ thuật",advance:"Tạm ứng",payment:"Thanh toán dự án"};
 const states={approved:"Đã phê duyệt",completed:"Hoàn thành",cancelled:"Hủy",rejected:"Đã từ chối"};
 $("intake-samples").replaceChildren(...(rows.length?rows.map(r=>el("li",kinds[r.kind]+" · "+states[r.observed_state])):[el("li","Chưa có mẫu cấu trúc phù hợp.")]));
 attachListTools($("intake-box"),"intake-samples","mẫu cấu trúc",$("intake-samples"));
 $("intake-box").hidden=false;
}
const inboxLabels={task:"Công việc",correspondence:"Công văn",travel:"Đơn công tác",proposal:"Đề xuất vật tư",payment_case:"Hồ sơ thanh toán",technical:"Hồ sơ kỹ thuật",contract:"Hợp đồng/dự toán",advance:"Tạm ứng",settlement:"Quyết toán/hóa đơn"};
const inboxSections={task:"tasks-box",correspondence:"office-box",travel:"office-box",proposal:"proposals-box",payment_case:"payment-cases-box",technical:"technical-box",contract:"commercial-box",advance:"commercial-box",settlement:"commercial-box"};
function vietnamToday(now=new Date()){
 const parts=new Intl.DateTimeFormat("en",{timeZone:"Asia/Ho_Chi_Minh",year:"numeric",month:"2-digit",day:"2-digit"}).formatToParts(now);
 const get=type=>parts.find(part=>part.type===type).value;
 return `${get("year")}-${get("month")}-${get("day")}`;
}
async function openInboxRecord(record){
 const request=++generation;abortReads();loadState("Đang mở hồ sơ…");
 try{
  if(!projects.some(project=>project.id===record.project)){
   const project=await api("/api/projects/"+record.project);
   if(request!==generation)return;
   projects=[project,...projects];$("project").append(new Option(project.name,project.id));
  }
  $("project").value=record.project;syncNavigation(inboxSections[record.kind]);
  if(await render(record.kind==="proposal"?record.id:undefined,record.kind==="proposal"?undefined:record))focusRecord(record);
 }catch(error){if(request===generation)loadState();throw error;}
}
function renderInbox(data){
 if(!data.summary||![data.summary.total,data.summary.overdue,data.summary.today,data.matched].every(Number.isSafeInteger))
  throw new Error("Máy chủ trả về tổng quan hộp việc không hợp lệ. Hãy thử lại.");
 const rows=data.items,today=data.business_date||vietnamToday();
 for(const [id,key] of [["metric-total","total"],["metric-overdue","overdue"],["metric-today","today"]])$(id).textContent=String(data.summary[key]);
 $("inbox-count").textContent=`${rows.length} / ${data.matched} mục phù hợp · Tổng ${data.summary.total} mục cần xử lý`;
 $("inbox").replaceChildren(...(rows.length?rows.map(r=>{
  const li=el("li",""),button=el("button","");
  const name=inboxLabels[r.kind]+" · "+r.title+" · "+r.project+(r.due?" · "+r.due:" · Chưa có hạn riêng");
  button.type="button";button.setAttribute("aria-label",name);
  const title=el("span",r.title),meta=el("span",inboxLabels[r.kind]+" · "+(projects.find(p=>p.id===r.project)?.name||r.project));
  title.className="inbox-title";meta.className="inbox-meta";
  const deadline=el("span",!r.due?"Chưa có hạn riêng":r.due<today?"Quá hạn · "+r.due:r.due===today?"Hôm nay":r.due);
  deadline.className="due-badge"+(r.due&&r.due<today?" is-overdue":r.due===today?" is-today":"");
  deadline.setAttribute("aria-hidden","true");button.append(title,meta,deadline);
  button.addEventListener("click",e=>work(e,()=>openInboxRecord(r)));
  li.append(button);return li;
 }):[el("li",data.summary.total?"Không có mục phù hợp. Thử đổi bộ lọc hoặc từ khóa.":"Không có mục cần xử lý.")]));
 const nav=listPager("inbox","hộp việc");nav.dataset.moduleTools="";$("inbox").after(nav);
}
function syncNavigation(active){
 if(active)activeSection=active;
 remoteFields.get($("project"))?.updateSelection();
 const links=[...document.querySelectorAll("[data-section]")];
 const project=currentProject(),restricted=["finance-box","audit-box","intake-box"];
 for(const link of links){
  const section=$(link.dataset.section);
  const permitted=identity&&section&&(project?(!restricted.includes(section.id)||project.role==="manager"):["inbox-box","templates-box"].includes(section.id));
  link.hidden=!permitted;if(section)section.hidden=!permitted;
 }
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
function focusSection(id){
 const target=$(id);if(!target||target.hidden)return;
 target.tabIndex=-1;target.focus({preventScroll:true});target.scrollIntoView({block:"start"});
}
async function navigateSection(id){
 const link=[...document.querySelectorAll("[data-section]")].find(item=>item.dataset.section===id&&!item.hidden),target=$(id);
 if(!identity||!link||!target||target.hidden)return;
 syncNavigation(id);if(await render())focusSection(id);
}
function datedField(form,label){
 const date=field(form,label,"due","input",undefined,10);
 date.type="date";
 return date;
}
function renderOffice(travel,correspondence,project){
 const root=$("office"),path="/api/projects/"+project.id,manager=project.role==="manager";
 $("office-box").hidden=false;
 root.append(el("h3","Đơn đi công tác"),recordForm("Lập đơn không kèm chi phí","Gửi đơn",path+"/travel",x=>x,
  form=>{
   field(form,"Tên đơn","title","input",undefined,150);
   field(form,"Mục đích","purpose","textarea",undefined,1500);
   datedField(form,"Ngày công tác");
  },"Đã gửi đơn."));
 root.append(listTools("travel","đơn công tác"));
 if(!travel.length)root.append(el("p","Chưa có đơn công tác phù hợp."));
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
    await mutate(form,"/api/travel/"+t.id,"PATCH",{outcome:e.submitter.value,reason:reason.value});
    if(active!==generation)return;
    if(await render())notice("Đã lưu quyết định về đơn.");
   }));
   card.append(form);
  }
  root.append(recordContext(card,t));
 }
 root.append(listPager("travel","đơn công tác"));
 root.append(el("h3","Công văn đến"));
 if(manager)root.append(recordForm("Giao công văn","Giao xử lý",path+"/correspondence",x=>x,
  form=>{
   field(form,"Tên công văn","title","input",undefined,150);
   datedField(form,"Hạn xử lý");
   remoteSelectField(form,"Người xử lý","assignee",path+"/members",member=>new Option(member.name,member.user));
  },"Đã giao công văn."));
 root.append(listTools("correspondence","công văn"));
 if(!correspondence.length)root.append(el("p","Chưa có công văn phù hợp."));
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
  root.append(recordContext(card,item));
 }
 root.append(listPager("correspondence","công văn"));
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
 const attempt=++sessionGeneration;generation++;abortReads();
 const data=Object.fromEntries(new FormData(e.target));const user=await api("/api/login","POST",data);
 if(attempt!==sessionGeneration)return;
 e.target.reset();await login(user);
}));
$("logout").addEventListener("click",e=>work(e,async()=>{
 const active=sessionGeneration;await api("/api/logout","POST",{});if(active===sessionGeneration)loggedOut();
}));
$("project").addEventListener("change",()=>{if($("project-options"))$("project-options").open=false;notice();render().catch(showError);});
$("assign-form").addEventListener("submit",e=>work(e,async()=>{
 const active=generation;
 const project=$("project").value, data=Object.fromEntries(new FormData(e.target));
 const saved=await mutate(e.target,"/api/projects/"+project+"/tasks","POST",data);
 if(active!==generation)return;
 e.target.reset();const record={kind:"task",id:saved.id};
 if(await render(undefined,record)){notice("Đã giao việc.");focusRecord(record);}
}));
$("retry-load")?.addEventListener("click",e=>work(e,()=>projects.length?render():login(identity)));
$("inbox-search").maxLength=100;
$("inbox-search")?.addEventListener("input",()=>{
 resetPage(pageState("inbox"));clearTimeout(inboxTimer);generation++;abortReads();
 $("inbox-box").dataset.loadState="loading";loadState("Đang tìm trong hộp việc…");
 inboxTimer=setTimeout(()=>render().catch(showError),250);
});
$("inbox-filter")?.addEventListener("change",()=>{resetPage(pageState("inbox"));render().catch(showError);});
for(const link of document.querySelectorAll("[data-section]"))link.addEventListener("click",event=>{event.preventDefault();navigateSection(link.dataset.section).catch(showError);});
$("section-switcher")?.addEventListener("change",event=>navigateSection(event.target.value).catch(showError));
const startupSession=sessionGeneration;
api("/api/me").then(user=>{if(startupSession===sessionGeneration)return login(user);}).catch(error=>{
 if(startupSession===sessionGeneration&&error.status!==401)showError(error);
});
