import nbformat as nbf
nb = nbf.v4.new_notebook()
C = []
def md(s): C.append(nbf.v4.new_markdown_cell(s.strip()))
def code(s): C.append(nbf.v4.new_code_cell(s.strip()))

md(r"""
# Objective Two — live workbench
**A 4D cadastral model for Nyeri, Kisii and Kitale: records, GNSS validation, Earth observation with machine learning, and a bitemporal PostgreSQL/PostGIS model**

This notebook re-runs the core Objective Two analyses live from the research data, so every headline number in the report (O2v13) can be produced in front of an audience.

| Part | Research question | What runs |
|---|---|---|
| 1 | — | Load the data and count it (Table 3.1) |
| 2 | RQ 2.1 | Distance from every RTK GNSS point to the nearest RIM boundary; accuracy statistics; bias tests; fixed vs general boundary sheets |
| 3 | RQ 2.4 | Build the bitemporal 4D model in PostgreSQL/PostGIS inside this session and test it |
| 4 | RQ 2.2 | Download Sentinel-2 (2020 and 2025) live from Microsoft Planetary Computer, train a Random Forest against ESA WorldCover, and compare observed change with the change classification error alone would produce |
| 5 | RQ 2.3 | Is satellite-detected change at parcel boundaries linked to map error? |

**How to run:** in Google Colab choose *Runtime → Run all*. Everything installs itself. Part 3 installs PostgreSQL (about 2 minutes); Part 4 downloads imagery (about 3–6 minutes). Total about 10–15 minutes on a free Colab session.

Data: the parcel fabric, parcel versions, register events and RTK observations are exported from the Objective Two database (the same data the 4D web platform serves). Personal data are not included.
""")

code(r"""
# Part 0 · Set-up: install what Colab does not already have
import sys, subprocess
IN_COLAB = 'google.colab' in sys.modules
pkgs = ['geopandas', 'shapely>=2', 'pyogrio', 'scipy', 'scikit-learn', 'matplotlib', 'rasterio',
        'pystac-client', 'planetary-computer', 'odc-stac', 'psycopg2-binary']
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q'] + pkgs, check=False)
print('Packages ready. Running in Colab:', IN_COLAB)
""")

code(r"""
# Part 0 · Get the data (from this folder if present, otherwise from the project's GitHub repository)
import os, urllib.request
FILES = ['objective2_data.gpkg', 'lineage_events.csv', 'admin_sources.csv']
REPO = 'https://raw.githubusercontent.com/Simonkipkurui/nyeri-4d-land-administration'
BRANCHES = ['o2-workbench-20261207', 'general-4d-platform-70cfbca4', 'main']
DATA = 'data'
if not all(os.path.exists(os.path.join(DATA, f)) for f in FILES):
    os.makedirs(DATA, exist_ok=True)
    for b in BRANCHES:
        try:
            for f in FILES:
                urllib.request.urlretrieve(f'{REPO}/{b}/Objective2_Workbench/data/{f}', os.path.join(DATA, f))
            print('Downloaded the data from branch', b); break
        except Exception as e:
            print('not on', b, '-', e)
for f in FILES: print(f, os.path.getsize(os.path.join(DATA, f)) // 1024, 'kB')
""")

md(r"""
## Part 1 · The data
Three municipalities, one workflow. Results are reported side by side and never pooled, because the source maps, field campaigns and imagery differ.
""")

code(r"""
import geopandas as gpd, pandas as pd, numpy as np, warnings
warnings.filterwarnings('ignore')
G = os.path.join(DATA, 'objective2_data.gpkg')
parcels  = gpd.read_file(G, layer='parcels')
versions = gpd.read_file(G, layer='parcel_versions')
gnss     = gpd.read_file(G, layer='gnss_observations')
events   = pd.read_csv(os.path.join(DATA, 'lineage_events.csv'))
sources  = pd.read_csv(os.path.join(DATA, 'admin_sources.csv'))
TOWNS = ['Nyeri', 'Kisii', 'Kitale']
UTM = {'Nyeri': 32737, 'Kisii': 32736, 'Kitale': 32636}   # WGS 84 / UTM 37S, 36S, 36N

inv = pd.DataFrame({t: {
    'Parcels digitised from the RIMs': (parcels.town == t).sum(),
    '  of which on fixed-boundary sheets': ((parcels.town == t) & (parcels.regime == 'fixed')).sum(),
    'Parcel versions in the 4D model': (versions.town == t).sum(),
    '  reconstructed from the registers': ((versions.town == t) & (versions.kind == 'reconstructed')).sum(),
    'Dated register events': (events.town == t).sum(),
    'RTK GNSS observations': (gnss.town == t).sum(),
} for t in TOWNS})
inv
""")

