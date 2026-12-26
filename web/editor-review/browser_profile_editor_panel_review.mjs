// Source-review UI shell only. Not imported by the production web app.
// Caller supplies the already reviewed inert read/draft functions, never a transport.
const NUMERIC=Object.freeze({PointerSpeed:'Pointer speed',LogitechDPI:'Mouse DPI',Width:'Desktop width',Height:'Desktop height',RefreshHz:'Saved desktop refresh (Hz)',Vibrance:'Digital vibrance',Hue:'Hue',ScalingMode:'Scaling mode'});
const BOOLEAN=Object.freeze({DisableAcceleration:'Disable mouse acceleration',ApplyNvidia:'Apply NVIDIA settings',LaunchApps:'Launch apps',LaunchWebsiteEnabled:'Launch configured website'});
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const fail=code=>{throw new Error(code);};
function knownFields(catalogue){
  const numbers=Object.keys(catalogue.profileNumericRules),bools=catalogue.profileBooleanFields;
  if(numbers.length!==Object.keys(NUMERIC).length||numbers.some(k=>!own(NUMERIC,k))||bools.length!==Object.keys(BOOLEAN).length||bools.some(k=>!own(BOOLEAN,k)))fail('unsupported-catalogue');
}

export function mountProfileEditorPanelReview(root,{catalogue:reviewCatalogue,createEditor,projectRead}){
  const catalogue=JSON.parse(JSON.stringify(reviewCatalogue));
  // This review dependencies object carries no Save action, fetch, token or grant.
  knownFields(catalogue);
  const editor=createEditor(catalogue),doc=root.ownerDocument;
  const el=(name,text)=>{const x=doc.createElement(name);if(text!==undefined)x.textContent=text;return x;};
  const panel=el('section');panel.setAttribute('aria-label','Edit Profile review');
  const heading=el('h2','Edit Profile (review only)');
  const intro=el('p','Preview profile changes only. Nothing is saved or applied. CS2 settings and history are separate.');
  const status=el('p','Profile closed.');status.setAttribute('role','status');status.setAttribute('aria-live','polite');
  const form=el('div'),fields=el('fieldset'),legend=el('legend','Profile settings');
  form.setAttribute('role','group');form.setAttribute('aria-label','Profile draft controls');
  const previewButton=el('button','Preview changes');previewButton.type='button';
  const discardButton=el('button','Discard edits');discardButton.type='button';
  const result=el('section');result.setAttribute('aria-label','Draft preview');result.setAttribute('aria-live','polite');
  const resultHeading=el('h3','Preview only');const changes=el('ul');result.append(resultHeading,changes);result.hidden=true;
  fields.append(legend);form.append(fields,previewButton,discardButton);panel.append(heading,intro,status,form,result);root.append(panel);
  let request=null,phase='Closed',baseline=null,controls=new Map(),previewToken=null,disposed=false;
  const setStatus=text=>{status.textContent=text;};
  const invalidate=()=>{previewToken=null;changes.replaceChildren();result.hidden=true;};
  function clear(){baseline=null;controls=new Map();fields.replaceChildren(legend);fields.disabled=true;previewButton.disabled=true;discardButton.disabled=true;invalidate();}
  clear();
  const current=r=>!disposed&&r&&r===request;
  const requireCurrent=r=>{if(!current(r))fail('stale-panel');};
  function setBusy(value){panel.setAttribute('aria-busy',value?'true':'false');}
  function formChanged(){if(phase!=='Ready')return;invalidate();setStatus('Changes not previewed.');}
  function addField(name,label,kind,value){
    const wrap=el('label',label+' '),input=el('input');input.name=name;
    if(kind==='boolean'){input.type='checkbox';input.checked=value;}
    else {input.type='text';input.setAttribute('inputmode','numeric');input.value=String(value);}
    const changed=()=>{if(controls.get(name)?.input===input)formChanged();};
    input.addEventListener('input',changed);input.addEventListener('change',changed);
    wrap.append(input);fields.append(wrap);controls.set(name,{input,kind,label});
  }
  function renderReady(ready){
    clear();baseline=ready.fields.profile;
    for(const [name,label] of Object.entries(NUMERIC))addField(name,label,'number',baseline[name]);
    for(const [name,label] of Object.entries(BOOLEAN))addField(name,label,'boolean',baseline[name]);
    fields.disabled=false;previewButton.disabled=false;discardButton.disabled=false;
    setStatus('Profile '+ready.profileId+' - revision '+ready.baseRevision+' loaded. Preview only.');
  }
  function rows(){
    const out=[];
    for(const [field,control] of controls){
      const value=control.kind==='boolean'?control.input.checked:control.input.value;
      const original=control.kind==='boolean'?baseline[field]:String(baseline[field]);
      if(value!==original)out.push({section:'profile',field,value});
    }
    return out;
  }
  async function preview(){
    if(disposed||phase!=='Ready'||!baseline)fail('not-ready');
    const r=request,t=previewToken=Object.freeze({}),edited=rows();
    changes.replaceChildren();result.hidden=true;setStatus('Checking draft...');
    try{
      const staged=await editor.stageForm(r.ticket,JSON.stringify(edited));
      if(!current(r)||previewToken!==t)fail('stale-preview');
      for(const row of edited){
        const value=staged.fields.profile[row.field];
        const label=controls.get(row.field).label;
        changes.append(el('li',label+': '+String(value)));
      }
      if(!staged.changed)changes.append(el('li','No changes.'));
      result.hidden=false;setStatus('Draft preview ready. Nothing was saved or applied.');return staged;
    }catch(e){
      if(current(r)&&previewToken===t){invalidate();setStatus('Draft not valid. Correct the input values and preview again.');}
      throw e;
    }
  }
  function discard(){
    if(phase!=='Ready'||!baseline)return;
    for(const [field,control] of controls){
      if(control.kind==='boolean')control.input.checked=baseline[field];else control.input.value=String(baseline[field]);
    }
    invalidate();setStatus('Edits discarded. Preview only.');
  }
  function onPreview(){void preview().catch(()=>{});}
  previewButton.addEventListener('click',onPreview);discardButton.addEventListener('click',discard);
  function close(){request=null;phase='Closed';editor.close();clear();setBusy(false);setStatus('Profile closed.');}
  return Object.freeze({
    beginRead(profileId){
      if(disposed)fail('disposed-panel');close();
      const ticket=editor.beginLoad(profileId);request=Object.freeze({profileId,ticket});phase='Loading';setBusy(true);setStatus('Loading selected profile...');return request;
    },
    async completeRead(r,envelopeText){
      requireCurrent(r);if(phase!=='Loading')fail('not-loading');phase='Reading';
      try{
        const projected=await projectRead(catalogue,r.profileId,envelopeText);requireCurrent(r);
        const ready=await editor.acceptBundle(r.ticket,projected.snapshotText);requireCurrent(r);
        phase='Ready';renderReady(ready);setBusy(false);return ready;
      }catch(e){
        if(current(r)){phase='ReadRefused';editor.close();clear();setBusy(false);setStatus('Unable to load this profile. Select it again to try another read.');}
        throw e;
      }
    },
    preview,discard,close,
    state:()=>Object.freeze({phase,previewVisible:!result.hidden,reviewOnly:true}),
    dispose(){if(disposed)return;close();disposed=true;previewButton.removeEventListener('click',onPreview);discardButton.removeEventListener('click',discard);if(panel.parentNode===root)root.removeChild(panel);}
  });
}
