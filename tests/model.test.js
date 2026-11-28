'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const C=require('../site/model');
const day=C.today();
const proposal=(opts={})=>({project:'DA-001',kind:'payment',title:'Tên riêng không chia sẻ',detail:'Nội dung riêng không chia sẻ',amount:'75000',due:day,evidence:'Mã kín không chia sẻ',...opts});
function approve(s,r){
  C.transition(s,r.owner,r.id,'submit');
  C.transition(s,r.reviewer,r.id,'review');
  C.transition(s,r.approver,r.id,'approve');
}
test('dates and work queue use Vietnam day boundary',()=>{
  const n=new Date('2026-12-31T17:10:00Z');
  assert.equal(C.today(n),'2027-01-01');
  const s=C.seed(n),q=C.queue(s,'pm',C.today(n));
  assert.equal(q.tasks.filter(x=>x.due<='2027-01-01').length,2);
  assert.equal(q.late.length,1);
  assert.ok(q.proposals.every(r=>r.reviewer==='pm'||r.approver==='pm'));
  assert.equal(C.formatDate('2026-02-31'),'—');
});
test('task assignment requires scope, completion criteria, PM and real references',()=>{
  const s=C.seed(),f={title:'Việc giả',project:'DA-001',owner:'site',due:day,note:'Phạm vi mẫu',acceptance:'Biên bản mẫu',workstream:'Móng'};
  assert.throws(()=>C.addTask(s,'site',f),/quản lý/);
  assert.throws(()=>C.addTask(s,'pm',{...f,acceptance:'   '}),/tiêu chí/);
  assert.throws(()=>C.addTask(s,'pm',{...f,project:'NE'}),/dự án/);
  const t=C.addTask(s,'pm',f);
  assert.equal(t.acceptance,'Biên bản mẫu');
  assert.equal(t.workstream,'Móng');
  assert.throws(()=>C.taskStatus(s,'finance',t.id,'done'),/người được giao/);
  C.taskStatus(s,'site',t.id,'done');
  assert.equal(C.queue(s,'site').tasks.find(x=>x.id===t.id),undefined);
});
test('proposal workflow gates review and decision, stores required reasons and can resubmit',()=>{
  const s=C.seed();
  for (const actor of Object.keys(C.people)){
    const r=C.addProposal(s,actor,proposal());
    assert.equal(new Set([r.owner,r.approver,r.reviewer]).size,3);
    C.transition(s,actor,r.id,'submit');
    assert.throws(()=>C.transition(s,actor,r.id,'approve'),/không hợp lệ/);
    assert.throws(()=>C.transition(s,r.reviewer,r.id,'return',''),/Nhập lý do/);
    C.transition(s,r.reviewer,r.id,'return','Thiếu bằng chứng mẫu');
    C.editProposal(s,actor,r.id,proposal({evidence:'Bổ sung số chứng từ mẫu'}));
    approve(s,r);assert.equal(r.status,'approved');assert.equal(r.history.length,7);
  }
  const r=C.addProposal(s,'site',proposal({evidence:''}));
  assert.throws(()=>C.transition(s,'site',r.id,'submit'),/chứng từ/);
});
test('approval neither recognizes debt nor records payment; duplicate and overpayment rejected',()=>{
  const s=C.seed(), r=C.addProposal(s,'site',proposal());
  approve(s,r);
  assert.equal(C.approved(r),75000);assert.equal(C.recognized(s,r),0);assert.equal(C.outstanding(s,r),0);
  const f={amount:'50000',reference:'MẪU-01',date:day};
  assert.throws(()=>C.recordPayment(s,'finance',r.id,f),/xác nhận công nợ/);
  assert.throws(()=>C.recordObligation(s,'pm',r.id,f),/kế toán/);
  assert.throws(()=>C.recordObligation(s,'finance',r.id,{...f,amount:75001}),/không vượt/);
  C.recordObligation(s,'finance',r.id,f);
  assert.equal(C.outstanding(s,r),50000);
  assert.throws(()=>C.recordObligation(s,'finance',r.id,f),/đã được xác nhận/);
  C.recordPayment(s,'finance',r.id,{...f,amount:30000});
  assert.equal(C.paid(s,r),30000);assert.equal(C.outstanding(s,r),20000);
  assert.throws(()=>C.recordPayment(s,'finance',r.id,{...f,amount:21000}),/không vượt/);
  assert.throws(()=>C.recordPayment(s,'finance',r.id,{...f,amount:1000,reference:'mẫu-01'}),/đã được ghi nhận/);
});
test('site, customer and non-financial types remain separate from ledger',()=>{
  const s=C.seed();
  const c=C.addCustomer(s,'pm',{name:'Mẫu đối tác X',stage:'lead',type:'Nhà cung cấp'});
  assert.throws(()=>C.addCustomer(s,'pm',{name:'MẪU đối tác X'}),/đã tồn tại/);
  const p=C.addProject(s,'pm',{name:'Dự án mẫu',customer:c.id,scope:'Phạm vi mẫu',due:day});
  assert.equal(p.customer,c.id);
  for(const kind of ['leave','travel','letter','purchase','change']){
    const r=C.addProposal(s,'site',proposal({kind,project:p.id}));
    approve(s,r);assert.equal(C.approved(r),0);
    assert.throws(()=>C.recordObligation(s,'finance',r.id,{amount:1,reference:'R',date:day}));
  }
});
test('copy-only ChatGPT draft excludes dates, money, user and organization strings',()=>{
  const s=C.seed();
  C.addProposal(s,'site',proposal());
  C.addTask(s,'pm',{title:'Tối mật',project:'DA-002',owner:'site',due:day,note:'Tuyệt mật',acceptance:'Mã nội bộ'});
  for(const mode of ['plan','review']){
    const v=C.aiContext(s,mode);
    for(const x of ['Tên riêng không chia sẻ','Nội dung riêng không chia sẻ','Mã kín không chia sẻ','75000','Tối mật','Tuyệt mật','Minh Anh','An Phú',day])assert.ok(!v.includes(x),x);
    assert.ok(v.includes('Chỉ tư vấn'));
  }
});
