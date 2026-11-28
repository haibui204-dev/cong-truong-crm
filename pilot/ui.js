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
 const button=e.target.querySelector?.("button") || e.currentTarget;
 e.preventDefault();notice();button.disabled=true;
 try{await fn();}catch(err){notice(err.message);if(err.status===401)loggedOut();}
 finally{button.disabled=false;}
}
function loggedOut(){
 generation++;identity=null;projects=[];
 $("desk").hidden=true;$("login").hidden=false;
 $("tasks").replaceChildren();$("audit").replaceChildren();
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
async function render(){
 const request=++generation,project=projects.find(p=>p.id===$("project").value);
 $("assign").hidden=true;$("audit-box").hidden=true;$("tasks").replaceChildren();$("audit").replaceChildren();
 if(!project)return;
 const path="/api/projects/"+project.id;
 const manager=project.role==="manager";
 const [tasks,members,audit]=await Promise.all([api(path+"/tasks"),manager?api(path+"/members"):[],manager?api(path+"/audit"):[]]);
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
