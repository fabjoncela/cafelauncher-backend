"use strict";
(() => {
  let grant=location.hash.slice(1), busy=false;
  history.replaceState(null,"","/profile-reset");
  const $=id=>document.getElementById(id);
  const status=text=>$("reset-status").textContent=text;
  if(!/^[A-Za-z0-9_-]{43}$/.test(grant)){grant="";status("Reset link is invalid or expired. Ask the administrator for a new link.");return;}
  $("reset-panel").hidden=false;
  status("Choose your new password.");
  const passwordField=$("reset-password"), confirmationField=$("reset-confirm"), showPasswords=$("reset-show-passwords");
  function updateVisibility(){
    passwordField.type=confirmationField.type=showPasswords.checked?"text":"password";
  }
  showPasswords.onchange=updateVisibility;
  $("reset-submit").onclick=async()=>{
    if(busy||!grant)return;
    const password=passwordField.value, confirmation=confirmationField.value;
    // Match the server's NFC password semantics without trimming, logging,
    // storing, or sending either field during local validation.
    const normalized=password.normalize("NFC");
    if(normalized!==confirmation.normalize("NFC")){status("Passwords do not match. Check both fields, or use Show passwords.");return;}
    if(Array.from(normalized).length<8){status("Password is too short. Use at least 8 characters.");return;}
    if(normalized.includes("\0")||/[\uD800-\uDFFF]/u.test(normalized)){
      status("Password contains unsupported characters.");return;
    }
    if(new TextEncoder().encode(normalized).length>256){status("Password is too long: maximum 256 UTF-8 bytes.");return;}
    if(!confirm("Set the new password and invalidate previous editor sessions?"))return;
    busy=true;$("reset-submit").disabled=true;passwordField.value="";confirmationField.value="";
    showPasswords.checked=false;updateVisibility();
    const submitted=grant;grant="";
    try{
      const response=await fetch("/v1/editor/reset",{method:"POST",credentials:"omit",cache:"no-store",headers:{"Content-Type":"application/json","X-Cafe-Reset-Intent":"reset-password"},body:JSON.stringify({grant:submitted,password})});
      const result=await response.json().catch(()=>({}));
      if(response.ok&&result.reset===true)status("Password changed. Open the profile editor and sign in.");
      else status("Reset was not confirmed. Ask the administrator for a new link.");
    }catch{status("Reset result is uncertain. Try signing in with the new password before requesting another link.");}
    finally{$("reset-panel").hidden=true;busy=false;}
  };
})();
