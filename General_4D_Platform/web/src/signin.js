// Sign in, create an account (4 steps with phone confirmation) and reset a forgotten password. No framework, no build step.
(() => {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const O3 = window.O3 || {};
  const params = new URLSearchParams(location.search);
  const nxt = (() => { const n = params.get('next') || '/app/'; return n.startsWith('/') && !n.startsWith('//') ? n : '/app/'; })();

  // ---------------- language ----------------
  const SW = {
    skip: 'Ruka hadi kuingia', brandsub: 'Nyeri · Kisii · Kitale', kicker: 'Huduma ya taarifa za ardhi',
    introh: 'Kagua kumbukumbu za ardhi mwenyewe, kwa tarehe yoyote',
    lead: 'Akaunti moja inakuwezesha kutafuta vipande kwa nambari au KE-UPI, kuona jinsi kipande kilivyobadilika, kuwasilisha maombi ya upekuzi na mipaka, na kuyafuatilia hadi yakamilike.',
    f1h: 'Tafuta vipande na maeneo', f1: 'Kwa nambari ya kipande, bloku ya usajili, jina la mahali au KE-UPI.',
    f2h: 'Ona vipande kwa wakati', f2: 'Migawanyo na miunganiko kama ilivyokuwa halali kwa tarehe yoyote, na kama ilivyorekodiwa.',
    f3h: 'Wasilisha na fuatilia maombi', f3: 'Upekuzi rasmi, nakala za ramani na maswali ya mipaka, na taarifa kwa SMS.',
    f4h: 'Ripoti tatizo la mpaka', f4: 'Chora kwenye ramani; mpima ardhi analikagua na uamuzi unarekodiwa.',
    needh: 'Kufungua akaunti unahitaji', need1: 'nambari ya kitambulisho, kitambulisho cha mgeni au usajili wa biashara', need2: 'simu inayopokea SMS', need3: 'anwani ya barua pepe',
    research: 'Jukwaa la utafiti la usimamizi wa ardhi nchini Kenya. Si rejista rasmi ya ardhi, na matokeo yake si ushahidi wa kisheria wa umiliki.',
    tabin: 'Ingia', tabup: 'Fungua akaunti', inh: 'Ingia', problem: 'Kuna tatizo', inid: 'Nambari ya kitambulisho, simu au barua pepe', pw: 'Nenosiri',
    show: 'Onyesha', hide: 'Ficha', inbtn: 'Ingia', forgot: 'Umesahau nenosiri?', noacct: 'Mgeni hapa?', creatl: 'Fungua akaunti',
    uph: 'Fungua akaunti', s1: 'Aina ya akaunti', s2: 'Maelezo yako', s3: 'Thibitisha simu', s4: 'Nenosiri',
    whoh: 'Akaunti ni ya nani?', o1: 'Raia wa Kenya', o1h: 'Tumia nambari ya kitambulisho chako cha taifa.', o2: 'Mkazi wa kigeni', o2h: 'Tumia nambari ya cheti chako cha mgeni.',
    o3: 'Shirika', o3h: 'Kampuni, kampuni ya uwakili, chama au ofisi ya kaunti, kwa nambari yake ya usajili.', cont: 'Endelea',
    orgn: 'Jina lililosajiliwa la shirika', idn: 'Nambari ya kitambulisho', idnh: 'Nambari iliyo mbele ya kitambulisho chako, bila nafasi.',
    fn: 'Jina la kwanza', ln: 'Jina la mwisho', asid: 'Kama yalivyoandikwa kwenye kitambulisho.', by: 'Mwaka wa kuzaliwa', byh: 'Kwa mfano, 1988. Lazima uwe na miaka 18 au zaidi.',
    ph: 'Nambari ya simu', phh: 'Tutatuma msimbo wa tarakimu 6 kwa nambari hii. Kwa mfano, 0712 345 678.', em: 'Barua pepe', emh: 'Kwa risiti na taarifa kuhusu maombi yako.',
    sendcode: 'Tuma msimbo', back: 'Rudi', sent: 'Tumetuma msimbo wa tarakimu 6 kwa', valid: 'Unatumika kwa dakika 10.',
    testh: 'Hali ya majaribio', testp: 'Jukwaa hili la utafiti halijaunganishwa na huduma ya SMS, kwa hivyo msimbo unaonyeshwa hapa:',
    code: 'Msimbo', confirm: 'Thibitisha', resend: 'Tuma msimbo mpya', wrongnum: 'Badilisha nambari ya simu',
    newpw: 'Unda nenosiri', r1: 'Angalau herufi 10', r2: 'Herufi na angalau nambari moja', pw2: 'Andika nenosiri tena',
    profq: 'Mimi ni mtaalamu wa ardhi', profh: 'Ruhusa ya kitaalamu hutolewa baada ya msimamizi kukagua usajili wako. Hadi hapo unaweza kutumia akaunti kama mwananchi.',
    prof: 'Taaluma', none: 'Chagua taaluma', p1: 'Mpima ardhi aliyesajiliwa', p2: 'Wakili wa Mahakama Kuu', p3: 'Mthamini aliyesajiliwa', p4: 'Mpangaji miji aliyesajiliwa', p5: 'Afisa wa ardhi wa kaunti',
    regno: 'Nambari ya leseni au usajili', consent: 'Nimesoma', pn: 'ilani ya faragha',
    consent2: 'na ninakubali maelezo yangu yatumike kuendesha akaunti yangu, kama Sheria ya Ulinzi wa Data, 2019 inavyoruhusu.', create: 'Fungua akaunti',
    doneh: 'Akaunti yako iko tayari', donep: 'Ingia wakati wowote kwa nambari ya kitambulisho, simu au barua pepe na nenosiri lako.',
    profnote: 'Usajili wako wa kitaalamu umetumwa kwa msimamizi kukaguliwa.', enter: 'Endelea kwenye jukwaa',
    fgh: 'Weka nenosiri jipya', fgp: 'Andika nambari ya kitambulisho, simu au barua pepe ya akaunti yako. Tukiipata, tutatuma msimbo kwa simu iliyo kwenye akaunti.',
    backin: 'Rudi kuingia', newpw2: 'Nenosiri jipya', pwrule: 'Angalau herufi 10, zikiwa na herufi na angalau nambari moja.', setpw: 'Weka nenosiri jipya',
    fgdone: 'Nenosiri lako limebadilishwa', pnl: 'Ilani ya faragha', help: 'Msaada',
    foot: 'Jukwaa la utafiti la kadasta ya 4D na gazeti la majina kwa manispaa za Nyeri, Kisii na Kitale.',
    helph: 'Msaada kuhusu akaunti yako', h1q: 'Sikupokea msimbo', h1a: 'Hakikisha nambari ya simu ni sahihi na simu ina mtandao, kisha chagua “Tuma msimbo mpya”. Hadi misimbo mitatu inaweza kutumwa kwa ombi moja.',
    h2q: 'Akaunti yangu imefungwa', h2a: 'Baada ya manenosiri matano yasiyo sahihi akaunti hufungwa kwa dakika 15. Subiri, au weka nenosiri jipya.',
    h3q: 'Mtu mwingine amesajili nambari yangu ya kitambulisho', h3a: 'Weka nenosiri jipya kwa simu iliyo kwenye akaunti hiyo. Ikiwa si nambari yako, wasiliana na msimamizi wa jukwaa.',
    idres: 'Nambari ya cheti cha mgeni', idresh: 'Nambari iliyo kwenye cheti chako cha mgeni au cha kigeni.',
    idorg: 'Nambari ya usajili wa biashara', idorgh: 'Kwa mfano PVT-AB1234 au CPR/2015/123456.', fnorg: 'Jina la kwanza la msimamizi wa akaunti',
    sending: 'Inatuma…', wait: 'Tafadhali subiri…', codesent: 'Msimbo mpya umetumwa.', fgsent: 'Ikiwa tumeipata akaunti, tumetuma msimbo kwa',
    fgnone: 'Ikiwa akaunti ipo na ina nambari ya simu, msimbo umetumwa kwake.', signinfail: 'Maelezo ya kuingia si sahihi',
    e_ident: 'Andika nambari ya kitambulisho, simu au barua pepe', e_pw: 'Andika nenosiri lako', e_pw2: 'Manenosiri hayafanani', e_code: 'Andika msimbo wa tarakimu 6',
    closed: 'Akaunti mpya hufunguliwa na msimamizi wa jukwaa hili.'
  };
  const EN = {};
  $$('[data-t]').forEach((el) => { EN[el.dataset.t] = el.textContent; });
  Object.assign(EN, { hide: 'Hide', idres: 'Alien or foreign certificate number', idresh: 'The number on your alien or foreign certificate.',
    idorg: 'Business registration number', idorgh: 'For example PVT-AB1234 or CPR/2015/123456.', fnorg: 'First name of the person managing the account',
    sending: 'Sending…', wait: 'Please wait…', codesent: 'A new code has been sent.', fgsent: 'If we found the account, we sent a code to',
    fgnone: 'If the account exists and has a mobile number, a code has been sent to it.', signinfail: 'The sign-in details are not right',
    e_ident: 'Enter your ID number, mobile number or e-mail', e_pw: 'Enter your password', e_pw2: 'The passwords do not match', e_code: 'Enter the 6-digit code',
    closed: 'New accounts on this platform are opened by the administrator.' });
  const SW_ERR = [   // server messages, translated when Kiswahili is chosen
    [/6 to 9 digits/, 'Andika tarakimu 6 hadi 9 za kitambulisho chako'], [/alien or foreign certificate/, 'Andika nambari ya cheti chako cha mgeni'],
    [/registration number, for example/, 'Andika nambari ya usajili, kwa mfano PVT-AB1234'], [/registered name/, 'Andika jina lililosajiliwa la shirika'],
    [/first name as it/, 'Andika jina lako la kwanza kama lilivyo kwenye kitambulisho'], [/last name as it/, 'Andika jina lako la mwisho kama lilivyo kwenye kitambulisho'],
    [/year of birth/, 'Andika mwaka wako wa kuzaliwa, kwa mfano 1988'], [/18 or older/, 'Lazima uwe na miaka 18 au zaidi'], [/mobile number like/, 'Andika nambari ya simu kama 0712 345 678'],
    [/e-mail address like/, 'Andika barua pepe kama jina@mfano.com'], [/already exists for this number/, 'Akaunti tayari ipo kwa nambari hii; ingia au weka nenosiri jipya'],
    [/number is already linked/, 'Nambari hii tayari imeunganishwa na akaunti'], [/e-mail address is already linked/, 'Barua pepe hii tayari imeunganishwa na akaunti'],
    [/code is not right/, 'Msimbo si sahihi'], [/at least 10 characters/, 'Tumia angalau herufi 10'], [/letters and at least one number/, 'Tumia herufi na angalau nambari moja'],
    [/privacy notice/, 'Unahitaji kukubali ilani ya faragha ili kufungua akaunti'], [/practising or registration/, 'Andika nambari ya leseni au usajili'],
    [/expired/, 'Msimbo umepitwa na wakati; omba mpya'], [/too many/i, 'Majaribio mengi mno; jaribu tena baadaye'], [/sign-in details/, 'Maelezo ya kuingia si sahihi'],
    [/locked/, 'Akaunti imefungwa kwa muda baada ya majaribio mengi; jaribu tena baada ya dakika 15']];
  let lang = (() => { try { return localStorage.getItem('o3lang') || (navigator.language || '').startsWith('sw') ? (localStorage.getItem('o3lang') || 'sw') : 'en'; } catch { return 'en'; } })();
  const t = (k) => (lang === 'sw' ? SW[k] : EN[k]) || EN[k] || k;
  const cap = (m) => (m ? m.charAt(0).toUpperCase() + m.slice(1) : m);
  const tr = (msg) => { if (lang !== 'sw' || !msg) return cap(msg); for (const [re, s] of SW_ERR) if (re.test(msg)) return s; return cap(msg); };
  function setLang(l) {
    lang = l; try { localStorage.setItem('o3lang', l); } catch { /* private mode */ }
    document.documentElement.lang = l;
    $$('[data-t]').forEach((el) => { const s = t(el.dataset.t); if (s) el.textContent = s; });
    $$('.lang button').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.lang === l)));
    $$('.show').forEach((b) => { b.textContent = $('#' + b.getAttribute('aria-controls')).type === 'password' ? t('show') : t('hide'); });
    idLabels();
  }
  $$('.lang button').forEach((b) => (b.onclick = () => setLang(b.dataset.lang)));

  // ---------------- helpers ----------------
  async function post(url, body) {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), credentials: 'same-origin' });
    let d = {}; try { d = await r.json(); } catch { /* empty */ }
    if (!r.ok) { const e = new Error(typeof d.detail === 'string' ? d.detail : 'Something went wrong. Try again.'); e.errors = d.errors || null; e.status = r.status; throw e; }
    return d;
  }
  function clearErrors(scope) {
    $$('.field', scope).forEach((f) => { f.classList.remove('bad'); const e = $('.err', f); if (e) e.textContent = ''; const i = $('input,select', f); if (i) i.removeAttribute('aria-invalid'); });
    const s = $('.summary', scope.closest('.view')); if (s) { s.hidden = true; $('ul', s).innerHTML = ''; }
  }
  function showErrors(form, errors, general) {
    const view = form.closest('.view'), s = $('.summary', view), ul = $('ul', s); ul.innerHTML = '';
    Object.entries(errors || {}).forEach(([name, msg]) => {
      const input = form.elements[name] || $('#' + name, view); const f = input && input.closest('.field');
      const text = tr(msg); const li = document.createElement('li'); const a = document.createElement('a');
      a.href = '#' + (input ? input.id : ''); a.textContent = text; a.onclick = (e) => { e.preventDefault(); if (input) input.focus(); }; li.append(a); ul.append(li);
      if (f) { f.classList.add('bad'); const e = $('.err', f); if (e) { e.textContent = text; if (!e.id) e.id = input.id + '-e'; input.setAttribute('aria-describedby', e.id); } input.setAttribute('aria-invalid', 'true'); }
    });
    if (general) { const li = document.createElement('li'); li.textContent = tr(general); ul.append(li); }
    s.hidden = false; s.focus();
  }
  function busy(form, on) { const b = $('button[type=submit]', form); if (b) { b.disabled = on; if (on) { b.dataset.label = b.textContent; b.textContent = t('wait'); } else if (b.dataset.label) b.textContent = b.dataset.label; } }
  $$('.show').forEach((b) => (b.onclick = () => { const i = $('#' + b.getAttribute('aria-controls')); i.type = i.type === 'password' ? 'text' : 'password'; b.textContent = i.type === 'password' ? t('show') : t('hide'); }));

  // ---------------- views and tabs ----------------
  function view(name) {
    $('#v-in').hidden = name !== 'in'; $('#v-up').hidden = name !== 'up'; $('#v-fg').hidden = name !== 'fg';
    $('#t-in').setAttribute('aria-selected', String(name === 'in')); $('#t-up').setAttribute('aria-selected', String(name === 'up'));
  }
  $('#t-in').onclick = () => { view('in'); $('#in-id').focus(); };
  $('#t-up').onclick = () => { view('up'); step(cur || 1); };
  $('#go-up').onclick = (e) => { e.preventDefault(); $('#t-up').click(); };
  $('#go-forgot').onclick = (e) => { e.preventDefault(); view('fg'); $('#g1').hidden = false; $('#g2').hidden = true; $('#fg-done').hidden = true; $('#fg-id').value = $('#in-id').value; $('#fg-id').focus(); };
  $('#fg-back').onclick = $('#fg-signin').onclick = () => { view('in'); $('#in-id').focus(); };
  $('#t-up').addEventListener('keydown', (e) => { if (e.key === 'ArrowLeft') $('#t-in').focus(); });
  $('#t-in').addEventListener('keydown', (e) => { if (e.key === 'ArrowRight') $('#t-up').focus(); });
  $('#helpl').onclick = (e) => { e.preventDefault(); const h = $('#help'); h.hidden = !h.hidden; if (!h.hidden) h.scrollIntoView({ behavior: 'smooth' }); };
  if (!O3.openSignup) { $('#t-up').hidden = true; $('#noacct').textContent = t('closed'); $('.tabs').style.gridTemplateColumns = '1fr'; }

  // ---------------- sign in ----------------
  async function signIn(identifier, password) {
    const d = await post('/api/auth/login', { username: identifier, password });
    await fetch('/api/auth/cookie', { method: 'POST', headers: { Authorization: 'Bearer ' + d.access_token } });
    try { sessionStorage.setItem('tok', d.access_token); sessionStorage.setItem('role', d.role); sessionStorage.setItem('name', d.display_name); } catch { /* private mode */ }
    location.href = nxt;
  }
  $('#f-in').onsubmit = async (ev) => {
    ev.preventDefault(); const f = ev.target; clearErrors(f);
    const id = f.identifier.value.trim(), pw = f.password.value, e = {};
    if (!id) e.identifier = t('e_ident'); if (!pw) e.password = t('e_pw');
    if (Object.keys(e).length) return showErrors(f, e);
    busy(f, true);
    try { await signIn(id, pw); } catch (x) { busy(f, false); showErrors(f, { password: x.status === 401 ? t('signinfail') : x.message }); f.password.value = ''; }
  };

  // ---------------- create an account ----------------
  let cur = 1, ver = null, reg = {};
  function step(n) {
    cur = n; $$('.step').forEach((s) => (s.hidden = Number(s.dataset.step) !== n)); $('#done').hidden = true;
    $$('.steps li').forEach((li) => { const k = Number(li.dataset.step); li.classList.toggle('on', k === n); li.classList.toggle('past', k < n); if (k === n) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current'); });
    $('.steps').hidden = false;
    const first = $(`.step[data-step="${n}"] input:not([type=hidden]):not([tabindex="-1"])`); if (first && n > 1) first.focus();
  }
  function kind() { return $('input[name=account_type]:checked').value; }
  function idLabels() {
    const k = kind(); document.body.classList.toggle('is-org', k === 'organisation');
    const L = { individual: ['idn', 'idnh'], resident: ['idres', 'idresh'], organisation: ['idorg', 'idorgh'] }[k];
    $('#id-label').textContent = t(L[0]); $('#id-hint').textContent = t(L[1]);
    $('#id_number').inputMode = k === 'organisation' ? 'text' : 'numeric';
    $('#fn-label').textContent = k === 'organisation' ? t('fnorg') : t('fn');
  }
  $$('input[name=account_type]').forEach((r) => (r.onchange = idLabels));
  $('#f1').onsubmit = (ev) => { ev.preventDefault(); idLabels(); step(2); };
  $('.back', $('#f2')).onclick = () => step(1);
  $('#f2').onsubmit = async (ev) => {
    ev.preventDefault(); const f = ev.target; clearErrors(f);
    reg = { account_type: kind(), id_number: f.id_number.value, first_name: f.first_name.value, last_name: f.last_name.value,
      birth_year: f.birth_year.value ? Number(f.birth_year.value) : null, org_name: f.org_name.value, phone: f.phone.value, email: f.email.value, website: f.website.value, lang };
    busy(f, true);
    try {
      const d = await post('/api/register/start', reg); ver = d.ver_id;
      $('#masked').textContent = d.phone_masked; showTest('#testcode', '#tc', d.test_code); $('#code').value = ''; step(3);
    } catch (x) { showErrors(f, x.errors, x.errors ? null : x.message); } finally { busy(f, false); }
  };
  function showTest(box, code, value) { const b = $(box); if (value && O3.testMode) { $(code).textContent = value; b.hidden = false; } else b.hidden = true; }
  $('#f3').onsubmit = async (ev) => {
    ev.preventDefault(); const f = ev.target; clearErrors(f); const code = f.code.value.replace(/\D/g, '');
    if (code.length !== 6) return showErrors(f, { code: t('e_code') });
    busy(f, true);
    try { await post('/api/register/verify', { ver_id: ver, code }); step(4); } catch (x) { showErrors(f, x.errors, x.errors ? null : x.message); } finally { busy(f, false); }
  };
  $('#resend').onclick = async () => {
    const f = $('#f3'); clearErrors(f);
    try { const d = await post('/api/register/resend', { ver_id: ver }); showTest('#testcode', '#tc', d.test_code); $('.err', f).textContent = ''; const s = $('.summary', f.closest('.view')); s.hidden = true;
      const n = $('.lead2', f); n.dataset.ok = '1'; $('#code').value = ''; $('#code').focus(); $('#code').setAttribute('placeholder', ''); alertLive(t('codesent')); }
    catch (x) { showErrors(f, null, x.message); }
  };
  $('#wrongnum').onclick = (e) => { e.preventDefault(); step(2); $('#phone').focus(); };
  const live = document.createElement('div'); live.className = 'hp'; live.setAttribute('aria-live', 'polite'); document.body.append(live);
  function alertLive(m) { live.textContent = ''; setTimeout(() => { live.textContent = m; }, 50); }
  const pwRules = () => { const v = $('#password').value; $('[data-rule=len]').classList.toggle('ok', v.length >= 10); $('[data-rule=mix]').classList.toggle('ok', /[A-Za-z]/.test(v) && /\d/.test(v)); };
  $('#password').addEventListener('input', pwRules);
  $('#f4').onsubmit = async (ev) => {
    ev.preventDefault(); const f = ev.target; clearErrors(f);
    if (f.password.value !== f.password2.value) return showErrors(f, { password2: t('e_pw2') });
    busy(f, true);
    try {
      const d = await post('/api/register/complete', { ver_id: ver, password: f.password.value, consent: f.consent.checked,
        profession: f.profession.value, profession_reg_no: f.profession_reg_no.value });
      $$('.step').forEach((s) => (s.hidden = true)); $('.steps').hidden = true; $('#profnote').hidden = !d.profession_pending;
      const done = $('#done'); done.hidden = false; done.focus();
      $('#enter').onclick = async () => { $('#enter').disabled = true; try { await signIn(reg.email.trim(), f.password.value); } catch (x) { $('#enter').disabled = false; view('in'); } };
    } catch (x) {
      if (x.status === 410) { showErrors(f, null, x.message); setTimeout(() => step(2), 2500); }
      else showErrors(f, x.errors, x.errors ? null : x.message);
    } finally { busy(f, false); }
  };

  // ---------------- forgotten password ----------------
  let fver = null;
  $('#g1').onsubmit = async (ev) => {
    ev.preventDefault(); const f = ev.target; clearErrors(f);
    if (!f.identifier.value.trim()) return showErrors(f, { identifier: t('e_ident') });
    busy(f, true);
    try {
      const d = await post('/api/password/forgot', { identifier: f.identifier.value.trim(), lang }); fver = d.ver_id;
      $('#fg-sent').textContent = d.phone_masked ? `${t('fgsent')} ${d.phone_masked}.` : t('fgnone');
      showTest('#fg-test', '#fg-tc', d.test_code); f.hidden = true; $('#g2').hidden = false; $('#fg-code').focus();
    } catch (x) { showErrors(f, null, x.message); } finally { busy(f, false); }
  };
  $('#g2').onsubmit = async (ev) => {
    ev.preventDefault(); const f = ev.target; clearErrors(f);
    const code = f.code.value.replace(/\D/g, ''); if (code.length !== 6) return showErrors(f, { code: t('e_code') });
    busy(f, true);
    try { await post('/api/password/reset', { ver_id: fver, code, new_password: f.new_password.value }); f.hidden = true; const d = $('#fg-done'); d.hidden = false; d.focus(); }
    catch (x) { showErrors(f, x.errors, x.errors ? null : x.message); } finally { busy(f, false); }
  };

  // ---------------- start ----------------
  setLang(lang === 'sw' ? 'sw' : 'en');
  const route = () => { if (location.hash === '#create' && O3.openSignup) $('#t-up').click(); else if (location.hash === '#forgot') $('#go-forgot').click(); };
  window.addEventListener('hashchange', route); route();
})();
