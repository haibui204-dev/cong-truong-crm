"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const templates=require("../pilot/planning.js");
test("planning and review use enumerated choices, never copy raw fields",()=>{
 const envelope={names:"Nguyen DEMO",id:"CASE-017",amount:709000,attachment:"demo-sensitive.pdf",notes:"Kế hoạch riêng"};
 const outputs=[templates.planningPrompt({...envelope,category:"handover"}),templates.reviewPrompt({...envelope,category:"travel"})];
 assert.match(outputs[0],/Bàn giao/);
 assert.match(outputs[1],/Đi công tác/);
 for(const output of outputs)for(const value of Object.values(envelope))assert.ok(!output.includes(String(value)));
 for(const fn of Object.values(templates))for(const category of ["constructor","__proto__","CASE-017",3,{},null])assert.equal(fn({category}),null);
});
