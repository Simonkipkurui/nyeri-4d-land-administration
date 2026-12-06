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
    """{year: [tile URLs]} for Kenya, from the per-country URL lists Google publishes on HDX (urls/KEN_<year>.txt)."""
    meta = requests.get(HDX, timeout=60).json()['result']
    res = [r for r in meta['resources'] if r.get('url', '').lower().endswith('.zip')]
    by_year = {}
    for r in res:
        z = zipfile.ZipFile(io.BytesIO(requests.get(r['url'], timeout=300).content))
        for nm in z.namelist():
            m = re.search(r'(?:^|/)KEN_(\d{4})\.txt$', nm, re.I)
            if not m: continue
            urls = []
            for u in z.read(nm).decode(errors='replace').splitlines():
                u = u.strip().strip('"').strip(',')
                if u.startswith('gs://'): u = 'https://storage.googleapis.com/' + u[5:]
                if u.startswith('http'): urls.append(u)
            by_year[int(m.group(1))] = urls
    log('Google tile lists for Kenya:', {y: len(v) for y, v in sorted(by_year.items())}, 'example:', next(iter(by_year.values()), [''])[:2])
    manifest['sources']['google_25d'] = dict(name='Google Open Buildings 2.5D Temporal (v1)', licence='CC BY 4.0 or ODbL 1.0', catalogue=HDX,
                                             tiles_listed_for_kenya={y: len(v) for y, v in by_year.items()}, example=next(iter(by_year.values()), [])[:2])
    return by_year

def google_heights(towns_feats):
    import rasterio
    from concurrent.futures import ThreadPoolExecutor
    from rasterio.warp import transform as wtransform, transform_bounds
    from shapely.geometry import shape
    by_year = google_tiles()
    if not by_year: raise RuntimeError('no Kenya tile lists found on HDX')
    ref_year = max(by_year)
    envopts = dict(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR', CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.tif,.tiff', GDAL_HTTP_MAX_RETRY='4', GDAL_HTTP_RETRY_DELAY='2', VSI_CACHE='TRUE')

    def towns_of(u):     # read the header only (COG) and say which study areas the tile touches
        try:
            with rasterio.Env(**envopts), rasterio.open(u) as src:
                b = transform_bounds(src.crs, 'EPSG:4326', *src.bounds)
            return [t for t in AREAS if not (b[2] < box(t)[0] or b[0] > box(t)[2] or b[3] < box(t)[1] or b[1] > box(t)[3])]
        except Exception: return None

    # 1 find the tiles over the study areas in the latest year, 48 headers at a time
    t0 = time.time(); found = {}
    with ThreadPoolExecutor(48) as ex:
        for i, (u, hit) in enumerate(zip(by_year[ref_year], ex.map(towns_of, by_year[ref_year]))):
            if hit: found[u] = hit
            if i % 1000 == 0: log('scanned', i, 'of', len(by_year[ref_year]), 'tiles of', ref_year, '- matching', len(found), f'({time.time() - t0:.0f} s)')
    log('tiles over the study areas in', ref_year, ':', len(found), list(found)[:3])
    # 2 the same tiles in the other years: the URL with the year changed, if Google lists it; otherwise the same file name stem
    wanted = []
    for y, urls in by_year.items():
        have = set(urls); stems = {u.rsplit('/', 1)[-1].replace(str(y), '{Y}'): u for u in urls}
        for u, hit in found.items():
            cand = u.replace(str(ref_year), str(y))
            if cand in have: wanted.append((y, cand, hit)); continue
            st = u.rsplit('/', 1)[-1].replace(str(ref_year), '{Y}')
            if st in stems: wanted.append((y, stems[st], hit))
    log('tiles to sample:', len(wanted), 'over', len({y for y, _, _ in wanted}), 'years')
    manifest['sources']['google_25d']['tiles_used'] = len(wanted)

    # building sample points (centre and four inner points), per study area
    pts = {}
    for town, feats in towns_feats.items():
        P, I = [], []
        for k, f in enumerate(feats):
            try: g = shape(f['geometry'])
            except Exception: continue
            if g.is_empty: continue
            c = g.representative_point(); minx, miny, maxx, maxy = g.bounds
            for x, y in ((c.x, c.y), ((c.x + minx) / 2, c.y), ((c.x + maxx) / 2, c.y), (c.x, (c.y + miny) / 2), (c.x, (c.y + maxy) / 2)):
                if g.contains(type(c)(x, y)) or (x, y) == (c.x, c.y): P.append((x, y)); I.append(k)
        pts[town] = (P, I)

    def sample_tile(item):
        y, u, hit = item; out = []
        try:
            with rasterio.Env(**envopts), rasterio.open(u) as src:
                hb = next((i + 1 for i, d in enumerate(src.descriptions or []) if d and 'height' in d.lower()), 2)
                l, b_, r, t = src.bounds
                for town in hit:
                    P, I = pts.get(town, ([], []))
                    if not P: continue
                    xs, ys = wtransform('EPSG:4326', src.crs, [p[0] for p in P], [p[1] for p in P])
                    inside = [(i, x, yy) for i, (x, yy) in enumerate(zip(xs, ys)) if l <= x <= r and b_ <= yy <= t]
                    for (i, _, _), v in zip(inside, src.sample([(x, yy) for _, x, yy in inside], indexes=hb)):
                        h = float(v[0])
                        if math.isfinite(h) and 0 <= h < 200: out.append((town, I[i], y, h))
        except Exception as ex:
            log('sample failed', y, u[-70:], str(ex)[:150])
        return out

    acc = {}
    with ThreadPoolExecutor(16) as ex:
        for res in ex.map(sample_tile, wanted):
            for town, k, y, h in res: acc.setdefault((town, k, y), []).append(h)
    for (town, k, y), hs in acc.items():
        towns_feats[town][k]['properties'][f'h{y}'] = round(statistics.median(hs), 1)
    log('heights sampled for', len({(t, k) for t, k, _ in acc}), 'buildings')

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
def write_buildings():
    for town, fs in feats.items():
        with gzip.open(os.path.join(OUT, f'buildings_{town}.geojson.gz'), 'wt') as f:
            json.dump(dict(type='FeatureCollection', features=fs), f, separators=(',', ':'))
write_buildings()      # saved now, so that a failure in the height step cannot lose the footprints
manifest['sources']['overture'] = dict(name='Overture Maps Foundation buildings theme', licence='ODbL 1.0 (includes OpenStreetMap)', url='https://docs.overturemaps.org/guides/buildings')
step('google_25d_heights', google_heights, feats)
for town, fs in feats.items():
    manifest['areas'][town]['with_google_heights'] = sum(1 for f in fs if any(f"h{y}" in f['properties'] for y in YEARS))
    manifest['areas'][town]['with_overture_height'] = sum(1 for f in fs if f['properties'].get('height') or f['properties'].get('num_floors'))
write_buildings()
json.dump(manifest, open(os.path.join(OUT, 'manifest.json'), 'w'), indent=1)
log(json.dumps(manifest, indent=1)[:4000])
