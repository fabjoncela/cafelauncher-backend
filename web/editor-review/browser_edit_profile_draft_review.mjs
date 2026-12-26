// Inert, DOM-free Edit Profile state review. No transport, persistence, Save or Apply.
import {strictJson,bundleHashes,stageDraftReview} from './browser_strict_shared_draft_review.mjs';
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const bytes=new TextEncoder();
const refuse=reason=>{throw new Error(reason);};
const record=()=>Object.create(null);
const plain=o=>o!==null&&typeof o==='object'&&Object.getPrototypeOf(o)===null;
const closed=(o,keys)=>plain(o)&&Object.keys(o).length===keys.length&&keys.every(k=>own(o,k));
const intInput=value=>{
  if(typeof value!=='string'||value.length>17)refuse('invalid-form-value');
  const n=Number(value);
  if(!Number.isSafeInteger(n)||String(n)!==value)refuse('invalid-form-value');
  return n;
};

// The UI supplies exact lexical control values, not a lossy JSON-parsed number.
// This maps only closed fields to the existing strict draft patch format. The
// existing strict validator remains the authority for range, CFG and pair rules.
export function formPatchReview(catalogue,formText){
  if(typeof formText!=='string'||formText.length>65536||bytes.encode(formText).length>65536)refuse('invalid-form');
  const rows=strictJson(formText);
  if(!Array.isArray(rows)||rows.length>64)refuse('invalid-form');
  const patch=record(),seen=new Set();
  const group=name=>patch[name]??(patch[name]=record());
  for(const row of rows){
    if(!closed(row,['section','field','value'])||typeof row.section!=='string'||typeof row.field!=='string')refuse('invalid-form');
    const {section,field,value}=row;
    const key=section+'\0'+field;
    if(seen.has(key))refuse('duplicate-edit');
    seen.add(key);
    if(section==='profile'){
      if(own(catalogue.profileNumericRules,field))group('profile')[field]=intInput(value);
      else if(catalogue.profileBooleanFields.includes(field)){
        if(typeof value!=='boolean')refuse('invalid-form-value');
        group('profile')[field]=value;
      }else refuse('unsupported-edit');
    }else if(section==='graphics'){
      if(field==='RefreshPolicy'){
        if(!['Exact','Highest'].includes(value))refuse('invalid-form-value');
        group('graphics')[field]=value;
      }else if(field==='ScalingMode')group('graphics')[field]=intInput(value);
      else if(own(catalogue.graphicsRules,field)){
        const graphics=group('graphics');
        (graphics.Settings??(graphics.Settings=record()))[field]=intInput(value);
      }else refuse('unsupported-edit');
    }else if(section==='cfg'&&field==='Sensitivity'){
      if(typeof value!=='string')refuse('invalid-form-value');
      group('cfg').Sensitivity=value;
    }else refuse('unsupported-edit');
  }
  return patch;
}

function publicProjection(catalogue,draft){
  // Never give the preview the original CFG, website URL, voice key, hashes,
  // internal request or unknown fields. No public full-bundle accessor exists.
  const profile=record(),graphics=record();
  for(const field of [...Object.keys(catalogue.profileNumericRules),...catalogue.profileBooleanFields]){
    profile[field]=draft.profile[field];
  }
  graphics.RefreshPolicy=draft.graphics.RefreshPolicy;
  graphics.ScalingMode=draft.graphics.ScalingMode;
  for(const field of Object.keys(catalogue.graphicsRules))if(own(draft.graphics.Settings,field))graphics[field]=draft.graphics.Settings[field];
  return Object.freeze({profile:Object.freeze(profile),graphics:Object.freeze(graphics)});
}

