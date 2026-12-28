// Exercise the browser's connection functions with an inert DOM and network.
import fs from "node:fs";
import assert from "node:assert/strict";
import vm from "node:vm";
const source=fs.readFileSync(new URL("../web/app.js",import.meta.url),"utf8");
const a=source.indexOf("// Setup-card connection evidence only.");
const b=source.indexOf("function updateReadinessFromProfileApply",a);
const c=source.indexOf("// Browser protocol launch cannot prove");
const d=source.indexOf("function setActionsDisabled",c);
assert.ok(a>=0 && b>a && c>=0 && d>c);
const card={dataset:{state:"checking"}}, status={dataset:{state:"checking"},textContent:""};
const help={open:true,contains:()=>false}, button={disabled:false};
const overall={dataset:{state:"unknown"}}, runner={dataset:{state:"unknown"}};
let entries=[], response, recentResponse={ok:false,status:404}, fail=false, calls=[], frame, timer, pending=null;
const location={}, browser={platform:"Win32"};
const sandbox=vm.createContext({
  document:{activeElement:null,querySelector:s=>({"#runner-setup-card":card,"#runner-status":status,"#runner-setup-help":help,"#readiness-overall":overall,"#readiness-runner":runner,"#check-runner-connection":button}[s])},
  csrfToken:"fixture-csrf",runnerReadinessMode:"automatic",navigator:browser,performance:{now:()=>1000},activeRequest:false,
  getPendingRequest:()=>pending,loadRecentActions:()=>entries,
  setReadiness(_id,text,kind="unknown"){runner.textContent=text;runner.dataset.state=kind;},
  setReadinessOverall(text,kind="unknown"){overall.textContent=text;overall.dataset.state=kind;},
  AbortController,setTimeout,clearTimeout,encodeURIComponent,
  fetch:async(...args)=>{calls.push(args);if(fail)throw Error("offline");if(args[0]==="/v1/actions/readiness/recent")return recentResponse;return typeof response==="function"?response(args):response;},
  window:{location,requestAnimationFrame:f=>{frame=f;},setTimeout:f=>{timer=f;}},
});
vm.runInContext(source.slice(a,b)+source.slice(c,d),sandbox);
// Startup schedules the passive receipt only after the action session, but
// before unrelated schema/profile summary requests settle. Retain the actual
// post-paint scheduler and prove an existing pending action still wins.
const initStart=source.indexOf("async function initialize()");
const initEnd=source.indexOf("function newRequestId()",initStart);
const scheduleStart=source.indexOf("function scheduleInitialRunnerCheck()",c);
assert.ok(initStart>=0 && initEnd>initStart && scheduleStart>c);
assert.doesNotMatch(source,/initialize\(\)\.then\(scheduleInitialRunnerCheck\)/);
function deferred(){
  let resolve,reject;
  const promise=new Promise((yes,no)=>{resolve=yes;reject=no;});
  return {promise,resolve,reject};
}
const turn=()=>new Promise(resolve=>setImmediate(resolve));
for(const [pendingId,mode] of [[null,"explicit"],["p".repeat(43),"off"]]){
  const session=deferred(),schema=deferred(),summary=deferred();
  const requests=[],frames=[],timers=[],disabled=[];
  let passiveCalls=0,watched=null;
  const select={options:[],disabled:true,replaceChildren(){this.options=[];},append(option){this.options.push(option);}};
  const bootButton={textContent:"Refresh connection status"};
  const boot=vm.createContext({
    performance:{now:()=>0},csrfToken:"",runnerReadinessMode:"off",activeRequest:false,
    profileSelect:select,profileCfgFiles:new Map(),CANONICAL_PROFILE_NAMES:new Set(["FabMode"]),
    readJson:async value=>value,restoreSelectedProfile:()=>{},
    refreshSelectedProfileSummary:()=>summary.promise,setActionsDisabled:value=>disabled.push(value),
    setServiceStatus:()=>{},rememberDashboardError:()=>{throw Error("Unexpected startup failure");},
    getPendingRequest:()=>pendingId,watchRequest:async id=>{watched=id;return true;},
    checkRecentRunnerOnPageOpen:async()=>{passiveCalls++;},
    document:{createElement:()=>({dataset:{}}),querySelector:selector=>selector==="#check-runner-connection"?bootButton:null},
    fetch:(path,options)=>{requests.push([path,options]);return path==="/v1/actions/session"?session.promise:schema.promise;},
    window:{requestAnimationFrame:callback=>frames.push(callback),setTimeout:callback=>timers.push(callback)}
  });
  vm.runInContext(source.slice(initStart,initEnd)+source.slice(scheduleStart,d),boot);
  const initializing=boot.initialize();
  assert.deepEqual(requests.map(r=>r[0]),["/v1/actions/session"]);
  assert.equal(frames.length,0);
  session.resolve({csrfToken:"fixture-csrf",runnerReadinessMode:mode});
  await turn();
  assert.equal(bootButton.textContent,mode==="off"?"Refresh connection status":"Check connection");
  assert.deepEqual(requests.map(r=>r[0]),["/v1/actions/session","/v1/viewer-schema"]);
  assert.equal(frames.length,1);assert.equal(passiveCalls,0);assert.equal(timers.length,0);
  frames.shift()();assert.equal(passiveCalls,0);assert.equal(timers.length,1);
  timers.shift()();assert.equal(passiveCalls,pendingId?0:1);
  assert.equal(disabled.length,0); // profile schema is intentionally still pending
  schema.resolve({profiles:[{name:"FabMode",cfg:"fab.cfg"}]});await turn();
  assert.equal(disabled.length,0); // profile summary is intentionally still pending
  summary.resolve();await initializing;
  assert.equal(frames.length,0);assert.equal(timers.length,0);
  assert.equal(passiveCalls,pendingId?0:1);assert.equal(watched,pendingId);
  assert.equal(disabled.at(-1),false);
  assert.deepEqual(requests.map(r=>r[0]),["/v1/actions/session","/v1/viewer-schema"]);
}

