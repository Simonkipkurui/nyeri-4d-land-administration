# %% [markdown]
# # Objective Two · Notebook 1 — Cadastral records and data preprocessing
# **Reproduces O2v13 Sections 4.2 and 4.3:** record evidence by sheet group (Table 4.1a), parcel-number sources (Table 4.1b), block assignment and register checks, register-to-map consistency (Table 4.1c), sheet frames from the printed grid-corner values (Table 4.2b), georeferencing control recovered from the scan auxiliary files (Table 4.2a), the Kisii datum-transformation sensitivity, and the topology audit of the digitised fabric — for Nyeri, Kisii and Kitale.
#
# Every cell prints the number it computes next to the number printed in O2v13, so differences are visible.
#
# *Run in Colab: Runtime → Run all (about 2 minutes).*

# %%
import os, sys, subprocess, urllib.request
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'geopandas', 'shapely>=2', 'pyogrio', 'pyproj', 'scipy', 'matplotlib', 'openpyxl', 'rasterio'], check=False)
if not os.path.exists('o2lib.py'):
    for b in ['o2-workbench-20261207', 'general-4d-platform-70cfbca4', 'main']:
        try: urllib.request.urlretrieve(f'https://raw.githubusercontent.com/Simonkipkurui/nyeri-4d-land-administration/{b}/Objective2_Reproduction/o2lib.py', 'o2lib.py'); break
        except Exception: pass
import o2lib
from o2lib import compare, UTM
o2lib.get_data()
D = o2lib.load()
import numpy as np, pandas as pd, geopandas as gpd, matplotlib.pyplot as plt, re, warnings
warnings.filterwarnings('ignore')
NY, KS, KT = D['parcels']['Nyeri'], D['parcels']['Kisii'], D['parcels']['Kitale']
R = D['registers']
print({t: len(p) for t, p in D['parcels'].items()})

# %% [markdown]
# ## 4.2.1–4.2.2 Records and boundary type (Table 4.1a)
# Active parcel representations by sheet group, with the regime printed on each sheet's title block.

# %%
grp = {'BLOCK1/INSET1': 'Municipality Block 1 (inset)', 'BLOCK4/S1': 'Municipality Block 4 (S1 + S2)', 'BLOCK4/S2': 'Municipality Block 4 (S1 + S2)',
       'BLOCK11/S1': 'Municipality Blocks 11 and 12', 'BLOCK11/S2': 'Municipality Blocks 11 and 12', 'BLOCK12/S1': 'Municipality Blocks 11 and 12'}
labelled = {'120/4/19/4', '120/4/19/7', '120/4/19/12', '120/4/20/1', '120/4/20/9', '120/4/20/10'}
NY['sheet_group_41a'] = [grp.get(m, 'Old Nyeri Town 19/4, 7, 12; 20/1, 9, 10' if m in labelled else 'Old Nyeri Town 19/8, 11; 20/5, 6 (formerly "unconfirmed")') for m in NY.map_sheet]
t41a = NY.groupby('sheet_group_41a').agg(active_parcels=('uid', 'size'), regime=('regime', 'first'), scale=('scale', lambda s: ', '.join(sorted(set(s)))))
display(t41a)
compare([('Block 1 inset', 104, t41a.active_parcels.get('Municipality Block 1 (inset)')),
         ('Block 4 S1+S2', 254, t41a.active_parcels.get('Municipality Block 4 (S1 + S2)')),
         ('Blocks 11 and 12', 165, t41a.active_parcels.get('Municipality Blocks 11 and 12')),
         ('Old Nyeri, labelled sheets', 1127, t41a.active_parcels.get('Old Nyeri Town 19/4, 7, 12; 20/1, 9, 10')),
         ('Old Nyeri, formerly unconfirmed', 1438, t41a.active_parcels.get('Old Nyeri Town 19/8, 11; 20/5, 6 (formerly "unconfirmed")')),
         ('Fixed-boundary parcels', 523, int((NY.regime == 'fixed').sum())), ('General-boundary parcels', 2565, int((NY.regime == 'general').sum())),
         ('Kisii parcels (all general)', 1460, len(KS)), ('Kitale parcels (all general)', 1310, len(KT))])

