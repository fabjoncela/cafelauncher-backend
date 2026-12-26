import fs from "node:fs";
import assert from "node:assert/strict";
import vm from "node:vm";
const source=fs.readFileSync(new URL("../web/app.js",import.meta.url),"utf8");
const evidenceStart=source.indexOf("// Setup-card connection evidence only.");
const evidenceEnd=source.indexOf("function updateReadinessFromProfileApply",evidenceStart);
const checkStart=source.indexOf("// Browser protocol launch cannot prove");
const checkEnd=source.indexOf("function setActionsDisabled",checkStart);
const card={dataset:{state:"unknown"}}, status={dataset:{state:"unknown"},textContent:""};
const help={open:true,contains:()=>false}, overall={dataset:{state:"unknown"}}, readinessRunner={dataset:{state:"unknown"}};
let pending=null, entries=[], response, reject=false, calls=[], frame=null, timer=null, time=1000, location={};
const storage=new Map();
const browser={platform:"Win32"};
const sandbox=vm.createContext({
  document:{activeElement:null,querySelector:s=>({"#runner-setup-card":card,"#runner-status":status,"#runner-setup-help":help,"#readiness-overall":overall,"#readiness-runner":readinessRunner}[s])},
  navigator:browser,performance:{now:()=>time},activeRequest:false,getPendingRequest:()=>pending,loadRecentActions:()=>entries,
  setReadiness(id,text,kind="unknown"){readinessRunner.textContent=text;readinessRunner.dataset.state=kind;},setReadinessOverall(text,kind="unknown"){overall.textContent=text;overall.dataset.state=kind;},AbortController,setTimeout,clearTimeout,encodeURIComponent,
  fetch:async(...args)=>{calls.push(args);if(reject)throw new Error("network");return response;},
  localStorage:{getItem:k=>storage.get(k)??null,setItem:(k,v)=>storage.set(k,v)},
  sessionStorage:{getItem:()=>null,setItem(){}},
  window:{location,requestAnimationFrame:f=>{frame=f;},setTimeout:f=>{timer=f;}},
});
vm.runInContext(source.slice(evidenceStart,evidenceEnd)+source.slice(checkStart,checkEnd),sandbox);
const run=sandbox.checkRecentRunnerOnPageOpen;
const clear=sandbox.clearRunnerSetupEvidence;
const stamp="Sat, 26 Dec 2026 16:00:00 GMT";
const entry={requestId:"a".repeat(43),action:"do-all",profile:"BrileMode",state:"COMPLETED"};
const state={...entry,runnerVersion:"0.7.15",runnerUpdateRequired:false,events:[{state:"COMPLETED",createdUtc:"2026-12-26T15:59:58Z"}]};
function reply(body=state, date=stamp, ok=true){return {ok,json:async()=>body,headers:{get:()=>date}};}
sandbox.scheduleInitialRunnerCheck();
assert.ok(frame);
assert.equal(timer,null);assert.equal(calls.length,0);
frame();assert.ok(timer);assert.equal(calls.length,0);
timer();assert.match(status.textContent,/not confirmed/);assert.equal(calls.length,0);
assert.equal(location.href,"cafelauncher://v1/warmup");
assert.equal(card.dataset.state,"unknown");assert.equal(sandbox.requestRunnerWarmupOnPageOpen(),false);
entries=[entry];response=reply();
await run();assert.equal(card.dataset.state,"ready");
assert.equal(readinessRunner.dataset.state,"ready");
assert.equal(overall.textContent,"Runner connected");
sandbox.updateRunnerSetupFromResponse({...state,runnerUpdateRequired:true},entry.requestId,stamp);
assert.equal(readinessRunner.dataset.state,"warning");
assert.equal(readinessRunner.textContent,"Update required");
assert.equal(overall.textContent,"Not checked");
sandbox.updateRunnerSetupFromResponse(state,entry.requestId,stamp);
assert.equal(calls.at(-1)[0],"/v1/actions/"+entry.requestId);
let opts=calls.at(-1)[1];
assert.equal(opts.method,"GET");assert.equal(opts.credentials,"same-origin");assert.equal(opts.cache,"no-store");assert.equal(opts.redirect,"error");
sandbox.expireRunnerSetupEvidence(time+118000);
assert.equal(card.dataset.state,"unknown");
for(const body of [{...state,profile:"OliMode"},{...state,state:"FAILED"},{...state,action:"apply-profile"},{...state,requestId:"b".repeat(43)},{...state,events:[]},{...state,events:[{state:"COMPLETED",createdUtc:"2026-12-26T15:50:00Z"}]}]){
  response=reply(body);await run();assert.equal(card.dataset.state,"unknown");
}
response=reply(state,"");await run();assert.equal(card.dataset.state,"unknown");
response=reply(state,stamp,false);await run();assert.equal(card.dataset.state,"unknown");
reject=true;await run();assert.equal(card.dataset.state,"unknown");reject=false;
browser.platform="MacIntel";
const count=calls.length;await run();assert.equal(calls.length,count);assert.match(status.textContent,/Windows is required/);
assert.equal(sandbox.requestRunnerWarmupOnPageOpen(),false);browser.platform="Win32";
pending=entry.requestId;await run();assert.equal(calls.length,count);pending=null;
let resolveBody;response={ok:true,json:()=>new Promise(resolve=>resolveBody=resolve),headers:{get:()=>stamp}};
const old=run();await new Promise(resolve=>setImmediate(resolve));assert.equal(card.dataset.state,"checking");
clear("Action evidence has changed.");resolveBody(state);await old;
assert.equal(card.dataset.state,"unknown");assert.equal(status.textContent,"Action evidence has changed.");
assert.match(source,/Dashboard ready\. Select an action/);
assert.doesNotMatch(source,/Ready on this PC\. Select an action/);
assert.doesNotMatch(source.slice(checkStart,checkEnd),/method:\s*"POST"|startAction\(|newRequestId\(/);
console.log("PASS: post-paint background recent proof, no new action, same-session fresh evidence, stale/mismatch/network/unsupported/pending refusal, and old response cannot overwrite new state.");