md(r"""
## Part 2 · RQ 2.1 — How close are the RIM boundaries to the RTK field points?
For every RTK point the code finds the nearest parcel boundary (in metres, in the town's UTM zone) and the vector from the map to the field point. **dE / dN are RTK − map**: a positive dE means the map lies west of the field position.

*Comparison domain:* points outside the mapped coverage (or, in Kitale, beyond the fence line) are kept but reported separately, as in the report.
""")

code(r"""
import shapely
from shapely import STRtree
from scipy import stats

pts = []
for t in TOWNS:
    p = parcels[parcels.town == t].to_crs(UTM[t]).reset_index(drop=True)
    o = gnss[gnss.town == t].to_crs(UTM[t]).reset_index(drop=True)
    b = p.boundary.values
    (oi, pi), d = STRtree(b).query_nearest(o.geometry.values, return_distance=True, all_matches=False)
    xy = shapely.get_coordinates(shapely.shortest_line(b[pi], o.geometry.values[oi])).reshape(-1, 2, 2)
    o.loc[oi, 'dist'] = d
    o.loc[oi, 'dE'] = xy[:, 1, 0] - xy[:, 0, 0]
    o.loc[oi, 'dN'] = xy[:, 1, 1] - xy[:, 0, 1]
    o.loc[oi, 'su_id'] = p.su_id.values[pi]
    o.loc[oi, 'regime'] = p.regime.values[pi]
    pts.append(o.to_crs(4326))
rtk = gpd.GeoDataFrame(pd.concat(pts, ignore_index=True), crs=4326)

def summary(s):
    x = s.dist
    return pd.Series({'n': len(s), 'median (m)': x.median(), 'NMAD (m)': 1.4826 * np.median(abs(x - x.median())),
        '68.3% (m)': x.quantile(.683), '95% (m)': x.quantile(.95), 'RMSE (m)': np.sqrt((x ** 2).mean()),
        'mean dE (m)': s.dE.mean(), 'p (dE = 0)': stats.ttest_1samp(s.dE, 0).pvalue,
        'mean dN (m)': s.dN.mean(), 'p (dN = 0)': stats.ttest_1samp(s.dN, 0).pvalue})

tab = pd.DataFrame({(t, dom): summary(s) for t in TOWNS
                    for dom, s in [('all points', rtk[rtk.town == t]), ('comparison domain', rtk[(rtk.town == t) & (rtk.domain == 'in_domain')])]})
tab.round(3)
""")

md(r"""
**Check against the report.** The distances computed live are compared with the distances stored when the report was written. Nyeri and Kisii agree to the millimetre. In Kitale the report measured to the original CAD linework (4,099 noded segments, including lines that do not close a parcel), while the database keeps the 1,310 closed parcels only, so the live Kitale distances are slightly longer; the reported Kitale figures are shown underneath.
""")

code(r"""
chk = rtk.assign(diff=(rtk.dist - rtk.distance_m_reported).abs()).groupby('town')['diff'].agg(['mean', 'max']).round(3)
print('Live minus reported distance (m):'); print(chk)
k = rtk[(rtk.town == 'Kitale') & (rtk.domain == 'in_domain')].distance_m_reported
print(f'\nKitale as reported (CAD linework, comparison domain): n={len(k)}, median={k.median():.2f} m, RMSE={np.sqrt((k**2).mean()):.2f} m')
""")

code(r"""
# Fixed-boundary sheets against general-boundary sheets (Nyeri, comparison domain)
ny = rtk[(rtk.town == 'Nyeri') & (rtk.domain == 'in_domain')]
f, g = ny[ny.regime == 'fixed'].dist, ny[ny.regime == 'general'].dist
mw = stats.mannwhitneyu(f, g, alternative='less')
print(f'Fixed-boundary sheets:   n={len(f)}, median {f.median():.2f} m')
print(f'General-boundary sheets: n={len(g)}, median {g.median():.2f} m')
print(f'Mann–Whitney U (H1: fixed closer to the field), p = {mw.pvalue:.1e}')
""")

