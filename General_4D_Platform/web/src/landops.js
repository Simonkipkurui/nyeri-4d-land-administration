// Objective 3 additions 12, 13 and 14 (December 2026): survey plan lodgement with automatic checks, land value records
// after ISO 19152-4, and sectional plans as 3D units (LADM Part 2) with a 3D view. See docs/O3_ADDITIONS.md. Nothing here changes a registered parcel.
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import { Style, Stroke, Fill, Text } from 'ol/style.js';
import { open3d } from './view3d.js';
import { bbox as bboxStrategy } from 'ol/loadingstrategy.js';
import { transformExtent, toLonLat } from 'ol/proj.js';

let C = null;
const $ = (s) => document.querySelector(s);
const esc = (x) => String(x ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const kes = (v) => (v == null ? '–' : Number(v).toLocaleString('en-KE', { maximumFractionDigits: 0 }));
const role = () => C.state.role || 'public';
const isSurveyor = () => ['surveyor', 'registrar', 'admin'].includes(role());
const signedIn = () => !!C.state.token;
const isRegistrar = () => ['registrar', 'admin'].includes(role());
const EPSG = { Nyeri: 21037, Kisii: 21036, Kitale: 21096 };   // Arc 1960 / UTM, the usual grid of survey plans in each town

const STR = {
  en: {
    valhead: 'Land value (ISO 19152-4)', inforce_s: 'in force', valnone: 'No value has been recorded for this parcel.', inforce: 'in force on {d}', vdate: 'Value date', vtype: 'Type',
    amount: 'Amount (KES)', perm2: 'KES per m²', method: 'Method', source: 'Source', market: 'Market value', rating: 'Rating value', compensation: 'Compensation',
    land_value_index: 'Land value index', pricehead: 'Transaction prices', pricehidden: '{n} transaction price(s) recorded; they are shown to registrars.',
    pdate: 'Date', ptype: 'Transaction', price: 'Price (KES)', recval: 'Record a value', recprice: 'Record a transaction price', withdraw: 'Withdraw', save: 'Save',
    valnote: 'Values are copied from the source documents named with them; the platform does not estimate values.',
    planhead: 'Survey plans', plannone: 'No survey plan has been lodged for this parcel.', lodgefor: 'Check or lodge a plan for this parcel',
    lodgehead: 'Check or lodge a survey plan', planfile: 'Plan file (GeoJSON or LandXML)', plantype: 'Plan type', parents: 'Parcels replaced (ids, comma separated)',
    planno: 'Plan number', licence: 'Surveyor licence no.', epsg: 'EPSG code if the file does not name one', checkon: 'Check against the cadastre valid on',
    check: 'Check only', lodge: 'Lodge', mine: 'My lodgements', queue: 'Plans lodged for examination', show: 'Show on map', report: 'Report',
    examine: 'Under examination', approve: 'Approve', ret: 'Return', stats: 'Sales statistics', nosales: 'No sales recorded for this town.',
    pass: 'pass', warn: 'check', fail: 'fail', plantitle: 'Survey plans (checked or lodged)',
    subdivision: 'Subdivision', amalgamation: 'Amalgamation', resurvey: 'Resurvey', new_grant: 'New grant', boundary_correction: 'Boundary correction',
    sectional: 'Sectional plan (3D units)', heightdatum: 'Heights are measured from', ground: 'ground level at the building', msl: 'mean sea level', ellipsoid: 'the ellipsoid (GNSS)',
    secthint: 'Sectional plans are GeoJSON: one feature per unit or common part with level, z_floor and z_ceiling (metres) and kind "unit" or "common".',
    units3dhead: 'Sectional units (3D)', view3d: 'View in 3D', unitsof: '{u} unit(s) on {l} level(s)', title3d: '3D view of sectional units', showlevel: 'Show',
    alllevels: 'all levels', spread: 'Lift floors apart', close: 'Close', loading3d: 'Loading the 3D view…', nowebgl: 'This browser cannot draw 3D (WebGL is off or not supported).',
    level: 'Level', floor: 'Floor', ceiling: 'Ceiling', height: 'Height', kind: 'Part', unit: 'unit', common: 'common property', area: 'Floor area', plan: 'Plan', parcel: 'Parcel',
    datumground: 'Heights in metres above ground level at the building.', datumother: 'Heights are above {d}; the lowest floor ({z} m) is drawn at ground level.',
    note3d: 'A plan shown here is not a registered sectional title.', noterrain: 'Terrain is not modelled here.',
    terrainnote: 'Ground: Copernicus DEM GLO-30 (30 m surface model). Building heights: tagged, or Google Open Buildings 2.5D estimates (CC BY 4.0), or assumed where marked.',
    asin: 'Buildings as in', latest: 'latest', hist: 'Height by year', grew: 'height {a} m ({y0}) → {b} m ({y1})', appeared: 'first seen in {y}',
    vchead: 'Buildings that rose by a storey or more, 2016–17 to 2022–23 (Objective 2 screen)', vcnew: '{n} buildings appear new since 2016–17 (under 2 m then).', newsince: 'new since {y}', vcnote: 'From Google Open Buildings 2.5D Temporal heights, model estimates from Sentinel-2 imagery. A rise is a signal to review (building approval, sectional plan), not a measurement.', vcnone: 'No building in this town rose by a storey or more in the height data.',
    showparcel: 'Show', vcflag: 'possible new storey(s)', zcol: 'Floor–ceiling m',
    checkfor: 'Check a plan for this parcel (3D)', checkhead: 'Check a survey or sectional plan', checknote: 'Anyone signed in can check a plan against the 4D cadastre and see it in 3D. Only a licensed surveyor can lodge a plan, and only a registrar can approve or register one.',
    bldloading: 'Buildings are being loaded from OpenStreetMap for this town; open the parcel again in a few minutes.', bldlayer: 'Buildings (by storeys)', map3dtip: 'Show this part of the map in 3D with its buildings', map3dtitle: 'Buildings in 3D',
    nobld: 'No buildings are loaded here yet; they are loaded from OpenStreetMap automatically, so try again in a few minutes.', alsoon: 'also on', bldhead: 'Buildings', bldnone: 'No mapped building stands on this parcel.', bldnear: '{n} mapped building(s) nearby.', levels: 'storeys', notagged: 'height not tagged',
    footprint: 'footprint', draft: 'Draft a sectional plan from this building', draftloaded: 'Draft sectional plan from {b} loaded ({l} storey(s), one unit per storey). Divide the floors into units, add the common property and the uses, and replace assumed heights with measured ones before lodging.',
    osmnote: 'Building footprints: © OpenStreetMap contributors and Overture Maps (Google Open Buildings, Microsoft, Esri), ODbL. Heights as tagged, or Google 2.5D estimates; otherwise 3 m (assumed).', showbld: 'Buildings',
    reghead: 'Sectional plan register', regunits: 'Unit registers', title: 'Title', uf: 'Unit factor', use: 'Use', countydue: 'county to be notified by {d}', countydone: 'county notified on {d}',
    toregister: 'Approved sectional plans to register', register: 'Register (regulations 9–10)', registered: 'registered as {n}', schedule: 'Unit schedule (Form SP 4)', unitno: 'Unit',
    bldimport: 'Building footprints (OpenStreetMap)', bldfetch: 'Import from OpenStreetMap for {t}', bldfile: 'or upload Overpass JSON / GeoJSON', notify: 'County notified',
  },
  sw: {
    valhead: 'Thamani ya ardhi (ISO 19152-4)', inforce_s: 'inatumika', valnone: 'Hakuna thamani iliyorekodiwa kwa kipande hiki.', inforce: 'inatumika tarehe {d}', vdate: 'Tarehe ya thamani', vtype: 'Aina',
    amount: 'Kiasi (KES)', perm2: 'KES kwa m²', method: 'Mbinu', source: 'Chanzo', market: 'Thamani ya soko', rating: 'Thamani ya ukadiriaji', compensation: 'Fidia',
    land_value_index: 'Fahirisi ya thamani ya ardhi', pricehead: 'Bei za miamala', pricehidden: 'Bei {n} za miamala zimerekodiwa; zinaonyeshwa kwa wasajili.',
    pdate: 'Tarehe', ptype: 'Muamala', price: 'Bei (KES)', recval: 'Rekodi thamani', recprice: 'Rekodi bei ya muamala', withdraw: 'Ondoa', save: 'Hifadhi',
    valnote: 'Thamani zimenakiliwa kutoka kwa hati za chanzo zilizotajwa; jukwaa halikadirii thamani.',
    planhead: 'Ramani za upimaji', plannone: 'Hakuna ramani ya upimaji iliyowasilishwa kwa kipande hiki.', lodgefor: 'Kagua au wasilisha ramani ya kipande hiki',
    lodgehead: 'Kagua au wasilisha ramani ya upimaji', planfile: 'Faili ya ramani (GeoJSON au LandXML)', plantype: 'Aina ya ramani', parents: 'Vipande vinavyobadilishwa (namba, zikitenganishwa kwa koma)',
    planno: 'Namba ya ramani', licence: 'Namba ya leseni ya mpima', epsg: 'Namba ya EPSG ikiwa faili haina', checkon: 'Kagua dhidi ya kadastra halali tarehe',
    check: 'Kagua tu', lodge: 'Wasilisha', mine: 'Ramani nilizowasilisha', queue: 'Ramani zilizowasilishwa kwa ukaguzi', show: 'Onyesha kwenye ramani', report: 'Ripoti',
    examine: 'Inakaguliwa', approve: 'Idhinisha', ret: 'Rudisha', stats: 'Takwimu za mauzo', nosales: 'Hakuna mauzo yaliyorekodiwa kwa mji huu.',
    pass: 'imepita', warn: 'angalia', fail: 'imeshindwa', plantitle: 'Ramani za upimaji (zilizokaguliwa au kuwasilishwa)',
    subdivision: 'Ugawaji', amalgamation: 'Uunganishaji', resurvey: 'Upimaji upya', new_grant: 'Ruzuku mpya', boundary_correction: 'Marekebisho ya mpaka',
    sectional: 'Ramani ya sehemu za jengo (3D)', heightdatum: 'Urefu unapimwa kutoka', ground: 'usawa wa ardhi kwenye jengo', msl: 'usawa wa bahari', ellipsoid: 'elipsoidi (GNSS)',
    secthint: 'Ramani za sehemu za jengo ni GeoJSON: kipengele kimoja kwa kila sehemu au eneo la pamoja, chenye level, z_floor na z_ceiling (mita) na kind "unit" au "common".',
    units3dhead: 'Sehemu za jengo (3D)', view3d: 'Tazama kwa 3D', unitsof: 'Sehemu {u} kwenye ghorofa {l}', title3d: 'Mwonekano wa 3D wa sehemu za jengo', showlevel: 'Onyesha',
    alllevels: 'ghorofa zote', spread: 'Tenganisha ghorofa', close: 'Funga', loading3d: 'Inapakia mwonekano wa 3D…', nowebgl: 'Kivinjari hiki hakiwezi kuchora 3D (WebGL imezimwa au haitumiki).',
    level: 'Ghorofa', floor: 'Sakafu', ceiling: 'Dari', height: 'Kimo', kind: 'Sehemu', unit: 'sehemu ya mtu', common: 'mali ya pamoja', area: 'Eneo la sakafu', plan: 'Ramani', parcel: 'Kipande',
    datumground: 'Urefu kwa mita juu ya usawa wa ardhi kwenye jengo.', datumother: 'Urefu ni juu ya {d}; sakafu ya chini kabisa ({z} m) imechorwa kwenye usawa wa ardhi.',
    note3d: 'Ramani inayoonyeshwa hapa si hatimiliki ya sehemu iliyosajiliwa.', noterrain: 'Mwinuko wa ardhi hauonyeshwi hapa.',
    terrainnote: 'Ardhi: Copernicus DEM GLO-30 (mita 30). Kimo cha majengo: kilichowekwa, au makadirio ya Google Open Buildings 2.5D (CC BY 4.0), au makadirio pale palipoonyeshwa.',
    asin: 'Majengo kama mwaka', latest: 'ya karibuni', hist: 'Kimo kwa mwaka', grew: 'kimo m {a} ({y0}) → m {b} ({y1})', appeared: 'lilionekana kwanza {y}',
    vchead: 'Majengo yaliyopanda kwa ghorofa moja au zaidi, 2016–17 hadi 2022–23 (uchunguzi wa Lengo la Pili)', vcnew: 'Majengo {n} yanaonekana mapya tangu 2016–17 (chini ya m 2 wakati huo).', newsince: 'jipya tangu {y}', vcnote: 'Kutoka kwa makadirio ya kimo ya Google Open Buildings 2.5D (picha za Sentinel-2). Kupanda ni ishara ya kukagua (idhini ya ujenzi, ramani ya sehemu), si kipimo.', vcnone: 'Hakuna jengo katika mji huu lililopanda kwa ghorofa moja au zaidi kwenye data ya kimo.',
    showparcel: 'Onyesha', vcflag: 'huenda kuna ghorofa mpya', zcol: 'Sakafu–dari m',
    checkfor: 'Kagua ramani ya kipande hiki (3D)', checkhead: 'Kagua ramani ya upimaji au ya sehemu za jengo', checknote: 'Yeyote aliyeingia anaweza kukagua ramani dhidi ya kadastra ya 4D na kuiona kwa 3D. Mpima mwenye leseni pekee ndiye anaweza kuwasilisha ramani, na msajili pekee ndiye anaweza kuidhinisha au kuisajili.',
    bldloading: 'Majengo yanapakiwa kutoka OpenStreetMap kwa mji huu; fungua kipande tena baada ya dakika chache.', bldlayer: 'Majengo (kwa ghorofa)', map3dtip: 'Onyesha sehemu hii ya ramani kwa 3D pamoja na majengo yake', map3dtitle: 'Majengo kwa 3D',
    nobld: 'Bado hakuna majengo yaliyopakiwa hapa; yanapakiwa kutoka OpenStreetMap yenyewe, jaribu tena baada ya dakika chache.', alsoon: 'pia kwenye', bldhead: 'Majengo', bldnone: 'Hakuna jengo lililochorwa kwenye kipande hiki.', bldnear: 'Majengo {n} yaliyochorwa karibu.', levels: 'ghorofa', notagged: 'kimo hakijawekwa',
    footprint: 'eneo la msingi', draft: 'Andaa rasimu ya ramani ya sehemu kutoka jengo hili', draftloaded: 'Rasimu ya ramani ya sehemu kutoka {b} imepakiwa (ghorofa {l}, sehemu moja kwa kila ghorofa). Gawanya ghorofa kuwa sehemu, ongeza mali ya pamoja na matumizi, na weka vipimo halisi vya urefu kabla ya kuwasilisha.',
    osmnote: 'Majengo: © wachangiaji wa OpenStreetMap na Overture Maps (Google Open Buildings, Microsoft, Esri), ODbL. Kimo kama kilivyowekwa, au makadirio ya Google 2.5D; vinginevyo mita 3 (makadirio).', showbld: 'Majengo',
    reghead: 'Rejista ya ramani za sehemu', regunits: 'Rejista za sehemu', title: 'Hatimiliki', uf: 'Kipimo cha sehemu', use: 'Matumizi', countydue: 'kaunti ijulishwe kabla ya {d}', countydone: 'kaunti ilijulishwa tarehe {d}',
    toregister: 'Ramani za sehemu zilizoidhinishwa zinazosubiri usajili', register: 'Sajili (kanuni 9–10)', registered: 'imesajiliwa kama {n}', schedule: 'Jedwali la sehemu (Fomu SP 4)', unitno: 'Sehemu',
    bldimport: 'Majengo (OpenStreetMap)', bldfetch: 'Leta kutoka OpenStreetMap kwa {t}', bldfile: 'au pakia Overpass JSON / GeoJSON', notify: 'Kaunti imejulishwa',
  },
};
const s = (k, v = {}) => String((STR[C.getLang()] || STR.en)[k] ?? STR.en[k] ?? k).replace(/\{(\w+)\}/g, (_, x) => v[x] ?? '');

// ---------------- map layer for plans being checked or examined ----------------
const planSrc = new VectorSource();
const planLayer = new VectorLayer({
  source: planSrc, visible: true, properties: { title: 'Survey plans (checked or lodged)', group: 'over' },
  style: (f) => new Style({ stroke: new Stroke({ color: '#d95f02', width: 2.5, lineDash: [8, 5] }), fill: new Fill({ color: 'rgba(217,95,2,0.12)' }),
    text: new Text({ text: String(f.get('label') ?? ''), font: '600 12px system-ui, sans-serif', fill: new Fill({ color: '#7a3300' }), stroke: new Stroke({ color: '#fff', width: 3 }) }) }),
});
// ---------------- buildings layer on the map (OpenStreetMap footprints, coloured by storeys) ----------------
const STOREY_COL = (n) => (n == null ? 'rgba(120,144,156,0.35)' : n <= 1 ? 'rgba(255,224,178,0.8)' : n <= 3 ? 'rgba(255,183,77,0.85)' : n <= 6 ? 'rgba(245,124,0,0.85)' : 'rgba(191,54,12,0.9)');
const bldStyleCache = {};
const bldStyle = (f) => {
  const n = f.get('levels') ?? (f.get('height_m') != null ? Math.max(1, Math.round(f.get('height_m') / 3)) : null);
  const k = String(n); if (!bldStyleCache[k]) bldStyleCache[k] = new Style({ fill: new Fill({ color: STOREY_COL(n) }), stroke: new Stroke({ color: 'rgba(55,71,79,0.8)', width: 0.8 }) });
  return bldStyleCache[k];
};
const bldSrc = new VectorSource({ strategy: bboxStrategy, loader: async (extent, res, proj, ok, fail) => {
  try {
    if (!C || !C.state.token || res > 4) { ok([]); return; }           // only signed-in users, and only from about zoom 15
    const bb = transformExtent(extent, proj, 'EPSG:4326').map((x) => x.toFixed(6)).join(',');
    const d = await C.api('/api/buildings?' + new URLSearchParams({ bbox: bb, limit: 4000 }));
    const fs = C.gj.readFeatures(d); bldSrc.addFeatures(fs); ok(fs);
  } catch (e) { bldSrc.removeLoadedExtent(extent); fail(); }
} });
const bldLayer = new VectorLayer({ source: bldSrc, style: bldStyle, maxResolution: 4, visible: true, properties: { title: 'Buildings (by storeys)', group: 'over' } });

async function map3d() {
  const map = C.map, view = map.getView();
  let ext = transformExtent(view.calculateExtent(map.getSize()), view.getProjection(), 'EPSG:4326');
  const [lon, lat] = toLonLat(view.getCenter());
  const half = 0.006;                                                   // at most about 1.3 km across, so that the 3D view stays quick
  ext = [Math.max(ext[0], lon - half), Math.max(ext[1], lat - half), Math.min(ext[2], lon + half), Math.min(ext[3], lat + half)];
  const bb = ext.map((x) => x.toFixed(6)).join(',');
  let blds = null; const units = { type: 'FeatureCollection', features: [] };
  try { blds = await C.api('/api/buildings?' + new URLSearchParams({ bbox: bb, limit: 3000 })); } catch (e) { C.status(e.message); }
  try { const u = await C.api('/api/units3d?' + new URLSearchParams({ bbox: bb })); u.plans.forEach((p) => p.units.features.forEach((f) => { f.properties.plan = p.ref; units.features.push(f); })); } catch { /* none */ }
  if ((!blds || !blds.features.length) && !units.features.length) C.status(s('nobld'));
  const sel = C.state.selected && C.state.selected.class === 'parcel' ? C.state.selected : null;
  const imagery = { layers: C.L.s2early.getSource().getParams().LAYERS, overlay: { layers: 'parcels', params: { town: $('#town').value, valid: $('#valid').value, known: $('#known').value } } };
  const range = Math.min(900, Math.max(220, (ext[2] - ext[0]) * 111320 * 0.5));
  let terrain = null;
  try { terrain = await C.api('/api/terrain?' + new URLSearchParams({ bbox: [ext[0] - 0.003, ext[1] - 0.003, ext[2] + 0.003, ext[3] + 0.003].map((x) => x.toFixed(6)).join(','), n: 128 })); } catch { /* flat */ }
  return open3d({ host: $('#map'), title: s('map3dtitle') + (sel ? ' · ' + sel.feature_id : ''), units, parcel: sel && sel.geometry, datum: 'ground', buildings: blds,
    imagery, view: { lon, lat, range }, colourBuildings: true, terrain, year: mapYear(), t: Object.fromEntries(T3.map((k) => [k, s(k)])) });
}

function showPlan(fc) {
  planSrc.clear(); if (!fc || !fc.features || !fc.features.length) return;
  planSrc.addFeatures(C.gj.readFeatures(fc)); planLayer.setVisible(true); C.layerPanel();
  C.map.getView().fit(planSrc.getExtent(), { padding: [60, 60, 60, 60], maxZoom: 19, duration: 400 });
}

// ---------------- 3D view of sectional units ----------------
const T3 = ['asin', 'latest', 'hist', 'terrainnote', 'noterrain', 'title3d', 'showlevel', 'alllevels', 'spread', 'close', 'loading3d', 'nowebgl', 'level', 'floor', 'ceiling', 'height', 'kind', 'unit', 'common', 'area', 'plan', 'parcel', 'datumground', 'datumother', 'note3d', 'osmnote', 'showbld', 'levels', 'notagged', 'footprint', 'unitno', 'uf', 'use'];
const has3d = (fc) => !!(fc && fc.features && fc.features.some((f) => f.properties && f.properties.z_floor != null && f.properties.z_ceiling != null));
async function show3d({ title, units, parent, datum, ref, buildings }) {
  let parcel = null;
  if (parent) {
    try { parcel = (C.state.selected && C.state.selected.feature_id === parent ? C.state.selected : await C.api(`/api/gazetteer/feature/${encodeURIComponent(parent)}`)).geometry; } catch { /* drawn without the parcel */ }
  }
  const imagery = { layers: C.L.s2early.getSource().getParams().LAYERS, overlay: { layers: 'parcels', params: { town: $('#town').value, valid: $('#valid').value, known: $('#known').value } } };
  if (!buildings && parent) {
    try { const b = await C.api(`/api/parcels/${encodeURIComponent(parent)}/buildings?around_m=120`); buildings = { type: 'FeatureCollection', features: [...b.on_parcel.features, ...b.nearby.features] }; } catch { /* no buildings */ }
  }
  let terrain = null;
  if (parcel) {
    const xs = polysOf(parcel).flat(2), lons = xs.filter((_, i) => i % 2 === 0), lats = xs.filter((_, i) => i % 2 === 1);
    try { terrain = await C.api('/api/terrain?' + new URLSearchParams({ bbox: [Math.min(...lons) - 0.004, Math.min(...lats) - 0.004, Math.max(...lons) + 0.004, Math.max(...lats) + 0.004].map((x) => x.toFixed(6)).join(','), n: 96 })); } catch { /* flat */ }
  }
  return open3d({ host: $('#map'), title, units: units || { type: 'FeatureCollection', features: [] }, parcel, datum, ref, buildings, imagery, terrain, year: mapYear(),
    t: Object.fromEntries(T3.map((k) => [k, s(k)])) });
}
const polysOf = (g) => (!g ? [] : g.type === 'Polygon' ? [g.coordinates] : g.type === 'MultiPolygon' ? g.coordinates : []).map((p) => p[0]);
const mapYear = () => { const y = Number(String($('#valid').value).slice(0, 4)); return y >= 2016 && y <= 2023 ? y : 'latest'; };
const btn3d = (attr) => `<button type="button" class="secondary b3d" ${attr}>🧊 ${s('view3d')}</button>`;

async function raw(path, body) {
  const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + C.state.token }, body: JSON.stringify(body) });
  let d = null; try { d = await r.json(); } catch { /* not JSON */ }
  return { ok: r.ok, status: r.status, d };
}
const detail = (d) => (d && d.detail ? (typeof d.detail === 'string' ? d.detail : d.detail.message || JSON.stringify(d.detail)) : 'request failed');