const stamp="Sat, 26 Dec 2026 16:00:00 GMT";
const entry={requestId:"a".repeat(43),action:"do-all",profile:"BrileMode",state:"COMPLETED"};
const state={...entry,runnerVersion:"0.7.17",runnerUpdateRequired:false,events:[{state:"COMPLETED",createdUtc:"2026-12-26T15:59:58Z"}]};
const reply=(body=state,date=stamp,ok=true)=>({ok,json:async()=>body,headers:{get:()=>date}});

// Initial paint has no network or protocol work; unknown stays Unknown.
sandbox.scheduleInitialRunnerCheck();
assert.ok(frame);assert.equal(calls.length,0);assert.equal(timer,undefined);
frame();assert.equal(calls.length,0);timer();await new Promise(resolve=>setImmediate(resolve));
assert.equal(calls.length,1);assert.equal(calls[0][0],"/v1/actions/readiness/recent");assert.equal(calls[0][1].method,"GET");assert.equal(location.href,undefined);assert.equal(card.dataset.state,"unknown");
entries=[entry];response=reply();
await sandbox.checkRecentRunnerOnPageOpen();
assert.equal(card.dataset.state,"ready");assert.match(status.textContent,/0\.7\.17/);
assert.equal(calls.at(-1)[0],`/v1/actions/${entry.requestId}`);
assert.equal(calls.at(-1)[1].method,"GET");assert.equal(calls.at(-1)[1].cache,"no-store");
assert.equal(calls.at(-1)[1].redirect,"error");assert.equal(location.href,undefined);
sandbox.scheduleInitialRunnerCheck();frame();timer();await new Promise(resolve=>setImmediate(resolve));
assert.equal(location.href,undefined);

