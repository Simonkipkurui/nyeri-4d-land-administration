// Objective 3 addition 14 (December 2026): a 3D view of sectional units (LADM Part 2 legal spaces).
// CesiumJS (Apache 2.0) is loaded only when the 3D view is opened, from /app/cesium/, so the 2D client stays small.
// The globe is a smooth ellipsoid: terrain is not modelled, and unit heights are drawn above the plan's height datum.
let loading = null, viewer = null, box = null;
const esc = (x) => String(x ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const UNIT_COLOURS = ['#1b9e77', '#d95f02', '#7570b3', '#e7298a', '#66a61e', '#e6ab02', '#1f78b4', '#a6761d', '#b2df8a', '#fb9a99'];

export function loadCesium() {
  if (window.Cesium) return Promise.resolve(window.Cesium);
  if (loading) return loading;
  window.CESIUM_BASE_URL = '/app/cesium/';
  loading = new Promise((resolve, reject) => {
    const css = document.createElement('link'); css.rel = 'stylesheet'; css.href = '/app/cesium/Widgets/widgets.css'; document.head.append(css);
    const sc = document.createElement('script'); sc.src = '/app/cesium/Cesium.js'; sc.async = true;
    sc.onload = () => (window.Cesium ? resolve(window.Cesium) : reject(new Error('the 3D library did not start')));
    sc.onerror = () => { loading = null; sc.remove(); reject(new Error('the 3D library could not be loaded (it needs a connection the first time)')); };
    document.head.append(sc);
  });
  return loading;
}

export function close3d() {
  if (viewer && !viewer.isDestroyed()) viewer.destroy();
  viewer = null; if (box) box.remove(); box = null;
}

const polys = (g) => (!g ? [] : g.type === 'Polygon' ? [g.coordinates] : g.type === 'MultiPolygon' ? g.coordinates : []);

/**
 * Open the 3D view over the map.
 * opts: { host, title, units: FeatureCollection (EPSG:4326, properties label/level/z_floor/z_ceiling/unit_kind|kind/floor_area_m2),
 *         parcel: GeoJSON geometry of the parcel (EPSG:4326), datum, imagery: { layers, overlay: { layers, params } }, t: strings }
 */
export async function open3d(opts) {
  const t = opts.t;
  close3d();
  box = document.createElement('div'); box.id = 'v3d'; box.setAttribute('role', 'dialog'); box.setAttribute('aria-label', t.title3d);
  box.innerHTML = `<div class="v3dbar"><b>${esc(opts.title)}</b>
      <label>${esc(t.showlevel)} <select id="v3dlevel"><option value="">${esc(t.alllevels)}</option></select></label>
      <label class="chk"><input type="checkbox" id="v3dspread"> ${esc(t.spread)}</label>
      ${opts.buildings && opts.buildings.features && opts.buildings.features.length ? `<label class="chk"><input type="checkbox" id="v3dbld" checked> ${esc(t.showbld)}</label>` : ''}
      <button type="button" class="secondary" id="v3dclose">${esc(t.close)}</button></div>
    <div id="v3dc"><p class="v3dmsg">${esc(t.loading3d)}</p></div><p class="v3dnote small" id="v3dnote"></p>`;
  opts.host.append(box);
  box.querySelector('#v3dclose').onclick = close3d;
  box.addEventListener('keydown', (e) => { if (e.key === 'Escape') close3d(); });
  let Cesium;
  try { Cesium = await loadCesium(); } catch (e) { box.querySelector('#v3dc').innerHTML = `<p class="v3dmsg err">${esc(e.message)}</p>`; return; }
  if (!box) return;   // closed while loading
  const holder = box.querySelector('#v3dc'); holder.innerHTML = '';
  const merc = new Cesium.WebMercatorTilingScheme();
  const wms = (layers, params, png) => new Cesium.WebMapServiceImageryProvider({ url: '/ogc/ms', layers, tilingScheme: merc, tileWidth: 512, tileHeight: 512,
    parameters: Object.assign({ format: png ? 'image/png' : 'image/jpeg', transparent: !!png }, params || {}) });
  try {
    viewer = new Cesium.Viewer(holder, {
      baseLayer: opts.imagery && opts.imagery.layers ? new Cesium.ImageryLayer(wms(opts.imagery.layers)) : false,
      terrainProvider: new Cesium.EllipsoidTerrainProvider(), baseLayerPicker: false, geocoder: false, homeButton: false, sceneModePicker: false,
      navigationHelpButton: false, animation: false, timeline: false, fullscreenButton: false, infoBox: true, selectionIndicator: true, requestRenderMode: true,
    });
  } catch (e) { holder.innerHTML = `<p class="v3dmsg err">${esc(t.nowebgl)}</p>`; return; }
  if (opts.imagery && opts.imagery.overlay) viewer.imageryLayers.addImageryProvider(wms(opts.imagery.overlay.layers, opts.imagery.overlay.params, true)).alpha = 0.8;
  viewer.scene.globe.depthTestAgainstTerrain = false;
  viewer.scene.skyAtmosphere.show = false;

  const feats = (opts.units && opts.units.features) || [];
  const zf = feats.map((f) => Number(f.properties.z_floor)).filter(Number.isFinite);
  const ground = (opts.datum || 'ground') === 'ground';
  const base = !ground && zf.length ? Math.min(...zf) : 0;     // other datums: the lowest floor is drawn at ground level
  const levels = [...new Set(feats.map((f) => f.properties.level).filter((x) => x != null))].sort((a, b) => a - b);
  const sel = box.querySelector('#v3dlevel');
  levels.forEach((l) => sel.insertAdjacentHTML('beforeend', `<option value="${esc(l)}">${esc(t.level)} ${esc(l)}</option>`));
  const blds = (opts.buildings && opts.buildings.features) || [];
  box.querySelector('#v3dnote').textContent = (ground ? t.datumground : t.datumother.replace('{d}', opts.datum).replace('{z}', base.toFixed(2))) + ' ' + t.note3d + (blds.length ? ' ' + t.osmnote : '');

  let focus = [];
  const draw = () => {
    viewer.entities.removeAll(); focus = [];
    const spread = box.querySelector('#v3dspread').checked ? 6 : 0, only = sel.value;
    let ui = 0;
    for (const ring of polys(opts.parcel).map((p) => p[0])) {
      focus.push(viewer.entities.add({ name: t.parcel, polyline: { positions: ring.map(([x, y]) => Cesium.Cartesian3.fromDegrees(x, y, 0.15)), width: 3, material: Cesium.Color.fromCssColorString('#00bcd4') } }));
    }
    if (blds.length && box.querySelector('#v3dbld').checked) {
      for (const b of blds) {
        const p = b.properties, assumed = p.height_m == null;
        const st = p.levels ?? (p.height_m != null ? Math.max(1, Math.round(p.height_m / 3)) : null);
        const col = opts.colourBuildings
          ? Cesium.Color.fromCssColorString(st == null ? '#b0bec5' : st <= 1 ? '#ffe0b2' : st <= 3 ? '#ffb74d' : st <= 6 ? '#f57c00' : '#bf360c').withAlpha(st == null ? 0.55 : 0.9)
          : Cesium.Color.fromCssColorString(p.on_parcel ? '#90a4ae' : '#cfd8dc').withAlpha(assumed ? 0.45 : 0.8);
        const desc = `<table class="cesium-infoBox-defaultTable"><tr><th>OSM</th><td>${esc(p.osm)}</td></tr><tr><th>${esc(t.kind)}</th><td>${esc(p.building)}</td></tr>
          ${p.levels ? `<tr><th>${esc(t.levels)}</th><td>${esc(p.levels)}</td></tr>` : ''}<tr><th>${esc(t.height)}</th><td>${esc(p.height_shown_m)} m (${esc(p.height_basis)})</td></tr>
          <tr><th>${esc(t.footprint)}</th><td>${esc(p.footprint_m2)} m²</td></tr></table>`;
        for (const poly of polys(b.geometry)) {
          const [outer, ...holes] = poly.map((r) => r.map(([x, y]) => Cesium.Cartesian3.fromDegrees(x, y)));
          const e = viewer.entities.add({ name: p.name || p.building || 'building', description: desc, polygon: { hierarchy: new Cesium.PolygonHierarchy(outer, holes.map((h) => new Cesium.PolygonHierarchy(h))),
            height: 0, extrudedHeight: p.height_shown_m, material: col, outline: true, outlineColor: Cesium.Color.fromCssColorString('#546e7a').withAlpha(0.6) } });
          if (p.on_parcel && !feats.length) focus.push(e);
          if (p.name && (p.levels || p.height_m != null)) {
            const ring = polys(b.geometry)[0][0]; const cx = ring.reduce((a, q) => a + q[0], 0) / ring.length, cy = ring.reduce((a, q) => a + q[1], 0) / ring.length;
            viewer.entities.add({ position: Cesium.Cartesian3.fromDegrees(cx, cy, p.height_shown_m + 3), label: { text: `${p.name} · ${p.levels ? p.levels + ' ' + t.levels : p.height_m + ' m'}`,
              font: '600 12px system-ui, sans-serif', fillColor: Cesium.Color.WHITE, outlineColor: Cesium.Color.BLACK, outlineWidth: 3, style: Cesium.LabelStyle.FILL_AND_OUTLINE,
              disableDepthTestDistance: Number.POSITIVE_INFINITY, distanceDisplayCondition: new Cesium.DistanceDisplayCondition(0, 2500) } });
          }
        }
      }
    }
    for (const f of feats) {
      const p = f.properties, kind = p.unit_kind || p.kind || 'unit', lvl = p.level ?? 0;
      if (only !== '' && String(lvl) !== only) { if (kind === 'unit') ui += 1; continue; }
      const z0 = Number(p.z_floor) - base + spread * lvl, z1 = Number(p.z_ceiling) - base + spread * lvl;
      if (!Number.isFinite(z0) || !Number.isFinite(z1)) continue;
      const col = Cesium.Color.fromCssColorString(kind === 'common' ? '#9e9e9e' : kind === 'exclusive_use' ? '#bdbdbd' : UNIT_COLOURS[ui++ % UNIT_COLOURS.length]);   // each unit its own colour
      const desc = `<table class="cesium-infoBox-defaultTable"><tr><th>${esc(t.kind)}</th><td>${esc(kind === 'common' ? t.common : t.unit)}</td></tr>
        ${p.unit_no != null ? `<tr><th>${esc(t.unitno)}</th><td>${esc(p.unit_no)}</td></tr>` : ''}${p.unit_factor != null ? `<tr><th>${esc(t.uf)}</th><td>${esc(p.unit_factor)}</td></tr>` : ''}
        ${p.use ? `<tr><th>${esc(t.use)}</th><td>${esc(p.use)}</td></tr>` : ''}<tr><th>${esc(t.level)}</th><td>${esc(lvl)}</td></tr><tr><th>${esc(t.floor)}</th><td>${esc(Number(p.z_floor).toFixed(2))} m</td></tr>
        <tr><th>${esc(t.ceiling)}</th><td>${esc(Number(p.z_ceiling).toFixed(2))} m</td></tr><tr><th>${esc(t.height)}</th><td>${esc((p.z_ceiling - p.z_floor).toFixed(2))} m</td></tr>
        ${(p.floor_area_m2 ?? p.stated_area_m2 ?? p.computed_area_m2) != null ? `<tr><th>${esc(t.area)}</th><td>${esc(p.floor_area_m2 ?? p.stated_area_m2 ?? p.computed_area_m2)} m²</td></tr>` : ''}${opts.ref ? `<tr><th>${esc(t.plan)}</th><td>${esc(opts.ref)}</td></tr>` : ''}</table>`;
      let cx = 0, cy = 0, n = 0;
      for (const poly of polys(f.geometry)) {
        const [outer, ...holes] = poly.map((r) => r.map(([x, y]) => Cesium.Cartesian3.fromDegrees(x, y)));
        poly[0].slice(0, -1).forEach(([x, y]) => { cx += x; cy += y; n += 1; });
        focus.push(viewer.entities.add({ name: String(p.label ?? ''), description: desc, polygon: {
          hierarchy: new Cesium.PolygonHierarchy(outer, holes.map((h) => new Cesium.PolygonHierarchy(h))), height: z0, extrudedHeight: z1,
          material: col.withAlpha(kind === 'common' ? 0.35 : 0.6), outline: true, outlineColor: Cesium.Color.BLACK.withAlpha(0.7) } }));
      }
      if (n) viewer.entities.add({ name: String(p.label ?? ''), description: desc, position: Cesium.Cartesian3.fromDegrees(cx / n, cy / n, (z0 + z1) / 2),
        label: { text: String(p.label ?? ''), font: '600 13px system-ui, sans-serif', fillColor: Cesium.Color.WHITE, outlineColor: Cesium.Color.BLACK, outlineWidth: 3,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE, disableDepthTestDistance: Number.POSITIVE_INFINITY, scale: 0.9 } });
    }
    viewer.scene.requestRender();
  };
  draw();
  sel.onchange = draw; box.querySelector('#v3dspread').onchange = draw; if (box.querySelector('#v3dbld')) box.querySelector('#v3dbld').onchange = draw;
  if (opts.view && !focus.filter((e) => e.polygon).length) {
    viewer.camera.lookAt(Cesium.Cartesian3.fromDegrees(opts.view.lon, opts.view.lat, 0), new Cesium.HeadingPitchRange(Cesium.Math.toRadians(20), Cesium.Math.toRadians(-35), opts.view.range));
    viewer.camera.lookAtTransform(Cesium.Matrix4.IDENTITY); viewer.scene.requestRender();
  } else await viewer.flyTo(focus.length ? focus : viewer.entities, { duration: 0, offset: new Cesium.HeadingPitchRange(Cesium.Math.toRadians(20), Cesium.Math.toRadians(-32), 0) });
  box.querySelector('#v3dclose').focus();
  return viewer;
}
