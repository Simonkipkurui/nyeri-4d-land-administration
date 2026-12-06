// Additions drawn from comparable platforms (docs/O3_ADDITIONS.md): EO discrepancy flags and their review route, RIM scans
// (IIIF, georeferenced overlay), plan restrictions (ISO 19152-5), non-formal claims (STDM), sketch maps, research extracts
// (W3C Verifiable Credentials), national addresses and an API key for the reconciliation service.
import ImageLayer from 'ol/layer/Image.js';
import Static from 'ol/source/ImageStatic.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import { Style, Stroke, Fill } from 'ol/style.js';
import { toLonLat } from 'ol/proj.js';

let C = null;
const $ = (s) => document.querySelector(s);
const STR = {
  en: { t_review: 'Review', t_check: 'Check a plan', flaghead: 'EO discrepancy flag', flagnone: 'No change flag from the Objective 2 image screen.', route_registrar_review: 'Registrar review (general boundary)',
    route_survey_verification: 'Professional survey verification (fixed boundary)', route_type_assessment: 'Boundary type to be assessed first', changed: 'Changed pixels',
    images: 'Image dates', flagnote: 'A flag asks for review. It is not a legal change and reviewing it never changes the registered parcel.', reshead: 'Plan restrictions (ISO 19152-5)',
    resnone: 'None in the loaded plans.', sheethead: 'Source RIM sheet scan', sheetnone: 'No scan of this sheet has been uploaded.', overlay: 'Overlay the scan', hide: 'Hide the scan',
    claimhead: 'Non-formal claims', claimnone: 'No claim recorded on this parcel.', addrhead: 'National address', exthead: 'Research extract', extbtn: 'Issue a research extract',
    extnote: 'Signed and checkable by anyone with the code (web, USSD option 6 or SMS VERIFY). Not an official search.', print: 'Print', verify: 'Check',
    lclaim: 'Record a land claim (unregistered, customary or seasonal)', tenure: 'Kind of claim', partytype: 'Claimant', recur: 'When it recurs (seasonal use)', evtype: 'Evidence', evref: 'Evidence reference',
    sendclaim: 'Record the claim', claimgeom: 'The claim uses the shape drawn or the aligned sketch; otherwise the selected parcel point.', sketchhead: 'Sketch instead of drawing',
    sketchhelp: 'Draw the plot as you remember it (click the corners), close it, then match two or three corners to the map: click a corner in the sketch, then the same place on the map.',
    close: 'Close the shape', clear: 'Start again', align: 'Fit the sketch to the map', match: 'Now click the same place on the map', apihead: 'API key for OpenRefine (reconciliation)',
    apinew: 'Create a key', apirevoke: 'Revoke my keys' },
  sw: { t_review: 'Ukaguzi', t_check: 'Kagua ramani', flaghead: 'Alama ya tofauti (picha za setilaiti)', flagnone: 'Hakuna alama ya mabadiliko kutoka uchunguzi wa picha wa Lengo la Pili.',
    route_registrar_review: 'Ukaguzi wa msajili (mpaka wa jumla)', route_survey_verification: 'Uthibitisho wa upimaji wa kitaalamu (mpaka maalum)', route_type_assessment: 'Aina ya mpaka itathminiwe kwanza',
    changed: 'Pikseli zilizobadilika', images: 'Tarehe za picha', flagnote: 'Alama inaomba ukaguzi. Si badiliko la kisheria na ukaguzi wake haubadilishi kipande kilichosajiliwa.',
    reshead: 'Vikwazo vya mipango (ISO 19152-5)', resnone: 'Hakuna katika mipango iliyopakiwa.', sheethead: 'Nakala ya ramani ya RIM', sheetnone: 'Hakuna nakala ya ramani hii iliyopakiwa.',
    overlay: 'Weka nakala juu ya ramani', hide: 'Ficha nakala', claimhead: 'Madai yasiyo rasmi', claimnone: 'Hakuna dai lililorekodiwa kwenye kipande hiki.', addrhead: 'Anwani ya kitaifa',
    exthead: 'Nakala ya utafiti', extbtn: 'Toa nakala ya utafiti', extnote: 'Imetiwa sahihi na inaweza kukaguliwa na yeyote mwenye msimbo (wavuti, USSD chaguo 6 au SMS THIBITISHA). Si upekuzi rasmi.',
    print: 'Chapisha', verify: 'Kagua', lclaim: 'Rekodi dai la ardhi (lisilosajiliwa, la kimila au la msimu)', tenure: 'Aina ya dai', partytype: 'Mdai', recur: 'Linarudi lini (matumizi ya msimu)',
    evtype: 'Ushahidi', evref: 'Kumbukumbu ya ushahidi', sendclaim: 'Rekodi dai', claimgeom: 'Dai linatumia umbo lililochorwa au mchoro uliolinganishwa; vinginevyo kituo cha kipande kilichochaguliwa.',
    sketchhead: 'Chora kwa mkono badala yake', sketchhelp: 'Chora shamba unavyolikumbuka (bofya pembe), lifunge, kisha linganisha pembe mbili au tatu na ramani: bofya pembe kwenye mchoro, kisha mahali hapo hapo kwenye ramani.',
    close: 'Funga umbo', clear: 'Anza upya', align: 'Linganisha mchoro na ramani', match: 'Sasa bofya mahali hapo hapo kwenye ramani', apihead: 'Ufunguo wa API wa OpenRefine', apinew: 'Unda ufunguo', apirevoke: 'Futa funguo zangu' },
};
const s = (k) => (STR[C.getLang()] || STR.en)[k] ?? STR.en[k] ?? k;
const esc = (x) => String(x ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const pct = (v) => (v == null ? '–' : `${Math.round(v * 100)}%`);
const staff = () => ['surveyor', 'registrar', 'admin'].includes(C.state.role);
const reg = () => ['registrar', 'admin'].includes(C.state.role);

// ---------------- map layers ----------------
const FLAGCOL = { registrar_review: '#e08214', survey_verification: '#2166ac', type_assessment: '#7b3294' };
const flagSrc = new VectorSource();
const flagLayer = new VectorLayer({ source: flagSrc, visible: false, properties: { title: 'EO discrepancy flags (Objective 2)', group: 'over' },
  style: (f) => new Style({ stroke: new Stroke({ color: f.get('status') === 'open' ? (FLAGCOL[f.get('route')] || '#555') : '#8a8a8a', width: 2.2 }),
    fill: new Fill({ color: f.get('status') === 'open' ? 'rgba(224,130,20,0.18)' : 'rgba(140,140,140,0.10)' }) }) });
const planSrc = new VectorSource();
const planLayer = new VectorLayer({ source: planSrc, visible: false, properties: { title: 'Plan units and reserves (ISO 19152-5)', group: 'over' },
  style: new Style({ stroke: new Stroke({ color: '#b2182b', width: 1.6, lineDash: [4, 3] }), fill: new Fill({ color: 'rgba(178,24,43,0.12)' }) }) });
let rimLayer = null;

async function loadFlags() {
  try {
    const town = $('#town').value;
    const r = await C.api(`/oapi/collections/discrepancyflags/items?limit=1000&filter=${encodeURIComponent(`town = '${town}'`)}`);
    flagSrc.clear(); flagSrc.addFeatures(C.gj.readFeatures(r));
  } catch { /* not signed in yet */ }
}
async function loadPlans() {
  try { const r = await C.api('/oapi/collections/planunits/items?limit=2000'); planSrc.clear(); planSrc.addFeatures(C.gj.readFeatures(r)); } catch { /* ignore */ }
}
async function overlaySheet(sheetId, btn) {
  const iid = sheetId.replace(/\//g, '~');
  if (rimLayer && rimLayer.get('sheet') === sheetId && rimLayer.getVisible()) { rimLayer.setVisible(false); if (btn) btn.textContent = s('overlay'); C.layerPanel(); return; }
  const m = await C.api(`/api/rim/sheets/${encodeURIComponent(iid)}/overlay.json?max=2048`);
  const blob = await fetch(m.url, { headers: C.state.token ? { Authorization: 'Bearer ' + C.state.token } : {} }).then((r) => r.blob());
  const src = new Static({ url: URL.createObjectURL(blob), imageExtent: m.extent, projection: 'EPSG:3857' });
  if (!rimLayer) { rimLayer = new ImageLayer({ opacity: 0.75, properties: { title: 'RIM sheet scan', group: 'over' } }); C.map.getLayers().insertAt(C.map.getLayers().getArray().indexOf(C.L.parcels), rimLayer); C.L.rimscan = rimLayer; }   // under the parcel outlines
  rimLayer.setSource(src); rimLayer.set('sheet', sheetId); rimLayer.setVisible(true);
  C.map.getView().fit(m.extent, { padding: [40, 40, 40, 40], duration: 300 });
  if (btn) btn.textContent = s('hide');
  C.layerPanel(); C.status(`${sheetId}: ${m.method.replace('_', ' ')}${m.rms_m ? `, RMS ${m.rms_m.toFixed(2)} m` : ''}; reprojection fit ${m.reprojection_fit_max_m} m`);
}

// ---------------- parcel panel ----------------
export async function parcelSections(f) {
  if (!f || f.class !== 'parcel') return;
  const fid = encodeURIComponent(f.feature_id);
  const get = (p) => C.api(p).catch(() => null);
  const [fl, rs, sh, cl, ad] = await Promise.all([get(`/api/parcels/${fid}/flags`), get(`/api/parcels/${fid}/restrictions?on=${$('#valid').value}`),
    get(`/api/parcels/${fid}/sheets`), get(`/api/parcels/${fid}/claims`), get(`/api/parcels/${fid}/addresses`)]);
  if (!C.state.selected || C.state.selected.feature_id !== f.feature_id) return;
  let h = '';
  if (fl) {
    h += `<h2>${s('flaghead')}</h2>`;
    h += fl.flags.length ? fl.flags.map((x) => `<table><tr><th scope="row">Route</th><td>${esc(s('route_' + x.route))}</td></tr><tr><th scope="row">${C.t('status')}</th><td><span class="pill ${esc(x.status)}">${esc(x.status.replace(/_/g, ' '))}</span></td></tr>
      <tr><th scope="row">${s('changed')}</th><td>${pct(x.signal.changed_fraction)} of ${esc(x.signal.valid_pixels)} pixels (NDVI change ${esc((x.signal.mean_ndvi_change ?? 0).toFixed(2))})</td></tr>
      <tr><th scope="row">${s('images')}</th><td>${esc(x.epochs.first_dates.join(', '))} → ${esc(x.epochs.second_dates.join(', '))} <a href="${esc(x.stac[0])}" target="_blank">STAC</a></td></tr>
      ${x.decision_note ? `<tr><th scope="row">Decision</th><td>${esc(x.decision_note)}${x.evidence_ref ? ' · ' + esc(x.evidence_ref) : ''}</td></tr>` : ''}</table>`).join('') + `<p class="small">${s('flagnote')}</p>` : `<p class="small">${s('flagnone')}</p>`;
  }
  if (rs) h += `<h2>${s('reshead')}</h2>` + (rs.restrictions.length ? `<ul>${rs.restrictions.map((x) => `<li>${esc(x.label)} — ${esc(x.restriction_text)} <span class="small">(${esc(x.plan_title)}, ${pct(x.overlap_share)} of the parcel)</span></li>`).join('')}</ul>`
    : `<p class="small">${esc(rs.note || s('resnone'))}</p>`);
  if (sh) h += `<h2>${s('sheethead')}</h2>` + (sh.length ? sh.map((x) => `<p>${esc(x.title)} <button class="secondary" data-rim="${esc(x.sheet_id)}">${s('overlay')}</button>
      <br><span class="small">${esc(x.method.replace('_', ' '))}${x.rms_m ? ', RMS ' + x.rms_m.toFixed(2) + ' m' : ''} · <a href="/iiif/3/${esc(x.sheet_id.replace(/\//g, '~'))}/manifest.json" target="_blank">IIIF manifest</a>
      · <a href="/iiif/3/${esc(x.sheet_id.replace(/\//g, '~'))}/georef.json" target="_blank">Georeference Annotation</a></span></p>`).join('') : `<p class="small">${s('sheetnone')}</p>`);
  if (cl) h += `<h2>${s('claimhead')}</h2>` + (cl.claims.length ? `<ul>${cl.claims.map((x) => `<li>${esc(x.n)} × ${esc(x.tenure_type.replace(/_/g, ' '))} (${esc(x.evidence_level)}, ${esc(x.status)})</li>`).join('')}</ul>` : `<p class="small">${s('claimnone')}</p>`);
  if (ad) h += `<h2>${s('addrhead')}</h2>` + (ad.addresses.length ? `<ul>${ad.addresses.map((x) => `<li>${esc(x.full_address)} <span class="small">(${esc(x.address_id)})</span></li>`).join('')}</ul>` : `<p class="small">${esc(ad.note || '')}</p>`);
  if (C.state.token) h += `<h2>${s('exthead')}</h2><p><button id="extbtn">${s('extbtn')}</button></p><div id="extout"></div><p class="small">${s('extnote')}</p>`;
  const box = document.createElement('div'); box.id = 'addbox'; box.innerHTML = h; $('#info').appendChild(box);
  box.querySelectorAll('[data-rim]').forEach((b) => b.onclick = () => overlaySheet(b.dataset.rim, b).catch((e) => C.status(e.message)));
  const eb = $('#extbtn');
  if (eb) eb.onclick = async () => {
    try {
      const r = await C.api('/api/extracts', { method: 'POST', body: JSON.stringify({ feature_id: f.feature_id }) });
      $('#extout').innerHTML = `<p><b>${esc(r.code)}</b> · <a href="/api/extracts/${esc(r.code)}/print" target="_blank" id="extprint">${s('print')}</a> · <a href="/verify/${esc(r.code)}" target="_blank">${s('verify')}</a></p>`;
      // the printable page needs the sign-in token: open it through fetch when there is no session cookie
      $('#extprint').onclick = async (e) => { e.preventDefault(); const t = await fetch(`/api/extracts/${r.code}/print`, { headers: { Authorization: 'Bearer ' + C.state.token } }).then((x) => x.text());
        const w = window.open('', '_blank'); if (w) { w.document.write(t); w.document.close(); } };
    } catch (err) { C.status(err.message); }
  };
}

// ---------------- review tab (surveyors and registrars) ----------------
export async function loadReview() {
  const el = $('#review'); if (!el) return;
  if (!staff()) {     // every signed-in user can check a survey or sectional plan and see it in 3D; only staff see the review queues
    if (!C.state.token) { el.innerHTML = '<p class="hint">Sign in to check a survey plan.</p>'; return; }
    el.innerHTML = ''; if (C.extraReview) C.extraReview(el).catch((e) => C.status(e.message)); return;
  }
  const town = $('#rv_town') ? $('#rv_town').value : $('#town').value, route = $('#rv_route') ? $('#rv_route').value : '', st = $('#rv_status') ? $('#rv_status').value : 'open';
  let h = `<h2>${s('flaghead')}s</h2><p class="small">From the Objective 2 change screen, routed as in the methodology flowchart. Decisions never change the registered parcel.</p>
    <label>Town <select id="rv_town">${['Nyeri', 'Kisii'].map((x) => `<option${x === town ? ' selected' : ''}>${x}</option>`).join('')}</select></label>
    <label>Route <select id="rv_route"><option value="">all</option>${['type_assessment', 'registrar_review', 'survey_verification'].map((x) => `<option value="${x}"${x === route ? ' selected' : ''}>${esc(s('route_' + x))}</option>`).join('')}</select></label>
    <label>Status <select id="rv_status">${['open', 'no_change', 'change_confirmed', 'boundary_determined', 'survey_verified', 'survey_not_verified', 'dismissed', ''].map((x) => `<option value="${x}"${x === st ? ' selected' : ''}>${x ? x.replace(/_/g, ' ') : 'all'}</option>`).join('')}</select></label>`;
  try {
    const q = new URLSearchParams({ town, limit: 60 }); if (route) q.set('route', route); if (st) q.set('status', st);
    const r = await C.api('/api/flags?' + q);
    h += `<p class="small">${r.total} flags</p><table><tr><th>#</th><th>Parcel</th><th>${s('changed')}</th><th></th></tr>${r.items.map((x) => `<tr><td>${x.flag_id}</td>
      <td><button class="secondary" data-sel="${esc(x.feature_id)}">${esc(x.parcel)}</button><br><span class="small">${esc(s('route_' + x.route))}${x.source_note ? ' · map note ' + esc(x.source_note) : ''}</span></td>
      <td>${pct(x.signal.changed_fraction)}</td><td>${x.status !== 'open' ? `<span class="pill">${esc(x.status.replace(/_/g, ' '))}</span>` :
        x.route === 'type_assessment' ? (reg() ? `<button data-assess="${x.flag_id}" data-bt="general">General</button> <button data-assess="${x.flag_id}" data-bt="fixed">Fixed</button>` : '<span class="small">registrar</span>') :
        x.route === 'registrar_review' ? (reg() ? `<select data-dec="${x.flag_id}"><option>no_change</option><option>change_confirmed</option><option>boundary_determined</option><option>dismissed</option></select><button data-go="${x.flag_id}">Save</button>` : '<span class="small">registrar</span>') :
        `<select data-dec="${x.flag_id}"><option>survey_not_verified</option><option>survey_verified</option><option>dismissed</option></select><button data-go="${x.flag_id}">Save</button>`}</td></tr>`).join('')}</table>`;
  } catch (err) { h += `<p class="err">${esc(err.message)}</p>`; }
  if (reg()) {
    try {
      const cl = await C.api('/api/claims?status=open');
      h += `<h2>${s('claimhead')}</h2><table><tr><th>Claim</th><th>Evidence</th><th></th></tr>${cl.map((x) => `<tr><td>${esc(x.ref)}<br><span class="small">${esc(x.tenure_type.replace(/_/g, ' '))} · ${esc(x.party_type)}${x.parcel_feature_id ? ' · ' + esc(x.parcel_feature_id) : ''}</span></td>
        <td>${esc(x.evidence_level)}<br><span class="small">${(x.evidence || []).map((e) => esc(e.type.replace(/_/g, ' '))).join(', ')}</span></td>
        <td><button data-cv="${x.claim_id}" data-d="verified">Verify</button> <button class="secondary" data-cv="${x.claim_id}" data-d="disputed">Disputed</button></td></tr>`).join('') || '<tr><td colspan="3">none open</td></tr>'}</table>`;
      const tr = await C.api('/api/terms/report');
      h += `<h2>Land terms and LandVoc</h2><p class="small">${tr.matched} of ${tr.terms} interface terms have a LandVoc concept (${pct(tr.match_rate)}); ${tr.for_translator_review.length} Kiswahili labels need a translator's review.</p>
        <details><summary>Terms without a LandVoc concept (${tr.unmatched.length})</summary><ul>${tr.unmatched.map((x) => `<li>${esc(x.term)}</li>`).join('')}</ul></details>
        <details><summary>For translator review</summary><table><tr><th>Term</th><th>Platform</th><th>LandVoc</th></tr>${tr.for_translator_review.map((x) => `<tr><td>${esc(x.term)}</td><td>${esc(x.platform)}</td><td>${esc(x.landvoc || '–')}</td></tr>`).join('')}</table></details>`;
      h += `<h2>Upload a RIM sheet scan</h2><p class="small">JPEG/PNG/TIFF with its world file (.jgw, .jgwx, .tfw), or control points [[col,row,x,y],...].</p>
        <label>RIM sheet (gazetteer id) <input id="rim_id" placeholder="SHT-NY-Block_12_Sheet_1"></label><label>Scan <input id="rim_img" type="file" accept="image/*"></label>
        <label>World file <input id="rim_wf" type="file"></label><label>EPSG code <input id="rim_crs" value="21037"></label><label>or control points (JSON) <input id="rim_gcp"></label><button id="rim_go">Upload</button>
        <h2>Load a spatial plan (ISO 19152-5)</h2><p class="small">JSON with plan_id, title, plan_level, plan_type, authority, approval_ref, approved_on, valid_from, source_doc and units (GeoJSON FeatureCollection with label, function, restriction_type, restriction_text).</p>
        <textarea id="plan_json" placeholder='{"plan_id": "...", "units": {"type": "FeatureCollection", "features": []}}'></textarea><button id="plan_go">Load the plan</button>`;
    } catch (err) { h += `<p class="err">${esc(err.message)}</p>`; }
  }
  el.innerHTML = h;
  if (C.extraReview) C.extraReview(el).catch((e) => C.status(e.message));   // survey plan lodgement and sales statistics (landops.js)
  ['#rv_town', '#rv_route', '#rv_status'].forEach((id) => { $(id).onchange = loadReview; });
  el.querySelectorAll('[data-sel]').forEach((b) => b.onclick = () => C.select(b.dataset.sel, true));
  el.querySelectorAll('[data-assess]').forEach((b) => b.onclick = async () => {
    const note = prompt(`Why is this a ${b.dataset.bt} boundary? (evidence, e.g. survey plan or RIM note)`); if (!note) return;
    try { const r = await C.api(`/api/flags/${b.dataset.assess}/assess`, { method: 'POST', body: JSON.stringify({ boundary_type: b.dataset.bt, note }) }); C.status(`Flag ${b.dataset.assess} → ${r.route}`); loadReview(); loadFlags(); } catch (err) { C.status(err.message); } });
  el.querySelectorAll('[data-go]').forEach((b) => b.onclick = async () => {
    const id = b.dataset.go, decision = el.querySelector(`[data-dec="${id}"]`).value;
    const note = prompt('Reason for the decision'); if (!note) return;
    const ref = ['boundary_determined', 'survey_verified'].includes(decision) ? prompt('Reference of the determination, survey plan or GNSS file') : null;
    try { await C.api(`/api/flags/${id}/decide`, { method: 'POST', body: JSON.stringify({ decision, note, evidence_ref: ref }) }); C.status(`Flag ${id}: ${decision}`); loadReview(); loadFlags(); } catch (err) { C.status(err.message); } });
  el.querySelectorAll('[data-cv]').forEach((b) => b.onclick = async () => {
    const note = prompt('Note for the decision'); if (!note) return;
    try { await C.api(`/api/claims/${b.dataset.cv}/decide`, { method: 'POST', body: JSON.stringify({ decision: b.dataset.d, note }) }); loadReview(); } catch (err) { C.status(err.message); } });
  const rg = $('#rim_go');
  if (rg) rg.onclick = async () => {
    try {
      const fd = new FormData(); fd.append('sheet_id', $('#rim_id').value.trim()); fd.append('crs', $('#rim_crs').value || '21037');
      if (!$('#rim_img').files[0]) throw new Error('choose the scan');
      fd.append('image', $('#rim_img').files[0]); if ($('#rim_wf').files[0]) fd.append('world_file', $('#rim_wf').files[0]); if ($('#rim_gcp').value.trim()) fd.append('gcps', $('#rim_gcp').value.trim());
      C.status('Uploading…');
      const r = await fetch('/api/rim/sheets', { method: 'POST', body: fd, headers: { Authorization: 'Bearer ' + C.state.token } }); const d = await r.json();
      if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail));
      C.status(`${d.sheet_id}: stored ${d.stored.join('×')} px, ${d.method.replace('_', ' ')}, RMS ${d.rms_m} m, covers ${pct(d.sheet_overlap_share)} of the sheet`);
    } catch (err) { C.status('Upload failed: ' + err.message); }
  };
  const pg = $('#plan_go');
  if (pg) pg.onclick = async () => {
    try { const r = await C.api('/api/plans', { method: 'POST', body: $('#plan_json').value }); C.status(`Plan ${r.plan_id}: ${r.units} units`); loadPlans(); } catch (err) { C.status('Plan not loaded: ' + err.message); }
  };
}

