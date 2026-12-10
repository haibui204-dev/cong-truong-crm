'use strict';
const C=CRM;
const qs=(q,el=document)=>el.querySelector(q);
const view=qs('#view'),dialog=qs('#modal'),role=qs('#role'),toastEl=qs('#toast');
const STORE='cong-trinh-crm-pilot-v1';
const routes={
 overview:['Tổng quan','grid'],projects:['Dự án','building'],tasks:['Công việc','check'],proposals:['Đề xuất & đơn từ','file'],finance:['Tài chính','coins'],customers:['Khách hàng','users'],assistant:['Review & Plan','spark']
};
const svg={
 grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
 building:'M3 21h18M5 21V7l8-4v18m0-12 6 3v9M8 9h1m-1 4h1m-1 4h1m7-2h1m-1 3h1',
 check:'M9 5h8a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h1m1-2h6v4H9zM8 14l2 2 5-5',
 file:'M7 3h7l4 4v14H6V3h1zm7 0v5h4M9 12h6m-6 4h6',
 coins:'M4 6c0 2 3 3 8 3s8-1 8-3-3-3-8-3-8 1-8 3zm0 0v6c0 2 3 3 8 3s8-1 8-3V6M4 12v6c0 2 3 3 8 3s8-1 8-3v-6',
 users:'M16 20v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2m20 0v-2a4 4 0 0 0-3-4M13 6a4 4 0 1 1-8 0 4 4 0 0 1 8 0zm4-4a4 4 0 0 1 0 8',
 spark:'M12 2l2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5L12 2zM20 2v4m-2-2h4',
 plus:'M12 4v16M4 12h16',arrow:'M4 12h15m-5-5 5 5-5 5',clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0zM12 7v5l3 2',copy:'M8 8h12v12H8zM16 4H4v12',
};
const icon=n=>'<svg aria-hidden="true" class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+svg[n]+'"/></svg>';
const art=`<svg class="hero-art" viewBox="0 0 438 234" fill="none" aria-hidden="true">
<defs><pattern id="dots" width="12" height="12" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".9" fill="currentColor" opacity=".31"/></pattern><linearGradient id="fade"><stop stop-color="white" stop-opacity="0"/><stop offset=".53" stop-color="white"/></linearGradient><mask id="reveal"><rect width="438" height="234" fill="url(#fade)"/></mask></defs>
<rect x="2" y="2" width="435" height="230" fill="url(#dots)" mask="url(#reveal)"/>
<g stroke="currentColor" stroke-width="1.25" stroke-linejoin="round">
<path opacity=".65" d="M8 192 210 237 439 149M42 206 247 134 437 175m-340 52 210-80m-151 83 205-71m-127 72 182-67m-395 39 158-53 210 46m-318-11 198 53m-140-73 202 52m-142-67 202 53"/>
<path fill="#83d4a7" fill-opacity=".11" d="M74 154 175 118 251 138v53l-99 38-78-22z"/>
<path d="M74 154l78 22 99-38m-99 38v53M74 180l78 23 99-38M94 159v53m20-47v53m20-46v52m39-55v52m20-62v55m20-62v54m20-61v54"/>
<path fill="#83d4a7" fill-opacity=".19" d="M185 77l91-34 55 15v129l-91 37-55-17z"/>
<path d="M185 77l55 16 91-35m-91 35v131m-55-119 55 16 91-35m-91 61-55-16m55 16 91-35m-91 61-55-16m55 16 91-35m-91 61-55-16m55 16 91-35M203 82v131m19-126v133m36-135v131m18-138v131m18-139v132m19-140v132"/>
<path stroke-width="1.7" d="M351 204V32L272 55m79-23 70 14m-70-14-31 38 101-24m-70-14 18 32m30-21v62m-5 0h10v8h-10zm-9 99h-71m31-163 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12 10 12-10 12"/>
<path stroke-dasharray="3 5" opacity=".8" d="M183 68V44l94-35 55 15v19M68 144l101-36m162 90 74-29"/>
</g></svg>`;
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const actorName=a=>C.people[a]?.name||'—', fmt=n=>C.money.format(n);
const project=id=>C.get(state.projects,id)?.name||'—';
const customer=id=>C.get(state.customers,id)?.name||'—';
const statusTone={done:'green',approved:'green',doing:'sky',reviewed:'sky',submitted:'amber',returned:'amber',blocked:'red',rejected:'red',active:'green',planned:'amber'};
const pill=(s,t)=>'<span class="pill '+(t||'')+'">'+esc(s)+'</span>';
const badge=(s,map)=>pill(map[s]||'—',statusTone[s]);
const date=()=>C.today();
const deadline=d=>d<date()?pill('Quá hạn','red'):d===date()?pill('Hôm nay','amber'):esc(C.formatDate(d));
const btn=(label,action,variant='',ic='',id='')=>'<button type="button" class="btn '+variant+'" data-action="'+action+'"'+(id?' data-id="'+esc(id)+'"':'')+'>'+(ic?icon(ic):'')+esc(label)+'</button>';
const linkBtn=(label,target,variant='',ic='')=>'<a class="btn '+variant+'" href="#'+target+'">'+(ic?icon(ic):'')+esc(label)+'</a>';
const txtbtn=(label,action,id)=>'<button type="button" class="textbtn" data-action="'+action+'" data-id="'+esc(id)+'">'+esc(label)+'</button>';
const empty=text=>'<div class="empty">'+esc(text)+'</div>';
const box=(i,t='')=>'<span class="boxicon '+t+'">'+icon(i)+'</span>';
const heading=(k,t,p,a='')=>'<div class="page-head"><div><div class="overline">'+esc(k)+'</div><h1 tabindex="-1">'+esc(t)+'</h1><p>'+esc(p)+'</p></div>'+a+'</div>';
const section=(t,p='',a='')=>'<div class="section-head"><div><h2>'+esc(t)+'</h2>'+(p?'<p>'+esc(p)+'</p>':'')+'</div>'+a+'</div>';
const groups={
  tasks:{q:'',project:'',status:'',scope:'all'},
  proposals:{q:'',project:'',status:'',kind:''}
};
let state,cachedRole='pm',storageOK=true;
try{const saved=JSON.parse(localStorage.getItem(STORE)||'null');if(saved?.state?.version===1){state=saved.state;cachedRole=saved.actor;}}catch(_){storageOK=false;}
state??=C.seed();
let actor=Object.hasOwn(C.people,cachedRole)?cachedRole:'pm';
let route='overview',aiMode='plan',toastTimer,focusBack=null;
function save(){
  try{localStorage.setItem(STORE,JSON.stringify({state,actor}));}
  catch(_){storageOK=false;showToast('Không lưu được trên thiết bị. Dữ liệu chỉ còn đến khi đóng hoặc tải lại trang.');}
}
function showToast(text){
  clearTimeout(toastTimer);toastEl.textContent=text;toastEl.hidden=false;
  toastTimer=setTimeout(()=>{toastEl.hidden=true;},3800);
}
function nav(){
 const q=C.queue(state,actor);
 qs('#nav').innerHTML=Object.entries(routes).map(([key,[label,ic]])=>'<a class="nav-link" href="#'+key+'"'+(key===route?' aria-current="page"':'')+'>'+icon(ic)+esc(label)+(key==='overview'&&q.proposals.length?'<span class="nav-count">'+q.proposals.length+'</span>':'')+'</a>').join('');
 qs('#crumb').textContent=routes[route][0];
 qs('#initials').textContent=C.people[actor].initials;
 role.value=actor;
}
role.innerHTML=Object.entries(C.people).map(([key,p])=>'<option value="'+key+'">'+esc(p.name+' · '+p.role)+'</option>').join('');
role.onchange=()=>{actor=role.value;save();render();showToast('Đã đổi vai trò thử nghiệm.');};
function kpi(i,title,val,sub,tone=''){return '<article class="kpi"><div class="kpi-top">'+box(i,tone)+esc(title)+'</div><div class="kpi-value">'+esc(val)+'</div><small>'+esc(sub)+'</small></article>';}
function line(r,kind){
 const task=kind==='task', overdue=r.due<date();
 return '<div class="list-row">'+box(task?'check':'file',task?'':'sky')+'<div class="row-body"><div class="row-title">'+esc(r.title)+'</div><div class="row-note">'+esc(project(r.project))+' · '+esc(C.formatDate(r.due))+'</div></div>'+
 (overdue?pill('Quá hạn','red'):task?badge(r.status,C.taskStates):badge(r.status,C.states))+
 txtbtn('Mở',task?'task-detail':'proposal-detail',r.id)+'</div>';
}
function overview(){
 const q=C.queue(state,actor), active=state.projects.filter(p=>p.phase==='active').length;
 const remaining=state.proposals.reduce((a,r)=>a+C.outstanding(state,r),0);
 return '<section class="hero"><div class="hero-body"><div class="hero-kicker">TRUNG TÂM ĐIỀU HÀNH · '+esc(C.formatDate(date()))+'</div>'+
 '<h1>Xin chào, '+esc(actorName(actor))+'</h1><p>Nắm tiến độ công trình, xử lý việc đến hạn và theo dõi hồ sơ trong cùng một không gian.</p><div class="hero-actions">'+
 (actor==='pm'?btn('Giao việc','add-task','light','plus'):linkBtn('Xem công việc','tasks','light','check'))+
 btn('Tạo hồ sơ','add-proposal','ghost','file')+'</div></div>'+art+'</section>'+
 '<div class="kpis">'+kpi('building','Dự án triển khai',active,'Trong '+state.projects.length+' dự án')+
 kpi('clock','Việc của tôi',q.tasks.length,q.late.length+' quá hạn','rose')+
 kpi('file','Hồ sơ đến lượt tôi',q.proposals.length,'Chờ rà soát, quyết định hoặc bổ sung','sand')+
 kpi('coins','Còn phải trả',fmt(remaining),'Công nợ xác nhận trừ đã ghi trả','sky')+'</div>'+
 '<div class="split"><section class="panel">'+section('Việc của tôi','Sắp xếp theo hạn',linkBtn('Tất cả','tasks','small','arrow'))+'<div class="rowlist">'+(q.tasks.slice(0,4).map(r=>line(r,'task')).join('')||empty('Không có công việc đang mở.'))+'</div></section>'+
 '<section class="panel">'+section('Hồ sơ đến lượt tôi','Theo vai trò đang chọn',linkBtn('Tất cả','proposals','small','arrow'))+'<div class="rowlist">'+(q.proposals.slice(0,4).map(r=>line(r,'proposal')).join('')||empty('Không có hồ sơ cần xử lý.'))+'</div></section></div>';
}
function outputProject(p){
 const tasks=state.tasks.filter(t=>t.project===p.id);
 const done=tasks.filter(t=>t.status==='done').length, percent=tasks.length?Math.round(done/tasks.length*100):0;
 return '<article class="project-card"><div class="project-top">'+box('building',p.color==='mint'?'':p.color)+badge(p.phase,C.projectStates)+'</div><h2>'+esc(p.name)+'</h2><p class="muted">'+esc(customer(p.customer))+'</p><div class="project-meta"><span>'+esc(p.id)+'</span><span>'+esc(p.location||'Chưa có địa điểm')+'</span><span>Hạn '+esc(C.formatDate(p.due))+'</span></div><div class="project-meta"><strong>'+done+'/'+tasks.length+' việc xong</strong><span>'+percent+'%</span></div><div class="bar" role="progressbar" aria-label="Tiến độ theo số công việc" aria-valuenow="'+percent+'"><span style="width:'+percent+'%"></span></div>'+txtbtn('Xem phạm vi và công việc','project-detail',p.id)+'</article>';
}
function projects(){
 return heading('DỰ ÁN','Dự án xây dựng','Phạm vi, mốc bàn giao và tiến độ theo số công việc.',actor==='pm'?btn('Tạo dự án','add-project','primary','plus'):'')+
 '<div class="projects">'+state.projects.map(outputProject).join('')+'</div>';
}
const options=(map,value,blank='')=>(blank?'<option value="">'+esc(blank)+'</option>':'')+
 Object.entries(map).map(([key,label])=>'<option value="'+esc(key)+'"'+(String(value)===key?' selected':'')+'>'+esc(label)+'</option>').join('');
