import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
const source = fs.readFileSync(new URL("../web/app.js", import.meta.url), "utf8");
const start = source.indexOf("const recentStepNames =");
const end = source.indexOf("function renderRecentActions()", start);
assert.ok(start >= 0 && end > start);
const calls = [];
let response, requestReject;
const context = vm.createContext({
  terminalStates: new Set(["COMPLETED", "PARTIAL", "SKIPPED", "FAILED", "CANCELED", "EXPIRED", "INTERRUPTED"]),
  actionLabels: {"do-all":"Do All", "detect-pc":"Check PC"},
  fetch: async (...args) => {calls.push(args); if (requestReject) throw new Error("private error"); return response;},
  AbortController, setTimeout, clearTimeout, encodeURIComponent,
});
vm.runInContext(source.slice(start,end),context);
const entry = {requestId:"a".repeat(43), action:"do-all", profile:"BrileMode", state:"FAILED"};
const secret = "C:\\Users\\Private\\ token PASSWORD 12345678901234567 https://secret.test";
const state = {...entry, events:[
  {state:"RUNNING", eventId:secret, createdUtc:secret,step:{name:"Check Steam session",status:"SUCCESS",detail:"An active signed-in Steam account was found."}},
  {state:"FAILED",step:{name:"FACEIT verification",status:"FAILED",detail:secret}, result:{data:{credential:secret}}},
  {state:"FAILED",step:{name:secret,status:"FAILED",detail:secret}},
  {state:secret,step:{name:secret,status:"FAILED",detail:secret}},
  {state:"FAILED",step:{name:"Do All",status:secret,detail:secret}},
],result:{summary:secret,steps:[{name:"Runner update",status:"FAILED",detail:secret}],data:{commands:secret}}};
const projection=context.recentDetailProjection(entry,state);
assert.match(projection,/Outcome: FAILED/);
assert.match(projection,/Check Steam session \| SUCCESS \| An active signed-in Steam account was found\./);
assert.match(projection,/FACEIT verification \| FAILED/);
assert.match(projection,/Other runner step \| FAILED/);
assert.match(projection,/Runner update/);
for(const fragment of [secret,"Private","PASSWORD","secret.test",entry.requestId, entry.profile,"credential","commands"])
  assert.ok(!projection.includes(fragment),fragment);
for(const mutation of [{requestId:"b".repeat(43)},{action:"detect-pc"},{profile:"OliMode"},{state:"COMPLETED"},{state:"RUNNING"},{events:Array(65).fill({})},{result:{steps:Array(33).fill({})}},{events:"bad"},{result:{steps:"bad"}}])
  assert.equal(context.recentDetailProjection(entry,{...state,...mutation}),null);
const noprof={...entry,action:"detect-pc",profile:"",state:"INTERRUPTED"};
assert.match(context.recentDetailProjection(noprof,{...noprof,profile:null,events:[],result:null}),/outcome is uncertain/i);
const signal=new AbortController().signal;
response={status:200,ok:true,json:async()=>state};
assert.equal(await context.readRecentDetail(entry,signal),projection);
assert.equal(calls[0][0],"/v1/actions/"+entry.requestId);
assert.deepEqual(JSON.parse(JSON.stringify(calls[0][1])),{method:"GET",credentials:"same-origin",cache:"no-store",redirect:"error",signal:{}});
for(const status of [401,403,404,410]) {
  response={status,ok:false,json:async()=>{throw new Error("must not read error body");}};
  assert.equal(await context.readRecentDetail(entry,signal),null);
}
response={status:500,ok:false};
await assert.rejects(context.readRecentDetail(entry,signal),/unavailable/);
requestReject=true;
await assert.rejects(context.readRecentDetail(entry,signal));
const count=calls.length;
for(const requestId of ["x",entry.requestId+"\n","../"+entry.requestId])assert.equal(await context.readRecentDetail({...entry,requestId},signal),null);
assert.equal(calls.length,count);
assert.match(source,/appendRecentDetails\(item, entry\);/);
assert.match(source,/querySelectorAll\("#recent-list \.recent-retry"\)/);
assert.match(source,/retry.disabled = activeRequest/);
assert.match(source,/if \(request !== controller \|\| !details.open \|\| !details.isConnected\) return/);
assert.match(source,/\}, 60000\);/);
assert.match(source,/setTimeout\(\(\) => controller.abort\(\), 10000\)/);
assert.doesNotMatch(source.slice(start,end),/sessionStorage|localStorage|startAction\(|cafelauncher:\/\/|\.result\.data/);
console.log("Recent action same-session safe detail projection fixture passed.");
let detached = false;
class Element {
  constructor(tag) {this.tag=tag; this.children=[]; this.handlers={}; this.textContent=""; this.hidden=false; this.open=false;}
  setAttribute(){}
  addEventListener(name,handler){this.handlers[name]=handler;}
  append(...children){this.children.push(...children);}
  get isConnected(){return !detached;}
}
context.document={createElement:(tag)=>new Element(tag)};
const item=new Element("li");
context.appendRecentDetails(item, entry);
const details=item.children[0], [summary,output,download]=details.children;
assert.equal(summary.textContent,"View steps and result");
assert.equal(download.hidden,true);
requestReject=false;
response={status:200,ok:true,json:async()=>state};
details.open=true;
await details.handlers.toggle();
assert.equal(output.textContent,projection);
assert.equal(download.hidden,false);
details.open=false;
await details.handlers.toggle();
assert.equal(output.textContent,"");
assert.equal(download.hidden,true);
let resolveBody;
response={status:200,ok:true,json:()=>new Promise(resolve=>{resolveBody=resolve;})};
details.open=true;
const underway=details.handlers.toggle();
await new Promise(resolve=>setImmediate(resolve));
details.open=false;
await details.handlers.toggle();
resolveBody(state);
await underway;
assert.equal(output.textContent,"");
assert.equal(download.hidden,true);
response={status:404,ok:false};
details.open=true;
await details.handlers.toggle();
assert.match(output.textContent,/expired or unavailable/);
assert.equal(download.hidden,true);
details.open=false;
await details.handlers.toggle();
response={status:200,ok:true,json:()=>new Promise(resolve=>{resolveBody=resolve;})};
details.open=true;
const removed=details.handlers.toggle();
await new Promise(resolve=>setImmediate(resolve));
vm.runInContext("for (const dispose of recentDetailDisposers) dispose(); recentDetailDisposers.clear();",context);
detached=true;
resolveBody(state);
await removed;
assert.equal(output.textContent,"");
assert.equal(download.hidden,true);
console.log("Recent details read-on-expand, close and clear race fixtures passed.");
