import Map from 'ol/Map.js';
import View from 'ol/View.js';
import TileLayer from 'ol/layer/Tile.js';
import ImageLayer from 'ol/layer/Image.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import OSM from 'ol/source/OSM.js';
import TileWMS from 'ol/source/TileWMS.js';
import { createXYZ } from 'ol/tilegrid.js';
import GeoJSON from 'ol/format/GeoJSON.js';
import Draw from 'ol/interaction/Draw.js';
import ScaleLine from 'ol/control/ScaleLine.js';
import Graticule from 'ol/layer/Graticule.js';
import VectorTileLayer from 'ol/layer/VectorTile.js';
import VectorTileSource from 'ol/source/VectorTile.js';
import MVT from 'ol/format/MVT.js';
import { fromLonLat, toLonLat } from 'ol/proj.js';
import { Style, Stroke, Fill } from 'ol/style.js';
import Text from 'ol/style/Text.js';
import * as additions from './additions.js';
import * as landops from './landops.js';

const $ = (s) => document.querySelector(s);
const state = { token: sessionStorage.getItem('tok'), role: sessionStorage.getItem('role') || 'public', name: sessionStorage.getItem('name') || 'Public visitor', selected: null, drawn: null };
const TOWN = { Nyeri: 'MUN-NY', Kisii: 'MUN-KS', Kitale: 'MUN-KT' };
const BASE = { Nyeri: ['ny_s2_2020', 'ny_s2_2025'], Kisii: ['ks_s2_2020', 'ks_s2_2025'], Kitale: ['kt_ortho', 'kt_ortho'] };