const projectOptions=()=>Object.fromEntries(state.projects.map(r=>[r.id,r.name]));
const customerOptions=()=>Object.fromEntries(state.customers.map(r=>[r.id,r.name]));
const peopleOptions=()=>Object.fromEntries(Object.entries(C.people).map(([k,p])=>[k,p.name+' · '+p.role]));
const table=(labels,rows,description)=>'<div class="table-wrap" tabindex="0" role="region" aria-label="'+esc(description)+'"><table class="table"><thead><tr>'+labels.map(l=>'<th scope="col">'+esc(l)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(col=>'<td>'+col+'</td>').join('')+'</tr>').join('')+'</tbody></table></div>';
const toolField=(key,label,content)=>'<label>'+esc(label)+content+'</label>';
const filtSelect=(key,label,values,value,all)=>toolField(key,label,'<select data-filter="'+key+'">'+options(values,value,all)+'</select>');
const filterSearch=g=>toolField('q','Tìm kiếm','<input type="search" data-filter="q" value="'+esc(g.q)+'" placeholder="Tên hoặc mã">');
const resultsBox=(count,body)=>'<div id="results"><div class="filters-result" id="results-count" role="status" aria-live="polite">'+count+'</div><div id="results-body">'+body+'</div></div>';
function taskRows(){
 const g=groups.tasks;
 const found=state.tasks.filter(r=>(!g.q||[r.title,r.id].some(v=>v.toLocaleLowerCase('vi').includes(g.q.toLocaleLowerCase('vi'))))&&(!g.project||g.project===r.project)&&(!g.status||g.status===r.status)&&(g.scope!=='mine'||r.owner===actor));
 return {count:found.length+' công việc',body:found.length?table(['Công việc','Dự án','Người thực hiện','Hạn','Trạng thái'],found.map(r=>[txtbtn(r.title,'task-detail',r.id)+'<div class="row-note">'+esc(r.id)+'</div>',esc(project(r.project)),esc(actorName(r.owner)),r.status==='done'?esc(C.formatDate(r.due)):deadline(r.due),badge(r.status,C.taskStates)]),'Danh sách công việc'):empty('Không tìm thấy công việc phù hợp.') };
}
function tasks(){
 const g=groups.tasks;
 const {count,body}=taskRows();
 return heading('TIẾN ĐỘ','Công việc','Giao việc với một người chịu trách nhiệm, hạn và kết quả cần bàn giao.',actor==='pm'?btn('Giao việc','add-task','primary','plus'):'')+
 '<section class="panel"><div class="toolbar">'+filterSearch(g)+filtSelect('project','Dự án',projectOptions(),g.project,'Tất cả dự án')+filtSelect('status','Trạng thái',C.taskStates,g.status,'Tất cả trạng thái')+filtSelect('scope','Phạm vi',{all:'Tất cả công việc',mine:'Việc của tôi'},g.scope,'')+'</div>'+resultsBox(count,body)+'</section>';
}
function proposalRows(){
 const g=groups.proposals;
 const found=state.proposals.filter(r=>(!g.q||[r.title,r.id].some(v=>v.toLocaleLowerCase('vi').includes(g.q.toLocaleLowerCase('vi'))))&&(!g.project||g.project===r.project)&&(!g.status||g.status===r.status)&&(!g.kind||g.kind===r.kind));
 return {count:found.length+' hồ sơ',body:found.length?table(['Hồ sơ','Dự án','Loại','Hạn','Trạng thái'],found.map(r=>[txtbtn(r.title,'proposal-detail',r.id)+'<div class="row-note">'+esc(r.id)+'</div>',esc(project(r.project)),esc(C.kinds[r.kind]),esc(C.formatDate(r.due)),requestBadge(r)]),'Danh sách hồ sơ'):empty('Không tìm thấy hồ sơ phù hợp.') };
}
function proposals(){
 const g=groups.proposals;
 const {count,body}=proposalRows();
 return heading('HỒ SƠ','Đề xuất & đơn từ','Tách người lập, người rà soát và quyết định trong giao diện mô phỏng.',btn('Tạo hồ sơ','add-proposal','primary','plus'))+
 '<section class="panel"><div class="toolbar">'+filterSearch(g)+filtSelect('project','Dự án',projectOptions(),g.project,'Tất cả dự án')+filtSelect('status','Trạng thái',C.states,g.status,'Tất cả trạng thái')+filtSelect('kind','Loại hồ sơ',C.kinds,g.kind,'Tất cả loại')+'</div>'+resultsBox(count,body)+'</section>';
}
function finance(){
 const p=state.proposals.filter(C.payable), a=p.reduce((s,r)=>s+C.approved(r),0), debt=p.reduce((s,r)=>s+C.recognized(state,r),0), paid=p.reduce((s,r)=>s+C.paid(state,r),0), pending=p.filter(r=>['submitted','reviewed'].includes(r.status)).reduce((s,r)=>s+r.amount,0);
 return heading('ĐỐI CHIẾU','Tài chính dự án','Không phải sổ kế toán, không chuyển tiền và không theo dõi tài khoản ngân hàng.')+
 '<div class="kpis">'+kpi('file','Đang trình',fmt(pending),'Chưa được duyệt','sand')+kpi('check','Đã duyệt',fmt(a),'Không tự tạo công nợ')+kpi('coins','Công nợ xác nhận',fmt(debt),'Đã ghi trả '+fmt(paid),'sky')+kpi('clock','Còn phải trả',fmt(debt-paid),'Công nợ xác nhận trừ đã ghi trả','rose')+'</div>'+
 '<section class="panel">'+section('Đề nghị thanh toán','Chỉ kế toán mô phỏng xác nhận công nợ và ghi nhận các khoản đã trả.')+
 (p.length?table(['Hồ sơ','Đề nghị','Đã duyệt','Công nợ','Đã ghi trả','Còn phải trả','Xử lý'],p.map(r=>[txtbtn(r.title,'proposal-detail',r.id)+'<div class="row-note">'+esc(project(r.project))+'</div>',esc(fmt(r.amount)),esc(fmt(C.approved(r))),C.recognized(state,r)?esc(fmt(C.recognized(state,r))):C.approved(r)?pill('Chưa xác nhận','amber'):'—',esc(fmt(C.paid(state,r))),C.recognized(state,r)?esc(fmt(C.outstanding(state,r))):'—',actor==='finance'&&C.approved(r)&&!C.recognized(state,r)?btn('Xác nhận công nợ','add-obligation','small','',r.id):actor==='finance'&&C.outstanding(state,r)>0?btn('Ghi nhận đã trả','add-payment','small','',r.id):'']),'Đối chiếu thanh toán'):empty('Chưa có đề nghị thanh toán.'))+'</section>';
}
function customers(){
 return heading('QUAN HỆ DỰ ÁN','Khách hàng','Danh bạ tổ chức, đầu mối và bước theo dõi tiếp theo.',actor==='pm'?btn('Thêm khách hàng','add-customer','primary','plus'):'')+
 '<div class="people-grid">'+state.customers.map(c=>'<article class="person-card"><div class="project-top">'+box('users','sky')+badge(c.stage,C.customerStages)+'</div><h2>'+esc(c.name)+'</h2><p class="muted">'+esc(c.type)+'</p><div class="project-meta"><span>'+esc(c.id)+'</span><span>'+state.projects.filter(x=>x.customer===c.id).length+' dự án</span></div><p class="row-title">Đầu mối</p><p class="row-note">'+esc(c.contact||'Chưa có')+'</p><p class="row-title" style="margin-top:9px">Bước tiếp theo</p><p class="row-note">'+esc(c.next||'Chưa có')+'</p></article>').join('')+'</div>';
}
function assistant(){
 return heading('TRỢ LÝ SOẠN THẢO','Review & Plan','Dùng ChatGPT để đặt câu hỏi rà soát hoặc lập kế hoạch, không gắn API vào CRM.')+
 '<div class="split"><section class="panel">'+section('Tạo đoạn yêu cầu','Chỉ dữ liệu tổng hợp từ bản thử.')+
 '<div class="toolbar"><label>Chế độ<select id="ai-mode">'+options({plan:'Lập kế hoạch 7 ngày',review:'Rà soát hồ sơ'},aiMode)+'</select></label></div>'+
 '<label class="field">Nội dung có thể sao chép<textarea id="ai-text" class="ai-text" readonly></textarea></label><div class="actionrow">'+
 btn('Sao chép','copy-ai','primary','copy')+'<a class="btn" href="https://chatgpt.com/" target="_blank" rel="noopener noreferrer">Mở ChatGPT '+icon('arrow')+'</a></div></section>'+
 '<section class="panel">'+section('Kiểm soát dữ liệu')+'<div class="notice">Không có dữ liệu nào được gửi tự động. Không dán hồ sơ thật, tên, chứng từ, số tài khoản hoặc dữ liệu khách hàng vào đây.</div><ol class="simple-list"><li>Chọn mục tiêu và đọc lại đoạn yêu cầu đã lược dữ liệu.</li><li>Tự mở phiên ChatGPT của bạn và chỉ dán phần được phép.</li><li>Kiểm chứng câu trả lời. Mọi phê duyệt và ghi nhận vẫn do người có thẩm quyền thực hiện.</li></ol><p class="row-note">Giới hạn sử dụng áp dụng trong ChatGPT; bản thử không có khóa API, không bật AI nền.</p></section></div>';
}
const screens={overview,projects,tasks,proposals,finance,customers,assistant};
function render(focus=false){
 nav();view.innerHTML=screens[route]();
 if(!storageOK)view.insertAdjacentHTML('afterbegin','<div class="notice warm">Không thể lưu dữ liệu trong trình duyệt này. Các thay đổi chỉ dùng trong phiên hiện tại.</div>');
 if(route==='assistant')qs('#ai-text').value=C.aiContext(state,aiMode);
 if(focus){const h=qs('h1',view);if(h){h.tabIndex=-1;h.focus({preventScroll:true});}}
}
function setRoute(focus){
 const key=location.hash.slice(1);
 route=Object.hasOwn(routes,key)?key:'overview';render(focus);
}
window.addEventListener('hashchange',()=>{if(dialog.open)dialog.close();setRoute(true);window.scrollTo({top:0});});
qs('.skip')?.addEventListener('click',e=>{e.preventDefault();view.focus({preventScroll:true});view.scrollIntoView();});
function updateFilter(e){
 let key=e.target.dataset.filter;
 if(key&&groups[route]){
   if((e.type==='input'&&key!=='q')||(e.type==='change'&&key==='q'))return;
   groups[route][key]=e.target.value;
   const {count,body}=route==='tasks'?taskRows():proposalRows();
   qs('#results-body').innerHTML=body;
   const countEl=qs('#results-count');
   if(countEl&&countEl.textContent!==count)countEl.textContent=count;
 }
 if(e.target.id==='ai-mode'&&e.type==='change'){aiMode=e.target.value;qs('#ai-text').value=C.aiContext(state,aiMode);}
}
view.addEventListener('input',updateFilter);
view.addEventListener('change',updateFilter);
const input=(name,type,v='',req=false,extra='')=>'<input name="'+name+'" type="'+type+'" value="'+esc(v)+'" '+(req?'required ':'')+extra+'>';
const select=(name,m,v,emptyLabel='')=>'<select name="'+name+'" required>'+options(m,v,emptyLabel)+'</select>';
const area=(name,v='',req=false,max=600)=>'<textarea name="'+name+'" maxlength="'+max+'" '+(req?'required':'')+'>'+esc(v)+'</textarea>';
const field=(label,content,full=false,marker='')=>'<label '+(marker?'data-field="'+marker+'" ':'')+'class="field'+(full?' full':'')+'">'+esc(label)+content+'</label>';
const meta=(label,value)=>'<div><dt>'+esc(label)+'</dt><dd>'+value+'</dd></div>';
const textData=v=>esc(v||'—');
const submit=(label='Lưu')=>'<button type="submit" class="btn primary">'+esc(label)+'</button>';
const closeBtn='<button type="button" class="modal-close" data-action="close-modal" aria-label="Đóng">✕</button>';
function frame(k,t,body){
 if(!dialog.open)focusBack=document.activeElement;
 dialog.innerHTML='<div class="modal-inner"><div class="modal-head"><div><div class="overline">'+esc(k)+'</div><h2 id="modal-title" tabindex="-1">'+esc(t)+'</h2></div>'+closeBtn+'</div>'+body+'</div>';
 if(!dialog.open)dialog.showModal();
 qs('#modal-title').focus();
}
function form(k,t,fields,handler,label='Lưu',notice=''){
 frame(k,t,notice+'<form><div class="form-grid">'+fields+'</div><p class="error" tabindex="-1"></p><div class="actionrow">'+submit(label)+btn('Hủy','close-modal')+'</div></form>');
 const fm=qs('form',dialog);
 fm.onsubmit=e=>{
   e.preventDefault();
   const data=Object.fromEntries(new FormData(fm));
   try{handler(data);save();render();if(storageOK)showToast('Đã lưu trên bản thử.');}
   catch(err){const er=qs('.error',fm);er.textContent=err.message;er.focus();}
 };
 return fm;
}
dialog.addEventListener('close',()=>{if(focusBack?.isConnected)focusBack.focus();focusBack=null;});
const finish=()=>dialog.close();
function addTask(preset){
 form('PHÂN CÔNG','Giao việc',
  field('Tên công việc',input('title','text','',true,'maxlength=120'),true)+
  field('Dự án',select('project',projectOptions(),preset,'Chọn dự án'))+
  field('Người chịu trách nhiệm',select('owner',peopleOptions(),'','Chọn một người'))+
  field('Hạn hoàn thành',input('due','date',C.shift(date(),1),true))+
  field('Ưu tiên',select('priority',{normal:'Bình thường',high:'Cao'},'normal'))+
  field('Hạng mục',input('workstream','text','',false,'maxlength=120 placeholder="VD: Hoàn thiện, MEP"'),true)+
  field('Phạm vi / kết quả bàn giao',area('note','',true),true)+
  field('Tiêu chí hoàn thành',area('acceptance','',true,500),true),
  f=>{C.addTask(state,actor,f);finish();},'Giao việc');
}
function addProject(){
 form('KHỞI TẠO','Tạo dự án',
  field('Tên dự án',input('name','text','',true,'maxlength=120'),true)+
  field('Khách hàng',select('customer',customerOptions(),'','Chọn khách hàng'))+
  field('Địa điểm',input('location','text','',false,'maxlength=120'))+
  field('Mốc bàn giao',input('due','date',C.shift(date(),30),true))+
  field('Giai đoạn',select('phase',C.projectStates,'planned'))+
  field('Phạm vi dự án',area('scope','',true),true),
  f=>{C.addProject(state,actor,f);finish();},'Tạo dự án');
}
function addCustomer(){
 form('DANH BẠ','Thêm khách hàng',
  field('Tên tổ chức',input('name','text','',true,'maxlength=120'),true)+
  field('Loại',select('type',{'Chủ đầu tư':'Chủ đầu tư','Tổng thầu':'Tổng thầu','Nhà cung cấp':'Nhà cung cấp','Nhà thầu phụ':'Nhà thầu phụ','Đơn vị tư vấn':'Đơn vị tư vấn','Khác':'Khác'},'Chủ đầu tư'))+
  field('Trạng thái',select('stage',C.customerStages,'lead'))+
  field('Đầu mối / phòng ban (mẫu)',input('contact','text','',false,'maxlength=120'),true)+
  field('Bước tiếp theo',input('next','text','',false,'maxlength=120'),true),
  f=>{C.addCustomer(state,actor,f);finish();},'Thêm khách hàng');
}
function projectDetail(id){
 const p=C.get(state.projects,id);if(!p)return;
 const ts=state.tasks.filter(t=>t.project===id);
 frame(p.id,p.name,'<dl class="meta-grid">'+meta('Khách hàng',textData(customer(p.customer)))+meta('Giai đoạn',badge(p.phase,C.projectStates))+meta('Quản lý',textData(actorName(p.manager)))+meta('Mốc bàn giao',esc(C.formatDate(p.due)))+'</dl><h3 class="row-title">Phạm vi</h3><p class="detail-text">'+esc(p.scope)+'</p><div class="section-gap">'+section('Công việc của dự án')+'</div>'+(ts.map(t=>line(t,'task')).join('')||empty('Chưa giao việc.'))+(actor==='pm'?'<div class="actionrow">'+btn('Giao việc trong dự án','add-task','primary','plus',id)+'</div>':''));
}
function taskDetail(id){
 const t=C.get(state.tasks,id);if(!t)return;
 const can=actor==='pm'||t.owner===actor;
 frame(t.id,t.title,'<dl class="meta-grid">'+meta('Dự án',textData(project(t.project)))+meta('Người thực hiện',textData(actorName(t.owner)))+meta('Hạng mục',textData(t.workstream))+meta('Hạn hoàn thành',esc(C.formatDate(t.due)))+meta('Ưu tiên',t.priority==='high'?pill('Cao','amber'):pill('Bình thường'))+meta('Trạng thái',badge(t.status,C.taskStates))+'</dl>'+
 '<h3 class="row-title">Phạm vi / kết quả bàn giao</h3><p class="detail-text">'+textData(t.note)+'</p><h3 class="row-title section-gap">Tiêu chí hoàn thành</h3><p class="detail-text">'+textData(t.acceptance)+'</p>'+
 (can?'<form class="summary-row">'+field('Cập nhật trạng thái',select('status',C.taskStates,t.status))+'<p class="error" tabindex="-1"></p><div class="actionrow">'+submit('Cập nhật')+'</div></form>':''));
 if(can){const fm=qs('form',dialog);fm.onsubmit=e=>{e.preventDefault();try{C.taskStatus(state,actor,id,new FormData(fm).get('status'));save();render();taskDetail(id);if(storageOK)showToast('Đã cập nhật trạng thái.');}catch(err){const er=qs('.error',fm);er.textContent=err.message;er.focus();}};}
}
function proposalForm(id=''){
 const old=id?C.get(state.proposals,id):null,r=old||{};
 const fm=form('HỒ SƠ',old?'Sửa hồ sơ':'Tạo hồ sơ',
  field('Tiêu đề',input('title','text',r.title,true,'maxlength=120'),true)+
  field('Dự án',select('project',projectOptions(),r.project,'Chọn dự án'))+
  field('Loại hồ sơ',old?'<span>'+esc(C.kinds[r.kind])+'</span>':select('kind',C.kinds,'payment'))+
  field('Hạn xử lý',input('due','date',r.due||C.shift(date(),2),true))+
  field('Số tiền đề nghị (VND)',input('amount','number',r.amount,false,'min=0 max=1000000000000 step=1'),'','amount')+
  field('Nội dung hồ sơ (chỉ dữ liệu giả)',area('detail',r.detail,true,1000),true)+
  field('Tham chiếu chứng từ (mẫu, không tải tệp)',area('evidence',r.evidence,false,500),true),
  f=>{const updated=old?C.editProposal(state,actor,id,f):C.addProposal(state,actor,f);proposalDetail(updated.id);},old?'Lưu sửa đổi':'Lưu nháp');
 const sync=()=>{
  const k=old?r.kind:fm.elements.kind.value;
  qs('[data-field="amount"]',fm).hidden=C.noMoney(k);
  fm.elements.amount.disabled=C.noMoney(k);
  fm.elements.amount.required=k==='payment';
 };
 if(!old)fm.elements.kind.addEventListener('change',sync);sync();
}
const eventDate=iso=>new Intl.DateTimeFormat('vi-VN',{timeZone:'Asia/Ho_Chi_Minh',dateStyle:'short',timeStyle:'short'}).format(new Date(iso));
const actionLabels={submit:'Gửi rà soát',review:'Xác nhận đã rà soát',return:'Yêu cầu bổ sung',approve:'Phê duyệt mẫu',reject:'Không duyệt'};
function requestBadge(r){
 return r.kind==='letter'&&r.status==='approved'?pill('Đã xử lý mẫu','green'):badge(r.status,C.states);
}
function proposalDetail(id){
 const r=C.get(state.proposals,id);if(!r)return;
 const labels={...actionLabels,...(r.kind==='letter'?{approve:'Xác nhận đã xử lý mẫu'}:{})};
 const canEdit=r.owner===actor&&['draft','returned'].includes(r.status);
 let actions=(canEdit?btn('Sửa hồ sơ','edit-proposal','', '',id):'')+C.options(r,actor).map(a=>btn(labels[a],'trans-'+a,a==='approve'||a==='submit'?'primary':a==='reject'?'red':'','',id)).join('');
 if(actor==='finance'&&C.approved(r)>0&&!C.recognized(state,r))actions+=btn('Xác nhận công nợ','add-obligation','primary','',id);
 if(actor==='finance'&&C.outstanding(state,r)>0)actions+=btn('Ghi nhận đã trả','add-payment','primary','',id);
 const o=C.obligation(state,r), movements=state.settlements.filter(x=>x.proposal===id);
 let financeView='';
 if(C.payable(r)&&C.approved(r)>0)financeView='<div class="notice">'+(o?'Công nợ xác nhận: '+esc(fmt(o.amount))+' · '+esc(o.reference)+' · '+esc(C.formatDate(o.date))+'<br>Đã ghi trả: '+esc(fmt(C.paid(state,r)))+' · Còn phải trả: '+esc(fmt(C.outstanding(state,r))):'Đã duyệt nhưng chưa xác nhận công nợ. Không tính vào số còn phải trả.')+'</div>'+(movements.length?'<ul class="history">'+movements.map(x=>'<li><strong>'+esc(fmt(x.amount))+'</strong> · '+esc(x.reference)+'<small>'+esc(C.formatDate(x.date))+' · '+esc(actorName(x.actor))+'</small></li>').join('')+'</ul>':'');
 frame(r.id+' · '+C.kinds[r.kind],r.title,'<dl class="meta-grid">'+meta('Dự án',textData(project(r.project)))+meta('Trạng thái',requestBadge(r))+meta('Người lập',textData(actorName(r.owner)))+meta('Hạn',esc(C.formatDate(r.due)))+meta('Người rà soát',textData(actorName(r.reviewer)))+meta('Người quyết định',textData(actorName(r.approver)))+(r.amount?meta('Số tiền đề nghị',esc(fmt(r.amount))):'')+'</dl>'+
 '<h3 class="row-title">Nội dung</h3><p class="detail-text">'+esc(r.detail)+'</p><h3 class="row-title section-gap">Tham chiếu chứng từ</h3><p class="detail-text">'+textData(r.evidence)+'</p>'+
 (r.kind==='letter'?'<p class="row-note">Công văn dùng luồng tiếp nhận – rà soát – xác nhận đã xử lý ở bản thử; không phải phê duyệt tài chính.</p>':'')+
 (financeView?'<div class="page-section">'+financeView+'</div>':'')+
 (actions?'<div class="actionrow">'+actions+'</div>':'')+
 '<h3 class="row-title section-gap">Lịch sử xử lý</h3><ul class="history">'+r.history.slice().reverse().map(x=>'<li><strong>'+esc(r.kind==='letter'&&x.action==='Phê duyệt'?'Xác nhận đã xử lý':x.action)+'</strong> · '+esc(actorName(x.actor))+(x.reason?' · '+esc(x.reason):'')+'<small>'+esc(eventDate(x.at))+'</small></li>').join('')+'</ul>');
}
function transitionForm(id,a){
 const r=C.get(state.proposals,id);if(!r)return;
 const label=r.kind==='letter'&&a==='approve'?'Xác nhận đã xử lý mẫu':actionLabels[a];
 const confirm=a==='approve'&&r.kind!=='letter'?'<div class="notice">Phê duyệt trong bản thử không xác nhận công nợ, ghi sổ hay chuyển tiền.</div>':'';
 form(r.id,label,field(['return','reject'].includes(a)?'Lý do (bắt buộc)':'Ghi chú (không bắt buộc)',area('reason','',['return','reject'].includes(a),500),true),f=>{C.transition(state,actor,id,a,f.reason);proposalDetail(id);},label,confirm);
}
function addMoney(id,kind){
 const r=C.get(state.proposals,id);if(!r)return;
 const isDebt=kind==='obligation', ceiling=isDebt?C.approved(r):C.outstanding(state,r);
 form(r.id,isDebt?'Xác nhận công nợ mẫu':'Ghi nhận đã trả (mẫu)',
    field('Số tiền (VND)',input('amount','number',ceiling,true,'min=1 max='+ceiling+' step=1'))+
    field('Ngày chứng từ',input('date','date',date(),true,'max='+date()))+
    field('Mã chứng từ (mẫu)',input('reference','text','',true,'maxlength=120'),true),
    f=>{if(isDebt)C.recordObligation(state,actor,id,f);else C.recordPayment(state,actor,id,f);proposalDetail(id);},
    isDebt?'Xác nhận mẫu':'Ghi nhận mẫu','<div class="notice">Mô phỏng đối chiếu. Không có giao dịch ngân hàng hoặc bút toán thật.</div>');
}
async function copyAI(){
 const field=qs('#ai-text');
 try{await navigator.clipboard.writeText(field.value);showToast('Đã sao chép đoạn yêu cầu tổng hợp.');}
 catch(_){field.focus();field.select();showToast('Đã chọn nội dung. Dùng lệnh Sao chép của thiết bị.');}
}
document.addEventListener('click',e=>{
 const b=e.target.closest('[data-action]');if(!b)return;
 const {action,id}=b.dataset;
 const handlers={
   'close-modal':finish,'add-task':()=>addTask(id),'add-project':addProject,'add-customer':addCustomer,
   'add-proposal':()=>proposalForm(),'edit-proposal':()=>proposalForm(id),'project-detail':()=>projectDetail(id),
   'task-detail':()=>taskDetail(id),'proposal-detail':()=>proposalDetail(id),'add-obligation':()=>addMoney(id,'obligation'),'add-payment':()=>addMoney(id,'payment'),'copy-ai':copyAI
 };
 if(handlers[action])handlers[action]();
 else if(action.startsWith('trans-'))transitionForm(id,action.slice(6));
});
setRoute(false);
