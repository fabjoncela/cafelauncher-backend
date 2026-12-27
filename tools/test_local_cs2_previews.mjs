// Inert DOM fixture: all preview interaction must stay local and optional.
import assert from "node:assert/strict";
class Element {
  constructor(){this.value="";this.hidden=false;this.disabled=true;this.children=[];this.handlers={};this.textContent="";this.width=320;this.height=180;this.open=false;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  addEventListener(event,callback){this.handlers[event]=callback;}
  fire(event){this.handlers[event]?.();}
  getContext(kind){assert.equal(kind,"2d");return drawing;}
}
let rects=0,arcs=0;
const drawing={clearRect(){},fillRect(){rects++;},beginPath(){},moveTo(){},lineTo(){},stroke(){},rect(){rects++;},arc(){arcs++;}};
const elements=new Map();
const byId=id=>{if(!elements.has(id))elements.set(id,new Element());return elements.get(id);};
const text=id=>byId(id).children.map(c=>c.textContent).join(" ");
globalThis.document={getElementById:byId,createElement:()=>new Element()};
globalThis.window=new Element();
globalThis.fetch=()=>{throw Error("Preview must not request a network resource.");};
Object.defineProperty(globalThis,"localStorage",{get(){throw Error("No preview storage.");}});
Object.defineProperty(globalThis,"sessionStorage",{get(){throw Error("No preview session storage.");}});
await import("../web/editor-local-previews/local-cs2-previews.mjs");
const code=byId("local-crosshair-code"),cross=byId("local-crosshair-preview"),crossResult=byId("local-crosshair-result");
const vm=byId("local-viewmodel-text"),vmPreview=byId("local-viewmodel-preview"),vmResult=byId("local-viewmodel-result");
assert.equal(cross.disabled,false);assert.equal(vmPreview.disabled,false);assert.match(byId("local-previews-ready").textContent,/tools ready/);
code.value="CSvbPubOq37zTGqtsPTP5QTrp5CB4xFXiKRLfzJsm49ZRe";cross.fire("click");
assert.equal(crossResult.hidden,false);assert.equal(byId("local-crosshair-canvas").hidden,false);assert.match(text("local-crosshair-values"),/255, 0, 0, 255/);assert(rects>0);
code.value="CShaXdKBo9S7q5HVUqoW2JvcJodRzmSaGBFN7TTUr6OVPH";code.fire("input");assert.equal(crossResult.hidden,true);cross.fire("click");assert(arcs>0);
code.value="<unsafe>";code.fire("input");assert.equal(crossResult.hidden,true);cross.fire("click");assert.match(byId("local-crosshair-status").textContent,/Invalid or unsupported/);assert.equal(text("local-crosshair-values"),"");
vm.value="viewmodel_presetpos 1;bind V switchhands";vmPreview.fire("click");assert.equal(vmResult.hidden,false);assert.match(text("local-viewmodel-values"),/Restore default/);assert.match(text("local-viewmodel-values"),/Hand-switch key V/);
vm.value="exec <script>fixture-secret</script>";vm.fire("input");assert.equal(vmResult.hidden,true);vmPreview.fire("click");assert.match(byId("local-viewmodel-status").textContent,/Only supported/);assert(!byId("local-viewmodel-status").textContent.includes("fixture-secret"));
vm.value="viewmodel_fov 68";vmPreview.fire("click");assert.match(text("local-viewmodel-values"),/68/);byId("local-viewmodel-clear").fire("click");assert.equal(vm.value,"");assert.equal(vmResult.hidden,true);
code.value="example";vm.value="example";byId("local-cs2-previews").open=false;byId("local-cs2-previews").fire("toggle");assert.equal(code.value,"");assert.equal(vm.value,"");
code.value="example";vm.value="example";window.fire("pagehide");assert.equal(code.value,"");assert.equal(vm.value,"");
console.log("PASS: local preview UI state/clear/invalid/stale/approximate drawing; no request or persistence interface.");
