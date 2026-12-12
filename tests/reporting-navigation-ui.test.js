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
  const quantities={items:[],totals:{source_count:0,by_boq_version_unit:[]},by_boq_version_unit:[],by_work_item:[]};
  const money={items:[],totals:{amount_vnd:0,recognized_vnd:0,verified_vnd:0,outstanding_vnd:0,unallocated_vnd:0,source_count:0,by_party:[]}};
  return [200,{account_id:account,date_from:call.query.from,date_to:call.query.to,
    sections:{quantities,acceptance:quantities,claims:money,payments:money}}];
}
function portfolio(call) {
  return [200,{account_id:account,as_of:"2027-02-01",counts:{alerts:0,delay:0,stock_exception:0,cost_variance:0},
    totals:{overdue_days:0,excess_by_unit:[],budget_vnd:0,recognized_cost_vnd:0,commitments_vnd:0,exposure_vnd:0,actual_vnd:0,variance_vnd:0,exposure_variance_vnd:0},alerts:[],projects:[]}];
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
test("Reports keeps two units and two parties apart in the totals line (no 7.000 combined total)",async()=>{
  const owner="11111111-1111-4111-8111-111111111111", sub="22222222-2222-4222-8222-222222222222";
  const qItem=(unit,qty,extra={})=>Object.assign({key:"k-"+unit,work_item_id:owner,boq_version:1,unit,quantity:qty,amount_vnd:null,source_count:1,party_type:null,party_id:null},extra);
  const p=ui("reports.js",{search:search(fixtures[0]),handle:c=>[200,{
    account_id:account,date_from:c.query.from,date_to:c.query.to,effective_at:"2026-12-31T17:00:00.000Z",export_version:"reports-v2",
    sections:{
      quantities:{items:[qItem("m3","4.000"),qItem("kg","3.000")],
        totals:{source_count:2,by_boq_version_unit:[{boq_version:1,unit:"m3",quantity:"4.000",source_count:1},{boq_version:1,unit:"kg",quantity:"3.000",source_count:1}]}},
      acceptance:{items:[qItem("m3","4.000",{party_type:"owner",party_id:owner,agreement_id:owner,contract_version:1,direction:"installed"}),
                        qItem("kg","3.000",{party_type:"subcontract",party_id:sub,agreement_id:sub,contract_version:1,direction:"installed"})],
        totals:{source_count:2,by_boq_version_unit:[{boq_version:1,unit:"m3",quantity:"4.000",source_count:1},{boq_version:1,unit:"kg",quantity:"3.000",source_count:1}]}},
      claims:{items:[{key:owner,amount_vnd:4000000,recognized_vnd:4000000,outstanding_vnd:4000000,party_type:"owner",party_id:owner,source_count:1}],
        totals:{recognized_vnd:4000000,amount_vnd:4000000,outstanding_vnd:4000000,source_count:1,by_party:[]}},
      payments:{items:[],totals:{verified_vnd:1000000,amount_vnd:1000000,unallocated_vnd:1000000,source_count:1,by_party:[]}}
    }}]});
  await wait();
  const totals=p.get("reports-totals").textContent;
  assert.match(totals,/4[.,]000 m3/); assert.match(totals,/3[.,]000 kg/);
  assert.doesNotMatch(totals,/7[.,]000|11[.,]000/);
  assert.match(totals,/đã ghi nhận 4\.000\.000 VND/);
  assert.match(totals,/đã xác minh chi 1\.000\.000 VND/);
  const acceptanceText=p.get("reports-acceptance").children.map(n=>n.textContent).join(" | ");
  assert.match(acceptanceText,/owner/); assert.match(acceptanceText,/subcontract/);
  assert.match(acceptanceText,/v1/);
});
test("Portfolio uses selected workspace (not one project or unsupported API query) and binds account on the first read",async()=>{
  for(const chosen of fixtures){
    const p=ui("portfolio.js",{search:search(chosen),handle:portfolio});
    await wait();
    assert.deepEqual(p.calls,[{pathname:workspace(chosen)+"portfolio",query:{},account,method:"GET"}]);
    assert.equal(p.get("workspace").hidden,false);
  }
});

test("Portfolio distinguishes current plan and approved budget from dated figures",async()=>{
  const project_id=fixtures[0].id;
  const [,data]=portfolio();
  const cost={budget_vnd:100000000,recognized_cost_vnd:30000000,commitments_vnd:25000000,variance_vnd:70000000};
  data.counts={alerts:2,delay:1,stock_exception:0,cost_variance:1};
  Object.assign(data.totals,cost,{overdue_days:4,actual_vnd:30000000,exposure_vnd:55000000,exposure_variance_vnd:45000000});
  data.alerts=[
    {kind:"delay",project_id,schedule_item_id:project_id,value_days:4,reasons:["no_diary_activity"],
      sources:[{kind:"schedule_item",id:project_id,days:4,planned_finish_on:"2027-01-28"}]},
    {kind:"cost_variance",project_id,work_item_code:"MONG",...cost,sources:[]}
  ];
  const p=ui("portfolio.js",{search:search(fixtures[0]),handle:()=>[200,data]});
  await wait();
  const totals=p.get("portfolio-totals").textContent;
  const [delay,variance]=p.get("portfolio-alerts").children;
  assert.match(totals,/tính đến 2027-02-01 · trễ 4 ngày so với kế hoạch hiện hành/);
  assert.match(totals,/ngân sách được duyệt mới nhất .*không phải bản chốt cuối kỳ/);
  assert.match(delay.children[1].textContent,/trễ 4 ngày .*kế hoạch hiện hành: 2027-01-28/);
  for(const text of [totals,variance.children[1].textContent]){
    assert.match(text,/ngân sách hiện hành 100\.000\.000 VND · đã ghi nhận 30\.000\.000 VND · cam kết 25\.000\.000 VND · chênh lệch 70\.000\.000 VND/);
  }
});