async function api(path, opts = {}) {
  const headers = Object.assign({ 'Content-Type': 'application/json' }, opts.headers || {});
  if (state.token) headers.Authorization = 'Bearer ' + state.token;
  const r = await fetch(path, Object.assign({}, opts, { headers }));
  const t = await r.text(); let d; try { d = JSON.parse(t); } catch { d = t; }
  if (r.status === 401 && CFG.require_login && !path.startsWith('/api/auth/')) { toSignin(); }
  if (!r.ok) throw new Error((d && d.detail) ? (typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail)) : r.statusText);
  return d;
}
// ---------------- language: English and Kiswahili (Constitution of Kenya, Art. 7) ----------------
const T = {
  en: { skip: 'Skip to search', title: '4D Land Administration', town: 'Town', timebtn: 'Dates',
    validtip: 'The date on which parcels were legally in force (valid time)', knowntip: 'What the register had recorded by this date (recorded time)',
    notinforce: 'Not in force on {date}. In force {from} – {to}.', showon: 'Show the map on {date}',
    b_osm: 'OpenStreetMap (online)', b_s2a: 'Sentinel-2, early 2020', b_s2b: 'Sentinel-2, early 2025', b_ortho: 'Orthophoto (undated)', valid: 'Valid on', known: 'As recorded on', year: 'Year', yeartip: 'Move through time', play: 'Play the years',
    cmp: 'Changes since', cmptip: 'Show parcels created and retired between this date and the valid date', saver: 'Data saver', savertip: 'Load parcels as compact vector tiles instead of map images',
    lite: 'Light version', notes: 'Notifications', signin: 'Sign in', signout: 'Sign out', tabs: 'Panels', t_search: 'Search', t_info: 'Parcel', t_req: 'Requests', t_fb: 'Feedback', t_hist: 'History', t_admin: 'Admin',
    qph: "Place, block, parcel or UPI, e.g. Gatua 463, Kisii Block III 242, Ruring'u", usedate: 'Use the valid date',
    clickhint: 'Click the map to identify the parcel valid on the chosen date and its place in the gazetteer hierarchy.',
    phonehint: 'No smartphone? Dial the USSD menu or send SEARCH and a parcel number by SMS.', selhint: 'Select a parcel on the map or from the search results.',
    newreq: 'New service request', service: 'Service', parcel: 'Parcel', selfirst: 'Select a parcel first', reason: 'Reason for the request', submit: 'Submit request',
    account: 'My account', phone: 'Phone for SMS alerts', save: 'Save', mydata: 'Download my data', privacy: 'Privacy notice', fbhead: 'Report a problem or a missing name', type: 'Type',
    feature: 'Feature', selmap: 'Select a feature on the map', propname: 'Proposed name', describe: 'Describe the problem', draw: 'Draw the boundary on the map', sendfb: 'Send feedback',
    histhead: 'Registration processes in the town', histnote: 'Subdivisions, amalgamations and other registered changes between the "changes since" date (or 1970) and the valid date.',
    maplabel: 'Map of parcels and places', username: 'Username', password: 'Password', testacc: 'Test accounts: citizen1, surveyor1, registrar1, admin1.', cancel: 'Cancel',
    create: 'Create an account', dname: 'Full name', email: 'E-mail', newpw: 'Password (10+ characters, letters and digits)', consent: 'I have read and accept the privacy notice',
    public: 'Public visitor', cls: 'Class', status: 'Status', validr: 'Valid', source: 'Source', ward: 'Ward', names: 'Names', mentions: 'Register mentions', upi: 'UPI',
    versions: 'Versions (valid time × recorded time)', kind: 'Kind', recorded: 'Recorded', events: 'Register events', noevents: 'No amendment recorded', watch: 'Watch this',
    watching: 'Watching', lpf: 'Linked Places record (JSON-LD)', sms: 'SMS alerts: send WATCH {upi}', pc: 'Parents → children', pwhead: 'Change password', pwold: 'Current password', pwnew: 'New password', pwdone: 'Password changed', present: 'present', notrec: 'start not recorded', base: 'Base', layers: 'Layers',
    grid: 'Lat/lon graticule (EPSG:4326)', analysis: 'Analysis', coordhint: 'Move over the map for coordinates', coordfmt: 'Lat {lat}°, Lon {lon}°',
    crstip: 'Map display (graticule and pointer coordinates): WGS 84 latitude/longitude, EPSG:4326. Map viewport projection: Web Mercator, EPSG:3857. Analysis CRS: the UTM zone of the selected town (EPSG:32737 Nyeri, EPSG:32736 Kisii, EPSG:32636 Kitale).' },
  sw: { skip: 'Ruka hadi utafutaji', title: 'Usimamizi wa Ardhi wa 4D', town: 'Mji', timebtn: 'Tarehe',
    validtip: 'Tarehe ambayo vipande vilikuwa halali kisheria (muda halali)', knowntip: 'Kile ambacho rejista ilikuwa imerekodi kufikia tarehe hii (muda wa kurekodi)',
    notinforce: 'Hakikuwa halali tarehe {date}. Kilikuwa halali {from} – {to}.', showon: 'Onyesha ramani ya tarehe {date}',
    b_osm: 'OpenStreetMap (mtandaoni)', b_s2a: 'Sentinel-2, mapema 2020', b_s2b: 'Sentinel-2, mapema 2025', b_ortho: 'Picha ya angani (tarehe haijulikani)', valid: 'Halali tarehe', known: 'Kama ilivyorekodiwa tarehe', year: 'Mwaka', yeartip: 'Songa kupitia wakati',
    play: 'Cheza miaka', cmp: 'Mabadiliko tangu', cmptip: 'Onyesha vipande vilivyoundwa na kufutwa kati ya tarehe hii na tarehe halali', saver: 'Okoa data',
    savertip: 'Pakia vipande kama vigae vidogo vya vekta badala ya picha za ramani', lite: 'Toleo jepesi', notes: 'Arifa', signin: 'Ingia', signout: 'Toka', tabs: 'Paneli',
    t_search: 'Tafuta', t_info: 'Kipande', t_req: 'Maombi', t_fb: 'Maoni', t_hist: 'Historia', t_admin: 'Usimamizi',
    qph: "Mahali, block, kipande au UPI, mf. Gatua 463, Kisii Block III 242, Ruring'u", usedate: 'Tumia tarehe halali',
    clickhint: 'Bofya ramani kutambua kipande kilichokuwa halali tarehe uliyochagua na nafasi yake katika orodha ya majina ya mahali.',
    phonehint: 'Huna simu janja? Piga menyu ya USSD au tuma TAFUTA na nambari ya kipande kwa SMS.', selhint: 'Chagua kipande kwenye ramani au kwenye matokeo ya utafutaji.',
    newreq: 'Ombi jipya la huduma', service: 'Huduma', parcel: 'Kipande', selfirst: 'Chagua kipande kwanza', reason: 'Sababu ya ombi', submit: 'Wasilisha ombi',
    account: 'Akaunti yangu', phone: 'Simu ya arifa za SMS', save: 'Hifadhi', mydata: 'Pakua data yangu', privacy: 'Ilani ya faragha', fbhead: 'Ripoti tatizo au jina linalokosekana', type: 'Aina',
    feature: 'Kipengele', selmap: 'Chagua kipengele kwenye ramani', propname: 'Jina linalopendekezwa', describe: 'Eleza tatizo', draw: 'Chora mpaka kwenye ramani', sendfb: 'Tuma maoni',
    histhead: 'Michakato ya usajili mjini', histnote: 'Ugawaji, uunganishaji na mabadiliko mengine yaliyosajiliwa kati ya tarehe ya "mabadiliko tangu" (au 1970) na tarehe halali.',
    maplabel: 'Ramani ya vipande na mahali', username: 'Jina la mtumiaji', password: 'Nenosiri', testacc: 'Akaunti za majaribio: citizen1, surveyor1, registrar1, admin1.', cancel: 'Ghairi',
    create: 'Fungua akaunti', dname: 'Jina kamili', email: 'Barua pepe', newpw: 'Nenosiri (herufi 10+, herufi na tarakimu)', consent: 'Nimesoma na ninakubali ilani ya faragha',
    public: 'Mgeni wa umma', cls: 'Aina', status: 'Hali', validr: 'Halali', source: 'Chanzo', ward: 'Wadi', names: 'Majina', mentions: 'Kutajwa kwenye rejista', upi: 'UPI',
    versions: 'Matoleo (muda halali × muda wa kurekodi)', kind: 'Aina', recorded: 'Ilirekodiwa', events: 'Matukio ya rejista', noevents: 'Hakuna marekebisho yaliyorekodiwa', watch: 'Fuatilia',
    watching: 'Unafuatilia', lpf: 'Rekodi ya Linked Places (JSON-LD)', sms: 'Arifa za SMS: tuma FUATILIA {upi}', pc: 'Vya awali → vipya', pwhead: 'Badilisha nenosiri', pwold: 'Nenosiri la sasa', pwnew: 'Nenosiri jipya', pwdone: 'Nenosiri limebadilishwa', present: 'sasa', notrec: 'mwanzo haujarekodiwa', base: 'Msingi', layers: 'Tabaka',
    grid: 'Gridi ya latitudo/longitudo (EPSG:4326)', analysis: 'Uchanganuzi', coordhint: 'Sogeza kipanya juu ya ramani kupata viwianishi', coordfmt: 'Latitudo {lat}°, Longitudo {lon}°',
    crstip: 'Onyesho la ramani (gridi na viwianishi vya kipanya): latitudo/longitudo WGS 84, EPSG:4326. Makadirio ya mandhari: Web Mercator, EPSG:3857. Kipimo cha uchanganuzi: eneo la UTM la mji uliochaguliwa (EPSG:32737 Nyeri, EPSG:32736 Kisii, EPSG:32636 Kitale).' },
};
let LANG = 'en';
try { LANG = new URLSearchParams(location.search).get('lang') || localStorage.getItem('lang') || 'en'; } catch { /* storage may be unavailable */ }
if (!T[LANG]) LANG = 'en';
const t = (k, v = {}) => Object.entries(v).reduce((s, [a, b]) => s.replace('{' + a + '}', b), (T[LANG][k] ?? T.en[k] ?? k));
function applyLang() {
  document.documentElement.lang = LANG;
  document.querySelectorAll('[data-i18n]').forEach((e) => { e.textContent = t(e.dataset.i18n); });
  document.querySelectorAll('[data-i18n-ph]').forEach((e) => { e.placeholder = t(e.dataset.i18nPh); });
  document.querySelectorAll('[data-i18n-title]').forEach((e) => { e.title = t(e.dataset.i18nTitle); if (e.hasAttribute('aria-label')) e.setAttribute('aria-label', t(e.dataset.i18nTitle)); });
  document.querySelectorAll('[data-i18n-label]').forEach((e) => e.setAttribute('aria-label', t(e.dataset.i18nLabel)));
  const other = LANG === 'en' ? 'sw' : 'en';
  $('#langbtn').textContent = other === 'sw' ? 'Kiswahili' : 'English'; $('#langbtn').lang = other;
  $('#litelink').href = `/lite?lang=${LANG}`; $('#privlink').href = `/privacy?lang=${LANG}`;
  document.title = t('title') + ' · Nyeri, Kisii, Kitale';
}

const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const status = (t) => { $('#status').textContent = t; };

// ---------------- dates: the map opens on today's date, not on a fixed release date ----------------
const pad = (n) => String(n).padStart(2, '0');
const isoDay = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const TODAY = isoDay(new Date()), YMAX = +TODAY.slice(0, 4);
const dayBefore = (s) => { const d = new Date(s.slice(0, 10) + 'T00:00:00Z'); d.setUTCDate(d.getUTCDate() - 1); return d.toISOString().slice(0, 10); };
$('#valid').value = TODAY; $('#known').value = TODAY;
$('#year').max = YMAX; $('#year').value = YMAX; $('#yearlabel').textContent = YMAX;

