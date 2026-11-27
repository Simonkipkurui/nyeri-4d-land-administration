// node --test tests/epoch_pair.mjs (Node 22+). Offline: no API, accounts or npm packages.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync, openSync, closeSync, readSync} from 'node:fs';
import {mountEpochPair, selectEpochPair} from '../web/epoch_pair.js';

const dir = study => new URL(study === 'nyeri' ? '../data/eo/' : '../studies/kisii/data/eo/', import.meta.url);
function snapshot(study = 'nyeri') {
  const doc = name => JSON.parse(readFileSync(new URL(name + '.json', dir(study)), 'utf8'));
  return {status: doc('status'), layers: doc('layers')};
}
const rgbs = d => d.layers.layers.filter(l => l.kind === 'rgb');
const isoDay = t => new Date(t).toISOString().slice(0, 10);
// Inspect only each local PNG's signature and IHDR dimensions.
function pngSize(url) {
  const fd = openSync(url, 'r'), header = Buffer.alloc(24);
  try { assert.equal(readSync(fd, header, 0, 24, 0), 24); } finally { closeSync(fd); }
  assert.equal(header.subarray(0, 8).toString('hex'), '89504e470d0a1a0a');
  assert.equal(header.toString('ascii', 12, 16), 'IHDR');
  return [header.readUInt32BE(16), header.readUInt32BE(20)];
}
for (const [study, crs, size, dates, joint] of [
  ['nyeri', 'EPSG:32737', [887, 440], ['2020-02-03','2020-02-28','2025-01-07','2025-03-03'],385830],
  ['kisii', 'EPSG:32736', [426, 398], ['2020-01-07','2020-02-16','2025-01-05','2025-03-01'],166491],
]) test(`actual ${study}: returns its own two chronological RGBs and their shared support`, () => {
  const data = snapshot(study); data.layers.layers.reverse(); data.status.epochs.reverse();
  const r = selectEpochPair(study, data);
  assert.equal(r.reason, undefined); assert.equal(r.analysisCRS, crs); assert.equal(r.joint.valid, joint);
  assert.deepEqual(r.pair.map(x => x.image), ['rgb_2020.png','rgb_2025.png']);
  assert.deepEqual(r.pair.flatMap(x => x.observed.map(isoDay)), dates);
  for (const x of r.pair) { assert.deepEqual(pngSize(new URL(x.image, dir(study))), size); assert.equal(x.minimum, 2); }
});

for (const [name, mutate, message] of [
  ['case mismatch', d => { d.status.case_study = 'Kisii'; }, /selected case/],
  ['run not completed', d => { d.status.state = 'blocked'; }, /no completed/],
  ['only one RGB', d => { rgbs(d)[1].kind = 'ndvi'; }, /fewer than two/i],
  ['duplicate RGB id', d => { d.layers.layers.push(rgbs(d)[0]); }, /duplicate/i],
  ['impossible date', d => { rgbs(d)[0].date_range[1] = d.status.epochs[0].actual_dates[2] = '2020-02-31T07:00:00Z'; }, /acquisition dates/],
  ['reversed window', d => { rgbs(d)[0].date_range.reverse(); }, /acquisition dates/],
  ['requested date is not an observed date', d => { rgbs(d)[0].date_range = d.status.epochs[0].requested_range; }, /acquisition dates/],
  ['missing dates', d => { delete d.status.epochs[0].actual_dates; }, /acquisition dates/],
  ['missing bounds', d => { delete rgbs(d)[0].bounds_wgs84; }, /extent/],
  ['inverted bounds', d => { rgbs(d)[0].bounds_wgs84.reverse(); }, /extent/],
  ['different extents', d => { rgbs(d)[1].bounds_wgs84[0] += 0.0001; }, /extents.*differ/],
  ['geographic CRS conflict', d => { rgbs(d)[1].crs = 'EPSG:32737'; }, /CRS/],
  ['unconfirmed PNG projection', d => { d.layers.notes = []; }, /projection/],
  ['contradictory projection note', d => { d.layers.notes = ['PNGs not reprojected to EPSG:4326.']; }, /projection/],
  ['south-up grid', d => { d.status.grid.transform[4] = 10; }, /north-up/],
  ['different source grid', d => { d.status.epochs[1].signature = '0'.repeat(64); }, /study grid/],
  ['foreign filename even if listed', d => { rgbs(d)[0].image = '../kisii/rgb_2020.png'; d.status.files.push(rgbs(d)[0].image); }, /allowed PNG/],
  ['swapped but listed image', d => { rgbs(d)[0].image = 'rgb_2025.png'; }, /allowed PNG/],
  ['absent from case allowlist', d => { d.status.files = d.status.files.filter(x => x !== 'rgb_2020.png'); }, /allowed PNG/],
  ['different RGB stretch', d => { rgbs(d)[1].legend[0].label = 'Automatic stretch'; }, /display scale/],
  ['invalid coverage', d => { d.status.epochs[0].coverage_fraction = null; }, /coverage/],
  ['unconfirmed overlap at low coverage', d => { delete d.status.metrics.change; for (const e of d.status.epochs) { e.valid_pixels = 10; e.coverage_fraction = 10 / e.aoi_pixels; } }, /shared area/],
  ['no supported area in common', d => { d.status.metrics.change.joint_valid_pixels = 0; }, /no pixels/i],
]) test(name, () => {
  const data = snapshot(); mutate(data);
  const r = selectEpochPair('nyeri', data); assert.equal(r.pair, undefined); assert.match(r.reason, message);
});