// ---------------- claims and sketch (feedback tab) ----------------
const sk = { pts: [], closed: false, anchors: [], pending: null, geometry: null, id: null };
export const capturing = () => sk.pending !== null;
function drawSketch() {
  const cv = $('#skpad'); if (!cv) return; const g = cv.getContext('2d');
  g.clearRect(0, 0, cv.width, cv.height); g.strokeStyle = '#1f5f8b'; g.lineWidth = 2; g.fillStyle = 'rgba(31,95,139,0.12)';
  if (sk.pts.length) { g.beginPath(); g.moveTo(...sk.pts[0]); sk.pts.slice(1).forEach((p) => g.lineTo(...p)); if (sk.closed) { g.closePath(); g.fill(); } g.stroke(); }
  sk.pts.forEach((p, i) => { const a = sk.anchors.findIndex((x) => x.i === i); g.fillStyle = a >= 0 ? '#d7191c' : (sk.pending === i ? '#ff9800' : '#1f5f8b');
    g.beginPath(); g.arc(p[0], p[1], 5, 0, 7); g.fill(); if (a >= 0) { g.fillStyle = '#000'; g.fillText(String(a + 1), p[0] + 7, p[1] - 6); } });
  $('#skinfo').textContent = sk.pending !== null ? s('match') : `${sk.pts.length} corners · ${sk.anchors.length} matched`;
}
function sketchUI() {
  const box = document.createElement('div'); box.id = 'addfb';
  box.innerHTML = `<h2>${s('sketchhead')}</h2><p class="small">${s('sketchhelp')}</p>
    <canvas id="skpad" width="340" height="220" style="border:1px solid #d8dde1;border-radius:5px;background:#fff;touch-action:none;max-width:100%"></canvas>
    <p class="small" id="skinfo" aria-live="polite"></p><button class="secondary" id="skclose">${s('close')}</button> <button class="secondary" id="skclear">${s('clear')}</button> <button id="skalign">${s('align')}</button>
    <div id="skout"></div>
    <h2>${s('lclaim')}</h2>
    <label>${s('tenure')} <select id="cl_t"><option value="occupancy">occupancy</option><option value="customary">customary</option><option value="tenancy">tenancy</option><option value="informal_ownership">informal ownership</option>
      <option value="use_right">use right</option><option value="seasonal_use">seasonal use</option><option value="family_claim">family claim</option><option value="other">other</option></select></label>
    <label>${s('partytype')} <select id="cl_p"><option>individual</option><option>household</option><option>group</option><option>community</option></select></label>
    <label>${s('recur')} <input id="cl_r" placeholder="Jan-Mar yearly"></label>
    <label>${s('evtype')} <select id="cl_e"><option value="">none yet</option><option value="witness">witness statement</option><option value="letter_from_chief">letter from the chief</option>
      <option value="receipt">receipt</option><option value="agreement">sale or lease agreement</option><option value="photo">photograph</option><option value="survey">survey</option></select></label>
    <label>${s('evref')} <input id="cl_er"></label><p class="small">${s('claimgeom')}</p><button id="cl_go">${s('sendclaim')}</button>`;
  $('#tab-feedback').appendChild(box);
  const cv = $('#skpad');
  cv.onclick = (e) => {
    const r = cv.getBoundingClientRect(); const x = (e.clientX - r.left) * cv.width / r.width, y = (e.clientY - r.top) * cv.height / r.height;
    if (!sk.closed) { sk.pts.push([x, y]); drawSketch(); return; }
    let best = -1, bd = 1e9; sk.pts.forEach((p, i) => { const d = Math.hypot(p[0] - x, p[1] - y); if (d < bd) { bd = d; best = i; } });
    if (bd < 20) { sk.pending = best; drawSketch(); C.status(s('match')); }
  };
  $('#skclose').onclick = () => { if (sk.pts.length >= 3) { sk.closed = true; drawSketch(); } };
  $('#skclear').onclick = () => { Object.assign(sk, { pts: [], closed: false, anchors: [], pending: null, geometry: null, id: null }); C.draft.clear(); drawSketch(); $('#skout').innerHTML = ''; };
  $('#skalign').onclick = async () => {
    try {
      if (!C.state.token) throw new Error(C.t('signin'));
      if (sk.anchors.length < 2) throw new Error('match at least two corners to the map');
      const r = await C.api('/api/sketch/align', { method: 'POST', body: JSON.stringify({ polygon: sk.pts, town: $('#town').value,
        anchors: sk.anchors.map((a) => ({ sx: sk.pts[a.i][0], sy: sk.pts[a.i][1], lon: a.lon, lat: a.lat })) }) });
      C.draft.clear(); C.draft.addFeature(C.gj.readFeature({ type: 'Feature', geometry: r.geometry })); sk.geometry = r.geometry; sk.id = r.sketch_id; C.state.drawn = r.geometry;
      $('#skout').innerHTML = `<p class="small">${esc(r.transform)} fit${r.rms_m != null ? `, residual ${r.rms_m} m` : ''}; ${r.area_m2} m². ${esc(r.warning || '')}</p>
        ${r.candidates.length ? `<p class="small">Parcels it matches best:</p><ul>${r.candidates.map((c) => `<li><button class="secondary" data-sel="${esc(c.feature_id)}">${esc(c.feature_id)}</button> overlap ${pct(c.iou)}</li>`).join('')}</ul>` : ''}`;
      $('#skout').querySelectorAll('[data-sel]').forEach((b) => b.onclick = () => C.select(b.dataset.sel, true));
    } catch (err) { C.status(err.message); }
  };
  C.map.on('singleclick', (e) => {
    if (sk.pending === null) return;
    const [lon, lat] = toLonLat(e.coordinate); sk.anchors = sk.anchors.filter((a) => a.i !== sk.pending); sk.anchors.push({ i: sk.pending, lon, lat }); sk.pending = null; drawSketch();
  });
  $('#cl_go').onclick = async () => {
    try {
      if (!C.state.token) throw new Error(C.t('signin'));
      const geom = sk.geometry || C.state.drawn || (C.state.selected && C.state.selected.point);
      if (!geom) throw new Error('draw the shape, fit a sketch or select a parcel first');
      const ev = $('#cl_e').value ? [{ type: $('#cl_e').value, ref: $('#cl_er').value }] : [];
      const r = await C.api('/api/claims', { method: 'POST', body: JSON.stringify({ tenure_type: $('#cl_t').value, party_type: $('#cl_p').value, recurrence: $('#cl_r').value || null,
        evidence: ev, geometry: geom, source: sk.id ? 'sketch' : 'self', sketch_id: sk.id }) });
      C.status(`Claim ${r.ref} recorded (${r.evidence_level})${r.overlaps_parcel ? ' on ' + r.overlaps_parcel : ''}. ${r.note}`);
    } catch (err) { C.status('Claim not recorded: ' + err.message); }
  };
  drawSketch();
}

