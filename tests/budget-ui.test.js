"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
const root=path.join(__dirname,"../foundation/static");
const source=fs.readFileSync(path.join(root,"budget.js"),"utf8");
const markup=fs.readFileSync(path.join(root,"budget.html"),"utf8");
const scope="10000000-0000-4000-8000-000000000001";
const account="10000000-0000-4000-8000-000000000002";
const work="10000000-0000-4000-8000-000000000003";
const line="10000000-0000-4000-8000-000000000004";
const base="/api/workspaces/"+scope+"/projects/"+scope+"/";
const stamp={approved_by:account,approved_at:"2026-12-11T10:00:00.234567+00:00"};
const totals={budget_vnd:15000,actual_vnd:4000,recognized_cost_vnd:4000,commitments_vnd:3000,exposure_vnd:7000,recognized_payables_vnd:4000,committed_purchase_orders_vnd:3000,variance_vnd:11000,exposure_variance_vnd:8000};
function fixtureReceipt(p,changes={}) {
  if (p.action==="budget") return {action:"budget",budget_line_id:line,work_item_id:p.work_item_id.toLowerCase(),
    boq_version:p.boq_version,version:1,supersedes_version:null,amount_vnd:p.amount_vnd,reason:null,...stamp,...changes};
  return {action:"revise_budget",budget_line_id:p.budget_line_id.toLowerCase(),work_item_id:work,
    version:p.expected_version+1,supersedes_version:p.expected_version,amount_vnd:p.amount_vnd,reason:p.reason,...stamp,...changes};
}
function preview(handle=()=>undefined) {
  const ids=new Map(),listeners=new Map(),calls=[];
  let keys=0;
  const get=id=>{
    if(!ids.has(id)) ids.set(id,{value:"",hidden:false,disabled:false,textContent:"",children:[],events:new Map(),
      addEventListener(name,cb){this.events.set(name,cb);},append(n){this.children.push(n);},
      replaceChildren(...children){this.children=children;}});
    return ids.get(id);
  };
  for (const id of ["workspace","check-write","retry-write","budget-stale","notice"]) get(id).hidden=true;
  const fixtures={"create-item":work,"create-version":"2","create-amount":"0",
    "revise-line":line,"revise-version":"3","revise-amount":"15000","revise-reason":"\u0085Dự toán thử\u0085"};
  for (const [id,value] of Object.entries(fixtures)) get(id).value=value;
  vm.runInNewContext(source,{
    URLSearchParams,AbortSignal,crypto:{randomUUID:()=>"key-"+(++keys)},
    location:{search:"?project="+encodeURIComponent(base+"materials")+"&account="+account},
    document:{getElementById:get,createElement:()=>get(Symbol()),addEventListener:(name,cb)=>listeners.set(name,cb)},
    fetch:async(url,opts)=>{
      assert.ok(url.startsWith(base));
      assert.equal(opts.headers["X-CRM-Account"],account);
      const c={route:url.slice(base.length),method:opts.method,payload:opts.body?JSON.parse(opts.body):undefined};
      calls.push(c);
      const [status,data]=(await handle(c))??(
        c.route==="materials"?[200,{project_name:"Dự án thử",account_name:"Người thử"}]:
        c.route.startsWith("budget/commands/")?[404,{message:"Không có biên nhận."}]:
        c.method==="POST"?[201,fixtureReceipt(c.payload)]:
        [200,{role:"manager",lines:[],totals}]
      );
      return {status,ok:status>=200&&status<300,json:async()=>{
        if (data===undefined) throw new SyntaxError("unreadable fixture JSON");
        return data;
      }};
    }
  });
  return {get,calls,keyCount:()=>keys,start:()=>listeners.get("DOMContentLoaded")(),click(id){
    assert.match(markup,new RegExp('id="'+id+'"'));
    if (!get(id).disabled && !get(id).hidden) return get(id).events.get("click")();
  }};
}
test("create accepts explicit zero, clears the field after verified receipt and never converts blank to zero",async()=>{
  const p=preview();
  await p.start();
  await p.click("create");
  assert.equal(p.calls.find(c=>c.method==="POST").payload.amount_vnd,0);
  assert.match(p.get("notice").textContent,/Đã duyệt ngân sách/);
  assert.equal(p.get("create-amount").value,"");
  await p.click("create");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  assert.equal(p.keyCount(),1);
  assert.deepEqual(p.calls.map(c=>c.method+" "+c.route),["GET materials","GET budget","POST budget","GET materials","GET budget"]);
});
test("revision must confirm the actual response action and matching successor, amount, actor and reason",async()=>{
  let attempts=0;
  const changes=[{action:"revise"},{version:3},{supersedes_version:2},{amount_vnd:100},
    {approved_by:scope},{reason:"Không khớp"},{approved_at:"invalid"}];
  const p=preview(c=>c.method==="POST"?[201,fixtureReceipt(c.payload,changes[attempts++])]:undefined);
  await p.start();
  await p.click("revise");
  for (let i=0;i<changes.length;i++) {
    assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
    assert.equal(p.get("revise-amount").value,"15000");
    assert.equal(p.get("create").disabled,true);
    await p.click("retry-write");
  }
  assert.equal(p.keyCount(),1);
  const sent=p.calls.filter(c=>c.method==="POST").map(c=>c.payload);
  assert.equal(sent.length,8);
  for(const command of sent) assert.deepEqual(command,sent[0]);
  assert.equal(sent[0].reason,"Dự toán thử");
  assert.match(p.get("notice").textContent,/Đã duyệt bản ngân sách mới/);
  assert.equal(p.get("revise-amount").value,"");
});
test("unreadable 2xx and wrong creation receipt leave pending until scoped receipt matches",async()=>{
  let post,checks=0;
  const p=preview(c=>{
    if(c.method==="POST"){post=c.payload;return [201,undefined];}
    if(c.route.startsWith("budget/commands/")) {
      assert.equal(c.route,"budget/commands/key-1");
      return [200,fixtureReceipt(post,++checks===1?{boq_version:1}:{})];
    }
  });
  await p.start();
  await p.click("create");
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/^Chưa xác nhận/);
  assert.equal(p.get("create-amount").value,"0");
  await p.click("check-write");
  assert.match(p.get("notice").textContent,/^Đã duyệt ngân sách/);
  assert.equal(p.get("create-amount").value,"");
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
});
test("after timeout, auth loss and authorized 404, explicit retry uses one immutable key and payload",async()=>{
  for (const status of [401,403]) {
    let posts=0, authorized=true, lookups=0;
    const p=preview(c=>{
      if(c.method==="POST"){
        if(++posts===1) throw new Error("original request lost");
        if(!authorized) return [status,{message:"Không đủ quyền."}];
      }
      if(c.route.startsWith("budget/commands/")){
        lookups++;
        assert.equal(c.route,"budget/commands/key-1");
        return [authorized?404:status,{message:"Chưa có biên nhận."}];
      }
    });
    await p.start();
    await p.click("revise");
    authorized=false;
    await p.click("retry-write");
    assert.equal(p.get("workspace").hidden,true);
    await p.click("check-write");
    authorized=true;
    await p.click("check-write");
    assert.equal(lookups,2);
    assert.equal(posts,2,"receipt lookups never write");
    assert.equal(p.get("workspace").hidden,true,"missing receipt cannot redisplay cached data");
    p.get("revise-amount").value="25";
    await p.click("retry-write");
    const sent=p.calls.filter(c=>c.method==="POST").map(c=>c.payload);
    assert.equal(p.keyCount(),1);
    assert.deepEqual(sent,[sent[0],sent[0],sent[0]]);
    assert.equal(sent[0].amount_vnd,15000);
    assert.equal(p.get("revise-amount").value,"25");
    assert.equal(p.get("workspace").hidden,false);
    assert.equal(p.get("retry-write").hidden,true);
  }
});
test("post-write read failure preserves acknowledgement and stale marker until fresh totals load",async()=>{
  let fail=false;
  const p=preview(c=>{
    if(c.method==="POST") fail=true;
    if(fail && c.method==="GET" && c.route==="budget") return [503,{message:"Không tải được dữ liệu."}];
  });
  await p.start();
  await p.click("revise");
  assert.match(p.get("notice").textContent,/^Đã duyệt bản ngân sách mới.*không ghi lại/);
  assert.equal(p.get("budget-stale").hidden,false);
  assert.equal(p.get("retry-write").hidden,true);
  assert.equal(p.get("revise-amount").value,"");
  fail=false;
  await p.click("reload");
  assert.equal(p.get("budget-stale").hidden,true);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
});
test("a late or successful context cannot show a failed protected budget read",async()=>{
  let deny=true;
  const p=preview(c=>deny&&c.route==="budget"?[403,{message:"Không đủ quyền."}]:undefined);
  await p.start();
  assert.equal(p.get("workspace").hidden,true);
  deny=false;
  await p.click("reload");
  assert.equal(p.get("workspace").hidden,false);
});