# %% [markdown]
# ## 4.2.3 Sheet frames from the printed grid-corner values (Table 4.2b)
# Each Old Nyeri sheet prints the UTM coordinates of its south-west neatline corner. Two printed corners (120/4/19/11 and 120/4/20/5) and the regular sheet size (1,391.5 × 1,383.0 m, four sheets to a row, 120/4/20 east of 120/4/19) reconstruct every frame in Arc 1960 / UTM 37S. Each parcel is transformed back to that system and tested against its own frame.

# %%
from shapely.geometry import box
import shapely
W, H = 1391.5, 1383.0
x19_11, y19_11 = 269056.8, 9951615.6           # printed SW corner of 120/4/19/11
def frame(sheet):
    series, n = sheet.split('/')[2], int(sheet.split('/')[3])
    col = (n - 1) % 4 + (4 if series == '20' else 0); row = (n - 1) // 4
    x = x19_11 + (col - 2) * W; y = y19_11 - (row - 2) * H
    return box(x, y, x + W, y + H)
print('Check: 120/4/20/5 SW corner computed', [round(v, 1) for v in frame('120/4/20/5').bounds[:2]], '— printed 271,839.6 / 9,952,998.8')
on = NY[NY.rim_sheet.str.startswith('120/')].to_crs(21037)     # Arc 1960 / UTM 37S
rows = []
for sh, g in on.groupby('rim_sheet'):
    f = frame(sh); fb = f.boundary
    prot = []
    for geom in g.geometry:
        xy = shapely.get_coordinates(geom); pts = shapely.points(xy); out = ~shapely.within(pts, f)
        prot.append(shapely.distance(pts[out], fb).max() if out.any() else 0.0)
    prot = np.array(prot)
    inside = int((g.geometry.representative_point().within(f)).sum())
    pts = shapely.points(np.vstack([shapely.get_coordinates(geom) for geom in g.geometry]))
    near = pts[shapely.distance(pts, fb) < 10]
    signed = np.where(shapely.within(near, f), -1, 1) * shapely.distance(near, fb)
    rows.append(dict(sheet=sh, parcels=len(g), inside_own_frame=inside, max_protrusion_m=prot.max(), p95_protrusion_m=np.percentile(prot, 95),
                     median_offset_at_neatline_m=np.median(signed) if len(near) else np.nan))
t42b = pd.DataFrame(rows).set_index('sheet').round(2); display(t42b)
rep = {'120/4/19/4': (93, 65.37, 3.81, -1.88), '120/4/19/7': (221, 3.28, 0.00, -2.86), '120/4/19/8': (490, 7.05, 0.20, -0.95), '120/4/19/11': (96, 1.20, 0.00, -1.31),
       '120/4/19/12': (354, 2.05, 0.00, -3.24), '120/4/20/1': (232, 8.59, 2.71, 1.44), '120/4/20/5': (849, 6.60, 0.89, -0.65), '120/4/20/6': (3, 2.70, 2.59, 1.45),
       '120/4/20/9': (221, 1.58, 0.00, -1.43), '120/4/20/10': (6, 2.00, 2.00, 1.59)}
compare([(f'{s} max protrusion (m)', v[1], t42b.loc[s, 'max_protrusion_m']) for s, v in rep.items()] +
        [(f'{s} median neatline offset (m)', v[3], t42b.loc[s, 'median_offset_at_neatline_m']) for s, v in rep.items()] +
        [('Formerly unconfirmed parcels inside own frame', 1431, int(t42b.loc[['120/4/19/8', '120/4/19/11', '120/4/20/5', '120/4/20/6'], 'inside_own_frame'].sum())),
         ('Labelled sheets inside own frame', 1125, int(t42b.loc[list(labelled), 'inside_own_frame'].sum()))])

