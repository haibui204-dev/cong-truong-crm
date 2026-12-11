"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../foundation/static/claims.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "../foundation/static/claims.html"), "utf8");
const id = "01234567-0123-4123-8123-012345678901";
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
        ? {claims:[],after:null,advances:[],settlements:[]} : outcome.data};
    }});
  vm.runInContext(source, ctx);
  return {get,calls,advance:()=>ctx.recordAdvance(),settle:()=>ctx.recordSettlement(),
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
    const p = preview((_, method)=>method==="POST" ? 201 : 200);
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
  const p=preview((_,method)=> {
    if (method==="GET") return 200;
    if (++attempts===1) throw new Error("timed out");
    return 200;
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
  const p=preview((_,method)=>method==="POST" ? 201 : 503);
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
    if (method==="POST") return 201;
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
