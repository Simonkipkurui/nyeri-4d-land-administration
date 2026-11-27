// Node 22+: node --test tests/evidence_folio.mjs. Local snapshots only; no service or account.
import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {buildEvidenceNote, mountEvidenceFolio} from '../web/evidence_folio.js';

const read = name => JSON.parse(readFileSync(new URL(`../${name}`, import.meta.url), 'utf8'));
const registry = read('studies.json');
function group(rows, key) {
  const index = new Map();
  for (const row of rows) {
    if (!index.has(row[key])) index.set(row[key], []);
    index.get(row[key]).push(row);
  }
  return index;
}
function snapshot(study) {
  const load = name => read(`${registry[study].data_dir}/${name}`);
  const parcels = new Map(load('parcels.geojson').features.map(f => [f.properties.uid, f]));
  const observations = group(load('observations.geojson').features.map(f => f.properties), 'nearest_parcel_uid');
  const history = group(load('lineage.json').events, 'uid');
  const signals = load('eo/parcel_signals.json').by_uid;
  // Mirrors PgStore.detail rather than passing study-wide totals or epoch documents to the builder.
  const context = uid => ({study, datasetId: registry[study].dataset_id, data: {feature: parcels.get(uid),
    observations: observations.get(uid) ?? [], history: history.get(uid) ?? [], eo_signal: signals[uid]}});
  return {parcels, context};
}
const nyeri = snapshot('nyeri'), kisii = snapshot('kisii');

test('Nyeri: printed map note is not a verified fixed boundary or a legal date', () => {
  const n = buildEvidenceNote(nyeri.context('NY_B11S2_000002'));
  assert.equal(n.study, 'nyeri'); assert.equal(n.dataset_id, registry.nyeri.dataset_id);
  assert.equal(n.source.map_sheet, 'BLOCK11/S2'); assert.equal(n.source.dataset_version, 'retained_source_candidate');
  assert.equal(n.boundary.working_type, 'unconfirmed'); assert.equal(n.boundary.source_note, 'FIXED_MAP');
  assert.equal(n.boundary.map_evidence, 'PRINTED_MAP'); assert.match(n.boundary.evidence_source, /source map notes/);
  assert.equal(n.source_processing.processing_date, '2026-11-14');
  assert.equal(n.source_processing.events[0].recorded_at, '2026-11-15T07:02:51.315242+00:00');
  assert.equal(n.imagery.scene_acquisition_dates, null); assert.equal(n.generated_at, null);
  assert.match(n.legal_validity.status, /unknown/i); assert.equal(n.legal_validity.valid_from, null); assert.equal(n.legal_validity.valid_to, null);
  assert.equal(n.eo.flag, 'eo_change_candidate'); assert.match(n.eo.reading, /candidate/i);
  assert.equal(n.eo.valid_pixels, 1905); assert.equal(n.eo.coverage_fraction, 1);
  assert.equal(n.heights.associated_observations, 3); assert.equal(n.heights.with_raw_height, 3);
  assert.equal(n.heights.heights_with_datum_and_type, 0); assert.equal(n.heights.with_observation_date, 0);
  assert.equal(n.heights.source_z_min, null); assert.match(n.heights.limitation, /do not define a legal volume/);
});

test('Nyeri inset: 100% coverage of three pixels is still insufficient', () => {
  const n = buildEvidenceNote(nyeri.context('NY_N12_000271'));
  assert.equal(n.source.map_sheet, '120/4/19/12'); assert.equal(n.source.inset, 'A');
  assert.equal(n.boundary.source_note, 'UNCONFIRMED'); assert.equal(n.boundary.map_evidence, 'STATUS_UNKNOWN');
  assert.equal(n.eo.flag, 'insufficient_data'); assert.match(n.eo.reading, /inconclusive/);
  assert.equal(n.eo.valid_pixels, 3); assert.equal(n.eo.coverage_fraction, 1); assert.equal(n.eo.changed_fraction, null);
});

