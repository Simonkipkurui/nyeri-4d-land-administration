"""Fetch the free open data the 4D platform uses for its three study areas, and write compact files to data/open/.

Run by .github/workflows/open-data.yml (GitHub Actions has the network access and the libraries; the hosted service only reads
the files). Every source, release and retrieval date goes into manifest.json, so the data used in the research can be cited and
fetched again.

  buildings_<town>.geojson.gz  Overture Maps buildings (OpenStreetMap, Esri, Google, Microsoft footprints, conflated), with
                               Google Open Buildings 2.5D Temporal heights sampled per building for 2016-2023 (h2016 ... h2023)
  dem_<town>.json.gz           Copernicus DEM GLO-30 (a surface model) clipped to the area, metres, on a regular lon/lat grid
  manifest.json                sources, licences, releases, dates, counts and any step that failed

Usage: python fetch.py <output folder>
"""
import sys, os, io, json, gzip, math, time, zipfile, datetime as dt, traceback, statistics, re, subprocess
import requests

OUT = sys.argv[1] if len(sys.argv) > 1 else 'data/open'
os.makedirs(OUT, exist_ok=True)
MARGIN = 0.004            # about 450 m around each municipality, so that the 3D view has context at the edges
AREAS = {                 # gazetteer extents of MUN-NY, MUN-KS and MUN-KT (west, south, east, north)
    'Nyeri': (36.9303, -0.4334, 37.0054, -0.3983),
    'Kisii': (34.7602, -0.6949, 34.7939, -0.6635),
    'Kitale': (35.0212, 0.9814, 35.0757, 1.0121),
}
YEARS = list(range(2016, 2024))
HDX = 'https://data.humdata.org/api/3/action/package_show?id=google-open-buildings-temporal'
COPDEM = 'https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif'
manifest = dict(generated=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), areas={}, sources={}, steps={})

def log(*a): print(time.strftime('%H:%M:%S'), *a, flush=True)
def box(t):
    w, s, e, n = AREAS[t]; return (w - MARGIN, s - MARGIN, e + MARGIN, n + MARGIN)

# ---------------- 1 Overture Maps buildings ----------------
def overture(town):
    w, s, e, n = box(town)
    path = os.path.join(OUT, f'_overture_{town}.geojson')
    for attempt in range(6):            # the Overture release catalogue answers 429 when it is busy: wait and try again
        r = subprocess.run(['overturemaps', 'download', f'--bbox={w},{s},{e},{n}', '-f', 'geojson', '--type=building', '-o', path], capture_output=True, text=True)
        if r.returncode == 0 and os.path.exists(path): break
        log('overture attempt', attempt + 1, 'failed:', (r.stderr or '').strip().splitlines()[-1:] )
        time.sleep(45 * (attempt + 1))
    else: raise RuntimeError('Overture download failed after 6 attempts: ' + ((r.stderr or '').strip().splitlines() or [''])[-1][:200])
    d = json.load(open(path)); os.remove(path)
    for x in os.listdir(OUT):
        if x.startswith('_overture_') and x.endswith('.state'): os.remove(os.path.join(OUT, x))
    feats = []
    for f in d.get('features', []):
        p = f.get('properties') or {}
        src = p.get('sources') or []
        if isinstance(src, str):
            try: src = json.loads(src)
            except ValueError: src = []
        first = src[0] if src else {}
        names = p.get('names') or {}
        if isinstance(names, str):
            try: names = json.loads(names)
            except ValueError: names = {}
        feats.append(dict(type='Feature', geometry=f['geometry'], properties=dict(
            id=p.get('id') or f.get('id'), dataset=first.get('dataset'), record_id=first.get('record_id'),
            height=p.get('height'), num_floors=p.get('num_floors'), cls=p.get('class') or p.get('subtype'),
            name=(names or {}).get('primary'))))
    rel = None
    try:
        rel = re.search(r'release/([0-9.\-a-z]+)/', subprocess.run(['overturemaps', 'download', '--help'], capture_output=True, text=True).stdout or '')
    except Exception: pass
    return feats

