"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const root=path.join(__dirname,"../foundation/static");
const source=fs.readFileSync(path.join(root,"tasks.js"),"utf8");
const html=fs.readFileSync(path.join(root,"tasks.html"),"utf8");
const account="10000000-0000-4000-8000-000000000001";
const base="/api/workspaces/"+account+"/projects/"+account+"/tasks";
const tick=()=>new Promise(resolve=>setImmediate(resolve));

function preview(handle) {
  const ids={}, calls=[];
  function element(id) {
    return {id,children:[],value:"",textContent:"",elements:{},
      append(...children){this.children.push(...children);},
      add(child){this.append(child);},
      replaceChildren(...children){this.children=children;this.textContent="";this.value="";},
      setAttribute(name,value){this[name]=value;},
      reset(){this.draft="";},
      querySelectorAll(){return Object.values(ids);}
    };
  }
  for (const [,id] of html.matchAll(/id="([^"]+)"/g)) ids[id]=element(id);
  for (const id of ["workspace","detail","assign","older","more"]) ids[id].hidden=true;
  ids.assign.elements.assignee=element();
  ids.update.elements.status=element();
  vm.runInNewContext(source,{URLSearchParams,AbortSignal,crypto:{randomUUID:()=>"one-key"},
    location:{search:"?project="+encodeURIComponent(base.replace(/tasks$/,"materials"))+"&account="+account},
    document:{getElementById:id=>ids[id],createElement:element},
    Option:function(text,value){this.text=text;this.value=value;},
    fetch:async(url,options)=>{
      const call={url,method:options.method||"GET",headers:options.headers,body:options.body};
      calls.push(call);
      const [status,data]=await handle(call);
      return {status,ok:status===200,json:async()=>{
        if (data===undefined) throw new SyntaxError("not JSON");
        return data;
      }};
    }});
  return {ids,calls,shown:()=>ids.list.children.map(li=>li.children[0].textContent)};
}
const row={id:"a",title:"A",status:"todo",version:1};
const personal={role:"manager",project_name:"P",view:"mine",account_id:account,items:[row],after:"only"};
const all={role:"manager",project_name:"P",items:[{...row,id:"b",title:"B"}],after:"all"};
function fixture(route) {
  return preview(call=>{
    const custom=route(call);
    if (custom!==undefined) return custom;
    switch (call.url) {
    case "/api/session":return [200,{id:account}];
    case base:return [200,all];
    case base+"/members":return [200,{items:[{id:account,name:"M"}],after:null}];
    case base+"?view=mine":return [200,personal];
    case base+"/b":case base+"/a":return [200,{...row,id:call.url.slice(-1),role:"manager",
      can_update:true,history:[],after:"older",assignee:"M",due:"2026-12-02",scope:"A",acceptance:"Ok"}];
    default:throw new Error("Unexpected request "+call.url);
    }
  });
}

test("personal pages use a fresh cursor, preserve active edits and ignore duplicate clicks",async()=>{
  let release;
  const p=fixture(call=>{
    if (call.url===base+"?view=mine&after=only") return new Promise(resolve=>{release=resolve;});
    if (call.url===base+"/b?after=older") return [200,{history:[],after:null}];
  });
  const {ids,calls}=p;
  await tick();
  assert.match(html,/id="mine"[^>]*aria-pressed="false"/);
  await ids.list.children[0].children[0].onclick();
  ids.assign.draft="new"; ids.update.elements.status.value="blocked";
  await ids.mine.onclick();
  assert.equal(ids.mine["aria-pressed"],"true");
  assert.deepEqual(p.shown(),["A · Chưa bắt đầu"]);
  const request=ids.more.onclick();
  assert.ok(ids.mine.disabled);
  await ids.mine.onclick(); await ids.more.onclick();
  release([200,{...personal,items:[{...row,id:"c",title:"C",status:"doing"}],after:null}]);
  await request;
  assert.deepEqual(p.shown(),["A · Chưa bắt đầu","C · Đang làm"]);
  assert.equal(ids.more.hidden,true);
  await ids.older.onclick();
  await ids.mine.onclick();
  assert.equal(ids.mine["aria-pressed"],"false");
  assert.equal(ids.assign.draft,"new");
  assert.equal(ids.update.elements.status.value,"blocked");
  assert.deepEqual(calls.map(c=>c.url),["/api/session",base,base+"/members",base+"/b",
    base+"?view=mine",base+"?view=mine&after=only",base+"/b?after=older",base]);
  assert.ok(calls.slice(1).every(c=>c.headers["X-CRM-Account"]===account && c.method==="GET"));
});