function reportHTML(rep) {
  const order = { fail: 0, warn: 1, pass: 2 };
  const items = [...rep.items].sort((a, b) => order[a.level] - order[b.level]);
  const z = rep.parcels.some((p) => p.z_floor != null);
  const sched = rep.schedule && rep.schedule.length ? `<h3>${s('schedule')}</h3><table><tr><th>${s('unitno')}</th><th>${s('uf')}</th><th>${s('area')} m²</th><th>${s('use')}</th><th>${s('level')}</th></tr>
    ${rep.schedule.map((x) => `<tr><td>${esc(x.unit_no)}${x.parts > 1 ? ` <span class="small">(${esc(x.parts)} parts)</span>` : ''}</td><td>${esc(x.unit_factor ?? '–')}</td>
      <td>${esc(x.stated_area_m2 ?? '–')} <span class="small">(${esc(x.computed_area_m2)})</span></td><td>${esc(x.use || '–')}</td><td>${esc((x.levels || []).join(', '))}</td></tr>`).join('')}
    <tr><td><b>Total</b></td><td><b>${esc(rep.schedule.reduce((a, x) => a + (x.unit_factor || 0), 0).toLocaleString('en-KE'))}</b></td><td colspan="3"></td></tr></table>` : '';
  return `<p><span class="pill res-${esc(rep.result)}">${esc(s(rep.result))}</span> <span class="small">${esc(rep.parcels.length)} parcel(s) · cadastre valid on ${esc(rep.checked_on)} · EPSG:${esc(rep.source_epsg)}</span></p>
    <table class="report"><tr><th></th><th>Check</th><th>Parcel</th><th>Result</th></tr>${items.map((i) => `<tr class="lv-${esc(i.level)}"><td><span class="pill res-${esc(i.level)}">${esc(s(i.level))}</span></td>
      <td>${esc(i.check)}</td><td>${esc(i.label ?? '')}</td><td>${esc(i.message)}</td></tr>`).join('')}</table>
    <details><summary>${esc(rep.parcels.length)} parcel(s): stated and computed areas</summary><table><tr><th>Parcel</th>${z ? `<th>${s('level')}</th><th>${s('zcol')}</th>` : ''}<th>Stated m²</th><th>Computed m²</th><th>Misclosure m</th></tr>
      ${rep.parcels.map((p) => `<tr><td>${esc(p.label)}${p.unit_kind === 'common' ? ` <span class="small">(${esc(s('common'))})</span>` : ''}</td>${z ? `<td>${esc(p.level ?? '–')}</td><td>${p.z_floor != null ? esc(Number(p.z_floor).toFixed(2) + '–' + Number(p.z_ceiling).toFixed(2)) : '–'}</td>` : ''}
        <td>${esc(p.stated_area_m2 ?? '–')}</td><td>${esc(p.computed_area_m2)}</td><td>${esc(p.misclosure_m)}</td></tr>`).join('')}</table></details>${rep.height_datum ? `<p class="small">${s('heightdatum')}: ${esc(s(rep.height_datum))}</p>` : ''}
    ${sched}<p class="small">${esc(rep.tolerance_note)} ${esc(rep.note)}</p>`;
}

