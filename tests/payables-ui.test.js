"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const path=require("node:path");
const root=path.join(__dirname,"../foundation/static");
const source=fs.readFileSync(path.join(root,"payables.js"),"utf8");
const markup=fs.readFileSync(path.join(root,"payables.html"),"utf8");
const scope="10000000-0000-4000-8000-000000000001";
const account="10000000-0000-4000-8000-000000000002";
const target="10000000-0000-4000-8000-000000000003";
const saved="10000000-0000-4000-8000-000000000004";
const base="/api/workspaces/"+scope+"/projects/"+scope+"/";
const input={
  "recognize-claim":target,"recognize-revision":"1",
  "evidence-party":target,"evidence-amount":"5000","evidence-date":"2026-12-11","evidence-reference":"\u0085Biên nhận thử\u0085",
  "allocate-evidence":saved,"allocate-payable":target,"allocate-amount":"4000",
  "adjust-payable":target,"adjust-delta":"-900","adjust-reason":"\u0085Điều chỉnh thử\u0085",
  "approve-adjustment-id":saved,
  "payable-id":target
};
function row(id=target) {
  return {payable_id:id,claim_id:target,claim_revision:1,recognized_vnd:12000,adjustment_vnd:-900,
    adjusted_vnd:11100,allocated_vnd:4000,remaining_vnd:7100,adjustments:[{delta_vnd:-900,reason:"Điều chỉnh thử",
    status:"approved",proposed_by:account,approved_by:account}]};
}
function fixtureReceipt(p,mutate={}) {
  const {action}=p;
  if (action==="recognize") return {action,...row(saved),claim_id:p.claim_id,claim_revision:p.revision,
    adjustment_vnd:0,adjusted_vnd:12000,allocated_vnd:0,remaining_vnd:12000,...mutate};
  if (action==="evidence") return {action,evidence_id:saved,counterparty_id:p.counterparty_id,reference:p.reference,
    paid_on:p.paid_on,amount_vnd:p.amount_vnd,note:null,allocated_vnd:0,unallocated_vnd:p.amount_vnd,...mutate};
  if (action==="allocate") return {action,evidence_id:p.evidence_id,counterparty_id:target,allocated_vnd:p.allocations[0].amount_vnd,
    unallocated_vnd:1000,allocations:[{allocation_id:saved,...p.allocations[0],payable_allocated_vnd:4000,payable_remaining_vnd:8000}],...mutate};
  if (action==="propose_adjustment") return {action,adjustment_id:saved,payable_id:p.payable_id,
    delta_vnd:p.delta_vnd,reason:p.reason,status:"pending",proposed_by:account,approved_by:null,
    adjustment_vnd:0,remaining_vnd:12000,...mutate};
  return {action,adjustment_id:p.adjustment_id,payable_id:target,delta_vnd:-900,reason:"Điều chỉnh thử",
    status:"approved",proposed_by:target,approved_by:account,
    adjustment_vnd:-900,remaining_vnd:7100,...mutate};
}
function preview(handle=()=>undefined) {
  function element() {
    return {value:"",children:[],textContent:"",hidden:false,disabled:false,events:new Map(),
      addEventListener(name,fn){this.events.set(name,fn);},
      replaceChildren(...nodes){this.children=nodes;},
      append(node){this.children.push(node);}};
  }
  const ids=new Map(), calls=[], events=new Map();
  const get=id=>{if(!ids.has(id)) ids.set(id,element()); return ids.get(id);};
  for (const [key,value] of Object.entries(input)) get(key).value=value;
  for (const id of ["workspace","check-write","retry-write","notice","list-stale"]) get(id).hidden=true;
  let keys=0;
  vm.runInNewContext(source,{
    URLSearchParams,AbortSignal,crypto:{randomUUID:()=>"key-"+(++keys)},
    location:{search:"?project="+encodeURIComponent(base+"materials")+"&account="+account},
    document:{getElementById:get,createElement:element,addEventListener:(name,fn)=>events.set(name,fn)},
    fetch:async(url,opts)=>{
      assert.ok(url.startsWith(base));
      assert.equal(opts.headers["X-CRM-Account"],account);
      const call={path:url.slice(base.length),method:opts.method,body:opts.body?JSON.parse(opts.body):null};
      calls.push(call);
      const custom=await handle(call);
      const [status,data]=custom??(
        call.path==="materials"?[200,{project_name:"Dự án thử",account_name:"Kiểm tra"}]:
        call.path.startsWith("payables/commands/")?[404,{message:"Không thấy biên nhận."}]:
        call.method==="POST"?[201,fixtureReceipt(call.body)]:
        call.path.startsWith("payables/")?[200,row()]:[200,{payables:[row()],evidence:[]}]
      );
      return {status,ok:status>=200 && status<300,json:async()=>{
        if(data===undefined) throw new SyntaxError("non-JSON fixture response");
        return data;
      }};
    }
  });
  return {get,calls,keyCount:()=>keys,start:()=>events.get("DOMContentLoaded")(),click(id){
    assert.match(markup,new RegExp('id="'+id+'"'));
    const target=get(id);
    if (!target.disabled && !target.hidden) return target.events.get("click")();
  }};
}
test("only explicit legacy approvals get the pre-two-step label on payable detail",async()=>{
  const detail=row();
  const original=detail.adjustments[0];
  detail.adjustments=[
    {...original,legacy_single_step:true},
    {...original,approved_by:target},
    {...original,status:"pending",approved_by:null,legacy_single_step:true},
    original, // An older API's matching account IDs do not by themselves prove provenance.
    {...original,legacy_single_step:"true"},
    {...original,status:"unknown",legacy_single_step:true}
  ];
  const p=preview(c=>c.path==="payables/"+target?[200,detail]:undefined);
  await p.start();
  await p.click("load-payable");
  const labels=p.get("payable-adjustments").children.map(item=>item.textContent);
  const ordinary="Điều chỉnh -900 VND · Điều chỉnh thử · ";
  assert.deepEqual(labels,[
    "Điều chỉnh lịch sử (trước quy trình hai bước) · -900 VND · Điều chỉnh thử",
    ordinary+"đã duyệt",ordinary+"chờ phê duyệt",ordinary+"đã duyệt",ordinary+"đã duyệt",
    ordinary+"chưa rõ trạng thái"
  ]);
  assert.ok(p.calls.every(c=>c.method==="GET"));
});
test("all five exact receipt shapes confirm, refresh and clear the repeat-write fields",async()=>{
  for (const [button,field] of [["recognize","recognize-claim"],["record-evidence","evidence-reference"],
        ["allocate","allocate-amount"],["propose-adjustment","adjust-delta"],
        ["approve-adjustment","approve-adjustment-id"]]) {
    const p=preview();
    await p.start();
    await p.click(button);
    assert.match(p.get("notice").textContent,/^Đã /);
    assert.equal(p.get(field).value,"");
    assert.equal(p.get("retry-write").hidden,true);
    assert.deepEqual(p.calls.map(c=>c.method+" "+c.path),
      ["GET materials","GET payables","POST payables","GET materials","GET payables"]);
    await p.click(button);
    assert.equal(p.keyCount(),1);
    assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
    const payload=p.calls[2].body;
    if (button==="record-evidence") assert.equal(payload.reference,"Biên nhận thử");
    if (button==="propose-adjustment") assert.equal(payload.reason,"Điều chỉnh thử");
    if (button==="approve-adjustment") assert.equal(payload.adjustment_id,saved);
  }
});
test("each malformed 201 shape stays pending; matching replay bypasses unchanged-form assumption",async()=>{
  for (const [button,mutation] of [["recognize",{payable_id:"invalid"}],["record-evidence",{amount_vnd:1}],
      ["allocate",{allocations:[{allocation_id:saved,payable_id:saved,amount_vnd:4000}]}],
      ["propose-adjustment",{delta_vnd:-901}],["approve-adjustment",{status:"pending"}]]) {
    let posts=0;
    const p=preview(c=>{
      if(c.method==="POST") return posts++===0?[201,fixtureReceipt(c.body,mutation)]:[201,fixtureReceipt(c.body)];
    });
    await p.start();
    await p.click(button);
    assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
    assert.equal(p.get("retry-write").hidden,false);
    await p.click(button); // normal writes stay disabled while any operation is ambiguous
    assert.equal(posts,1);
    await p.click("retry-write");
    assert.match(p.get("notice").textContent,/^Đã /);
    assert.deepEqual(p.calls.filter(c=>c.method==="POST").map(c=>c.body.key),["key-1","key-1"]);
  }
});
test("timeout, authorization loss and reauthorized 404 preserve original adjustment key and payload",async()=>{
  for (const status of [401,403]) {
    let posts=0,authorized=true;
    const p=preview(c=>{
      if(c.method==="POST"){
        if(++posts===1) throw new Error("original request interrupted");
        if(!authorized) return [status,{message:"Không đủ quyền."}];
      }
      if(c.path.startsWith("payables/commands/")){
        assert.equal(c.path,"payables/commands/key-1");
        return [authorized?404:status,{message:"Chưa có biên nhận."}];
      }
    });
    await p.start();
    await p.click("propose-adjustment");
    assert.equal(p.get("recognize").disabled,true);
    p.get("adjust-delta").value="-600";
    authorized=false;
    await p.click("retry-write");
    assert.equal(p.get("workspace").hidden,true);
    await p.click("check-write");
    authorized=true;
    await p.click("check-write");
    assert.equal(posts,2);
    assert.equal(p.get("workspace").hidden,true);
    assert.equal(p.get("retry-write").hidden,false);
    await p.click("retry-write");
    assert.equal(p.keyCount(),1);
    const sent=p.calls.filter(c=>c.method==="POST").map(c=>c.body);
    assert.deepEqual(sent,[sent[0],sent[0],sent[0]]);
    assert.equal(sent[0].delta_vnd,-900);
    assert.equal(p.get("adjust-delta").value,"-600");
    assert.equal(p.get("workspace").hidden,false);
    assert.match(p.get("notice").textContent,/Đã đề xuất điều chỉnh/);
  }
});
test("unreadable 201 requires an explicit scoped receipt GET; wrong receipt stays pending",async()=>{
  let original, checks=0;
  const p=preview(c=>{
    if(c.method==="POST"){original=c.body; return [201,undefined];}
    if(c.path.startsWith("payables/commands/")){
      assert.equal(c.path,"payables/commands/key-1");
      return [200,fixtureReceipt(original,++checks===1?{reason:"Không khớp"}:{})];
    }
  });
  await p.start();
  await p.click("propose-adjustment");
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/Chưa xác nhận/);
  assert.equal(p.get("adjust-delta").value,"-900");
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/Đã đề xuất điều chỉnh/);
  assert.equal(p.get("adjust-delta").value,"");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
});
test("verified confirmation survives a failed refresh without showing the old detail as current",async()=>{
  let fail=false;
  const p=preview(c=>{
    if (c.method==="POST") fail=true;
    if (fail && c.path==="payables" && c.method==="GET") return [503,{message:"Không tải được."}];
  });
  await p.start();
  await p.click("load-payable");
  assert.match(p.get("payable-summary").textContent,/còn lại/);
  await p.click("propose-adjustment");
  assert.match(p.get("notice").textContent,/^Đã đề xuất điều chỉnh.*không ghi lại/);
  assert.equal(p.get("adjust-delta").value,"");
  assert.equal(p.get("payable-allocations").children.length,0);
  assert.match(p.get("payable-summary").textContent,/chưa cập nhật/);
  assert.equal(p.get("retry-write").hidden,true);
  assert.equal(p.get("list-stale").hidden,false);
  fail=false;
  await p.click("reload");
  assert.equal(p.get("list-stale").hidden,true);
  assert.match(p.get("payable-summary").textContent,/còn lại/);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
});
test("initial explicit denial is not ambiguous; refresh can regain view access",async()=>{
  let deny=true;
  const p=preview(c=>{
    if(c.method==="POST"&&deny) return [403,{message:"Không đủ quyền."}];
  });
  await p.start();
  await p.click("propose-adjustment");
  assert.equal(p.get("workspace").hidden,true);
  assert.equal(p.get("retry-write").hidden,true);
  assert.equal(p.get("adjust-delta").value,"-900");
  deny=false;
  await p.click("reload");
  assert.equal(p.get("workspace").hidden,false);
  await p.click("propose-adjustment");
  assert.equal(p.keyCount(),2);
  assert.match(p.get("notice").textContent,/Đã đề xuất điều chỉnh/);
});
test("initial authorized context cannot race or override denied payables listing",async()=>{
  const p=preview(c=>c.path==="payables"?[403,{message:"Không đủ quyền."}]:undefined);
  await p.start();
  assert.equal(p.get("workspace").hidden,true);
  assert.match(p.get("notice").textContent,/Không đủ quyền/);
});
