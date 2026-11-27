// Dated EO evidence only. No map layers, study discovery, storage or network on mount.
const list = value => Array.isArray(value) ? value : [];
const positive = value => Number.isSafeInteger(value) && value > 0;
const pct = fraction => `${(100 * fraction).toFixed(2)}%`;
const number = n => n.toLocaleString('en-GB');
const day = instant => new Date(instant).toISOString().slice(0, 10);
const dateSpan = range => range.map(day).join(' to ');
const unavailable = reason => ({reason});

// The manifests contain UTC observations with sub-second precision. Date.parse alone
// normalises some impossible calendar dates and accepts ambiguous local dates.
function instant(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d\d-\d\d(?:T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,9})?Z)?$/.test(value)) return NaN;
  const time = Date.parse(value);
  return Number.isFinite(time) && day(time) === value.slice(0, 10) ? time : NaN;
}
function range(value) {
  if (!Array.isArray(value) || value.length !== 2) return null;
  const [start, end] = value.map(instant);
  return start <= end ? [start, end] : null;
}
function geographicBounds(b) {
  return Array.isArray(b) && b.length === 4 && b.every(Number.isFinite) &&
    -180 <= b[0] && b[0] < b[2] && b[2] <= 180 && -90 <= b[1] && b[1] < b[3] && b[3] <= 90;
}
function isListed(files, filename) {
  return list(files).some(f => f === filename || [f?.name, f?.filename, f?.path].includes(filename));
}
function inspect(layer, status) {
  const year = /^rgb_(\d{4})$/.exec(layer.id)?.[1];
  if (!year || layer.image !== `rgb_${year}.png` || !isListed(status.files, layer.image))
    return unavailable('An RGB filename is missing or is not an allowed PNG for this epoch.');
  if (!/\bSentinel-2\b/i.test(layer.title) || !geographicBounds(layer.bounds_wgs84) ||
      (layer.crs != null && layer.crs !== 'EPSG:4326'))
    return unavailable(`The ${year} Sentinel image or its geographic extent/CRS cannot be verified.`);
  const matches = list(status.epochs).filter(e => e?.epoch === year);
  const e = matches[0];
  if (matches.length !== 1 || e.signature !== status.grid.signature)
    return unavailable(`The ${year} composite does not identify a unique epoch on the study grid.`);
  const observed = range(layer.date_range), requested = range(e.requested_range);
  const scenes = list(e.actual_dates).map(instant).sort((a, b) => a - b);
  if (!observed || !requested || !scenes.length || scenes.some(t => !Number.isFinite(t) || !day(t).startsWith(year + '-')) ||
      scenes[0] !== observed[0] || scenes.at(-1) !== observed[1])
    return unavailable(`The ${year} acquisition dates are missing, invalid or disagree with the scene record.`);
  if (!positive(e.scene_count) || e.scene_count !== scenes.length || !positive(e.minimum_clear_observations) ||
      e.minimum_clear_observations > e.scene_count || !positive(e.aoi_pixels) || !positive(e.valid_pixels) || e.valid_pixels > e.aoi_pixels ||
      !Number.isFinite(e.coverage_fraction) || e.coverage_fraction <= 0 || e.coverage_fraction > 1 ||
      Math.abs(e.valid_pixels / e.aoi_pixels - e.coverage_fraction) > 0.0001)
    return unavailable(`Clear-observation support or valid pixel coverage cannot be confirmed for ${year}.`);
  const legend = layer.legend?.[0]?.label;
  if (typeof legend !== 'string' || !legend.trim()) return unavailable(`The ${year} RGB display scale is not documented.`);
  return {year, image: layer.image, observed, requested, scenes, bounds: layer.bounds_wgs84, legend,
    valid: e.valid_pixels, total: e.aoi_pixels, coverage: e.coverage_fraction, minimum: e.minimum_clear_observations};
}