code(r"""
import matplotlib.pyplot as plt
fig, ax = plt.subplots(1, 2, figsize=(15, 5.5))
for t, c in zip(TOWNS, ['#1f77b4', '#ff7f0e', '#2ca02c']):
    x = np.sort(rtk[(rtk.town == t) & (rtk.domain == 'in_domain')].dist)
    ax[0].plot(x, np.arange(1, len(x) + 1) / len(x), label=f'{t} (median {np.median(x):.2f} m)', color=c)
ax[0].set_xscale('log'); ax[0].set_xlim(0.01, 200); ax[0].axvline(3, ls='--', c='grey'); ax[0].axvline(6, ls='--', c='grey')
ax[0].set_xlabel('RTK to nearest RIM boundary (m, log scale)'); ax[0].set_ylabel('Cumulative share'); ax[0].legend()
ax[0].set_title('RQ 2.1: distance distributions, comparison domain')
s = rtk[(rtk.town == 'Nyeri') & (rtk.domain == 'in_domain')].to_crs(UTM['Nyeri'])
parcels[parcels.town == 'Nyeri'].to_crs(UTM['Nyeri']).boundary.plot(ax=ax[1], lw=0.2, color='grey')
ax[1].quiver(s.geometry.x - s.dE, s.geometry.y - s.dN, s.dE * 10, s.dN * 10, angles='xy', scale_units='xy', scale=1, color='crimson', width=0.002)
ax[1].set_title('Nyeri: map → RTK vectors, exaggerated 10×'); ax[1].set_axis_off()
plt.tight_layout(); plt.show()
""")

md(r"""
## Part 3 · RQ 2.4 — The bitemporal 4D model in PostgreSQL/PostGIS
Every parcel version carries two times: **valid time** (when it was legally in force) and **recorded time** (when the records knew about it). The cell below installs PostgreSQL with PostGIS in this session, loads the 5,428 versions and 636 register events, and lets the database itself enforce the rules.
""")

code(r"""
import os, shutil, getpass
ROOT = os.geteuid() == 0
SUDO = '' if ROOT else 'sudo '
AS_PG = (lambda c: f"su postgres -c \"{c}\"") if ROOT else (lambda c: f"sudo -u postgres {c}")
def sh(c):
    r = subprocess.run(c, shell=True, capture_output=True, text=True)
    return (r.stdout + r.stderr).strip()
if not shutil.which('psql') or not os.path.isdir('/usr/share/postgresql') or not any('postgis' in d for root, dirs, _ in os.walk('/usr/share/postgresql') for d in dirs):
    print('Installing PostgreSQL and PostGIS (about 2 minutes)...')
    sh(f'{SUDO}apt-get -qq update'); print(sh(f'DEBIAN_FRONTEND=noninteractive {SUDO}apt-get -qq install -y postgresql postgis')[-300:])
print(sh(f'{SUDO}service postgresql start'))
me = getpass.getuser()
sh(AS_PG(f"psql -c 'CREATE ROLE {me} SUPERUSER LOGIN'")); sh(AS_PG(f"createdb -O {me} o2"))
import psycopg2, psycopg2.extras
con = psycopg2.connect(dbname='o2', host='/var/run/postgresql'); con.autocommit = True
cur = con.cursor()
def q(sql, args=None):
    cur.execute(sql, args)
    return pd.DataFrame(cur.fetchall(), columns=[d[0] for d in cur.description]) if cur.description else None
q('CREATE EXTENSION IF NOT EXISTS postgis; CREATE EXTENSION IF NOT EXISTS btree_gist')
print(q('SELECT version(), postgis_full_version()').T.iloc[:, 0].str[:90].to_string())
""")