# ---------------- 2 Google Open Buildings 2.5D Temporal heights ----------------
def google_tiles():
    """URLs of the Kenya GeoTIFF tiles, from the list Google publishes on HDX (one .txt of URLs per country)."""
    meta = requests.get(HDX, timeout=60).json()['result']
    res = [r for r in meta['resources'] if r.get('url')]
    log('HDX resources:', [(r.get('name'), r['url'][-60:]) for r in res])
    urls = []
    for r in res:
        if not r['url'].lower().endswith('.zip'): continue
        z = zipfile.ZipFile(io.BytesIO(requests.get(r['url'], timeout=300).content))
        allnames = z.namelist()
        log('zip members (sample):', allnames[:12])
        names = [x for x in allnames if re.search(r'(^|[/_\-. ])(ken|kenya)([/_\-. ]|$)', x, re.I)]
        log('zip members for Kenya:', names[:10], 'of', len(allnames))
        for nm in names:
            for u in z.read(nm).decode(errors='replace').splitlines():
                u = u.strip().strip('"').strip(',')
                if u.startswith('gs://'): u = 'https://storage.googleapis.com/' + u[5:]
                if u.startswith('http') and u.lower().split('?')[0].endswith(('.tif', '.tiff')): urls.append(u)
    manifest['sources']['google_25d'] = dict(name='Google Open Buildings 2.5D Temporal (v1)', licence='CC BY 4.0 or ODbL 1.0',
                                             catalogue=HDX, tiles_listed_for_kenya=len(urls), example=urls[:2])
    return urls

def google_heights(towns_feats):
    import rasterio
    from rasterio.warp import transform as wtransform, transform_bounds
    from shapely.geometry import shape
    urls = google_tiles()
    if not urls: raise RuntimeError('no Kenya tile URLs found on HDX')
    # tile footprints: read only the GeoTIFF headers (COG), then keep the tiles that touch a study area
    env = rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.tif,.tiff', GDAL_HTTP_MAX_RETRY='4', GDAL_HTTP_RETRY_DELAY='2')
    wanted = {}
    with env:
        for i, u in enumerate(urls):
            try:
                with rasterio.open(u) as src:
                    b = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)
                    hit = [t for t in AREAS if not (b[2] < box(t)[0] or b[0] > box(t)[2] or b[3] < box(t)[1] or b[1] > box(t)[3])]
                    if hit:
                        yr = next((y for y in YEARS if str(y) in u.rsplit('/', 1)[-1]), None) or next((y for y in YEARS if f'/{y}' in u or f'_{y}' in u), None)
                        wanted[u] = dict(towns=hit, year=yr, bands=src.count, desc=src.descriptions, crs=str(src.crs))
            except Exception as ex:
                if i < 3: log('header failed', u[-80:], str(ex)[:120])
            if i % 200 == 0: log('scanned', i, 'of', len(urls), 'tiles; matching', len(wanted))
    log('tiles over the study areas:', len(wanted), list(wanted.values())[:3])
    manifest['sources']['google_25d']['tiles_used'] = len(wanted)
    with env:
        for u, info in wanted.items():
            if not info['year']: continue
            with rasterio.open(u) as src:
                hb = next((i + 1 for i, d in enumerate(src.descriptions or []) if d and 'height' in d.lower()), 2)
                for town in info['towns']:
                    feats = towns_feats.get(town, [])
                    pts, idx = [], []
                    for k, f in enumerate(feats):
                        g = shape(f['geometry'])
                        if g.is_empty: continue
                        c = g.representative_point(); minx, miny, maxx, maxy = g.bounds
                        for x, y in ((c.x, c.y), ((c.x + minx) / 2, c.y), ((c.x + maxx) / 2, c.y), (c.x, (c.y + miny) / 2), (c.x, (c.y + maxy) / 2)):
                            pts.append((x, y)); idx.append(k)
                    if not pts: continue
                    xs, ys = wtransform('EPSG:4326', src.crs, [p[0] for p in pts], [p[1] for p in pts])
                    l, b_, r, t = src.bounds
                    vals = {}
                    inside = [(i, x, y) for i, (x, y) in enumerate(zip(xs, ys)) if l <= x <= r and b_ <= y <= t]
                    for (i, x, y), v in zip(inside, src.sample([(x, y) for _, x, y in inside], indexes=hb)):
                        h = float(v[0])
                        if math.isfinite(h) and 0 <= h < 200: vals.setdefault(idx[i], []).append(h)
                    for k, hs in vals.items():
                        feats[k]['properties'][f"h{info['year']}"] = round(statistics.median(hs), 1)
            log('sampled', u[-60:], info['year'])

