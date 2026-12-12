"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const path=require("node:path");
const root=path.join(__dirname,"../foundation/static");
const source=fs.readFileSync(path.join(root,"diary.js"),"utf8");
const markup=fs.readFileSync(path.join(root,"diary.html"),"utf8");
const scope="10000000-0000-4000-8000-000000000001";
const account="10000000-0000-4000-8000-000000000002";
const itemId="10000000-0000-4000-8000-000000000010";
const measurement="10000000-0000-4000-8000-000000000020";
const releasedMeasurement="10000000-0000-4000-8000-000000000021";
const newMeasurement="10000000-0000-4000-8000-000000000022";
const base="/api/workspaces/"+scope+"/projects/"+scope+"/";
const FORM_FIELDS={
  "quantity-form":["quantity-value","quantity-unit","quantity-crew","quantity-location","quantity-evidence"]
};
function detailFixture(role) {
  const manager=role==="manager";
  return {account_id:account,account_name:"Kiểm tra",role,
    diary_date:"2026-12-02",state:manager?"approved":"draft",version:manager?3:1,revision:1,
    selected_revision:1,author_id:account,actions:manager?["reopen"]:["save","submit"],
    revision_detail:{crew:"Tổ A",work_done:"Đổ móng",weather:"sunny",temperature_c:28,conditions_note:null,
      schedule_title:"Đổ bê tông móng",boq_code:"MONG",boq_name:"Móng",planned_start_on:"2026-12-01",
      planned_finish_on:"2026-12-31",schedule_revision:1,schedule_item_id:itemId,labor_count:0,material_count:0},
    labor:[],materials:[],history:[]};
}
function quantityItemsFixture(role) {
  if (role!=="manager") return [];
  return [
    {measurement_id:measurement,quantity:"3.500",unit:"m3",state:"draft",boq_code:"MONG",crew:"Tổ A",
      author:"Kiểm tra",uom_matches:true,reason:null,released_by_name:null,released_at:null,evidence:[],
      diary_revision:1,version:1},
    {measurement_id:releasedMeasurement,quantity:"4.000",unit:"m3",state:"released",boq_code:"MONG",crew:"Tổ A",
      author:"Kiểm tra",uom_matches:true,reason:null,released_by_name:"Quản lý",released_at:"2026-12-12T00:00:00Z",
      evidence:[],diary_revision:1,version:2}
  ];
}
function fixtureReceipt(p,mutate={}) {
  const at="2026-12-12T00:00:00Z";
  if (p.action==="record") return {measurement_id:newMeasurement,version:1,event_version:1,
    action:"record",state:"draft",occurred_at:at,...mutate};
  if (p.action==="correct") return {measurement_id:p.measurement_id,version:p.expected_version+1,
    event_version:3,action:"correct",state:"draft",occurred_at:at,...mutate};
  return {measurement_id:p.measurement_id,version:p.expected_version,event_version:2,
    action:"release",state:"released",occurred_at:at,...mutate};
}
function preview({role="member",handle=()=>undefined,prompts=[]}={}) {
  const ids=new Map(), calls=[], promptCalls=[]; let keys=0, lastPost=null;
  function element(tag="div") {
    const node={tagName:String(tag).toUpperCase(),value:"",children:[],textContent:"",hidden:false,
      disabled:false,dataset:{},type:"",id:"",max:"",min:"",step:"",
      firstChild:{textContent:""},
      append(...nodes){ this.children.push(...nodes); },
      replaceChildren(...nodes){ this.children=nodes; },
      add(node){ this.children.push(node); },
      setAttribute(){},
      querySelectorAll(){ return []; },
      querySelector(){ return element("input"); },
      reset(){ for (const field of FORM_FIELDS[this.id]||[]) { const target=ids.get(field); if (target) target.value=""; } },
      focus(){}, remove(){ this.removed=true; }
    };
    return node;
  }
  const get=id=>{ if (!ids.has(id)) { const node=element(); node.id=id; ids.set(id,node); } return ids.get(id); };
  get("quantity-value").value="3.500";
  get("quantity-crew").value="Tổ A";
  get("quantity-location").value="Trục A";
  for (const id of ["workspace","quantity-pending-panel","notice","retry-project"]) get(id).hidden=true;
  class Option { constructor(text,value){ this.textContent=text; this.value=value; } }
  vm.runInNewContext(source,{
    URLSearchParams,AbortSignal,Intl,Option,
    crypto:{randomUUID:()=>"key-"+(++keys)},
    location:{search:"?project="+encodeURIComponent(base+"materials")},
    window:{prompt(message){ promptCalls.push(message); return prompts.length?prompts.shift():null; }},
    document:{getElementById:get,createElement:element},
    fetch:async(url,opts)=>{
      const call={path:url.slice(base.length),method:opts.method||"GET",
        body:opts.body?JSON.parse(opts.body):null,headers:opts.headers||{}};
      calls.push(call);
      if (call.method==="POST" && call.path.startsWith("quantities")) lastPost=call.body;
      const custom=await handle(call);
      let routed;
      if (custom!==undefined) routed=custom;
      else if (call.method==="GET" && call.path.startsWith("quantities/commands/"))
        routed=lastPost?[200,fixtureReceipt(lastPost)]:[404,{message:"Chưa có biên nhận."}];
      else if (call.method==="POST" && call.path.startsWith("quantities")) routed=[201,fixtureReceipt(call.body)];
      else if (call.path.startsWith("quantities")) routed=[200,{account_id:account,boq_unit:"m3",items:quantityItemsFixture(role)}];
      else if (call.path.startsWith("diary?")||call.path==="diary") routed=[200,{account_id:account,account_name:"Kiểm tra",project_name:"Dự án thử",today:"2026-12-12",items:[{diary_date:"2026-12-02",state:role==="manager"?"approved":"draft",version:role==="manager"?3:1,revision:1,crew:"Tổ A",work_done:"Đổ móng"}],after:null}];
      else if (call.path.startsWith("diary/")) routed=[200,detailFixture(role)];
      else routed=[200,{account_id:account,items:[],current_revision:1}];
      const [status,data]=routed;
      return {status,ok:status>=200 && status<300,json:async()=>{
        if (data===undefined) throw new SyntaxError("non-JSON fixture response");
        return data;
      }};
    }
  });
  const tick=async()=>{ for (let i=0;i<8;i++) await new Promise(resolve=>setImmediate(resolve)); };
  function findButton(text) {
    const walk=node=>{ for (const child of node.children||[]) {
      if (child.tagName==="BUTTON" && String(child.textContent).includes(text)) return child;
      const nested=walk(child); if (nested) return nested;
    } return null; };
    const button=walk(get("quantity-list"));
    assert.ok(button,"button rendered: "+text);
    return button;
  }
  return {get,calls,keyCount:()=>keys,promptCalls,start:tick,findButton,
    async submit(formId) { const form=get(formId); await form.onsubmit({preventDefault(){},target:form}); await tick(); },
    async click(id) { const target=get(id); if (!target.disabled && !target.hidden) await target.onclick(); }
  };
}
async function startPreview(options) {
  const p=preview(options);
  await p.start();
  assert.equal(p.get("workspace").hidden,false);
  return p;
}
test("diary page exposes quantity pending-write reconciliation controls",()=>{
  assert.match(markup,/id="quantity-pending-panel"/);
  assert.match(markup,/id="quantity-check-write"/);
  assert.match(markup,/id="quantity-retry-write"/);
});
test("quantity record confirms and clears the confirmed form with one minted key",async()=>{
  const p=await startPreview();
  await p.submit("quantity-form");
  assert.match(p.get("notice").textContent,/^Đã cập nhật khối lượng thi công\.$/);
  assert.equal(p.get("quantity-pending-panel").hidden,true);
  assert.equal(p.get("quantity-value").value,"");
  assert.equal(p.keyCount(),1);
  const posts=p.calls.filter(c=>c.method==="POST" && c.path.startsWith("quantities"));
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.action,"record");
  assert.equal(posts[0].body.key,"key-1");
});
test("dropped quantity record response after commit: check-write confirms exactly one effect",async()=>{
  let original, checks=0;
  const p=await startPreview({handle:call=>{
    if (call.method==="POST" && call.path.startsWith("quantities")) { original=call.body; return [201,undefined]; }
    if (call.path==="quantities/commands/key-1")
      return [200,fixtureReceipt(original,++checks===1?{state:"released"}:{})];
  }});
  await p.submit("quantity-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận lệnh khối lượng/);
  assert.equal(p.get("quantity-pending-panel").hidden,false);
  assert.equal(p.get("quantity-value").value,"3.500","unconfirmed form is not cleared");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  p.get("quantity-value").value="9.000";
  await p.submit("quantity-form");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1,"changed resubmit refused");
  assert.equal(p.keyCount(),1);
  p.get("quantity-value").value="3.500";
  await p.click("quantity-check-write");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận lệnh khối lượng/,"wrong receipt stays pending");
  await p.click("quantity-check-write");
  assert.match(p.get("notice").textContent,/^Đã cập nhật khối lượng thi công\.$/);
  assert.equal(p.get("quantity-value").value,"");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1,"exactly one committed effect");
  assert.equal(p.calls.filter(c=>c.path==="quantities/commands/key-1").length,2);
});
test("timeout on quantity release then retry resends identical payload and key",async()=>{
  let posts=0;
  const p=await startPreview({role:"manager",handle:call=>{
    if (call.method==="POST" && ++posts===1) throw new Error("response dropped after commit");
  }});
  await p.findButton("Duyệt khối lượng").onclick();
  assert.match(p.get("notice").textContent,/^Chưa xác nhận lệnh khối lượng/);
  assert.equal(p.get("quantity-pending-panel").hidden,false);
  await p.click("quantity-retry-write");
  assert.match(p.get("notice").textContent,/^Đã cập nhật khối lượng thi công\.$/);
  assert.equal(p.keyCount(),1);
  const sent=p.calls.filter(c=>c.method==="POST" && c.path.startsWith("quantities")).map(c=>c.body);
  assert.equal(sent.length,2);
  assert.deepEqual(sent[1],sent[0]);
  assert.equal(sent[0].action,"release");
  assert.equal(sent[0].measurement_id,measurement);
});
test("malformed correction 2xx stays pending; retry reuses prompt payload without re-prompting",async()=>{
  let posts=0;
  const p=await startPreview({role:"manager",prompts:["2.500","Sửa lại khối lượng"],handle:call=>{
    if (call.method==="POST" && call.path.startsWith("quantities"))
      return ++posts===1?[201,{version:3}]:undefined;
  }});
  await p.findButton("Sửa khối lượng").onclick();
  assert.match(p.get("notice").textContent,/^Chưa xác nhận lệnh khối lượng/);
  assert.equal(p.promptCalls.length,2);
  await p.click("quantity-retry-write");
  assert.match(p.get("notice").textContent,/^Đã cập nhật khối lượng thi công\.$/);
  assert.equal(p.promptCalls.length,2,"retry must not prompt again");
  const sent=p.calls.filter(c=>c.method==="POST" && c.path.startsWith("quantities")).map(c=>c.body);
  assert.deepEqual(sent[1],sent[0]);
  assert.equal(sent[0].action,"correct");
  assert.equal(sent[0].measurement_id,releasedMeasurement);
  assert.equal(sent[0].key,"key-1");
});
test("definitive release conflict clears pending; a fresh release mints a new key",async()=>{
  let deny=true;
  const p=await startPreview({role:"manager",handle:call=>{
    if (call.method==="POST" && deny) return [409,{message:"Khối lượng đã thay đổi."}];
  }});
  await p.findButton("Duyệt khối lượng").onclick();
  assert.match(p.get("notice").textContent,/Khối lượng đã thay đổi/);
  assert.equal(p.get("quantity-pending-panel").hidden,true);
  deny=false;
  await p.findButton("Duyệt khối lượng").onclick();
  assert.match(p.get("notice").textContent,/^Đã cập nhật khối lượng thi công\.$/);
  assert.equal(p.keyCount(),2);
  assert.deepEqual(p.calls.filter(c=>c.method==="POST" && c.path.startsWith("quantities")).map(c=>c.body.key),["key-1","key-2"]);
});