// ---------------- parcel panel ----------------
export async function parcelSections(f) {
  if (!f || f.class !== 'parcel' || !C.state.token) return;
  const fid = encodeURIComponent(f.feature_id), on = $('#valid').value, known = $('#known').value;
  const today = new Date().toISOString().slice(0, 10);
  const q = new URLSearchParams({ on }); if (known && known < today) q.set('known', known);
  const [v, l, u3, bd, sr] = await Promise.all([C.api(`/api/parcels/${fid}/values?${q}`).catch(() => null), C.api(`/api/parcels/${fid}/lodgements`).catch(() => null),
    C.api(`/api/parcels/${fid}/units3d`).catch(() => null), C.api(`/api/parcels/${fid}/buildings?around_m=120&on=${encodeURIComponent(on)}`).catch(() => null), C.api(`/api/parcels/${fid}/sectional`).catch(() => null)]);
  if (!C.state.selected || C.state.selected.feature_id !== f.feature_id) return;
  let h = '';
  if (v) {
    const live = new Set(Object.values(v.in_force));
    h += `<h2>${s('valhead')}</h2>` + (v.valuations.length ? `<table><tr><th>${s('vdate')}</th><th>${s('vtype')}</th><th>${s('amount')}</th><th>${s('perm2')}</th><th>${s('source')}</th></tr>
      ${v.valuations.map((x) => `<tr${live.has(x.valuation_id) ? ' class="inforce"' : ''}><td>${esc(x.valuation_date)}</td>
        <td>${esc(s(x.value_type))}${live.has(x.valuation_id) ? ` <span class="pill res-pass" title="${esc(s('inforce', { d: v.on }))}">${esc(s('inforce_s'))}</span>` : ''}<br><span class="small">${esc(x.method.replace(/_/g, ' '))}${x.basis !== 'whole_parcel' ? ' · ' + esc(x.basis.replace(/_/g, ' ')) : ''}</span></td>
        <td>${kes(x.amount_kes)}</td><td>${kes(x.per_m2_kes)}</td><td>${esc(x.source_ref)}${x.valuer ? `<br><span class="small">${esc(x.valuer)}</span>` : ''}
        ${isRegistrar() && !x.recorded_to ? `<br><button class="secondary" data-vw="${x.valuation_id}">${s('withdraw')}</button>` : ''}</td></tr>`).join('')}</table>` : `<p class="small">${s('valnone')}</p>`);
    if (v.transaction_prices) {
      if (v.transaction_prices.length) h += `<h3>${s('pricehead')}</h3><table><tr><th>${s('pdate')}</th><th>${s('ptype')}</th><th>${s('price')}</th><th>${s('source')}</th></tr>
        ${v.transaction_prices.map((x) => `<tr><td>${esc(x.transaction_date)}</td><td>${esc(x.transaction_type.replace(/_/g, ' '))}</td><td>${kes(x.price_kes)}</td><td>${esc(x.source_ref)}</td></tr>`).join('')}</table>`;
    } else if (v.transaction_count) h += `<p class="small">${s('pricehidden', { n: v.transaction_count })}</p>`;
    h += `<p class="small">${v.valuations.length ? s('inforce', { d: v.on }) + ': ' + s('inforce_s') + '. ' : ''}${s('valnote')}${v.parcel_area_m2 ? ` Parcel area ${kes(v.parcel_area_m2)} m².` : ''}</p>`;
    if (isRegistrar()) h += `<details><summary>${s('recval')}</summary><div class="form" id="valform">
        <label>${s('vtype')} <select name="value_type">${['market', 'rating', 'compensation', 'land_value_index'].map((x) => `<option value="${x}">${esc(s(x))}</option>`).join('')}</select></label>
        <label>${s('amount')} <input name="amount_kes" type="number" min="1" step="1" required></label>
        <label>Basis <select name="basis"><option value="whole_parcel">whole parcel</option><option value="per_m2">per m²</option><option value="per_hectare">per hectare</option><option value="per_acre">per acre</option></select></label>
        <label>${s('vdate')} <input name="valuation_date" type="date" max="${today}" required></label>
        <label>${s('method')} <select name="method">${['comparable_sales', 'income', 'cost', 'residual', 'mass_valuation', 'index'].map((x) => `<option value="${x}">${x.replace(/_/g, ' ')}</option>`).join('')}</select></label>
        <label>${s('source')} <input name="source_ref" required placeholder="valuation report, roll or gazette notice"></label>
        <label>Valuer <input name="valuer"></label><button id="valgo">${s('save')}</button></div></details>
      <details><summary>${s('recprice')}</summary><div class="form" id="priceform">
        <label>${s('ptype')} <select name="transaction_type"><option value="sale">sale</option><option value="lease_premium">lease premium</option><option value="compensation_award">compensation award</option></select></label>
        <label>${s('price')} <input name="price_kes" type="number" min="1" step="1" required></label>
        <label>${s('pdate')} <input name="transaction_date" type="date" max="${today}" required></label>
        <label>${s('source')} <input name="source_ref" required placeholder="transfer instrument or stamp duty assessment"></label><button id="pricego">${s('save')}</button></div></details>`;
  }
  const near = bd ? { type: 'FeatureCollection', features: [...bd.on_parcel.features, ...bd.nearby.features] } : null;
  if (bd) {
    const onp = bd.on_parcel.features;
    h += `<h2>${s('bldhead')}</h2>` + (onp.length ? `<ul>${onp.map((b, i) => { const p = b.properties;
      const gr = p.growth;
      return `<li>${esc(p.name || p.building)} <span class="small">· ${p.levels ? esc(p.levels) + ' ' + esc(s('levels')) + ' · ' : ''}${esc(p.height_shown_m)} m (${esc(p.height_basis)}) · ${esc(p.dataset || 'OpenStreetMap')}
        ${gr ? `<br>${esc(s('grew', { a: gr.from_m, y0: gr.from_year, b: gr.to_m, y1: gr.to_year }))}${gr.appeared ? ' · ' + esc(s('appeared', { y: gr.appeared })) : ''}${p.vertical_change ? ` <span class="pill res-warn">${esc(s('vcflag'))}</span>` : ''}${p.new_since ? ` <span class="pill">${esc(s('newsince', { y: p.new_since }))}</span>` : ''}` : ''}
        · ${esc(s('footprint'))} ${esc(p.footprint_m2)} m²${p.also_on && p.also_on.length ? ` · <b>${esc(s('alsoon'))} ${p.also_on.map((x) => `${esc(x.parcel)} (${esc(x.m2)} m²)`).join(', ')}</b>` : ''} ${p.osm ? ` · <a href="https://www.openstreetmap.org/${esc(p.osm)}" target="_blank" rel="noopener">${esc(p.osm)}</a>` : ''}</span>
        ${signedIn() ? `<br><button type="button" class="secondary" data-draft="${i}">${esc(s('draft'))}</button>` : ''}</li>`; }).join('')}</ul>` : `<p class="small">${s('bldnone')}</p>`)
      + (bd.nearby.features.length ? `<p class="small">${esc(s('bldnear', { n: bd.nearby.features.length }))}</p>` : '')
      + `<p>${btn3d('id="bld3d"')}</p>` + (bd.loading ? `<p class="small">${esc(s('bldloading'))}</p>` : '') + `<p class="small">${esc(s('osmnote'))}</p>`;
  }
  if (sr && sr.plans.length) {
    h += `<h2>${s('reghead')}</h2>` + sr.plans.map((p) => `<p><b>${esc(p.sp_no)}</b> · ${esc(p.tenure)} · ${esc(p.registered)}${p.status === 'test' ? ' · test' : ''}<br>
      <span class="small">${esc(p.corporation_name)} (${esc(p.corporation_cert)}) · ${p.county_notified ? esc(s('countydone', { d: p.county_notified })) : esc(s('countydue', { d: p.county_notice_due }))}</span>
      ${isRegistrar() && !p.county_notified ? ` <button type="button" class="secondary" data-notify="${esc(p.sp_no)}">${s('notify')}</button>` : ''}</p>
      <table><tr><th>${s('title')}</th><th>${s('uf')}</th><th>${s('area')} m²</th><th>${s('use')}</th><th>${s('level')}</th></tr>${p.unit_register.map((x) => `<tr><td>${esc(x.title_no)}</td><td>${esc(x.unit_factor)}</td>
        <td>${esc(x.floor_area_m2)}</td><td>${esc(x.use || '–')}</td><td>${esc((x.levels || []).join(', '))}</td></tr>`).join('')}</table>`).join('') + `<p class="small">${esc(sr.note)}</p>`;
  }
  const plans3d = (u3 && u3.plans || []).filter((x) => has3d(x.units));
  if (plans3d.length) {
    h += `<h2>${s('units3dhead')}</h2><ul>${plans3d.map((x, i) => `<li>${esc(x.ref)}${x.plan_no ? ' · ' + esc(x.plan_no) : ''} · ${esc(x.status.replace(/_/g, ' '))}<br>
      <span class="small">${esc(s('unitsof', { u: x.units.features.filter((f) => f.properties.unit_kind !== 'common').length, l: new Set(x.units.features.map((f) => f.properties.level)).size }))}</span> ${btn3d(`data-u3="${i}"`)}</li>`).join('')}</ul>
      <p class="small">${esc(u3.note)}</p>`;
  }
  if (l) {
    h += `<h2>${s('planhead')}</h2>` + (l.lodgements.length ? `<ul>${l.lodgements.map((x) => `<li>${esc(x.ref)} · ${esc(s(x.plan_type))} · ${esc(x.status.replace(/_/g, ' '))}
      <span class="pill res-${esc(x.result)}">${esc(s(x.result))}</span> <span class="small">${esc(x.relation === 'parent' ? 'replaces this parcel' : 'overlaps this parcel')}, ${esc(x.lodged)}</span></li>`).join('')}</ul>`
      : `<p class="small">${s('plannone')}</p>`);
    if (signedIn()) h += `<p><button class="secondary" id="lodgefor">${s(isSurveyor() ? 'lodgefor' : 'checkfor')}</button></p>`;
  }
  const box = document.createElement('div'); box.id = 'landbox'; box.innerHTML = h;
  const old = $('#landbox'); if (old) old.remove(); $('#info').appendChild(box);
  const form = (id) => Object.fromEntries([...document.querySelectorAll(`#${id} [name]`)].map((e) => [e.name, e.type === 'number' ? Number(e.value) : e.value]));
  const again = () => parcelSections(f);
  if ($('#valgo')) $('#valgo').onclick = async () => {
    try { await C.api('/api/values', { method: 'POST', body: JSON.stringify(Object.assign(form('valform'), { feature_id: f.feature_id })) }); C.status('Value recorded'); again(); } catch (e) { C.status(e.message); } };
  if ($('#pricego')) $('#pricego').onclick = async () => {
    try { await C.api('/api/prices', { method: 'POST', body: JSON.stringify(Object.assign(form('priceform'), { feature_id: f.feature_id })) }); C.status('Price recorded'); again(); } catch (e) { C.status(e.message); } };
  box.querySelectorAll('[data-vw]').forEach((b) => b.onclick = async () => {
    const note = prompt('Why is this value withdrawn? (it stays in the history)'); if (!note) return;
    try { await C.api(`/api/values/${b.dataset.vw}/withdraw`, { method: 'POST', body: JSON.stringify({ note }) }); again(); } catch (e) { C.status(e.message); } });
  box.querySelectorAll('[data-u3]').forEach((b) => b.onclick = () => { const x = plans3d[Number(b.dataset.u3)];
    show3d({ title: `${f.feature_id} · ${x.ref}`, units: x.units, parent: f.feature_id, datum: x.height_datum, ref: x.ref, buildings: near && { type: 'FeatureCollection', features: near.features.filter((b) => !b.properties.on_parcel) } }); });
  if ($('#bld3d')) $('#bld3d').onclick = () => { const x = plans3d[0];
    show3d({ title: f.feature_id + (x ? ' · ' + x.ref : ''), units: x ? x.units : null, parent: f.feature_id, datum: x ? x.height_datum : 'ground', ref: x && x.ref,
      buildings: x ? { type: 'FeatureCollection', features: near.features.filter((b) => !b.properties.on_parcel) } : near }); };
  box.querySelectorAll('[data-draft]').forEach((b) => b.onclick = async () => {
    const bl = bd.on_parcel.features[Number(b.dataset.draft)].properties;
    try {
      const d = await C.api(`/api/buildings/${bl.building_id}/sectional-draft?fid=${encodeURIComponent(f.feature_id)}`);
      pendingDraft = { text: JSON.stringify(d), parent: f.feature_id, name: bl.name || bl.osm, levels: d.draft.levels, warning: d.draft.warning };
      showPlan(d); pendingParent = f.feature_id; $('#reviewtab').click();
    } catch (e) { C.status(e.message); } });
  box.querySelectorAll('[data-notify]').forEach((b) => b.onclick = async () => {
    try { await C.api(`/api/sectional/${b.dataset.notify}/county-notified`, { method: 'POST', body: '{}' }); again(); } catch (e) { C.status(e.message); } });
  if ($('#lodgefor')) $('#lodgefor').onclick = () => { pendingParent = f.feature_id; $('#reviewtab').click(); };
}

