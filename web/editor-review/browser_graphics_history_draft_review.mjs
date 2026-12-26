// Inert graphics history/restore-preview review. No fetch, Save, Apply or authority.
import {strictJson,bundleHashes,stageDraftReview} from './browser_strict_shared_draft_review.mjs';
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const closed=(o,keys)=>o!==null&&typeof o==='object'&&Object.getPrototypeOf(o)===null&&Object.keys(o).length===keys.length&&keys.every(k=>own(o,k));
const fail=reason=>{throw new Error(reason);};
const positive=v=>Number.isSafeInteger(v)&&v>0;
const json=JSON.stringify;
const sameHashes=(a,b)=>['profile','graphics','cfg'].every(k=>a[k]===b[k]);
function createdUtc(v){
  if(typeof v!=='string')return false;
  const m=/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?Z$/.exec(v);
  if(!m||m[0].length!==v.length)return false;
  const [y,month,d,h,min,sec]=m.slice(1).map(Number),leap=y%4===0&&(y%100!==0||y%400===0);
  return y>=1&&month>=1&&month<=12&&d>=1&&d<=[0,31,leap?29:28,31,30,31,30,31,31,30,31,30,31][month]&&h<=23&&min<=59&&sec<=59;
}
// Creation time is display metadata only, never a freshness timestamp.
function projection(g){return Object.freeze({RefreshPolicy:g.RefreshPolicy,ScalingMode:g.ScalingMode,Settings:Object.freeze({...g.Settings})});}
function request(profileId,revision,hashes,patch){return json({contractVersion:1,profileId,baseRevision:revision,baseHashes:hashes,patch});}
async function checkedBase(cat,profileId,text){
  if(typeof profileId!=='string'||!own(cat.profileCfgFiles,profileId))fail('invalid-profile');
  const raw=strictJson(text);
  if(!closed(raw,['revision','profile','graphics','cfg'])||!positive(raw.revision))fail('invalid-snapshot');
  const hashes=await bundleHashes(raw);
  const checked=await stageDraftReview(cat,text,request(profileId,raw.revision,hashes,{}));
  if(!checked.reviewOnly||checked.changed)fail('invalid-snapshot');
  return {profileId,revision:raw.revision,hashes,raw,text};
}
async function checkedHistory(cat,base,envelopeText){
  const e=strictJson(envelopeText),path='/v1/graphics/'+encodeURIComponent(base.profileId)+'/history?limit=3';
  if(!closed(e,['method','requestPath','responsePath','redirected','cacheMode','status','contentType','cacheControl','bodyText']))fail('invalid-history-response');
  if(e.method!=='GET'||e.requestPath!==path||e.responsePath!==path||e.redirected!==false||e.cacheMode!=='no-store')fail('invalid-history-route');
  if(e.status!==200)fail('history-unavailable');
  if(e.contentType!=='application/json; charset=utf-8'||!['no-cache','no-store'].includes(e.cacheControl)||typeof e.bodyText!=='string')fail('invalid-history-response');
  const body=strictJson(e.bodyText);
  if(!closed(body,['profile','revisions'])||body.profile!==base.profileId||!Array.isArray(body.revisions)||body.revisions.length<1||body.revisions.length>4)fail('invalid-history-response');
  let previous=null,previousHash=null;const entries=[];
  for(const item of body.revisions){
    if(!closed(item,['revision','createdUtc','graphics'])||!positive(item.revision)||item.revision>base.revision||(previous!==null&&item.revision>=previous)||!createdUtc(item.createdUtc))fail('invalid-history-response');
    // History contains graphics only, not a complete historic profile/CFG. The
    // synthetic no-op validates the graphics shape with the existing strict
    // validator, never treats this combination as an authoritative edit base.
    const synthetic={revision:item.revision,profile:base.raw.profile,graphics:item.graphics,cfg:base.raw.cfg};
    const h=await bundleHashes(synthetic);
    const checked=await stageDraftReview(cat,json(synthetic),request(base.profileId,item.revision,h,{}));
    if(checked.changed||!checked.reviewOnly)fail('invalid-history-response');
    if(previousHash===h.graphics)fail('invalid-history-response');
    if(entries.length===0&&h.graphics!==base.hashes.graphics)fail('stale-history');
    const missing=Object.keys(base.raw.graphics.Settings).some(k=>!own(item.graphics.Settings,k));
    entries.push({revision:item.revision,createdUtc:item.createdUtc,graphics:item.graphics,graphicsHash:h.graphics,canRepresent:!missing});
    previous=item.revision;previousHash=h.graphics;
  }
  return entries;
}