// A fresh page can passively retrieve an existing server receipt in the
// same session, without sessionStorage, challenge, token or protocol launch.
entries=[];sandbox.clearRunnerSetupEvidence();
const receipt={state:"RECENT",runnerVersion:"0.7.17",acknowledgedUtc:"2026-12-26T15:59:58Z",expiresInSeconds:110};
recentResponse=reply(receipt);
let receiptCalls=calls.length;
await sandbox.checkRecentRunnerOnPageOpen();
assert.equal(calls.length,receiptCalls+1);
assert.equal(calls.at(-1)[0],"/v1/actions/readiness/recent");
assert.match(status.textContent,/verified recently.*0\.7\.17/);
assert.equal(card.dataset.state,"ready");
assert.equal(location.href,undefined);
for(const invalid of [{...receipt,expiresInSeconds:0},{...receipt,expiresInSeconds:121},
  {...receipt,state:"CONNECTED"},{...receipt,runnerVersion:"0.7.17\n"},
  {...receipt,acknowledgedUtc:"2026-12-26T15:50:00Z"}]) {
  sandbox.clearRunnerSetupEvidence();recentResponse=reply(invalid);
  await sandbox.checkRecentRunnerOnPageOpen();
  assert.equal(card.dataset.state,"unknown");
  assert.equal(location.href,undefined);
}
recentResponse={ok:false,status:404};entries=[entry];
// An action starting while the passive GET is outstanding suppresses the
// receipt and any fallback; a delayed response does not gate normal actions.
let finishRecent;
recentResponse=new Promise(resolve=>{finishRecent=resolve;});
sandbox.clearRunnerSetupEvidence();
receiptCalls=calls.length;
const passive=sandbox.checkRecentRunnerOnPageOpen();
assert.equal(calls.length,receiptCalls+1);
sandbox.activeRequest=true;
finishRecent(reply(receipt));await passive;
assert.equal(calls.length,receiptCalls+1);
assert.notEqual(card.dataset.state,"ready");
assert.equal(location.href,undefined);
sandbox.activeRequest=false;recentResponse={ok:false,status:404};
// Weak, stale and unavailable evidence cannot mean installed or missing.
for(const body of [{...state,profile:"OliMode"},{...state,state:"FAILED"},{...state,events:[]},
  {...state,events:[{state:"COMPLETED",createdUtc:"2026-12-26T15:50:00Z"}]},
  {...state,runnerVersion:"0.7.17\n"}]) {
  sandbox.clearRunnerSetupEvidence();response=reply(body);await sandbox.checkRecentRunnerOnPageOpen();
  assert.equal(card.dataset.state,"unknown");assert.equal(location.href,undefined);
}
response=reply(state,"",false);await sandbox.checkRecentRunnerOnPageOpen();assert.equal(card.dataset.state,"unknown");
fail=true;await sandbox.checkRecentRunnerOnPageOpen();assert.equal(card.dataset.state,"unknown");fail=false;
browser.platform="MacIntel";const before=calls.length;await sandbox.checkRecentRunnerOnPageOpen();
assert.equal(calls.length,before);assert.match(status.textContent,/Windows is required/);browser.platform="Win32";
pending=entry.requestId;await sandbox.checkRecentRunnerOnPageOpen();assert.equal(calls.length,before);pending=null;

// The separate one-use check-only URI is opened only by a deliberate click.
const challenge={checkId:"c".repeat(43),ackCapability:"d".repeat(43),expiresInSeconds:20};
response=args=>args[0].endsWith("/challenge")?reply(challenge):reply({checkId:challenge.checkId,state:"CONNECTED",runnerVersion:"0.7.17",acknowledgedUtc:"2026-12-26T15:59:58Z"});
await sandbox.checkRunnerConnection(false);assert.equal(location.href,undefined);
await sandbox.checkRunnerConnection(true);
assert.equal(location.href,"cafelauncher-check://v1/check/"+challenge.ackCapability);
assert.equal(calls.at(-2)[0],"/v1/actions/readiness/challenge");
assert.equal(calls.at(-1)[0],"/v1/actions/readiness/status");
assert.equal(calls.at(-1)[1].headers["X-Cafe-Readiness-Id"],challenge.checkId);
assert.equal(card.dataset.state,"ready");assert.equal(runner.dataset.state,"ready");assert.equal(button.disabled,false);
location.href=undefined;sandbox.scheduleInitialRunnerCheck();frame();timer();await new Promise(resolve=>setImmediate(resolve));
assert.equal(location.href,undefined);

