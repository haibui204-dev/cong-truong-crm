"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const path=require("node:path");
const root=path.join(__dirname,"../foundation/static");
const source=fs.readFileSync(path.join(root,"attendance.js"),"utf8");
const markup=fs.readFileSync(path.join(root,"attendance.html"),"utf8");
const scope="10000000-0000-4000-8000-000000000001";
const account="10000000-0000-4000-8000-000000000002";
const entry="10000000-0000-4000-8000-000000000010";
const newEntry="10000000-0000-4000-8000-000000000011";
const base="/api/workspaces/"+scope+"/projects/"+scope+"/";
const pad2=value=>{ const [whole,frac=""]=String(value).split("."); return whole+"."+(frac+"00").slice(0,2); };
const FORM_FIELDS={
  "record-form":["record-date","record-crew","record-member","record-role","record-hours"],
  "correct-form":["correct-role","correct-hours","correct-reason"]
};
const input={
  "range-from":"2026-12-01","range-to":"2026-12-31",
  "record-date":"2026-12-10","record-crew":"Tổ A","record-member":"Nguyễn Văn A",
  "record-role":"Thợ chính","record-hours":"8"
};
function entryFixture() {
  return {entry_id:entry,business_date:"2026-12-10",crew:"Tổ A",member:"Nguyễn Văn A",
    role:"Thợ chính",hours:"8.00",version:1,state:"active",actor:"Kiểm tra",versions:[]};
}
function fixtureReceipt(p,mutate={}) {
  if (p.action==="record") return {action:"record",entry_id:newEntry,business_date:p.business_date,
    crew:p.crew,member:p.member,role:p.role,hours:pad2(p.hours),version:1,state:"active",...mutate};
  return {action:"correct",entry_id:newEntry,supersedes_id:p.entry_id,business_date:"2026-12-10",
    crew:"Tổ A",member:"Nguyễn Văn A",role:p.role,hours:pad2(p.hours),previous_hours:"8.00",
    version:p.expected_version+1,state:"active",reason:p.reason,...mutate};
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
  for (const id of ["workspace","pending-panel","list-stale","notice","correct-form"]) get(id).hidden=true;
  vm.runInNewContext(source,{
    URLSearchParams,AbortSignal,Intl,crypto:{randomUUID:()=>"key-"+(++keys)},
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
      else if (call.method==="GET" && call.path.startsWith("attendance/commands/"))
        routed=lastPost?[200,fixtureReceipt(lastPost)]:[404,{message:"Chưa có biên nhận."}];
      else if (call.method==="POST") routed=[201,fixtureReceipt(call.body)];
      else routed=[200,{account_id:account,project_name:"Dự án thử",account_name:"Kiểm tra",
        items:[entryFixture()],totals:[{business_date:"2026-12-10",crew:"Tổ A",hours:"8.00",member_count:1}],
        active_hours_total:"8.00",active_entries:1,after:null}];
      const [status,data]=routed;
      return {status,ok:status>=200 && status<300,json:async()=>{
        if (data===undefined) throw new SyntaxError("non-JSON fixture response");
        return data;
      }};
    }
  });
  const tick=async()=>{ for (let i=0;i<5;i++) await new Promise(resolve=>setImmediate(resolve)); };
  function findButton(node,text) {
    for (const child of node.children||[]) {
      if (child.tagName==="BUTTON" && String(child.textContent).includes(text)) return child;
      const nested=findButton(child,text); if (nested) return nested;
    } return null;
  }
  return {get,calls,keyCount:()=>keys,start:tick,
    async submit(formId) { const form=get(formId); await form.onsubmit({preventDefault(){},target:form}); },
    async click(id) { const target=get(id); if (!target.disabled && !target.hidden) await target.onclick(); },
    async clickCorrect() {
      const button=findButton(get("entries"),"Sửa ngày công");
      assert.ok(button,"correct button rendered"); button.onclick();
    }
  };
}
async function startPreview(handle) {
  const p=preview(handle);
  await p.start();
  assert.equal(p.get("workspace").hidden,false);
  return p;
}
test("attendance page exposes pending-write controls and #56 Vietnam-date prefill still works",async()=>{
  assert.match(markup,/id="pending-panel"/);
  assert.match(markup,/id="check-write"/);
  assert.match(markup,/id="retry-write"/);
  assert.match(markup,/id="list-stale"/);
  const p=await startPreview();
  // Preset range/record dates are preserved by prefillDates (only fills empties).
  assert.equal(p.get("range-from").value,"2026-12-01");
  assert.equal(p.get("range-to").value,"2026-12-31");
  assert.equal(p.get("record-date").value,"2026-12-10");
});
test("record and correction shapes confirm and refresh with one minted key each",async()=>{
  for (const slot of ["record","correct"]) {
    const p=await startPreview();
    if (slot==="correct") {
      await p.clickCorrect();
      p.get("correct-hours").value="7.5"; p.get("correct-reason").value="Sửa giờ thiếu";
    }
    await p.submit(slot==="record"?"record-form":"correct-form");
    assert.match(p.get("notice").textContent,/^Đã /,slot);
    assert.equal(p.get("pending-panel").hidden,true,slot);
    assert.equal(p.keyCount(),1,slot);
    const posts=p.calls.filter(c=>c.method==="POST");
    assert.equal(posts.length,1,slot);
    assert.equal(posts[0].body.key,"key-1",slot);
    assert.equal(posts[0].body.action,slot,slot);
    assert.ok(p.calls.filter(c=>c.method==="GET" && c.path.startsWith("attendance?")).length>=2,slot+" refreshes");
    if (slot==="record") {
      assert.equal(p.get("record-crew").value,"");
      assert.equal(p.get("record-member").value,"");
      assert.equal(p.get("record-hours").value,"");
      // reset() then prefillDates() refills the Vietnam business date.
      assert.match(p.get("record-date").value,/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/);
    }
    if (slot==="correct") assert.equal(p.get("correct-form").hidden,true);
  }
});
test("dropped record response after commit: check-write confirms exactly one effect",async()=>{
  let original, checks=0;
  const p=await startPreview(call=>{
    if (call.method==="POST") { original=call.body; return [201,undefined]; }
    if (call.path==="attendance/commands/key-1")
      return [200,fixtureReceipt(original,++checks===1?{hours:"1.00"}:{})];
  });
  await p.submit("record-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("pending-panel").hidden,false);
  assert.equal(p.get("record-member").value,"Nguyễn Văn A","unconfirmed form is not cleared");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  p.get("record-member").value="Người Khác";
  await p.submit("record-form");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1,"changed resubmit refused");
  assert.equal(p.keyCount(),1);
  p.get("record-member").value="Nguyễn Văn A";
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/,"wrong receipt stays pending");
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/^Đã ghi nhận ngày công/);
  assert.equal(p.get("record-member").value,"");
  assert.match(p.get("record-date").value,/^[0-9]{4}-[0-9]{2}-[0-9]{2}$/,"prefillDates refills after reset");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1,"exactly one committed effect");
  assert.equal(p.calls.filter(c=>c.path==="attendance/commands/key-1").length,2);
});
test("timeout on correction then retry resends identical payload and key",async()=>{
  let posts=0;
  const p=await startPreview(call=>{
    if (call.method==="POST" && ++posts===1) throw new Error("response dropped after commit");
  });
  await p.clickCorrect();
  p.get("correct-hours").value="6.5"; p.get("correct-reason").value="Về sớm";
  await p.submit("correct-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("correct-form").hidden,false,"correction form stays open while pending");
  await p.click("retry-write");
  assert.match(p.get("notice").textContent,/^Đã ghi bản sửa/);
  assert.equal(p.get("correct-form").hidden,true);
  assert.equal(p.keyCount(),1);
  const sent=p.calls.filter(c=>c.method==="POST").map(c=>c.body);
  assert.deepEqual(sent[1],sent[0]);
  assert.equal(sent[0].key,"key-1");
  assert.equal(sent[0].entry_id,entry);
});
test("malformed correction 2xx stays pending until matching replay",async()=>{
  let posts=0;
  const p=await startPreview(call=>{
    if (call.method==="POST") return ++posts===1?[201,{action:"correct",entry_id:entry}]:undefined;
  });
  await p.clickCorrect();
  p.get("correct-reason").value="Lý do sửa";
  await p.submit("correct-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  await p.click("retry-write");
  assert.match(p.get("notice").textContent,/^Đã ghi bản sửa/);
  assert.deepEqual(p.calls.filter(c=>c.method==="POST").map(c=>c.body.key),["key-1","key-1"]);
});
test("definitive duplicate record clears pending; corrected new intent mints a fresh key",async()=>{
  let deny=true;
  const p=await startPreview(call=>{
    if (call.method==="POST" && deny) return [409,{message:"Ngày công đã ghi cho tổ này."}];
  });
  await p.submit("record-form");
  assert.match(p.get("notice").textContent,/Ngày công đã ghi/);
  assert.equal(p.get("pending-panel").hidden,true);
  assert.equal(p.get("record-member").value,"Nguyễn Văn A");
  deny=false;
  p.get("record-member").value="Nguyễn Văn B";
  await p.submit("record-form");
  assert.match(p.get("notice").textContent,/^Đã ghi nhận/);
  assert.equal(p.keyCount(),2);
  assert.deepEqual(p.calls.filter(c=>c.method==="POST").map(c=>c.body.key),["key-1","key-2"]);
});
test("confirmed record with failed refresh is saved-but-refresh-failed, not unknown-outcome",async()=>{
  let failRefresh=false;
  const p=await startPreview(call=>{
    if (call.method==="POST") failRefresh=true;
    if (failRefresh && call.method==="GET" && call.path.startsWith("attendance?"))
      return [503,{message:"Không tải được."}];
  });
  await p.submit("record-form");
  assert.match(p.get("notice").textContent,/^Đã ghi nhận ngày công\..*không ghi lại/);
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
 const receiptPath="attendance/commands/";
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
 await p.submit("record-form"); assert.ok(original);
 p.get("range-from").value="invalid edited range";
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
 assert.ok(refresh.some(x=>x.path.startsWith("attendance?from=2026-12-01&to=2026-12-31")),"refresh uses last loaded dates");
assert.equal(p.get("range-from").value,"invalid edited range","do not discard unsaved range input");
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
 await p.submit("record-form"); await p.start();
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
