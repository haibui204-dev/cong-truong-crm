"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../foundation/static/claims.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "../foundation/static/claims.html"), "utf8");
const id = "01234567-0123-4123-8123-012345678901";
const persistedId = "fedcba98-7654-4321-8123-012345678901";
function savedReceipt(payload, status=201) {
  const {action,counterparty_id,agreement_id,amount_vnd}=payload;
  const match={action,counterparty_id:counterparty_id.toLowerCase(),agreement_id:agreement_id.toLowerCase(),amount_vnd};
  if (action==="advance") return {status,data:{...match,advance_id:persistedId,
    received_on:payload.received_on,applied_vnd:0,outstanding_vnd:amount_vnd}};
  const {advance_id,amount_vnd:appliedAmount}=payload.applications[0];
  return {status,data:{...match,settlement_id:persistedId,settled_on:payload.settled_on,
    applied_vnd:appliedAmount,applied:[{advance_id:advance_id.toLowerCase(),amount_vnd:appliedAmount,outstanding_vnd:0}]}};
}
const base = `/api/workspaces/${id}/projects/${id}/`;

function preview(handle) {
  function element() {
    return {children: [], value: "", textContent: "", hidden: false, disabled: false,
      events: new Map(), attributes: new Map(), focused: false,
      append(node) { this.children.push(node); },
      replaceChildren(...nodes) { this.children = nodes; },
      addEventListener(name, listener) { this.events.set(name, listener); },
      setAttribute(name, value) { this.attributes.set(name, value); },
      removeAttribute(name) { this.attributes.delete(name); },
      focus() { this.focused=true; }};
  }
  const items = new Map();
  const get = name => {
    if (!items.has(name)) items.set(name, element());
    return items.get(name);
  };
  for (const name of ["advance-party","advance-agreement","settle-party","settle-agreement","settle-advance"])
    get(name).value = id;
  for (const name of ["advance-amount","settle-amount","settle-apply"]) get(name).value = "1000";
  for (const name of ["advance-date","settle-date"]) get(name).value = "2026-12-11";
  let keys = 0;
  const calls = [], documentEvents = new Map();
  const ctx = vm.createContext({URLSearchParams, AbortSignal,
    location:{search:"?project="+encodeURIComponent(base+"materials")},
    document:{getElementById:get,createElement:element,
      addEventListener(name, listener) { documentEvents.set(name, listener); }},
    crypto:{randomUUID:()=>`key-${++keys}`},
    async fetch(url, opt) {
      const [resource,query] = url.slice(base.length).split("?");
      const params = new URLSearchParams(query);
      const payload = opt.body ? JSON.parse(opt.body) : undefined;
      calls.push({resource,method:opt.method,payload,params});
      const outcome = await handle(resource,opt.method,payload,params);
      const status = typeof outcome==="number" ? outcome : outcome.status;
      return {ok:status<400, status, json:async()=>typeof outcome==="number"
        ? {claims:[],after:null,advances:[],settlements:[]} : outcome.unreadable
          ? Promise.reject(new SyntaxError("invalid fixture JSON")) : outcome.data};
    }});
  vm.runInContext(source, ctx);
  return {get,calls,generatedKeys:()=>keys,advance:()=>ctx.recordAdvance(),settle:()=>ctx.recordSettlement(),
    start:()=>documentEvents.get("DOMContentLoaded")(),
    click(name) {
      assert.match(html,new RegExp(`id="${name}"`));
      if (!get(name).disabled) return get(name).events.get("click")();
    },
    submitFilter() {
      assert.match(html,/<form id="claims-filter"/);
      let stopped=false;
      const result=get("claims-filter").events.get("submit")({preventDefault(){stopped=true;}});
      assert.equal(stopped,true);
      return result;
    }};
}
test("advance and settlement refresh after a confirmed write and clear repeat-submit fields", async () => {
  for (const [call, path, input] of [["advance","advances","advance-amount"],["settle","settlements","settle-amount"]]) {
    const p = preview((_, method, payload)=>method==="POST" ? savedReceipt(payload) : 200);
    await p[call]();
    assert.deepEqual(p.calls.map(c=>[c.method,c.resource]), [["POST",path],["GET","claims"],["GET","advances"],["GET","settlements"]]);
    assert.equal(p.get(input).value,"");
    assert.match(p.get("notice").textContent,/Đã ghi/);
    await p[call]();
    assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
  }
});
test("ambiguous result retains the original command key and refuses a changed payload", async () => {
  let attempts=0;
  const p=preview((_,method,payload)=> {
    if (method==="GET") return 200;
    if (++attempts===1) throw new Error("timed out");
    return savedReceipt(payload);
  });
  await p.advance();
  assert.match(p.get("notice").textContent,/Chưa xác nhận/);
  p.get("advance-amount").value="2000";
  await p.advance();
  assert.equal(attempts,1);
  p.get("advance-amount").value="1000";
  await p.advance();
  assert.equal(attempts,2);
  assert.equal(p.calls[0].payload.key,p.calls[1].payload.key);
  assert.match(p.get("notice").textContent,/Đã ghi/);
});
test("an unavailable refresh does not present an already confirmed write as failed", async () => {
  const p=preview((_,method,payload)=>method==="POST" ? savedReceipt(payload) : 503);
  await p.settle();
  assert.match(p.get("notice").textContent,/Đã ghi quyết toán.*Tải bản mới nhất/);
  assert.equal(p.get("settle-amount").value,"");
  await p.settle();
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
});

