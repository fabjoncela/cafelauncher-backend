// Disarmed typed preview of the existing Cafe viewmodel parser semantics.
// Never executes input, produces CFG, imports a renderer, accesses a profile,
// stores anything or calls a network/action/Save interface.
const WS='[\\u0009-\\u000d\\u0020\\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]';
const trimPattern=new RegExp('^'+WS+'+|'+WS+'+$','g');
const trim=text=>text.replace(trimPattern,'');
const numeric=new RegExp('^'+WS+'*(viewmodel_(?:fov|offset_[xyz]))'+WS+'+(-?[0-9]+(?:\\.[0-9]+)?)'+WS+'*$','i');
const preset=new RegExp('^'+WS+'*viewmodel_presetpos'+WS+'+([012])'+WS+'*$','i');
const handed=new RegExp('^'+WS+'*cl_prefer_lefthanded'+WS+'+(true|false|0|1)'+WS+'*$','i');
const bind=new RegExp('^'+WS+'*bind'+WS+'+(?:"([a-z0-9_]{1,24})"|([a-z0-9_]{1,24}))'+WS+'+(?:"switchhands"|switchhands)'+WS+'*$','i');
const CUSTOM=['viewmodel_fov','viewmodel_offset_x','viewmodel_offset_y','viewmodel_offset_z'];
function fail(reason){throw new Error(reason);}
export function viewmodelPreviewReview(text){
    if(typeof text!=='string')fail('invalid-input');
    if(text.length>4096)fail('too-long');
    const convars={},binds={};
    let match;const convarCommands=[];
    for(const command of text.split(/[;\r\n]+/).filter(x=>trim(x)!=='')){
        if((match=bind.exec(command))){
            const key=(match[1]||match[2]).toUpperCase();
            if(Object.hasOwn(binds,key))fail('duplicate-bind');
            binds[key]={action:'switchhands'};
        }else convarCommands.push(command);
    }
    // Native scans all hand-switch binds first, then validates convars in
    // their original order. Preserve refusal precedence as well as values.
    for(const command of convarCommands){
        if((match=numeric.exec(command))){
            const name=match[1].toLowerCase(),value=match[2],number=Number(value);
            if(!Number.isFinite(number))fail('invalid-number');
            const min=name==='viewmodel_fov'?60:-2,max=name==='viewmodel_fov'?68:name==='viewmodel_offset_x'?2.5:2;
            if(number<min||number>max)fail('out-of-range');
            // Existing desktop parser preserves the numeric text and last
            // same-name value. Exact duplicates are not separate commands.
            convars[name]={kind:'set',value};
        }else if((match=preset.exec(command))){
            convars.viewmodel_presetpos={kind:'set',value:match[1]};
        }else if((match=handed.exec(command))){
            convars.cl_prefer_lefthanded={kind:'set',value:/^(?:1|true)$/i.test(match[1])?'true':'false'};
        }else fail('unsupported-command'); // intentionally never echo pasted text
    }
    if(!Object.keys(convars).length&&!Object.keys(binds).length)fail('empty');
    const custom=CUSTOM.some(name=>Object.hasOwn(convars,name)),selected=convars.viewmodel_presetpos?.value;
    if(['1','2'].includes(selected)&&custom)fail('preset-conflict');
    if(['1','2'].includes(selected))for(const name of CUSTOM)convars[name]={kind:'restore-default'};
    else if(custom&&selected===undefined)convars.viewmodel_presetpos={kind:'set',value:'0'};
    return {reviewOnly:true,convars,binds};
}