// ---------------- map ----------------
// fixed 512 px tiles: the same tile is asked for again and again, so the server and the browser can keep it
const GRID = createXYZ({ tileSize: 512 });
const wms = (layers, params = {}, format = 'image/png') => {
  const src = new TileWMS({ url: '/ogc/ms', params: Object.assign({ LAYERS: layers, VERSION: '1.3.0', FORMAT: format, TRANSPARENT: format === 'image/png' }, params), serverType: 'mapserver', tileGrid: GRID, hidpi: false, transition: 150 });
  src.on('tileloaderror', ({ tile }) => { tile._r = (tile._r || 0) + 1; if (tile._r <= 3) setTimeout(() => tile.load(), tile._r * 1500); });
  return src;
};
const T_ = (source, opts) => new TileLayer(Object.assign({ source }, opts));
const L = {
  osm: new TileLayer({ source: new OSM(), visible: false, properties: { title: 'OpenStreetMap (online)', tkey: 'b_osm', group: 'base' } }),
  s2early: T_(wms('ny_s2_2020', {}, 'image/jpeg'), { visible: true, properties: { title: 'Imagery, first epoch', tkey: 'b_s2a', group: 'base' } }),
  s2late: T_(wms('ny_s2_2025', {}, 'image/jpeg'), { visible: false, properties: { title: 'Imagery, second epoch', tkey: 'b_s2b', group: 'base' } }),
  landcover: T_(wms('ny_lulc_2025'), { visible: false, opacity: 0.7, properties: { title: 'Land cover', group: 'over' } }),
  wards: T_(wms('wards'), { visible: false, properties: { title: 'Wards (IEBC 2012)', group: 'over' } }),
  parcels: T_(wms('parcels', { town: 'Nyeri', valid: TODAY, known: TODAY }), { opacity: 0.85, properties: { title: 'Parcels (4D, valid / recorded)', group: 'over' } }),
  changes: T_(wms('changes', { town: 'Nyeri', from: '2016-01-01', valid: TODAY }), { visible: false, properties: { title: 'Changes since date', group: 'over' } }),
  proposed: T_(wms('proposed'), { properties: { title: 'Proposed changes', group: 'over' } }),
  blocks: T_(wms('blocks'), { properties: { title: 'Registration blocks', group: 'over' } }),
  rtk: T_(wms('rtk'), { visible: false, properties: { title: 'RTK observations', group: 'over' } }),
  places: T_(wms('places'), { properties: { title: 'Gazetteer places', group: 'over' } }),
};
// data saver: parcels as Mapbox vector tiles (a few kB per tile) instead of rendered images
const mvtStyle = new Style({ stroke: new Stroke({ color: '#ffd54f', width: 1.2 }), fill: new Fill({ color: 'rgba(255,213,79,0.08)' }) });
const mvtUrl = () => `/tiles/parcels/{z}/{x}/{y}.pbf?valid=${$('#valid').value}&known=${$('#known').value}`;
const mvt = new VectorTileLayer({ source: new VectorTileSource({ format: new MVT(), url: mvtUrl(), minZoom: 12, maxZoom: 18 }), style: mvtStyle, visible: false, declutter: false });
const hl = new VectorSource();
const hlLayer = new VectorLayer({ source: hl, style: new Style({ stroke: new Stroke({ color: '#00bcd4', width: 3 }), fill: new Fill({ color: 'rgba(0,188,212,0.12)' }) }) });
const draft = new VectorSource();
const draftLayer = new VectorLayer({ source: draft, style: new Style({ stroke: new Stroke({ color: '#d7191c', width: 2, lineDash: [6, 4] }), fill: new Fill({ color: 'rgba(215,25,28,0.1)' }) }) });
const map = new Map({ target: 'map', layers: [...Object.values(L), mvt, hlLayer, draftLayer], view: new View({ center: fromLonLat([36.960, -0.418]), zoom: 13 }) });
map.addControl(new ScaleLine());
// ---------------- geodetic reference on the map: EPSG captions, WGS 84 graticule, pointer coordinates ----------------
const ANALYSIS_EPSG = { Nyeri: 'EPSG:32737', Kisii: 'EPSG:32736', Kitale: 'EPSG:32636' };   // UTM zone used by api/*.py for each town
const DISPLAY_EPSG = 'EPSG:4326';
const degLabel = (v) => `${v.toFixed(4).endsWith('0') ? v.toFixed(3) : v.toFixed(4)}°`;
const degText = (dx, dy) => new Text({ font: '11px "Segoe UI", Roboto, sans-serif', textAlign: 'left', textBaseline: 'bottom', offsetX: dx, offsetY: dy, fill: new Fill({ color: '#2b4d63' }), stroke: new Stroke({ color: 'rgba(255,255,255,.92)', width: 3 }) });
const graticule = new Graticule({
  strokeStyle: new Stroke({ color: 'rgba(40,90,125,.38)', width: .7 }), showLabels: true, wrapX: false, maxLines: 30, targetSize: 110,
  lonLabelFormatter: degLabel, latLabelFormatter: degLabel, lonLabelPosition: 0, latLabelPosition: 0,
  lonLabelStyle: degText(4, -32), latLabelStyle: degText(5, -3),
  properties: { title: t('grid'), tkey: 'grid', group: 'over' },
});
L.grid = graticule;
map.getLayers().insertAt(map.getLayers().getArray().indexOf(hlLayer), graticule);
// The strip is new in index.html: a browser still holding an older cached index.html must not break the map.
(function ensureCrsBars() {
  const m = $('#map');
  if (m && !$('#mapcrs') && m.parentNode) {
    const stTag = document.createElement('style');
    stTag.textContent = '#mapcol{flex:1;display:flex;flex-direction:column;min-width:0;min-height:0}#map{flex:1;position:relative;min-height:0}@media(max-width:760px){#mapcol{flex:none}#map{height:55vh;flex:none}}';
    document.head.appendChild(stTag);
    const col = document.createElement('div');
    col.id = 'mapcol';
    m.parentNode.insertBefore(col, m);
    const top = document.createElement('div');
    top.id = 'mapcrs'; top.setAttribute('role', 'note'); top.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:12px;padding:5px 12px;background:#f3f7fb;border-bottom:1px solid #d8dde1;font-size:12px;color:#1f3864';
    top.innerHTML = '<span id="mapCrs" style="font-weight:600">EPSG:4326 display</span><span id="analysisCrs" style="color:#5b6770">Analysis EPSG:32737</span>';
    const foot = document.createElement('div');
    foot.id = 'mapfoot'; foot.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:10px;padding:4px 12px;background:#fff;border-top:1px solid #d8dde1;font-size:11px;color:#5b6770';
    const cb = document.createElement('span'); cb.id = 'coordbar'; foot.appendChild(cb);
    const st = $('#status'); if (st) { st.style.cssText = 'position:static;flex:1;min-width:0;background:none;padding:0;text-align:right;font-size:11px'; foot.appendChild(st); }
    col.append(top, m, foot);
    setTimeout(() => map.updateSize(), 0);
  }
})();
function renderCrs() {
  const c = $('#mapCrs'), a = $('#analysisCrs'), b = $('#mapcrs');
  if (c) c.textContent = `${DISPLAY_EPSG} display`;
  if (a) a.textContent = `${t('analysis')} ${ANALYSIS_EPSG[$('#town').value] || ''}`;
  if (b) b.title = t('crstip');
}
function resetCoords() { const el = $('#coordbar'); if (el) el.textContent = t('coordhint'); }
map.on('pointermove', (e) => { if (e.dragging) return; const el = $('#coordbar'); if (!el) return; const [lon, lat] = toLonLat(e.coordinate); el.textContent = t('coordfmt', { lat: lat.toFixed(6), lon: lon.toFixed(6) }); });
map.getViewport().addEventListener('pointerleave', resetCoords);
renderCrs(); resetCoords();
$('#layersbtn').onclick = () => { const o = $('#layers').classList.toggle('open'); $('#layersbtn').setAttribute('aria-expanded', o); };
// the layer list starts open on wide screens and closed on phones; the Layers button hides or shows it on both
if (matchMedia('(min-width: 761px)').matches) { $('#layers').classList.add('open'); $('#layersbtn').setAttribute('aria-expanded', 'true'); }
// on phones the date controls fold behind one button so that the map keeps most of the screen
$('#timebtn').onclick = () => { const o = $('#controls').classList.toggle('open'); $('#timebtn').setAttribute('aria-expanded', o); };
const gj = new GeoJSON({ featureProjection: 'EPSG:3857' });