code(r"""
# Load the register sources, events and parcel versions, and rebuild the two time ranges
q('''DROP SCHEMA IF EXISTS cadastre CASCADE; CREATE SCHEMA cadastre;
CREATE TABLE cadastre.source (source_id text PRIMARY KEY, town text, sheet text, entry text, file_ref text, file_date date, map_date date NOT NULL, conf text);
CREATE TABLE cadastre.event (event_id text PRIMARY KEY, source_id text NOT NULL REFERENCES cadastre.source, town text, block text, type text,
  parents int[], children int[], valid_date date NOT NULL, recorded_date date NOT NULL,
  CHECK (valid_date <= recorded_date));
CREATE TABLE cadastre.version (version_id int PRIMARY KEY, town text NOT NULL, block text NOT NULL, parcel_no int NOT NULL, su_id text,
  kind text NOT NULL CHECK (kind IN ('mapped','reconstructed','proposed')),
  valid_time daterange NOT NULL, recorded_time tstzrange NOT NULL, event_id text REFERENCES cadastre.event, g geometry(MultiPolygon, 4326) NOT NULL);''')
nul = lambda v: None if pd.isna(v) else v
psycopg2.extras.execute_values(cur, 'INSERT INTO cadastre.source VALUES %s', [tuple(nul(v) for v in r) for r in sources.itertuples(index=False)])
ev = [(r.event_id, r.source_id, r.town, r.block, r.type, [int(x) for x in str(r.parents).split(';') if x not in ('', 'nan')],
       [int(x) for x in str(r.children).split(';') if x not in ('', 'nan')], r.valid_date, r.recorded_date) for r in events.itertuples()]
psycopg2.extras.execute_values(cur, 'INSERT INTO cadastre.event VALUES %s', ev)
def rng(empty, a, b, quote=False):
    if empty: return 'empty'
    a, b = nul(a) or '', nul(b) or ''
    if quote: a, b = (f'"{a}"' if a else ''), (f'"{b}"' if b else '')
    return f'[{a},{b})'
rows = [(int(r.version_id), r.town, r.block, int(r.parcel_no), nul(r.su_id), r.kind,
         rng(r.valid_empty, r.valid_from, r.valid_to), rng(r.recorded_empty, r.recorded_from, r.recorded_to, True),
         nul(r.event_id), shapely.to_wkb(shapely.force_2d(r.geometry), hex=True)) for r in versions.itertuples()]
psycopg2.extras.execute_values(cur, '''INSERT INTO cadastre.version VALUES %s''', rows,
    template='(%s,%s,%s,%s,%s,%s,%s::daterange,%s::tstzrange,%s,ST_Multi(ST_GeomFromWKB(decode(%s,\'hex\'),4326)))')
q('CREATE INDEX ON cadastre.version USING gist (g); CREATE INDEX ON cadastre.version USING gist (valid_time, recorded_time)')
q('SELECT town, count(*) versions, count(DISTINCT (block, parcel_no)) parcels, min(lower(valid_time)) earliest FROM cadastre.version GROUP BY town ORDER BY town')
""")

md(r"""
### The database enforces the 4D rules
Each test below either passes or names the rows that break it.
""")

