"use strict";
const test=require("node:test"),assert=require("node:assert/strict"),vm=require("node:vm"),fs=require("node:fs"),path=require("node:path");
const read=name=>fs.readFileSync(path.join(__dirname,"../foundation/static",name),"utf8");
const project="/api/workspaces/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa/projects/bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb/materials";
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function setup(view) {
  const nodes=new Map(),calls=[],events=new Map();
  const element=()=>({value:"",hidden:false,textContent:"",children:[],events:new Map(),append(...n){this.children.push(...n);},replaceChildren(...n){this.children=n;},addEventListener(k,f){this.events.set(k,f);}});
  const get=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
  let failure=0,hold=null,transform=result=>result;
  function payload(q) {
    const payment_view=q.verified_through?"restatement":"original";
    const metadata={payment_view,verified_through:q.verified_through||q.to,verification_cutoff:new Date(Date.parse((q.verified_through||q.to)+"T00:00:00+07:00")+86400000).toISOString()};
    const evidence=payment_view==="restatement"?[{key:"evidence-id",kind:"payment_evidence",reference:"BANK-1",paid_on:"2026-12-31",business_date:"2026-12-31",amount_vnd:100,verified_at:"2027-01-01T17:30:00.000Z",direction:"outflow"}]:[];
    if(view==="cashflow") return {...metadata,period:{from:q.from,to:q.to},counterparties:[],expected_rows:[],recorded_rows:evidence,totals:{disbursements_vnd:evidence.length*100}};
    const empty={items:[],totals:{amount_vnd:0,by_boq_version_unit:[]}};
    return {...metadata,date_from:q.from,date_to:q.to,sections:{quantities:empty,acceptance:empty,claims:empty,payments:{items:evidence,totals:{verified_vnd:evidence.length*100}}}};
  }
  const ctx=vm.createContext({Intl,Date,URLSearchParams,AbortSignal,location:{search:"?"+new URLSearchParams({project,account:"test-account"})},document:{getElementById:get,createElement:element,addEventListener(k,f){events.set(k,f);}},fetch:async(url,options)=>{
    const u=new URL(url,"http://localhost"),q=Object.fromEntries(u.searchParams);calls.push({url:u,account:options.headers["X-CRM-Account"]});
    if(u.pathname.endsWith("materials"))return {ok:true,json:async()=>({project_name:"Dự án",account_name:"Kế toán"})};
    if(hold)await hold;
    return {ok:!failure,status:failure||200,json:async()=>failure?{message:"Không được phép"}:transform(payload(q))};
  }});
  vm.runInContext(read(view+".js"),ctx);events.get("DOMContentLoaded")?.();
  return {get,calls,ctx,setTransform:f=>transform=f,setFailure:n=>failure=n,setHold:p=>hold=p,async load(verified=""){get("from").value="2026-12-01";get("to").value="2026-12-31";get("verified-through").value=verified;await ctx.loadPeriod();}};
}
for(const view of ["reports","cashflow"]) {
  test(view+": original default, optional verification restatement, Vietnam evidence time and strict date validation",async()=>{
    const p=setup(view);await tick();await p.load();
    assert.equal(p.calls.at(-1).url.searchParams.has("verified_through"),false);
    assert.equal(p.calls.at(-1).account,"test-account");
    assert.match(p.get("payment-view").textContent,/Bản gốc/);
    assert.equal(p.get("period-results").hidden,false);
    assert.match(p.get("payment-view").textContent,/trước 00:00:00 01\/01\/2027.*giờ Việt Nam/);
    await p.load("2027-01-02");
    assert.equal(p.calls.at(-1).url.searchParams.get("verified_through"),"2027-01-02");
    assert.match(p.get("payment-view").textContent,view==="cashflow"
      ? /Xác minh khoản chi · Bản điều chỉnh · đến hết 02\/01\/2027/
      : /điều chỉnh xác minh thanh toán/);
    const list=p.get(view==="reports"?"reports-payments":"cashflow-recorded");
    const text=list.children.map(n=>n.textContent+" "+n.children.map(c=>c.textContent).join(" ")).join(" ");
    assert.match(text,/31\/12\/2026/);assert.match(text,/00:30:00 02\/01\/2027.*giờ Việt Nam/);
    for(const date of ["2026-12-31","2026-12-30"]){const count=p.calls.length;await p.load(date);assert.equal(p.calls.length,count);assert.match(p.get("notice").textContent,/phải sau/);}
    await p.load();assert.match(p.get("payment-view").textContent,/Bản gốc/);
    p.setFailure(403);await p.load();assert.equal(p.get("workspace").hidden,true);assert.equal(p.get("notice").textContent,"Không được phép");
  });
  test(view+": visible original-mode help explains verification-only scope",()=>{
    const html=read(view+".html");assert.match(html,/id="verified-through" type="date"/);assert.match(html,/Để trống để xem bản gốc/);assert.match(html,/Khối lượng, nghĩa vụ, phân bổ và tạm ứng vẫn theo kỳ gốc/);
  });
}
test("Cash Flow limits the cutoff to outgoing payments and explains recorded advances beside the net",async()=>{
  const html=read("cashflow.html");
  assert.match(html,/Xác minh khoản chi đến ngày .*<input id="verified-through"/);
  const summary=html.split("<h2>Tổng hợp kỳ</h2>")[1].split("</section>")[0];
  assert.match(summary,/id="cashflow-totals".*aria-describedby="cashflow-scope"/);
  assert.match(summary,/id="cashflow-scope"[^>]*>Tiền thu chỉ gồm các khoản tạm ứng đã ghi nhận theo ngày nhận, không bao quát mọi khoản thu/);
  assert.match(summary,/Dòng tiền ròng ở đây không phải số dư ngân hàng đã đối soát/);

  const p=setup("cashflow");await tick();
  for(const [date,mode,amount] of [
    ["","Bản gốc · đến hết 31/12/2026",0],
    ["2027-01-02","Bản điều chỉnh · đến hết 02/01/2027",100],
    ["","Bản gốc · đến hết 31/12/2026",0],
  ]){
    await p.load(date);
    assert.equal(p.get("period-results").hidden,false);
    const query=p.calls.at(-1).url.searchParams;
    assert.equal(query.toString(),"from=2026-12-01&to=2026-12-31"+(date ? "&verified_through="+date : ""));
    assert.ok(p.get("payment-view").textContent.startsWith("Xác minh khoản chi · "+mode));
    assert.ok(p.get("cashflow-totals").textContent.includes("đã chi "+amount+" VND"));
  }
});
test("Reports CSV preserves confirmed filters and mode, hides on edits, invalid input, pending filter changes or failures",async()=>{
  const p=setup("reports");await tick();
  for(const verified of ["","2027-01-02"]){
    await p.load(verified);const csv=p.get("csv"),url=new URL(csv.href,"http://localhost");
    assert.equal(csv.hidden,false);assert.equal(url.searchParams.get("from"),"2026-12-01");assert.equal(url.searchParams.get("to"),"2026-12-31");assert.equal(url.searchParams.get("verified_through"),verified||null);assert.equal(url.searchParams.get("format"),"csv");assert.match(csv.textContent,verified?/điều chỉnh/:/bản gốc/);
    p.get("verified-through").events.get("input")();assert.equal(csv.hidden,true);
  }
  await p.load("2026-12-31");assert.equal(p.get("csv").hidden,true);
  let release; p.setHold(new Promise(resolve=>release=resolve));
  const pending=p.load("2027-01-02");p.get("to").value="2026-12-30";release();await pending;p.setHold(null);
  assert.equal(p.get("csv").hidden,true);
  await p.load();p.setFailure(403);await p.load();assert.equal(p.get("csv").hidden,true);
});