function layerPanel() {
  const base = Object.entries(L).filter(([, l]) => l.get('group') === 'base' && !l.get('hidden')), over = Object.entries(L).filter(([, l]) => l.get('group') === 'over');
  $('#layers').innerHTML = `<b>${t('base')}</b>` + base.map(([k, l]) => `<label><input type="radio" name="base" value="${k}" ${l.getVisible() ? 'checked' : ''}> ${esc(l.get('tkey') ? t(l.get('tkey')) : l.get('title'))}</label>`).join('') +
    `<b>${t('layers')}</b>` + over.map(([k, l]) => `<label><input type="checkbox" value="${k}" ${l.getVisible() ? 'checked' : ''}> ${esc(l.get('tkey') ? t(l.get('tkey')) : l.get('title'))}</label>`).join('');
  $('#layers').querySelectorAll('input[name=base]').forEach((i) => i.onchange = () => { base.forEach(([k, l]) => l.setVisible(k === i.value)); legend(); });
  $('#layers').querySelectorAll('input[type=checkbox]').forEach((i) => i.onchange = () => { L[i.value].setVisible(i.checked); legend(); });
}
function legend() {
  const names = ['parcels', 'changes', 'landcover', 'rtk'].filter((k) => L[k].getVisible()).map((k) => L[k].getSource().getParams().LAYERS);
  $('#legend').innerHTML = names.map((n) => `<img alt="${n}" src="/ogc/ms?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetLegendGraphic&FORMAT=image/png&SLD_VERSION=1.1.0&LAYER=${n}">`).join('');
}
function refreshTime() {
  const town = $('#town').value, valid = $('#valid').value, known = $('#known').value;
  L.parcels.getSource().updateParams({ town, valid, known });
  if ($('#saver').checked) mvt.getSource().setUrl(mvtUrl());
  const cmp = $('#cmp').value;
  if (cmp && cmp < valid) { L.changes.getSource().updateParams({ town, from: cmp, valid }); if (!L.changes.getVisible()) { L.changes.setVisible(true); layerPanel(); legend(); } }
  else if (L.changes.getVisible() && !cmp) { L.changes.setVisible(false); layerPanel(); legend(); }
  if ($('#tab-history').classList.contains('on')) loadHistory();
  L.s2early.getSource().updateParams({ LAYERS: BASE[town][0] }); L.s2late.getSource().updateParams({ LAYERS: BASE[town][1] });
  L.landcover.getSource().updateParams({ LAYERS: { Nyeri: 'ny_lulc_2025', Kisii: 'ks_lulc_2025', Kitale: 'kt_landcover' }[town] });
  if (town !== shownTown) {
    // Kitale has one undated orthophoto, not two dated Sentinel-2 epochs: offer it once and say that it is undated
    shownTown = town; const kt = town === 'Kitale';
    L.s2early.set('tkey', kt ? 'b_ortho' : 'b_s2a'); L.s2late.set('hidden', kt);
    if (kt && L.s2late.getVisible()) { L.s2late.setVisible(false); L.s2early.setVisible(true); }
    layerPanel();
  }
  $('#timesum').textContent = valid === known ? valid : `${valid} / ${known}`;
  status(`${town}: parcels valid on ${valid}, as recorded on ${known}`);
}
let shownTown = null;
async function zoomTown() {
  renderCrs();
  const first = shownTown === null;
  const f = await api(`/api/gazetteer/feature/${TOWN[$('#town').value]}`);
  const feat = gj.readFeature({ type: 'Feature', geometry: f.geometry });
  map.getView().fit(feat.getGeometry().getExtent(), { padding: [30, 30, 30, 30], duration: first ? 0 : 300 });
  refreshTime();
}
$('#town').onchange = zoomTown;
$('#valid').onchange = () => { $('#year').value = $('#valid').value.slice(0, 4); $('#yearlabel').textContent = $('#year').value; refreshTime(); };
$('#known').onchange = refreshTime;
$('#cmp').onchange = refreshTime;
let player = null;
$('#play').onclick = () => {
  if (player) { clearInterval(player); player = null; $('#play').textContent = '▶'; return; }
  $('#play').textContent = '❚❚'; if (+$('#year').value >= YMAX) $('#year').value = 1970;
  player = setInterval(() => { const y = +$('#year').value + 1; if (y > YMAX) { clearInterval(player); player = null; $('#play').textContent = '▶'; return; } $('#year').value = y; $('#year').oninput(); }, 1500);
};
// mid-year for past years; for the current year, today (a date in the future has not been recorded yet)
$('#year').oninput = () => { const y = $('#year').value, d = +y >= YMAX ? TODAY : `${y}-07-01`; $('#yearlabel').textContent = y; $('#valid').value = d; $('#known').value = d; refreshTime(); };

