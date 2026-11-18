// Public-page interactions only. No parcel, evidence or account-profile requests.
(()=>{
  const root=document.documentElement,theme=document.getElementById('pageTheme'),media=matchMedia('(prefers-color-scheme: dark)'),menu=document.getElementById('menuToggle'),nav=document.getElementById('siteNav');
  function apply(){const choice=theme.value;root.dataset.theme=choice==='system'?(media.matches?'dark':'light'):choice;}
  theme.addEventListener('change',apply);media.addEventListener('change',()=>{if(theme.value==='system')apply();});apply();
  menu.addEventListener('click',()=>{const open=menu.getAttribute('aria-expanded')!=='true';menu.setAttribute('aria-expanded',String(open));nav.classList.toggle('open',open);});
  nav.querySelectorAll('a').forEach(link=>link.addEventListener('click',()=>{menu.setAttribute('aria-expanded','false');nav.classList.remove('open');}));
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&nav.classList.contains('open')){menu.setAttribute('aria-expanded','false');nav.classList.remove('open');menu.focus();}});
  fetch('/api/auth/options',{credentials:'omit',cache:'no-store',headers:{Accept:'application/json'}}).then(r=>r.ok?r.json():null).then(options=>{
    if(options?.signup===true){document.getElementById('registrationState').textContent='Verified-email registration is available. New accounts begin with viewer access; reviewer or administrator permissions require a trusted grant.';const answer=document.querySelectorAll('.faqItems details')[2].querySelector('p');answer.textContent='Choose Register to continue to managed, verified-email registration. New accounts begin as viewers. No National ID or KRA PIN is requested by this research portal.';}
  }).catch(()=>{});
})();
