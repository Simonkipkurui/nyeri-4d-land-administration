'use strict';
(() => {
 const $=id=>document.getElementById(id);
 const views=new Set(['map','eo','evidence','gazetteer','review','methodology']);
 const params=new URL(location.href).searchParams,view=params.get('view');
 const study=params.get('study'),nextParams=new URLSearchParams();if(views.has(view))nextParams.set('view',view);if(['nyeri','kisii'].includes(study))nextParams.set('study',study);const workspace='/workspace'+(nextParams.size?'?'+nextParams:'');
 function closeRegister(){if($('registerMenuPanel')){$('registerMenuPanel').hidden=true;$('registerToggle').setAttribute('aria-expanded','false');}}
 if($('registerToggle')){
  $('registerToggle').onclick=()=>{const opened=$('registerMenuPanel').hidden;$('registerMenuPanel').hidden=!opened;$('registerToggle').setAttribute('aria-expanded',String(opened));};
  $('registerToggle').onkeydown=e=>{if(e.key==='ArrowDown'){e.preventDefault();$('registerMenuPanel').hidden=false;$('registerToggle').setAttribute('aria-expanded','true');$('registerMenuPanel').querySelector('a').focus();}};
  document.addEventListener('click',e=>{if(!$('registerToggle').parentElement.contains(e.target))closeRegister();});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('registerMenuPanel').hidden){closeRegister();$('registerToggle').focus();}});
 }
 if($('mobileToggle'))$('mobileToggle').onclick=()=>{const opened=!$('mainNav').classList.contains('open');$('mainNav').classList.toggle('open',opened);$('mobileToggle').setAttribute('aria-expanded',String(opened));};
 if($('helpButton')){$('helpButton').onclick=()=>$('helpDialog').showModal();$('closeHelp').onclick=()=>$('helpDialog').close();}
 if(document.body.dataset.page==='register'){
  const company=params.get('type')==='company';$('accountTitle').textContent=company?'Create an organisation account':'Create an individual account';document.title=(company?'Organisation':'Individual')+' registration status | 4D Land Administration';
  $('companyFields').hidden=!company;$('individualFields').hidden=company;$('otherRegistration').href='/register?type='+(company?'individual':'company');$('otherRegistration').textContent=company?'Individual account':'Organisation account';
 }
 if(document.body.dataset.page!=='signin')return;
 let submitted=false;
 async function request(path,options={}){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),25000);
  try{
   const response=await fetch(path,{credentials:'same-origin',referrerPolicy:'same-origin',cache:'no-store',...options,signal:controller.signal});
   const payload=await response.json().catch(()=>null);
   if(!response.ok){const error=new Error(response.status===401?'Sign-in was not accepted. Check your platform username and password.':response.status===429?'Too many attempts. Wait before trying again.':'The platform service is unavailable or the request was not accepted. Try again after it starts.');error.status=response.status;throw error;}
   if(!payload||typeof payload!=='object')throw new Error('The service returned an unexpected response.');return payload;
  }finally{clearTimeout(timer);}
 }
 const reasons={expired:'Your platform session expired. Sign in again to access private records.',logout_unconfirmed:'The local workspace was closed, but server sign-out could not be confirmed. Retry sign-out before sharing this browser or device.'};
 const reason=params.get('reason');if(reasons[reason]){$('sessionNotice').hidden=false;$('sessionNotice').textContent=reasons[reason];}
 $('retrySignout').hidden=reason!=='logout_unconfirmed';
 $('showPassword').onclick=()=>{const show=$('loginPassword').type==='password';$('loginPassword').type=show?'text':'password';$('showPassword').textContent=show?'Hide':'Show';$('showPassword').setAttribute('aria-pressed',String(show));$('showPassword').setAttribute('aria-label',show?'Hide password':'Show password');};
 $('loginForm').onsubmit=async event=>{
  event.preventDefault();if($('loginSubmit').disabled)return;submitted=true;
  const username=$('loginUsername').value.trim(),password=$('loginPassword').value;
  $('loginPassword').value='';$('loginSubmit').disabled=true;$('loginMessage').textContent='Signing in…';
  try{const result=await request('/api/login',{method:'POST',headers:{'Content-Type':'application/json','Accept':'application/json'},body:JSON.stringify({username,password})});if(!result.user||!result.csrf_token)throw new Error('The session was not confirmed.');location.assign(workspace);}
  catch(error){$('loginMessage').textContent=error.name==='AbortError'?'The sign-in request timed out. Free hosting may be waking up; try again shortly.':error.message;$('loginPassword').focus();}
  finally{$('loginSubmit').disabled=false;}
 };
 $('retrySignout').onclick=async()=>{const button=$('retrySignout');button.disabled=true;try{const me=await request('/api/me');if(me.user){if(!me.csrf_token)throw new Error('Sign-out token unavailable.');await request('/api/logout',{method:'POST',headers:{'X-CSRF-Token':me.csrf_token,'Accept':'application/json'}});}location.assign('/');}catch{$('sessionNotice').textContent='Server sign-out is still unconfirmed. Closing the browser may retain access. Do not share this browser profile until sign-out succeeds or you clear the cookies and site data for this application in browser settings.';}finally{button.disabled=false;}};
 if(reason!=='logout_unconfirmed')request('/api/me').then(me=>{if(me.user&&!submitted)location.replace(workspace);}).catch(()=>{if(!submitted){$('sessionNotice').hidden=false;$('sessionNotice').textContent='The service may be waking up. Existing account holders can try sign-in again shortly.';}});
})();