# %% [markdown]
# %% [markdown]
# *Note.* The report read the south-west corner printed on each sheet; here every frame is rebuilt from two printed corners and the regular sheet grid, so neatline offsets on a few sheets differ by up to about 0.6 m. The count of parcels inside their own frame is the same.

# %% [markdown]
# ## 4.2.4 Nyeri parcel numbers and registration blocks (Table 4.1b)

# %%
src = NY.parcel_no_source.fillna('')
t41b = pd.Series({
    'Number already in the digitised layer': (src == 'digitised_attribute').sum(),
    'Read from the RIM scan, high confidence': (src.str.startswith('rim_scan') & (NY.read_conf == 'h')).sum(),
    'Read from the RIM scan, medium confidence': (src.str.startswith('rim_scan') & (NY.read_conf == 'm')).sum(),
    'Read from the RIM scan, low confidence': (src.str.startswith('rim_scan') & (NY.read_conf == 'l')).sum(),
    'Road reserve, open land, proposed plot or sliver': src.str.contains('no number on RIM').sum(),
    'Unresolved': src.str.startswith('unresolved').sum()}, name='parcels')
display(t41b.to_frame())
blk = NY.block.value_counts()
compare([('Digitised layer', 1669, t41b.iloc[0]), ('Scan high', 572, t41b.iloc[1]), ('Scan medium', 499, t41b.iloc[2]), ('Scan low', 203, t41b.iloc[3]),
         ('No number on the RIM', 92, t41b.iloc[4]), ('Unresolved', 53, t41b.iloc[5]), ('Parcels with a number', 2943, int(NY.parcel_no.notna().sum())),
         ('Block I', 1384, blk.get('I')), ('Block II', 774, blk.get('II')), ('Block III', 407, blk.get('III')),
         ('Same-sheet register agrees on block', 855, int((NY.register_block_check == 'agree').sum())),
         ('Parcels named in a same-sheet register entry', 861, int(NY.register_block_check.notna().sum())),
         ('Same parcel on adjacent sheets', 121, int((NY.dup_type == 'same parcel on adjacent sheets').sum())),
         ('Number conflicts', 295, int((NY.dup_type == 'number conflict (needs check)').sum())),
         ('Kisii parcels with a number', 1368, int(KS.parcel_no.notna().sum())), ('Kitale parcels with a number', 1132, int(KT.parcel_no.notna().sum()))])

# %%
fig, ax = plt.subplots(1, 2, figsize=(16, 7))
s = NY.to_crs(UTM['Nyeri'])
s.assign(src=src.str.split(' ').str[0].replace({'rim_scan_reading_pass2': 'rim_scan_reading'})).plot(column='src', categorical=True, legend=True, ax=ax[0], lw=0.1, edgecolor='grey', cmap='tab10')
s.plot(column='block', categorical=True, legend=True, ax=ax[1], lw=0.1, edgecolor='grey', cmap='Set2')
ax[0].set_title('Figure 4.0b (A): source of the parcel number'); ax[1].set_title('Figure 4.0b (B): registration block')
for a in ax: a.set_axis_off()
plt.tight_layout(); plt.show()

# %% [markdown]
# ## 4.2.5 Amendment registers linked to parcels (Table 4.1c) — all three towns
# The registers are parsed into parent and child parcel numbers. A parcel number "is on the map" when the same block holds a mapped parcel with that number. Officer names are not part of the data.
#
# *Note.* Kitale reproduces exactly. For Nyeri and Kisii the report applied further hand rules to the transcriptions (sheet-level block for entries that do not name one, de-duplication of events entered on two sheets, exclusion of cancelled entries), so the counts here are close but not identical; the attribute tables themselves (Table 4.1b and the block checks above) reproduce exactly.