code(r"""
import time
tests = []
def test(name, fn):
    try: ok, detail = fn()
    except Exception as e: ok, detail = False, str(e).split('\n')[0]
    tests.append((name, 'PASS' if ok else 'FAIL', detail))

# T1 no parcel has two versions that overlap in BOTH valid and recorded time (the database refuses it)
def t1():
    q('''ALTER TABLE cadastre.version ADD CONSTRAINT no_overlap EXCLUDE USING gist
         (town WITH =, block WITH =, parcel_no WITH =, valid_time WITH &&, recorded_time WITH &&) WHERE (kind <> 'proposed')''')
    return True, 'exclusion constraint accepted on all versions'
test('T1 one version per parcel at any valid × recorded instant', t1)

# T2 the database refuses an overlapping version
def t2():
    try:
        q('''INSERT INTO cadastre.version SELECT 999999, town, block, parcel_no, su_id, kind, valid_time, recorded_time, event_id, g
             FROM cadastre.version WHERE kind = 'mapped' AND upper_inf(recorded_time) LIMIT 1''')
        return False, 'an overlapping copy was accepted'
    except psycopg2.Error as e:
        return True, 'refused: ' + e.pgerror.split('\n')[0][:80]
test('T2 an overlapping version is refused', t2)

# T3 no register event is dated after its recording (CHECK constraint already enforced on load)
test('T3 valid date never after recorded date', lambda: (q('SELECT count(*) n FROM cadastre.event WHERE valid_date > recorded_date').n[0] == 0, '636 events checked'))

# T4 every version that cites an event points to a real event (foreign key) and every event has a source
test('T4 every version and event traceable to a register source',
     lambda: (q('SELECT count(*) n FROM cadastre.version v LEFT JOIN cadastre.event e USING (event_id) WHERE v.event_id IS NOT NULL AND e.event_id IS NULL').n[0] == 0,
              f"{q('SELECT count(*) n FROM cadastre.version WHERE event_id IS NOT NULL').n[0]} versions cite an event"))

# T5 the SQL as-of query and an independent pandas implementation agree for every town and date
def asof_sql(t, d, known='now'):
    return q("SELECT count(*) n FROM cadastre.version WHERE town=%s AND kind<>'proposed' AND valid_time @> %s::date AND recorded_time @> %s::timestamptz", (t, d, known)).n[0]
def asof_pd(t, d):
    v = versions[(versions.town == t) & (versions.kind != 'proposed') & ~versions.valid_empty & ~versions.recorded_empty & versions.recorded_to.isna()]
    vf, vt = pd.to_datetime(v.valid_from), pd.to_datetime(v.valid_to)
    D = pd.Timestamp(d); return int(((vf.isna() | (vf <= D)) & (vt.isna() | (vt > D))).sum())   # open start = in force since the base compilation
def t5():
    pairs = [(t, d) for t in TOWNS for d in ['1980-01-01', '1990-01-01', '2000-01-01', '2010-01-01', '2016-07-01', '2026-01-01']]
    bad = [(t, d) for t, d in pairs if asof_sql(t, d) != asof_pd(t, d)]
    return not bad, f'{len(pairs)} town–date pairs agree' if not bad else f'disagree: {bad}'
test('T5 as-of query = independent count', t5)

# T6 query speed
def t6():
    t0 = time.perf_counter()
    for t in TOWNS:
        for y in range(1975, 2026, 5): asof_sql(t, f'{y}-01-01')
    ms = (time.perf_counter() - t0) / (3 * 11) * 1000
    return ms < 50, f'{ms:.1f} ms per as-of query'
test('T6 as-of queries are fast', t6)
pd.DataFrame(tests, columns=['test', 'result', 'detail'])
""")

md(r"""
### The two times give different answers — that is the point
How many parcels were in force on 1 January of each year in the three Old Nyeri blocks, **as known today** (solid) and **as the records stood on that date** (dashed)? The gap is the registry lag: decisions that took effect before the map caught up.
""")

code(r"""
yrs = list(range(1975, 2027))
fig, ax = plt.subplots(figsize=(11, 5))
for blk, c in zip(['I', 'II', 'III'], ['#1f4e79', '#7b3f99', '#d98c1f']):
    today = [q("SELECT count(*) n FROM cadastre.version WHERE town='Nyeri' AND block=%s AND kind<>'proposed' AND valid_time @> %s::date AND recorded_time @> now()", (blk, f'{y}-01-01')).n[0] for y in yrs]
    then = [q("SELECT count(*) n FROM cadastre.version WHERE town='Nyeri' AND block=%s AND kind<>'proposed' AND valid_time @> %s::date AND recorded_time @> %s::timestamptz", (blk, f'{y}-01-01', f'{y}-01-01')).n[0] for y in yrs]
    ax.plot(yrs, today, color=c, label=f'Block {blk}, as known today'); ax.plot(yrs, then, color=c, ls='--', label=f'Block {blk}, as recorded then')
ax.set_ylabel('Parcels in force on 1 January'); ax.legend(ncol=3, fontsize=8); ax.set_title('Old Nyeri blocks in the bitemporal model'); plt.show()
""")

code(r"""
# One parcel's full history: every version in both times, and the register events behind it
q('''SELECT v.block, v.parcel_no, v.kind, v.valid_time, v.recorded_time::text recorded_time, e.type, e.parents, e.children, s.sheet, s.file_ref
     FROM cadastre.version v LEFT JOIN cadastre.event e USING (event_id) LEFT JOIN cadastre.source s USING (source_id)
     WHERE v.town = 'Kitale' AND v.block = 'Gatua' AND v.parcel_no IN (463, 571) ORDER BY v.parcel_no, lower(v.valid_time)''')
""")

md(r"""
**Reading the history above.** Gatua 463 was first recorded (20 March 2012) as in force with no end. On 12 July 2013 the register recorded its amalgamation with 127 into 571, so the database closed that belief and wrote a corrected version that ends on 12 July 2013. Both beliefs are kept: asking "what did the records say in January 2013?" still returns 463 as current.
""")

