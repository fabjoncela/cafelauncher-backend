// Inert read projection for a future Edit Profile. No fetch, DOM, Save, token or storage.
import {strictJson,bundleHashes,stageDraftReview} from './browser_strict_shared_draft_review.mjs';
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const closed=(o,keys)=>o!==null&&typeof o==='object'&&Object.getPrototypeOf(o)===null&&Object.keys(o).length===keys.length&&keys.every(k=>own(o,k));
const refuse=reason=>{throw new Error(reason);};
function validCreatedUtc(value){
  if(typeof value!=='string')return false;
  const m=/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,6})?Z$/.exec(value);
  if(!m||m[0].length!==value.length)return false;
  const [y,month,d,h,min,sec]=m.slice(1).map(Number);
  const leap=y%4===0&&(y%100!==0||y%400===0),days=[0,31,leap?29:28,31,30,31,30,31,31,30,31,30,31];
  return y>=1&&month>=1&&month<=12&&d>=1&&d<=days[month]&&h<=23&&min<=59&&sec<=59;
}

// All envelope fields are caller-observed evidence. This prototype does not
// authenticate the origin, cache behavior or server itself. The actual future
// HTTP adapter must enforce a fresh same-origin no-redirect GET independently.
// createdUtc is creation metadata, not a freshness timestamp. ETag and locally
// recomputed hashes are consistency witnesses, never edit/save authorization.
export async function projectPublicBundleReadReview(catalogue,profileId,envelopeText){
  if(typeof profileId!=='string'||!own(catalogue.profileCfgFiles,profileId))refuse('invalid-profile');
  const e=strictJson(envelopeText);
  if(!closed(e,['method','requestPath','responsePath','redirected','cacheMode','status','contentType','cacheControl','etag','revisionHeader','bodyText']))refuse('invalid-read-response');
  const path='/v1/profiles/'+encodeURIComponent(profileId)+'/bundle';
  if(e.method!=='GET'||e.requestPath!==path||e.responsePath!==path||e.redirected!==false||e.cacheMode!=='no-store')refuse('invalid-read-route');
  if(e.status!==200)refuse('read-unavailable');
  if(e.contentType!=='application/json; charset=utf-8'||!['no-cache','no-store'].includes(e.cacheControl)||typeof e.bodyText!=='string')refuse('invalid-read-response');
  const raw=strictJson(e.bodyText);
  if(!closed(raw,['revision','profile','graphics','cfg','createdUtc'])||!Number.isSafeInteger(raw.revision)||raw.revision<1||!validCreatedUtc(raw.createdUtc))refuse('invalid-read-response');
  if(e.revisionHeader!==String(raw.revision)||e.etag!=='"'+profileId+'-'+String(raw.revision)+'"')refuse('stale-read-response');
  // The canonical hash pass refuses unsupported decoded lexical types (e.g.
  // FloatLexeme) before JSON serialization, preventing silent 800.0 -> 800.
  const hashes=await bundleHashes(raw);
  const snapshotText=JSON.stringify({revision:raw.revision,profile:raw.profile,graphics:raw.graphics,cfg:raw.cfg});
  const request=JSON.stringify({contractVersion:1,profileId,baseRevision:raw.revision,baseHashes:hashes,patch:{}});
  const checked=await stageDraftReview(catalogue,snapshotText,request);
  if(checked.changed||!checked.reviewOnly||checked.status!=='DraftStaged')refuse('invalid-read-response');
  // Internal handoff only for the separately reviewed draft lifecycle. Never
  // place the raw CFG/snapshotText in visible status, logs or browser storage.
  return Object.freeze({reviewOnly:true,status:'SnapshotProjected',profileId,revision:raw.revision,createdUtc:raw.createdUtc,snapshotText});
}
