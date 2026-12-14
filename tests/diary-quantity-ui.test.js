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
    labor:[],materials:[],...historyPage(manager?3:1)};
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
    URLSearchParams,AbortSignal,Intl,Option,TextEncoder,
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
      else if (call.path.startsWith("quantities")) routed=[200,{account_id:account,role,boq_unit:"m3",items:quantityItemsFixture(role)}];
      else if (call.path.startsWith("diary?")||call.path==="diary") routed=[200,{account_id:account,role,account_name:"Kiểm tra",project_name:"Dự án thử",today:"2026-12-12",items:[{diary_date:"2026-12-02",state:role==="manager"?"approved":"draft",version:role==="manager"?3:1,revision:1,crew:"Tổ A",work_done:"Đổ móng"}],after:null}];
      else if (call.path.startsWith("diary/")) routed=[200,detailFixture(role)];
      else routed=[200,{account_id:account,items:[],current_revision:1}];
      const [status,data,mime="application/json; charset=utf-8"]=routed;
      return {status,ok:status>=200 && status<300,headers:{get:name=>name==="content-type"?mime:null},json:async()=>{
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

function fixtureDayReceipt(record,mutate={}) {
  const save=record.action==="save";
  const revision=save ? record.base_revision+1 : record.revision;
  const state=save ? "draft" : {submit:"submitted",approve:"approved",reopen:"reopened"}[record.action];
  return {diary_date:record.diary_date,version:record.version+1,revision,state,action:record.action,
    occurred_at:"2026-12-12T00:00:00Z",...mutate};
}
function dayPosts(p) { return p.calls.filter(call=>call.method==="POST" && call.path==="diary"); }
test("ordinary diary recovery and refresh panels are outside the private workspace",()=>{
  const workspace=markup.indexOf('id="workspace"');
  for (const id of ["retry-panel","check-day-write","saved-panel","refresh-saved"])
    assert.ok(markup.indexOf('id="'+id+'"')>=0 && markup.indexOf('id="'+id+'"')<workspace,id);
});
test("ordinary diary save can check only its original receipt after authentication interruption",async()=>{
  let original,stage="initial";
  const p=await startPreview({handle:call=>{
    if (call.method==="POST" && call.path==="diary") { original=call.body; return [201,undefined]; }
    if (call.path==="diary/commands/key-1") {
      assert.equal(call.headers["X-CRM-Account"],account);
      assert.equal(call.method,"GET");
      if (stage==="expired") return [401,{message:"Hãy đăng nhập."}];
      if (stage==="other") return [403,{message:"Phiên không khớp."}];
      if (stage==="missing") return [404,{message:"Chưa có biên nhận."}];
      if (stage==="wrong") return [200,fixtureDayReceipt(original,{version:original.version+2})];
      return [200,fixtureDayReceipt(original)];
    }
    if (stage==="other" && call.path.startsWith("diary?"))
      return [200,{...detailFixture("member"),account_id:"different",items:[]}];
  }});
  await p.submit("editor");
  assert.equal(p.get("retry-panel").hidden,false);
  assert.equal(dayPosts(p).length,1);
  p.get("work-done").value="Nội dung không được gửi lần hai";
  stage="expired";
  await p.click("check-day-write");
  assert.equal(p.get("workspace").hidden,true);
  assert.equal(p.get("retry-panel").hidden,false);
  assert.equal(p.get("retry").disabled,true);
  assert.equal(p.get("day-receipt-only").hidden,false);
  stage="other";
  await p.click("retry-project");
  assert.equal(p.get("workspace").hidden,true,"wrong account cannot reopen");
  await p.click("check-day-write");
  assert.equal(p.get("retry-panel").hidden,false,"wrong account cannot clear pending");
  stage="missing";
  await p.click("retry-project");
  assert.equal(p.get("workspace").hidden,false);
  const before=p.calls.length;
  p.get("diary-date").value="";
  await p.click("check-day-write");
  assert.deepEqual(p.calls.slice(before).map(c=>c.path),["diary/commands/key-1"],"only bound GET, independent of form state");
  assert.equal(p.get("retry-panel").hidden,false);
  assert.equal(p.get("retry").disabled,true);
  await p.click("retry");
  await p.submit("editor");
  assert.equal(dayPosts(p).length,1);
  assert.equal(p.keyCount(),1);
  stage="wrong";
  await p.click("check-day-write");
  assert.equal(p.get("retry-panel").hidden,false,"wrong version stays pending");
  stage="match";
  await p.click("check-day-write");
  assert.equal(p.get("retry-panel").hidden,true);
  assert.equal(p.get("saved-panel").hidden,false);
  await p.click("refresh-saved");
  assert.equal(p.get("saved-panel").hidden,true);
  assert.equal(dayPosts(p).length,1);
});
test("ordinary diary submit keeps same-key retry in an uninterrupted session only",async()=>{
  let posted=0;
  const p=await startPreview({handle:call=>{
    if (call.method==="POST" && call.path==="diary")
      return ++posted===1 ? [201,fixtureDayReceipt(call.body,{state:"approved"})] : [201,fixtureDayReceipt(call.body)];
  }});
  await p.click("submit");
  assert.equal(p.get("retry-panel").hidden,false,"wrong submitted state does not confirm");
  assert.equal(p.get("retry").disabled,false);
  await p.click("retry");
  assert.equal(p.get("retry-panel").hidden,true);
  assert.equal(p.get("saved-panel").hidden,true);
  assert.deepEqual(dayPosts(p).map(c=>c.body),[dayPosts(p)[0].body,dayPosts(p)[0].body]);
  assert.equal(p.keyCount(),1);
});
test("ordinary diary confirmed write retains an accessible read-only refresh after a later 401",async()=>{
  let committed=false,renewed=false;
  const p=await startPreview({handle:call=>{
    if (call.method==="POST" && call.path==="diary") {
      committed=true;
      return [201,fixtureDayReceipt(call.body)];
    }
    if (committed && !renewed && call.path.startsWith("diary?")) return [401,{message:"Hãy đăng nhập."}];
  }});
  await p.submit("editor");
  assert.equal(p.get("workspace").hidden,true);
  assert.equal(p.get("retry-panel").hidden,true);
  assert.equal(p.get("saved-panel").hidden,false);
  assert.equal(p.get("refresh-saved").disabled,false,"button is outside the hidden workspace");
  renewed=true;
  await p.click("refresh-saved");
  assert.equal(p.get("workspace").hidden,false);
  assert.equal(p.get("saved-panel").hidden,true);
  assert.equal(dayPosts(p).length,1);
});
test("ordinary diary denied manual retry switches to read-only reconciliation without discarding receipt reference",async()=>{
  let original,requests=0;
  const p=await startPreview({handle:call=>{
    if (call.method==="POST" && call.path==="diary") {
      if (++requests===1) { original=call.body; return [201,undefined]; }
      assert.deepEqual(call.body,original);
      return [403,{message:"Hãy đăng nhập."}];
    }
    if (call.path==="diary/commands/key-1") return [200,fixtureDayReceipt(original)];
  }});
  await p.submit("editor");
  await p.click("retry");
  assert.equal(p.get("workspace").hidden,true);
  assert.equal(p.get("retry-panel").hidden,false);
  assert.equal(p.get("retry").disabled,true);
  await p.click("check-day-write");
  assert.equal(p.get("retry-panel").hidden,true);
  assert.equal(p.get("saved-panel").hidden,false);
  assert.equal(requests,2,"one original and one deliberately denied retry, no further POST");
});

test("quantity Check remains read-only and reachable even when an ordinary diary command remains unknown",async()=>{
  let quantity,day;
  const p=await startPreview({handle:call=>{
    if (call.method==="POST" && call.path==="quantities") { quantity=call.body; return [201,undefined]; }
    if (call.method==="POST" && call.path==="diary") { day=call.body; return [201,undefined]; }
    if (call.path==="diary/commands/"+day?.key) return [404,{message:"Không tìm thấy hồ sơ hoặc dự án."}];
    if (call.path==="quantities/commands/"+quantity?.key) return [200,fixtureReceipt(quantity)];
  }});
  await p.submit("quantity-form");
  assert.equal(p.get("quantity-pending-panel").hidden,false);
  await p.submit("editor");
  assert.ok(day,"ordinary diary save can coexist with unresolved quantity");
  await p.click("check-day-write");
  assert.equal(p.get("retry-panel").hidden,false);
  assert.equal(p.get("quantity-retry-write").disabled,true);
  const before=p.calls.length;
  await p.click("quantity-check-write");
  assert.deepEqual(p.calls.slice(before).map(c=>[c.method,c.path]),[["GET","quantities/commands/"+quantity.key]]);
  assert.equal(p.get("quantity-pending-panel").hidden,true);
  assert.equal(p.get("retry-panel").hidden,false,"resolving quantities cannot clear the diary day");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,2);
});
test("ordinary diary permits correcting only a first proven application-side size rejection",async()=>{
  let posts=0;
  const p=await startPreview({handle:call=>{
    if (call.method!=="POST" || call.path!=="diary") return;
    if (++posts===1) {
      assert.ok(Buffer.byteLength(JSON.stringify(call.body),"utf8")>65536);
      return [413,{message:"Dữ liệu gửi vượt giới hạn."}];
    }
    return [201,fixtureDayReceipt(call.body)];
  }});
  p.get("work-done").value="界".repeat(22000);
  await p.submit("editor");
  assert.equal(p.get("retry-panel").hidden,true);
  assert.match(p.get("notice").textContent,/vượt giới hạn/);
  p.get("work-done").value="Đã rút gọn";
  await p.submit("editor");
  assert.deepEqual(dayPosts(p).map(c=>c.body.key),["key-1","key-2"]);
  assert.equal(p.get("retry-panel").hidden,true);
});
test("ordinary diary does not discard an unknown attempt on non-app 413 or a later exact retry 413",async()=>{
  const message={message:"Dữ liệu gửi vượt giới hạn."};
  for (const scenario of ["non-app","smaller","after-unknown"]) {
    let posts=0;
    const p=await startPreview({handle:call=>{
      if (call.method!=="POST" || call.path!=="diary") return;
      posts++;
      if (scenario==="non-app") return [413,message,"text/html"];
      if (scenario==="after-unknown" && posts===1) return [201,undefined];
      return [413,message];
    }});
    if (scenario!=="smaller") p.get("work-done").value="界".repeat(22000);
    await p.submit("editor");
    assert.equal(p.get("retry-panel").hidden,false,scenario);
    if (scenario==="after-unknown") {
      await p.click("retry");
      assert.equal(p.get("retry-panel").hidden,false,scenario);
      assert.deepEqual(dayPosts(p).map(c=>c.body.key),["key-1","key-1"]);
    }
    await p.submit("editor");
    assert.equal(dayPosts(p).length,scenario==="after-unknown"?2:1,scenario);
    assert.equal(p.keyCount(),1,scenario);
  }
});

const diaryRows=Array.from({length:51},(_,i)=>({
  diary_date:new Date(Date.UTC(2026,11,2-i)).toISOString().slice(0,10),
  state:"draft",revision:1,crew:"Tổ A"
}));
const diaryPage=(items,after=null)=>({account_id:account,role:"member",account_name:"Kiểm tra",project_name:"Dự án thử",
  today:"2026-12-12",items,after});
const firstPage=diaryPage(diaryRows.slice(0,50),"next+/=");
const nextPath="diary?limit=50&after=next%2B%2F%3D";
const shownDates=p=>p.get("days").children.map(li=>li.children[0].dataset.date);

test("diary dates: append 50+1 once, preserve drafts, and reload the selected older day",async()=>{
  assert.match(markup,/id="older-days" type="button" aria-controls="days" hidden/);
  let finish;
  const older=diaryRows[50].diary_date;
  const p=await startPreview({handle:call=>{
    if (call.path==="diary?limit=50") return [200,firstPage];
    if (call.path===nextPath) return new Promise(resolve=>{ finish=resolve; });
    if (call.path==="diary/"+older) return [200,{...detailFixture("member"),diary_date:older}];
  }});
  assert.equal(shownDates(p).length,50);
  p.get("work-done").value="Đang sửa";
  p.get("quantity-location").value="Vị trí đang sửa";
  const before=p.calls.length, loading=p.click("older-days");
  assert.equal(p.get("older-days").disabled,true);
  await p.get("older-days").onclick();
  await p.get("reload").onclick();
  assert.deepEqual(p.calls.slice(before).map(c=>[c.method,c.path,c.headers["X-CRM-Account"]]),[["GET",nextPath,account]]);
  finish([200,diaryPage(diaryRows.slice(50))]);
  await loading;
  assert.deepEqual(shownDates(p),diaryRows.map(r=>r.diary_date));
  assert.equal(p.get("older-days").hidden,true);
  assert.equal(p.get("work-done").value,"Đang sửa");
  assert.equal(p.get("quantity-location").value,"Vị trí đang sửa");
  await p.get("days").children[50].children[0].onclick();
  await p.click("reload");
  assert.equal(shownDates(p).length,50);
  assert.equal(p.get("older-days").hidden,false);
  assert.deepEqual(p.calls.slice(-3).map(c=>c.path),["diary?limit=50","diary/"+older,
    "quantities?diary_date="+older+"&revision=1"]);
  assert.equal(p.get("diary-date").value,older);
  assert.equal(p.keyCount(),0);
});

test("diary dates: overlapping, malformed, repeated and failed pages leave the same cursor retryable",async()=>{
  const last=diaryRows.slice(50);
  const pages=[[200,diaryPage(diaryRows.slice(49))],[200,diaryPage([...last,...last])],
    [200,diaryPage([{diary_date:"2026-02-30"}])],[200,diaryPage(last,firstPage.after)],
    [503,{message:"Thử lại"}],[200,diaryPage(last)]];
  const p=await startPreview({handle:call=>{
    if (call.path==="diary?limit=50") return [200,firstPage];
    if (call.path===nextPath) return pages.shift();
  }});
  for (let i=0;i<5;i++) {
    await p.click("older-days");
    assert.deepEqual(shownDates(p),firstPage.items.map(r=>r.diary_date));
    assert.equal(p.get("notice").hidden,false);
  }
  await p.click("older-days");
  assert.equal(shownDates(p).length,51);
  assert.equal(pages.length,0);
});

test("diary dates: access loss clears the list, cursor and detail without losing quantity recovery",async()=>{
  for (const denied of [[401,{}],[403,{}],[404,{}],[200,{...firstPage,account_id:"different"}]]) {
    const p=await startPreview({handle:call=>{
      if (call.path==="diary?limit=50") return [200,firstPage];
      if (call.path===nextPath) return denied;
      if (call.method==="POST") return [201,undefined];
    }});
    await p.submit("quantity-form");
    await p.click("older-days");
    assert.equal(p.get("workspace").hidden,true);
    assert.equal(p.get("older-days").hidden,true);
    assert.deepEqual(shownDates(p),[]);
    assert.equal(p.get("day-content").children.length,0);
    assert.equal(p.get("day-pins").textContent,"");
    assert.equal(p.get("quantity-receipt-only").hidden,false);
    await p.click("quantity-check-write");
    assert.equal(p.get("quantity-pending-panel").hidden,true);
    assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  }
});

test("diary dates: a 200 downgrade clears manager actions and re-reads the selected day as member",async()=>{
  let role="manager";
  const p=await startPreview({role,handle:call=>{
    if (call.path==="diary?limit=50") return [200,{...firstPage,role}];
    if (call.path===nextPath) { role="member"; return [200,diaryPage(diaryRows.slice(50))]; }
    if (call.path==="diary/2026-12-02") return [200,{...detailFixture(role),state:"submitted",
      actions:role==="manager"?["approve"]:[]}];
    if (call.path.startsWith("quantities?")) return [200,{account_id:account,role,items:[]}];
  }});
  assert.equal(p.get("approve").hidden,false);
  p.get("decision-note").value="Ghi chú của quản lý";
  await p.click("older-days");
  assert.equal(p.get("workspace").hidden,true);
  assert.equal(p.get("approve").hidden,true);
  assert.equal(p.get("decision-note").value,"");
  assert.deepEqual(shownDates(p),[]);
  assert.equal(p.get("older-days").hidden,true);
  const before=p.calls.length;
  await p.click("retry-project");
  assert.deepEqual(p.calls.slice(before).map(c=>c.path),["diary?limit=50","diary/2026-12-02",
    "quantities?diary_date=2026-12-02&revision=1"]);
  assert.equal(p.get("workspace").hidden,false);
  assert.equal(p.get("approve").hidden,true);
  assert.equal(p.get("decision").hidden,true);
  assert.equal(p.get("decision-note").value,"");
  assert.ok(p.calls.every(c=>c.method==="GET"));
});

test("diary dates: role change keeps unknown manager writes receipt-only",async()=>{
  const p=await startPreview({role:"manager",handle:call=>{
    if (call.path==="diary?limit=50") return [200,{...firstPage,role:"manager"}];
    if (call.path===nextPath) return [200,diaryPage(diaryRows.slice(50))];
    if (call.method==="POST") return [201,undefined];
  }});
  await p.findButton("Duyệt khối lượng").onclick();
  await p.click("older-days");
  assert.equal(p.get("workspace").hidden,true);
  assert.equal(p.get("quantity-list").children.length,0);
  assert.equal(p.get("quantity-receipt-only").hidden,false);
  assert.equal(p.get("quantity-retry-write").disabled,true);
  const before=p.calls.length;
  await p.click("quantity-check-write");
  assert.deepEqual(p.calls.slice(before).map(c=>[c.method,c.path]),[["GET","quantities/commands/key-1"]]);
  assert.equal(p.get("quantity-pending-panel").hidden,true);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
});

function historyPage(upper,first=upper) {
  return {
    history_upper_version:upper,history_truncated:first>20,history_after:first>20?"before-"+(first-19):null,
    history:Array.from({length:Math.min(first,20)},(_,i)=>({
      version:first-i,revision:1,action:"save",state:"draft",actor:"Thử",occurred_at:"2026-12-12T00:00:00Z"
    }))
  };
}
function longDay() {
  return {...detailFixture("member"),version:41,revision:2,selected_revision:2,...historyPage(41)};
}
function continuation(first,changes={}) {
  return {diary_date:"2026-12-02",selected_revision:2,role:"member",account_id:account,
    ...historyPage(41,first),...changes};
}
const olderPath="diary/2026-12-02/history?revision=2&after=before-22";
const shownVersions=p=>p.get("history").children.map(row=>Number(row.dataset.version));

test("history appends 20+20+1 once without refreshing the day, notes, draft or quantities",async()=>{
  assert.match(markup,/id="older-history" type="button" aria-controls="history" hidden/);
  let finish;
  const p=await startPreview({handle:c=>{
    if (c.path==="diary/2026-12-02") return [200,longDay()];
    if (c.path===olderPath) return new Promise(resolve=>{finish=resolve;});
    if (c.path==="diary/2026-12-02/history?revision=2&after=before-2") return [200,continuation(1)];
  }});
  const before=p.calls.length;
  p.get("work-done").value="Đang sửa";
  p.get("decision-note").value="Ghi chú";
  p.get("quantity-location").value="Đang nhập";
  const pending=p.click("older-history");
  assert.equal(p.get("older-history").disabled,true);
  await p.get("older-history").onclick();
  assert.deepEqual(p.calls.slice(before).map(c=>[c.method,c.path,c.headers["X-CRM-Account"]]),[["GET",olderPath,account]]);
  finish([200,continuation(21)]);
  await pending;
  await p.click("older-history");
  assert.deepEqual(shownVersions(p),Array.from({length:41},(_,i)=>41-i));
  assert.equal(p.get("older-history").hidden,true);
  assert.equal(p.get("work-done").value,"Đang sửa");
  assert.equal(p.get("decision-note").value,"Ghi chú");
  assert.equal(p.get("quantity-location").value,"Đang nhập");
  assert.equal(p.calls.length,before+2);
  assert.equal(p.keyCount(),0);
});

test("a failed or overlapping history page preserves its boundary for a safe retry",async()=>{
  const pages=[[503,{}],[200,continuation(22)],[200,continuation(21,{history_after:"before-22"})],
    [200,continuation(21)]];
  const p=await startPreview({handle:c=>{
    if (c.path==="diary/2026-12-02") return [200,longDay()];
    if (c.path===olderPath) return pages.shift();
  }});
  for(let n=0;n<3;n++){
    await p.click("older-history");
    assert.equal(shownVersions(p).length,20);
    assert.equal(p.get("notice").hidden,false);
  }
  await p.click("older-history");
  assert.equal(shownVersions(p).length,40);
  await p.click("reload");
  assert.equal(shownVersions(p).length,20);
});

test("history loses authority or context: clear private data but retain the original quantity receipt",async()=>{
  for(const response of [[400,{}],[401,{}],[403,{}],[404,{}],
    ...[{role:"manager"},{account_id:"other"},{diary_date:"2026-12-01"},
      {selected_revision:1},{history_upper_version:42}].map(change=>[200,continuation(21,change)])]){
    const p=await startPreview({handle:c=>{
      if (c.path==="diary/2026-12-02") return [200,longDay()];
      if (c.path===olderPath) return response;
      if (c.method==="POST") return [201,undefined];
    }});
    await p.submit("quantity-form");
    await p.click("older-history");
    assert.equal(p.get("workspace").hidden,true);
    assert.equal(p.get("older-history").hidden,true);
    assert.deepEqual(shownVersions(p),[]);
    assert.equal(p.get("quantity-receipt-only").hidden,false);
    await p.click("quantity-check-write");
    assert.equal(p.get("quantity-pending-panel").hidden,true);
    assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  }
});
