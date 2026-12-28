// Disposable browser-state fixture; no real network, credentials, storage or Windows actions.
"use strict";
const source=require("fs").readFileSync(require("path").join(__dirname,"web/editor.js"),"utf8");

const assert = (cond, msg) => {if(!cond)throw Error(msg);};
class El {
 constructor(tag="div"){this.tagName=tag;this.children=[];this.dataset={};this.value="";this.hidden=false;this.disabled=false;}
 append(...xs){this.children.push(...xs);if(this.tagName==="select"&&!this.value&&xs[0]?.value)this.value=xs[0].value;}
 prepend(x){this.children.unshift(x);}
 replaceChildren(...xs){this.children=[...xs];if(this.tagName==="select")this.value="";}
 querySelectorAll(tag){return this.children.flatMap(x=>x.tagName===tag?[x]:x.querySelectorAll?.(tag)||[]);}
}
const elems=new Map(),document={getElementById(id){if(!elems.has(id))elems.set(id,new El(["profile-select","copy-graphics-source"].includes(id)?"select":"div"));return elems.get(id);},createElement(tag){return new El(tag);}};
const el=id=>document.getElementById(id);
const responses=[], requests=[];
const fetch=async (url,options)=>{requests.push({url,options});if(!responses.length)throw Error("Unexpected fetch "+url);const r=responses.shift();if(r instanceof Error)throw r;const v=await r;return {ok:v.status===undefined||v.status<400,status:v.status??200,headers:{get:n=>v.headers?.[n]??null},json:async()=>v.body??v};};
const crypto={getRandomValues(x){x.fill(2);return x;}}, btoa=()=> "A".repeat(43);let confirms=true;
const confirm=()=>confirms;
const profiles=["FabMode"];
el("login-profile").value="FabMode";el("profile-password").value="fixture-editor-password";
const canonical=require("./web/editor-review/shared-schema-v1.json");
const loginResponse={csrfToken:"csrf",schema:{profiles:profiles.map(name=>({name})),fields:{},graphicsCopy:{profiles:["FabMode","ArliMode"],rules:canonical.catalogue.graphicsRules,required:canonical.catalogue.requiredGraphicsSettings}},runnerActionsAvailable:true,profileName:"FabMode",authMethod:"profile-password"};
const mk=(name,rev)=>({profile:{ProfileName:name,PointerSpeed:10,LogitechDPI:800,DisableAcceleration:true,ApplyNvidia:true,Width:1920,Height:1080,RefreshHz:300,Vibrance:75,Hue:-1,ScalingMode:2,VoicePushToTalkKey:"",LaunchApps:true,LaunchWebsiteEnabled:true},graphics:{DisplayPolicy:"ApplyPreset",RefreshPolicy:"Exact",ScalingMode:2,Settings:Object.fromEntries(["Width","Height","RefreshHz","AspectRatioMode","Fullscreen","MSAASamples","ShadowQuality","DynamicShadows","TextureDetail","ShaderQuality","ParticleDetail","AmbientOcclusion","HDRDetail","NvidiaReflex","TextureFiltering","FSRDetail","VSync","CMAA"].map((s,i)=>[s,[1280,960,240][i]??0]))},cfg:"example",revision:rev,baseDigest:"a".repeat(64)});
const api=new Function("document","fetch","crypto","btoa","confirm",source+"\nreturn {collect,dirty,history,load,save,discard,apply,authenticate,copyGraphics,stageViewmodel,clearViewmodelStage,controls,get pending(){return pendingSave},get current(){return current},get busy(){return busy}}")(document,fetch,crypto,btoa,confirm);
async function run(){
 responses.push(loginResponse,mk("FabMode",2));
 await api.authenticate();assert(api.current.profile.ProfileName==="FabMode","auth loaded");assert(el("profile-password").value==="","password input cleared");assert(requests[0].options.headers.Authorization===undefined&&JSON.parse(requests[0].options.body).profileName==="FabMode","exact profile password JSON, no bearer");assert(!api.dirty(),"fresh profile clean");
 const vm={reviewOnly:true,convars:{viewmodel_fov:{kind:"set",value:"68"},viewmodel_presetpos:{kind:"set",value:"0"}},binds:{}};
 const beforeStage=requests.length;assert(api.stageViewmodel(vm),"typed viewmodel staged");
 assert(api.dirty()&&el("apply-profile").disabled&&requests.length===beforeStage,"draft blocks Apply and sends nothing");
 assert(api.collect().cfg==="example"&&api.collect().cfgEdits.viewmodel.viewmodel_fov.value==="68","opaque cfg unchanged, typed draft only");
 assert(!api.stageViewmodel({...vm,binds:{K:{action:"exec"}}}),"arbitrary binds refused");
 assert(!api.stageViewmodel({...vm,binds:{K:{action:"switchhands"},V:{action:"switchhands"}}}),"multiple binds refused");
 assert(api.stageViewmodel({...vm,binds:{K:{action:"switchhands"}}})&&api.collect().cfgEdits.handSwitch.key==="K","exact one hand-switch drafted");
 assert(api.stageViewmodel({reviewOnly:true,convars:{},binds:{K:{action:"switchhands"}}})&&!api.collect().cfgEdits.viewmodel,"bind-only draft supported");
 api.controls.get("profile.VoicePushToTalkKey").value="V";
 assert(!api.stageViewmodel({...vm,binds:{V:{action:"switchhands"}}}),"draft push-to-talk collision refused");
 api.controls.get("profile.VoicePushToTalkKey").value="";
 api.clearViewmodelStage();assert(!api.dirty()&&!api.collect().cfgEdits,"clear draft is local");
 // Copy source only, without rerender/coercion of invalid unsaved profile text.
 assert(api.stageViewmodel(vm),"existing typed CFG stage retained during copy");
 const copied={SchemaVersion:1,ProfileName:"ArliMode",DisplayPolicy:"ApplyPreset",RefreshPolicy:"Highest",ScalingMode:5,Settings:{...mk("ArliMode",1).graphics.Settings,Width:1600,Height:900}};delete copied.Settings.RefreshHz;
 api.controls.get("profile.Width").value="0016invalid";api.controls.get("profile.LaunchApps").checked=false;
 el("copy-graphics-source").value="ArliMode";
 const sourceResponse={headers:{"ETag":'"ArliMode-7"',"X-Profile-Revision":"7"},body:copied};
 responses.push({...sourceResponse,headers:{...sourceResponse.headers,ETag:'"ArliMode-8"'}});await api.copyGraphics();assert(api.controls.get("settings.Width").value===1280,"wrong ETag leaves draft unchanged");
 responses.push({...sourceResponse,body:{...copied,Settings:{...copied.Settings,Width:999999}}});await api.copyGraphics();assert(api.controls.get("settings.Width").value===1280,"invalid typed graphics leave draft unchanged");
 responses.push({...sourceResponse,body:{...copied,ProfileName:"OliMode"}});await api.copyGraphics();assert(api.controls.get("settings.Width").value===1280,"wrong source identity leaves draft unchanged");
 let releaseCopy;responses.push(new Promise(r=>releaseCopy=r));const inFlight=api.copyGraphics();
 assert(api.busy&&el("copy-graphics-source").disabled&&el("save").disabled,"copy locks target and Save");
 el("copy-graphics-source").value="FabMode";releaseCopy(sourceResponse);await inFlight;
 assert(api.controls.get("settings.Width").value===1280,"changed source selection refuses stale result");
 el("copy-graphics-source").value="ArliMode";
 responses.push(sourceResponse);await api.copyGraphics();
 const copyRequest=requests.at(-1);assert(copyRequest.url==="/v1/graphics/ArliMode"&&copyRequest.options.method==="GET"&&copyRequest.options.credentials==="omit"&&copyRequest.options.redirect==="error","public read only, no credential");
 const draft=api.collect();assert(draft.profile.Width==="0016invalid"&&draft.profile.LaunchApps===false&&draft.cfg==="example"&&draft.cfgEdits.viewmodel.viewmodel_fov.value==="68","invalid profile text and CFG stage preserved");
 assert(draft.graphics.Settings.Width===1600&&draft.graphics.Settings.Height===900&&!Object.hasOwn(draft.graphics.Settings,"RefreshHz")&&draft.graphics.RefreshPolicy==="Highest"&&draft.graphics.ScalingMode===5&&el("apply-profile").disabled,"exact graphics copied as unsaved draft");
 responses.push(mk("FabMode",2));await api.discard();assert(!api.dirty(),"discard clears copied draft");


 api.controls.get("profile.Width").value="1600";assert(!api.controls.has("graphics.DisplayPolicy"),"canonical DisplayPolicy not editable");api.controls.get("settings.Width").value="1024";api.controls.get("profile.RefreshHz").value="300";api.controls.get("settings.RefreshHz").value="240";
 const data=api.collect();assert(data.profile.Width===1600&&data.graphics.Settings.Width===1024&&data.graphics.DisplayPolicy==="ApplyPreset","namespaces and DisplayPolicy");assert(data.profile.RefreshHz===300&&data.graphics.Settings.RefreshHz===240,"separate Hz");
 api.controls.get("profile.Width").oninput();assert(el("apply-profile").disabled===true,"unsaved button disabled");const before=requests.length;await api.apply("apply-profile");assert(requests.length===before,"unsaved Apply blocked");
 responses.push(new Error("network"));await api.save();assert(api.pending&&el("profile-select").disabled&&!el("retry-save").hidden,"uncertain latch");
 const pending=api.pending.body;const lastRequest=requests.at(-1);
 el("profile-select").value="ArliMode";await api.load();assert(requests.at(-1)===lastRequest,"load cannot race uncertain save");el("profile-select").value="FabMode";
 responses.push({status:429,body:{message:"Editor busy"}});await api.save(true);assert(api.pending&&api.pending.body===pending,"rate-limited exact retry remains latched");
 responses.push({profile:"FabMode",revision:3,unchanged:false},mk("FabMode",3));await api.save(true);
 const retry=requests.at(-2);assert(retry.url===lastRequest.url&&retry.options.body===pending,"retry exact endpoint/body");assert(!api.pending&&api.current.revision===3,"receipt verified reload");
 let resolve;responses.push(new Promise(r=>resolve=r));const load=api.load();assert(api.busy&&el("profile-select").disabled,"load locked");const n=requests.length;await api.save();await api.history();assert(requests.length===n,"no other dispatch during load");resolve(mk("FabMode",3));await load;
 responses.push({profile:"FabMode",revisions:[{revision:1,createdUtc:"time",graphics:mk("FabMode",1).graphics}]});await api.history(true);
 const button=el("graphics-history-list").querySelectorAll("button")[0];await button.onclick();assert(api.dirty()&&el("apply-profile").disabled,"history draft cannot apply");
 responses.push(mk("FabMode",3));await api.discard();
 responses.push({profile:"FabMode",revisions:[{revision:1,createdUtc:"time"}]});await api.history(false);
 const old={...mk("FabMode",1),cfg:"historic CFG must not replace current CFG"};old.profile.Width=1600;old.graphics.Settings.Width=1024;
 responses.push(old);await el("history-list").querySelectorAll("button")[0].onclick();assert(api.dirty()&&api.collect().cfg===mk("FabMode",3).cfg&&api.collect().profile.Width===1600&&api.collect().graphics.Settings.Width===1024,"history draft restores profile/graphics only, preserves current CFG");
 responses.push(mk("FabMode",3));await api.discard();responses.push({authenticated:true,profileName:"FabMode"},{csrfToken:"action"}, {requestId:"id"});await api.apply("apply-graphics");const body=JSON.parse(requests.at(-1).options.body);assert(body.profile==="FabMode"&&body.profileRevision===3,"saved revision pinned");
 responses.push({authenticated:true,profileName:"FabMode"},{csrfToken:"action"},{status:409,body:{message:"Profile revision changed"}});await api.apply("apply-graphics");assert(requests.at(-1).url==="/v1/actions"&&!el("apply-profile").disabled,"stale revision action refused without automatic retry");
 responses.push({authenticated:true,profileName:"FabMode"},{csrfToken:"action"},new Error("connection dropped after request"));await api.apply("apply-graphics");assert(el("apply-graphics").disabled&&el("apply-profile").disabled,"uncertain Apply latches both controls");const uncertainCount=requests.length;await api.apply("apply-graphics");assert(requests.length===uncertainCount,"no repeat Apply on uncertain outcome");
 responses.push({status:500,body:{message:"unavailable"}});await api.load();assert(!api.current&&el("save").disabled,"failed load clears stale view");
 // Use a fresh page-like fixture after an uncertain Apply so the previous
 // one-shot latch cannot mask the revoked session test.
 const isolated=new Function("document","fetch","crypto","btoa","confirm",source+"\nreturn {apply,authenticate,logout,get current(){return current}}")(document,fetch,crypto,btoa,confirm);
 responses.push(loginResponse,mk("FabMode",4));await isolated.authenticate();
 const revokeStart=requests.length;responses.push({status:401,body:{message:"Editor credential revoked"}});await isolated.apply("apply-profile");
 assert(requests.length===revokeStart+1&&requests.at(-1).url==="/v1/editor/session"&&!isolated.current,"revoked or expired editor session refuses before public action acquisition");
 responses.push(loginResponse,mk("FabMode",4));await isolated.authenticate();
 responses.push({signedOut:true});await isolated.logout();assert(!isolated.current&&requests.at(-1).url==="/v1/editor/logout"&&JSON.parse(requests.at(-1).options.body)&&!el("auth-panel").hidden,"confirmed logout resets view");
 return "PASS: namespaced fields, fixed DisplayPolicy, confirmed logout, uncertain-save exact retry, serialized load/history/save, draft-only restore, revision pin, uncertain Apply latch, stale load, revoked session and stale revision refusal.";
}

run().then(console.log).catch(error=>{console.error(error);process.exitCode=1;});