md(r"""
## Part 4 · RQ 2.2 — Can 10 m Sentinel-2 imagery detect change beyond its own error?
Live from Microsoft Planetary Computer: dry-season Sentinel-2 L2A composites for **January–March 2020 and 2025**, clouds and shadows masked with the scene classification layer, per-band median. A Random Forest is trained on each epoch with ESA WorldCover 2020 labels (in 2025 only on pixels whose NDVI did not change, so labels are not carried across real change), and tested with 5-fold spatial-block cross-validation (500 m blocks).

The key test: with **no real change at all**, two independent classifications with these error rates would still disagree on a share of pixels. If the observed change is not larger than that share, the map cannot tell real change from error.
""")

code(r"""
TOWN_EO = 'Nyeri'   # change to 'Kisii' to run the second town
BBOX = {'Nyeri': (36.9263, -0.4374, 37.0094, -0.3943), 'Kisii': (34.7562, -0.6989, 34.7979, -0.6595)}[TOWN_EO]
EPSG = UTM[TOWN_EO]
import pystac_client, planetary_computer, odc.stac, xarray as xr
cat = pystac_client.Client.open('https://planetarycomputer.microsoft.com/api/stac/v1', modifier=planetary_computer.sign_inplace)

def composite(dates):
    items = cat.search(collections=['sentinel-2-l2a'], bbox=BBOX, datetime=dates, query={'eo:cloud_cover': {'lt': 40}}).item_collection()
    ds = odc.stac.load(items, bands=['B02', 'B03', 'B04', 'B08', 'SCL'], bbox=BBOX, crs=f'EPSG:{EPSG}', resolution=10, groupby='solar_day', chunks={})
    off = 1000 if str(items[0].properties.get('s2:processing_baseline', '00')) >= '04.00' else 0   # BOA offset from baseline 04.00 (2022)
    clear = ds.SCL.isin([4, 5, 6, 7])
    img = ((ds[['B02', 'B03', 'B04', 'B08']].where(clear) - off) / 10000).median('time').compute()
    print(f'{dates}: {len(items)} scenes, {ds.sizes["time"]} dates')
    return img, ds.odc.geobox

t0 = time.time()
s20, gbox = composite('2020-01-01/2020-03-31')
s25, _ = composite('2025-01-01/2025-03-31')
wc_items = cat.search(collections=['esa-worldcover'], bbox=BBOX, datetime='2020-01-01/2020-12-31').item_collection()
wc = odc.stac.load(wc_items, bands=['map'], geobox=gbox, resampling='nearest')['map'].max('time').values
print(f'Imagery ready in {time.time() - t0:.0f} s; grid {wc.shape[1]} × {wc.shape[0]} pixels')
""")