function apiKeyUI() {
  const box = document.createElement('div');
  box.innerHTML = `<h3>${s('apihead')}</h3><button class="secondary" id="ak_new">${s('apinew')}</button> <button class="secondary" id="ak_del">${s('apirevoke')}</button><p class="small" id="ak_out"></p>`;
  $('#account').appendChild(box);
  $('#ak_new').onclick = async () => { try { const r = await C.api('/api/me/apikey', { method: 'POST', body: JSON.stringify({ label: 'OpenRefine' }) });
    $('#ak_out').innerHTML = `Service URL for OpenRefine: <code>${esc(location.origin)}/reconcile?key=${esc(r.key)}</code><br>${esc(r.note)}`; } catch (err) { C.status(err.message); } };
  $('#ak_del').onclick = async () => { try { const r = await C.api('/api/me/apikey', { method: 'DELETE' }); $('#ak_out').textContent = `${r.revoked} key(s) revoked`; } catch (err) { C.status(err.message); } };
}

// ---------------- install ----------------
export function onWho() {
  if (!C) return;
  const b = $('#reviewtab'); if (b) { b.style.display = C.state.token ? '' : 'none'; b.textContent = staff() ? s('t_review') : s('t_check'); }   // follows a language change
  if (C && C.state.token) { loadFlags(); loadPlans(); }
}
export function install(ctx) {
  C = ctx;
  Object.assign(C.L, { eoflags: flagLayer, planunits: planLayer });
  C.map.getLayers().insertAt(C.map.getLayers().getLength() - 2, flagLayer); C.map.getLayers().insertAt(C.map.getLayers().getLength() - 2, planLayer);
  const nav = document.querySelector('nav'); const b = document.createElement('button'); b.id = 'reviewtab'; b.dataset.tab = 'review'; b.textContent = s('t_review'); b.style.display = 'none';
  nav.appendChild(b); b.onclick = () => { C.showTab('review'); loadReview(); };
  const sec = document.createElement('section'); sec.id = 'tab-review'; sec.className = 'tab'; sec.innerHTML = '<div id="review"></div>'; $('#tab-admin').before(sec);
  sketchUI(); apiKeyUI();
  $('#town').addEventListener('change', loadFlags);
  // open a feature named in the address (used by the reconciliation service's "view" link)
  const want = new URLSearchParams(location.search).get('feature'); if (want) setTimeout(() => C.select(want, true), 800);
  onWho();
}
