"use strict";
const $ = id => document.getElementById(id);
const PROFILE_FIELDS = ["PointerSpeed","LogitechDPI","DisableAcceleration","ApplyNvidia","Width","Height","RefreshHz","Vibrance","Hue","ScalingMode","VoicePushToTalkKey","LaunchApps","LaunchWebsiteEnabled"];
const GRAPHICS_FIELDS = ["RefreshPolicy","ScalingMode"];
const SETTING_FIELDS = ["Width","Height","RefreshHz","AspectRatioMode","Fullscreen","MSAASamples","ShadowQuality","DynamicShadows","TextureDetail","ShaderQuality","ParticleDetail","AmbientOcclusion","HDRDetail","NvidiaReflex","TextureFiltering","FSRDetail","VSync","CMAA"];
let csrf="", sessionProfile="", schema=null, current=null, controls=new Map(), runnerActionsAvailable=false, pendingSave=null, busy=false, viewEpoch=0, draftLoaded=false, applyUncertain=false, stagedViewmodel=null, stagedCrosshair=null, stagedHandSwitch=null;
const status = text => $("status").textContent=text;
const profileName = () => current?.profile?.ProfileName;
const route = name => "/v1/editor/profiles/"+encodeURIComponent(name);
async function json(response) {
  const body=await response.json().catch(()=>({}));
  if (!response.ok) { const e=new Error(body.message||body.error||"HTTP "+response.status); e.status=response.status; e.body=body; throw e; }
  return body;
}
function randomId() {
  const bytes=new Uint8Array(32); crypto.getRandomValues(bytes);
  return btoa(String.fromCharCode(...bytes)).replace(/\+/g,"-").replace(/\//g,"_").replace(/=/g,"");
}
function field(scope,name,value) {
  const key=scope+"."+name, label=document.createElement("label"), input=document.createElement("input");
  const title=schema.fields?.[name]?.label||name;
  label.textContent=(scope==="profile"?"Profile: ":"CS2: ")+title;
  input.name=key; input.dataset.field=key; input.originalValue=value;
  if(typeof value==="boolean"){input.type="checkbox";input.checked=value;label.className="checkbox";label.prepend(input);}
  else {input.type="text";input.value=value??"";label.append(input);}
  input.oninput=refreshControls;
  $("fields").append(label);controls.set(key,input);
}
function collect() {
  const p={...current.profile}, g={...current.graphics,DisplayPolicy:"ApplyPreset",Settings:{...current.graphics.Settings}};
  for(const [key,input] of controls){
    const [scope,name]=key.split("."), raw=input.type==="checkbox"?input.checked:input.value, n=Number(raw);
    const numeric=typeof input.originalValue==="number"||scope==="settings";
    const value=input.type==="checkbox"?raw:numeric&&raw!==""&&Number.isSafeInteger(n)&&String(n)===raw?n:raw;
    if(scope==="profile")p[name]=value;else if(scope==="graphics")g[name]=value;else if(scope==="settings"){
      if(name==="RefreshHz"&&raw===""&&g.RefreshPolicy==="Highest")delete g.Settings[name];
      else g.Settings[name]=value;
    }
  }
  const cfgEdits={...(stagedViewmodel?{viewmodel:stagedViewmodel}:{}),...(stagedCrosshair?{crosshair:{shareCode:stagedCrosshair}}:{}),...(stagedHandSwitch?{handSwitch:stagedHandSwitch}:{})};
  return {profile:p,graphics:g,cfg:current.cfg,...(Object.keys(cfgEdits).length?{cfgEdits}:{})};
}
function stable(value) {
  if(Array.isArray(value))return "["+value.map(stable).join(",")+"]";
  if(value&&typeof value==="object")return "{"+Object.keys(value).sort().map(k=>JSON.stringify(k)+":"+stable(value[k])).join(",")+"}";
  return JSON.stringify(value);
}
function dirty() {
  return Boolean(current&&(draftLoaded||stable(collect())!==stable({profile:current.profile,graphics:current.graphics,cfg:current.cfg})));
}
function refreshControls() {
  const locked=busy||Boolean(pendingSave), ready=Boolean(current)&&!locked;
  $("authenticate").disabled=busy;
  $("login-profile").disabled=busy;
  $("profile-password").disabled=busy;
  $("profile-select").disabled=locked;
  $("reload").disabled=locked;
  $("logout").disabled=locked;
  $("discard").disabled=busy||(!current&&!pendingSave);
  for(const id of ["save","history","graphics-history"])$(id).disabled=!ready;
  $("stage-viewmodel").disabled=!ready;
  $("clear-viewmodel-stage").disabled=!ready||(!stagedViewmodel&&!stagedHandSwitch);
  $("editor-viewmodel-text").disabled=!ready;
  $("stage-crosshair").disabled=!ready;
  $("clear-crosshair-stage").disabled=!ready||!stagedCrosshair;
  $("editor-crosshair-code").disabled=!ready;
  $("copy-graphics-source").disabled=!ready||!copySourceNames().length;
  $("copy-graphics").disabled=!ready||!copySourceNames().includes($("copy-graphics-source").value);
  $("retry-save").hidden=!pendingSave||busy;
  $("retry-save").disabled=busy||!pendingSave;
  for(const input of controls.values())input.disabled=!ready;
  for(const id of ["apply-profile","apply-graphics"])$(id).disabled=!ready||!runnerActionsAvailable||applyUncertain||dirty();
  for(const id of ["history-list","graphics-history-list"])for(const button of $(id).querySelectorAll("button"))button.disabled=!ready;
}
function clearView() {
  viewEpoch++;current=null;draftLoaded=false;controls.clear();stagedViewmodel=null;stagedCrosshair=null;stagedHandSwitch=null;
  $("editor-viewmodel-text").value="";$("viewmodel-stage-status").textContent="No viewmodel changes staged.";
  $("editor-crosshair-code").value="";$("crosshair-stage-status").textContent="No crosshair changes staged.";
  $("copy-graphics-source").replaceChildren();$("copy-graphics-status").textContent="No graphics copied.";
  $("fields").replaceChildren();$("history-list").replaceChildren();$("graphics-history-list").replaceChildren();$("revision").textContent="";
}
function expireEditorSession(error) {
  if(error?.status!==401)return false;
  csrf="";sessionProfile="";schema=null;runnerActionsAvailable=false;pendingSave=null;clearView();
  $("editor-panel").hidden=true;$("auth-panel").hidden=false;
  status("Editor session expired. Authenticate again and reload before saving any changes.");return true;
}
function render() {
  controls.clear();$("fields").replaceChildren();
  for(const name of PROFILE_FIELDS)field("profile",name,current.profile[name]);
  const policy=document.createElement("p"); policy.id="display-policy";policy.textContent="CS2 display policy: ApplyPreset (fixed by Cafe validation; not editable).";$("fields").append(policy);
  for(const name of GRAPHICS_FIELDS)field("graphics",name,current.graphics[name]);
  for(const name of SETTING_FIELDS)field("settings",name,current.graphics.Settings[name]);
  renderCopySources();
  $("revision").textContent="Revision "+current.revision+" · base "+current.baseDigest.slice(0,12);
  refreshControls();
}
function bound(name,epoch,revision,digest) {
  return Boolean(current&&profileName()===name&&viewEpoch===epoch&&current.revision===revision&&current.baseDigest===digest);
}
async function loadProfile(name) {
  if(name!==sessionProfile)throw Error("This editor session cannot access that profile.");
  clearView();refreshControls();status("Loading current revision…");
  const epoch=viewEpoch;
  const data=await json(await fetch(route(name),{credentials:"same-origin",cache:"no-store"}));
  if(epoch!==viewEpoch||$("profile-select").value!==name)return false;
  if(data?.profile?.ProfileName!==name||!Number.isSafeInteger(data.revision)||data.revision<1||!/^[0-9a-f]{64}$/.test(data.baseDigest||""))throw Error("Unexpected profile identity. Reload required.");
  current=data;render();status("Loaded "+name+". Changes are local until Save.");return true;
}
async function load(force=false) {
  if(busy||pendingSave)return;
  if(!force&&dirty()&&!confirm("Discard unsaved edits and load the selected profile?")){$("profile-select").value=profileName();return;}
  busy=true;refreshControls();
  try{await loadProfile($("profile-select").value);}
  catch(e){if(!expireEditorSession(e))status("Load failed: "+e.message);}
  finally{busy=false;refreshControls();}
}
async function authenticate() {
  if(busy)return;busy=true;refreshControls();
  const selected=$("login-profile").value,password=$("profile-password").value;$("profile-password").value="";status("Authenticating…");
  try {
    const result=await json(await fetch("/v1/editor/session",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:JSON.stringify({profileName:selected,password})}));
    if(result.profileName!==selected||result.authMethod!=="profile-password"||result.schema?.profiles?.length!==1||result.schema.profiles[0].name!==selected)throw Error("Editor profile identity could not be verified.");
    csrf=result.csrfToken;sessionProfile=selected;schema=result.schema;runnerActionsAvailable=Boolean(result.runnerActionsAvailable);
    $("profile-select").replaceChildren();
    const option=document.createElement("option");option.value=selected;option.textContent=selected;$("profile-select").append(option);
    $("auth-panel").hidden=true;$("editor-panel").hidden=false;
    if(await loadProfile($("profile-select").value)&&!runnerActionsAvailable)status("Loaded. Apply is disabled because editor and Web Runner origins differ.");
  }catch(e){if(!expireEditorSession(e))status("Authentication or load failed: "+e.message);}
  finally{busy=false;refreshControls();}
}
async function logout() {
  if(busy||pendingSave||!csrf)return;
  if(dirty()&&!confirm("Sign out and discard unsaved edits?"))return;
  busy=true;refreshControls();
  try {
    const result=await json(await fetch("/v1/editor/logout",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","X-Cafe-Editor-CSRF":csrf},body:"{}"}));
    if(result.signedOut!==true)throw Error("Sign-out was not confirmed.");
    expireEditorSession({status:401});status("Signed out. Select a profile and sign in again.");
  }catch(e){if(!expireEditorSession(e))status("Sign-out was not confirmed. Retry before switching profile.");}
  finally{busy=false;refreshControls();}
}
async function save(retry=false) {
  if(busy||!current||(!retry&&pendingSave)||(retry&&!pendingSave))return;
  const name=profileName(), epoch=viewEpoch, revision=current.revision, digest=current.baseDigest;
  if(retry&&!bound(pendingSave.name,pendingSave.epoch,pendingSave.revision,pendingSave.digest))return;
  if(!retry)pendingSave={name,epoch,revision,digest,body:JSON.stringify({requestId:randomId(),expectedRevision:revision,baseDigest:digest,...collect()})};
  const attempt=pendingSave;
  busy=true;refreshControls();status("Validating and saving…");
  try {
    const result=await json(await fetch(route(attempt.name)+"/save",{method:"PUT",credentials:"same-origin",headers:{"Content-Type":"application/json","X-Cafe-Editor-CSRF":csrf},body:attempt.body}));
    if(!bound(attempt.name,attempt.epoch,attempt.revision,attempt.digest)||result.profile!==attempt.name||!Number.isSafeInteger(result.revision)||result.revision<attempt.revision)throw Error("Save receipt identity could not be verified.");
    pendingSave=null;
    try {if(await loadProfile(attempt.name))status(result.unchanged?"No changes; existing revision retained.":"Saved revision "+result.revision+".");}
    catch(e){if(!expireEditorSession(e))status("Save confirmed; reload failed. Refresh before editing.");}
  }catch(e){
    if(expireEditorSession(e))return;
    if(e.status===409){pendingSave=null;clearView();status("Save refused: "+e.message+". Reload and review the latest revision.");}
    else if(!e.status||e.status>=500||e.status===429){status("Save is rate-limited or its result is uncertain. Retry the exact request when available or explicitly discard and reload; no new save can start.");}
    else {pendingSave=null;status("Save refused: "+e.message);}
  }finally{busy=false;refreshControls();}
}
async function discard() {
  if(busy)return;
  if(pendingSave&&!confirm("The previous save may already have committed. Stop retrying and reload the latest server revision?"))return;
  pendingSave=null;await load(true);
}
function copySourceNames() {
  const names=schema?.graphicsCopy?.profiles;
  if(!current||!Array.isArray(names)||new Set(names).size!==names.length||!names.includes(profileName())||
     names.some(n=>typeof n!=="string"||!(/^[A-Za-z0-9_-]{1,64}$/).test(n)))return [];
  return names.filter(n=>n!==profileName());
}
function renderCopySources() {
  const select=$("copy-graphics-source");select.replaceChildren();
  const blank=document.createElement("option");blank.value="";blank.textContent="Choose source profile";select.append(blank);
  for(const name of copySourceNames()){
    const option=document.createElement("option");option.value=name;option.textContent=name;select.append(option);
  }
  select.value="";
}
function validCopyGraphics(graphics,source) {
  const meta=schema?.graphicsCopy, rules=meta?.rules, required=meta?.required;
  const object=value=>Boolean(value&&typeof value==="object"&&!Array.isArray(value));
  const exact=(value,keys)=>object(value)&&Object.keys(value).length===keys.length&&keys.every(k=>Object.hasOwn(value,k));
  if(!exact(rules,SETTING_FIELDS)||!Array.isArray(required)||new Set(required).size!==required.length||required.some(k=>!SETTING_FIELDS.includes(k))||
     !exact(graphics,["SchemaVersion","ProfileName","DisplayPolicy","RefreshPolicy","ScalingMode","Settings"])||graphics.SchemaVersion!==1||graphics.ProfileName!==source||
     graphics.DisplayPolicy!=="ApplyPreset"||!["Highest","Exact"].includes(graphics.RefreshPolicy)||![2,3,5].includes(graphics.ScalingMode)||!object(graphics.Settings))return false;
  const settings=graphics.Settings;
  if(!["Width","Height",...required].every(k=>Object.hasOwn(settings,k))||(graphics.RefreshPolicy==="Exact"&&!Object.hasOwn(settings,"RefreshHz")))return false;
  for(const [key,value] of Object.entries(settings)){
    const rule=rules[key];if(!Object.hasOwn(rules,key)||!Number.isSafeInteger(value)||!Array.isArray(rule))return false;
    if(rule[0]==="range"){
      if(rule.length!==3||!Number.isSafeInteger(rule[1])||!Number.isSafeInteger(rule[2])||value<rule[1]||value>rule[2])return false;
    }else if(rule[0]==="enum"){
      if(rule.length!==2||!Array.isArray(rule[1])||!rule[1].every(Number.isSafeInteger)||!rule[1].includes(value))return false;
    }else return false;
  }
  return true;
}
async function copyGraphics() {
  if(busy||pendingSave||!current)return;
  const source=$("copy-graphics-source").value,name=profileName(),epoch=viewEpoch,revision=current.revision,digest=current.baseDigest;
  if(sessionProfile!==name||!copySourceNames().includes(source))return;
  busy=true;refreshControls();$("copy-graphics-status").textContent="Reading saved graphics.";
  try {
    const response=await fetch("/v1/graphics/"+encodeURIComponent(source),{method:"GET",credentials:"omit",mode:"same-origin",redirect:"error",cache:"no-store"});
    if(!response.ok||response.status!==200)throw Error("Source graphics unavailable.");
    const rev=response.headers.get("X-Profile-Revision"),etag=response.headers.get("ETag");
    if(!rev||!(/^[1-9][0-9]*$/).test(rev)||!Number.isSafeInteger(Number(rev))||etag!==`"${source}-${rev}"`)throw Error("Source revision could not be verified.");
    const graphics=await response.json();
    if(!bound(name,epoch,revision,digest)||sessionProfile!==name||$("copy-graphics-source").value!==source)return;
    if(!validCopyGraphics(graphics,source))throw Error("Source graphics failed validation.");
    // Validate all destination controls before touching any. Never rerender or
    // collect the surrounding draft: invalid unsaved numeric text, CFG and
    // staged crosshair/viewmodel/hand-switch changes must remain as entered.
    const updates=[...GRAPHICS_FIELDS.map(k=>[controls.get("graphics."+k),graphics[k]]),
                   ...SETTING_FIELDS.map(k=>[controls.get("settings."+k),graphics.Settings[k]])];
    if(updates.some(([input])=>!input||input.type!=="text"))throw Error("Destination graphics controls changed.");
    for(const [input,value] of updates)input.value=value===undefined?"":String(value);
    draftLoaded=true;
    $("copy-graphics-status").textContent="Copied saved graphics from "+source+" revision "+rev+" into "+name+" draft. Nothing saved or applied.";
  }catch{
    if(bound(name,epoch,revision,digest))$("copy-graphics-status").textContent="Copy unavailable or source invalid. Existing draft unchanged.";
  }finally{busy=false;refreshControls();}
}
async function history(graphicsOnly=false) {
  if(busy||pendingSave||!current)return;
  const name=profileName(), epoch=viewEpoch, revision=current.revision, digest=current.baseDigest;
  const list=$(graphicsOnly?"graphics-history-list":"history-list");
  busy=true;refreshControls();
  try{
    const result=await json(await fetch(route(name)+(graphicsOnly?"/graphics-history?limit=20":"/history"),{credentials:"same-origin",cache:"no-store"}));
    if(!bound(name,epoch,revision,digest)||result.profile!==name)return;
    list.replaceChildren();
    for(const entry of result.revisions){
      const row=document.createElement("li");row.textContent="Revision "+entry.revision+" · "+entry.createdUtc+" ";
      const button=document.createElement("button");button.textContent=graphicsOnly?"Load graphics as draft":"Load as draft";
      button.onclick=async()=>{
        if(busy||pendingSave||!bound(name,epoch,revision,digest))return;
        busy=true;refreshControls();
        try{
          if(graphicsOnly){
            const latest=collect();current={...current,...latest,graphics:entry.graphics};
          }else{
            const old=await json(await fetch(route(name)+"/history/"+entry.revision,{credentials:"same-origin",cache:"no-store"}));
            if(!bound(name,epoch,revision,digest)||old?.profile?.ProfileName!==name||old.revision!==entry.revision)throw Error("Historical profile identity mismatch.");
            current={...old,cfg:current.cfg,revision,baseDigest:digest};
          }
          draftLoaded=true;viewEpoch++;$("history-list").replaceChildren();$("graphics-history-list").replaceChildren();render();
          status("History loaded as an unsaved draft against current revision "+revision+". Save creates a new revision.");
        }catch(e){if(!expireEditorSession(e))status("History restore failed: "+e.message);}
        finally{busy=false;refreshControls();}
      };row.append(button);list.append(row);
    }
  }catch(e){if(!expireEditorSession(e))status("History failed: "+e.message);}
  finally{busy=false;refreshControls();}
}
function stageViewmodel(result) {
  if(!current||pendingSave||sessionProfile!==profileName())return false;
  if(!result||result.reviewOnly!==true)return false;
  const bindRows=Object.entries(result.binds||{}), convarCount=Object.keys(result.convars||{}).length;
  if(bindRows.length>1||(!convarCount&&!bindRows.length))return false;
  if(bindRows.length&&(!/^[A-Z0-9_]{1,24}$/.test(bindRows[0][0])||bindRows[0][1]?.action!=="switchhands"||Object.keys(bindRows[0][1]).length!==1))return false;
  const hand=bindRows.length?{key:bindRows[0][0], action:"switchhands"}:null;
  if(hand&&(current.profile.VoicePushToTalkKey===hand.key||collect().profile.VoicePushToTalkKey===hand.key))return false;
  // Values are only a draft; the server independently checks the exact typed
  // fields, ranges and destination CFG before committing the existing CAS save.
  stagedViewmodel=convarCount?JSON.parse(JSON.stringify(result.convars)):null;
  stagedHandSwitch=hand;
  $("viewmodel-stage-status").textContent="Viewmodel changes staged for "+profileName()+". Save explicitly; no action has run.";
  refreshControls();return true;
}
async function stageViewmodelText() {
  if(busy||pendingSave||!current)return;
  const name=profileName(),epoch=viewEpoch,revision=current.revision,digest=current.baseDigest;
  const text=$("editor-viewmodel-text").value;
  busy=true;refreshControls();
  try{
    const {viewmodelPreviewReview}=await import("/editor/browser_viewmodel_preview_review.mjs");
    if(!bound(name,epoch,revision,digest)||sessionProfile!==name)return;
    if(!stageViewmodel(viewmodelPreviewReview(text)))throw Error("Unsupported staged settings.");
  }catch{
    $("viewmodel-stage-status").textContent="Unable to stage viewmodel. Enter supported settings and at most one hand-switch key without a saved profile conflict. Existing staged changes remain unchanged.";
  }finally{busy=false;refreshControls();}
}
function clearViewmodelStage() {
  if(busy||pendingSave||!current)return;
  stagedViewmodel=null;stagedHandSwitch=null;$("editor-viewmodel-text").value="";
  $("viewmodel-stage-status").textContent="No viewmodel changes staged.";refreshControls();
}
async function stageCrosshairText() {
  if(busy||pendingSave||!current)return;
  const name=profileName(),epoch=viewEpoch,revision=current.revision,digest=current.baseDigest;
  const code=$("editor-crosshair-code").value;
  busy=true;refreshControls();
  try {
    const {decodeCrosshairReview}=await import("/editor/browser_crosshair_preview_review.mjs");
    if(!bound(name,epoch,revision,digest)||sessionProfile!==name)return;
    const decoded=decodeCrosshairReview(code);
    stagedCrosshair=code;
    $("crosshair-stage-status").textContent="Crosshair changes staged for "+name+". Save explicitly; no action has run."+(decoded.Warnings.length?" "+decoded.Warnings.join(" "):"");
  }catch{
    $("crosshair-stage-status").textContent="Invalid or unsupported crosshair code. Existing staged changes remain unchanged.";
  }finally{busy=false;refreshControls();}
}
function clearCrosshairStage() {
  if(busy||pendingSave||!current)return;
  stagedCrosshair=null;$("editor-crosshair-code").value="";
  $("crosshair-stage-status").textContent="No crosshair changes staged.";refreshControls();
}
async function apply(action) {
  if(busy||pendingSave||!current||!runnerActionsAvailable||applyUncertain||dirty())return;
  const name=profileName(), epoch=viewEpoch, revision=current.revision, digest=current.baseDigest;
  if(!confirm("Explicitly request "+action+" for "+name+" at saved revision "+revision+" through the existing Web Runner? The action runs on the local Windows PC and may require confirmation there."))return;
  const clientRequestId=randomId();
  busy=true;refreshControls();
  try {
    // The editor UI requires a fresh profile-bound editor session even though existing
    // Web Runner action requests remain intentionally public.
    const editor=await json(await fetch("/v1/editor/session",{credentials:"same-origin",cache:"no-store"}));
    if(editor.authenticated!==true||editor.profileName!==name)throw Error("Editor session could not be verified.");
    if(!bound(name,epoch,revision,digest))throw Error("Selected profile changed.");
    const session=await json(await fetch("/v1/actions/session",{credentials:"same-origin",cache:"no-store"}));
    if(!bound(name,epoch,revision,digest))throw Error("Selected profile changed.");
    const ticket=await json(await fetch("/v1/actions",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","X-Cafe-CSRF":session.csrfToken},body:JSON.stringify({action,profile:name,clientRequestId,profileRevision:revision})}));
    status("Action "+ticket.requestId+" queued. Open the public action dashboard to monitor it; no local apply was performed here.");
  }catch(e){if(!e.status||e.status>=500)applyUncertain=true;if(!expireEditorSession(e))status("Action request failed or is uncertain. Check the public action dashboard before trying again: "+e.message);}
  finally{busy=false;refreshControls();}
}
$("copy-graphics-source").onchange=refreshControls;$("copy-graphics").onclick=copyGraphics;$("stage-crosshair").onclick=stageCrosshairText;$("clear-crosshair-stage").onclick=clearCrosshairStage;$("stage-viewmodel").onclick=stageViewmodelText;$("clear-viewmodel-stage").onclick=clearViewmodelStage;$("authenticate").onclick=authenticate;$("logout").onclick=logout;$("profile-select").onchange=()=>load();$("reload").onclick=()=>load();$("save").onclick=()=>save();$("retry-save").onclick=()=>save(true);$("discard").onclick=discard;$("history").onclick=()=>history();$("graphics-history").onclick=()=>history(true);$("apply-profile").onclick=()=>apply("apply-profile");$("apply-graphics").onclick=()=>apply("apply-graphics");refreshControls();