// ---------------- review tab: plan checking, lodgement queue, sales statistics ----------------
let pendingParent = null, pendingDraft = null;
let lastReview = null;
async function reviewSections(el) {
  if (!signedIn()) return;
  lastReview = el;
  const town = $('#town').value, box = document.createElement('div'); box.id = 'plansbox';
  let h = `<h2>${s(isSurveyor() ? 'lodgehead' : 'checkhead')}</h2>${isSurveyor() ? '' : `<p class="small">${esc(s('checknote'))}</p>`}<p class="small">Learned from Victoria's ePlan and Singapore's LandXML pre-validation: the plan is checked against the 4D cadastre before an examiner sees it.</p>
    <div class="form" id="lodgeform">
      <label>${s('planfile')} <input type="file" id="pl_file" accept=".geojson,.json,.xml,.landxml"></label>
      <label>${s('plantype')} <select id="pl_type">${['subdivision', 'amalgamation', 'resurvey', 'new_grant', 'boundary_correction', 'sectional'].map((x) => `<option value="${x}">${esc(s(x))}</option>`).join('')}</select></label>
      <div id="pl_sect" hidden><label>${s('heightdatum')} <select id="pl_datum">${['ground', 'msl', 'ellipsoid'].map((x) => `<option value="${x}">${esc(s(x))}</option>`).join('')}</select></label>
        <p class="small">${esc(s('secthint'))}</p></div>
      <label>${s('parents')} <input id="pl_parents" value="${esc(pendingParent || (C.state.selected && C.state.selected.class === 'parcel' ? C.state.selected.feature_id : ''))}"></label>
      <label>${s('planno')} <input id="pl_no"></label>${isSurveyor() ? `<label>${s('licence')} <input id="pl_lic"></label>` : ''}
      <label>${s('epsg')} <input id="pl_epsg" type="number" value="${EPSG[town] || ''}"></label>
      <label>${s('checkon')} <input id="pl_on" type="date" value="${esc($('#valid').value)}"></label>
      <p><button id="pl_check">${s('check')}</button>${isSurveyor() ? ` <button class="secondary" id="pl_lodge">${s('lodge')}</button>` : ''}</p></div><div id="pl_out"></div>`;
  pendingParent = null;
  const draft = pendingDraft; pendingDraft = null;
  try {
    const rows = isSurveyor() ? await C.api('/api/lodgements?' + new URLSearchParams({ town })) : [];
    const mine = isRegistrar() ? [] : rows, queue = rows.filter((x) => ['lodged', 'under_examination'].includes(x.status));
    const tbl = (list, decide) => `<table><tr><th>Plan</th><th>Status</th><th></th></tr>${list.map((x) => `<tr><td>${esc(x.ref)}<br><span class="small">${esc(s(x.plan_type))} · ${esc(x.parcels)} parcel(s)${x.plan_no ? ' · ' + esc(x.plan_no) : ''}${decide ? ' · ' + esc(x.surveyor || '') : ''}</span></td>
      <td>${esc(x.status.replace(/_/g, ' '))} <span class="pill res-${esc(x.result)}">${esc(s(x.result))}</span></td>
      <td><button class="secondary" data-pl="${x.lodgement_id}">${s('show')}</button>${decide ? ` <button data-pd="${x.lodgement_id}" data-d="under_examination">${s('examine')}</button>
        <button data-pd="${x.lodgement_id}" data-d="approved">${s('approve')}</button> <button class="secondary" data-pd="${x.lodgement_id}" data-d="returned">${s('ret')}</button>` : ''}</td></tr>`).join('') || '<tr><td colspan="3">none</td></tr>'}</table>`;
    if (isRegistrar()) h += `<h2>${s('queue')}</h2>${tbl(queue, true)}`;
    const toreg = rows.filter((x) => x.plan_type === 'sectional' && x.status === 'approved' && !x.sp_no);
    if (isRegistrar() && toreg.length) h += `<h2>${s('toregister')}</h2><table>${toreg.map((x) => `<tr><td>${esc(x.ref)}<br><span class="small">${esc((x.parents || []).join(', '))}${x.plan_no ? ' · ' + esc(x.plan_no) : ''}</span></td>
      <td><button data-reg="${x.lodgement_id}">${s('register')}</button></td></tr>`).join('')}</table>`;
    if (role() === 'admin') {
      const bs = await C.api('/api/buildings/summary').catch(() => null);
      h += `<h2>${s('bldimport')}</h2>` + (bs && bs.towns.length ? `<p class="small">${bs.towns.map((t) => `${esc(t.town)}: ${esc(t.buildings)} (${esc(t.with_levels)} with storeys, ${esc(t.with_height)} with height), ${esc(t.retrieved)}`).join('<br>')}</p>` : '')
        + `<p><button type="button" class="secondary" id="bld_fetch">${esc(s('bldfetch', { t: town }))}</button></p><label>${s('bldfile')} <input type="file" id="bld_file" accept=".json,.geojson"></label><p class="small" id="bld_out"></p>`;
    }
    if (mine.length) h += `<h2>${s('mine')}</h2>${tbl(mine.slice(0, 20), false)}`;
    if (isRegistrar()) {
      const st = await C.api('/api/values/statistics?' + new URLSearchParams({ town }));
      h += `<h2>${s('stats')} · ${esc(town)}</h2>` + (st.blocks.length ? `<table><tr><th>Block</th><th>Sales</th><th>Median price (KES)</th><th>${s('perm2')}</th></tr>
        ${st.blocks.map((b) => `<tr><td>${esc(b.block)}</td><td>${esc(b.sales)}</td><td>${kes(b.median_price_kes)}</td><td>${kes(b.median_per_m2_kes)}</td></tr>`).join('')}</table>` : `<p class="small">${s('nosales')}</p>`) + `<p class="small">${esc(st.note)}</p>`;
    }
  } catch (e) { h += `<p class="err">${esc(e.message)}</p>`; }
  try {
    const vc = await C.api('/api/buildings/vertical-change?' + new URLSearchParams({ town, kind: 'rose', limit: 30 }));
    const vn = await C.api('/api/buildings/vertical-change?' + new URLSearchParams({ town, kind: 'new', limit: 1 })).catch(() => null);
    h += `<h2>${s('vchead')}</h2>` + (vc.items.length ? `<table><tr><th>Building</th><th>m</th><th>Parcel</th></tr>${vc.items.map((x) => `<tr><td>${esc(x.name || x.building)}<br><span class="small">${esc(x.dataset || '')}</span></td>
      <td>${esc(x.h0)} (${esc(x.y0)}) → ${esc(x.h1)} (${esc(x.y1)})<br><b>+${esc(x.rise)}</b></td><td>${x.parcel ? `<button class="secondary" data-vcsel="${esc(x.parcel)}">${esc(x.parcel)}</button>` : '–'}</td></tr>`).join('')}</table>` : `<p class="small">${esc(s('vcnone'))}</p>`)
      + `<p class="small">${vc.total > vc.items.length ? `${esc(vc.total)} in all; the 30 largest rises are listed. ` : ''}${vn ? esc(s('vcnew', { n: vn.total })) + ' ' : ''}${esc(s('vcnote'))}</p>`;
  } catch { /* the height data is not loaded yet */ }
  box.innerHTML = h; const old = $('#plansbox'); if (old) old.remove();
  box.querySelectorAll('[data-vcsel]').forEach((b) => b.onclick = () => { C.select(b.dataset.vcsel, true); C.showTab('info'); }); if (isRegistrar()) el.append(box); else el.prepend(box);
  const out = $('#pl_out');
  if (draft) {
    $('#pl_type').value = 'sectional'; $('#pl_sect').hidden = false; $('#pl_epsg').value = 4326;
    out.innerHTML = `<p class="small">${esc(s('draftloaded', { b: draft.name, l: draft.levels }))}</p>` + (draft.warning ? `<p class="err">${esc(draft.warning)}</p>` : '');
  }
  box.querySelectorAll('[data-reg]').forEach((b) => b.onclick = async () => {
    const tenure = prompt('Tenure of the parcel: leasehold or freehold', 'leasehold'); if (!tenure) return;
    const r = await raw(`/api/lodgements/${b.dataset.reg}/register`, { tenure: tenure.trim().toLowerCase() });
    if (!r.ok) { out.innerHTML = `<p class="err">${esc(detail(r.d))}</p>` + (r.d.detail && r.d.detail.items ? `<ul>${r.d.detail.items.map((i) => `<li>${esc(i.message)}</li>`).join('')}</ul>` : ''); return; }
    C.status(s('registered', { n: r.d.sp_no })); reviewSections(el);
  });
  const bldGo = async (body) => {
    $('#bld_out').textContent = 'Importing…';
    const r = await raw('/api/buildings/import', body);
    $('#bld_out').textContent = r.ok ? `${r.d.stored} buildings stored (${r.d.with_levels} with storeys, ${r.d.with_height} with height). ${r.d.attribution}` : detail(r.d);
  };
  if ($('#bld_fetch')) $('#bld_fetch').onclick = () => bldGo({ town, source: 'overpass' });
  if ($('#bld_file')) $('#bld_file').onchange = async () => { const f = $('#bld_file').files[0]; if (f) bldGo({ town, source: 'file', content: await f.text() }); };
  $('#pl_type').onchange = () => { $('#pl_sect').hidden = $('#pl_type').value !== 'sectional'; };
  let last3d = null;
  const offer3d = (fc, title, parent, datum, ref) => {
    if (!has3d(fc)) return;
    last3d = { units: fc, title, parent, datum, ref };
    out.insertAdjacentHTML('afterbegin', `<p>${btn3d('id="pl_3d"')}</p>`); $('#pl_3d').onclick = () => show3d(last3d);
  };
  const body = async () => {
    const file = $('#pl_file').files[0]; if (!file && !draft) throw new Error('choose the plan file');
    const content = file ? await file.text() : draft.text, xml = file && (/\.(xml|landxml)$/i.test(file.name) || content.trimStart().startsWith('<'));
    return { town, plan_type: $('#pl_type').value, format: xml ? 'landxml' : 'geojson', content, epsg: Number($('#pl_epsg').value) || null,
      height_datum: $('#pl_type').value === 'sectional' ? $('#pl_datum').value : null, parents: $('#pl_parents').value.split(',').map((x) => x.trim()).filter(Boolean), plan_no: $('#pl_no').value || null, surveyor_licence: $('#pl_lic') ? $('#pl_lic').value || null : null, check_on: $('#pl_on').value || null };
  };
  const run = async (path) => {
    try {
      out.innerHTML = '<p class="small">Checking…</p>';
      const r = await raw(path, await body());
      const rep = r.d && (r.d.report || (r.d.detail && r.d.detail.report) || (r.d.items ? r.d : null));
      out.innerHTML = (r.ok && r.d.ref ? `<p><b>${esc(r.d.ref)}</b> lodged (${esc(r.d.status)}).</p>` : '') + (!r.ok ? `<p class="err">${esc(detail(r.d))}</p>` : '') + (rep ? reportHTML(rep) : '');
      const b = await body(), par = b.parents[0] || null;
      if (rep && rep.geometry) { showPlan(rep.geometry); offer3d(rep.geometry, b.plan_no || s('sectional'), par, b.height_datum); }
      if (r.ok && r.d.ref) { const d = await C.api(`/api/lodgements/${r.d.lodgement_id}`); showPlan(d.geometry); }
    } catch (e) { out.innerHTML = `<p class="err">${esc(e.message)}</p>`; }
  };
  $('#pl_check').onclick = () => run('/api/lodgements/check');
  if ($('#pl_lodge')) $('#pl_lodge').onclick = () => run('/api/lodgements');
  box.querySelectorAll('[data-pl]').forEach((b) => b.onclick = async () => {
    try { const d = await C.api(`/api/lodgements/${b.dataset.pl}`); showPlan(d.geometry); out.innerHTML = `<p><b>${esc(d.ref)}</b> · ${esc(d.status.replace(/_/g, ' '))}${d.decision_note ? ' · ' + esc(d.decision_note) : ''}</p>` + reportHTML(d.report);
      offer3d(d.geometry, d.ref, (d.parents || [])[0], d.height_datum, d.ref); }
    catch (e) { C.status(e.message); } });
  box.querySelectorAll('[data-pd]').forEach((b) => b.onclick = async () => {
    const note = prompt('Note for the surveyor (reason for the decision)'); if (!note) return;
    const r = await raw(`/api/lodgements/${b.dataset.pd}/decide`, { decision: b.dataset.d, note });
    if (!r.ok) { out.innerHTML = `<p class="err">${esc(detail(r.d))}</p>` + (r.d.detail && r.d.detail.items ? `<ul>${r.d.detail.items.map((i) => `<li>${esc(i.label || '')} ${esc(i.message)}</li>`).join('')}</ul>` : ''); return; }
    C.status(`${r.d.ref}: ${r.d.status.replace(/_/g, ' ')}`); reviewSections(el);
  });
}

export function install(ctx) {
  C = ctx;
  C.map.getLayers().insertAt(C.map.getLayers().getLength() - 2, bldLayer);
  Object.assign(C.L, { buildings: bldLayer });
  const b3 = document.createElement('button'); b3.id = 'map3d'; b3.type = 'button'; b3.textContent = '🧊 3D'; b3.title = 'Show this part of the map in 3D with its buildings';
  b3.onclick = () => { if (!C.state.token) { C.status('Sign in to see buildings in 3D.'); return; } map3d(); };
  $('#map').appendChild(b3);
  Object.assign(C.L, { plans: planLayer });
  C.map.getLayers().insertAt(C.map.getLayers().getLength() - 1, planLayer);
  C.extraReview = reviewSections;
  planLayer.set('title', s('plantitle')); bldLayer.set('title', s('bldlayer'));
}
export function onLang() { if (C) { planLayer.set('title', s('plantitle')); bldLayer.set('title', s('bldlayer')); $('#map3d').title = s('map3dtip'); if (lastReview && $('#plansbox')) reviewSections(lastReview); } }