// Only this case's already-authorised EO response is considered. Select outermost
// comparable dates, never an NDVI/classification image or an unrelated map backdrop.
export function selectEpochPair(study, data) {
  const {status, layers} = data ?? {};
  if (!['partial', 'completed'].includes(status?.state) || status.stage_states?.composites !== 'completed')
    return unavailable('This case has no completed Sentinel RGB composite run.');
  if (typeof study !== 'string' || !/^[a-z0-9_-]+$/.test(study) || typeof status.case_study !== 'string' || status.case_study.toLowerCase() !== study)
    return unavailable('The EO record does not match the selected case.');
  const rgb = list(layers?.layers).filter(l => l?.kind === 'rgb' && l.status === 'completed');
  if (rgb.length < 2) return unavailable('Fewer than two completed RGB layers are listed for this case.');
  if (new Set(rgb.map(l => l.id)).size !== rgb.length) return unavailable('The case lists duplicate RGB epoch identifiers.');
  const grid = status.grid;
  // PNG edges are geographic, NOT grid.bounds (projected metres). Both snapshots
  // explicitly document this reprojection in layers.notes; do not assume it for unknown products.
  const geoPNGs = list(layers.notes).some(n => typeof n === 'string' && /^All PNGs (?:genuinely )?reprojected to EPSG:4326; bounds are their geographic grid edges\./i.test(n));
  const t = grid?.transform;
  if (!geoPNGs || !/^EPSG:\d+$/.test(grid?.crs) || !/^[0-9a-f]{64}$/.test(grid?.signature) ||
      !Number.isFinite(grid.resolution_m) || grid.resolution_m <= 0 || !Array.isArray(t) || t.length !== 6 ||
      !t.every(Number.isFinite) || t[0] !== grid.resolution_m || t[1] !== 0 || t[3] !== 0 || t[4] !== -grid.resolution_m)
    return unavailable('A common north-up grid and geographic PNG projection cannot be verified.');
  const records = rgb.map(l => inspect(l, status));
  const candidates = records.filter(r => !r.reason).sort((a, b) => a.observed[0] - b.observed[0]);
  let reason = records.find(r => r.reason)?.reason || 'Two distinct, non-overlapping acquisition windows are required.';
  const latestFirst = [...candidates].reverse();
  for (const a of candidates) for (const b of latestFirst) {
    if (a.observed[1] >= b.observed[0] || a.year === b.year) continue;
    if (!a.bounds.every((v, i) => v === b.bounds[i]) || a.total !== b.total) {
      reason = 'The geographic extents or study pixel masks differ; the images cannot be placed side by side at the same scale.';
      continue;
    }
    if (a.legend !== b.legend) { reason = 'The two RGB images do not use the same documented display scale.'; continue; }
    // The run-level change metric describes the pair only when exactly two epochs exist.
    const change = status.epochs.length === 2 ? status.metrics?.change : null;
    let joint = null;
    if (change?.joint_valid_pixels === 0 || change?.joint_coverage_fraction === 0)
      return unavailable('There are no pixels with valid observations in both epochs.');
    if (positive(change?.joint_valid_pixels) && change.joint_valid_pixels <= Math.min(a.valid, b.valid) &&
        change.joint_valid_pixels >= a.valid + b.valid - a.total && Number.isFinite(change.joint_coverage_fraction) &&
        change.joint_coverage_fraction <= 1 && change.joint_coverage_fraction > 0 &&
        Math.abs(change.joint_valid_pixels / a.total - change.joint_coverage_fraction) <= 0.0001)
      joint = {valid: change.joint_valid_pixels, coverage: change.joint_coverage_fraction};
    if (!joint && a.valid + b.valid <= a.total) { reason = 'No shared area of valid observations can be confirmed for the two epochs.'; continue; }
    return {label: status.case_study, pair: [a, b], joint, resolution: grid.resolution_m, analysisCRS: grid.crs};
  }
  return unavailable(reason);
}