# ---------------- 3 Copernicus DEM GLO-30 ----------------
def dem(town):
    import rasterio
    from rasterio.merge import merge
    w, s, e, n = box(town)
    names = []
    for lat in range(math.floor(s), math.floor(n) + 1):
        for lon in range(math.floor(w), math.floor(e) + 1):
            ns = f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}_00"; ew = f"{'E' if lon >= 0 else 'W'}{abs(lon):03d}_00"
            names.append(f'Copernicus_DSM_COG_10_{ns}_{ew}_DEM')
    srcs = [rasterio.open(COPDEM.format(n=nm)) for nm in names]
    arr, tr = merge(srcs, bounds=(w, s, e, n))
    for x in srcs: x.close()
    a = arr[0]; ny, nx = a.shape
    vals = [[round(float(v), 1) for v in row] for row in a]
    for row in vals:                    # cells outside the tiles (nodata 0 at a tile edge) take the nearest valid value in the row
        good = [i for i, v in enumerate(row) if v > 0]
        if good and len(good) < nx:
            for i in range(nx):
                if row[i] <= 0: row[i] = row[min(good, key=lambda g: abs(g - i))]
    a_min = min(v for row in vals for v in row); a_max = max(v for row in vals for v in row)
    out = dict(town=town, bbox=[tr.c, tr.f + tr.e * ny, tr.c + tr.a * nx, tr.f], nx=nx, ny=ny, cell_deg=[tr.a, -tr.e], rows_from='north',
               units='metres above EGM2008 (orthometric)', note='Digital surface model: includes buildings and vegetation.', values=vals)
    with gzip.open(os.path.join(OUT, f'dem_{town}.json.gz'), 'wt') as f: json.dump(out, f, separators=(',', ':'))
    manifest['sources']['copernicus_dem'] = dict(name='Copernicus DEM GLO-30 Public', licence='Copernicus DEM licence (free use with attribution)',
                                                 url='https://registry.opendata.aws/copernicus-dem/', tiles=names)
    return dict(nx=nx, ny=ny, min=a_min, max=a_max)

def step(name, fn, *a):
    try:
        r = fn(*a); manifest['steps'][name] = dict(ok=True, result=r if isinstance(r, (dict, int, str)) else None); return r
    except Exception as ex:
        traceback.print_exc(); manifest['steps'][name] = dict(ok=False, error=str(ex)[:500]); return None

feats = {}
for town in AREAS:
    manifest['areas'][town] = dict(bbox=box(town))
    r = step(f'overture_{town}', overture, town)
    if r is not None:
        feats[town] = r; manifest['areas'][town]['buildings'] = len(r)
        manifest['areas'][town]['by_dataset'] = {k: sum(1 for f in r if f['properties']['dataset'] == k) for k in sorted({f['properties']['dataset'] or 'unknown' for f in r})}
    step(f'dem_{town}', dem, town)
manifest['sources']['overture'] = dict(name='Overture Maps Foundation buildings theme', licence='ODbL 1.0 (includes OpenStreetMap)', url='https://docs.overturemaps.org/guides/buildings')
step('google_25d_heights', google_heights, feats)
for town, fs in feats.items():
    manifest['areas'][town]['with_google_heights'] = sum(1 for f in fs if any(f"h{y}" in f['properties'] for y in YEARS))
    manifest['areas'][town]['with_overture_height'] = sum(1 for f in fs if f['properties'].get('height') or f['properties'].get('num_floors'))
    with gzip.open(os.path.join(OUT, f'buildings_{town}.geojson.gz'), 'wt') as f:
        json.dump(dict(type='FeatureCollection', features=fs), f, separators=(',', ':'))
json.dump(manifest, open(os.path.join(OUT, 'manifest.json'), 'w'), indent=1)
log(json.dumps(manifest, indent=1)[:4000])
