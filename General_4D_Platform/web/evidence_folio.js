// A projection of one already-authorised parcel detail, never a copy of the API response.
// No requests, storage, global selection, or source mutations.
const SIGNALS = new Map([
  ['eo_change_candidate', 'Candidate for review: the vegetation difference met the parcel screening threshold.'],
  ['no_threshold_exceedance', 'The parcel screening threshold was not reached. This does not establish stability.'],
  ['insufficient_data', 'Too little support for the parcel screen. The result is inconclusive.'],
]);
const EVENT_TYPES = ['retained_source_ingested', 'selected_source_ingested', 'source_reference_preserved',
  'source_sheet_snapshot_ingested', 'eo_proxy_model_executed'];
const IMAGERY_NOTE = 'Scene acquisition dates are not supplied in this parcel detail. See Earth observation for dated study layers; a composite is not a parcel event.';
const HEIGHT_NOTE = 'Nearby observations are screening associations, not surveyed parcel limits. Raw heights and shape Z values do not define a legal volume.';
const finite = value => Number.isFinite(value) ? value : null;
const fraction = value => Number.isFinite(value) && value >= 0 && value <= 1 ? value : null;
const allowed = (value, options) => options.includes(value) ? value : null;
const matching = (value, pattern) => typeof value === 'string' && pattern.test(value) ? value : null;

// Preserve source precision and offset, including date-only values. Never complete a partial date.
function sourceTime(value) {
  if (!matching(value, /^\d{4}-\d\d-\d\d(?:T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d))?$/)) return null;
  const day = value.slice(0, 10), parsed = new Date(day + 'T00:00:00Z');
  if (!Number.isFinite(parsed.getTime()) || parsed.toISOString().slice(0, 10) !== day) return null;
  return Number.isFinite(Date.parse(value)) ? value : null;
}

function boundaryEvidence(study, p) {
  const kisii = study === 'kisii';
  const sourceNote = allowed(p.boundary_note, kisii ? ['GENERAL_USER_CONFIRMED'] : ['FIXED_MAP', 'UNCONFIRMED']);
  const mapEvidence = !kisii ? allowed(p.source_attributes?.BND_EVID, ['PRINTED_MAP', 'STATUS_UNKNOWN']) : null;
  const recorded = kisii && typeof p.boundary_type_evidence === 'string'
    ? sourceTime(/^Explicit user confirmation recorded (\d{4}-\d\d-\d\d)$/.exec(p.boundary_type_evidence)?.[1]) : null;
  let basis = 'No classification evidence supplied in this record.';
  if (kisii && (sourceNote || recorded)) basis = 'User classification for this study, not a legal determination.';
  if (!kisii && (sourceNote || mapEvidence)) basis = 'Nyeri source map notes, not legal verification of a fixed boundary.';
  return {working_type: allowed(p.boundary_type, ['general', 'unconfirmed', 'fixed']), evidence_source: basis,
    source_note: sourceNote, map_evidence: mapEvidence, classification_recorded_on: recorded};
}

function eoEvidence(signal) {
  const flag = SIGNALS.has(signal?.flag) ? signal.flag : null;
  return {
    flag, reading: SIGNALS.get(flag) ?? 'No recognised parcel screening result supplied.',
    valid_pixels: Number.isSafeInteger(signal?.valid_pixels) && signal.valid_pixels >= 0 ? signal.valid_pixels : null,
    coverage_fraction: fraction(signal?.coverage_fraction), changed_fraction: fraction(signal?.changed_fraction),
    mean_ndvi_change: finite(signal?.mean_ndvi_change),
    limitation: 'The screen measures vegetation differences in valid pixels, not legal boundary change.',
  };
}

function heightEvidence(observations, uid, p) {
  const linked = Array.isArray(observations) ? observations.filter(o => o?.nearest_parcel_uid === uid) : null;
  const heights = linked?.filter(o => Number.isFinite(o.elevation_original));
  const nonblank = v => typeof v === 'string' && v.trim().length > 0;
  return {
    associated_observations: linked?.length ?? null, with_raw_height: heights?.length ?? null,
    heights_with_datum_and_type: heights?.filter(o => nonblank(o.vertical_datum) && nonblank(o.height_type)).length ?? null,
    with_observation_date: linked?.filter(o => sourceTime(o.observation_date)).length ?? null,
    source_z_min: finite(p.source_z_min), source_z_max: finite(p.source_z_max), limitation: HEIGHT_NOTE,
  };
}