// ---------------- tabs and sign-in ----------------
document.querySelectorAll('nav button').forEach((b) => b.onclick = () => showTab(b.dataset.tab));
function showTab(t) {
  document.querySelectorAll('nav button').forEach((x) => x.classList.toggle('on', x.dataset.tab === t));
  document.querySelectorAll('.tab').forEach((x) => x.classList.toggle('on', x.id === 'tab-' + t));
  if (t === 'requests') { loadRequests(); loadNotes(); } if (t === 'feedback') loadFeedback(); if (t === 'admin') loadAdmin(); if (t === 'history') loadHistory();
}
function who() {
  $('#whoami').textContent = state.token ? `${state.name} (${state.role})` : t('public'); $('#loginbtn').textContent = state.token ? t('signout') : t('signin');
  $('#admintab').style.display = ['registrar', 'admin', 'surveyor'].includes(state.role) ? '' : 'none';
  $('#bell').style.display = state.token ? '' : 'none'; if (state.token) bell();
  additions.onWho();
}
async function bell() { try { const n = await api('/api/notifications?unread=true'); $('#belln').textContent = n.unread; } catch { /* signed out */ } }
$('#bell').onclick = () => showTab('requests');
async function loadNotes() {
  if (!state.token) { $('#notes').innerHTML = ''; return; }
  const n = await api('/api/notifications'); $('#belln').textContent = n.unread;
  $('#notes').innerHTML = n.items.length ? `<table>${n.items.map((x) => `<tr><td>${esc(x.created.slice(0, 16).replace('T', ' '))}</td><td>${x.read_at ? '' : '<b>'}${esc(x.message)}${x.read_at ? '' : '</b>'}</td>
    <td>${x.read_at ? '' : `<button class="secondary" data-read="${x.notification_id}">Read</button>`}</td></tr>`).join('')}</table>` : '<p class="hint">No notifications. Watch a parcel to be told when a search, request or report concerns it.</p>';
  $('#notes').querySelectorAll('[data-read]').forEach((b) => b.onclick = async () => { await api(`/api/notifications/${b.dataset.read}/read`, { method: 'POST' }); loadNotes(); });
}
async function loadHistory() {
  const town = $('#town').value, to = $('#valid').value, from = $('#cmp').value || '1970-01-01';
  const [t, c] = await Promise.all([api(`/api/transactions?town=${town}&from=${from}&to=${to}&limit=300`), from < to ? api(`/api/changes?town=${town}&from=${from}&to=${to}`) : null]);
  const years = {}; t.items.forEach((x) => { const y = (x.registerDate || '').slice(0, 4); if (y) years[y] = (years[y] || 0) + 1; });
  const ys = Object.keys(years).sort(), mx = Math.max(1, ...Object.values(years));
  const bars = ys.map((y, i) => `<rect x="${i * (300 / Math.max(ys.length, 1))}" y="${80 - 70 * years[y] / mx}" width="${Math.max(2, 300 / Math.max(ys.length, 1) - 2)}" height="${70 * years[y] / mx}" fill="#1f5f8b"><title>${y}: ${years[y]}</title></rect>`).join('');
  $('#history').innerHTML = `<table><tr><th>Period</th><td>${esc(from)} to ${esc(to)}</td></tr><tr><th>Processes</th><td>${t.count} (${Object.entries(t.by_type).map(([k, v]) => `${esc(k)} ${v}`).join(', ')})</td></tr>
    ${c ? `<tr><th>Parcels created</th><td>${c.created}</td></tr><tr><th>Parcels retired</th><td>${c.retired}</td></tr><tr><th>Parcels in force</th><td>${c.parcels_at_from} → ${c.parcels_at_to}</td></tr>` : ''}</table>
    <svg viewBox="0 0 300 96" width="100%" height="110"><line x1="0" y1="80" x2="300" y2="80" stroke="#999"/>${bars}<text x="0" y="94" font-size="9">${ys[0] || ''}</text><text x="300" y="94" font-size="9" text-anchor="end">${ys[ys.length - 1] || ''}</text></svg>
    <table><tr><th>Date</th><th>Type</th><th>Block</th><th>Parents → children</th></tr>${t.items.slice(-80).reverse().map((x) => `<tr><td>${esc(x.registerDate || '')}</td><td>${esc(x.geometryProcessType)}</td><td>${esc(x.block)}</td>
    <td>${esc((x.parents || []).join(', ') || '–')} → ${esc((x.children || []).slice(0, 8).join(', '))}${(x.children || []).length > 8 ? ' …' : ''}</td></tr>`).join('')}</table>`;
}
$('#loginbtn').onclick = () => {
  if (state.token) {
    sessionStorage.clear(); Object.assign(state, { token: null, role: 'public', name: t('public') }); who(); showTab('search'); $('#admin').innerHTML = '';
    if (window.caches) caches.keys().then((ks) => ks.filter((k) => k.startsWith('o3-data')).forEach((k) => caches.delete(k))).catch(() => {});
    fetch('/api/auth/logout', { method: 'POST' }).then((r) => r.json()).then((d) => { if (d && d.redirect) location.href = d.redirect; }).catch(() => {});
    return;
  }
  $('#loginerr').textContent = ''; $('#logindlg').showModal();
};
$('#dologin').onclick = async (e) => {
  e.preventDefault();
  try {
    const r = await api('/api/auth/login', { method: 'POST', body: JSON.stringify({ username: $('#lu').value, password: $('#lp').value }) });
    Object.assign(state, { token: r.access_token, role: r.role, name: r.display_name });
    sessionStorage.setItem('tok', r.access_token); sessionStorage.setItem('role', r.role); sessionStorage.setItem('name', r.display_name);
    await fetch('/api/auth/cookie', { method: 'POST', headers: { Authorization: 'Bearer ' + r.access_token } }).catch(() => {});
    Object.values(L).forEach((l) => l.getSource && l.getSource().refresh && l.getSource().refresh());
    $('#logindlg').close(); who(); if ($('#tab-requests').classList.contains('on')) { loadRequests(); loadNotes(); }
  } catch (err) { $('#loginerr').textContent = err.message; }
};

