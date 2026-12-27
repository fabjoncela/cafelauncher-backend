// Independent local-only tools. No profile/session access, network request,
// storage, CFG output, Save or Runner action. Static vendored modules only.
import {crosshairPreviewReview} from "./browser_crosshair_preview_review.mjs";
import {viewmodelPreviewReview} from "./browser_viewmodel_preview_review.mjs";

const byId=id=>document.getElementById(id);
const panel=byId("local-cs2-previews");
const cross={input:byId("local-crosshair-code"),preview:byId("local-crosshair-preview"),clear:byId("local-crosshair-clear"),status:byId("local-crosshair-status"),result:byId("local-crosshair-result"),canvas:byId("local-crosshair-canvas"),values:byId("local-crosshair-values"),warnings:byId("local-crosshair-warnings")};
const view={input:byId("local-viewmodel-text"),preview:byId("local-viewmodel-preview"),clear:byId("local-viewmodel-clear"),status:byId("local-viewmodel-status"),result:byId("local-viewmodel-result"),values:byId("local-viewmodel-values")};

function addValue(list,label,value){
  const dt=document.createElement("dt"),dd=document.createElement("dd");
  dt.textContent=label;dd.textContent=String(value);list.append(dt,dd);
}
function resetCross(clearInput=false){
  if(clearInput)cross.input.value="";
  cross.result.hidden=true;cross.values.replaceChildren();cross.warnings.replaceChildren();
  const ctx=cross.canvas.getContext("2d");
  if(ctx)ctx.clearRect(0,0,cross.canvas.width,cross.canvas.height);
  cross.status.textContent=clearInput?"No preview yet.":"Input changed. Preview again.";
}
function resetView(clearInput=false){
  if(clearInput)view.input.value="";
  view.result.hidden=true;view.values.replaceChildren();
  view.status.textContent=clearInput?"No preview yet.":"Input changed. Preview again.";
}
function rgba([r,g,b,a]){return `rgba(${r},${g},${b},${a/255})`;}
function drawApproximate(model){
  const canvas=cross.canvas,ctx=canvas.getContext("2d");
  if(!ctx)return false;
  const w=canvas.width,h=canvas.height,cx=w/2,cy=h/2;
  ctx.clearRect(0,0,w,h);ctx.fillStyle="#2a2e36";ctx.fillRect(0,0,w,h);
  const extent=model.Style===9?Math.max(1,Math.max(1,model.Gap)+model.Thickness+2):Math.max(1,Math.abs(model.Gap)+model.Length+model.Thickness+2);
  const fit=Math.min(w,h)*0.34/extent,res=1080/model.SourceHeight;
  const scale=Math.max(.05,Math.min(6,fit/res)*res);
  const width=Math.max(1,model.Thickness*scale),gap=Math.max(0,model.Gap*scale),length=Math.max(0,model.Length*scale);
  const outline=model.Outline?Math.max(1,scale*.75):0;
  function stroke(shape){
    if(outline){ctx.strokeStyle=rgba(model.OutlineColor);ctx.lineWidth=width+2*outline;shape();}
    ctx.strokeStyle=rgba(model.Color);ctx.lineWidth=width;shape();
  }
  function line(x1,y1,x2,y2){ctx.beginPath();ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke();}
  if(model.Style===9){
    // A bounded geometric quadrant illustration, not the native shader/raster.
    const radius=Math.max(1,Math.max(1,model.Gap)*scale+width/2),half=model.QuadrantSize*Math.PI/4;
    if(half>0)stroke(()=>{for(let i=0;i<4;i++){const center=Math.PI/4+i*Math.PI/2;ctx.beginPath();ctx.arc(cx,cy,radius,center-half,center+half);ctx.stroke();}});
  }else if([1,3,8].includes(model.Style)){
    const radius=Math.max(width/2+1,(model.Gap+model.Length+model.Thickness/2)*scale);
    stroke(()=>{ctx.beginPath();if(model.Style===8)ctx.rect(cx-radius,cy-radius,2*radius,2*radius);else ctx.arc(cx,cy,radius,0,Math.PI*2);ctx.stroke();});
  }else if(model.Style!==6&&length>0){
    stroke(()=>{line(cx+gap,cy,cx+gap+length,cy);line(cx-gap,cy,cx-gap-length,cy);line(cx,cy+gap,cx,cy+gap+length);if(!model.TShape)line(cx,cy-gap,cx,cy-gap-length);});
  }
  if(model.Dot||model.Style===6){
    if(outline){ctx.fillStyle=rgba(model.OutlineColor);ctx.fillRect(cx-width/2-outline,cy-width/2-outline,width+2*outline,width+2*outline);}
    ctx.fillStyle=rgba(model.Color);ctx.fillRect(cx-width/2,cy-width/2,width,width);
  }
  return true;
}
function showCross(){
  resetCross();
  try{
    const result=crosshairPreviewReview(cross.input.value);
    const {decoded,preview}=result;
    addValue(cross.values,"Format",decoded.Format);
    if(preview.status==="ready"){
      const model=preview.model;
      cross.canvas.hidden=!drawApproximate(model);
      addValue(cross.values,"Style",model.Style);addValue(cross.values,"Length",model.Length);
      addValue(cross.values,"Gap",model.Gap);addValue(cross.values,"Thickness",model.Thickness);
      addValue(cross.values,"Source height",model.SourceHeight);addValue(cross.values,"Color (RGBA)",model.Color.join(", "));
      addValue(cross.values,"Outline",model.Outline?"On":"Off");addValue(cross.values,"Dot",model.Dot?"On":"Off");
      addValue(cross.values,"T shape",model.TShape?"On":"Off");
      for(const text of model.Warnings){const li=document.createElement("li");li.textContent=text;cross.warnings.append(li);}
      cross.status.textContent="Preview ready. Nothing was saved or applied.";
    }else{
      cross.canvas.hidden=true;cross.status.textContent="Code decoded, but a diagram is unavailable. "+preview.reason;
    }
    for(const text of decoded.Warnings){const li=document.createElement("li");li.textContent=text;cross.warnings.append(li);}
    cross.result.hidden=false;
  }catch{
    // The decoder accepts only a share code, but never display arbitrary input
    // or unknown exception text. Failure leaves no stale visual.
    cross.status.textContent="Invalid or unsupported share code. Check the complete code and try again.";
  }
}
const reasons={"invalid-input":"Enter supported settings.","too-long":"Use at most 4096 characters.","duplicate-bind":"The same hand-switch key appears twice.","invalid-number":"A numeric value is invalid.","out-of-range":"A numeric value is outside the supported range.","unsupported-command":"Only supported viewmodel settings and hand-switch binds are accepted.","empty":"Enter at least one supported setting or bind.","preset-conflict":"A built-in preset cannot be combined with custom FOV or offsets."};
function showView(){
  resetView();
  try{
    const result=viewmodelPreviewReview(view.input.value);
    for(const [key,value] of Object.entries(result.convars))addValue(view.values,key,value.kind==="restore-default"?"Restore default":value.value);
    for(const [key,value] of Object.entries(result.binds))addValue(view.values,"Hand-switch key "+key,value.action);
    view.result.hidden=false;
    view.status.textContent="Preview ready. Nothing was saved or applied.";
  }catch(error){view.status.textContent=Object.hasOwn(reasons,error?.message)?reasons[error.message]:"Preview unavailable.";}
}
cross.input.addEventListener("input",()=>resetCross());
view.input.addEventListener("input",()=>resetView());
cross.preview.addEventListener("click",showCross);
view.preview.addEventListener("click",showView);
cross.clear.addEventListener("click",()=>resetCross(true));
view.clear.addEventListener("click",()=>resetView(true));
panel.addEventListener("toggle",()=>{if(!panel.open){resetCross(true);resetView(true);}});
window.addEventListener("pagehide",()=>{resetCross(true);resetView(true);});
for(const button of [cross.preview,cross.clear,view.preview,view.clear])button.disabled=false;
resetCross(true);resetView(true);
byId("local-previews-ready").textContent="Local preview tools ready. No profile data is used.";