test('Kisii: user classification date, source processing date and event timestamp stay separate', () => {
  const n = buildEvidenceNote(kisii.context('KS_RIM02_000001'));
  assert.equal(n.source.map_sheet, 'Kisii_2'); assert.match(n.source.sheet_label_basis, /folder/);
  assert.equal(n.source.dataset_version, 'original_source_sheet_snapshot'); assert.equal(n.source.source_fid, '0');
  assert.equal(n.boundary.working_type, 'general'); assert.match(n.boundary.evidence_source, /User classification/);
  assert.equal(n.boundary.classification_recorded_on, '2026-11-14');
  assert.equal(n.source_processing.processing_date, '2026-11-17');
  assert.equal(n.source_processing.events[0].recorded_at, '2026-11-17T05:50:26.296922+00:00');
  assert.equal(n.eo.flag, 'no_threshold_exceedance'); assert.match(n.eo.reading, /does not establish stability/);
  assert.equal(n.eo.valid_pixels, 22); assert.equal(n.eo.changed_fraction, 0);
  assert.equal(n.heights.associated_observations, 0); assert.equal(n.heights.source_z_min, 0); assert.equal(n.heights.source_z_max, 0);
  assert.equal(n.imagery.scene_acquisition_dates, null); assert.equal(n.legal_validity.valid_from, null);
  const z = buildEvidenceNote(kisii.context('KS_RIM05_000080'));
  assert.equal(z.eo.flag, 'insufficient_data'); assert.equal(z.eo.valid_pixels, 0); assert.equal(z.eo.coverage_fraction, 0);
});

test('the allowlist preserves identifiers, source versions and measured EO support on both complete active snapshots', () => {
  for (const s of [nyeri, kisii]) {
    assert.ok(s.parcels.size > 0);
    for (const [uid, feature] of s.parcels) {
      const context = s.context(uid), n = buildEvidenceNote(context), p = feature.properties;
      assert.equal(n.uid, uid); assert.equal(n.source.map_sheet, p.map_sheet); assert.equal(n.source.dataset_version, p.dataset_version);
      assert.equal(n.source.inset, p.source_attributes?.INSET || null); assert.equal(n.source.source_fid, p.source_fid);
      for (const k of ['flag','valid_pixels','coverage_fraction','changed_fraction','mean_ndvi_change']) assert.equal(n.eo[k], context.data.eo_signal[k]);
      assert.equal(n.heights.associated_observations, context.data.observations.length);
    }
  }
});

const uid = 'KS_RIM02_000999';
const minimal = () => ({study: 'kisii', datasetId: 'b'.repeat(64), data: {feature: {id: uid, properties: {uid}}}});

test('missing, malformed and unrecognised values do not manufacture evidence', () => {
  const c = minimal(), n = buildEvidenceNote(c);
  for (const v of [n.source.map_sheet, n.source.dataset_version, n.boundary.working_type, n.heights.with_raw_height,
    n.heights.associated_observations, n.eo.flag, n.eo.coverage_fraction, n.eo.valid_pixels, n.source_processing.events]) assert.equal(v, null);
  assert.match(n.boundary.evidence_source, /No classification evidence/);
  Object.assign(c.data.feature.properties, {processing_date: '2024-02-30', valid_to: '2021', valid_from: '2020-02-29'});
  c.data.history = [{uid, event_type: 'retained_source_ingested', recorded_at: 'n/a', not_legal_event: true},
    {uid: 'other', recorded_at: '1999-01-01', not_legal_event: true}, {uid, recorded_at: '2000-01-01', not_legal_event: false}];
  c.data.observations = [{nearest_parcel_uid: uid, elevation_original: 0}, {nearest_parcel_uid: 'other', elevation_original: 1}];
  for (const flag of ['new_flag', '__proto__', null]) {
    c.data.eo_signal = {flag, coverage_fraction: 1.5, valid_pixels: -1, changed_fraction: '0', mean_ndvi_change: NaN};
    const out = buildEvidenceNote(c);
    assert.equal(out.eo.flag, null); assert.match(out.eo.reading, /No recognised/);
    for (const k of ['coverage_fraction','valid_pixels','changed_fraction','mean_ndvi_change']) assert.equal(out.eo[k], null);
    assert.equal(out.source_processing.processing_date, null); assert.equal(out.source_processing.events.length, 1);
    assert.equal(out.source_processing.events[0].recorded_at, null);
    assert.equal(out.legal_validity.valid_from, '2020-02-29'); assert.equal(out.legal_validity.valid_to, null);
    assert.equal(out.heights.with_raw_height, 1); assert.equal(out.heights.associated_observations, 1);
  }
  assert.equal(buildEvidenceNote(), null); assert.equal(buildEvidenceNote({...c, study: 'nyeri'}), null);
  c.data.feature.id = 'other'; assert.equal(buildEvidenceNote(c), null);
});