// ---------------- search and identify ----------------
let timer;
$('#q').oninput = () => { clearTimeout(timer); timer = setTimeout(doSearch, 250); };
// keyboard: Down arrow moves from the search box into the results, Up/Down move between them, Escape returns
$('#q').onkeydown = (e) => { if (e.key === 'ArrowDown') { const b = $('#results button'); if (b) { e.preventDefault(); b.focus(); } } };
$('#results').onkeydown = (e) => {
  const bs = [...document.querySelectorAll('#results button')], i = bs.indexOf(document.activeElement);
  if (e.key === 'ArrowDown' && i < bs.length - 1) { e.preventDefault(); bs[i + 1].focus(); }
  if (e.key === 'ArrowUp') { e.preventDefault(); (i > 0 ? bs[i - 1] : $('#q')).focus(); }
  if (e.key === 'Escape') $('#q').focus();
};
document.querySelector('.skip').onclick = (e) => { e.preventDefault(); showTab('search'); $('#q').focus(); };
async function doSearch() {
  const q = $('#q').value.trim(); if (q.length < 2) { $('#results').innerHTML = ''; return; }
  const at = $('#useDate').checked ? `&at=${$('#valid').value}` : '';
  const t0 = performance.now(); const r = await api(`/api/gazetteer/search?q=${encodeURIComponent(q)}${at}&focus=${$('#town').value}&limit=12`);
  status(`${r.results.length} results in ${Math.round(performance.now() - t0)} ms`);
  $('#results').innerHTML = r.results.map((x) => `<li><button type="button" data-id="${esc(x.feature_id)}"><span class="cls">${esc(x.cls.replace('_', ' '))}${x.town ? ' · ' + esc(x.town) : ''}</span><br>${esc(x.name)}
    ${x.status !== 'current' ? `<span class="retired"> · ${esc(x.status)}</span>` : ''}${x.valid_at === false ? '<span class="retired"> · not valid on the chosen date</span>' : ''}</button></li>`).join('');
  $('#results').querySelectorAll('button[data-id]').forEach((b) => b.onclick = () => select(b.dataset.id, true));
}
async function select(fid, zoom) {
  const f = await api(`/api/gazetteer/feature/${encodeURIComponent(fid)}`);
  const upi = f.class === 'parcel' ? await api(`/api/parcels/${encodeURIComponent(fid)}/upi`).catch(() => null) : null;
  state.selected = f; hl.clear();
  const geom = f.geometry || f.point;
  if (geom) { const feat = gj.readFeature({ type: 'Feature', geometry: geom }); hl.addFeature(feat); if (zoom) map.getView().fit(feat.getGeometry().getExtent(), { maxZoom: 18, padding: [80, 80, 80, 80], duration: 300 }); }
  if (f.town && f.town !== $('#town').value) { $('#town').value = f.town; refreshTime(); }
  $('#reqparcel').value = f.class === 'parcel' ? f.feature_id : ''; $('#fbfeature').value = f.feature_id;
  // a feature found by name may not have been in force on the date on the map: say so and offer a date on which it was
  const on = $('#valid').value, vf = (f.valid_from || '').slice(0, 10), vt = (f.valid_to || '').slice(0, 10);
  let notice = '';
  if ((vf && on < vf) || (vt && on >= vt)) {
    let go = vt ? dayBefore(vt) : vf; if (vf && go < vf) go = vf;
    notice = `<div class="notice" role="note">${esc(t('notinforce', { date: on, from: vf || t('notrec'), to: vt || t('present') }))}
      <button type="button" class="secondary" id="gotovalid" data-date="${esc(go)}">${esc(t('showon', { date: go }))}</button></div>`;
  }
  let html = `<div class="crumbs">${f.hierarchy.map((h) => esc(h.name)).join(' › ')}</div><h3>${esc(f.preferred_name)}</h3>${notice}
    <table><tr><th scope="row">${t('cls')}</th><td>${esc(f.class)}</td></tr>${upi ? `<tr><th scope="row">${t('upi')}</th><td>${esc(upi.upi)}</td></tr>` : ''}<tr><th scope="row">${t('status')}</th><td><span class="pill">${esc(f.status)}</span></td></tr>
    <tr><th scope="row">${t('validr')}</th><td>${esc(f.valid_from || t('notrec'))} – ${esc(f.valid_to || t('present'))}</td></tr><tr><th scope="row">${t('source')}</th><td>${esc(f.source_id)}</td></tr>
    ${f.external_ids && f.external_ids.geonames ? `<tr><th>GeoNames</th><td>${esc(f.external_ids.geonames)}</td></tr>` : ''}
    ${f.located_in.length ? `<tr><th scope="row">${t('ward')}</th><td>${f.located_in.filter((x) => x.class === 'ward').map((x) => esc(x.name)).join(', ')}</td></tr>` : ''}
    <tr><th scope="row">${t('names')}</th><td>${f.names.map((n) => `${esc(n.name)} <span class="small">(${esc(n.name_type)}${n.lang !== 'en' ? ', ' + esc(n.lang) : ''})</span>`).join('<br>')}</td></tr>
    <tr><th scope="row">${t('mentions')}</th><td>${f.mentions}</td></tr></table>
    <p class="small">${state.token ? `<button class="secondary" id="watchbtn">${t('watch')} ${esc(f.class.replace('_', ' '))}</button> ` : ''}<a href="/api/gazetteer/feature/${encodeURIComponent(f.feature_id)}/lpf" target="_blank">${t('lpf')}</a>
    ${upi ? ` · <a href="/lite/f/${encodeURIComponent(f.feature_id)}?lang=${LANG}">${t('lite')}</a><br>${esc(t('sms', { upi: upi.upi }))}` : ''}</p>`;
  if (f.class === 'parcel') {
    const h = await api(`/api/parcels/${encodeURIComponent(fid)}/history`);
    html += `<h2>${t('versions')}</h2><table><tr><th scope="col">${t('kind')}</th><th scope="col">${t('validr')}</th><th scope="col">${t('recorded')}</th><th scope="col">m²</th></tr>${h.versions.map((v) =>
      `<tr><td>${esc(v.kind)}</td><td>${esc(v.valid_from || '…')} – ${esc(v.valid_to || 'now')}</td><td>${esc((v.recorded_from || '').slice(0, 10) || '…')} – ${esc((v.recorded_to || '').slice(0, 10) || 'now')}</td><td>${esc(v.area_m2)}</td></tr>`).join('')}</table>
      <h2>${t('events')}</h2><table><tr><th scope="col">${t('type')}</th><th scope="col">${t('validr')}</th><th scope="col">${t('pc')}</th>${h.detail === 'full' ? '<th>File</th>' : ''}</tr>${h.events.map((e) =>
      `<tr><td>${esc(e.type)}</td><td>${esc(e.valid_date)}</td><td>${esc(e.parents.join(', ') || '–')} → ${esc(e.children.slice(0, 12).join(', '))}${e.children.length > 12 ? ' …' : ''}</td>${h.detail === 'full' ? `<td>${esc(e.file_ref)}</td>` : ''}</tr>`).join('') || `<tr><td colspan="4">${t('noevents')}</td></tr>`}</table>
      ${h.detail !== 'full' ? '<p class="small">File references are shown to signed-in surveyors and registrars.</p>' : ''}`;
  }
  $('#info').innerHTML = html; showTab('info'); additions.parcelSections(f); landops.parcelSections(f);
  if ($('#gotovalid')) $('#gotovalid').onclick = () => {
    const d = $('#gotovalid').dataset.date; $('#valid').value = d; if ($('#known').value < d) $('#known').value = d;
    $('#year').value = d.slice(0, 4); $('#yearlabel').textContent = d.slice(0, 4); refreshTime(); select(f.feature_id, false);
  };
  const h = $('#info h3, #info h2'); if (h && document.activeElement && document.activeElement.closest('#results')) { h.tabIndex = -1; h.focus(); }
  if ($('#watchbtn')) $('#watchbtn').onclick = async () => { try { await api(`/api/watch/${encodeURIComponent(f.feature_id)}`, { method: 'POST' }); $('#watchbtn').textContent = t('watching'); $('#watchbtn').disabled = true; status(`You will be notified about ${f.feature_id}`); } catch (err) { status(err.message); } };
}
map.on('singleclick', async (e) => {
  if (drawing || additions.capturing()) return;
  const [lon, lat] = toLonLat(e.coordinate);
  const r = await api(`/api/gazetteer/reverse?lon=${lon}&lat=${lat}&at=${$('#valid').value}`);
  if (r.parcel) select(r.parcel.feature_id, false);
  else if (r.ward) select(r.ward.feature_id, false);
  status(Object.entries(r).map(([k, v]) => `${k}: ${v.name || v.feature_id}`).join(' · '));
});