# %%
def numbers(s):
    """Parcel numbers in a register cell: 312 · 323-329 · 1031-32 · 415 to 420 · 303 & 375 · 202-205;220-221 · 622? (question mark = uncertain)."""
    if not isinstance(s, str) and (s is None or (isinstance(s, float) and np.isnan(s))): return []
    s = str(s).replace('–', '-').replace(' to ', '-').replace('&', ';').replace(' and ', ';').replace(',', ';').replace('/', ';')
    s = re.sub(r'\([^)]*\)', '', s); out = []
    for part in re.split(r'[;\s]+', s):
        if '?' in part: continue                     # an illegible digit: the number is not counted
        m = re.fullmatch(r'(\d+)[A-Za-z]?\??-(\d+)[A-Za-z]?\??', part)
        if m:
            a, b = m.group(1), m.group(2)
            if len(b) < len(a): b = a[:len(a) - len(b)] + b
            a, b = int(a), int(b)
            if 0 <= b - a <= 400: out += list(range(a, b + 1))
            continue
        m = re.fullmatch(r'(\d+)[A-Za-z]?\??', part)
        if m: out.append(int(m.group(1)))
    return out

def mapped_set(P, blockcol='block'):
    no = pd.to_numeric(P.parcel_no.astype(str).str.extract(r'^(\d+)')[0], errors='coerce')
    return {(str(b), int(n)) for b, n in zip(P[blockcol], no) if pd.notna(n)}

def register_check(entries, P, newcol, oldcol):
    """Unique (block, number) pairs created by entries that name their block, and how many are on the current map;
    lineage events with a stated parent are classified once even when entered on two sheets."""
    on = mapped_set(P); created = set(); ev = {}
    for _, e in entries.iterrows():
        b = str(e.block).rstrip('?').strip()
        if b in ('nan', '', 'None'): continue
        kids = numbers(e[newcol]); created |= {(b, k) for k in kids}
        par = numbers(e[oldcol])
        if par and kids:
            key = (b, tuple(par), tuple(sorted(kids)))
            if key in ev: continue
            mk = sum((b, k) in on for k in kids); retired = not any((b, p) in on for p in par)
            ev[key] = ('Consistent' if mk == len(kids) and retired else 'Parent not retired' if mk == len(kids)
                       else 'Children partly mapped' if mk > 0 else 'Children not mapped')
    return len(created), sum(x in on for x in created), pd.Series(list(ev.values()), dtype=object).value_counts()

old = R[(R.town == 'Nyeri') & R.sheet.astype(str).str.startswith('120/')]
old_ok = old[old.read_conf.isin(['h', 'm', 'l']) & old.block.astype(str).str.match(r'^(I|II|III)\??$')]
c_ny, p_ny, v_ny = register_check(old_ok, NY, 'new_parcel', 'old_parcel')
display(v_ny.to_frame('events'))
ks = R[R.town == 'Kisii']; c_ks, p_ks, v_ks = register_check(ks, KS, 'new_parcels', 'old_parcel')
kt = R[R.town == 'Kitale'].copy(); kt['block'] = np.where(kt.sheet.str.contains('Gatua', case=False), 'Gatua', 'Bikeke')
KT2 = KT.assign(block=KT.sheet); c_kt, p_kt, v_kt = register_check(kt, KT2, 'new_parcels', 'old_parcel')
compare([('Old Nyeri register entries', 549, len(old)), ('… high / medium / low', '289/153/107', '/'.join(str((old.read_conf == c).sum()) for c in 'hml')),
         ('Old Nyeri: created numbers on the current RIM (%)', 85.1, round(100 * p_ny / c_ny, 1)),
         ('Old Nyeri lineage events with a parent', 101, int(v_ny.sum())), ('… consistent', 54, v_ny.get('Consistent', 0)),
         ('Kisii register entries', 266, len(ks)), ('Kisii created numbers', 777, c_ks), ('Kisii created numbers on the map', 662, p_ks),
         ('Kisii entries with a parent', 39, int(v_ks.sum())), ('… consistent', 18, v_ks.get('Consistent', 0)),
         ('Kitale register entries', 136, len(kt)), ('Kitale created numbers', 760, c_kt), ('Kitale created numbers on the map', 296, p_kt),
         ('Kitale fully consistent', 24, v_kt.get('Consistent', 0))])