test('note is a deterministic projection; extra fields, free text, geometry and raw observations stay private', () => {
  const c = structuredClone(kisii.context('KS_RIM05_000078'));
  const canary = '<private-canary>', p = c.data.feature.properties, o = c.data.observations[0];
  Object.assign(c.data, {account: canary, extra: canary});
  Object.assign(p, {source: canary, original_name: canary, owner: canary, source_attributes: {owner: canary, INSET: canary},
    boundary_type_evidence: canary, dataset_version: canary, map_sheet: canary, source_fid: canary});
  Object.assign(o, {original_csv_values: [canary], source_file: canary, point_id: canary, elevation_original: 12345.67891});
  Object.assign(c.data.history[0], {event_type: canary, description: canary, evidence_ref: canary});
  c.data.eo_signal.interpretation = canary;
  const before = structuredClone(c), n = buildEvidenceNote(c);
  assert.deepEqual(c, before); assert.deepEqual(buildEvidenceNote(c), n);
  assert.doesNotMatch(JSON.stringify(n), /private-canary|12345\.67891|source_attributes|original_csv_values|coordinates|"owner"/);
  assert.equal(n.heights.with_raw_height, 1);
});

// Tiny DOM double: check the native controls, scoped replacement and download payload without a browser library.
class Element {
  constructor(doc, tag) { this.ownerDocument = doc; this.tag = tag; this.children = []; this.attrs = {}; this.events = {}; }
  append(...nodes) { for (const n of nodes) { this.children.push(n); n.parent = this; } }
  remove() { if (this.parent) this.parent.children.splice(this.parent.children.indexOf(this), 1); this.parent = null; }
  replaceWith(n) { const p = this.parent; p.children.splice(p.children.indexOf(this), 1, n); n.parent = p; this.parent = null; }
  contains(n) { return n === this || this.children.some(c => c.contains(n)); }
  get isConnected() { return this === this.ownerDocument.root || !!this.parent?.isConnected; }
  querySelector(s) { assert.equal(s, ':scope > [data-evidence-folio]'); return this.children.find(c => 'data-evidence-folio' in c.attrs); }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(k, f) { this.events[k] = f; }
  click() { if (!this.disabled) this.events.click?.(); if (this.tag === 'a') this.ownerDocument.downloads.push(this.download); }
  set innerHTML(_) { throw new Error('No HTML parsing permitted'); }
}
function documentDouble() {
  const doc = {downloads: [], createElement(tag) { return new Element(this, tag); }};
  doc.root = doc.createElement('article'); return doc;
}

test('only the current card downloads; versioned JSON captures click time and cleans up its URL', async t => {
  const doc = documentDouble(), root = doc.root, blobs = [], revoked = [];
  t.mock.method(URL, 'createObjectURL', blob => { blobs.push(blob); return 'blob:local-note'; });
  t.mock.method(URL, 'revokeObjectURL', url => revoked.push(url));
  t.mock.method(globalThis, 'setTimeout', f => { f(); return 1; });
  t.mock.method(globalThis, 'fetch', () => assert.fail('The evidence card must not make requests'));
  root.append(doc.createElement('h2'));
  const old = mountEvidenceFolio(root, nyeri.context('NY_N12_000271'));
  const c = kisii.context('KS_RIM05_000078'), card = mountEvidenceFolio(root, c);
  const button = node => node.children.find(n => n.tag === 'button');
  assert.equal(root.children.length, 2); assert.equal(root.children[0].tag, 'h2'); assert.ok(!old.isConnected);
  assert.equal(button(card).type, 'button'); assert.match(button(card).textContent, /Download.*JSON/);
  assert.equal(card.children.find(n => n.tag === 'details').children[0].tag, 'summary');
  button(old).click(); assert.equal(blobs.length, 0); assert.equal(doc.downloads.length, 0);
  const start = Date.now(); button(card).click(); const end = Date.now();
  assert.deepEqual(doc.downloads, ['kisii-KS_RIM05_000078-evidence-v1.json']); assert.deepEqual(revoked, ['blob:local-note']);
  assert.equal(blobs.length, 1); assert.equal(blobs[0].type, 'application/json');
  const note = JSON.parse(await blobs[0].text()), time = Date.parse(note.generated_at);
  assert.ok(start <= time && time <= end); assert.deepEqual({...note, generated_at: null}, buildEvidenceNote(c));
  assert.equal(card.children.find(n => n.attrs.role === 'status').textContent, 'JSON download requested. The source record was not changed.');
  const bad = mountEvidenceFolio(root, {...c, datasetId: null}); assert.equal(button(bad).disabled, true);
  button(bad).click(); assert.equal(blobs.length, 1);
});
