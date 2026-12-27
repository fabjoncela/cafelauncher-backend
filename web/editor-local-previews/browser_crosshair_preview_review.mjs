// Review-only pure adapter for Cafe's existing Windows crosshair decoder.
// No DOM, network, storage, CFG generation, profile/session/action or save API.
// The output describes approximate preview inputs, not actual game pixels.
const ALPHABET='ABCDEFGHJKLMNOPQRSTUVWXYZabcdefhijkmnopqrstuvwxyz23456789';
const FORMAT_ERROR='Enter a CS:GO/older CS2 code (CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx) or current CS2 code (CS plus 44 characters).';
function fail(message){throw new Error(message);}
function decimal(value){return String(value);}
function integer(value){return String(value);}
function flag(value){return value?'1':'0';}
function cap(value,max){return Math.min(value,max);}
function word(b,i){return b[i]|(b[i+1]<<8);}
function dword(b,i){return (b[i]|(b[i+1]<<8)|(b[i+2]<<16)|(b[i+3]<<24))>>>0;}
function clamp(value,min,max){return Math.max(min,Math.min(max,value));}

export function decodeCrosshairReview(input){
    // Deliberately bound raw browser text before decoding. A native legacy
    // caller can trim arbitrary surrounding whitespace; browser review cannot.
    if(typeof input!=='string'||input.length>128)fail(FORMAT_ERROR);
    // WinPS 5.1 String.Trim uses .NET Char.IsWhiteSpace, not ECMAScript
    // trim (which also removes BOM, but does not remove NEL).
    const code=input.replace(/^[\u0009-\u000d\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\u0009-\u000d\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/g,'');
    let digits,count,legacy;
    if(/^CSGO(?:-[A-Za-z0-9]{5}){5}$/i.test(code)){
        legacy=true;digits=code.slice(5).replaceAll('-','');count=18;
    }else if(/^CS[A-Zabcdefghijkmnopqrstuvwxyz23456789]{44}$/i.test(code)){
        legacy=false;digits=code.slice(2);count=32;
    }else fail(FORMAT_ERROR);
    let number=0n,place=1n;
    for(const digit of digits){
        const index=ALPHABET.indexOf(digit);
        if(index<0)fail('The share code contains a character that is not allowed.');
        number+=place*BigInt(index);place*=57n;
    }
    if(number>=(1n<<BigInt(count*8)))fail('The share code value is too large for its format.');
    const b=new Uint8Array(count);
    for(let i=count-1;i>=0;i--){b[i]=Number(number&255n);number>>=8n;}
    if((b.slice(1).reduce((sum,x)=>sum+x,0)&255)!==b[0])fail('The share code checksum is invalid. Check that it was copied completely.');
    const Values={},Warnings=[];
    const assign=(name,value)=>{Values[name]=integer(value);};
    const colors=(names,offset)=>{for(let i=0;i<names.length;i++)assign(names[i],b[offset+i]);};
    const rgb=['cl_crosshaircolor_r','cl_crosshaircolor_g','cl_crosshaircolor_b'];
    if(legacy&&b[1]===1){
        const u=b[8],v=b[10],w=b[11],x=b[13];
        Values.cl_crosshair_gap=decimal((b[2]>=128?b[2]-256:b[2])/10);
        Values.cl_crosshair_drawoutline=flag(v&8);
        Values.cl_crosshair_dynamic_maxdist_splitratio=decimal(((w>>>4)&15)/10);
        Values.cl_crosshair_dynamic_splitalpha_innermod=decimal(((v>>>4)&15)/10);
        Values.cl_crosshair_dynamic_splitalpha_outermod=decimal((w&15)/10);
        assign('cl_crosshair_dynamic_splitdist',u&7);
        Values.cl_crosshair_recoil=flag(u&128);Values.cl_crosshair_t=flag(x&128);
        Values.cl_crosshair_thickness=decimal(b[12]/10);
        assign('cl_crosshaircolor_a',x&64?b[7]:255);colors(rgb,4);
        Values.cl_crosshairdot=flag(x&16);
        Values.cl_crosshair_length=decimal(b[14]/10);
        assign('cl_crosshairstyle',(x&15)>>>1);
        if(x&32)Warnings.push('This old code enabled weapon-dependent gap. CS2 has no matching setting; only the stored gap value can be imported.');
        if(b[9]!==0)Warnings.push('This old code also stores a separate fixed-crosshair gap that has no direct current CS2 equivalent.');
        if(b[3]>0)Warnings.push('This old code has an outline-thickness value with no current CS2 equivalent.');
        if((v&7)!==5)Warnings.push('This old code uses a palette color mode. Its stored RGB channels will be imported because current CS2 uses RGB color controls.');
        Warnings.push('This oldest code has no source-resolution field. Its old size and gap units may not match current pixel sizing exactly.');
        Warnings.push('This code predates current CS2 style numbering; its style value is carried over as-is.');
    }else if(legacy&&(b[1]===3||b[1]===4)){
        const bits=dword(b,10),outline=b[1]===4?(bits>>>28)&3:(b[2]&32?1:0);
        assign('cl_crosshair_drawoutline',cap(outline,2));
        Values.cl_crosshair_dynamic_maxdist_splitratio=decimal(((bits>>>16)&127)/100);
        Values.cl_crosshair_dynamic_splitalpha_innermod=decimal(((bits>>>7)&31)/20);
        Values.cl_crosshair_dynamic_splitalpha_outermod=decimal((((bits>>>12)&15)+6)/20);
        assign('cl_crosshair_dynamic_splitdist',bits&127);
        assign('cl_crosshair_dynamic_spread_limit',b[9]);assign('cl_crosshair_gap',b[7]);assign('cl_crosshair_length',b[8]);
        Values.cl_crosshair_recoil=flag(b[2]&16);assign('cl_crosshair_screen_height',word(b,14));Values.cl_crosshair_t=flag(b[2]&128);
        assign('cl_crosshair_thickness',(bits>>>23)&31);assign('cl_crosshaircolor_a',b[6]);colors(rgb,3);
        Values.cl_crosshairdot=flag(b[2]&64);assign('cl_crosshairstyle',b[2]&15);
        if(word(b,14)===0)Warnings.push('The share code contains no source-resolution value; current CS2 may reject its sizing information.');
    }else if(legacy){
        fail('Unsupported legacy share-code version '+b[1]+'.');
    }else{
        if(b[1]!==1)fail('Unsupported current CS2 share-code version '+b[1]+'.');
        const height=word(b,2);
        if(height===0)fail('The current CS2 share code has an invalid zero screen height.');
        const bits=dword(b,18),rawGap=word(b,14);
        assign('cl_crosshair_drawoutline',cap(b[13]>>>6,2));
        Values.cl_crosshair_dynamic_maxdist_splitratio=decimal(cap((bits>>>21)&127,100)/100);
        Values.cl_crosshair_dynamic_splitalpha_innermod=decimal(cap((bits>>>7)&127,100)/100);
        Values.cl_crosshair_dynamic_splitalpha_outermod=decimal((cap((bits>>>14)&127,70)+30)/100);
        assign('cl_crosshair_dynamic_splitdist',bits&127);assign('cl_crosshair_dynamic_spread_limit',b[17]);
        assign('cl_crosshair_gap',clamp(rawGap>=32768?rawGap-65536:rawGap,-3840,3840));assign('cl_crosshair_length',b[16]);
        Values.cl_crosshair_recoil=flag(b[4]&32);assign('cl_crosshair_screen_height',Math.max(height,240));Values.cl_crosshair_t=flag(b[4]&128);
        assign('cl_crosshair_thickness',cap(b[13]&63,32));colors(rgb,5);assign('cl_crosshaircolor_a',b[8]);
        colors(['cl_crosshairoutline_r','cl_crosshairoutline_g','cl_crosshairoutline_b','cl_crosshairoutline_a'],9);
        Values.cl_crosshairdot=flag(b[4]&64);assign('cl_crosshairstyle',cap(b[4]&31,9));
        Values.cl_ironsight_dot_scale=decimal(cap(b[22]+10,200)/100);Values.cl_ironsight_usecrosshaircolor=flag((bits>>>28)&1);
    }
    return {Format:legacy?'legacy-v'+b[1]:'cs2-v1',Values,Warnings};
}

function modelForDecoded(values){
    const Warnings=[];
    const has=name=>Object.hasOwn(values,name);
    function number(name,min,max,required=true,fallback=0,integerOnly=false){
        if(!has(name)){
            if(required)fail('The decoded crosshair is missing '+name+'.');
            return fallback;
        }
        // Only canonical decimal strings produced by the pure decoder reach here.
        const raw=values[name],n=Number(raw);
        if(typeof raw!=='string'||!/^[-]?[0-9]+(?:\.[0-9]+)?$/.test(raw)||!Number.isFinite(n)||n<min||n>max||(integerOnly&&!Number.isInteger(n)))fail('The decoded crosshair has an invalid '+name+' value.');
        return n;
    }
    function boolean(name){
        if(!has(name))return true;
        if(values[name]==='1')return true;
        if(values[name]==='0')return false;
        fail('The decoded crosshair has an invalid '+name+' value.');
    }
    const Length=number('cl_crosshair_length',0,255),Gap=number('cl_crosshair_gap',-3840,3840),Thickness=number('cl_crosshair_thickness',0,32);
    const Style=number('cl_crosshairstyle',0,9,true,0,true),outline=number('cl_crosshair_drawoutline',0,2,true,0,true);
    const color=(kind,required)=>['r','g','b','a'].map(key=>number(kind+'_'+key,0,255,required,key==='a'?255:0,true));
    const Color=color('cl_crosshaircolor',true),OutlineColor=color('cl_crosshairoutline',false);
    const SourceHeight=number('cl_crosshair_screen_height',240,7680,false,1080,true),QuadrantSize=number('cl_crosshair_dynamic_maxdist_splitratio',0,1,[7,9].includes(Style),1);
    if(!has('cl_crosshair_screen_height'))Warnings.push('The share code has no source resolution; the preview uses a 1080p reference scale.');
    if(outline===2)Warnings.push('Half outlines are shown as full outlines in this preview.');
    if(Gap<0)Warnings.push('Negative gaps overlap crosshair parts; the preview approximates this overlap.');
    return {Length,Gap,Thickness,Style,Outline:outline>0,Color,OutlineColor,Dot:boolean('cl_crosshairdot'),TShape:boolean('cl_crosshair_t'),SourceHeight,QuadrantSize,Warnings};
}

// No arbitrary external decoded values or commands admitted. Decode/preview
// can disagree: a valid legacy code may lack usable source sizing.
export function crosshairPreviewReview(input){
    const decoded=decodeCrosshairReview(input);
    let preview;
    try{preview={status:'ready',model:modelForDecoded(decoded.Values)};}
    catch(e){preview={status:'unavailable',reason:e.message};}
    return {reviewOnly:true,decoded,preview};
}