// Narrow DOM contract double. A src assignment is recorded, not fetched. Trigger
// onload/onerror explicitly so stale and out-of-order completions are reproducible.
class Element {
  constructor(tag, doc) { Object.assign(this, {tag, ownerDocument: doc, parentNode: null, children: [], dataset: {}, attrs: {}, textContent: '', hidden: false}); }
  get isConnected() { return this === this.ownerDocument.body || !!this.parentNode?.isConnected; }
  append(...nodes) { for (const n of nodes) { this.children.push(n); n.parentNode = this; } }
  replaceChildren(...nodes) { for (const n of this.children) n.parentNode = null; this.children = []; this.append(...nodes); }
  setAttribute(k,v) { this.attrs[k] = v; }
  removeAttribute(k) { delete this.attrs[k]; }
  set src(path) { this.attrs.src = path; this.ownerDocument.requests.push({img: this, path}); }
  *descendants() { for (const n of this.children) { yield n; yield* n.descendants(); } }
}
function ui(options = {}) {
  const doc = {requests: [], createElement(tag) { return new Element(tag, this); }};
  doc.body = doc.createElement('main'); const container = doc.createElement('div'); doc.body.append(container);
  mountEpochPair(container, {study:'nyeri', data:snapshot(), assetUrl:n => `/api/studies/nyeri/eo/assets/${n}`, isCurrent:() => true, ...options});
  const all = tag => [...container.descendants()].filter(n => n.tag === tag);
  return {doc, all, container, requests: doc.requests, toggle:all('button')[0], status:all('p').find(n => n.attrs.role === 'status')};
}
function load(req, width = 887, height = 440) { req.img.naturalWidth = width; req.img.naturalHeight = height; req.img.onload(); }

test('metadata and text alternative do not request images; opening publishes only a complete pair', () => {
  const u = ui(); assert.equal(u.requests.length, 0); assert.equal(u.all('img').length, 0);
  const record = u.all('details')[0]; record.open = true;
  const text = [...record.descendants()].map(n => n.textContent).join(' ');
  for (const v of ['385,956', '388,068', '99.46%', '385,830', '2 clear observations', 'EPSG:4326', 'Copernicus', '2025-01-07']) assert.ok(text.includes(v), v);
  assert.equal(u.requests.length, 0); u.toggle.onclick();
  assert.deepEqual(u.requests.map(r => r.path), ['/api/studies/nyeri/eo/assets/rgb_2020.png','/api/studies/nyeri/eo/assets/rgb_2025.png']);
  assert.equal(u.toggle.attrs['aria-expanded'], 'true'); assert.match(u.status.textContent, /Loading/);
  load(u.requests[1]); assert.equal(u.all('figure').length, 0); load(u.requests[0]);
  assert.deepEqual(u.all('figure').map(n => n.dataset.epochYear), ['2020','2025']);
  assert.match(u.all('img')[0].alt, /Nyeri.*2020-02-03.*north up/); assert.match(u.status.textContent, /887 × 440/);
  const native = u.all('button')[1]; native.onclick(); const views = u.all('div').filter(n => n.className === 'epochWindow');
  views[0].scrollLeft = 25; views[0].scrollTop = 12; views[0].onscroll();
  assert.equal(views[1].scrollLeft, 25); assert.equal(views[1].scrollTop, 12); assert.equal(views[1].tabIndex, 0);
  native.onclick(); assert.equal(views[0].tabIndex, -1); assert.equal(views[1].scrollTop, 0);
  u.toggle.onclick(); assert.equal(u.all('img').length, 0); assert.equal(u.toggle.attrs['aria-expanded'], 'false'); assert.equal(u.requests.length, 2);
});

test('both URLs must match the case route before either src is assigned', () => {
  for (const unsafe of ['https://example.invalid/rgb_2025.png', '//example.invalid/x', '/api/studies/kisii/eo/assets/rgb_2025.png', '/api/studies/nyeri/eo/assets/rgb_2025.png?x=1', 'data:image/png;base64,eA==']) {
    const u = ui({assetUrl:n => n === 'rgb_2020.png' ? '/api/studies/nyeri/eo/assets/' + n : unsafe});
    u.toggle.onclick(); assert.equal(u.requests.length, 0); assert.match(u.status.textContent, /local asset route/);
  }
});
test('mismatched natural image dimensions fail without showing half a pair', () => {
  const u = ui(); u.toggle.onclick(); load(u.requests[0]); load(u.requests[1],440,887);
  assert.match(u.status.textContent, /dimensions differ/); assert.equal(u.all('img').length, 0);
});
test('image failure and retry ignore previously queued completion', () => {
  const u = ui(); u.toggle.onclick(); const late = u.requests[1].img.onload;
  u.requests[0].img.onerror(); assert.match(u.status.textContent, /2020 image could not be loaded/);
  u.toggle.onclick(); late(); load(u.requests[2]); assert.equal(u.all('figure').length, 0);
  load(u.requests[3]); assert.equal(u.all('figure').length, 2);
});
test('signed out, superseded render or removed container cannot show a stale pair', () => {
  assert.equal(ui({isCurrent:() => false}).container.children.length, 0);
  for (const detach of [true, false]) {
    let active = true; const u = ui({isCurrent:() => active}); u.toggle.onclick(); load(u.requests[0]);
    const before = u.status.textContent; if (detach) u.doc.body.replaceChildren(); else active = false;
    load(u.requests[1]); u.toggle.onclick(); assert.equal(u.requests.length, 2); assert.equal(u.all('img').length, 0); assert.equal(u.status.textContent, before);
  }
});
test('unavailable case has an explanation, no opener, and no imagery', () => {
  const u = ui({data:{status:{state:'not_run'},layers:{layers:[]}}});
  assert.match(u.status.textContent, /Comparison unavailable for nyeri/); assert.equal(u.toggle, undefined); assert.deepEqual(u.requests, []);
});