for(const view of ["reports","cashflow"]) {
  test(view+": edits and failed reload hide results, changed in-flight filters are discarded even after changing back",async()=>{
    const p=setup(view);await tick();await p.load();
    assert.equal(p.get("period-results").hidden,false);
    p.get("from").events.get("input")();assert.equal(p.get("period-results").hidden,true);
    await p.load();p.setFailure(500);await p.load();assert.equal(p.get("period-results").hidden,true);p.setFailure(0);
    await p.load();
    let release;p.setHold(new Promise(resolve=>release=resolve));
    const pending=p.load("2027-01-02");
    p.get("verified-through").value="2027-01-03";p.get("verified-through").events.get("input")();
    p.get("verified-through").value="2027-01-02";p.get("verified-through").events.get("input")();
    release();await pending;p.setHold(null);
    assert.equal(p.get("period-results").hidden,true);
    assert.doesNotMatch(p.get("payment-view").textContent,/Bản điều chỉnh/);
  });
  test(view+": legacy response has unknown cutoff and mismatched restatement metadata is rejected",async()=>{
    const p=setup(view);await tick();
    const legacy=result=>{const copy={...result};delete copy.payment_view;delete copy.verified_through;delete copy.verification_cutoff;return copy;};
    p.setTransform(legacy);await p.load();
    assert.equal(p.get("payment-view").textContent,view==="cashflow"
      ? "Chưa xác định mốc xác minh khoản chi" : "Chưa xác định mốc xác minh");
    assert.equal(p.get("period-results").hidden,false);
    if(view==="reports")assert.equal(p.get("csv").hidden,true);
    await p.load("2027-01-02");assert.equal(p.get("period-results").hidden,true);assert.match(p.get("notice").textContent,/không khớp/);
    for(const edit of [r=>({...r,payment_view:"original"}),r=>({...r,verified_through:"2027-01-03"}),r=>({...r,verification_cutoff:"2027-01-02T17:00:01.000Z"}),r=>view==="reports"?({...r,date_to:"2026-12-30"}):({...r,period:{...r.period,to:"2026-12-30"}})]){
      p.setTransform(edit);await p.load("2027-01-02");assert.equal(p.get("period-results").hidden,true);assert.match(p.get("notice").textContent,/không khớp/);
      if(view==="reports")assert.equal(p.get("csv").hidden,true);
    }
    p.setTransform(r=>r);await p.load("2027-01-02");assert.equal(p.get("period-results").hidden,false);
  });
}