const styles = `
.epochPair{margin-block:1rem;padding-block:.75rem;border-block:1px solid var(--soft-line,currentColor);min-width:0;overflow-wrap:anywhere}
.epochPair h3,.epochPair h4{margin:.2rem 0}.epochPair p{font-size:.875rem;line-height:1.45;margin:.45rem 0}
.epochPair summary{cursor:pointer;padding-block:.65rem;min-height:44px}.epochPair button{max-width:100%}
.epochPair .epochControls{display:flex;flex-wrap:wrap;gap:.4rem}
.epochPair .epochImages{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.5rem;align-items:start}
.epochPair [hidden]{display:none!important}.epochPair .epochWindow{min-width:0}
.epochPair [data-native=true] .epochWindow{overflow:auto;max-height:16rem;overscroll-behavior:contain}
.epochPair [data-native=true] img{max-width:none}
.epochPair figure{min-width:0;margin:.4rem 0}.epochPair figcaption{font-weight:600;padding-block:.25rem}
.epochPair img{display:block;width:auto;height:auto;max-width:100%;margin-inline:auto;object-fit:contain;filter:none;opacity:1}
.epochPair .epochReadout{border-inline-start:2px solid var(--line,currentColor);padding-inline-start:.65rem;margin-block:.75rem}
`;
let serial = 0;

/** Mount in a fresh EO-pane container. study: active key; data: response to GET eo;
 * assetUrl(name): a study-scoped root-relative path; isCurrent(): session AND render still current.
 * Removing the container invalidates pending image callbacks. No teardown call required.
 */
