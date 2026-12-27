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
let entries=[], response, fail=false, calls=[], frame, timer, pending=null;
const location={}, browser={platform:"Win32"};
const sandbox=vm.createContext({
  document:{activeElement:null,querySelector:s=>({"#runner-setup-card":card,"#runner-status":status,"#runner-setup-help":help,"#readiness-overall":overall,"#readiness-runner":runner,"#check-runner-connection":button}[s])},
  csrfToken:"fixture-csrf",runnerReadinessMode:"automatic",navigator:browser,performance:{now:()=>1000},activeRequest:false,
  getPendingRequest:()=>pending,loadRecentActions:()=>entries,
  setReadiness(_id,text,kind="unknown"){runner.textContent=text;runner.dataset.state=kind;},
  setReadinessOverall(text,kind="unknown"){overall.textContent=text;overall.dataset.state=kind;},
  AbortController,setTimeout,clearTimeout,encodeURIComponent,
  fetch:async(...args)=>{calls.push(args);if(fail)throw Error("offline");return typeof response==="function"?response(args):response;},
  window:{location,requestAnimationFrame:f=>{frame=f;},setTimeout:f=>{timer=f;}},
});
vm.runInContext(source.slice(a,b)+source.slice(c,d),sandbox);
const stamp="Sat, 26 Dec 2026 16:00:00 GMT";
const entry={requestId:"a".repeat(43),action:"do-all",profile:"BrileMode",state:"COMPLETED"};
const state={...entry,runnerVersion:"0.7.17",runnerUpdateRequired:false,events:[{state:"COMPLETED",createdUtc:"2026-12-26T15:59:58Z"}]};
const reply=(body=state,date=stamp,ok=true)=>({ok,json:async()=>body,headers:{get:()=>date}});

// Initial paint has no network or protocol work; unknown stays Unknown.
sandbox.scheduleInitialRunnerCheck();
assert.ok(frame);assert.equal(calls.length,0);assert.equal(timer,undefined);
frame();assert.equal(calls.length,0);timer();await new Promise(resolve=>setImmediate(resolve));
assert.equal(calls.length,0);assert.equal(location.href,undefined);assert.equal(card.dataset.state,"unknown");
entries=[entry];response=reply();
await sandbox.checkRecentRunnerOnPageOpen();
assert.equal(card.dataset.state,"ready");assert.match(status.textContent,/0\.7\.17/);
assert.equal(calls.at(-1)[0],`/v1/actions/${entry.requestId}`);
assert.equal(calls.at(-1)[1].method,"GET");assert.equal(calls.at(-1)[1].cache,"no-store");
assert.equal(calls.at(-1)[1].redirect,"error");assert.equal(location.href,undefined);
sandbox.scheduleInitialRunnerCheck();frame();timer();await new Promise(resolve=>setImmediate(resolve));
assert.equal(location.href,undefined);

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
assert.doesNotMatch(source.slice(c,d),/cafelauncher:\/\/v1\/warmup|startAction\(/);
console.log("PASS: passive first paint, fresh contact, deliberate nonce check, unknown on weak evidence; no automatic protocol or action.");