# %% [markdown]
# ## 4.3 Georeferencing control recovered from the scan auxiliary files (Table 4.2a)
# ArcGIS stores the ground control points of each georeferenced scan in its `.aux.xml` file. A six-parameter affine is fitted by least squares; leave-one-out residuals are more realistic with only four GCPs (two degrees of freedom).

# %%
import xml.etree.ElementTree as ET
def gcps(path):
    root = ET.parse(path).getroot(); S, T = root.find('.//SourceGCPs'), root.find('.//TargetGCPs')
    if S is None or T is None: return np.empty((0, 2)), np.empty((0, 2))
    return np.array([float(d.text) for d in S]).reshape(-1, 2), np.array([float(d.text) for d in T]).reshape(-1, 2)
def affine_res(src, dst):
    A = np.c_[src, np.ones(len(src))]; coef, *_ = np.linalg.lstsq(A, dst, rcond=None)
    return np.hypot(*(A @ coef - dst).T)
rows = []
for name, f in [('Block 1 inset (1:1,000)', 'block1_inset'), ('Block 11 sheet 2 (1:2,500)', 'block11_sheet2'), ('Block 12 sheet 1 (1:2,500)', 'block12_sheet1'),
                ('Old Nyeri 120/4/19/12', 'old_nyeri_120_4_19_12'), ('Old Nyeri 120/4/20/9', 'old_nyeri_120_4_20_9')]:
    s, t = gcps(f'data/gcp/{f}.aux.xml')
    if len(s) < 3: rows.append(dict(sheet=name, GCPs='none stored')); continue
    r = affine_res(s, t); loo = []
    for i in range(len(s)):
        k = np.arange(len(s)) != i; A = np.c_[s[k], np.ones(k.sum())]; c, *_ = np.linalg.lstsq(A, t[k], rcond=None)
        loo.append(np.hypot(*(np.r_[s[i], 1] @ c - t[i])))
    px = np.hypot(*(np.linalg.lstsq(np.c_[s, np.ones(len(s))], t, rcond=None)[0][0]))
    rows.append(dict(sheet=name, GCPs=len(s), system='Arc 1960 / UTM 37S', GCP_RMS_m=np.sqrt(np.mean(r ** 2)), leave_one_out_m=np.sqrt(np.mean(np.square(loo))), scan_pixel_m=px))
t42a = pd.DataFrame(rows).set_index('sheet').round(3); display(t42a)
compare([('Block 1 GCP RMS', 0.09, t42a.loc['Block 1 inset (1:1,000)', 'GCP_RMS_m']), ('Block 1 leave-one-out', 0.36, t42a.loc['Block 1 inset (1:1,000)', 'leave_one_out_m']),
         ('Block 11 GCP RMS', 0.03, t42a.loc['Block 11 sheet 2 (1:2,500)', 'GCP_RMS_m']), ('Block 11 leave-one-out', 0.12, t42a.loc['Block 11 sheet 2 (1:2,500)', 'leave_one_out_m']),
         ('Block 12 GCP RMS', 0.45, t42a.loc['Block 12 sheet 1 (1:2,500)', 'GCP_RMS_m']), ('Block 12 leave-one-out', 1.79, t42a.loc['Block 12 sheet 1 (1:2,500)', 'leave_one_out_m']),
         ('Block 1 scan pixel (m)', 0.085, t42a.loc['Block 1 inset (1:1,000)', 'scan_pixel_m']), ('Block 12 scan pixel (m)', 0.211, t42a.loc['Block 12 sheet 1 (1:2,500)', 'scan_pixel_m'])])

# %% [markdown]
# ## 4.3 Kisii datum transformation sensitivity
# The Kisii RIM came in Arc 1960 / UTM 36S and was transformed with EPSG operation 1284 (Arc 1960 to WGS 84 (2), Kenya). Re-running with the regional operation 1122 tests how much the choice matters for the RTK comparison.

