import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
const source=fs.readFileSync(new URL("../web/app.js",import.meta.url),"utf8");
const html=fs.readFileSync(new URL("../web/app.html",import.meta.url),"utf8");
const css=fs.readFileSync(new URL("../web/app.css",import.meta.url),"utf8");
const start=source.indexOf("function setUnlockButtonVisible(visible)");
const end=source.indexOf("function getPendingRequest()",start);
const listenerStart=source.indexOf('unlockButton.addEventListener("click", showRecoveryDialog);');
const listenerEnd=source.indexOf("async function startAction(",listenerStart);
assert.ok(start>=0&&end>start&&listenerStart>=0&&listenerEnd>listenerStart);
function element(){return {hidden:true,disabled:false,focusCalls:0,listeners:{},focus(){this.focusCalls++},addEventListener(name,handler){this.listeners[name]=handler},click(){this.listeners.click?.()}}}
const unlockButton=element(),recoveryDismiss=element(),recoveryAcknowledge=element(),profileSelect=element(),recoveryDialog=element();
recoveryDialog.open=false;
recoveryDialog.showCalls=0;
recoveryDialog.showModal=function(){if(this.rejectOpen)throw new Error("unavailable");this.open=true;this.showCalls++}
recoveryDialog.close=function(){this.open=false;this.listeners.close?.()}
const records={clear:0,actions:[],states:[],body:[]};
const sandbox=vm.createContext({unlockButton,recoveryDialog,recoveryDismiss,recoveryAcknowledge,profileSelect,
  recoveryRequired:false,activeRequest:false,
  document:{body:{classList:{toggle(name,value){records.body.push([name,value])}}}},
  clearPendingRequest(){records.clear++},
  setActionsDisabled(value){records.actions.push(value)},
  setServiceStatus(...args){records.states.push(args)},
  fetch(){throw new Error("must not call server")},
  window:{location:{set href(_v){throw new Error("must not launch protocol")}}}
});
vm.runInContext(source.slice(start,end)+source.slice(listenerStart,listenerEnd),sandbox);
const block=()=>{assert.equal(sandbox.activeRequest,true);assert.equal(sandbox.recoveryRequired,true);assert.equal(profileSelect.disabled,true);assert.equal(records.actions.at(-1),true);assert.equal(records.clear,0);assert.equal(unlockButton.hidden,false)}
// A stale or synthetic click before the uncertainty state cannot clear it.
recoveryAcknowledge.click();unlockButton.click();assert.equal(records.clear,0);assert.equal(recoveryDialog.open,false);
sandbox.setUnlockButtonVisible(true);block();assert.equal(recoveryDialog.open,true);assert.equal(recoveryDismiss.focusCalls,1);
sandbox.setUnlockButtonVisible(true);block();assert.equal(recoveryDialog.showCalls,1);
// Escape/native close and user dismiss are both non-acknowledgment paths.
recoveryDialog.close();block();assert.equal(unlockButton.focusCalls,1);
sandbox.setUnlockButtonVisible(true);block();assert.equal(recoveryDialog.open,false);assert.equal(recoveryDialog.showCalls,1);
recoveryAcknowledge.click();block();assert.equal(recoveryDialog.open,false);
unlockButton.click();assert.equal(recoveryDialog.open,true);block();
recoveryDismiss.click();block();assert.equal(recoveryDialog.open,false);
unlockButton.click();block();assert.equal(recoveryDialog.open,true);
recoveryAcknowledge.click();
assert.equal(records.clear,1);assert.equal(sandbox.activeRequest,false);assert.equal(sandbox.recoveryRequired,false);assert.equal(profileSelect.disabled,false);assert.equal(records.actions.at(-1),false);assert.equal(unlockButton.hidden,true);assert.equal(recoveryDialog.open,false);assert.equal(profileSelect.focusCalls,1);
recoveryAcknowledge.click();assert.equal(records.clear,1);
// Modal failure must keep the pending state and fallback review visible.
recoveryDialog.rejectOpen=true;sandbox.setUnlockButtonVisible(true);
assert.equal(sandbox.activeRequest,true);assert.equal(sandbox.recoveryRequired,true);assert.equal(profileSelect.disabled,true);assert.equal(unlockButton.hidden,false);assert.equal(records.clear,1);
recoveryAcknowledge.click();assert.equal(records.clear,1);
recoveryDialog.rejectOpen=false;unlockButton.click();assert.equal(recoveryDialog.open,true);
// Actual source/markup: both uncertain paths exist, no extra action handler.
assert.match(source,/setUnlockButtonVisible\(true\);\s*setServiceStatus\("The request state is uncertain/);
assert.match(source,/state\.state === "INTERRUPTED" \|\| state\.result\?\.data\?\.executionOutcomeKnown === false[\s\S]{0,280}setUnlockButtonVisible\(true\)/);
assert.match(source,/if \(requestResolved && \(!ticket \|\| finished\)\)/);
assert.match(source,/if \(activeRequest \|\| !csrfToken\) return;/);
assert.ok(!/fetch\(|startAction\(|location\.href/.test(source.slice(start,end)+source.slice(listenerStart,listenerEnd)));
assert.equal((html.match(/id="recovery-dialog"/g)||[]).length,1);
assert.match(html,/id="unlock-button"[^>]*aria-haspopup="dialog"[^>]*aria-controls="recovery-dialog"[^>]*hidden/);
assert.match(html,/<dialog id="recovery-dialog"[^>]*aria-labelledby="recovery-title" aria-describedby="recovery-description"/);
assert.match(html,/id="recovery-dismiss" type="button"[^>]*autofocus/);
assert.match(html,/id="recovery-acknowledge" type="button">I checked this PC — allow another action/);
assert.match(html,/Closing this message keeps the action buttons blocked/);
assert.match(css,/\.recovery-dialog \{ margin: auto; width: min\(520px, calc\(100% - 32px\)\); max-height: calc\(100% - 32px\); overflow-y: auto/);
assert.match(css,/\.recovery-dialog button:focus-visible/);
assert.match(css,/max-width: 480px[\s\S]*?\.recovery-dialog-actions button \{ width: 100%/);
console.log("PASS: centered recovery dialog, explicit acknowledgment only, dismiss/Escape/failure stay blocked, no network or protocol replay; accessible markup and responsive layout.");
