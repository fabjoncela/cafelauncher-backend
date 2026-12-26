// DOM-free review prototype only. No fetch, storage, DOM, credentials, save or apply.
class Refusal extends Error {}
const refuse = reason => { throw new Refusal(reason); };
const encoder = new TextEncoder();
const own = (o, k) => Object.prototype.hasOwnProperty.call(o,k);
const obj = o => o !== null && typeof o === "object" && Object.getPrototypeOf(o) === null;
const integer = v => typeof v === "number" && Number.isSafeInteger(v);
const full = (re, v) => {if(typeof v!=="string")return false;const m=re.exec(v);return !!m&&m.index===0&&m[0].length===v.length;};
class FloatLexeme { constructor(value){this.value=value;} }
function unicode(s){
  for(let i=0;i<s.length;i++){
    const c=s.charCodeAt(i);
    if(c>=0xd800&&c<=0xdbff){ if(++i>=s.length||s.charCodeAt(i)<0xdc00||s.charCodeAt(i)>0xdfff) return false; }
    else if(c>=0xdc00&&c<=0xdfff) return false;
  }
  return true;
}
// Exact raw transport; JSON.parse alone loses duplicate keys and 800.0 versus 800.
export function strictJson(text){
  if(typeof text!=="string"||!unicode(text)||encoder.encode(text).length>4*1024*1024) refuse("invalid-json");
  let i=0;
  function ws(){while(i<text.length&&" \t\r\n".includes(text[i]))i++;}
  function string(){
    const start=i++;
    while(i<text.length){
      const ch=text[i++];
      if(ch==='"'){
        let v;try{v=JSON.parse(text.slice(start,i));}catch{refuse("invalid-json");}
        if(!unicode(v))refuse("invalid-json");
        return v;
      }
      if(ch==='\\'){if(i>=text.length)refuse("invalid-json");i++;}
    }
    refuse("invalid-json");
  }
  function value(depth){
    if(depth>64)refuse("invalid-json");
    ws();const ch=text[i];
    if(ch==='"')return string();
    if(ch==='{'){
      i++;ws();const o=Object.create(null);
      if(text[i]==='}'){i++;return o;}
      while(i<text.length){
        ws();if(text[i]!=='"')refuse("invalid-json");
        const key=string();if(own(o,key))refuse("duplicate-field");
        ws();if(text[i++]!==':')refuse("invalid-json");
        o[key]=value(depth+1);ws();const sep=text[i++];
        if(sep==='}')return o;if(sep!==',')refuse("invalid-json");
      }refuse("invalid-json");
    }
    if(ch==='['){
      i++;ws();const a=[];
      if(text[i]===']'){i++;return a;}
      while(i<text.length){a.push(value(depth+1));ws();const sep=text[i++];if(sep===']')return a;if(sep!==',')refuse("invalid-json");}
      refuse("invalid-json");
    }
    for(const [lit,v] of [["true",true],["false",false],["null",null]]){
      if(text.startsWith(lit,i)){i+=lit.length;return v;}
    }
    const re=/-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/y;re.lastIndex=i;const m=re.exec(text);
    if(!m)refuse("invalid-json");
    const raw=m[0];i=re.lastIndex;
    if(/[.eE]/.test(raw)){const n=Number(raw);if(!Number.isFinite(n))refuse("invalid-json");return new FloatLexeme(n);}
    if(raw.replace(/^-/,"").length>16)refuse("invalid-json");
    const n=Number(raw);if(!Number.isSafeInteger(n))refuse("invalid-json");return n;
  }
  const parsed=value(0);ws();if(i!==text.length)refuse("invalid-json");return parsed;
}
function canon(v){
  if(v===null||typeof v==="boolean"||integer(v))return JSON.stringify(v);
  if(typeof v==="string"&&unicode(v))return JSON.stringify(v);
  if(Array.isArray(v))return "["+v.map(canon).join(",")+"]";
  if(obj(v))return "{"+Object.keys(v).sort().map(k=>canon(k)+":"+canon(v[k])).join(",")+"}";
  refuse("invalid-snapshot");
}
function closed(o,keys,why){if(!obj(o)||Object.keys(o).length!==keys.length||keys.some(k=>!own(o,k)))refuse(why);}
function patchObject(o,keys){if(!obj(o)||Object.keys(o).some(k=>!keys.includes(k)))refuse("unsupported-patch");return o;}
function copy(o){return strictJson(canon(o));}
function range(v,lo,hi){return integer(v)&&v>=lo&&v<=hi;}
function enumInt(v,a){return integer(v)&&a.includes(v);}
function validateWebsite(s){
  // Opaque canonical base only; no URL patch. Browser URL canonicalization is
  // stricter than Python for exotic legacy forms; reject, never normalize.
  if(typeof s!=="string"||!unicode(s)||s.length>2048||!s.trim()||/[\x00-\x1f\x7f]/.test(s))refuse("invalid-draft");
  let u;try{u=new URL(s);}catch{refuse("invalid-draft");}
  if(!["http:","https:"].includes(u.protocol)||u.username||u.password||!u.hostname)refuse("invalid-draft");
  if(u.href!==s)refuse("invalid-snapshot");
  // Python urllib.quote's exact safe ASCII alphabets differ from WHATWG href
  // (e.g. query ^, braces, pipe, backtick). Never stage a noncanonical URL.
  const parts=/^https?:\/\/([^/?#]+)(\/[^?#]*)(?:\?([^#]*))?(?:#(.*))?$/.exec(s);
  const pathChars=/^[A-Za-z0-9/%:@._~!$&'()*+,;=\-]*$/;
  const queryChars=/^[A-Za-z0-9/?%:@._~!$&'()*+,;=\-]*$/;
  if(!parts||parts[0].length!==s.length||!full(pathChars,parts[2])||
     (parts[3]!==undefined&&(!parts[3]||!full(queryChars,parts[3])))||
     (parts[4]!==undefined&&(!parts[4]||!full(queryChars,parts[4]))))refuse("invalid-snapshot");
}

function sensitivityValue(s){return full(/^[0-9]+(?:\.[0-9]+)?$/,s)&&s.length<=32&&Number(s)>0&&Number(s)<=20&&Number.isFinite(Number(s));}
// Python re.IGNORECASE on ASCII letters also matches long-s and both
// dotted/dotless I. Spell those variants explicitly and implement its Unicode
// word-boundary rule; JS /i alone would miss an additional active command.
const SENSITIVITY_KEY = "[sS\u017f][eE][nN][sS\u017f][iI\u0130\u0131][tT][iI\u0130\u0131][vV][iI\u0130\u0131][tT][yY]";
const commandLine = new RegExp("^[ \t]*"+SENSITIVITY_KEY+"(?![\\p{L}\\p{N}_])","u");
const commandValue = new RegExp("^[ \t]*"+SENSITIVITY_KEY+String.raw`[ \t]+(?:"([^"\r\n]+)"|([^ \t\r\n]+))[ \t]*(?://[^\r\n]*)?$`,"u");
function validCfg(cfg){
  if(typeof cfg!=="string"||!unicode(cfg)||cfg.includes("\0")||encoder.encode(cfg).length>2*1024*1024)return false;
  const lines=cfg.split(/\r\n|[\r\n\v\f\x1c-\x1e\x85\u2028\u2029]/u).filter(l=>commandLine.test(l));
  if(lines.length!==1)return false;
  const m=commandValue.exec(lines[0]);
  return !!m&&sensitivityValue(m[1]??m[2]);
}

function validateBundle(cat,name,b){
  const p=b.profile,g=b.graphics;
  if(!obj(p)||p.SchemaVersion!==1||p.ProfileName!==name||Object.keys(p).some(k=>!cat.profileFields.includes(k)))refuse("invalid-draft");
  if(cat.profileFields.some(k=>!own(p,k)))refuse("invalid-snapshot");
  for(const [k,rule] of Object.entries(cat.profileNumericRules)){
    if(!(k==="ScalingMode"?enumInt(p[k],rule):range(p[k],rule[0],rule[1])))refuse("invalid-draft");
  }
  for(const k of cat.profileBooleanFields)if(typeof p[k]!=="boolean")refuse("invalid-draft");
  if(typeof p.VoicePushToTalkKey!=="string"||(p.VoicePushToTalkKey!==""&&!full(/^(?:[A-Z]|[0-9]|F(?:[1-9]|1[0-2])|MOUSE[1-5]|CAPSLOCK|ALT|SHIFT|CTRL|SPACE|TAB)$/,p.VoicePushToTalkKey)))refuse("invalid-draft");
  if(p.CfgDownloadUrl!=="/v1/cfg/"+cat.profileCfgFiles[name]){
    const legacy="https://raw.githubusercontent.com/fabjoncela/Cs-script/main/"+cat.profileCfgFiles[name];
    refuse(typeof p.CfgDownloadUrl==="string"&&p.CfgDownloadUrl.toLowerCase()===legacy.toLowerCase()?"invalid-snapshot":"invalid-draft");
  }
  validateWebsite(p.LaunchWebsiteUrl);
  const gkeys=["SchemaVersion","ProfileName","DisplayPolicy","RefreshPolicy","ScalingMode","Settings"];
  if(!obj(g)||Object.keys(g).some(k=>!gkeys.includes(k))||g.SchemaVersion!==1||g.ProfileName!==name||!obj(g.Settings))refuse("invalid-draft");
  if(gkeys.some(k=>!own(g,k)))refuse("invalid-snapshot");
  if(g.DisplayPolicy!=="ApplyPreset")refuse(g.DisplayPolicy==="PreserveCurrent"?"invalid-snapshot":"invalid-draft");
  if(!["Highest","Exact"].includes(g.RefreshPolicy)||!enumInt(g.ScalingMode,[2,3,5]))refuse("invalid-draft");
  for(const [k,v] of Object.entries(g.Settings)){
    if(!own(cat.graphicsRules,k))refuse("invalid-draft");
    const rule=cat.graphicsRules[k];if(!(rule[0]==="range"?range(v,rule[1],rule[2]):enumInt(v,rule[1])))refuse("invalid-draft");
  }
  if(own(g.Settings,"Width")!==own(g.Settings,"Height"))refuse("invalid-draft");
  if(cat.requiredGraphicsSettings.some(k=>!own(g.Settings,k))||(g.RefreshPolicy==="Exact"&&!own(g.Settings,"RefreshHz")))refuse("invalid-draft");
  if(!own(g.Settings,"Width"))refuse("invalid-snapshot");
  if(!validCfg(b.cfg))refuse("invalid-draft");
}
function stageSensitivity(cfg,value){
  if(!sensitivityValue(value))refuse("invalid-draft");
  // Python multiline ^/$ only use LF, unlike JS /m. Capture the exact prefix
  // and token so Unicode spelling, indentation and CRLF remain unchanged.
  const re=new RegExp("(^|\\n)([ \t]*"+SENSITIVITY_KEY+String.raw`[ \t]+)("[^"\r\n]*"|[0-9]+(?:\.[0-9]+)?)[ \t]*(?://[^\r\n]*)?(?=\r?(?:\n|$))`,"gu");
  const matches=[...cfg.matchAll(re)];if(matches.length!==1)refuse("invalid-snapshot");
  const m=matches[0],old=m[3],start=m.index+m[1].length+m[2].length;
  const replacement=old.startsWith('"')?'"'+value+'"':value;
  const result=cfg.slice(0,start)+replacement+cfg.slice(start+old.length);
  if(!validCfg(result))refuse("invalid-draft");
  return result;
}

async function hexHash(text){
  const digest=await globalThis.crypto.subtle.digest("SHA-256",encoder.encode(text));
  return Array.from(new Uint8Array(digest),n=>n.toString(16).padStart(2,"0")).join("");
}
export async function bundleHashes(bundle){
  if(typeof bundle.cfg!=="string"||!unicode(bundle.cfg))refuse("invalid-snapshot");
  return {profile:await hexHash(canon(bundle.profile)),graphics:await hexHash(canon(bundle.graphics)),cfg:await hexHash(bundle.cfg)};
}
export async function stageDraftReview(catalogue,snapshotText,requestText){
  const snapshot=strictJson(snapshotText),request=strictJson(requestText);
  closed(snapshot,["revision","profile","graphics","cfg"],"invalid-snapshot");
  closed(request,["contractVersion","profileId","baseRevision","baseHashes","patch"],"invalid-request");
  if(request.contractVersion!==1)refuse("unsupported-contract");
  const name=request.profileId;
  if(typeof name!=="string"||!own(catalogue.profileCfgFiles,name))refuse("invalid-profile");
  if(!integer(snapshot.revision)||snapshot.revision<1)refuse("invalid-snapshot");
  if(!integer(request.baseRevision)||request.baseRevision!==snapshot.revision)refuse("stale-base");
  const base=Object.assign(Object.create(null),{profile:snapshot.profile,graphics:snapshot.graphics,cfg:snapshot.cfg});
  validateBundle(catalogue,name,base);
  closed(request.baseHashes,["profile","graphics","cfg"],"invalid-request");
  if(Object.values(request.baseHashes).some(h=>!full(/^[0-9a-f]{64}$/,h)))refuse("invalid-request");
  const actual=await bundleHashes(base);
  if(Object.keys(actual).some(k=>request.baseHashes[k]!==actual[k]))refuse("stale-base");
  const patch=patchObject(request.patch,["profile","graphics","cfg"]),candidate=copy(base);
  const profileFields=catalogue.profileFields.filter(k=>!["SchemaVersion","ProfileName","CfgDownloadUrl","VoicePushToTalkKey","LaunchWebsiteUrl"].includes(k));
  if(own(patch,"profile"))Object.assign(candidate.profile,patchObject(patch.profile,profileFields));
  if(own(patch,"graphics")){
    const graphics=patchObject(patch.graphics,["RefreshPolicy","ScalingMode","Settings"]);
    for(const k of ["RefreshPolicy","ScalingMode"])if(own(graphics,k))candidate.graphics[k]=graphics[k];
    if(own(graphics,"Settings")){
      const settings=patchObject(graphics.Settings,Object.keys(catalogue.graphicsRules));
      if(own(settings,"Width")!==own(settings,"Height"))refuse("invalid-draft");
      Object.assign(candidate.graphics.Settings,settings);
    }
  }
  if(own(patch,"cfg")){
    const p=patchObject(patch.cfg,["Sensitivity"]);
    if(own(p,"Sensitivity"))candidate.cfg=stageSensitivity(candidate.cfg,p.Sensitivity);
  }
  validateBundle(catalogue,name,candidate);
  return {reviewOnly:true,status:"DraftStaged",baseRevision:snapshot.revision,changed:canon(candidate)!==canon(base),draft:candidate};
}
