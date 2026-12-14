"""Shared helpers for the Objective Two reproduction notebooks (O2v13)."""
import os, sys, json, subprocess, urllib.request
import numpy as np, pandas as pd

REPO = 'https://raw.githubusercontent.com/Simonkipkurui/nyeri-4d-land-administration'
BRANCHES = ['o2-workbench-20261207', 'general-4d-platform-70cfbca4', 'main']
FOLDER = 'Objective2_Reproduction'
FILES = ['data/o2.gpkg', 'data/lineage_events.csv', 'data/admin_sources.csv', 'data/registers.csv', 'data/grids.json',
         'data/gcp/block1_inset.aux.xml', 'data/gcp/block11_sheet2.aux.xml', 'data/gcp/block12_sheet1.aux.xml',
         'data/gcp/old_nyeri_120_4_19_12.aux.xml', 'data/gcp/old_nyeri_120_4_20_9.aux.xml',
         'data/raster/kt_ortho_1p2m.tif', 'data/raster/kt_landcover_rf.tif', 'data/raster/ny_archived_composite_2020.tif',
         'data/raster/ny_archived_worldcover_2020.tif', 'data/raster/ny_archived_rf_lulc_2020.tif']
UTM = {'Nyeri': 32737, 'Kisii': 32736, 'Kitale': 32636}
TOWNS = ['Nyeri', 'Kisii', 'Kitale']


def get_data():
    """Use the data next to the notebook; otherwise download it from the project's GitHub repository."""
    missing = [f for f in FILES if not os.path.exists(f)]
    for b in BRANCHES:
        if not missing: break
        try:
            for f in list(missing):
                os.makedirs(os.path.dirname(f), exist_ok=True)
                urllib.request.urlretrieve(f'{REPO}/{b}/{FOLDER}/{f}', f)
                missing.remove(f)
        except Exception:
            continue
    if missing: raise RuntimeError(f'Could not find {missing}')
    print('Data ready:', sum(os.path.getsize(f) for f in FILES) // 1024 // 1024, 'MB')


def load():
    import geopandas as gpd
    G = 'data/o2.gpkg'
    P = {t: gpd.read_file(G, layer=f'parcels_{t.lower()}') for t in TOWNS}
    return dict(parcels=P, versions=gpd.read_file(G, layer='parcel_versions'), rtk_db=gpd.read_file(G, layer='rtk_db'),
                rtk_raw=gpd.read_file(G, layer='rtk_raw'), events=pd.read_csv('data/lineage_events.csv'),
                sources=pd.read_csv('data/admin_sources.csv'), registers=pd.read_csv('data/registers.csv'),
                grids=json.load(open('data/grids.json')))


# ---------- statistics used throughout Section 4.8 ----------
def nmad(x):
    x = np.asarray(x, float); return 1.4826 * np.median(np.abs(x - np.median(x)))


def rmse(x):
    x = np.asarray(x, float); return float(np.sqrt(np.mean(x ** 2)))


def block_ids(x, y, size=250.0):
    return (np.floor(np.asarray(x) / size).astype(np.int64) * 100000 + np.floor(np.asarray(y) / size).astype(np.int64))


def block_bootstrap(values, blocks, stat=rmse, reps=1999, seed=42):
    """Spatial block bootstrap: resample whole 250 m blocks with replacement (Lahiri, 2003)."""
    values, blocks = np.asarray(values, float), np.asarray(blocks)
    ub = np.unique(blocks); idx = {b: np.flatnonzero(blocks == b) for b in ub}
    rng = np.random.default_rng(seed); out = np.empty(reps)
    for i in range(reps):
        pick = rng.choice(ub, len(ub), replace=True)
        out[i] = stat(values[np.concatenate([idx[b] for b in pick])])
    return np.percentile(out, [2.5, 97.5]), len(ub)


def morans_i(values, x, y, dist=150.0, perms=999, seed=1):
    """Moran's I with binary row-standardised weights within `dist` metres; permutation p-value."""
    v = np.asarray(values, float); n = len(v)
    d = np.hypot(np.subtract.outer(x, x), np.subtract.outer(y, y))
    W = ((d > 0) & (d <= dist)).astype(float); rs = W.sum(1); keep = rs > 0
    W[keep] /= rs[keep, None]
    def I(z):
        z = z - z.mean(); return (n / W.sum()) * (z @ W @ z) / (z @ z)
    obs = I(v); rng = np.random.default_rng(seed)
    sims = np.array([I(rng.permutation(v)) for _ in range(perms)])
    p = (np.sum(np.abs(sims) >= abs(obs)) + 1) / (perms + 1)
    return obs, p


def block_sign_test(values, blocks):
    """Sign test on block sums: each 250 m block is one unit (spatial dependence sensitivity check)."""
    from scipy.stats import binomtest
    s = pd.Series(np.asarray(values, float)).groupby(np.asarray(blocks)).sum()
    s = s[s != 0]; k = int((s > 0).sum())
    return binomtest(k, len(s), 0.5).pvalue


def test_loop(v, x, y, blocks):
    """The flowchart's decision loop: Shapiro–Wilk, |skew| < 1, Moran's I -> paired t or Wilcoxon."""
    from scipy import stats
    sh = stats.shapiro(v).pvalue; sk = stats.skew(v); mi, mp = morans_i(v, x, y)
    ok = sh > 0.05 and abs(sk) < 1 and mp > 0.05
    if ok:
        p = stats.ttest_1samp(v, 0).pvalue; test = 'Paired t'; eff = np.mean(v) / np.std(v, ddof=1)
    else:
        p = stats.wilcoxon(v).pvalue; test = 'Wilcoxon'
        r = stats.rankdata(np.abs(v)); eff = (r[v > 0].sum() - r[v < 0].sum()) / r.sum()   # matched rank-biserial
    return dict(Shapiro='Pass' if sh > 0.05 else 'Fail', shapiro_p=sh, Skew='Pass' if abs(sk) < 1 else 'Fail', skew=sk,
                Moran='Pass' if mp > 0.05 else 'Fail', moran_I=mi, test=test, bias=np.mean(v), p=p,
                block_sign_p=block_sign_test(v, blocks), effect=eff)


def compare(rows):
    """rows: list of (item, report value, this run). Shows whether each number reproduces."""
    df = pd.DataFrame(rows, columns=['O2v13 item', 'Report', 'This run'])
    import re
    def nums(v): return [float(x) for x in re.findall(r'[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?', str(v).replace('−', '-').replace(',', ''))]
    def same(a, b):
        A, B = nums(a), nums(b)
        if not A or len(A) != len(B):
            return '✓ same' if str(a) == str(b) else '–'
        worst = 'same'
        for x, y in zip(A, B):
            if abs(x - y) <= max(0.011 * abs(x), 0.006): continue
            worst = 'close' if abs(x - y) <= 0.1 * abs(x) + 0.05 and worst != 'differs' else 'differs'
        return {'same': '✓ same', 'close': '≈ close', 'differs': '✗ differs'}[worst]
    df['Check'] = [same(a, b) for _, a, b in rows]
    return df
