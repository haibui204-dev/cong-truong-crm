"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const vm=require("node:vm");
const path=require("node:path");
const root=path.join(__dirname,"../foundation/static");
const source=fs.readFileSync(path.join(root,"stock.js"),"utf8");
const markup=fs.readFileSync(path.join(root,"stock.html"),"utf8");
const scope="10000000-0000-4000-8000-000000000001";
const account="10000000-0000-4000-8000-000000000002";
const siteA="10000000-0000-4000-8000-000000000010";
const siteB="10000000-0000-4000-8000-000000000011";
const order="10000000-0000-4000-8000-000000000020";
const orderLine="10000000-0000-4000-8000-000000000021";
const boqItem="10000000-0000-4000-8000-000000000030";
const movement1="10000000-0000-4000-8000-000000000040";
const movement2="10000000-0000-4000-8000-000000000041";
const transferId="10000000-0000-4000-8000-000000000050";
const receiptId="10000000-0000-4000-8000-000000000060";
const receiptLine="10000000-0000-4000-8000-000000000061";
const reversalId="10000000-0000-4000-8000-000000000070";
const newSite="10000000-0000-4000-8000-000000000080";
const base="/api/workspaces/"+scope+"/projects/"+scope+"/";
const pad=value=>{ const [whole,frac=""]=String(value).split("."); return whole+"."+(frac+"000").slice(0,3); };
const FORM_FIELDS={
  "site-form":["site-code","site-name"],
  "receipt-form":["receipt-order","receipt-site","receipt-date"],
  "issue-form":["issue-site","issue-boq-version","issue-boq-item","issue-unit","issue-quantity","issue-date"],
  "transfer-form":["transfer-from","transfer-to","transfer-boq-version","transfer-boq-item","transfer-unit","transfer-quantity","transfer-date"],
  "reverse-form":["reverse-quantity","reverse-reason","reverse-date"]
};
const input={
  "site-code":"KHO-A","site-name":"Kho A",
  "receipt-order":order,"receipt-site":siteA,"receipt-date":"2026-12-05",
  "issue-site":siteA,"issue-boq-version":"1","issue-boq-item":boqItem,"issue-unit":"m3",
  "issue-quantity":"7.000","issue-date":"2026-12-07",
  "transfer-from":siteA,"transfer-to":siteB,"transfer-boq-version":"1","transfer-boq-item":boqItem,
  "transfer-unit":"m3","transfer-quantity":"4.000","transfer-date":"2026-12-06",
  "reverse-quantity":"7.000","reverse-reason":"Trả lại kho","reverse-date":"2026-12-08"
};
function fixtureReceipt(p,mutate={}) {
  if (p.action==="site") return {action:"site",site_id:newSite,code:p.code,name:p.name,...mutate};
  if (p.action==="receipt") return {action:"receipt",receipt_id:receiptId,code:"PN-TEST",
    purchase_order_id:p.purchase_order_id,site_id:p.site_id,received_on:p.received_on,
    lines:p.lines.map(line=>({receipt_line_id:receiptLine,order_line_id:line.order_line_id,
      quantity:pad(line.quantity)})),...mutate};
  if (p.action==="issue") return {action:"issue",movement_id:movement1,site_id:p.site_id,
    boq_version:p.boq_version,boq_item_id:p.boq_item_id,unit:p.unit,quantity:pad(p.quantity),
    occurred_on:p.occurred_on,...mutate};
  if (p.action==="transfer") return {action:"transfer",transfer_id:transferId,
    from_site_id:p.from_site_id,to_site_id:p.to_site_id,boq_version:p.boq_version,
    boq_item_id:p.boq_item_id,unit:p.unit,quantity:pad(p.quantity),occurred_on:p.occurred_on,
    movement_ids:[movement1,movement2],...mutate};
  return {action:"reverse",reversal_movement_ids:[reversalId],reverses_movement_ids:[p.movement_id],
    kind:"issue",quantity:pad(p.quantity),reason:p.reason,occurred_on:p.occurred_on,...mutate};
}
function preview(handle=()=>undefined) {
  const ids=new Map(), calls=[]; let keys=0, lastPost=null;
  function element(tag="div") {
    return {tagName:String(tag).toUpperCase(),value:"",children:[],textContent:"",hidden:false,
      disabled:false,dataset:{},type:"",id:"",
      append(...nodes){ this.children.push(...nodes); },
      replaceChildren(...nodes){ this.children=nodes; },
      querySelectorAll(selector){ const found=[];
        const walk=node=>{ for (const child of node.children||[]) {
          if (selector==="input" && child.tagName==="INPUT") found.push(child); walk(child); } };
        walk(this); return found; },
      reset(){ for (const field of FORM_FIELDS[this.id]||[]) { const node=ids.get(field); if (node) node.value=""; }
        const walk=node=>{ for (const child of node.children||[]) { if ("value" in child) child.value=""; walk(child); } };
        walk(this); },
      focus(){}
    };
  }
  const get=id=>{ if (!ids.has(id)) { const node=element(); node.id=id; ids.set(id,node); } return ids.get(id); };
  for (const [key,value] of Object.entries(input)) get(key).value=value;
  for (const id of ["workspace","pending-panel","list-stale","notice"]) get(id).hidden=true;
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
      else if (call.path.startsWith("stock?view=balances")) routed=[200,{account_id:account,project_name:"Dự án thử",account_name:"Kiểm tra",items:[],after:null}];
      else if (call.path.startsWith("deliveries")) routed=[200,{account_id:account,items:[],after:null}];
      else if (call.path.startsWith("stock-sites")) routed=[200,{account_id:account,items:[{site_id:siteA,code:"KHO-A",name:"Kho A"},{site_id:siteB,code:"KHO-B",name:"Kho B"}],after:null}];
      else if (call.path.startsWith("purchase-orders")) routed=[200,{account_id:account,items:[{purchase_order_id:order,code:"PO-1",supplier_name:"NCC",state:"issued",lines:[{line_id:orderLine,outstanding_quantity:"10.000"}]}],after:null}];
      else routed=[200,{account_id:account,items:[{movement_id:movement1,kind:"issue",direction:-1,quantity:"7.000",unit:"m3",site_code:"KHO-A",boq_code:"MONG",boq_name:"Móng",occurred_on:"2026-12-07",actor:"Kiểm tra"}],after:null}];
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
    createElement:element,
    setReceiptLines(quantity="6.000") {
      const field=element("input"); field.dataset.lineId=orderLine; field.value=quantity;
      const label=element("label"); label.append(field);
      get("receipt-lines").replaceChildren(label);
    },
    async submit(formId) { const form=get(formId); await form.onsubmit({preventDefault(){},target:form}); },
    async click(id) { const target=get(id); if (!target.disabled && !target.hidden) await target.onclick(); },
    async clickReverse() { const button=findButton(get("movements"),"Đảo bút toán"); assert.ok(button,"reverse button rendered"); await button.onclick(); }
  };
}
async function startPreview(handle) {
  const p=preview(handle);
  await p.start();
  assert.equal(p.get("workspace").hidden,false);
  return p;
}
test("stock page exposes pending-write reconciliation controls and stale-list marker",()=>{
  assert.match(markup,/id="pending-panel"/);
  assert.match(markup,/id="check-write"/);
  assert.match(markup,/id="retry-write"/);
  assert.match(markup,/id="list-stale"/);
});
test("all five stock write shapes confirm, refresh and clear with one minted key each",async()=>{
  const cases=[
    ["site","site-form","site-name",null],
    ["receipt","receipt-form",null,"receipt"],
    ["issue","issue-form","issue-quantity",null],
    ["transfer","transfer-form","transfer-quantity",null],
    ["reverse","reverse-form","reverse-reason","reverse"]
  ];
  for (const [slot,formId,field,setup] of cases) {
    const p=await startPreview();
    if (setup==="receipt") p.setReceiptLines();
    if (setup==="reverse") await p.clickReverse();
    const before=p.calls.length;
    await p.submit(formId);
    assert.match(p.get("notice").textContent,/^Đã /,(slot));
    assert.equal(p.get("pending-panel").hidden,true,slot);
    assert.equal(p.keyCount(),1,slot);
    const posts=p.calls.filter(c=>c.method==="POST");
    assert.equal(posts.length,1,slot);
    assert.equal(posts[0].body.key,"key-1",slot);
    assert.equal(posts[0].body.action,slot==="reverse"?"reverse":slot,slot);
    assert.ok(p.calls.slice(before).some(c=>c.method==="GET" && c.path.startsWith("stock?view=balances")),slot+" refreshes");
    if (field) assert.equal(p.get(field).value,"",slot+" clears confirmed form");
    if (setup==="receipt") {
      assert.ok(p.get("receipt-lines").querySelectorAll("input").every(node=>node.value===""),"receipt lines refreshed empty");
    }
    if (setup==="reverse") assert.equal(p.get("reverse-form").hidden,true);
  }
});
test("dropped response after commit: check-write confirms exactly one effect, changed resubmit refused",async()=>{
  let original, checks=0;
  const p=await startPreview(call=>{
    if (call.method==="POST") { original=call.body; return [201,undefined]; }
    if (call.path==="stock/commands/key-1")
      return [200,fixtureReceipt(original,++checks===1?{quantity:"1.000"}:{})];
  });
  await p.submit("issue-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("pending-panel").hidden,false);
  assert.equal(p.get("issue-quantity").value,"7.000","unconfirmed form is not cleared");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  // Editing the form and resubmitting must not mint a second intent.
  p.get("issue-quantity").value="9.000";
  await p.submit("issue-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  assert.equal(p.keyCount(),1);
  // A wrong receipt on the explicit check stays pending...
  p.get("issue-quantity").value="7.000";
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("issue-quantity").value,"7.000");
  // ...and the matching receipt confirms the original single effect.
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/^Đã ghi xuất kho/);
  assert.equal(p.get("issue-quantity").value,"");
  assert.equal(p.get("pending-panel").hidden,true);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1,"exactly one committed effect");
  assert.deepEqual(p.calls.filter(c=>c.path==="stock/commands/key-1").length,2);
});
test("timeout then retry resends the identical payload and key (receipt and transfer)",async()=>{
  for (const [formId,setup] of [["receipt-form","receipt"],["transfer-form",null]]) {
    let posts=0;
    const p=await startPreview(call=>{
      if (call.method==="POST" && ++posts===1) throw new Error("response dropped after commit");
    });
    if (setup==="receipt") p.setReceiptLines("4.000");
    await p.submit(formId);
    assert.match(p.get("notice").textContent,/^Chưa xác nhận/,formId);
    assert.equal(p.get("pending-panel").hidden,false,formId);
    await p.click("retry-write");
    assert.match(p.get("notice").textContent,/^Đã /,formId);
    assert.equal(p.keyCount(),1,formId);
    const sent=p.calls.filter(c=>c.method==="POST").map(c=>c.body);
    assert.equal(sent.length,2,formId);
    assert.deepEqual(sent[1],sent[0],formId+" retry reuses original payload and key");
    assert.equal(sent[0].key,"key-1",formId);
  }
});
test("malformed successful shape stays pending until the matching replay",async()=>{
  let posts=0;
  const p=await startPreview(call=>{
    if (call.method==="POST") return ++posts===1?[201,{action:"transfer"}]:undefined;
  });
  await p.submit("transfer-form");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("transfer-quantity").value,"4.000");
  await p.click("retry-write");
  assert.match(p.get("notice").textContent,/^Đã ghi luân chuyển/);
  assert.equal(p.get("transfer-quantity").value,"");
  assert.deepEqual(p.calls.filter(c=>c.method==="POST").map(c=>c.body.key),["key-1","key-1"]);
});
test("confirmed write with failed refresh is saved-but-refresh-failed, not unknown-outcome",async()=>{
  let failRefresh=false;
  const p=await startPreview(call=>{
    if (call.method==="POST") failRefresh=true;
    if (failRefresh && call.method==="GET" && call.path.startsWith("stock?view=balances"))
      return [503,{message:"Không tải được."}];
  });
  await p.submit("issue-form");
  assert.match(p.get("notice").textContent,/^Đã ghi xuất kho\..*không ghi lại/);
  assert.doesNotMatch(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("pending-panel").hidden,true,"confirmed receipt is not pending");
  assert.equal(p.get("issue-quantity").value,"","confirmed form cleared");
  assert.equal(p.get("list-stale").hidden,false);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  failRefresh=false;
  await p.click("reload");
  assert.equal(p.get("list-stale").hidden,true);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1,"reload never rewrites a confirmed write");
});
test("definitive first rejection clears pending so a corrected new intent can be sent",async()=>{
  let deny=true;
  const p=await startPreview(call=>{
    if (call.method==="POST" && deny) return [409,{message:"Xuất vượt quá tồn kho."}];
  });
  await p.submit("issue-form");
  assert.match(p.get("notice").textContent,/Xuất vượt quá tồn kho/);
  assert.equal(p.get("pending-panel").hidden,true);
  assert.equal(p.get("issue-quantity").value,"7.000","rejected form preserved for correction");
  deny=false;
  p.get("issue-quantity").value="1.000";
  await p.submit("issue-form");
  assert.match(p.get("notice").textContent,/^Đã ghi xuất kho/);
  assert.equal(p.keyCount(),2,"corrected intent mints a fresh key after definitive rejection");
  assert.deepEqual(p.calls.filter(c=>c.method==="POST").map(c=>c.body.key),["key-1","key-2"]);
});

test("receipt-only recovery survives expiration, 404, wrong account, and a broken list", async()=>{
 let routeMode="ok", original=null;
 const receiptPath="stock/commands/";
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
 await p.submit("issue-form"); assert.ok(original);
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
 await p.submit("issue-form"); await p.start();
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