export function mountEpochPair(container, {study, data, assetUrl, isCurrent}) {
  if (typeof isCurrent !== 'function' || !isCurrent()) return;
  const doc = container.ownerDocument;
  const el = (tag, text) => { const n = doc.createElement(tag); if (text !== undefined) n.textContent = text; return n; };
  const root = el('section'); root.className = 'epochPair'; root.dataset.epochPair = '';
  root.setAttribute('aria-label', 'Dated Sentinel RGB comparison');
  const result = selectEpochPair(study, data);
  root.append(el('style', styles), el('h3', 'Compare Sentinel-2 imagery'));
  container.append(root);
  if (result.reason) {
    const note = el('p', `Comparison unavailable for ${study}. ${result.reason}`); note.setAttribute('role', 'status'); root.append(note); return;
  }
  const {pair, label, joint, resolution, analysisCRS} = result;
  const years = pair.map(r => r.year).join(' and ');
  const toggle = el('button', 'Open image pair'); toggle.type = 'button'; toggle.dataset.epochToggle = '';
  const pane = el('div'); pane.id = `epoch-images-${++serial}`; pane.className = 'epochImages'; pane.hidden = true;
  toggle.setAttribute('aria-controls', pane.id); toggle.setAttribute('aria-expanded', 'false');
  const native = el('button', 'Native pixel view'); native.type = 'button'; native.hidden = true;
  native.setAttribute('aria-controls', pane.id); native.setAttribute('aria-pressed', 'false');
  const message = el('p', 'Images load only when opened.'); message.setAttribute('role', 'status');
  const record = el('details'); record.dataset.epochRecord = '';
  record.append(el('summary', 'Acquisition dates and coverage'));
  for (const r of pair) {
    const row = el('div'); row.className = 'epochReadout';
    row.append(el('h4', `${r.year} observations`), el('p', `Acquired ${dateSpan(r.observed)} (UTC). Requested window: ${dateSpan(r.requested)}.`),
      el('p', `${r.scenes.length} scenes: ${r.scenes.map(day).join(', ')}. Each valid pixel has at least ${r.minimum} clear observations.`),
      el('p', `Valid: ${number(r.valid)} of ${number(r.total)} study pixels (${pct(r.coverage)}).`));
    record.append(row);
  }
  const [west, south, east, north] = pair[0].bounds.map(v => v.toFixed(6));
  record.append(el('p', joint ? `Valid in both epochs: ${number(joint.valid)} study pixels (${pct(joint.coverage)}).` : 'Joint valid coverage is not confirmed.'),
    el('p', `North-up PNGs in EPSG:4326 share one extent: west ${west}°, east ${east}°, south ${south}°, north ${north}°. Coverage is measured on the ${resolution} m analysis grid (${analysisCRS}).`),
    el('p', pair[0].legend), el('p', `Contains modified Copernicus Sentinel data (${years}), Sentinel-2 Level-2A via Microsoft Planetary Computer. The RGB values are medians, not a single exposure.`));
  const controls = el('div'); controls.className = 'epochControls'; controls.append(toggle, native);
  root.append(el('p', `${label}, ${years}. These are observation dates, not legal validity dates.`), controls, pane, message, record,
    el('p', 'Seasonal vegetation, cloud and processing differences can affect colour. These images cannot establish parcel boundaries or legal change.'));

  let ticket = 0, images = [], windows = [];
  const current = () => root.isConnected && root.parentNode === container && isCurrent();
  native.onclick = () => {
    if (!current() || native.hidden) return;
    const on = pane.dataset.native !== 'true'; pane.dataset.native = String(on); native.setAttribute('aria-pressed', String(on));
    for (const view of windows) { view.tabIndex = on ? 0 : -1; view.scrollLeft = view.scrollTop = 0; }
    message.textContent = on ? 'Native pixels. Scroll either image, or focus it and use the arrow keys. Both views move together.' : 'Showing the full, shared extent again.';
  };
  function close(text) {
    ++ticket;
    for (const img of images) { img.onload = img.onerror = null; img.removeAttribute('src'); }
    images = []; windows = []; pane.replaceChildren(); pane.hidden = true; pane.dataset.native = 'false';
    native.hidden = true; native.setAttribute('aria-pressed', 'false');
    toggle.textContent = 'Open image pair'; toggle.setAttribute('aria-expanded', 'false'); message.textContent = text;
  }
  toggle.onclick = () => {
    if (!current()) return;
    if (!pane.hidden) { close('Image pair closed.'); return; }
    // Validate BOTH destinations before assigning either src. Only the existing
    // same-origin authenticated route is allowed; no redirects constructed here.
    let urls;
    try {
      urls = pair.map(r => {
        const path = `/api/studies/${study}/eo/assets/${r.image}`;
        if (assetUrl(r.image) !== path) throw new Error();
        return path;
      });
    } catch { message.textContent = 'Comparison unavailable: an image address is not on the selected case’s local asset route.'; return; }
    if (!current()) return;
    const attempt = ++ticket;
    const live = () => attempt === ticket && current();
    pane.hidden = false; toggle.textContent = 'Close image pair'; toggle.setAttribute('aria-expanded', 'true');
    message.textContent = `Loading both ${label} images…`;
    let loaded = 0;
    images = pair.map(r => {
      const img = el('img'); img.referrerPolicy = 'no-referrer'; img.decoding = 'async';
      img.alt = `${label}, Sentinel-2 median RGB, ${dateSpan(r.observed)} UTC; north up, ${pct(r.coverage)} valid study coverage.`;
      img.onerror = () => { if (live()) close(`The ${r.year} image could not be loaded. No pair is shown. Check your session before reopening.`); };
      img.onload = () => {
        if (!live()) return;
        img.onload = null;
        if (++loaded !== 2) return;
        const [a, b] = images;
        if (!positive(a.naturalWidth) || !positive(a.naturalHeight) || a.naturalWidth !== b.naturalWidth || a.naturalHeight !== b.naturalHeight) {
          close('Comparison unavailable: the PNG pixel dimensions differ or cannot be read.'); return;
        }
        pair.forEach((epoch, i) => {
          const figure = el('figure'); figure.dataset.epochYear = epoch.year;
          const view = el('div'); view.className = 'epochWindow'; view.tabIndex = -1;
          view.setAttribute('role', 'group'); view.setAttribute('aria-label', `${label}, ${epoch.year} image`);
          view.append(images[i]); windows.push(view);
          view.onscroll = () => {
            if (!live() || pane.dataset.native !== 'true') return;
            const other = windows[1 - i];
            if (other.scrollLeft !== view.scrollLeft) other.scrollLeft = view.scrollLeft;
            if (other.scrollTop !== view.scrollTop) other.scrollTop = view.scrollTop;
          };
          figure.append(el('figcaption', epoch.year), view, el('p', `Acquired ${dateSpan(epoch.observed)}`)); pane.append(figure);
        });
        native.hidden = false;
        message.textContent = `Both images loaded, north up. Each original is ${a.naturalWidth} × ${a.naturalHeight} pixels. Transparent areas lack valid coverage.`;
      };
      return img;
    });
    images.forEach((img, i) => { if (live()) img.src = urls[i]; });
  };
}