const partyA="11111111-1111-4111-8111-111111111111";
const partyB="22222222-2222-4222-8222-222222222222";
const rowsFor = prefix => Array.from({length:123},(_,i)=>({
  claim_id:`${prefix}-${i+1}`,party_name:"Đối tác thử nghiệm",revision:1,amount_vnd:100,state:"draft"
}));
const token = (prefix, offset) => `${prefix}+/=opaque:${offset}`;
function pagedApi(responseHook) {
  return (resource,method,payload,params)=>{
    if (method==="POST") return savedReceipt(payload);
    if (resource!=="claims") return 200;
    assert.equal(params.get("limit"),"50");
    const party=params.get("party_id"), type=params.get("party_type");
    const prefix=party===partyA&&type==="owner" ? "A" : party===partyB&&type==="subcontract" ? "B" : "ALL";
    const cursor=params.get("after");
    const offset=cursor===null ? 0 : Number(cursor.split(":").at(-1));
    if (cursor!==null) assert.equal(cursor,token(prefix,offset),"cursor stays with its active filter and round-trips in URL");
    assert.ok([0,50,100].includes(offset));
    const hook=responseHook?.({offset,params,prefix});
    if (hook!==undefined) return hook;
    const set=rowsFor(prefix);
    return {status:200,data:{claims:set.slice(offset,offset+50),after:offset+50<set.length?token(prefix,offset+50):null}};
  };
}
const visible = p => p.get("claim-list").children.map(li=>li.textContent.split(" · ")[0]);
test("entry DOM boot, bounded paging and Back restore the expected records",async ()=>{
  const p=preview(pagedApi());
  await p.start();
  assert.equal(visible(p).length,50);
  assert.equal(visible(p)[0],"ALL-1");
  assert.equal(p.get("claim-prev").disabled,true);
  assert.equal(p.get("claim-next").disabled,false);
  await p.click("claim-next");
  assert.equal(visible(p).length,50);
  assert.equal(visible(p)[0],"ALL-51");
  assert.equal(p.get("claim-list").focused,true);
  await p.click("claim-next");
  assert.equal(visible(p).length,23);
  assert.equal(visible(p)[0],"ALL-101");
  assert.equal(p.get("claim-next").disabled,true);
  await p.click("claim-prev");
  assert.equal(visible(p)[0],"ALL-51");
  await p.click("claim-prev");
  assert.equal(visible(p)[0],"ALL-1");
  assert.equal(p.get("claim-prev").disabled,true);
  assert.equal(p.calls.filter(c=>c.resource==="advances").length,1,"page controls must not reload other lists");
  assert.equal(p.calls.filter(c=>c.resource==="claims").length,5);
});
test("active filter binds cursor, failed pages are atomic, new filter resets Back",async ()=>{
  let fail=true;
  const p=preview(pagedApi(({prefix,offset})=>{
    if (prefix==="A"&&offset===50&&fail) return 503;
  }));
  await p.start();
  p.get("claim-party-type").value="owner";
  const before=p.calls.length;
  await p.submitFilter();
  assert.equal(p.calls.length,before);
  assert.match(p.get("notice").textContent,/mã đối tác hợp lệ/);
  p.get("claim-party-id").value=partyA;
  await p.submitFilter();
  assert.equal(visible(p)[0],"A-1");
  assert.match(p.get("claim-page-info").textContent,/Chủ đầu tư/);
  p.get("claim-party-type").value="subcontract";
  p.get("claim-party-id").value=partyB;
  await p.click("claim-next");
  assert.equal(visible(p)[0],"A-1");
  assert.equal(p.get("claim-prev").disabled,true);
  assert.equal(p.get("claim-next").disabled,false);
  assert.equal(p.get("claim-list").attributes.has("aria-busy"),false);
  fail=false;
  await p.click("claim-next");
  assert.equal(visible(p)[0],"A-51");
  await p.submitFilter();
  assert.equal(visible(p)[0],"B-1");
  assert.equal(p.get("claim-prev").disabled,true);
  await p.click("claim-filter-clear");
  assert.equal(visible(p)[0],"ALL-1");
  assert.equal(p.get("claim-party-id").value,"");
});
test("known write followed by failed read preserves data but invalidates cursor before reload",async ()=>{
  let fail=false;
  const p=preview(pagedApi(({prefix,offset})=>{
    if (fail && prefix==="A"&&offset===0) return 503;
  }));
  await p.start();
  p.get("claim-party-type").value="owner"; p.get("claim-party-id").value=partyA;
  await p.submitFilter();
  await p.click("claim-next");
  assert.equal(visible(p)[0],"A-51");
  fail=true;
  await p.click("record-advance");
  assert.match(p.get("notice").textContent,/Đã ghi tạm ứng.*Tải bản mới nhất/);
  assert.equal(p.get("advance-amount").value,"");
  assert.equal(visible(p)[0],"A-51");
  assert.match(p.get("claim-page-info").textContent,/chưa cập nhật/);
  assert.equal(p.get("claim-next").disabled,true);
  assert.equal(p.get("claim-prev").disabled,true);
  fail=false;
  await p.click("reload");
  assert.equal(visible(p)[0],"A-1");
  assert.equal(p.get("claim-prev").disabled,true);
  assert.equal(p.get("claim-next").disabled,false);
  assert.equal(p.calls.filter(c=>c.method==="POST").length,1);
});
test("oversize and recycled cursor cannot replace the last valid page",async ()=>{
  let mode=0;
  const p=preview(pagedApi(({offset})=>{
    if (!offset) return;
    if (mode===1) return {status:200,data:{claims:rowsFor("INVALID").slice(0,51),after:null}};
    if (mode===2) return {status:200,data:{claims:[],after:token("ALL",50)}};
  }));
  await p.start();
  for (mode of [1,2]) {
    await p.click("claim-next");
    assert.equal(visible(p)[0],"ALL-1");
    assert.match(p.get("notice").textContent,/không hợp lệ/);
    assert.equal(p.get("claim-prev").disabled,true);
  }
});