// Ticket identity is local UI correlation only, not a security capability. The
// caller must obtain authoritative fresh identity/revision separately. A selection,
// reload, close or newer staging request invalidates earlier async results.
export function createEditProfileDraftReview(reviewCatalogue){
  // The caller gives the already-reviewed fixed catalogue, not arbitrary UI schema.
  // Own a value copy so caller-side mutation cannot alter a pending request.
  const catalogue=strictJson(JSON.stringify(reviewCatalogue));
  let ticket=null,operation=null,selected=null,base=null,view=Object.freeze({status:'Closed',reviewOnly:true});
  // Instance-only anti-stale observation, not durable or authoritative proof.
  const observations=new Map();
  const set=(status,rest={})=>view=Object.freeze({status,reviewOnly:true,...rest});
  const clear=()=>{ticket=operation=selected=base=null;set('Closed');};
  const requireTicket=t=>{if(!t||t!==ticket)refuse('stale-editor');};
  const current=(t,o)=>t===ticket&&o===operation;
  const safeRefusal=(e)=>{
    const allowed=['invalid-form','invalid-form-value','unsupported-edit','duplicate-edit','invalid-json','duplicate-field','invalid-profile','invalid-request','invalid-snapshot','stale-base','invalid-draft','unsupported-contract'];
    return allowed.includes(e?.message)?e.message:'review-unavailable';
  };
  const request=(b,patch)=>JSON.stringify({contractVersion:1,profileId:b.profileId,baseRevision:b.revision,baseHashes:b.hashes,patch});
  return Object.freeze({
    state:()=>view,
    close:clear,
    beginLoad(profileId){
      clear();
      if(typeof profileId!=='string'||!own(catalogue.profileCfgFiles,profileId))refuse('invalid-profile');
      selected=profileId;ticket=Object.freeze({});set('Loading',{profileId});return ticket;
    },
    async acceptBundle(t,snapshotText){
      requireTicket(t);
      if(view.status!=='Loading'||operation)refuse('not-loading');
      const o=operation=Object.freeze({}),profileId=selected;
      try{
        const snapshot=strictJson(snapshotText);
        if(!closed(snapshot,['revision','profile','graphics','cfg']))refuse('invalid-snapshot');
        const hashes=await bundleHashes(snapshot);
        const proposed={profileId,revision:snapshot.revision,hashes,snapshotText};
        const checked=await stageDraftReview(catalogue,snapshotText,request(proposed,record()));
        if(!current(t,o))refuse('stale-editor');
        const prior=observations.get(profileId);
        if(prior&&(proposed.revision<prior.revision||(proposed.revision===prior.revision&&Object.keys(hashes).some(k=>hashes[k]!==prior.hashes[k]))))refuse('stale-base');
        const fields=publicProjection(catalogue,checked.draft);
        observations.set(profileId,{revision:proposed.revision,hashes});
        base=proposed;operation=null;
        set('Ready',{profileId,baseRevision:base.revision,fields});
        return view;
      }catch(e){
        if(!current(t,o))refuse('stale-editor');
        operation=null;base=null;const reason=safeRefusal(e);set('LoadRefused',{profileId,reason});refuse(reason);
      }
    },
    async stageForm(t,formText){
      requireTicket(t);if(!base)refuse('not-ready');
      const o=operation=Object.freeze({}),b=base;
      // Discard the previous preview before starting any new validation.
      set('Staging',{profileId:b.profileId,baseRevision:b.revision});
      try{
        const patch=formPatchReview(catalogue,formText);
        const reviewed=await stageDraftReview(catalogue,b.snapshotText,request(b,patch));
        if(!current(t,o))refuse('stale-editor');
        const fields=publicProjection(catalogue,reviewed.draft);
        const extra=own(patch,'cfg')?{sensitivityPreview:patch.cfg.Sensitivity}:{};
        operation=null;
        set('DraftStaged',{profileId:b.profileId,baseRevision:b.revision,changed:reviewed.changed,fields,...extra});
        return view;
      }catch(e){
        if(!current(t,o))refuse('stale-editor');
        operation=null;const reason=safeRefusal(e);set('DraftRefused',{profileId:b.profileId,baseRevision:b.revision,reason});refuse(reason);
      }
    }
  });
}
