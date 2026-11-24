// Auth0 owns new-account passwords and verification; the portal never collects them.
export function signInTarget(){const $=id=>document.getElementById(id);return !$('managedSignIn').hidden&&!$('existingAccount').open?$('managedSignIn'):$('username');}
export function setupAccountAccess(api){
  const $=id=>document.getElementById(id),tabs=[$('signInTab'),$('signUpTab')];
  function activate(index,focus=false){tabs.forEach((tab,i)=>{tab.setAttribute('aria-selected',String(i===index));tab.tabIndex=i===index?0:-1;tab.classList.toggle('active',i===index);});$('signInPane').hidden=index!==0;$('signUpPane').hidden=index!==1;const skip=document.querySelector('.skip');skip.href=index===0?'#'+signInTarget().id:'#signUpPane';skip.textContent=index===0?'Skip to sign in':'Skip to sign up';if(focus)tabs[index].focus();}
  tabs.forEach((tab,index)=>{tab.onclick=()=>activate(index);tab.onkeydown=e=>{let next;if(e.key==='ArrowRight'||e.key==='ArrowLeft')next=1-index;else if(e.key==='Home')next=0;else if(e.key==='End')next=1;else return;e.preventDefault();activate(next,true);};});
  $('togglePassword').onclick=()=>{const visible=$('password').type==='password';$('password').type=visible?'text':'password';$('togglePassword').textContent=visible?'Hide':'Show';$('togglePassword').setAttribute('aria-pressed',String(visible));$('togglePassword').setAttribute('aria-label',visible?'Hide password':'Show password');};
  if(location.pathname==='/register')activate(1);
  $('existingAccount').addEventListener('toggle',()=>{if($('signInTab').getAttribute('aria-selected')==='true')activate(0);});
  $('managedSignIn').onclick=()=>location.assign('/auth/login');$('managedSignUp').onclick=()=>location.assign('/auth/signup');
  const errors={email_verification_required:'Verify your email using the Auth0 message, then sign in again. No portal access was granted.',invalid_transaction:'This sign-in request expired or belongs to a different browser. Start sign in again.',authentication_failed:'Sign in was not completed. Verify your email and try again; contact the administrator if it continues.',configuration_required:'Managed sign in is awaiting the administrator’s Auth0 configuration.',logout_unconfirmed:'You are signed out of this application. Auth0 logout was not confirmed; your identity-provider session may still be active.'};
  const reason=new URL(location.href).searchParams.get('auth_error');
  function showManagedError(){if(errors[reason]){$('authProviderMessage').textContent=errors[reason];$('authProviderMessage').setAttribute('role','alert');}}
  api('/api/auth/options').then(options=>{
    const ready=options.managed_login===true;$('managedSignIn').hidden=!ready;$('managedSignUp').disabled=options.signup!==true;
    $('authProviderMessage').textContent=ready?'Sign in with your verified account. Existing research accounts can still use the form below.':'Use your existing research account to continue.';
    $('existingAccount').open=!ready;if($('signInTab').getAttribute('aria-selected')==='true')activate(0);
    $('signUpMessage').textContent=options.signup===true?'Continue to Auth0 for registration and email verification. Return after verifying your email, then sign in again. This page does not send email or SMS itself.':'Email registration is awaiting Auth0 setup. No account is created and no confirmation email or SMS is sent from this page.';
    showManagedError();
  }).catch(()=>{$('managedSignIn').hidden=true;$('managedSignUp').disabled=true;$('signUpMessage').textContent='Managed sign-up is not available yet. Existing research accounts can still sign in.';showManagedError();});
}