test("a transient context load can be retried from the same entry view",async ()=>{
  let attempts=0;
  const p=preview((resource,method,payload,params)=>{
    if (resource==="materials") return ++attempts===1 ? 503 : 200;
    return pagedApi()(resource,method,payload,params);
  });
  await p.start();
  assert.equal(p.get("workspace").hidden,false);
  assert.equal(visible(p).length,0);
  assert.equal(p.get("claim-next").disabled,true);
  await p.click("reload");
  assert.equal(attempts,2);
  assert.equal(visible(p)[0],"ALL-1");
});


test("malformed or mismatched success for either command stays pending until a matching replay",async ()=>{
  for (const [button,field] of [["record-advance","advance-amount"],["record-settlement","settle-amount"]]) {
    let attempts=0;
    const p=preview((_,method,payload)=>{
      if (method==="GET") return 200;
      const valid=savedReceipt(payload);
      switch (++attempts) {
        case 1: return {status:201,unreadable:true};
        case 2: return {status:200,data:{}};
        case 3: return {status:201,data:{...valid.data,action:"other command"}};
        case 4: return {status:201,data:{...valid.data,[payload.action+"_id"]:""}};
        case 5: return {status:201,data:{...valid.data,amount_vnd:1001}};
        default: return valid;
      }
    });
    await p.start();
    for (let i=0;i<5;i++) {
      await p.click(button);
      assert.match(p.get("notice").textContent,/Chưa xác nhận/);
      assert.equal(p.get(field).value,"1000");
      assert.equal(p.get("check-write").hidden,false);
    }
    assert.equal(p.calls.filter(c=>c.method==="GET").length,4,"no refresh on unverified success");
    await p.click(button);
    assert.match(p.get("notice").textContent,/Đã ghi/);
    assert.equal(p.get("check-write").hidden,true);
    assert.equal(p.get(field).value,"");
    assert.deepEqual([...new Set(p.calls.filter(c=>c.method==="POST").map(c=>c.payload.key))],["key-1"]);
  }
});