// ---------------- requests and payments ----------------
$('#reqsend').onclick = async () => {
  try {
    if (!state.token) throw new Error('Sign in as a citizen to lodge a request');
    const r = await api('/api/requests', { method: 'POST', body: JSON.stringify({ service: $('#service').value, feature_id: $('#reqparcel').value, description: $('#reqdesc').value }) });
    status(`Request ${r.request_id} lodged` + (r.bill ? `; eCitizen sandbox bill ${r.bill.bill_ref} for KES ${r.bill.amount_kes}` : '')); loadRequests();
  } catch (err) { status('Request not lodged: ' + err.message); }
};
async function loadRequests() {
  if (!state.token) { $('#reqlist').innerHTML = '<p class="hint">Sign in to see your requests.</p>'; return; }
  const rows = await api('/api/requests'); const staff = ['registrar', 'admin'].includes(state.role);
  $('#reqlist').innerHTML = `<table><tr><th>Request</th><th>Parcel</th><th>Status</th><th></th></tr>${rows.map((r) => `<tr><td>${esc(r.request_id)}<br><span class="small">${esc(r.service)}${staff ? ' · ' + esc(r.username) : ''}</span></td>
    <td>${esc(r.feature_id)}</td><td><span class="pill ${esc(r.status)}">${esc(r.status.replace('_', ' '))}</span></td><td>
    ${r.status === 'awaiting_payment' && !staff ? `<button data-pay="${esc(r.bill_ref)}">Pay KES ${esc(r.amount_kes)}</button>` : ''}
    ${staff && ['in_review', 'submitted'].includes(r.status) ? `<button data-done="${esc(r.request_id)}">Complete</button> <button class="secondary" data-rej="${esc(r.request_id)}">Reject</button>` : ''}</td></tr>`).join('')}</table>`;
  $('#reqlist').querySelectorAll('[data-pay]').forEach((b) => b.onclick = async () => { const r = await api(`/sandbox/ecitizen/pay/${b.dataset.pay}`, { method: 'POST' }); status(`Payment ${r.status} (eCitizen sandbox)`); loadRequests(); });
  $('#reqlist').querySelectorAll('[data-done],[data-rej]').forEach((b) => b.onclick = async () => {
    const id = b.dataset.done || b.dataset.rej; await api(`/api/requests/${id}/decide`, { method: 'POST', body: JSON.stringify({ decision: b.dataset.done ? 'completed' : 'rejected', note: 'Decided on the test platform' }) }); loadRequests(); });
}

// ---------------- feedback ----------------
let drawing = null;
$('#fbdraw').onclick = () => {
  if (drawing) { map.removeInteraction(drawing); drawing = null; $('#fbdraw').textContent = 'Draw the boundary on the map'; return; }
  draft.clear(); drawing = new Draw({ source: draft, type: 'Polygon' }); map.addInteraction(drawing); $('#fbdraw').textContent = 'Stop drawing';
  drawing.on('drawend', (e) => { state.drawn = gj.writeGeometryObject(e.feature.getGeometry()); setTimeout(() => { map.removeInteraction(drawing); drawing = null; $('#fbdraw').textContent = 'Draw again'; }, 0); });
};
$('#fbsend').onclick = async () => {
  try {
    if (!state.token) throw new Error('Sign in to send feedback');
    const kind = $('#fbkind').value;
    const r = await api('/api/feedback', { method: 'POST', body: JSON.stringify({ kind, feature_id: $('#fbfeature').value || null, proposed_name: ['missing_name', 'name_correction'].includes(kind) ? ($('#fbname').value || null) : null,
      comment: $('#fbcomment').value, geometry: kind === 'geometry_issue' ? state.drawn : null }) });
    status(`Feedback ${r.feedback_id} received`); draft.clear(); state.drawn = null; $('#fbname').value = ''; $('#fbcomment').value = ''; loadFeedback();
  } catch (err) { status('Feedback not sent: ' + err.message); }
};
async function loadFeedback() {
  if (!state.token) { $('#fblist').innerHTML = '<p class="hint">Sign in to see feedback.</p>'; return; }
  const rows = await api('/api/feedback'); const staff = ['surveyor', 'registrar', 'admin'].includes(state.role);
  $('#fblist').innerHTML = `<table><tr><th>#</th><th>Feedback</th><th>Status</th><th></th></tr>${rows.map((f) => `<tr><td>${f.feedback_id}</td><td>${esc(f.kind.replace('_', ' '))}: ${esc(f.proposed_name || '')}<br><span class="small">${esc(f.feature_id || '')} · ${esc(f.comment)}</span></td>
    <td><span class="pill ${esc(f.status)}">${esc(f.status)}</span></td><td>${staff && f.status === 'open' ? `<button data-acc="${f.feedback_id}">Accept</button> <button class="secondary" data-rej="${f.feedback_id}">Reject</button>` : ''}</td></tr>`).join('')}</table>`;
  $('#fblist').querySelectorAll('[data-acc],[data-rej]').forEach((b) => b.onclick = async () => {
    try { const id = b.dataset.acc || b.dataset.rej; const r = await api(`/api/feedback/${id}/decide`, { method: 'POST', body: JSON.stringify({ decision: b.dataset.acc ? 'accepted' : 'rejected' }) });
      status(`Feedback ${id}: ${r.status}${r.applied ? ' → ' + r.applied : ''}`); L.proposed.getSource().updateParams({ _t: Date.now() }); loadFeedback(); } catch (err) { status(err.message); } });
}