# %%
from pyproj import Transformer
import shapely
from pyproj.transformer import TransformerGroup
import json
ops = {}
for t in TransformerGroup('EPSG:4210', 'EPSG:4326', always_xy=True).transformers:
    j = json.loads(t.to_json())
    if isinstance(j.get('id'), dict): ops[int(j['id']['code'])] = t
print('Available operations:', {k: v.description for k, v in ops.items()})
to_arc = lambda g: shapely.transform(g, lambda xy: np.c_[ops[1284].transform(xy[:, 0], xy[:, 1], direction='INVERSE')])
to_alt = lambda g: shapely.transform(g, lambda xy: np.c_[ops[1122].transform(xy[:, 0], xy[:, 1])])
ks_alt = KS.copy(); ks_alt['geometry'] = [to_alt(to_arc(g)) for g in KS.geometry]
ks_alt = gpd.GeoDataFrame(ks_alt, crs=4326)
o = D['rtk_db'][D['rtk_db'].town == 'Kisii'].to_crs(32736)
def tierc(P):
    b = P.to_crs(32736).boundary.values; (oi, pi), d = shapely.STRtree(b).query_nearest(o.geometry.values, return_distance=True, all_matches=False)
    return d
d0, d1 = tierc(KS), tierc(ks_alt)
c0 = KS.to_crs(32736).unary_union.centroid; c1 = ks_alt.to_crs(32736).unary_union.centroid
compare([('Centre shift east (m)', -1.58, round(c1.x - c0.x, 2)), ('Centre shift north (m)', -3.06, round(c1.y - c0.y, 2)),
         ('Tier C line RMSE, op 1284 (m)', 7.18, round(o2lib.rmse(d0), 2)), ('Tier C line RMSE, op 1122 (m)', 7.56, round(o2lib.rmse(d1), 2)),
         ('Median, op 1284 (m)', 2.53, round(np.median(d0), 2)), ('Median, op 1122 (m)', 3.66, round(np.median(d1), 2))])

# %% [markdown]
# ## 4.3 Topology audit of the digitised fabric (Nyeri and Kisii)
# Plotting tolerance 0.2 mm at map scale (0.5 m at 1:2,500, 0.2 m at 1:1,000, 0.1 m at 1:500). An overlap is within tolerance when its mean width (2 × area / perimeter) is below the tolerance; a pair is a nested duplicate when the overlap covers most of the smaller polygon.

# %%
def topo(P, sheetcol, scalecol=None, epsg=32737):
    """Overlaps within a sheet are counted from 0.01 m², overlaps across sheet edges from 0.5 m²; a pair is a nested
    duplicate when the overlap covers more than half of the smaller polygon."""
    g = P.to_crs(epsg).reset_index(drop=True)
    tol = 0.0002 * (g[scalecol].str.replace('1:', '').str.replace(',', '').astype(float).values if scalecol else np.full(len(g), 2500.0))
    invalid = int((~g.geometry.is_valid).sum())
    tree = shapely.STRtree(g.geometry.values); a, b = tree.query(g.geometry.values, predicate='intersects'); m = a < b; a, b = a[m], b[m]
    inter = shapely.intersection(g.geometry.values[a], g.geometry.values[b]); area = shapely.area(inter)
    width = 2 * area / np.maximum(shapely.length(inter), 1e-9)
    nested = area / np.minimum(g.geometry.area.values[a], g.geometry.area.values[b]) > 0.5
    t = np.maximum(tol[a], tol[b]); same = g[sheetcol].values[a] == g[sheetcol].values[b]
    r = {}
    for lab, s, amin in [('within sheet', same, 0.01), ('across sheets', ~same, 0.5)]:
        s = s & (area > amin)
        r[lab] = dict(pairs=int(s.sum()), within_tolerance=int((s & ~nested & (width <= t)).sum()), beyond_tolerance=int((s & ~nested & (width > t)).sum()),
                      nested_or_duplicate=int((s & nested).sum()), area_beyond_tol_m2=round(float(area[s & ~nested & (width > t)].sum())),
                      area_edge_overlaps_m2=round(float(area[s & ~nested].sum())), area_nested_m2=round(float(area[s & nested].sum())))
    thin = 4 * np.pi * g.area / g.length ** 2
    return invalid, pd.DataFrame(r).T, int(((g.area < 20) | (thin < 0.05)).sum())
