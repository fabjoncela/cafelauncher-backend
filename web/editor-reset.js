"use strict";
(() => {
  let grant=location.hash.slice(1), busy=false;
  history.replaceState(null,"","/profile-reset");
  const $=id=>document.getElementById(id);
  const status=text=>$("reset-status").textContent=text;
  if(!/^[A-Za-z0-9_-]{43}$/.test(grant)){grant="";status("Reset link is invalid or expired. Ask the administrator for a new link.");return;}
  $("reset-panel").hidden=false;
  status("Choose your new password.");
  $("reset-submit").onclick=async()=>{
    if(busy||!grant)return;
    const password=$("reset-password").value, confirmation=$("reset-confirm").value;
    if(password!==confirmation||password.length<15){status("Enter matching passwords of at least 15 characters.");return;}
    if(!confirm("Set the new password and invalidate previous editor sessions?"))return;
    busy=true;$("reset-submit").disabled=true;$("reset-password").value="";$("reset-confirm").value="";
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