test("timeout then rejected retries keeps original key; only a matching scoped receipt resolves it",async ()=>{
  for (const status of [401,403,409]) {
    const keys=[]; let previousPayload, lookupStatus=404;
    const p=preview((resource,method,payload)=>{
      if (method==="POST") {
        previousPayload=payload;
        if (keys.push(payload.key)===1) throw new Error("timed out");
        return {status,data:{message:"Lệnh chưa thể thực hiện."}};
      }
      if (resource.startsWith("claims/commands/")) {
        assert.equal(resource,"claims/commands/key-1");
        if (lookupStatus===200) return savedReceipt(previousPayload,200);
        if (lookupStatus===201) return {status:201,data:{action:"advance",advance_id:persistedId}};
        return {status:lookupStatus,data:{message:"Không thể xem biên nhận."}};
      }
      return 200;
    });
    await p.start();
    await p.click("record-advance");
    await p.click("record-advance");
    assert.deepEqual(keys,["key-1","key-1"]);
    assert.match(p.get("notice").textContent,/Chưa xác nhận/);
    assert.equal(p.get("advance-amount").value,"1000");
    assert.equal(p.get("workspace").hidden,status!==409);
    assert.equal(p.get("check-write").hidden,false);
    for (lookupStatus of [404,401,403,201]) {
      await p.click("check-write");
      assert.match(p.get("notice").textContent,/Chưa xác nhận/);
      assert.equal(p.get("check-write").hidden,false);
      assert.equal(p.get("advance-amount").value,"1000");
    }
    lookupStatus=200;
    await p.click("check-write");
    assert.equal(keys.length,2,"receipt recovery is read-only");
    assert.equal(p.get("advance-amount").value,"");
    assert.equal(p.get("workspace").hidden,false);
    assert.equal(p.get("check-write").hidden,true);
    assert.match(p.get("notice").textContent,/Đã ghi tạm ứng/);
  }
});

test("initial definitive field rejection allows a corrected new command",async ()=>{
  let attempts=0;
  const p=preview((_,method,payload)=>method==="GET" ? 200 :
    ++attempts===1 ? {status:400,data:{message:"Số tiền không hợp lệ."}} : savedReceipt(payload));
  await p.start();
  await p.click("record-advance");
  assert.match(p.get("notice").textContent,/Số tiền không hợp lệ/);
  assert.equal(p.get("check-write").hidden,true);
  p.get("advance-amount").value="2000";
  await p.click("record-advance");
  assert.deepEqual(p.calls.filter(c=>c.method==="POST").map(c=>c.payload.key),["key-1","key-2"]);
  assert.match(p.get("notice").textContent,/Đã ghi tạm ứng/);
});


test("after auth loss and receipt 404, explicit retry outside the workspace submits only the original command",async ()=>{
  for (const [button,retry,other,field,status] of [
    ["record-advance","retry-advance","retry-settlement","advance-amount",401],
    ["record-settlement","retry-settlement","retry-advance","settle-amount",403]
  ]) {
    let posts=0, receipts=0, authorized=true;
    const p=preview((resource,method,payload)=>{
      if (method==="POST") {
        if (++posts===1) throw new Error("original POST never arrived");
        if (!authorized) return {status,data:{message:"Chưa đủ quyền."}};
        return savedReceipt(payload);
      }
      if (resource.startsWith("claims/commands/")) {
        receipts++;
        assert.equal(resource,"claims/commands/key-1");
        return {status:authorized ? 404 : status,data:{message:"Chưa có biên nhận."}};
      }
      return 200;
    });
    await p.start();
    assert.equal(p.get(retry).hidden,true);
    await p.click(button);
    assert.equal(p.get(retry).hidden,false);
    assert.equal(p.get(other).hidden,true);
    authorized=false;
    await p.click(retry);
    assert.equal(p.get("workspace").hidden,true);
    assert.equal(p.get(retry).hidden,false);
    await p.click("check-write");
    assert.equal(p.get("workspace").hidden,true,"auth errors never reveal the workspace");
    authorized=true;
    await p.click("check-write");
    assert.equal(receipts,2);
    assert.equal(posts,2,"404 must not cause a new POST");
    assert.equal(p.get("workspace").hidden,true,"a missing receipt alone must not reveal old details");
    assert.equal(p.get(retry).hidden,false);
    p.get(field).value="1500";
    await p.click(retry);
    const sent=p.calls.filter(c=>c.method==="POST").map(c=>c.payload);
    assert.equal(p.generatedKeys(),1,"retry does not even allocate a replacement key");
    assert.equal(sent.length,3);
    assert.deepEqual(sent,[sent[0],sent[0],sent[0]]);
    assert.equal(sent[0].amount_vnd,1000,"retry reuses the original data regardless of form edits");
    assert.equal(p.get(field).value,"1500","an unsent later edit is not cleared");
    assert.equal(p.get(retry).hidden,true);
    assert.equal(p.get("workspace").hidden,false,"a confirmed write plus fresh authorized reads reveal the workspace");
    assert.match(p.get("notice").textContent,/Đã ghi/);
  }
});