// Explicit staging uses its own route; malformed responses and off mode fail closed.
sandbox.runnerReadinessMode="explicit";
response=args=>args[0].endsWith("/challenge/explicit")?reply(challenge):reply({checkId:"e".repeat(43),state:"CONNECTED",runnerVersion:"0.7.17",acknowledgedUtc:"2026-12-26T15:59:58Z"});
await sandbox.checkRunnerConnection(true);
assert.equal(calls.at(-2)[0],"/v1/actions/readiness/challenge/explicit");
assert.equal(card.dataset.state,"unknown");
sandbox.runnerReadinessMode="off";const count=calls.length;location.href=undefined;response=reply(state);
await sandbox.checkRunnerConnection(true);assert.equal(calls.length,count+1);assert.equal(location.href,undefined);
entries=[];sandbox.clearRunnerSetupEvidence();const emptyCount=calls.length;
await sandbox.checkRunnerConnection(true);
assert.equal(calls.length,emptyCount);
assert.match(status.textContent,/Select Refresh connection status/);
assert.equal(card.dataset.state,"unknown");assert.equal(location.href,undefined);
entries=[entry];
// Explicit failures are actionable without reading the untrusted error body,
// revealing identifiers, launching a protocol, or retrying automatically.
sandbox.runnerReadinessMode="explicit";
sandbox.csrfToken="";
let prior=calls.length;
await sandbox.checkRunnerConnection(true);
assert.equal(calls.length,prior);
assert.match(status.textContent,/session is not ready.*Refresh/);
assert.equal(location.href,undefined);
sandbox.csrfToken="fixture-csrf";
let errorBodyRead=false;
for (const [code, expected] of [[401,/session expired.*Refresh/],
    [403,/session or origin was rejected.*Refresh/],[429,/Wait 20 seconds/],
    [503,/unavailable on the server/],[500,/failed on the server/]]) {
  prior=calls.length;
  response={ok:false,status:code,json:async()=>{errorBodyRead=true;throw Error("SECRET");}};
  await sandbox.checkRunnerConnection(true);
  assert.equal(calls.length,prior+1);
  assert.match(status.textContent,expected);
  assert.equal(card.dataset.state,"unknown");
  assert.equal(location.href,undefined);
  assert.equal(button.disabled,false);
}
assert.equal(errorBodyRead,false);
response=reply({...challenge,expiresInSeconds:0});
await sandbox.checkRunnerConnection(true);
assert.match(status.textContent,/expired before connecting/);
response=reply({...challenge,ackCapability:challenge.checkId});
await sandbox.checkRunnerConnection(true);
assert.match(status.textContent,/invalid response/);
response={ok:true,json:async()=>{throw Error("SECRET");}};
await sandbox.checkRunnerConnection(true);
assert.match(status.textContent,/invalid response/);
assert.equal(location.href,undefined);

// Page-open passive refresh must not cancel a deliberate in-flight check.
entries=[entry];
let finishChallenge;
response=args=>args[0].endsWith("/challenge/explicit")
  ? new Promise(resolve=>{finishChallenge=resolve;})
  : reply({checkId:challenge.checkId,state:"CONNECTED",runnerVersion:"0.7.17",acknowledgedUtc:"2026-12-26T15:59:58Z"});
prior=calls.length;
const manual=sandbox.checkRunnerConnection(true);
assert.equal(calls.length,prior+1);
assert.equal(button.disabled,true);
await sandbox.checkRecentRunnerOnPageOpen();
assert.equal(calls.length,prior+1);
assert.equal(location.href,undefined);
finishChallenge(reply(challenge));await manual;
assert.equal(calls.length,prior+2);
assert.equal(location.href,"cafelauncher-check://v1/check/"+challenge.ackCapability);
assert.equal(card.dataset.state,"ready");
assert.equal(button.disabled,false);

// Poll errors release the button and do not launch again. A missing receipt
// is not proof of an old installed version or that Runner is missing.
location.href=undefined;
response=args=>args[0].endsWith("/challenge/explicit")?reply(challenge):({ok:false,status:404,json:async()=>{errorBodyRead=true;}});
prior=calls.length;
await sandbox.checkRunnerConnection(true);
assert.equal(calls.length,prior+2);
assert.match(status.textContent,/expired or was not found/);
assert.equal(card.dataset.state,"unknown");
assert.equal(location.href,"cafelauncher-check://v1/check/"+challenge.ackCapability);
assert.equal(errorBodyRead,false);
assert.equal(button.disabled,false);
assert.doesNotMatch(source.slice(c,d),/cafelauncher:\/\/v1\/warmup|startAction\(/);
console.log("PASS: passive first paint, fresh contact, deliberate nonce check, unknown on weak evidence; no automatic protocol or action.");
