"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const path=require("node:path");
const root=path.join(__dirname,"../foundation/static");
const source=fs.readFileSync(path.join(root,"supply.js"),"utf8");
const markup=fs.readFileSync(path.join(root,"supply.html"),"utf8");
const scope="10000000-0000-4000-8000-000000000001";
const account="10000000-0000-4000-8000-000000000002";
const supplier="10000000-0000-4000-8000-000000000010";
const boqItem="10000000-0000-4000-8000-000000000020";
const allowanceId="10000000-0000-4000-8000-000000000030";
const newAllowance="10000000-0000-4000-8000-000000000031";
const orderId="10000000-0000-4000-8000-000000000040";
const newOrder="10000000-0000-4000-8000-000000000041";
const orderLine="10000000-0000-4000-8000-000000000042";
const base="/api/workspaces/"+scope+"/projects/"+scope+"/";
const pad=value=>{ const [whole,frac=""]=String(value).split("."); return whole+"."+(frac+"000").slice(0,3); };
const FORM_FIELDS={
  "allowance-form":["allowance-boq-version","allowance-boq-item","allowance-unit","allowance-limit"],
  "revise-allowance-form":["revise-allowance-limit","revise-allowance-reason"],
  "order-form":["order-supplier","order-code","order-boq-version","order-boq-item","order-unit","order-quantity","order-price"],
  "cancel-order-form":["cancel-order-reason"]
};
const input={
  "allowance-boq-version":"1","allowance-boq-item":boqItem,"allowance-unit":"m3","allowance-limit":"10.000",
  "order-supplier":supplier,"order-code":"PO-1","order-boq-version":"1","order-boq-item":boqItem,
  "order-unit":"m3","order-quantity":"10.000","order-price":"1000"
};
function allowanceFixture() {
  return {allowance_id:allowanceId,boq_code:"MONG",boq_name:"Móng",limit_quantity:"10.000",unit:"m3",version:2,
    consumption:{installed_quantity:"3.000",total_quantity:"3.000",remaining_quantity:"7.000"},over_limit:false,
    history:[{version:1,limit_quantity:"9.000",unit:"m3",reason:null,actor:"Kiểm tra"}]};
}
function orderFixture() {
  return {purchase_order_id:orderId,code:"PO-OLD",supplier_name:"NCC A",state:"draft",version:1,
    lines:[{boq_code:"MONG",boq_name:"Móng",ordered_quantity:"10.000",unit:"m3",unit_price_vnd:"1000",
      received_quantity:"0.000",outstanding_quantity:"10.000"}],issued_at:null,cancelled_at:null};
}
function fixtureReceipt(p,mutate={}) {
  if (p.action==="allowance") return {action:"allowance",allowance_id:newAllowance,version:1,
    boq_version:p.boq_version,boq_item_id:p.boq_item_id,unit:p.unit,limit_quantity:pad(p.limit_quantity),...mutate};
  if (p.action==="revise_allowance") return {action:"revise_allowance",allowance_id:p.allowance_id,
    version:p.expected_version+1,supersedes_version:p.expected_version,boq_version:1,boq_item_id:boqItem,
    unit:"m3",limit_quantity:pad(p.limit_quantity),reason:p.reason,...mutate};
  if (p.action==="approve_allowance") return {action:"approve_allowance",allowance_id:p.allowance_id,
    version:p.version,supersedes_version:p.version-1,boq_version:1,boq_item_id:boqItem,
    unit:"m3",limit_quantity:"10.000",reason:null,status:"approved",...mutate};
  if (p.action==="purchase_order") return {action:"purchase_order",purchase_order_id:newOrder,
    supplier_id:p.supplier_id,code:p.code,state:"draft",version:1,
    lines:p.lines.map(line=>({line_id:orderLine,position:1,boq_version:line.boq_version,
      boq_item_id:line.boq_item_id,unit:line.unit,ordered_quantity:pad(line.ordered_quantity),
      unit_price_vnd:Number(line.unit_price_vnd),amount_vnd:10000,received_quantity:"0.000",
      outstanding_quantity:pad(line.ordered_quantity)})),...mutate};
  if (p.action==="issue") return {action:"issue",purchase_order_id:p.purchase_order_id,
    state:"issued",version:p.expected_version+1,...mutate};
  return {action:"cancel",purchase_order_id:p.purchase_order_id,state:"cancelled",
    version:p.expected_version+1,reason:p.reason,...mutate};
}
function preview(handle=()=>undefined) {
  const ids=new Map(), calls=[]; let keys=0, lastPost=null;
  function element(tag="div") {
    return {tagName:String(tag).toUpperCase(),value:"",children:[],textContent:"",hidden:false,
      disabled:false,dataset:{},type:"",id:"",
      append(...nodes){ this.children.push(...nodes); },
      replaceChildren(...nodes){ this.children=nodes; },
      reset(){ for (const field of FORM_FIELDS[this.id]||[]) { const node=ids.get(field); if (node) node.value=""; } },
      focus(){}
    };
  }
  const get=id=>{ if (!ids.has(id)) { const node=element(); node.id=id; ids.set(id,node); } return ids.get(id); };
  for (const [key,value] of Object.entries(input)) get(key).value=value;
  for (const id of ["workspace","pending-panel","list-stale","notice","revise-allowance-form","cancel-order-form"]) get(id).hidden=true;
  vm.runInNewContext(source,{
    URLSearchParams,AbortSignal,crypto:{randomUUID:()=>"key-"+(++keys)},
    location:{search:"?project="+encodeURIComponent(base+"materials")},
    document:{getElementById:get,createElement:element},
    fetch:async(url,opts)=>{
      const call={path:url.slice(base.length),method:opts.method||"GET",
        body:opts.body?JSON.parse(opts.body):null,headers:opts.headers||{}};
      calls.push(call);
      if (call.method==="POST") lastPost=call.body;
      const custom=await handle(call);
      let routed;
      if (custom!==undefined) routed=custom;
      else if (call.method==="GET" && call.path.includes("/commands/"))
        routed=lastPost?[200,fixtureReceipt(lastPost)]:[404,{message:"Chưa có biên nhận."}];
      else if (call.method==="POST") routed=[201,fixtureReceipt(call.body)];
      else if (call.path.startsWith("allowances")) routed=[200,{account_id:account,items:[allowanceFixture()],after:null}];
      else if (call.path.startsWith("purchase-orders")) routed=[200,{account_id:account,items:[orderFixture()],after:null}];
      else routed=[200,{account_id:account,project_name:"Dự án thử",account_name:"Kiểm tra",
        items:[{counterparty_id:supplier,name:"NCC A",role:"supplier"}]}];
      const [status,data]=routed;
      return {status,ok:status>=200 && status<300,json:async()=>{
        if (data===undefined) throw new SyntaxError("non-JSON fixture response");
        return data;
      }};
    }
  });
  const tick=async()=>{ for (let i=0;i<5;i++) await new Promise(resolve=>setImmediate(resolve)); };
  function findButton(containerId,text) {
    const walk=node=>{ for (const child of node.children||[]) {
      if (child.tagName==="BUTTON" && String(child.textContent).includes(text)) return child;
      const nested=walk(child); if (nested) return nested;
    } return null; };
    const button=walk(get(containerId));
    assert.ok(button,"button rendered: "+text);
    return button;
  }
  return {get,calls,keyCount:()=>keys,start:tick,findButton,
    async submit(formId) { const form=get(formId); await form.onsubmit({preventDefault(){},target:form}); },
    async click(id) { const target=get(id); if (!target.disabled && !target.hidden) await target.onclick(); }
  };
}
async function startPreview(handle) {
  const p=preview(handle);
  await p.start();
  assert.equal(p.get("workspace").hidden,false);
  return p;
}
test("supply page exposes pending-write reconciliation controls and stale-list marker",()=>{
  assert.match(markup,/id="pending-panel"/);
  assert.match(markup,/id="check-write"/);
  assert.match(markup,/id="retry-write"/);
  assert.match(markup,/id="list-stale"/);
});
test("all five supply write shapes confirm and refresh with one minted key each",async()=>{
  const cases=[
    ["allowance","allowance-form","allowance-limit",null],
    ["revise_allowance","revise-allowance-form",null,"revise"],
    ["purchase_order","order-form","order-code",null],
    ["issue",null,null,"issue"],
    ["cancel","cancel-order-form",null,"cancel"]
  ];
  for (const [action,formId,field,setup] of cases) {
    const p=await startPreview();
    if (setup==="revise") { p.findButton("allowances","Sửa định mức").onclick(); p.get("revise-allowance-reason").value="Tăng định mức"; }
    if (setup==="issue") await p.findButton("orders","Phát hành").onclick();
    if (setup==="cancel") { p.findButton("orders","Hủy đơn").onclick(); p.get("cancel-order-reason").value="Đơn trùng"; }
    if (formId) await p.submit(formId);
    assert.match(p.get("notice").textContent,/^Đã /,action);
    assert.equal(p.get("pending-panel").hidden,true,action);
    assert.equal(p.keyCount(),1,action);
    const posts=p.calls.filter(c=>c.method==="POST");
    assert.equal(posts.length,1,action);
    assert.equal(posts[0].body.action,action,action);
    assert.equal(posts[0].body.key,"key-1",action);
    if (field) assert.equal(p.get(field).value,"",action+" clears confirmed form");
    if (setup==="revise") assert.equal(p.get("revise-allowance-form").hidden,true);
    if (setup==="cancel") assert.equal(p.get("cancel-order-form").hidden,true);
  }
});
test("pending allowance proposal offers approve and confirms with one key",async()=>{
  const pending={...allowanceFixture(),effective_version:2,pending_version:3,
    pending_limit_quantity:"12.000",approval_status:"pending",
    history:[...allowanceFixture().history,{version:3,limit_quantity:"12.000",unit:"m3",
      reason:"Tăng định mức",actor:"Hiện trường A",status:"pending"}]};
  const p=await startPreview(call=>{
    if (call.method==="GET" && call.path==="allowances")
      return [200,{account_id:account,items:[pending],after:null}];
  });
  await p.findButton("allowances","Phê duyệt định mức").onclick();
  assert.match(p.get("notice").textContent,/^Đã phê duyệt định mức/);
  assert.equal(p.get("pending-panel").hidden,true);
  assert.equal(p.keyCount(),1);
  const posts=p.calls.filter(c=>c.method==="POST");
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.action,"approve_allowance");
  assert.equal(posts[0].body.version,3);
  assert.equal(posts[0].body.key,"key-1");
});
test("dropped issue response after commit: check-write confirms exactly one effect",async()=>{
  let original, checks=0;
  const p=await startPreview(call=>{
    if (call.method==="POST") { original=call.body; return [201,undefined]; }
    if (call.path==="purchase-orders/commands/key-1")
      return [200,fixtureReceipt(original,++checks===1?{version:99}:{})];
  });
  await p.findButton("orders","Phát hành").onclick();
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("pending-panel").hidden,false);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/,"wrong receipt stays pending");
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/^Đã phát hành/);
  assert.equal(p.get("pending-panel").hidden,true);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1,"exactly one committed effect");
  assert.equal(p.calls.filter(c=>c.path==="purchase-orders/commands/key-1").length,2);
});
test("timeout on purchase order then retry resends identical payload and key",async()=>{
  let posts=0;
  const p=await startPreview(call=>{
    if (call.method==="POST" && ++posts===1) throw new Error("response dropped after commit");
  });
  await p.submit("order-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("order-code").value,"PO-1","unconfirmed form is not cleared");
  await p.click("retry-write");
  assert.match(p.get("notice").textContent,/^Đã lưu đơn nháp/);
  assert.equal(p.get("order-code").value,"");
  assert.equal(p.keyCount(),1);
  const sent=p.calls.filter(c=>c.method==="POST").map(c=>c.body);
  assert.deepEqual(sent[1],sent[0]);
  assert.equal(sent[0].key,"key-1");
});
test("malformed allowance 2xx stays pending until matching replay",async()=>{
  let posts=0;
  const p=await startPreview(call=>{
    if (call.method==="POST") return ++posts===1?[201,{action:"allowance"}]:undefined;
  });
  await p.submit("allowance-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("allowance-limit").value,"10.000");
  await p.click("retry-write");
  assert.match(p.get("notice").textContent,/^Đã đề xuất định mức/);
  assert.equal(p.get("allowance-limit").value,"");
  assert.deepEqual(p.calls.filter(c=>c.method==="POST").map(c=>c.body.key),["key-1","key-1"]);
});
test("definitive allowance conflict clears pending; corrected intent mints a fresh key",async()=>{
  let deny=true;
  const p=await startPreview(call=>{
    if (call.method==="POST" && deny) return [409,{message:"Định mức đã tồn tại cho dòng này."}];
  });
  await p.submit("allowance-form");
  assert.match(p.get("notice").textContent,/Định mức đã tồn tại/);
  assert.equal(p.get("pending-panel").hidden,true);
  assert.equal(p.get("allowance-limit").value,"10.000");
  deny=false;
  p.get("allowance-limit").value="12.000";
  await p.submit("allowance-form");
  assert.match(p.get("notice").textContent,/^Đã đề xuất định mức/);
  assert.equal(p.keyCount(),2);
  assert.deepEqual(p.calls.filter(c=>c.method==="POST").map(c=>c.body.key),["key-1","key-2"]);
});
test("confirmed cancel with failed refresh is saved-but-refresh-failed, not unknown-outcome",async()=>{
  let failRefresh=false;
  const p=await startPreview(call=>{
    if (call.method==="POST") failRefresh=true;
    if (failRefresh && call.method==="GET" && call.path.startsWith("allowances")) return [503,{message:"Không tải được."}];
  });
  p.findButton("orders","Hủy đơn").onclick();
  p.get("cancel-order-reason").value="Hủy nhầm";
  await p.submit("cancel-order-form");
  assert.match(p.get("notice").textContent,/^Đã hủy đơn mua\..*không ghi lại/);
  assert.doesNotMatch(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("pending-panel").hidden,true);
  assert.equal(p.get("list-stale").hidden,false);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  failRefresh=false;
  await p.click("reload");
  assert.equal(p.get("list-stale").hidden,true);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
});

test("receipt-only recovery survives expiration, 404, wrong account, and a broken list", async()=>{
 let routeMode="ok", original=null;
 const receiptPath="purchase-orders/commands/";
 const handle=async c=>{
  if(routeMode!=="ok") assert.equal(c.headers["X-CRM-Account"],account);
  if(c.method==="POST"){
    assert.equal(routeMode,"ok"); assert.equal(original,null); original=c.body;
    return [201,undefined];
  }
  if(routeMode==="expired") return [401,{message:"Sign in again"}];
  if(routeMode==="other") return [403,{message:"Account changed"}];
  if(routeMode==="unknown") return [404,{message:"No matching receipt yet"}];
  if(routeMode==="readable" && !c.path.startsWith(receiptPath)) return [503,{message:"List temporarily unavailable"}];
 };
 const p=await startPreview(handle);
 await p.submit("order-form"); assert.ok(original);
 assert.equal(p.get("pending-panel").hidden,false);
 assert.ok(markup.indexOf('id="pending-panel"')<markup.indexOf('id="workspace"'));
 async function checkOnly(mode) {
  routeMode=mode; const before=p.calls.length;
  await p.click("check-write"); await p.start();
  assert.deepEqual(p.calls.slice(before).map(c=>[c.method,c.path]),[["GET",receiptPath+original.key]]);
 }
 await checkOnly("expired");
 assert.equal(p.get("workspace").hidden,true);
 assert.equal(p.get("retry-write").disabled,true);
 await checkOnly("unknown"); // 404 is unknown, not a reason to resend.
 assert.equal(p.get("pending-panel").hidden,false);
 assert.equal(p.get("retry-write").disabled,true);
 await checkOnly("other");
 const before=p.calls.length; await p.click("retry-write"); await p.start();
 assert.equal(p.calls.length,before,"different account cannot resend");
 await checkOnly("readable");
 assert.equal(p.get("workspace").hidden,true,"checking a receipt does not reload the private workspace");
 assert.equal(p.get("pending-panel").hidden,true);
 assert.equal(p.get("project-recovery").hidden,false);
 routeMode="ok"; const n=p.calls.length; await p.click("refresh-project"); await p.start();
 const refresh=p.calls.slice(n);
 assert.ok(refresh.length>0 && refresh.every(x=>x.method==="GET"));
 assert.equal(p.get("workspace").hidden,false);
 assert.equal(p.calls.filter(x=>x.method==="POST").length,1);
 assert.equal(p.keyCount(),1);
});

test("confirmed write with a 401 refreshing its list keeps a standalone read-only recovery button", async()=>{
 let posted=false, restored=false;
 const handle=async c=>{
  if(c.method==="POST"){ posted=true; return [201,fixtureReceipt(c.body)]; }
  if(posted && !restored) return [401,{message:"Sign in again"}];
 };
 const p=await startPreview(handle);
 await p.submit("order-form"); await p.start();
 assert.equal(p.get("workspace").hidden,true);
 assert.equal(p.get("pending-panel").hidden,true,"the original operation is already confirmed");
 assert.equal(p.get("project-recovery").hidden,false);
 assert.match(p.get("notice").textContent,/^Đã /);
 assert.ok(markup.indexOf('id="project-recovery"')<markup.indexOf('id="workspace"'));
 restored=true;
 await p.click("refresh-project"); await p.start();
 assert.equal(p.get("workspace").hidden,false);
 assert.equal(p.calls.filter(x=>x.method==="POST").length,1);
});
