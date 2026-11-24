// Context imagery is opt-in; it is not a dated EO measurement or legal evidence.
import TileLayer from 'ol/layer/Tile.js';
import XYZ from 'ol/source/XYZ.js';

export const WORLD_IMAGERY = Object.freeze({
  url: 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
  metadata: 'https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer',
  credit: 'Source: Esri, Vantor, Earthstar Geographics, and the GIS User Community',
});

export function setupBasemap(map, isSignedIn) {
  const $ = id => document.getElementById(id);
  const select = $('basemapSelect'), consent = $('externalImageryConsent');
  const status = $('basemapStatus'), credits = $('imageryCredits');
  const layer = new TileLayer({visible: false, preload: 0});
  map.getLayers().insertAt(0, layer); // Dated EO, parcels and RTK remain above it.
  let source = null, generation = 0, failed = false, loaded = false, pending = 0;
  const inFlight = new Set();

  function stop() {
    generation++;
    layer.setVisible(false);
    layer.setSource(null);
    for (const image of inFlight) {
      image.src = 'data:image/gif;base64,R0lGODlhAQABAAD/ACwAAAAAAQABAAACADs=';
    }
    inFlight.clear();
    source?.dispose();
    source = null;
    failed = loaded = false;
    pending = 0;
    credits.hidden = true;
  }

  function report() {
    if (failed) status.textContent = 'Some satellite tiles did not load. Coverage may be incomplete. Parcels remain visible; use Parcel-only to remove the background.';
    else if (pending) status.textContent = 'Loading satellite context… Tile requests share the viewed area with Esri.';
    else if (loaded) status.textContent = 'Satellite tiles loaded. Acquisition dates and local resolution are not verified; this background is not evidence of parcel change.';
  }

  function apply() {
    if (!isSignedIn() || select.value !== 'satellite' || !consent.checked) {
      stop();
      status.textContent = !isSignedIn() ? 'Sign in to use the study map.' : select.value === 'satellite'
        ? 'Further external imagery requests are disabled. Allow tile requests to load satellite context; turning them off does not erase earlier provider records.'
        : 'Parcel-only view. No external satellite imagery requests are active.';
      return;
    }
    if (source) return;
    const epoch = ++generation;
    status.textContent = 'Loading satellite context…';
    credits.hidden = false;
    source = new XYZ({
      url: WORLD_IMAGERY.url,
      maxZoom: 17, // Reuse broader available context instead of unsupported fine-zoom tiles.
      wrapX: false,
      crossOrigin: 'anonymous', // Do not send cross-origin credentials.
      attributions: WORLD_IMAGERY.credit,
      attributionsCollapsible: false,
      tileLoadFunction(tile, url) {
        if (epoch !== generation || !isSignedIn() || !consent.checked) return;
        const image = tile.getImage();
        image.referrerPolicy = 'no-referrer';
        inFlight.add(image);
        const done = () => inFlight.delete(image);
        image.addEventListener('load', done, {once: true});
        image.addEventListener('error', done, {once: true});
        image.src = url;
      },
    });
    source.on('tileloadstart', () => {if (epoch === generation) {pending++; report();}});
    source.on('tileloadend', () => {if (epoch === generation) {loaded = true; pending = Math.max(0, pending - 1); report();}});
    source.on('tileloaderror', () => {if (epoch === generation) {failed = true; pending = Math.max(0, pending - 1); report();}});
    layer.setSource(source);
    layer.setVisible(true);
  }

  select.addEventListener('change', apply);
  consent.addEventListener('change', apply);
  $('parcelOnly').addEventListener('click', () => {select.value = 'none'; apply();});
  return {setReady(ready) { select.disabled = !ready; consent.disabled = !ready; $('parcelOnly').disabled = !ready; if (!ready) stop(); }, reset() {
    select.value = 'none';
    consent.checked = false;
    stop();
    status.textContent = 'Parcel-only view. External satellite imagery is off.';
  }};
}