/** Pure, allowlisted builder. Null means the detail does not identify a representation in this case.
 * Missing evidence is null, not zero. The download handler alone adds the note's generation time. */
export function buildEvidenceNote({study, datasetId, data} = {}) {
  if (study !== 'nyeri' && study !== 'kisii') return null;
  const p = data?.feature?.properties, kisii = study === 'kisii';
  const uid = matching(p?.uid, kisii ? /^KS_RIM\d{2}_\d{6}$/ : /^NY_(?:N\d{2}K?|B\d{2}[SI]\d+)_\d{6}$/);
  if (!uid || (data.feature.id != null && data.feature.id !== uid)) return null;
  const from = sourceTime(p.valid_from), to = sourceTime(p.valid_to);
  const history = Array.isArray(data.history) ? data.history.filter(e => e?.uid === uid && e.not_legal_event === true)
    .map(e => ({event_type: allowed(e.event_type, EVENT_TYPES), recorded_at: sourceTime(e.recorded_at)})) : null;
  return {
    schema_version: 1, note_type: 'parcel_evidence', generated_at: null,
    purpose: 'Read-only parcel evidence note. The generation time is the time of export, not a source date. This note is not proof of title.',
    study, dataset_id: matching(datasetId, /^[a-f0-9]{64}$/), uid,
    source: {
      map_sheet: matching(p.map_sheet, kisii ? /^kisii_\d{1,3}$/i : /^(?:\d+(?:\/\d+){3}|BLOCK\d+\/(?:S|INSET)\d+|SHEET\d+(?:\/UNCONF)?)$/),
      sheet_label_basis: kisii && p.source_sheet_label_status === 'Derived from source folder, not independently authenticated RIM sheet identifier'
        ? 'Source folder label; not an authenticated RIM sheet identifier.' : null,
      inset: kisii ? null : matching(p.source_attributes?.INSET, /^(?:[A-Z]|[A-Z]?\d{1,3})$/),
      dataset_version: allowed(p.dataset_version, kisii ? ['original_source_sheet_snapshot'] : ['retained_source_candidate', 'user_selected_sheet5']),
      source_fid: matching(p.source_fid, /^\d{1,9}$/),
    },
    source_processing: {processing_date: sourceTime(p.processing_date), events: history},
    imagery: {scene_acquisition_dates: null, scope: IMAGERY_NOTE},
    legal_validity: {status: from || to ? 'Source date recorded; legal validity not independently verified.' : 'Unknown: no legal validity dates supplied.',
      valid_from: from, valid_to: to},
    boundary: boundaryEvidence(study, p), eo: eoEvidence(data.eo_signal), heights: heightEvidence(data.observations, uid, p),
  };
}

const pct = n => n == null ? null : n.toLocaleString(undefined, {style: 'percent', maximumFractionDigits: 2});

/** Call synchronously inside chooseParcel, after its post-await selection/study/session checks.
 * datasetId comes from the matching authorised studies entry, not the currently visible map. */