test("receipt-only recovery survives expiration, 404, wrong account, and a broken list", async()=>{
 let routeMode="ok", original=null;
 const receiptPath="quantities/commands/";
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
 const p=await startPreview({handle});
 await p.submit("quantity-form"); assert.ok(original);
 assert.equal(p.get("quantity-pending-panel").hidden,false);
 assert.ok(markup.indexOf('id="quantity-pending-panel"')<markup.indexOf('id="workspace"'));
 async function checkOnly(mode) {
  routeMode=mode; const before=p.calls.length;
  await p.click("quantity-check-write"); await p.start();
  assert.deepEqual(p.calls.slice(before).map(c=>[c.method,c.path]),[["GET",receiptPath+original.key]]);
 }
 await checkOnly("expired");
 assert.equal(p.get("workspace").hidden,true);
 assert.equal(p.get("quantity-retry-write").disabled,true);
 await checkOnly("unknown"); // 404 is unknown, not a reason to resend.
 assert.equal(p.get("quantity-pending-panel").hidden,false);
 assert.equal(p.get("quantity-retry-write").disabled,true);
 await checkOnly("other");
 const before=p.calls.length; await p.click("quantity-retry-write"); await p.start();
 assert.equal(p.calls.length,before,"different account cannot resend");
 await checkOnly("readable");
 assert.equal(p.get("workspace").hidden,true,"checking a receipt does not reload the private workspace");
 assert.equal(p.get("quantity-pending-panel").hidden,true);
 assert.equal(p.get("project-recovery").hidden,false);
 routeMode="ok"; const n=p.calls.length; await p.click("retry-project"); await p.start();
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
 const p=await startPreview({handle});
 await p.submit("quantity-form"); await p.start();
 assert.equal(p.get("workspace").hidden,true);
 assert.equal(p.get("quantity-pending-panel").hidden,true,"the original operation is already confirmed");
 assert.equal(p.get("project-recovery").hidden,false);
 assert.match(p.get("notice").textContent,/^Đã /);
 assert.ok(markup.indexOf('id="project-recovery"')<markup.indexOf('id="workspace"'));
 restored=true;
 await p.click("retry-project"); await p.start();
 assert.equal(p.get("workspace").hidden,false);
 assert.equal(p.calls.filter(x=>x.method==="POST").length,1);
});
