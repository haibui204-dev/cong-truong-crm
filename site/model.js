(function(root,factory){
  const api=factory();
  if(typeof module==='object')module.exports=api;
  else root.CRM=api;
})(typeof globalThis==='object'?globalThis:this,function(){
  'use strict';
  const people={pm:{name:'Minh Anh',role:'Quản lý dự án',initials:'MA'},site:{name:'Quốc Huy',role:'Kỹ sư hiện trường',initials:'QH'},finance:{name:'Thanh Hà',role:'Kế toán dự án',initials:'TH'},director:{name:'Đức Long',role:'Giám đốc dự án',initials:'ĐL'}};
  const taskStates={todo:'Chưa bắt đầu',doing:'Đang thực hiện',blocked:'Có vướng mắc',done:'Hoàn thành'};
  const states={draft:'Bản nháp',submitted:'Chờ rà soát',reviewed:'Chờ quyết định',returned:'Cần bổ sung',approved:'Đã phê duyệt',rejected:'Không duyệt'};
  const kinds={payment:'Đề nghị thanh toán',purchase:'Đề nghị mua sắm',change:'Đề xuất phát sinh',leave:'Đơn xin nghỉ',travel:'Đơn công tác',letter:'Công văn cần xử lý'};
  const projectStates={active:'Đang triển khai',planned:'Chuẩn bị',done:'Hoàn thành'};
  const customerStages={lead:'Tiềm năng',active:'Đang hợp tác',closed:'Đã kết thúc'};
  const money=new Intl.NumberFormat('vi-VN',{style:'currency',currency:'VND',maximumFractionDigits:0});
  const dateFormat=new Intl.DateTimeFormat('vi-VN',{timeZone:'UTC',year:'numeric',month:'2-digit',day:'2-digit'});
  const localFormat=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Ho_Chi_Minh',year:'numeric',month:'2-digit',day:'2-digit'});
  const positiveMoney=(value)=>typeof value==='number'&&Number.isSafeInteger(value)&&value>0&&value<=1e12;
  const today=(now=new Date())=>localFormat.format(now);
  function shift(day,n){const d=new Date(day+'T00:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10);}
  function validDate(day){return typeof day==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(day)&&!isNaN(Date.parse(day))&&new Date(day+'T00:00:00Z').toISOString().slice(0,10)===day;}
  const formatDate=day=>validDate(day)?dateFormat.format(new Date(day+'T00:00:00Z')):'—';
  const payable=r=>r.kind==='payment';
  const noMoney=k=>['leave','travel','letter'].includes(k);
  const known=(obj,key)=>Object.prototype.hasOwnProperty.call(obj,key);
  const get=(list,id)=>list.find(x=>x.id===id);
  const must=(condition,why)=>{if(!condition)throw Error(why);};
  const clean=(v,max=120)=>String(v??'').trim().slice(0,max);
  const need=(v,msg,max=120)=>{const b=clean(v,max);must(b.length>0,msg);return b;};
  function id(state,prefix){state.sequence++;return prefix+'-'+String(state.sequence).padStart(3,'0');}
  function event(record,actor,action,reason='',now=new Date()){record.history.push({actor,action,reason,at:now.toISOString()});}
  function seed(now=new Date()){
    const day=today(now),d=n=>shift(day,n);
    const customers=[
      {id:'KH-001',name:'Chủ đầu tư An Phú (mẫu)',type:'Chủ đầu tư',contact:'Ban QLDA An Phú (mẫu)',next:'Xác nhận lịch nghiệm thu',stage:'active'},
      {id:'KH-002',name:'Kho vận Bình Minh (mẫu)',type:'Chủ đầu tư',contact:'Ban kỹ thuật (mẫu)',next:'Rà soát phạm vi bàn giao',stage:'active'},
      {id:'KH-003',name:'Thương mại Đông Sơn (mẫu)',type:'Tổng thầu',contact:'Phòng dự án (mẫu)',next:'Xác định yêu cầu sơ bộ',stage:'lead'}
    ];
    const projects=[
      {id:'DA-001',name:'Nhà điều hành An Phú',customer:'KH-001',location:'TP. Hồ Chí Minh',due:d(34),manager:'pm',phase:'active',scope:'Thi công hoàn thiện và nghiệm thu khu văn phòng.',color:'mint'},
      {id:'DA-002',name:'Kho logistics Bình Minh',customer:'KH-002',location:'Đồng Nai',due:d(46),manager:'pm',phase:'active',scope:'Hoàn thiện hạ tầng và kiểm tra hệ thống bàn giao.',color:'sky'},
      {id:'DA-003',name:'Trung tâm Đông Sơn',customer:'KH-003',location:'TP. Hồ Chí Minh',due:d(67),manager:'pm',phase:'planned',scope:'Lập danh mục công việc và xác nhận phạm vi.',color:'sand'}
    ];
    const tasks=[
      {id:'CV-001',title:'Đối chiếu khối lượng tầng 2',project:'DA-001',owner:'pm',due:d(-2),priority:'high',status:'doing',workstream:'Hoàn thiện',acceptance:'Có bảng khối lượng và danh sách sai khác đã xác nhận.',note:'Đối chiếu bản vẽ với khối lượng nghiệm thu minh họa.'},
      {id:'CV-002',title:'Xác nhận kế hoạch nghiệm thu MEP',project:'DA-001',owner:'pm',due:d(0),priority:'high',status:'todo',workstream:'MEP',acceptance:'Lịch và danh sách kiểm tra được thống nhất.',note:'Chuẩn bị danh sách kiểm tra và người tham gia.'},
      {id:'CV-003',title:'Kiểm tra mặt bằng khu B',project:'DA-002',owner:'site',due:d(2),priority:'normal',status:'doing',note:'Lập biên bản hiện trạng trước khi bàn giao.'},
      {id:'CV-004',title:'Đối chiếu hồ sơ thanh toán đợt 1',project:'DA-002',owner:'finance',due:d(4),priority:'normal',status:'todo',note:'Đối chiếu số đã duyệt và chứng từ đã thực hiện.'},
      {id:'CV-005',title:'Chốt phạm vi công tác chuẩn bị',project:'DA-003',owner:'pm',due:d(6),priority:'normal',status:'todo',note:''},
      {id:'CV-006',title:'Chốt bản vẽ hoàn thiện',project:'DA-001',owner:'site',due:d(-6),priority:'normal',status:'done',note:''},
      {id:'CV-007',title:'Hoàn tất phương án tổ chức thi công',project:'DA-002',owner:'site',due:d(-5),priority:'normal',status:'done',note:''}
    ];
    const proposals=[
      {id:'HS-001',title:'Thanh toán khối lượng hoàn thiện',project:'DA-001',kind:'payment',amount:24800000,status:'reviewed',owner:'site',reviewer:'finance',approver:'pm',due:d(1),detail:'Đề nghị thanh toán đợt mẫu theo khối lượng nghiệm thu.',evidence:'Biên bản mẫu BB-01; hóa đơn mẫu HD-01',history:[]},
      {id:'HS-002',title:'Bổ sung vật tư đường ống',project:'DA-002',kind:'purchase',amount:12600000,status:'submitted',owner:'site',reviewer:'pm',approver:'pm',due:d(2),detail:'Bổ sung vật tư theo khối lượng kiểm tra hiện trường.',evidence:'Báo giá mẫu BG-04',history:[]},
      {id:'HS-003',title:'Thanh toán vận chuyển đợt 1',project:'DA-002',kind:'payment',amount:36000000,status:'approved',owner:'site',reviewer:'finance',approver:'pm',due:d(-1),detail:'Đề nghị thanh toán dịch vụ vận chuyển mẫu.',evidence:'Biên bản mẫu BB-03; hóa đơn mẫu HD-02',history:[]},
      {id:'HS-004',title:'Công văn phối hợp kiểm tra hiện trường',project:'DA-001',kind:'letter',amount:0,status:'submitted',owner:'site',reviewer:'pm',approver:'pm',due:d(3),detail:'Theo dõi kế hoạch kiểm tra mẫu.',evidence:'Số đến CV-01 (mẫu)',history:[]}
    ];
    for(const r of proposals){
      event(r,r.owner,'Tạo hồ sơ mẫu','',now);
      event(r,r.owner,'Gửi rà soát','',now);
      if(['reviewed','approved'].includes(r.status))event(r,r.reviewer,'Đã rà soát','Kiểm tra hồ sơ minh họa.',now);
      if(r.status==='approved')event(r,r.approver,'Phê duyệt','Phê duyệt minh họa; không thực hiện thanh toán.',now);
    }
    return {version:1,sequence:100,customers,projects,tasks,proposals,obligations:[{id:'PN-001',proposal:'HS-003',amount:34000000,reference:'CN-MAU-01',date:d(-1),actor:'finance'}],settlements:[{id:'TT-001',proposal:'HS-003',amount:10000000,reference:'UNC-MAU-01',date:d(-1),actor:'finance'}]};
  }
  const paid=(s,r)=>s.settlements.filter(x=>x.proposal===r.id).reduce((a,x)=>a+x.amount,0);
  const approved=(r)=>payable(r)&&r.status==='approved'?r.amount:0;
  const obligation=(s,r)=>(s.obligations||[]).find(x=>x.proposal===r.id);
  const recognized=(s,r)=>obligation(s,r)?.amount??0;
  const outstanding=(s,r)=>Math.max(0,recognized(s,r)-paid(s,r));
  function queue(s,actor,day=today()){return {
    tasks:s.tasks.filter(x=>x.owner===actor&&x.status!=='done').sort((a,b)=>a.due.localeCompare(b.due)),
    proposals:s.proposals.filter(x=>x.reviewer===actor&&x.status==='submitted'||x.approver===actor&&x.status==='reviewed'||x.owner===actor&&x.status==='returned').sort((a,b)=>a.due.localeCompare(b.due)),
    late:s.tasks.filter(x=>x.owner===actor&&x.status!=='done'&&x.due<day),
  };}
  function taskStatus(s,actor,taskId,status){
    const r=get(s.tasks,taskId);
    must(r&&(actor==='pm'||r.owner===actor),'Chỉ người được giao hoặc quản lý được cập nhật.');
    must(known(taskStates,status),'Trạng thái không hợp lệ.');
    r.status=status;return r;
  }
  function addTask(s,actor,f){
    must(actor==='pm','Chỉ quản lý thử nghiệm được giao việc.');
    must(get(s.projects,f.project),'Chọn dự án hợp lệ.');
    must(known(people,f.owner)&&validDate(f.due),'Chọn người thực hiện và hạn hợp lệ.');
    const title=need(f.title,'Nhập tên công việc.');
    const note=need(f.note,'Nhập phạm vi hoặc kết quả cần bàn giao.',600);
    const acceptance=need(f.acceptance,'Nhập tiêu chí hoàn thành.',500);
    const r={id:id(s,'CV'),title,project:f.project,owner:f.owner,due:f.due,priority:f.priority==='high'?'high':'normal',status:'todo',workstream:clean(f.workstream),acceptance,note};
    s.tasks.unshift(r);return r;
  }
  function addProject(s,actor,f){
    must(actor==='pm','Chỉ quản lý thử nghiệm được tạo dự án.');
    must(get(s.customers,f.customer),'Chọn khách hàng hợp lệ.');
    must(validDate(f.due),'Chọn hạn hợp lệ.');
    const name=need(f.name,'Nhập tên dự án.');
    const scope=need(f.scope,'Nhập phạm vi công việc.',600);
    const r={id:id(s,'DA'),name,customer:f.customer,location:clean(f.location),due:f.due,manager:'pm',phase:known(projectStates,f.phase)?f.phase:'planned',scope,color:'mint'};
    s.projects.unshift(r);return r;
  }
  function addCustomer(s,actor,f){
    must(actor==='pm','Chỉ quản lý thử nghiệm được tạo khách hàng.');
    const name=need(f.name,'Nhập tên khách hàng.');
    must(!s.customers.some(x=>x.name.toLocaleLowerCase('vi')===name.toLocaleLowerCase('vi')),'Khách hàng này đã tồn tại.');
    const r={id:id(s,'KH'),name,type:clean(f.type)||'Chủ đầu tư',contact:clean(f.contact),next:clean(f.next),stage:known(customerStages,f.stage)?f.stage:'lead'};
    s.customers.unshift(r);return r;
  }
  function proposalFields(s,f){
    must(get(s.projects,f.project),'Chọn dự án hợp lệ.');
    must(known(kinds,f.kind)&&validDate(f.due),'Chọn loại hồ sơ và hạn hợp lệ.');
    const amount=Number(f.amount||0);
    must(noMoney(f.kind)||Number.isSafeInteger(amount)&&amount>=0&&amount<=1e12,'Số tiền không hợp lệ.');
    if(f.kind==='payment')must(positiveMoney(amount),'Nhập số tiền đề nghị lớn hơn 0.');
    return {title:need(f.title,'Nhập tiêu đề hồ sơ.'),project:f.project,kind:f.kind,amount:noMoney(f.kind)?0:amount,due:f.due,detail:need(f.detail,'Nhập nội dung hồ sơ.',1000),evidence:clean(f.evidence,500)};
  }
  function addProposal(s,actor,f,now){
    must(known(people,actor),'Vai trò không hợp lệ.');
    const fields=proposalFields(s,f);
    const approver=actor==='pm'?'director':'pm';
    const reviewer=actor==='finance'?'site':'finance';
    const r={id:id(s,'HS'),...fields,status:'draft',owner:actor,reviewer,approver,history:[]};
    event(r,actor,'Tạo hồ sơ','',now);s.proposals.unshift(r);return r;
  }
  function editProposal(s,actor,proposalId,f,now){
    const r=get(s.proposals,proposalId);
    must(r&&r.owner===actor&&['draft','returned'].includes(r.status),'Chỉ người lập được sửa bản nháp hoặc hồ sơ trả về.');
    const fields=proposalFields(s,{...f,kind:r.kind});
    Object.assign(r,fields);event(r,actor,'Cập nhật hồ sơ','',now);return r;
  }
  function options(r,actor){
    const out=[];
    if(r.owner===actor&&['draft','returned'].includes(r.status))out.push('submit');
    if(r.status==='submitted'&&r.reviewer===actor)out.push('review','return');
    if(r.status==='reviewed'&&r.approver===actor&&r.owner!==actor)out.push('approve','reject','return');
    return out;
  }
  const transitions={submit:['submitted','Gửi rà soát'],review:['reviewed','Đã rà soát'],return:['returned','Yêu cầu bổ sung'],approve:['approved','Phê duyệt'],reject:['rejected','Không duyệt']};
  function transition(s,actor,proposalId,action,reason,now){
    const r=get(s.proposals,proposalId);
    must(r&&options(r,actor).includes(action),'Vai trò hoặc bước xử lý không hợp lệ.');
    const note=clean(reason,500);
    if(['return','reject'].includes(action))must(note,'Nhập lý do để lưu vào lịch sử.');
    if(action==='submit'&&payable(r))must(r.evidence,'Hồ sơ thanh toán cần tham chiếu chứng từ trước khi gửi.');
    const [status,caption]=transitions[action];r.status=status;event(r,actor,caption,note,now);
    return r;
  }
  function recordObligation(s,actor,proposalId,f){
    const r=get(s.proposals,proposalId),amount=Number(f.amount);
    must(actor==='finance'&&r&&approved(r)>0,'Chỉ kế toán thử nghiệm được xác nhận công nợ khoản đã duyệt.');
    must(!obligation(s,r),'Hồ sơ đã được xác nhận công nợ.');
    must(positiveMoney(amount)&&amount<=approved(r),'Số xác nhận phải lớn hơn 0 và không vượt số đã duyệt.');
    must(validDate(f.date)&&f.date<=today(),'Ngày xác nhận không hợp lệ.');
    const reference=need(f.reference,'Nhập tham chiếu chứng từ công nợ.');
    const item={id:id(s,'PN'),proposal:r.id,amount,reference,date:f.date,actor};
    (s.obligations??=[]).unshift(item);return item;
  }
  function recordPayment(s,actor,proposalId,f){
    const r=get(s.proposals,proposalId), amount=Number(f.amount);
    must(actor==='finance'&&r&&recognized(s,r)>0,'Chỉ kế toán thử nghiệm được ghi nhận trả cho khoản đã xác nhận công nợ.');
    must(positiveMoney(amount)&&amount<=outstanding(s,r),'Số tiền phải lớn hơn 0 và không vượt số còn phải trả.');
    must(validDate(f.date)&&f.date<=today(),'Ngày ghi nhận không hợp lệ.');
    const reference=need(f.reference,'Nhập mã chứng từ.');
    must(!s.settlements.some(x=>x.proposal===r.id&&x.reference.toUpperCase()===reference.toUpperCase()),'Chứng từ đã được ghi nhận cho hồ sơ này.');
    const item={id:id(s,'TT'),proposal:r.id,amount,reference,date:f.date,actor};
    s.settlements.unshift(item);return item;
  }
  function aiContext(s,mode,day=today()){
    let data;
    if(mode==='plan'){
      data={du_an:s.projects.map((r,i)=>({ma_gia_lap:'DA-'+(i+1),giai_doan:projectStates[r.phase],so_viec_mo:s.tasks.filter(t=>t.project===r.id&&t.status!=='done').length,so_viec_qua_han:s.tasks.filter(t=>t.project===r.id&&t.status!=='done'&&t.due<day).length,so_viec_bi_chan:s.tasks.filter(t=>t.project===r.id&&t.status==='blocked').length}))};
    }else{
      data={ho_so:s.proposals.map((r,i)=>({ma_gia_lap:'HS-'+(i+1),loai:kinds[r.kind],trang_thai:states[r.status],co_tham_chieu_chung_tu:!!r.evidence,can_doi_chieu_thanh_toan:payable(r)&&outstanding(s,r)>0,qua_han:r.due<day&&!['approved','rejected'].includes(r.status)}))};
    }
    const task=mode==='plan'?'Đề xuất kế hoạch 7 ngày. Nêu thứ tự ưu tiên, người chịu trách nhiệm theo vai trò (không đoán tên), phụ thuộc, rủi ro và tiêu chí nghiệm thu.':'Rà soát hồ sơ theo từng bước: dữ kiện, thiếu sót cần kiểm tra, rủi ro thanh toán trùng và đề xuất cho người có thẩm quyền. Không suy ra rằng đã duyệt đồng nghĩa đã trả.';
    return 'Bạn là chuyên viên quản lý dự án xây dựng. '+task+' Nếu thiếu dữ kiện, nêu điều chưa thể kết luận. Chỉ tư vấn; không quyết định, ghi sổ hay chuyển tiền.\n\nDữ liệu tổng hợp (không chứa tên, nội dung nhập, ngày cụ thể, chứng từ hay số tiền):\n'+JSON.stringify(data,null,2);
  }
  return {people,taskStates,states,kinds,projectStates,customerStages,money,today,shift,formatDate,get,seed,queue,taskStatus,addTask,addProject,addCustomer,addProposal,editProposal,options,transitions,transition,recordPayment,recordObligation,payable,noMoney,paid,approved,recognized,obligation,outstanding,aiContext};
});