test("failed switch retains previous label, rows and cursor; no silent fallback to a different view",async()=>{
  const p=fixture(({url})=>{
    if (url===base+"?view=mine") return [503,{message:"Retry"}];
    if (url===base+"?after=all") return [200,{...all,items:[],after:null}];
  });
  await tick();
  const old=p.shown(), label=p.ids.filter.textContent;
  await p.ids.mine.onclick();
  assert.deepEqual(p.shown(),old);
  assert.equal(p.ids.filter.textContent,label);
  assert.equal(p.ids.notice.textContent,"Retry");
  await p.ids.more.onclick();
  assert.equal(p.calls.at(-1).url,base+"?after=all");
  for (const response of [[401],[403],[404],[200,all],[200,{...personal,account_id:"other"}]]) {
    const v=fixture(({url})=>url===base+"?view=mine" ? response : undefined);
    await tick();
    await v.ids.list.children[0].children[0].onclick();
    await v.ids.mine.onclick();
    assert.ok(v.ids.workspace.hidden && v.ids.detail.hidden && v.ids.assign.hidden);
    assert.deepEqual(v.shown(),[]);
    assert.equal(v.ids.assign.elements.assignee.children.length,0);
    assert.equal(v.ids.title.textContent,"");
  }
});

test("personal page observing manager demotion drops manager-only controls and stale detail",async()=>{
  const p=fixture(({url})=>url===base+"?view=mine&after=only" ?
    [200,{...personal,role:"member",items:[],after:null}] : undefined);
  await tick();
  await p.ids.list.children[0].children[0].onclick();
  p.ids.assign.draft="draft";
  await p.ids.mine.onclick();
  await p.ids.more.onclick();
  assert.ok(!p.ids.workspace.hidden && p.ids.assign.hidden && p.ids.detail.hidden && p.ids.update.hidden);
  assert.equal(p.ids.assign.draft,"");
  assert.equal(p.ids.assign.elements.assignee.children.length,0);
});

test("personal save recovery keeps one key, blocks switching and refreshes the personal list",async()=>{
  const posts=[]; let refresh=0;
  const p=fixture(({url,method,body})=>{
    if (method==="POST") {
      posts.push(body);
      return posts.length===1 ? [503,{}] : [200,{id:"a",version:2,status:"done"}];
    }
    if (url===base+"?view=mine" && posts.length) {
      return ++refresh===1 ? [503,{}] : [200,{...personal,items:[],after:null}];
    }
    if (url===base+"/a" && posts.length)
      return [200,{...row,status:"done",version:2,role:"manager",can_update:true,history:[],after:null}];
  });
  const {ids}=p;
  await tick(); await ids.mine.onclick(); await ids.list.children[0].children[0].onclick();
  ids.update.elements.status.value="done";
  ids.update.onsubmit({preventDefault(){}});
  await tick();
  assert.ok(ids.mine.disabled && !ids.retry.disabled);
  await ids.retry.onclick();
  assert.ok(ids.mine.disabled && !ids.refresh.disabled);
  await ids.refresh.onclick();
  assert.equal(posts.length,2);
  assert.equal(posts[0],posts[1]);
  assert.deepEqual(JSON.parse(posts[0]),{key:"one-key",task:"a",version:1,status:"done"});
  assert.ok(!ids.mine.disabled && !ids.empty.hidden);
  assert.equal(ids.mine["aria-pressed"],"true");
  assert.deepEqual(p.shown(),[]);
  assert.match(ids.summary.textContent,/Hoàn tất/);
});
