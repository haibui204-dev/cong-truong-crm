"use strict";
const test=require("node:test"),assert=require("node:assert/strict"),vm=require("node:vm"),fs=require("node:fs"),path=require("node:path");
const getFile=name=>fs.readFileSync(path.join(__dirname,"../foundation/static",name),"utf8");
const fixtures=[
  {workspace_id:"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",id:"11111111-1111-4111-8111-111111111111",role:"manager",name:"Dự án A"},
  {workspace_id:"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",id:"22222222-2222-4222-8222-222222222222",role:"member",name:"Dự án B"}
];
const scope=p=>"/api/workspaces/"+p.workspace_id+"/projects/"+p.id+"/";
const workspace=p=>"/api/workspaces/"+p.workspace_id+"/";
const account="cccccccc-cccc-4ccc-8ccc-cccccccccccc";
const wait=()=>new Promise(resolve=>setImmediate(resolve));
function ui(file,{search="",time="2027-01-31T17:00:00.000Z",handle}={}) {
  function element(_,text="") {
    return {value:"",textContent:text,hidden:false,children:[],events:new Map(),
      get options(){return this.children;},set selectedIndex(i){this.value=this.children[i]?.value||"";},
      querySelectorAll(){return [];},
      replaceChildren(...nodes){this.children=nodes;},
      append(...nodes){this.children.push(...nodes);},
      removeAttribute(name){delete this[name];}, reset(){},
      setAttribute(name,value){this[name]=value;},
      addEventListener(name,fn){this.events.set(name,fn);}
    };
  }
  const elements=new Map(),calls=[];
  const get=id=>{if(!elements.has(id))elements.set(id,element());return elements.get(id);};
  for (const id of ["workspace","project-content","open-portfolio","open-reports"]) get(id).hidden=true;
  get("project").append({value:""});
  class FixedDate extends Date { constructor(...args){super(...(args.length?args:[time]));} }
  const ctx=vm.createContext({
    Intl,Date:FixedDate,URLSearchParams,AbortSignal,location:{search},
    document:{querySelectorAll:()=>[],createElement:element,getElementById:get},
    Option:class Option{constructor(text,value){this.text=text;this.value=value;}},
    fetch:async(url,opts={})=>{
      const u=new URL(url,"http://127.0.0.1"); const call={pathname:u.pathname,query:Object.fromEntries(u.searchParams),account:opts.headers?.["X-CRM-Account"],method:opts.method??"GET"};
      calls.push(call);
      const [status,data]=(await handle?.(call))??[404,{message:"unknown fixture route"}];
      return {status,ok:status<400,json:async()=>data};
    }
  });
  vm.runInContext(getFile(file),ctx);
  return {ctx,get,calls};
}
function reports(call){
  const record={items:[],totals:{quantity:"0.000",amount_vnd:0}};
  return [200,{account_id:account,date_from:call.query.from,date_to:call.query.to,
    sections:{quantities:record,acceptance:record,claims:record,payments:record}}];
}
function portfolio(call) {
  return [200,{account_id:account,as_of:"2027-02-01",counts:{alerts:0,delay:0,stock_exception:0,cost_variance:0},
    totals:{overdue_days:0,excess_quantity:0,budget_vnd:0,actual_vnd:0,variance_vnd:0},alerts:[],projects:[]}];
}
const search=p=>"?"+new URLSearchParams({project:scope(p)+"materials",account});
test("dashboard bound links start disabled, follow both project/workspace switches and clear on deselection/logout",async()=>{
  assert.match(getFile("index.html"),/<a id="open-reports" hidden>/);
  assert.match(getFile("index.html"),/<a id="open-portfolio" hidden>/);
  const p=ui("app.js",{handle:c=>{
    if(c.pathname==="/api/session")return [200,{id:account,display_name:"Tài khoản thử"}];
    if(c.pathname==="/api/projects")return [200,{items:fixtures,after:null}];
    return [200,{items:[],after:null}];
  }});
  await wait();
  function links(selected) {
    for(const name of ["portfolio","reports"]){
      const node=p.get("open-"+name);
      const u=new URL(node.href,"http://127.0.0.1");
      assert.equal(node.hidden,false);assert.equal(u.pathname,"/"+name);
      assert.deepEqual(Object.fromEntries(u.searchParams),{project:scope(selected)+"materials",account});
    }
  }
  links(fixtures[0]);
  await p.ctx.setProject(scope(fixtures[1])+"materials");
  links(fixtures[1]);
  await p.ctx.setProject("");
  for(const name of ["portfolio","reports"]){
    assert.equal(p.get("open-"+name).href,undefined);
    assert.equal(p.get("open-"+name).hidden,true);
  }
  await p.ctx.setProject(scope(fixtures[0])+"materials");
  links(fixtures[0]);
  p.ctx.signout();
  for(const name of ["portfolio","reports"]) assert.equal(p.get("open-"+name).href,undefined);
});
test("missing or unrelated UI scope never issues Reports or Portfolio API reads",async()=>{
  for(const file of ["reports.js","portfolio.js"])for(const q of ["","?project=%2Fapi%2Fprojects&account="+account]){
    const p=ui(file,{search:q});
    await wait();
    assert.equal(p.calls.length,0);
    assert.match(p.get("notice").textContent,/Thiếu dự án/);
    assert.equal(p.get("workspace").hidden,true);
  }
});
test("Reports defaults use Vietnam civil month and day at UTC month/year/leap boundaries",async()=>{
  for(const [time,from,to] of [
    ["2027-01-31T16:59:59.999Z","2027-01-01","2027-01-31"],
    ["2027-01-31T17:00:00.000Z","2027-02-01","2027-02-01"],
    ["2027-12-31T17:00:00.000Z","2028-01-01","2028-01-01"],
    ["2028-02-28T17:00:00.000Z","2028-02-01","2028-02-29"]
  ]){
    const p=ui("reports.js",{search:search(fixtures[1]),time,handle:reports});
    await wait();
    assert.equal(p.get("from").value,from);
    assert.equal(p.get("to").value,to);
    assert.deepEqual(p.calls,[{pathname:scope(fixtures[1])+"reports",query:{from,to},account,method:"GET"}]);
    assert.equal(p.get("csv").href,scope(fixtures[1])+"reports?from="+from+"&to="+to+"&format=csv");
  }
});
test("Portfolio uses selected workspace (not one project or unsupported API query) and binds account on the first read",async()=>{
  for(const chosen of fixtures){
    const p=ui("portfolio.js",{search:search(chosen),handle:portfolio});
    await wait();
    assert.deepEqual(p.calls,[{pathname:workspace(chosen)+"portfolio",query:{},account,method:"GET"}]);
    assert.equal(p.get("workspace").hidden,false);
  }
});