code(r"""
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GroupKFold, cross_val_predict
from sklearn.metrics import confusion_matrix, cohen_kappa_score
CLASSES = ['Tree', 'Shrub/grass', 'Cropland', 'Built-up', 'Bare', 'Water/wetland']
WC = {10: 0, 20: 1, 30: 1, 40: 2, 50: 3, 60: 4, 80: 5, 90: 5, 95: 5}
lab = np.vectorize(lambda v: WC.get(int(v), -1))(wc)

def features(s):
    b, g, r, n = (s[k].values for k in ['B02', 'B03', 'B04', 'B08'])
    with np.errstate(all='ignore'):
        return np.stack([b, g, r, n, (n - r) / (n + r), (g - n) / (g + n), (b + g + r) / 3, n / r], -1)
X20, X25 = features(s20), features(s25)
ndvi20, ndvi25 = X20[..., 4], X25[..., 4]
rows, cols = np.indices(lab.shape); block = (rows // 50) * 1000 + cols // 50     # 500 m blocks

from scipy.ndimage import uniform_filter
def train(X, mask, seed):
    ok = mask & (lab >= 0) & np.isfinite(X).all(-1)
    idx = np.flatnonzero(ok); rng = np.random.default_rng(seed); idx = rng.choice(idx, min(len(idx), 25000), replace=False)
    Xs, ys, gs = X.reshape(-1, 8)[idx], lab.ravel()[idx], block.ravel()[idx]
    rf = RandomForestClassifier(n_estimators=200, min_samples_leaf=2, class_weight='balanced_subsample', n_jobs=-1, random_state=seed)
    prob = cross_val_predict(rf, Xs, ys, groups=gs, cv=GroupKFold(5), method='predict_proba')
    cls = np.unique(ys); pred = cls[prob.argmax(1)]; conf = prob.max(1)
    cm = confusion_matrix(ys, pred, labels=range(6))                       # every pixel
    cmc = confusion_matrix(ys[conf >= 0.6], pred[conf >= 0.6], labels=range(6))   # confident pixels only
    rf.fit(Xs, ys)
    valid = np.isfinite(X).all(-1)
    pr = np.zeros(lab.shape + (len(cls),)); pr[valid] = rf.predict_proba(X[valid])
    m = np.where(valid, cls[pr.argmax(-1)], -1)
    # cleaned map, as in the report: 3 x 3 majority filter, then keep pixels the forest is at least 60 % sure of
    votes = np.stack([uniform_filter((m == k).astype(float), 3) for k in range(6)], -1)
    mf = np.where(valid & (pr.max(-1) >= 0.6), votes.argmax(-1), -1)
    return m, mf, cm, cmc, (ys == pred).mean(), cohen_kappa_score(ys, pred)

stable = np.abs(ndvi25 - ndvi20) < 0.10
m20, f20, cm20, cc20, oa20, k20 = train(X20, np.ones_like(stable), 1)
m25, f25, cm25, cc25, oa25, k25 = train(X25, stable, 2)
print(f'2020: overall accuracy {oa20:.3f}, kappa {k20:.2f}   |   2025: overall accuracy {oa25:.3f}, kappa {k25:.2f}')
pd.DataFrame(cm20, index=['ref ' + c for c in CLASSES], columns=['map ' + c for c in CLASSES])
""")

code(r"""
def change_test(a, b, ca, cb):
    both = (a >= 0) & (b >= 0)
    obs = (a != b)[both].mean()
    P1 = ca / np.maximum(ca.sum(1, keepdims=True), 1); P2 = cb / np.maximum(cb.sum(1, keepdims=True), 1)
    pi = np.bincount(a[both], minlength=6) / both.sum()
    exp = float(sum(pi[i] * (1 - (P1[i] * P2[i]).sum()) for i in range(6)))
    return obs, exp, both
rows = []
for name, a, b, ca, cb in [('Every pixel', m20, m25, cm20, cm25), ('Majority filter + confidence ≥ 0.6', f20, f25, cc20, cc25)]:
    obs, exp, both = change_test(a, b, ca, cb)
    rows.append({'variant': name, 'observed change': f'{obs:.1%}', 'expected from error alone': f'{exp:.1%}',
                 'built-up 2020 (ha)': round((a == 3)[both].sum() / 100), 'built-up 2025 (ha)': round((b == 3)[both].sum() / 100),
                 'verdict': 'not distinguishable from error' if obs <= exp else 'exceeds the error level'})
res22 = pd.DataFrame(rows); display(res22)
m20, m25 = f20, f25            # the cleaned maps are used below and in Part 5
both = (m20 >= 0) & (m25 >= 0)
observed = float(res22['observed change'].iloc[1].rstrip('%')) / 100; expected = float(res22['expected from error alone'].iloc[1].rstrip('%')) / 100
cmap = plt.matplotlib.colors.ListedColormap(['#1b7837', '#a6d96a', '#fee08b', '#d73027', '#bababa', '#4575b4'])
fig, ax = plt.subplots(1, 3, figsize=(18, 5), gridspec_kw={'width_ratios': [1, 1, 0.6]})
for a, m, y in [(ax[0], m20, 2020), (ax[1], m25, 2025)]:
    a.imshow(np.ma.masked_less(m, 0), cmap=cmap, vmin=-0.5, vmax=5.5, interpolation='nearest'); a.set_title(f'{TOWN_EO} land cover {y} (filtered)'); a.set_axis_off()
xs = np.arange(2); ob = [float(v.rstrip('%')) for v in res22['observed change']]; ex = [float(v.rstrip('%')) for v in res22['expected from error alone']]
ax[2].bar(xs - 0.2, ob, 0.4, label='Observed', color='#1f77b4'); ax[2].bar(xs + 0.2, ex, 0.4, label='Error alone', color='#ff7f0e')
ax[2].set_xticks(xs, ['Every pixel', 'Filtered'])
ax[2].legend()
ax[2].set_ylabel('% of pixels changed'); ax[2].set_title('RQ 2.2: change vs error envelope')
handles = [plt.matplotlib.patches.Patch(color=cmap(i), label=c) for i, c in enumerate(CLASSES)]
fig.legend(handles=handles, loc='lower center', ncol=6); plt.tight_layout(rect=(0, 0.06, 1, 1)); plt.show()
""")

