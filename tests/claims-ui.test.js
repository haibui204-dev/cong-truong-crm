"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../foundation/static/claims.js"), "utf8");
const id = "01234567-0123-4123-8123-012345678901";
const base = `/api/workspaces/${id}/projects/${id}/`;

function preview(handle) {
  function element() {
    return {children: [], value: "", textContent: "", hidden: false,
      append(node) { this.children.push(node); },
      replaceChildren() { this.children = []; }};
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
  const calls = [];
  const ctx = vm.createContext({URLSearchParams, AbortSignal,
    location:{search:"?project="+encodeURIComponent(base+"materials")},
    document:{getElementById:get,createElement:element,addEventListener() {}},
    crypto:{randomUUID:()=>`key-${++keys}`},
    async fetch(url, opt) {
      const resource = url.slice(base.length);
      const payload = opt.body ? JSON.parse(opt.body) : undefined;
      calls.push({resource,method:opt.method,payload});
      const status = await handle(resource, opt.method, payload);
      return {ok:status<400, status, json:async()=>({claims:[],advances:[],settlements:[]})};
    }});
  vm.runInContext(source, ctx);
  return {get,calls,advance:()=>ctx.recordAdvance(),settle:()=>ctx.recordSettlement()};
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
