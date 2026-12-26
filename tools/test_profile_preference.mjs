// Native select/storage fixture with exact production helpers and controlled responses.
// No local browser, protocol, network, account or action ticket is used.
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";
const source=fs.readFileSync(new URL("../web/app.js",import.meta.url),"utf8");
const css=fs.readFileSync(new URL("../web/app.css",import.meta.url),"utf8");
const from=source.indexOf("// Only the selected canonical profile name is persisted;");
const to=source.indexOf("function setUnlockButtonVisible",from);
assert.ok(from>=0&&to>from);
const profileSelect={value:"FabMode",options:["FabMode","ArliMode","BrileMode","OliMode","Provmode","ArmlMode"].map(value=>({value})),dataset:{}};
const label=()=>({textContent:""});
const profileDpi=label(),profilePointer=label(),profileCfg=label(),profileDisplay=label(),profileCs2Display=label(),profileRevisionDisplay=label();
const stored=new Map();
const localStorage={getItem:k=>stored.get(k)||null,setItem:(k,v)=>stored.set(k,v)};
const pending=[];
const context=vm.createContext({profileSelect,localStorage,profileDpi,profilePointer,profileCfg,profileDisplay,profileCs2Display,profileRevisionDisplay,profileCfgFiles:new Map([["FabMode","fab.cfg"],["BrileMode","brile.cfg"]]),profileSummaryRequest:0,selectedProfileRevision:null,formatPointerSpeedLevel:v=>String(v),formatCs2Resolution:()=>"fixture",readJson:async r=>r,fetch:async url=>new Promise(resolve=>pending.push({url,resolve}))});
vm.runInContext(source.slice(from,to),context);
const {restoreSelectedProfile:restore,rememberSelectedProfile:remember,refreshSelectedProfileSummary:refresh}=context;
const key="cafelauncher-selected-profile";
stored.set(key,"BrileMode");restore();
assert.equal(profileSelect.value,"BrileMode");assert.equal(profileSelect.dataset.profileColor,"BrileMode");
profileSelect.value="OliMode";remember();
assert.equal(stored.get(key),"OliMode");assert.equal(stored.size,1);
assert.equal(profileSelect.dataset.profileColor,"OliMode");
profileSelect.options.reverse();profileSelect.value="FabMode";restore();
assert.equal(profileSelect.value,"OliMode");
profileSelect.options=profileSelect.options.filter(o=>o.value!=="OliMode");profileSelect.value="FabMode";restore();
assert.equal(profileSelect.value,"FabMode");
stored.set(key,"unknown");profileSelect.value="BrileMode";restore();assert.equal(profileSelect.value,"BrileMode");
stored.set(key,"__proto__");restore();assert.equal(profileSelect.value,"BrileMode");
context.localStorage={getItem(){throw Error("denied");},setItem(){throw Error("denied");}};
profileSelect.value="FabMode";restore();remember();assert.equal(profileSelect.dataset.profileColor,"FabMode");
profileSelect.value="Unknown";remember();assert.equal(profileSelect.dataset.profileColor,undefined);
// Switch rapidly with two out-of-order primary snapshot responses; stale revision must never appear.
context.selectedProfileRevision=99;profileSelect.value="FabMode";
const first=refresh();assert.equal(context.selectedProfileRevision,null);
profileSelect.value="BrileMode";
const second=refresh();assert.equal(context.selectedProfileRevision,null);
assert.deepEqual(pending.map(x=>x.url),["/v1/profiles/FabMode/bundle","/v1/profiles/BrileMode/bundle"]);
const bundle=revision=>({revision,profile:{LogitechDPI:800,PointerSpeed:10,Width:1920,Height:1080,RefreshHz:360},graphics:{}});
pending[1].resolve(bundle(7));await second;assert.equal(context.selectedProfileRevision,7);
pending[0].resolve(bundle(99));await first;assert.equal(context.selectedProfileRevision,7);
profileSelect.value="";await refresh();assert.equal(context.selectedProfileRevision,null);assert.equal(profileRevisionDisplay.textContent,"Unavailable");
// CSS exact fixed-name selectors with high contrast on the actual dark background.
function luminance(hex){const n=hex.match(/[0-9a-f]{2}/ig).map(v=>parseInt(v,16)/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4);return n[0]*.2126+n[1]*.7152+n[2]*.0722;}
const names=["FabMode","ArliMode","BrileMode","ArmlMode","OliMode","Provmode"];
const colors=names.map(name=>{const pattern=new RegExp('option\\[data-profile-color="'+name+'"\\] \\{ color: (#(?:[0-9a-f]{6}));');const match=css.match(pattern);assert.ok(match,name);return match[1];});
assert.equal(new Set(colors).size,names.length);
for(const fg of colors) assert.ok((luminance(fg)+0.05)/(luminance("#192536")+0.05)>=4.5);
assert.match(css,/forced-colors: active/);
assert.match(source,/restoreSelectedProfile\(\);\s*profileSelect.disabled = false;\s*await refreshSelectedProfileSummary\(\)/);
assert.match(source,/profileSelect.addEventListener\("change", \(\) => \{ rememberSelectedProfile\(\); void refreshSelectedProfileSummary\(\); \}\)/);
assert.match(source,/profileSelect.value !== profile \|\| !Number.isSafeInteger\(selectedProfileRevision\)/);
assert.ok(!source.slice(from,source.indexOf("async function refreshSelectedProfileSummary",from)).includes("fetch("));
console.log("PASS: exact canonical profile recall, removed/invalid/storage-denied fallback, fixed contrast palette, stale revision guard and no action launch.");
