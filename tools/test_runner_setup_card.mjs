// Execute the exact setup-card DOM functions with inert elements and a local fake clock.
// No server/protocol/installation is started by this fixture.
import fs from "node:fs";
import assert from "node:assert/strict";
import vm from "node:vm";
const source = fs.readFileSync(new URL("../web/app.js", import.meta.url), "utf8");
const html = fs.readFileSync(new URL("../web/app.html", import.meta.url), "utf8");
const css = fs.readFileSync(new URL("../web/app.css", import.meta.url), "utf8");
const start = source.indexOf("// Setup-card connection evidence only.");
const end = source.indexOf("function updateReadinessFromRunner(state)", start);
assert.ok(start >= 0 && end > start);
const card = {dataset:{state:"unknown"}};
const status = {dataset:{state:"unknown"},textContent:"Runner connection not confirmed."};
const link = {};
const help = {open:true,contains(element){return element===link;}};
const document = {activeElement:null, querySelector(selector) {
  return {"#runner-setup-card":card,"#runner-status":status,"#runner-setup-help":help}[selector];
}};
let local = 1000;
const sandbox = vm.createContext({document, performance:{now:()=>local}});
vm.runInContext(source.slice(start,end), sandbox);
const {updateRunnerSetupFromResponse:update,clearRunnerSetupEvidence:clear,expireRunnerSetupEvidence:expire}=sandbox;
const expect=(kind,open,text)=>{
  assert.equal(card.dataset.state,kind);
  assert.equal(status.dataset.state,kind);
  assert.equal(help.open,open);
  assert.match(status.textContent,text);
};
const date="Sat, 26 Dec 2026 16:00:00 GMT";
const event="2026-12-26T15:59:58Z";
const state={requestId:"fixture",runnerVersion:"0.7.15",runnerUpdateRequired:false,state:"COMPLETED",events:[{state:"COMPLETED",createdUtc:event}]};
expect("unknown",true,/not confirmed/);
// Download/warmup are not readiness evidence: no setup event handler sets ready.
assert.ok(!/install-button.*addEventListener/.test(source));
update({...state,runnerVersion:null,events:[]},"fixture",date);
expect("unknown",true,/not confirmed/);
update({...state,state:"EXPIRED",events:[]},"fixture",date);
expect("unknown",true,/did not respond/);
update(state,"different",date);
expect("unknown",true,/not confirmed/);
update({...state,events:[{state:"COMPLETED",createdUtc:"2026-12-26T15:50:00Z"}]},"fixture",date);
expect("unknown",true,/not confirmed/);
update(state,"fixture","");
expect("unknown",true,/not confirmed/);
update({...state,runnerVersion:"0.7.15\n"},"fixture",date);
expect("unknown",true,/not confirmed/);
update({...state,runnerUpdateRequired:true},"fixture",date);
expect("update",true,/needs an update/);
update(state,"fixture",date);
expect("ready",false,/Runner connected.*0.7.15/);
// Opening help manually is honored by subsequent observations while connected.
help.open=true;
update(state,"fixture",date);
expect("ready",true,/Runner connected/);
clear();
expect("unknown",true,/not confirmed/);
// Focused download link must not be hidden when fresh contact arrives.
document.activeElement=link;
update(state,"fixture",date);
expect("ready",true,/Runner connected/);
document.activeElement=null;
expire(local+118000);
expect("unknown",true,/not recently confirmed/);
update({...state,state:"RUNNING",events:[{state:"RUNNING",createdUtc:event}]},"fixture",date);
expect("ready",false,/Runner connected/);
clear();
update({...state,state:"INTERRUPTED"},"fixture",date);
expect("unknown",true,/not confirmed/);
// Layout is side-by-side/falling back to natural flow, not a floating overlay.
assert.equal((html.match(/id="runner-setup-card"/g)||[]).length,1);
assert.equal((html.match(/id="runner-status"/g)||[]).length,1);
assert.ok(html.indexOf('id="runner-setup-card"') < html.indexOf('id="profile-select"'));
assert.match(html,/ONE-TIME WINDOWS SETUP/);
assert.match(html,/No admin rights are needed/);
assert.match(html,/Deep Freeze/);
assert.match(html,/id="runner-setup-help" open/);
assert.match(html,/id="check-runner-connection"[^>]*>Refresh connection status<\/button>/);
assert.match(html,/role="status" aria-live="polite">Checking recent Runner connection/);
assert.match(css,/min-width: 1000px.*position: sticky/);
assert.match(css,/max-width: 999px[\s\S]*?\.profile-area \{ grid-column: 1; grid-row: 2/);
assert.match(css,/\.install-panel \.runner-status \{[^}]*color: var\(--muted\)/);
assert.match(css,/\.install-panel summary:focus-visible/);
assert.match(source,/expireRunnerSetupEvidence\(\); \}, 1000\)/);
assert.match(source,/response\.headers\.get\("Date"\)/);
console.log("PASS: setup card fresh/unknown/update evidence, focus, stale expiry, single responsive CTA; no Runner side effects.");