// The caller must independently read the current canonical public bundle and
// pass its *current* selected snapshot at preview time. Request tickets are
// editor-instance correlation only, not fresh-server evidence or Save grants.
export function createGraphicsHistoryDraftReview(reviewCatalogue){
  const cat=strictJson(json(reviewCatalogue));let active=null;
  const current=t=>active!==null&&active.ticket===t;
  const requireTicket=t=>{if(!current(t)||!active.base)fail('stale-history');return active;};
  return Object.freeze({
    close(){active=null;},
    async inspect(profileId,currentSnapshotText,envelopeText){
      const ticket=Object.freeze({});active={ticket};
      try{
        const base=await checkedBase(cat,profileId,currentSnapshotText);
        const entries=await checkedHistory(cat,base,envelopeText);
        if(!current(ticket))fail('stale-history');
        active={ticket,base,entries,preview:null};
        const view=entries.map((entry,index)=>Object.freeze({revision:entry.revision,createdUtc:entry.createdUtc,currentGraphics:index===0,canPreviewExact:index>0&&entry.canRepresent,graphics:projection(entry.graphics)}));
        return Object.freeze({reviewOnly:true,status:'GraphicsHistoryReviewed',profileId,baseRevision:base.revision,graphicsHeadRevision:entries[0].revision,entries:Object.freeze(view),ticket});
      }catch(e){if(!current(ticket))fail('stale-history');active=null;throw e;}
    },
    async previewHistorical(ticket,profileId,currentSnapshotText,historicalRevision){
      const a=requireTicket(ticket),op=a.preview=Object.freeze({});
      const still=()=>current(ticket)&&active===a&&a.preview===op;
      let base;
      try{base=await checkedBase(cat,profileId,currentSnapshotText);}catch(e){if(!still())fail('stale-preview');active=null;throw e;}
      if(!still())fail('stale-preview');
      if(base.profileId!==a.base.profileId||base.revision!==a.base.revision||!sameHashes(base.hashes,a.base.hashes)){active=null;fail('stale-base');}
      if(!positive(historicalRevision))fail('invalid-history-revision');
      const target=a.entries.slice(1).find(e=>e.revision===historicalRevision);
      if(!target)fail('not-historical');
      // The existing strict patch cannot remove a present optional setting,
      // notably RefreshHz. Refuse instead of claiming an exact historical restore.
      if(!target.canRepresent)fail('restore-not-representable');
      const g=target.graphics,patch={graphics:{RefreshPolicy:g.RefreshPolicy,ScalingMode:g.ScalingMode,Settings:g.Settings}};
      let result,h;
      try{result=await stageDraftReview(cat,base.text,request(base.profileId,base.revision,base.hashes,patch));h=await bundleHashes(result.draft);}
      catch(e){if(!still())fail('stale-preview');throw e;}
      if(!still())fail('stale-preview');
      if(!result.reviewOnly||h.graphics!==target.graphicsHash||h.profile!==base.hashes.profile||h.cfg!==base.hashes.cfg)fail('restore-not-representable');
      return Object.freeze({reviewOnly:true,status:'HistoryDraftStaged',profileId,baseRevision:base.revision,historicalRevision,changed:result.changed,graphics:projection(result.draft.graphics)});
    }
  });
}
