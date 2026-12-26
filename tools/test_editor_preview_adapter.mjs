import assert from 'node:assert/strict';
import {mountEditorPreviewReview,readReviewEnvelope} from '../web/editor-review/editor-preview.mjs';
const origin=process.argv[2];
assert.match(origin,/^http:\/\/127\.0\.0\.1:[0-9]+$/);
globalThis.location={origin};
const realFetch=globalThis.fetch;
const calls=[];
let hold=null, changedRevision=false;
globalThis.fetch=async(path,opts)=>{
  assert.ok(path.startsWith('/')&&!path.startsWith('//'));
  assert.equal(opts.method,'GET');assert.equal(opts.credentials,'omit');assert.equal(opts.cache,'no-store');
  assert.equal(opts.redirect,'error');assert.equal(opts.mode,'same-origin');
  calls.push(path);
  if(hold&&path.includes('/bundle'))await hold;
  const response=await realFetch(origin+path,opts);
  if(changedRevision&&path==='/v1/profiles/FabMode/bundle'){
    changedRevision=false;
    const body=await response.json();body.revision+=1;
    const headers=new Headers(response.headers);
    headers.set('ETag','"FabMode-'+body.revision+'"');
    headers.set('X-Profile-Revision',String(body.revision));
    const synthetic=new Response(JSON.stringify(body),{status:200,headers});
    return {status:200,headers,body:synthetic.body,redirected:false,url:origin+path};
  }
  return response;
};
class Element {
  constructor(tag,doc){this.tagName=tag;this.ownerDocument=doc;this.parentNode=null;
    this.children=[];this.attributes={};this.listeners=new Map();this.hidden=false;this.disabled=false;
    this.value='';this.checked=false;this._text='';}
  set textContent(value){this.replaceChildren();this._text=String(value);}
  get textContent(){return this._text+this.children.map(c=>c.textContent).join('');}
  append(...children){for(const c of children){if(c.parentNode)c.parentNode.removeChild(c);this.children.push(c);c.parentNode=this;}}
  removeChild(c){const i=this.children.indexOf(c);assert(i>=0);this.children.splice(i,1);c.parentNode=null;}
  replaceChildren(...children){for(const child of [...this.children])this.removeChild(child);this._text='';this.append(...children);}
  setAttribute(k,v){this.attributes[k]=String(v);}
  addEventListener(n,fn){this.listeners.set(n,[...(this.listeners.get(n)||[]),fn]);}
  removeEventListener(n,fn){this.listeners.set(n,(this.listeners.get(n)||[]).filter(f=>f!==fn));}
  emit(n){for(const fn of this.listeners.get(n)||[])fn({type:n});}
}
const elements=new Map(),doc={hidden:false,createElement(t){return new Element(t,doc);},
  querySelector(id){return elements.get(id);},addEventListener(){}};
for(const [id,tag] of Object.entries({'#profile-select':'select','#editor-review-open':'button',
  '#editor-review-close':'button','#editor-review-status':'p','#editor-review-panels':'div',
  '#editor-review-profile':'div','#editor-review-cs2':'div'}))elements.set(id,doc.createElement(tag));
const get=id=>elements.get(id),picker=get('#profile-select'),area=get('#editor-review-panels');
const nodes=n=>[n,...n.children.flatMap(nodes)];
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
async function until(p){for(let i=0;i<100;i++){if(p())return;await sleep(25);}throw Error('fixture condition timed out');}
const ui=mountEditorPreviewReview(doc);
try{
  for(const name of ['ArliMode','BrileMode','ArmlMode','OliMode','Provmode']){
    picker.value=name;get('#editor-review-open').emit('click');
    await until(()=>!area.hidden);
    assert.match(get('#editor-review-status').textContent,new RegExp(name+' revision 1'));
    get('#editor-review-close').emit('click');assert(area.hidden);
  }
  calls.length=0;
  picker.value='FabMode';get('#editor-review-open').emit('click');
  await until(()=>!area.hidden);
  assert.match(get('#editor-review-status').textContent,/FabMode revision 2/);
  assert.deepEqual(calls,['/editor-review/shared-schema-v1.json','/v1/profiles/FabMode/bundle']);
  const gr=get('#editor-review-cs2'),pr=get('#editor-review-profile');
  assert.equal(nodes(pr).filter(n=>n.tagName==='input').length,12);
  assert.equal(nodes(gr).filter(n=>n.tagName==='input'||n.tagName==='select').length,21);
  assert.ok([...nodes(pr),...nodes(gr)].every(n=>n.tagName!=='form'&&!('href' in n.attributes)));
  const history=nodes(gr).find(n=>n.tagName==='button'&&n.textContent==='Load graphics history');
  history.emit('click');gr.emit('click'); // Reviewed child starts request, real DOM bubbles to adapter.
  await until(()=>gr.textContent.includes('current graphics last changed at revision 2'));
  assert.deepEqual(calls.slice(-3),['/v1/profiles/FabMode/bundle','/v1/graphics/FabMode/history?limit=3','/v1/profiles/FabMode/bundle']);
  const input=nodes(pr).find(n=>n.name==='PointerSpeed');
  input.value='11';input.emit('input');
  const preview=nodes(pr).find(n=>n.tagName==='button'&&n.textContent==='Preview changes');
  preview.emit('click');await until(()=>pr.textContent.includes('Draft preview ready'));
  changedRevision=true;
  history.emit('click');gr.emit('click');
  await until(()=>area.hidden);
  assert.match(get('#editor-review-status').textContent,/revision changed/i);
  assert.equal(calls.at(-1),'/v1/profiles/FabMode/bundle'); // A newer base prevents history request.
  const count=calls.length;get('#editor-review-close').emit('click');assert(area.hidden);assert.equal(calls.length,count);
  let release;hold=new Promise(r=>release=r);
  get('#editor-review-open').emit('click');await until(()=>calls.length>=count+2);
  picker.value='BrileMode';picker.emit('change');release();hold=null;
  await sleep(150);assert(area.hidden);assert.match(get('#editor-review-status').textContent,/selection changed/i);
  await assert.rejects(readReviewEnvelope('/v1/actions/session',new AbortController().signal,globalThis.fetch,origin),/read-route-refused/);
  await assert.rejects(readReviewEnvelope('/v1/profiles/FabMode/bundle',new AbortController().signal,
    async()=>({redirected:true,url:origin+'/v1/profiles/FabMode/bundle'}),origin),/read-route-refused/);
  const tooLarge=new Response(new Uint8Array(4*1024*1024+1));
  await assert.rejects(readReviewEnvelope('/v1/profiles/FabMode/bundle',new AbortController().signal,
    async()=>({redirected:false,url:origin+'/v1/profiles/FabMode/bundle',body:tooLarge.body}),origin),/read-unavailable/);
  assert.ok(calls.every(path=>!path.includes('/actions')));
  console.log('PASS: actual disposable GET through default-off adapter, correlated typed panels/history/preview, stale selection refusal, no action requests or Save.');
}finally{ui.dispose();globalThis.fetch=realFetch;}
