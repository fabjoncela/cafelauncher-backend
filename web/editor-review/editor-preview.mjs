// Default-off server-rendered read-only review. No Save/Apply, token or action dispatch.
import {strictJson} from './browser_strict_shared_draft_review.mjs';
import {createEditProfileDraftReview} from './browser_edit_profile_draft_review.mjs';
import {projectPublicBundleReadReview} from './browser_public_bundle_read_review.mjs';
import {createGraphicsHistoryDraftReview} from './browser_graphics_history_draft_review.mjs';
import {mountProfileEditorPanelReview} from './browser_profile_editor_panel_review.mjs';
import {mountCs2GraphicsPanelReview} from './browser_cs2_graphics_panel_review.mjs';

const PROFILES=new Set(['FabMode','ArliMode','BrileMode','ArmlMode','OliMode','Provmode']);
const MAX_BYTES=4*1024*1024;
const bundlePath=name=>'/v1/profiles/'+encodeURIComponent(name)+'/bundle';
const historyPath=name=>'/v1/graphics/'+encodeURIComponent(name)+'/history?limit=3';
const CATALOGUE_PATH='/editor-review/shared-schema-v1.json';

async function boundedText(response, maximum=MAX_BYTES){
  if(!response.body)throw new Error('read-unavailable');
  const reader=response.body.getReader(), decoder=new TextDecoder('utf-8',{fatal:true});
  let bytes=0,text='';
  try {
    for(;;){
      const {done,value}=await reader.read();
      if(done)break;
      bytes+=value.byteLength;
      if(bytes>maximum)throw new Error('read-unavailable');
      text+=decoder.decode(value,{stream:true});
    }
    return text+decoder.decode();
  } finally {
    try{await reader.cancel();}catch{}
    reader.releaseLock();
  }
}
export async function readReviewEnvelope(path, signal, fetcher=fetch, origin=location.origin){
  if(path!==CATALOGUE_PATH && ![...PROFILES].some(name=>path===bundlePath(name)||path===historyPath(name)))throw new Error('read-route-refused');
  const controller=new AbortController(), cancel=()=>controller.abort();
  if(signal?.aborted)cancel();
  else signal?.addEventListener('abort',cancel,{once:true});
  const timer=setTimeout(cancel,10000);
  try{
    const response=await fetcher(path,{method:'GET',cache:'no-store',credentials:'omit',redirect:'error',mode:'same-origin',signal:controller.signal});
    if(response.redirected!==false||response.url!==origin+path)throw new Error('read-route-refused');
    const bodyText=await boundedText(response);
    if(controller.signal.aborted)throw new Error('read-unavailable');
    return JSON.stringify({method:'GET',requestPath:path,responsePath:path,redirected:response.redirected,cacheMode:'no-store',
      status:response.status,contentType:response.headers.get('Content-Type'),cacheControl:response.headers.get('Cache-Control'),
      ...(path===CATALOGUE_PATH||path.includes('/history?')?{}:{etag:response.headers.get('ETag'),revisionHeader:response.headers.get('X-Profile-Revision')}),
      bodyText});
  }finally{
    clearTimeout(timer);signal?.removeEventListener('abort',cancel);
  }
}
export function mountEditorPreviewReview(doc=document){
  const picker=doc.querySelector('#profile-select'),open=doc.querySelector('#editor-review-open'),
    close=doc.querySelector('#editor-review-close'),status=doc.querySelector('#editor-review-status'),
    area=doc.querySelector('#editor-review-panels'),profileRoot=doc.querySelector('#editor-review-profile'),
    cs2Root=doc.querySelector('#editor-review-cs2');
  if(!picker||!open||!close||!status||!area||!profileRoot||!cs2Root)return;
  let active=null;
  function clear(message='Nothing is saved or applied.'){
    const old=active;active=null;
    if(old){
      old.controller.abort();
      if(old.timer!==null)clearInterval(old.timer);
      old.profile?.dispose();old.cs2?.dispose();
    }
    area.hidden=true;status.textContent=message;
  }
  function current(op){return active===op&&picker.value===op.name&&!doc.hidden;}
  function requireCurrent(op){if(!current(op))throw new Error('stale-selection');}
  function selectedChanged(){if(active&&picker.value!==active.name)clear('Profile selection changed. Open a fresh preview.');}
  async function start(){
    clear();
    const name=picker.value;
    if(!PROFILES.has(name)||picker.disabled){status.textContent='Select an available profile first.';return;}
    const op={name,controller:new AbortController(),timer:null,profile:null,cs2:null,history:null,initial:null};
    active=op;status.textContent='Checking fresh profile...';op.timer=setInterval(selectedChanged,150);
    try{
      const catalogueRead=JSON.parse(await readReviewEnvelope(CATALOGUE_PATH,op.controller.signal));
      requireCurrent(op);
      if(catalogueRead.status!==200||catalogueRead.contentType!=='application/json; charset=utf-8'||catalogueRead.cacheControl!=='no-store')throw new Error('catalogue-unavailable');
      const catalogueDocument=strictJson(catalogueRead.bodyText);
      if(catalogueDocument.contractVersion!==1||!catalogueDocument.catalogue)throw new Error('catalogue-unavailable');
      const catalogue=catalogueDocument.catalogue;
      const config={catalogue,createEditor:createEditProfileDraftReview,projectRead:projectPublicBundleReadReview};
      op.profile=mountProfileEditorPanelReview(profileRoot,config);
      op.cs2=mountCs2GraphicsPanelReview(cs2Root,{...config,createHistory:createGraphicsHistoryDraftReview});
      const p=op.profile.beginRead(name),c=op.cs2.beginRead(name);
      const envelope=await readReviewEnvelope(bundlePath(name),op.controller.signal);
      requireCurrent(op);
      op.initial=await projectPublicBundleReadReview(catalogue,name,envelope);
      requireCurrent(op);
      await Promise.all([op.profile.completeRead(p,envelope),op.cs2.completeRead(c,envelope)]);
      requireCurrent(op);
      op.catalogue=catalogue;area.hidden=false;
      status.textContent='Review only: '+name+' revision '+op.initial.revision+'. Nothing is saved or applied.';
    }catch{
      if(active===op)clear('Preview unavailable. Open a fresh preview to try again.');
    }
  }
  async function possibleHistory(){
    const op=active;
    if(!op||!current(op)||!op.catalogue)return;
    const request=op.cs2.historyRequest();
    if(!request||request===op.history)return;
    op.history=request;
    try{
      const latestEnvelope=await readReviewEnvelope(bundlePath(op.name),op.controller.signal);
      requireCurrent(op);if(op.history!==request)return;
      const latest=await projectPublicBundleReadReview(op.catalogue,op.name,latestEnvelope);
      requireCurrent(op);if(op.history!==request)return;
      if(latest.snapshotText!==op.initial.snapshotText){clear('Profile revision changed. Open a fresh preview.');return;}
      const history=await readReviewEnvelope(historyPath(op.name),op.controller.signal);
      requireCurrent(op);if(op.history!==request)return;
      const closingEnvelope=await readReviewEnvelope(bundlePath(op.name),op.controller.signal);
      requireCurrent(op);if(op.history!==request)return;
      const closing=await projectPublicBundleReadReview(op.catalogue,op.name,closingEnvelope);
      requireCurrent(op);if(op.history!==request)return;
      if(closing.snapshotText!==op.initial.snapshotText){clear('Profile revision changed. Open a fresh preview.');return;}
      await op.cs2.completeHistoryRead(request,history);
    }catch{
      if(active===op&&op.history===request)clear('History unavailable. Open a fresh preview.');
    }
  }
  open.addEventListener('click',()=>{void start();});
  close.addEventListener('click',()=>clear());
  picker.addEventListener('change',()=>clear('Profile selection changed. Open a fresh preview.'));
  // The reviewed panel starts a correlated request in its own button listener.
  // Read only that request after event bubbling, not any text or arbitrary URL.
  cs2Root.addEventListener('click',()=>{void possibleHistory();});
  area.addEventListener('click',selectedChanged,true);
  doc.addEventListener('visibilitychange',()=>{if(doc.hidden&&active)clear('Preview closed. Open a fresh preview.');});
  return Object.freeze({dispose:()=>clear()});
}
if(typeof document!=='undefined')mountEditorPreviewReview();