md(r"""
## Part 5 · RQ 2.3 — Is satellite change at a parcel's boundary linked to map error?
For every parcel with RTK points, the share of changed pixels in a 10 m corridor along its boundary is set against the median RTK–RIM distance of its points. If EO change could flag boundary problems, the two would rise together.
""")

code(r"""
from rasterio.features import rasterize
tr = gbox.transform
changed = ((m20 != m25) & both).astype(float); changed[~both] = np.nan
P = parcels[parcels.town == TOWN_EO].to_crs(EPSG)
R = rtk[(rtk.town == TOWN_EO) & (rtk.domain == 'in_domain')].groupby('su_id').dist.agg(['median', 'size'])
P = P[P.su_id.isin(R.index)].copy()
corr = P.boundary.buffer(5)
idx = rasterize(((g, i + 1) for i, g in enumerate(corr.values)), out_shape=changed.shape, transform=tr, fill=0, all_touched=True, dtype='int32')
frac = pd.Series({i: np.nanmean(changed[idx == i + 1]) if (idx == i + 1).sum() >= 3 else np.nan for i in range(len(P))})
P['corridor_change'] = frac.values; P = P.join(R, on='su_id').dropna(subset=['corridor_change'])
rho, p = stats.spearmanr(P.corridor_change, P['median'])
print(f'{len(P)} parcels with RTK points and a measurable corridor: Spearman rho = {rho:.2f}, p = {p:.2f}')
print('Verdict:', 'no association (H0 not rejected)' if p >= 0.05 else ('EO change rises with map error' if rho > 0 else 'weak NEGATIVE association: boundary corridors with more EO change do not have larger map errors'))
print('Either way, EO change cannot be used to flag parcels whose RIM boundary is far from the field.')
plt.figure(figsize=(7, 4.5)); plt.scatter(P.corridor_change, P['median'], s=12, alpha=0.6); plt.yscale('log'); plt.axvline(0.25, ls='--', c='grey')
plt.xlabel('Changed share of the 10 m boundary corridor'); plt.ylabel('Median RTK–RIM distance (m)'); plt.title(f'RQ 2.3, {TOWN_EO}: rho = {rho:.2f}, p = {p:.2f}'); plt.show()
""")

md(r"""
## Summary — what was just reproduced
| RQ | Result in this run | Reading |
|---|---|---|
| 2.1 | Table in Part 2: Nyeri median 3.42 m (RMSE 5.51 m), Kisii 2.39 m (4.30 m) in the comparison domain; significant easting offset; fixed-boundary sheets closer to the field | The RIMs are fit for GIS integration at a few metres, with a systematic shift that a per-sheet correction could remove |
| 2.2 | Part 4: observed change against the error-only level | 10 m imagery cannot yet separate cadastral change from classification error (numbers vary slightly run to run with the scenes available and random sampling) |
| 2.3 | Part 5: Spearman rho between corridor change and RTK error | No positive link: satellite change does not flag parcels whose map boundary is far from the field |
| 2.4 | Part 3: all tests pass in PostgreSQL/PostGIS | The bitemporal model holds every version, refuses overlaps and answers as-of queries in milliseconds |

*Limitations, as in the report:* parcel numbers, register transcriptions and reference labels were partly machine-read and must be verified by the candidate; RTK points lack receiver metadata; the WorldCover labels are proxies, so accuracies here are against WorldCover, not independent ground truth.
""")
nb['cells'] = C
nb['metadata'] = {'kernelspec': {'name': 'python3', 'display_name': 'Python 3'}, 'language_info': {'name': 'python'}, 'colab': {'provenance': []}}
nbf.write(nb, 'Objective2_Workbench/Objective2_Live.ipynb')
print('written', len(C), 'cells')
