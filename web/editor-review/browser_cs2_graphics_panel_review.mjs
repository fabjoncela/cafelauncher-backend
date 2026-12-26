// Inert review-only CS2 editor/history panel. No actual transport or Save/Apply.
const GRAPHICS=Object.freeze(['Width','Height','RefreshHz','AspectRatioMode','Fullscreen','MSAASamples','ShadowQuality','DynamicShadows','TextureDetail','ShaderQuality','ParticleDetail','AmbientOcclusion','HDRDetail','NvidiaReflex','TextureFiltering','FSRDetail','VSync','CMAA']);
const own=(o,k)=>Object.prototype.hasOwnProperty.call(o,k);
const fail=reason=>{throw new Error(reason);};
export function mountCs2GraphicsPanelReview(root,{catalogue:reviewCatalogue,createEditor,projectRead,createHistory}){
  // Fixture-only known reviewed dependencies. Future production binds them
  // statically, never accepts user-injected callbacks or schemas.
  const catalogue=JSON.parse(JSON.stringify(reviewCatalogue));
  if(Object.keys(catalogue.graphicsRules).length!==GRAPHICS.length||GRAPHICS.some(k=>!own(catalogue.graphicsRules,k)))fail('unsupported-catalogue');
  const editor=createEditor(catalogue),history=createHistory(catalogue),doc=root.ownerDocument;
  const el=(name,text)=>{const n=doc.createElement(name);if(text!==undefined)n.textContent=text;return n;};
  const panel=el('section');panel.setAttribute('aria-label','CS2 Settings review');
  const heading=el('h2','CS2 Settings (review only)');
  const intro=el('p','Highest selects supported game refresh at Apply time. Exact requires a saved refresh value. This preview never saves or applies settings.');
  const status=el('p','Profile closed.');status.setAttribute('role','status');status.setAttribute('aria-live','polite');
  const fields=el('fieldset'),legend=el('legend','Current profile graphics draft');fields.append(legend);
  const previewCurrentButton=el('button','Preview CS2 changes');previewCurrentButton.type='button';
  const discardButton=el('button','Discard CS2 edits');discardButton.type='button';
  const historySection=el('section');historySection.setAttribute('aria-label','Graphics history');
  const historyTitle=el('h3','Graphics history'),historyStatus=el('p','Load the profile first.');historyStatus.setAttribute('role','status');historyStatus.setAttribute('aria-live','polite');
  const historyButton=el('button','Load graphics history');historyButton.type='button';
  const historyRows=el('ul');historySection.append(historyTitle,historyStatus,historyButton,historyRows);
  const previewSection=el('section');previewSection.setAttribute('aria-label','CS2 draft preview');previewSection.setAttribute('aria-live','polite');
  const previewTitle=el('h3','Preview only'),previewRows=el('ul');previewSection.append(previewTitle,previewRows);previewSection.hidden=true;
  panel.append(heading,intro,status,fields,previewCurrentButton,discardButton,historySection,previewSection);root.append(panel);
  let active=null,phase='Closed',snapshot=null,base=null,baseRevision=null,controls=new Map(),sensitivity=null,historyLoad=null,historyView=null,historyPhase='Closed',previewOp=null,disposed=false;
  const current=r=>!disposed&&r&&r===active;
  const currentHistory=r=>current(r?.owner)&&r===historyLoad;
  const invalidatePreview=()=>{previewOp=null;previewRows.replaceChildren();previewSection.hidden=true;};
  const message=text=>{status.textContent=text;};
  const setBusy=v=>panel.setAttribute('aria-busy',v?'true':'false');
  function clearHistory(text='No graphics history loaded.'){
    history.close();historyLoad=null;historyView=null;historyPhase='Closed';historyRows.replaceChildren();historyStatus.textContent=text;
  }
  function clearCurrent(){snapshot=null;base=null;baseRevision=null;controls=new Map();sensitivity=null;fields.replaceChildren(legend);fields.disabled=true;previewCurrentButton.disabled=true;discardButton.disabled=true;historyButton.disabled=true;invalidatePreview();clearHistory('Load the profile first.');}
  clearCurrent();
  function labelFor(name){
    if(name==='RefreshPolicy')return 'CS2 refresh policy';if(name==='ScalingMode')return 'CS2 scaling mode';
    if(name==='Width')return 'CS2 resolution width';if(name==='Height')return 'CS2 resolution height';if(name==='RefreshHz')return 'Saved CS2 refresh (Hz)';
    return catalogue.viewerSchema.fields[name]?.label??name;
  }
  function optionLabel(name,value){return catalogue.viewerSchema.fields[name]?.values?.[String(value)]??String(value);}
  function fieldChanged(){if(phase==='Ready'){invalidatePreview();message('CS2 edits not previewed.');}}
  function addControl(name,value,options){
    const label=el('label',labelFor(name)+' '),input=el(options?'select':'input');input.name=name;
    if(options){for(const v of options){const option=el('option',optionLabel(name,v));option.value=String(v);input.append(option);}}
    else{input.type='text';input.setAttribute('inputmode','numeric');}
    // Do not manufacture a missing optional refresh value.
    input.value=value===undefined?'':String(value);
    const changed=()=>{if(controls.get(name)===input)fieldChanged();};input.addEventListener('input',changed);input.addEventListener('change',changed);
    label.append(input);fields.append(label);controls.set(name,input);
  }
  function renderCurrent(ready){
    base=ready.fields.graphics;baseRevision=ready.baseRevision;
    addControl('RefreshPolicy',base.RefreshPolicy,['Highest','Exact']);addControl('ScalingMode',base.ScalingMode,[2,3,5]);
    for(const name of GRAPHICS){const rule=catalogue.graphicsRules[name];addControl(name,base[name],rule[0]==='enum'?rule[1]:null);}
    const label=el('label','New sensitivity (optional, existing CFG is not shown) '),input=el('input');input.name='Sensitivity';input.type='text';input.setAttribute('inputmode','decimal');input.value='';
    input.addEventListener('input',()=>{if(sensitivity===input)fieldChanged();});label.append(input);fields.append(label);sensitivity=input;
    fields.disabled=false;previewCurrentButton.disabled=false;discardButton.disabled=false;historyButton.disabled=false;
    message('Profile '+ready.profileId+' - current revision '+baseRevision+' loaded. Preview only.');
  }
  function getRows(){
    const rows=[];const add=(field)=>rows.push({section:'graphics',field,value:controls.get(field).value});
    const changed=name=>controls.get(name).value!==(base[name]===undefined?'':String(base[name]));
    // Explicitly stage both dimensions if either is changed. No numeric coercion.
    if(changed('Width')||changed('Height')){add('Width');add('Height');}
    for(const name of ['RefreshPolicy','ScalingMode',...GRAPHICS.filter(k=>k!=='Width'&&k!=='Height')])if(changed(name))add(name);
    if(sensitivity.value!=='')rows.push({section:'cfg',field:'Sensitivity',value:sensitivity.value});
    return rows;
  }
  function showCurrentPreview(staged,rows){
    previewTitle.textContent='Current profile draft preview - not saved or applied';
    for(const row of rows){const value=row.section==='cfg'?staged.sensitivityPreview:staged.fields.graphics[row.field];previewRows.append(el('li',(row.section==='cfg'?'New sensitivity':labelFor(row.field))+': '+String(value)));}
    if(!staged.changed)previewRows.append(el('li','No changes.'));
    previewSection.hidden=false;message('CS2 draft preview ready. Nothing was saved or applied.');
  }
  async function previewCurrent(){
    if(disposed||phase!=='Ready'||!base)fail('not-ready');
    const r=active,o=previewOp=Object.freeze({}),rows=getRows();previewRows.replaceChildren();previewSection.hidden=true;message('Checking CS2 draft...');
    try{
      const staged=await editor.stageForm(r.ticket,JSON.stringify(rows));
      if(!current(r)||previewOp!==o)fail('stale-preview');showCurrentPreview(staged,rows);return staged;
    }catch(e){if(current(r)&&previewOp===o){invalidatePreview();message('CS2 draft refused. Check the typed values, paired resolution and refresh policy.');}throw e;}
  }
  function discard(){
    if(phase!=='Ready'||!base)return;
    for(const [name,input] of controls)input.value=base[name]===undefined?'':String(base[name]);sensitivity.value='';invalidatePreview();message('CS2 edits discarded. Preview only.');
  }
  function renderHistory(view,load){
    historyRows.replaceChildren();historyStatus.textContent='Current profile revision '+view.baseRevision+'; current graphics last changed at revision '+view.graphicsHeadRevision+'.';
    for(const entry of view.entries){
      const row=el('li'),title=el('p',(entry.currentGraphics?'Current graphics - ':'Older graphics - ')+'revision '+entry.revision+' ('+entry.createdUtc+')');row.append(title);
      if(!entry.currentGraphics){
        const action=el('button','Preview historical revision '+entry.revision);action.type='button';action.disabled=!entry.canPreviewExact;
        action.addEventListener('click',()=>{if(currentHistory(load)&&entry.canPreviewExact)void previewHistorical(load,entry.revision).catch(()=>{});});row.append(action);
        if(!entry.canPreviewExact)row.append(el('p','Exact historical preview unavailable: this older preset omits a currently saved setting.'));
      }
      historyRows.append(row);
    }
  }
  async function previewHistorical(load,revision){
    if(!currentHistory(load)||historyPhase!=='Ready'||!historyView)fail('stale-history');
    const r=active,o=previewOp=Object.freeze({});previewRows.replaceChildren();previewSection.hidden=true;message('Checking exact historical preview...');
    try{
      const draft=await history.previewHistorical(historyView.ticket,r.profileId,snapshot,revision);
      if(!currentHistory(load)||previewOp!==o)fail('stale-preview');
      // Historical preview is separate. Current form values are intentionally untouched.
      previewTitle.textContent='Historical graphics revision '+draft.historicalRevision+' preview - not saved or applied';
      previewRows.append(el('li','Based on current profile revision '+draft.baseRevision+'. Current form edits are unchanged.'));
      for(const name of ['RefreshPolicy','ScalingMode',...GRAPHICS]){
        const value=name==='RefreshPolicy'||name==='ScalingMode'?draft.graphics[name]:draft.graphics.Settings[name];
        previewRows.append(el('li',labelFor(name)+': '+(value===undefined?'Not saved':String(value))));
      }
      previewSection.hidden=false;message('Exact historical preview ready. Nothing was saved or applied.');return draft;
    }catch(e){if(currentHistory(load)&&previewOp===o){invalidatePreview();message(e?.message==='restore-not-representable'?'Exact historical preview refused: a currently saved setting cannot be removed.':'Historical preview unavailable. Check current profile and history again.');}throw e;}
  }
  function close(){active=null;phase='Closed';editor.close();clearCurrent();setBusy(false);message('Profile closed.');}
  function beginHistoryRead(){
    if(disposed||phase!=='Ready'||!snapshot)fail('not-ready');clearHistory('Loading graphics history...');invalidatePreview();historyLoad=Object.freeze({owner:active});historyPhase='Loading';return historyLoad;
  }
  // The button starts only an inert correlated request. No fetch/provider exists.
  const onHistory=()=>{if(phase==='Ready')beginHistoryRead();};historyButton.addEventListener('click',onHistory);
  const onPreview=()=>{void previewCurrent().catch(()=>{});};previewCurrentButton.addEventListener('click',onPreview);discardButton.addEventListener('click',discard);
  return Object.freeze({
    beginRead(profileId){if(disposed)fail('disposed-panel');close();const ticket=editor.beginLoad(profileId);active=Object.freeze({profileId,ticket});phase='Loading';setBusy(true);message('Loading selected profile...');return active;},
    async completeRead(r,envelopeText){
      if(!current(r))fail('stale-panel');if(phase!=='Loading')fail('not-loading');phase='Reading';
      try{const projected=await projectRead(catalogue,r.profileId,envelopeText);if(!current(r))fail('stale-panel');const ready=await editor.acceptBundle(r.ticket,projected.snapshotText);if(!current(r))fail('stale-panel');snapshot=projected.snapshotText;phase='Ready';renderCurrent(ready);setBusy(false);historyStatus.textContent='Graphics history not loaded.';return ready;}
      catch(e){if(current(r)){phase='ReadRefused';editor.close();clearCurrent();setBusy(false);message('Unable to load current profile. Select again.');}throw e;}
    },
    beginHistoryRead,
    historyRequest:()=>historyPhase==='Loading'?historyLoad:null,
    async completeHistoryRead(load,envelopeText){
      if(!currentHistory(load))fail('stale-history');if(historyPhase!=='Loading')fail('not-loading');historyPhase='Reading';
      try{const view=await history.inspect(active.profileId,snapshot,envelopeText);if(!currentHistory(load))fail('stale-history');historyView=view;historyPhase='Ready';renderHistory(view,load);return view;}
      catch(e){if(currentHistory(load)){history.close();historyView=null;historyRows.replaceChildren();historyPhase='ReadRefused';invalidatePreview();historyStatus.textContent='Graphics history unavailable. Current profile remains loaded.';}throw e;}
    },
    previewCurrent,previewHistorical,discard,close,
    state:()=>Object.freeze({phase,historyPhase,previewVisible:!previewSection.hidden,reviewOnly:true}),
    dispose(){if(disposed)return;close();disposed=true;previewCurrentButton.removeEventListener('click',onPreview);discardButton.removeEventListener('click',discard);historyButton.removeEventListener('click',onHistory);if(panel.parentNode===root)root.removeChild(panel);}
  });
}