// ---------------- administration ----------------
async function loadAdmin() {
  let html = '';
  try {
    const s = await api('/api/stats');
    html += `<h3>Gazetteer</h3><table><tr><th>Class</th><th>Features</th><th>With geometry</th></tr>${s.features.map((r) => `<tr><td>${esc(r.class)}</td><td>${r.n}</td><td>${r.with_geometry}</td></tr>`).join('')}</table>`;
    if (['registrar', 'admin'].includes(state.role)) {
      const r = await api('/api/reports/requests');
      html += `<h3>Service requests</h3><table>${r.by_status.map((x) => `<tr><td>${esc(x.status)}</td><td>${x.n}</td></tr>`).join('')}<tr><th>Revenue (sandbox)</th><th>KES ${esc(r.revenue_kes)}</th></tr></table>`;
    }
    if (state.role === 'admin' && CFG.hosted) {
      const us = await api('/api/admin/users');
      const PROF = { surveyor: 'Licensed surveyor', advocate: 'Advocate', valuer: 'Registered valuer', planner: 'Physical planner', county: 'County land officer' };
      const pend = us.filter((x) => x.profession_status === 'pending');
      if (pend.length) html += `<h3>Professional registrations to check (${pend.length})</h3><p class="small">Confirm each number with the professional register before approving.</p><table><tr><th>Applicant</th><th>Profession</th><th></th></tr>${pend.map((x) => `<tr><td>${esc(x.display_name)}<br><span class="small">${esc(x.phone || '')} · ID …${esc(x.id_hint || '')}</span></td>
        <td>${esc(PROF[x.profession] || x.profession)}<br><span class="small">No. ${esc(x.profession_reg_no || '')}</span></td><td><button data-prof="${x.user_id}" data-dec="approve">Approve</button> <button class="secondary" data-prof="${x.user_id}" data-dec="reject">Reject</button></td></tr>`).join('')}</table>`;
      html += `<h3>Accounts (${us.length})</h3><table><tr><th>User</th><th>Role</th><th>Active</th><th></th></tr>${us.map((x) => `<tr><td>${esc(x.display_name)}<br><span class="small">${esc(x.username)}${x.self_registered ? ' · self-registered' : ''}${x.phone_verified ? ' · phone confirmed' : ''}${x.profession ? ' · ' + esc(PROF[x.profession] || x.profession) + ' (' + esc(x.profession_status) + ')' : ''}</span></td>
        <td><select data-role="${x.user_id}">${['citizen', 'surveyor', 'registrar', 'admin'].map((r) => `<option${r === x.role ? ' selected' : ''}>${r}</option>`).join('')}</select></td>
        <td><input type="checkbox" data-active="${x.user_id}"${x.active ? ' checked' : ''} aria-label="active"></td><td><button class="secondary" data-reset="${x.user_id}">Reset password</button></td></tr>`).join('')}</table>
        <h3>New account</h3><label>Username <input id="nu_u"></label><label>Full name <input id="nu_n"></label><label>E-mail <input id="nu_e" type="email"></label>
        <label>Role <select id="nu_r"><option>citizen</option><option>surveyor</option><option>registrar</option><option>admin</option></select></label>
        <label>Temporary password (10+ characters, letters and digits) <input id="nu_p" type="password" autocomplete="new-password"></label><button id="nu_go">Create account</button>`;
    }
    if (state.role === 'admin') {
      const v = await api('/api/audit/verify'); const a = await api('/api/audit?limit=25');
      html += `<h3>Audit trail</h3><p class="small">${v.rows} entries; hash chain ${v.broken_at ? '<b style="color:#b3261e">broken at ' + v.broken_at + '</b>' : 'intact'}.</p>
        <table><tr><th>#</th><th>Time</th><th>Action</th><th>Object</th></tr>${a.map((x) => `<tr><td>${x.seq}</td><td>${esc(x.at.slice(0, 19).replace('T', ' '))}</td><td>${esc(x.action)}</td><td>${esc(x.object_id || '')}</td></tr>`).join('')}</table>`;
    }
  } catch (err) { html += `<p class="err">${esc(err.message)}</p>`; }
  $('#admin').innerHTML = html;
  const post = (path, body) => api(path, { method: 'POST', body: JSON.stringify(body) });
  document.querySelectorAll('[data-role]').forEach((el) => el.onchange = () => post(`/api/admin/users/${el.dataset.role}`, { role: el.value }).then(() => status('Role changed')).catch((err) => { status(err.message); loadAdmin(); }));
  document.querySelectorAll('[data-active]').forEach((el) => el.onchange = () => post(`/api/admin/users/${el.dataset.active}`, { active: el.checked }).then(() => status('Account updated')).catch((err) => { status(err.message); loadAdmin(); }));
  document.querySelectorAll('[data-reset]').forEach((el) => el.onclick = () => { const pw = prompt('New temporary password (10+ characters, letters and digits)'); if (pw) post(`/api/admin/users/${el.dataset.reset}`, { password: pw }).then(() => status('Password reset')).catch((err) => status(err.message)); });
  document.querySelectorAll('[data-prof]').forEach((el) => el.onclick = () => post(`/api/admin/users/${el.dataset.prof}/profession`, { decision: el.dataset.dec }).then((r) => { status(`Profession ${r.profession_status}`); loadAdmin(); }).catch((err) => status(err.message)));
  const go = $('#nu_go');
  if (go) go.onclick = () => post('/api/admin/users', { username: $('#nu_u').value, display_name: $('#nu_n').value, email: $('#nu_e').value, role: $('#nu_r').value, password: $('#nu_p').value })
    .then((r) => { status(`Account ${r.username} created`); loadAdmin(); }).catch((err) => status(err.message));
}

$('#saver').onchange = () => { const on = $('#saver').checked; mvt.setVisible(on); L.parcels.setVisible(!on); if (on) { L.s2early.setVisible(false); L.s2late.setVisible(false); L.osm.setVisible(false); mvt.getSource().setUrl(mvtUrl()); } else L.s2early.setVisible(true); layerPanel(); legend(); };
$('#langbtn').onclick = () => { LANG = LANG === 'en' ? 'sw' : 'en'; try { localStorage.setItem('lang', LANG); } catch { /* ignore */ } applyLang(); landops.onLang(); renderCrs(); resetCoords(); layerPanel(); who(); if (state.selected) select(state.selected.feature_id, false); };

// ---------------- account: registration with consent, phone for SMS, access to one's data (Data Protection Act 2019) ----------------
$('#doreg').onclick = async () => {
  try {
    await api('/api/auth/register', { method: 'POST', body: JSON.stringify({ username: $('#ru').value, display_name: $('#rn').value, email: $('#re').value, password: $('#rp').value, consent: $('#rc').checked, lang: LANG }) });
    $('#lu').value = $('#ru').value; $('#lp').value = $('#rp').value; $('#dologin').click();
  } catch (err) { $('#loginerr').textContent = err.message; }
};
$('#phonesave').onclick = async () => {
  try {
    if (!state.token) throw new Error(t('signin'));
    const r = await fetch('/api/me/phone', { method: 'POST', headers: { Authorization: 'Bearer ' + state.token }, body: new URLSearchParams({ phone: $('#phone').value, lang: LANG }) });
    const d = await r.json(); if (!r.ok) throw new Error(d.detail); status(`${t('phone')}: ${d.phone}`);
  } catch (err) { status(err.message); }
};
$('#mydata').onclick = async () => {
  try {
    if (!state.token) throw new Error(t('signin'));
    const r = await fetch('/api/me/data', { headers: { Authorization: 'Bearer ' + state.token } }); if (!r.ok) throw new Error(r.statusText);
    const a = document.createElement('a'); a.href = URL.createObjectURL(await r.blob()); a.download = 'my-data.json'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  } catch (err) { status(err.message); }
};
if ('serviceWorker' in navigator) { try { navigator.serviceWorker.register('sw.js').catch(() => {}); } catch { /* not available */ } }

let CFG = { hosted: false };
function toSignin() { sessionStorage.clear(); location.replace('/signin?next=' + encodeURIComponent(location.pathname + location.search)); }
fetch('/api/config').then((r) => r.json()).then(async (c) => {
  CFG = c;
  if (c.require_login && !state.token) { toSignin(); return; }
  if (c.hosted && state.token) {
    const ck = await fetch('/api/auth/cookie', { method: 'POST', headers: { Authorization: 'Bearer ' + state.token } }).catch(() => null);
    if (ck && ck.status === 401 && c.require_login) { toSignin(); return; }
  }
  if (c.hosted) { document.querySelectorAll('[data-i18n="testacc"]').forEach((e) => e.remove()); const rb = $('#regbox'); if (rb) rb.remove(); }
}).catch(() => {});
$('#pwsave').onclick = async () => {
  try {
    if (!state.token) throw new Error(t('signin'));
    await api('/api/me/password', { method: 'POST', body: JSON.stringify({ old_password: $('#pwold').value, new_password: $('#pwnew').value }) });
    $('#pwold').value = ''; $('#pwnew').value = ''; status(t('pwdone'));
  } catch (err) { status(err.message); }
};

const ctx = { api, state, map, gj, draft, L, t, select, showTab, layerPanel, status, getLang: () => LANG };
additions.install(ctx); landops.install(ctx); layerPanel();
applyLang(); layerPanel(); legend(); who(); zoomTown();