export function mountEvidenceFolio(root, {study, datasetId, data}) {
  const note = buildEvidenceNote({study, datasetId, data});
  const doc = root.ownerDocument;
  const el = (tag, text) => {
    const n = doc.createElement(tag);
    if (text != null) n.textContent = String(text);
    return n;
  };
  function fields(parent, rows) {
    const list = el('dl'); list.className = 'kv';
    for (const [label, value] of rows) list.append(el('dt', label), el('dd', value ?? 'Not recorded'));
    parent.append(list);
  }
  const card = el('section'); card.setAttribute('data-evidence-folio', '');
  card.setAttribute('aria-label', 'Selected parcel evidence');
  const previous = root.querySelector(':scope > [data-evidence-folio]');
  if (previous) previous.replaceWith(card); else root.append(card);
  card.append(el('h3', 'Parcel evidence note'));
  if (!note) {
    card.append(el('p', 'Evidence unavailable: select a representation identified in this study.'));
    return card;
  }
  const {boundary, heights, eo, source, source_processing: processing, legal_validity: legal} = note;
  card.append(el('p', `${study === 'kisii' ? 'Kisii' : 'Nyeri'} / ${source.map_sheet ?? 'Sheet not recorded'} / ${note.uid}`));
  fields(card, [['Working boundary type', boundary.working_type], ['Classification evidence', boundary.evidence_source],
    ...(boundary.source_note || boundary.map_evidence ? [['Source note', [boundary.source_note, boundary.map_evidence].filter(Boolean).join(' / ')]] : []),
    ...(boundary.classification_recorded_on ? [['Classification recorded on', boundary.classification_recorded_on]] : []),
    ['Legal validity', legal.status], ...(legal.valid_from || legal.valid_to ? [['Valid from', legal.valid_from], ['Valid to', legal.valid_to]] : [])]);

  card.append(el('h4', 'What the imagery supports'), el('p', eo.reading));
  fields(card, [['Valid joint pixels counted', eo.valid_pixels], ['Joint coverage of this outline', pct(eo.coverage_fraction)],
    ['Valid pixels meeting the difference threshold', pct(eo.changed_fraction)],
    ['Mean vegetation index difference (NDVI)', eo.mean_ndvi_change?.toFixed(3)]]);
  card.append(el('p', eo.limitation), el('p', note.imagery.scope));

  card.append(el('h4', 'Height evidence'));
  fields(card, [['Associated observations', heights.associated_observations], ['With a raw height', heights.with_raw_height],
    ['Heights with both datum and type', heights.heights_with_datum_and_type], ['Dated observations', heights.with_observation_date],
    ...(heights.source_z_min != null || heights.source_z_max != null ? [['Source shape Z (min / max)', `${heights.source_z_min ?? 'Unknown'} / ${heights.source_z_max ?? 'Unknown'}`]] : [])]);
  card.append(el('p', heights.limitation));

  const details = el('details'); details.append(el('summary', 'Source version and processing dates'));
  fields(details, [['Dataset snapshot ID', note.dataset_id], ['Source version', source.dataset_version],
    ['Source sheet', source.map_sheet], ...(source.sheet_label_basis ? [['Sheet label basis', source.sheet_label_basis]] : []),
    ['Inset', source.inset], ['Source row / FID', source.source_fid], ['Source processing date', processing.processing_date]]);
  if (processing.events?.length) {
    const events = el('ul');
    for (const e of processing.events) events.append(el('li', `${e.event_type?.replaceAll('_', ' ') ?? 'Source event'}: ${e.recorded_at ?? 'Recorded time unknown'}`));
    details.append(el('p', 'Recorded processing events (not imagery or legal dates)'), events);
  } else details.append(el('p', 'No processing events supplied for this representation.'));
  card.append(details);

  const download = el('button', 'Download evidence note (JSON)'); download.type = 'button';
  download.disabled = !note.dataset_id;
  const status = el('p', download.disabled ? 'Download unavailable: the dataset snapshot ID is missing or invalid.' : 'The JSON records when you download it, separately from source times.');
  status.setAttribute('role', 'status');
  download.addEventListener('click', () => {
    if (download.disabled || !card.isConnected || !root.contains(card)) return;
    const text = JSON.stringify({...note, generated_at: new Date().toISOString()}, null, 2);
    const link = el('a'); let url;
    try {
      url = URL.createObjectURL(new Blob([text], {type: 'application/json'}));
      link.href = url; link.download = `${study}-${note.uid}-evidence-v${note.schema_version}.json`;
      link.hidden = true; card.append(link); link.click();
      status.textContent = 'JSON download requested. The source record was not changed.';
    } catch {
      status.textContent = 'The browser could not start the download. The source record was not changed.';
    } finally {
      link.remove(); if (url) setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  });
  card.append(download, status);
  return card;
}