inv_ny, top_ny, sl_ny = topo(NY, 'map_sheet', 'scale', 32737); print('Nyeri invalid polygons:', inv_ny, '· slivers:', sl_ny); display(top_ny)
inv_ks, top_ks, sl_ks = topo(KS, 'sheet', None, 32736); print('Kisii invalid polygons:', inv_ks, '· slivers:', sl_ks); display(top_ks)
compare([('Nyeri invalid polygons', 0, inv_ny), ('Nyeri within-sheet overlapping pairs', 76, top_ny.loc['within sheet', 'pairs']),
         ('… within tolerance', 72, top_ny.loc['within sheet', 'within_tolerance']), ('… beyond tolerance', 2, top_ny.loc['within sheet', 'beyond_tolerance']),
         ('… nested duplicates', 2, top_ny.loc['within sheet', 'nested_or_duplicate']), ('Nyeri slivers', 10, sl_ny),
         ('Nyeri cross-sheet overlapping pairs', 184, top_ny.loc['across sheets', 'pairs']), ('… digitised on both sheets', 42, top_ny.loc['across sheets', 'nested_or_duplicate']),
         ('… edge overlaps (not duplicates)', 142, top_ny.loc['across sheets', 'within_tolerance'] + top_ny.loc['across sheets', 'beyond_tolerance']),
         ('… edge-overlap area (m²)', 6473, top_ny.loc['across sheets', 'area_edge_overlaps_m2']),
         ('Kisii invalid polygons', 0, inv_ks), ('Kisii within-sheet within tolerance', 18, top_ks.loc['within sheet', 'within_tolerance']),
         ('Kisii across-sheet beyond tolerance', 33, top_ks.loc['across sheets', 'beyond_tolerance']), ('Kisii slivers', 6, sl_ks), ('Kisii within-sheet beyond tolerance', 1, top_ks.loc['within sheet', 'beyond_tolerance']),
         ('Kisii within-sheet nested', 2, top_ks.loc['within sheet', 'nested_or_duplicate']), ('Kisii across-sheet within tolerance', 43, top_ks.loc['across sheets', 'within_tolerance']),
         ('Kisii across-sheet nested', 3, top_ks.loc['across sheets', 'nested_or_duplicate']), ('Kisii area beyond tolerance (m²)', 5515, top_ks.loc['across sheets', 'area_beyond_tol_m2'])])

# %% [markdown]
# ## Kitale fabric (Section 4.15)

# %%
kt = KT.to_crs(32636)
compare([('Kitale parcel faces', 1310, len(kt)), ('Area (ha)', 650.4, round(kt.area.sum() / 1e4, 1)), ('Median area (m²)', 2612, round(kt.area.median())),
         ('5% area (m²)', 388, round(kt.area.quantile(.05))), ('95% area (m²)', 16822, round(kt.area.quantile(.95))),
         ('Invalid faces', 0, int((~kt.is_valid).sum())), ('Faces under 100 m²', 10, int((kt.area < 100).sum())),
         ('Bikeke numbered', 920, int(((KT.sheet == 'Bikeke') & KT.parcel_no.notna()).sum())), ('Gatua numbered', 212, int(((KT.sheet == 'Gatua') & KT.parcel_no.notna()).sum())),
         ('Unresolved', 101, int((KT.rim_code == 'unresolved').sum())), ('CAD-only faces', 23, int(KT.rim_code.astype(str).str.startswith('no RIM').sum()))])

# %% [markdown]
# **Not re-run here (inputs not in this package):** reading parcel numbers and register entries from the RIM scans (Figures 4.0, 4.15b–c; Table 4.14f) and registering the Kisii and Kitale scans need the full-resolution scans (several GB). Their *results* — every reading, its source and confidence — are the attribute tables used above (Appendix volume A–C).
