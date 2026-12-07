# %% [markdown]
# # Objective Two · Notebook 3 — Earth observation, machine learning and change (RQ 2.2, RQ 2.3)
# **Reproduces O2v13 Sections 4.4–4.7 and 4.9a, and the EO parts of 4.14 (Kisii):** the Sentinel-2 composites (Table 4.2), Random Forest accuracy against WorldCover with spatial-block cross-validation (Tables 4.3, 4.3a, 4.4), feature importance, the inter-epoch NDVI shift and IR-MAD test (Figure 4.1a), the corrected classifiers (Table 4.4a), boundary-feature detection on Sentinel-2 (Table 4.5), land-cover change and the error-only envelope (Figures 4.2–4.4, Tables 4.6–4.7), built-up change and spectral corroboration (Table 4.8), corrected change estimates (Tables 4.9a, 4.14b), the corridor screen (Table 4.9), threshold sensitivity (Tables 4.11a, 4.14e) and the EO–GNSS test (RQ 2.3).
#
# Imagery is downloaded live from Microsoft Planetary Computer for the **exact acquisition dates in Table 4.2**, on the **same 10 m grids** as the report. Random samples and forest seeds are fixed, but the report's own random draws are not recoverable, so accuracy and change figures agree to about a percentage point rather than to the decimal.
#
# *Run in Colab: Runtime → Run all (about 15–25 minutes; the tuning cell is the slowest).*

# %%
import os, sys, subprocess, urllib.request
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'geopandas', 'shapely>=2', 'pyogrio', 'rasterio', 'scikit-learn', 'scikit-image',
                'pystac-client', 'planetary-computer', 'odc-stac', 'odc-geo', 'scipy', 'matplotlib'], check=False)
if not os.path.exists('o2lib.py'):
    for b in ['o2-workbench-20261207', 'general-4d-platform-70cfbca4', 'main']:
        try: urllib.request.urlretrieve(f'https://raw.githubusercontent.com/Simonkipkurui/nyeri-4d-land-administration/{b}/Objective2_Reproduction/o2lib.py', 'o2lib.py'); break
        except Exception: pass
import o2lib
from o2lib import compare, UTM, rmse
o2lib.get_data(); D = o2lib.load()
import numpy as np, pandas as pd, geopandas as gpd, shapely, matplotlib.pyplot as plt, time, warnings, rasterio
from scipy import stats, ndimage
warnings.filterwarnings('ignore')
TOWNS_EO = ['Nyeri', 'Kisii']          # no Sentinel-2 stack was analysed for Kitale in the report
CLASSES = [10, 20, 30, 40, 50, 60]; NAMES = ['Tree cover', 'Shrubland', 'Grassland', 'Cropland', 'Built-up', 'Bare/sparse']
SEED = 20201

# %% [markdown]
# ## 4.4 · Sentinel-2 composites (Table 4.2)
# Per-band median of the clear observations (scene classification: vegetation, bare, water, unclassified, dark areas, snow kept; cloud, shadow, cirrus, saturated and no-data masked), kept where at least two observations are clear.

# %%
import pystac_client, planetary_computer, odc.stac
from odc.geo.geobox import GeoBox
from affine import Affine
cat = pystac_client.Client.open('https://planetarycomputer.microsoft.com/api/stac/v1', modifier=planetary_computer.sign_inplace)
G = {}
for t in TOWNS_EO:
    g = D['grids'][t]; G[t] = GeoBox((g['height'], g['width']), Affine(10, 0, g['x0'], 0, -10, g['y0']), f"EPSG:{g['epsg']}")

def composite(t, dates):
    gb = G[t]; bbox = tuple(gb.geographic_extent.boundingbox)
    items = [it for d in dates for it in cat.search(collections=['sentinel-2-l2a'], bbox=bbox, datetime=d).item_collection()]
    ds = odc.stac.load(items, bands=['B02', 'B03', 'B04', 'B08', 'SCL'], geobox=gb, groupby='solar_day', resampling='nearest')
    off = np.array([1000.0 if str(ds.time.values[i])[:4] >= '2022' else 0.0 for i in range(ds.sizes['time'])])[:, None, None]
    clear = ds.SCL.isin([2, 4, 5, 6, 7, 11]).values
    bands = {}
    for b in ['B02', 'B03', 'B04', 'B08']:
        v = (ds[b].values.astype('float32') - off) / 10000.0; v[~clear | (ds[b].values == 0)] = np.nan; bands[b] = v
    n = np.isfinite(bands['B02']).sum(0)
    out = {b: np.where(n >= 2, np.nanmedian(v, 0), np.nan) for b, v in bands.items()}
    return out, n, [str(x)[:10] for x in ds.time.values]

S = {}
t0 = time.time()
for t in TOWNS_EO:
    for ep in ('2020', '2025'):
        S[(t, ep)], n, dates = composite(t, D['grids'][t][f'scenes_{ep}'])
        print(f'{t} {ep}: dates {dates}, valid cells {int(np.isfinite(S[(t, ep)]["B02"]).sum()):,}')
print(f'{time.time() - t0:.0f} s')
compare([(f'{t} {ep} valid cells', v, int(np.isfinite(S[(t, ep)]['B02']).sum())) for (t, ep), v in
         {('Nyeri', '2020'): 385956, ('Nyeri', '2025'): 387401, ('Kisii', '2020'): 166560, ('Kisii', '2025'): 168119}.items()])

# %%
# Rebuild check against the archived Nyeri 2020 composite (Section 4.4: "reflectance and NDVI RMSE on common valid pixels were zero")
with rasterio.open('data/raster/ny_archived_composite_2020.tif') as r:
    arch = r.read(masked=True).astype('float32').filled(np.nan)
live = np.stack([S[('Nyeri', '2020')][b] for b in ['B02', 'B03', 'B04', 'B08']])
both = np.isfinite(arch).all(0) & np.isfinite(live).all(0)
nd = lambda a: (a[3] - a[2]) / (a[3] + a[2])
print(f'Common valid cells {both.sum():,}; reflectance RMSE {np.sqrt(np.nanmean((arch[:, both] - live[:, both]) ** 2)):.5f}; NDVI RMSE {np.sqrt(np.mean((nd(arch)[both] - nd(live)[both]) ** 2)):.5f}')

# %% [markdown]
# ## 4.5.1 · Random Forest against WorldCover 2020 proxy labels (Tables 4.3, 4.4)
# Eight predictors: B02, B03, B04, B08, NDVI, NDWI, GRND = (B03 − B04)/(B03 + B04) and brightness. Six WorldCover classes. 5-fold spatial-block cross-validation with 500 m blocks; each fold trains on up to 16,000 pixels with 80 trees and predicts every pixel of its held-out blocks. Ordinary and class-weighted forests on identical folds.

# %%
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import confusion_matrix, cohen_kappa_score, f1_score
WC = {}
for t in TOWNS_EO:
    items = cat.search(collections=['esa-worldcover'], bbox=tuple(G[t].geographic_extent.boundingbox), datetime='2020-01-01/2020-12-31').item_collection()
    WC[t] = odc.stac.load(items, bands=['map'], geobox=G[t], resampling='nearest')['map'].max('time').values
with rasterio.open('data/raster/ny_archived_worldcover_2020.tif') as r:
    print('WorldCover on the Nyeri grid identical to the archived labels:', f"{(r.read(1) == WC['Nyeri']).mean():.4%}")

def feats(s):
    b, g, r, n = s['B02'], s['B03'], s['B04'], s['B08']
    with np.errstate(all='ignore'):
        return np.stack([b, g, r, n, (n - r) / (n + r), (g - n) / (g + n), (g - r) / (g + r), (b + g + r) / 3], -1)
FEAT = ['B02', 'B03', 'B04', 'B08', 'NDVI', 'NDWI', 'GRND', 'Brightness']

def folds_for(t, k=5, seed=SEED):
    h, w = WC[t].shape; rr, cc = np.indices((h, w)); blk = (rr // 50) * 10000 + cc // 50
    ub = np.unique(blk); rng = np.random.default_rng(seed); f = dict(zip(ub, rng.permutation(len(ub)) % k))
    return np.vectorize(f.get)(blk)

def metrics(y, p):
    cm = confusion_matrix(y, p, labels=CLASSES); n = cm.sum(); P = cm / n
    oa = np.trace(P); q = 0.5 * np.abs(P.sum(0) - P.sum(1)).sum()
    return dict(OA=oa, kappa=cohen_kappa_score(y, p), macroF1=f1_score(y, p, labels=CLASSES, average='macro'), Q=q, A=(1 - oa) - q, cm=cm, n=n)

def cv(t, X, mask, weighted, trees=80, ntrain=16000, mtry='sqrt', leaf=2, ntest=None, seed=SEED, proba=False):
    """Spatial-block CV; returns out-of-fold class and probability maps over `mask`."""
    y = WC[t]; fold = folds_for(t); oof = np.zeros(y.shape, int); pmax = np.zeros(y.shape, float)
    rng = np.random.default_rng(seed)
    for k in range(5):
        tr = np.flatnonzero((mask & (fold != k)).ravel()); tr = rng.choice(tr, min(ntrain, len(tr)), replace=False)
        te = np.flatnonzero((mask & (fold == k)).ravel())
        if ntest: te = rng.choice(te, min(ntest, len(te)), replace=False)
        rf = RandomForestClassifier(n_estimators=trees, max_features=mtry, min_samples_leaf=leaf, class_weight='balanced' if weighted else None, n_jobs=-1, random_state=seed + k)
        rf.fit(X.reshape(-1, 8)[tr], y.ravel()[tr])
        pr = rf.predict_proba(X.reshape(-1, 8)[te]); oof.ravel()[te] = rf.classes_[pr.argmax(1)]; pmax.ravel()[te] = pr.max(1)
    return oof, pmax

X, DOMAIN, OOF, RES = {}, {}, {}, {}
for t in TOWNS_EO:
    X[(t, '2020')], X[(t, '2025')] = feats(S[(t, '2020')]), feats(S[(t, '2025')])
    DOMAIN[t] = np.isin(WC[t], CLASSES) & np.isfinite(X[(t, '2020')]).all(-1)
    for wtd in (False, True):
        oof, _ = cv(t, X[(t, '2020')], DOMAIN[t], wtd); OOF[(t, wtd)] = oof
        m = metrics(WC[t][DOMAIN[t]], oof[DOMAIN[t]]); RES[(t, 'Class-weighted' if wtd else 'Ordinary')] = m
t43 = pd.DataFrame({k: {c: v[c] for c in ['n', 'OA', 'kappa', 'macroF1', 'Q', 'A']} for k, v in RES.items()}).T
display(t43.style.format({'n': '{:,.0f}', 'OA': '{:.1%}', 'kappa': '{:.3f}', 'macroF1': '{:.3f}', 'Q': '{:.1%}', 'A': '{:.1%}'}))
rep = {('Nyeri', 'Ordinary'): (63.1, 0.408, 0.430), ('Nyeri', 'Class-weighted'): (57.9, 0.407, 0.457), ('Kisii', 'Ordinary'): (74.1, 0.511, 0.335), ('Kisii', 'Class-weighted'): (68.3, 0.482, 0.387)}
compare([(f'{t} {m} OA %', v[0], round(100 * RES[(t, m)]['OA'], 1)) for (t, m), v in rep.items()] + [(f'{t} {m} κ', v[1], round(RES[(t, m)]['kappa'], 3)) for (t, m), v in rep.items()] +
        [(f'{t} {m} macro-F1', v[2], round(RES[(t, m)]['macroF1'], 3)) for (t, m), v in rep.items()] +
        [('Nyeri class-weighted quantity disagreement %', 9.7, round(100 * RES[('Nyeri', 'Class-weighted')]['Q'], 1)), ('… allocation %', 32.4, round(100 * RES[('Nyeri', 'Class-weighted')]['A'], 1)),
         ('Kisii quantity %', 6.3, round(100 * RES[('Kisii', 'Class-weighted')]['Q'], 1)), ('Kisii allocation %', 25.4, round(100 * RES[('Kisii', 'Class-weighted')]['A'], 1))])

# %%
rows = {}
for t in TOWNS_EO:
    cm = RES[(t, 'Class-weighted')]['cm']
    for i, nm in enumerate(NAMES):
        rows.setdefault(nm, {})[f'{t} PA'] = cm[i, i] / cm[i].sum(); rows[nm][f'{t} UA'] = cm[i, i] / cm[:, i].sum(); rows[nm][f'{t} share'] = cm[i].sum() / cm.sum()
t44 = pd.DataFrame(rows).T; display(t44.style.format('{:.1%}'))
compare([('Nyeri built-up PA %', 73.1, round(100 * t44.loc['Built-up', 'Nyeri PA'], 1)), ('Nyeri built-up UA %', 53.0, round(100 * t44.loc['Built-up', 'Nyeri UA'], 1)),
         ('Nyeri tree share %', 51.0, round(100 * t44.loc['Tree cover', 'Nyeri share'], 1)), ('Kisii built-up PA %', 74.6, round(100 * t44.loc['Built-up', 'Kisii PA'], 1)),
         ('Kisii built-up UA %', 62.9, round(100 * t44.loc['Built-up', 'Kisii UA'], 1)), ('Kisii tree share %', 59.4, round(100 * t44.loc['Tree cover', 'Kisii share'], 1))])

# %%
# Final models (100 trees, up to 22,000 training pixels, class-weighted) and feature importance
FINAL = {}
for t in TOWNS_EO:
    rng = np.random.default_rng(SEED); tr = rng.choice(np.flatnonzero(DOMAIN[t].ravel()), 22000, replace=False)
    rf = RandomForestClassifier(n_estimators=100, min_samples_leaf=2, class_weight='balanced', n_jobs=-1, random_state=SEED).fit(X[(t, '2020')].reshape(-1, 8)[tr], WC[t].ravel()[tr])
    FINAL[t] = rf
    print(t, 'importance:', dict(sorted(zip(FEAT, rf.feature_importances_.round(3)), key=lambda kv: -kv[1])[:4]))
print('Report: Nyeri NDVI 0.150, NDWI 0.145, red 0.142; Kisii NDWI 0.149, NDVI 0.147')

# %% [markdown]
# ## Table 4.3a · Random Forest tuning (Nyeri 2020)
# One setting varied at a time, the others at 100 trees, mtry = √8 and leaf 2; 12,000 training and up to 8,000 test cells per fold.

# %%
rows = []
t = 'Nyeri'; Xn = X[(t, '2020')]; dom = DOMAIN[t]
for name, vals in [('Trees', [25, 50, 100, 200, 400]), ('Variables per split (mtry)', [1, 2, 3, 5, 8]), ('Minimum leaf size', [1, 2, 5, 10, 20])]:
    for v in vals:
        kw = dict(trees=100, mtry='sqrt', leaf=2); kw[{'Trees': 'trees', 'Variables per split (mtry)': 'mtry', 'Minimum leaf size': 'leaf'}[name]] = v
        oof, _ = cv(t, Xn, dom, True, ntrain=12000, ntest=8000, **kw); sel = (oof > 0) & dom
        m = metrics(WC[t][sel], oof[sel]); rows.append(dict(setting=name, value=v, OA=m['OA'], kappa=m['kappa']))
tune = pd.DataFrame(rows); summ = tune.groupby('setting').agg(OA_min=('OA', 'min'), OA_max=('OA', 'max'), k_min=('kappa', 'min'), k_max=('kappa', 'max'))
display(summ.style.format('{:.3f}'))
print('Report: trees 59.3–60.2%, κ 0.393–0.405; mtry 59.9–60.2%, κ 0.398–0.408; leaf 54.1–61.3%, κ 0.383–0.402. Range of κ over all settings:', round(tune.kappa.max() - tune.kappa.min(), 3), '(report 0.025)')

# %% [markdown]
# ## 4.6.1 · Archived single-model change (Figures 4.2–4.4, Tables 4.6–4.7, 4.8)
# The final 2020 model applied to both epochs inside the joint domain. The error-only envelope is E = 1 − Σⱼ πⱼ Σᵢ p(i|j)², from the class-weighted cross-validated confusion matrix.

# %%
def classify(rf, Xe, mask):
    m = np.zeros(mask.shape, int); p = np.zeros(mask.shape, float)
    pr = rf.predict_proba(Xe[mask]); m[mask] = rf.classes_[pr.argmax(1)]; p[mask] = pr.max(1); return m, p
def envelope(cmA, cmB=None):
    PA = cmA / cmA.sum(1, keepdims=True); PB = PA if cmB is None else cmB / cmB.sum(1, keepdims=True); pi = cmA.sum(1) / cmA.sum()
    return float(1 - np.sum(pi * np.sum(PA * PB, 1)))
MAPS, SUMMARY = {}, {}
for t in TOWNS_EO:
    joint = DOMAIN[t] & np.isfinite(X[(t, '2025')]).all(-1)
    m20, p20 = classify(FINAL[t], X[(t, '2020')], joint); m25, p25 = classify(FINAL[t], X[(t, '2025')], joint)
    MAPS[t] = (m20, m25, joint)
    ch = (m20 != m25)[joint].mean(); env = envelope(RES[(t, 'Class-weighted')]['cm'])
    area = lambda m: pd.Series({nm: (m[joint] == c).sum() / 100 for c, nm in zip(CLASSES, NAMES)})
    SUMMARY[t] = dict(joint_ha=joint.sum() / 100, changed_ha=(m20 != m25)[joint].sum() / 100, changed=ch, envelope=env, areas=pd.DataFrame({'2020': area(m20), '2025': area(m25)}))
    tr = pd.crosstab(pd.Categorical(m20[joint], CLASSES), pd.Categorical(m25[joint], CLASSES), dropna=False) / 100
    tr.index, tr.columns = NAMES, [n.split()[0] for n in NAMES]; print(f'\nTable {"4.6" if t == "Nyeri" else "4.7"} · {t} transitions 2020 → 2025 (ha)'); display(tr.round(2))
compare([('Nyeri joint domain (ha)', 3858.28, round(SUMMARY['Nyeri']['joint_ha'], 2)), ('Nyeri changed %', 58.32, round(100 * SUMMARY['Nyeri']['changed'], 2)), ('Nyeri envelope %', 58.7, round(100 * SUMMARY['Nyeri']['envelope'], 1)),
         ('Kisii joint domain (ha)', 1664.91, round(SUMMARY['Kisii']['joint_ha'], 2)), ('Kisii changed %', 38.26, round(100 * SUMMARY['Kisii']['changed'], 2)), ('Kisii envelope %', 43.3, round(100 * SUMMARY['Kisii']['envelope'], 1)),
         ('Nyeri shrubland 2020 (ha)', 897.85, round(SUMMARY['Nyeri']['areas'].loc['Shrubland', '2020'], 2)), ('Nyeri shrubland 2025 (ha)', 87.99, round(SUMMARY['Nyeri']['areas'].loc['Shrubland', '2025'], 2)),
         ('Nyeri built-up 2020 (ha)', 396.52, round(SUMMARY['Nyeri']['areas'].loc['Built-up', '2020'], 2)), ('Nyeri built-up 2025 (ha)', 1036.12, round(SUMMARY['Nyeri']['areas'].loc['Built-up', '2025'], 2))])

# %%
fig, ax = plt.subplots(1, 2, figsize=(14, 4.5))
x = np.arange(2); ax[0].bar(x - 0.2, [100 * SUMMARY[t]['changed'] for t in TOWNS_EO], 0.4, label='Observed modelled change')
ax[0].bar(x + 0.2, [100 * SUMMARY[t]['envelope'] for t in TOWNS_EO], 0.4, label='Expected from classification error alone'); ax[0].set_xticks(x, TOWNS_EO); ax[0].set_ylabel('% of assessed cells'); ax[0].legend(); ax[0].set_title('Figure 4.2')
SUMMARY['Nyeri']['areas'].plot.bar(ax=ax[1]); ax[1].set_ylabel('ha'); ax[1].set_title('Figure 4.3 · Nyeri modelled class area'); plt.tight_layout(); plt.show()
cmap = plt.matplotlib.colors.ListedColormap(['#1b7837', '#a6611a', '#c2e699', '#fee08b', '#d73027', '#bababa'])
fig, ax = plt.subplots(2, 2, figsize=(16, 9))
for i, t in enumerate(TOWNS_EO):
    for j, (m, y) in enumerate([(MAPS[t][0], 2020), (MAPS[t][1], 2025)]):
        k = np.ma.masked_where(~MAPS[t][2], np.searchsorted(CLASSES, m)); ax[i, j].imshow(k, cmap=cmap, vmin=-0.5, vmax=5.5, interpolation='nearest'); ax[i, j].set_title(f'Figure 4.4 · {t} {y}'); ax[i, j].set_axis_off()
fig.legend(handles=[plt.matplotlib.patches.Patch(color=cmap(i), label=n) for i, n in enumerate(NAMES)], loc='lower center', ncol=6); plt.show()

# %%
# Table 4.8 · Built-up gain and loss, and spectral corroboration (ΔNDVI ≤ −0.15 and Δbrightness ≥ +0.03)
rows = {}
for t in TOWNS_EO:
    m20, m25, joint = MAPS[t]; gain = joint & (m20 != 50) & (m25 == 50); loss = joint & (m20 == 50) & (m25 != 50)
    dnd = X[(t, '2025')][..., 4] - X[(t, '2020')][..., 4]; dbr = X[(t, '2025')][..., 7] - X[(t, '2020')][..., 7]
    corr = gain & (dnd <= -0.15) & (dbr >= 0.03)
    rows[t] = {'gain_ha': gain.sum() / 100, 'loss_ha': loss.sum() / 100, 'corroborated_ha': corr.sum() / 100, 'share': corr.sum() / max(gain.sum(), 1)}
t48 = pd.DataFrame(rows).T; display(t48.round(3))
compare([('Nyeri gain (ha)', 707.87, round(t48.loc['Nyeri', 'gain_ha'], 2)), ('Nyeri loss (ha)', 68.27, round(t48.loc['Nyeri', 'loss_ha'], 2)), ('Nyeri corroborated (ha)', 182.57, round(t48.loc['Nyeri', 'corroborated_ha'], 2)),
         ('Kisii gain (ha)', 250.51, round(t48.loc['Kisii', 'gain_ha'], 2)), ('Kisii loss (ha)', 73.31, round(t48.loc['Kisii', 'loss_ha'], 2)), ('Kisii corroborated (ha)', 94.86, round(t48.loc['Kisii', 'corroborated_ha'], 2))])

# %% [markdown]
# ## 4.5.3 · Inter-epoch consistency: NDVI by WorldCover class and the IR-MAD test (Figure 4.1a)

# %%
rows = []
for t in TOWNS_EO:
    for c, nm in zip(CLASSES, NAMES):
        sel = (WC[t] == c) & np.isfinite(X[(t, '2020')][..., 4]) & np.isfinite(X[(t, '2025')][..., 4])
        rows.append(dict(town=t, cls=nm, ndvi_2020=np.median(X[(t, '2020')][..., 4][sel]), ndvi_2025=np.median(X[(t, '2025')][..., 4][sel])))
nd = pd.DataFrame(rows); display(nd.round(3))
a20 = X[('Nyeri', '2020')][..., 4][MAPS['Nyeri'][2]]; a25 = X[('Nyeri', '2025')][..., 4][MAPS['Nyeri'][2]]
ny = nd[nd.town == 'Nyeri'].set_index('cls'); ks = nd[nd.town == 'Kisii'].set_index('cls')
compare([('Nyeri median NDVI 2020, whole domain', 0.765, round(np.median(a20), 3)), ('… 2025', 0.586, round(np.median(a25), 3)),
         ('Nyeri tree cover 2020', 0.79, round(ny.loc['Tree cover', 'ndvi_2020'], 2)), ('… 2025', 0.67, round(ny.loc['Tree cover', 'ndvi_2025'], 2)),
         ('Nyeri built-up 2020', 0.33, round(ny.loc['Built-up', 'ndvi_2020'], 2)), ('… 2025', 0.28, round(ny.loc['Built-up', 'ndvi_2025'], 2)),
         ('Kisii tree 2020', 0.713, round(ks.loc['Tree cover', 'ndvi_2020'], 3)), ('… 2025', 0.620, round(ks.loc['Tree cover', 'ndvi_2025'], 3)),
         ('Kisii grassland 2020', 0.646, round(ks.loc['Grassland', 'ndvi_2020'], 3)), ('Kisii cropland 2020', 0.598, round(ks.loc['Cropland', 'ndvi_2020'], 3))])
nd.pivot(index='cls', columns='town', values=['ndvi_2020', 'ndvi_2025']).plot.bar(figsize=(10, 4), title='Figure 4.1a · Median NDVI by WorldCover class'); plt.show()

# %%
def irmad(A, B, iters=50, tol=1e-4):
    """Iteratively reweighted MAD (Nielsen 2007; Canty & Nielsen 2008). A, B: (n, bands). Returns invariant share and band gains."""
    n, p = A.shape; w = np.ones(n); old = None
    for it in range(iters):
        ws = w / w.sum(); ma, mb = ws @ A, ws @ B; Ac, Bc = A - ma, B - mb
        S11 = (Ac * ws[:, None]).T @ Ac; S22 = (Bc * ws[:, None]).T @ Bc; S12 = (Ac * ws[:, None]).T @ Bc
        L = np.linalg.cholesky(S22); Li = np.linalg.inv(L)
        M = Li @ S12.T @ np.linalg.inv(S11) @ S12 @ Li.T; rho2, bvec = np.linalg.eigh(M); bvec = Li.T @ bvec
        avec = np.linalg.inv(S11) @ S12 @ bvec / np.sqrt(np.maximum(rho2, 1e-12))
        mad = Ac @ avec - Bc @ bvec; var = 2 * (1 - np.sqrt(np.clip(rho2, 0, 1)))
        chi = np.sum(mad ** 2 / np.maximum(var, 1e-12), 1); w = 1 - stats.chi2.cdf(chi, p)
        if old is not None and np.max(np.abs(np.sqrt(rho2) - old)) < tol: break
        old = np.sqrt(rho2)
    inv = w > 0.95
    gains = [np.polyfit(B[inv, k], A[inv, k], 1)[0] if inv.sum() > 10 else np.nan for k in range(p)]
    return it + 1, inv.mean(), np.array(gains)
m = MAPS['Nyeri'][2]
A = np.stack([S[('Nyeri', '2020')][b][m] for b in ['B02', 'B03', 'B04', 'B08']], 1); B = np.stack([S[('Nyeri', '2025')][b][m] for b in ['B02', 'B03', 'B04', 'B08']], 1)
its, share, gains = irmad(A, B)
print(f'IR-MAD: {its} iterations, invariant pixels {share:.2%}, band gains (B, G, R, NIR) {np.round(gains, 2)}')
print('Report: did not converge in 50 iterations; 0.23% invariant; gains 0.84–1.72 (red 1.72) — rejected, so the epoch-specific model was adopted.')

# %% [markdown]
# ## 4.5.3 · Corrected classifiers: label migration, 3×3 majority filter and probability ≥ 0.6 (Table 4.4a)
# The 2025 forest is trained on WorldCover labels only at spectrally stable cells — change-vector magnitude in per-epoch standardised feature space below the median.

# %%
def majority3(m, valid):
    votes = np.stack([ndimage.uniform_filter(((m == c) & valid).astype(float), 3) for c in CLASSES], -1)
    out = np.array(CLASSES)[votes.argmax(-1)]; return np.where(valid, out, 0)
CORR = {}
for t in TOWNS_EO:
    joint = MAPS[t][2]; Z = {}
    for ep in ('2020', '2025'):
        Xe = X[(t, ep)]; mu = np.nanmean(Xe[joint], 0); sd = np.nanstd(Xe[joint], 0); Z[ep] = (Xe - mu) / sd
    cvm = np.linalg.norm(Z['2025'] - Z['2020'], axis=-1); stable = joint & (cvm < np.nanmedian(cvm[joint]))
    out = {}
    for ep, mask in [('2020', DOMAIN[t]), ('2025', stable)]:
        oof, pm = cv(t, X[(t, ep)], mask, True, trees=100, ntrain=22000)
        sel = mask & (oof > 0); filt = majority3(oof, sel); conf = sel & (pm >= 0.6)
        out[ep] = {'Per-pixel': metrics(WC[t][sel], oof[sel]), '3×3 majority filter': metrics(WC[t][sel], filt[sel]), 'Filter, probability ≥ 0.6': metrics(WC[t][conf & (filt > 0)], filt[conf & (filt > 0)])}
        rng = np.random.default_rng(SEED); tr = rng.choice(np.flatnonzero(mask.ravel()), 22000, replace=False)
        rf = RandomForestClassifier(n_estimators=100, min_samples_leaf=2, class_weight='balanced', n_jobs=-1, random_state=SEED).fit(X[(t, ep)].reshape(-1, 8)[tr], WC[t].ravel()[tr])
        out[ep + '_map'] = classify(rf, X[(t, ep)], joint)
    CORR[t] = out
    rows = {(f'{ep} model', v): {'cells': r['n'], 'OA': r['OA'], 'kappa': r['kappa'], 'Q': r['Q'], 'A': r['A']} for ep in ('2020', '2025') for v, r in out[ep].items()}
    print(f'\n{t}'); display(pd.DataFrame(rows).T.style.format({'cells': '{:,.0f}', 'OA': '{:.1%}', 'kappa': '{:.2f}', 'Q': '{:.1%}', 'A': '{:.1%}'}))
c = CORR['Nyeri']
compare([('Nyeri 2020 per-pixel OA %', 60.5, round(100 * c['2020']['Per-pixel']['OA'], 1)), ('… 3×3 filter OA %', 67.4, round(100 * c['2020']['3×3 majority filter']['OA'], 1)),
         ('… filter + p ≥ 0.6 OA %', 79.1, round(100 * c['2020']['Filter, probability ≥ 0.6']['OA'], 1)), ('Nyeri 2025 per-pixel OA %', 57.9, round(100 * c['2025']['Per-pixel']['OA'], 1)),
         ('Nyeri 2025 stable cells', 192914, c['2025']['Per-pixel']['n']), ('Kisii 2020 filtered OA %', 76.8, round(100 * CORR['Kisii']['2020']['3×3 majority filter']['OA'], 1)),
         ('Kisii 2020 filtered κ', 0.565, round(CORR['Kisii']['2020']['3×3 majority filter']['kappa'], 3)), ('Kisii p ≥ 0.6 OA %', 85.3, round(100 * CORR['Kisii']['2020']['Filter, probability ≥ 0.6']['OA'], 1))])

# %% [markdown]
# ## 4.6.4 · Corrected change estimates (Tables 4.9a and 4.14b, Figures 4.6a–b)

# %%
VAR = {}
for t in TOWNS_EO:
    m20s, _, joint = MAPS[t]; (m20, p20), (m25, p25) = CORR[t]['2020_map'], CORR[t]['2025_map']
    f20, f25 = majority3(m20, joint), majority3(m25, joint); conf = joint & (p20 >= 0.6) & (p25 >= 0.6)
    cv20, cv25 = CORR[t]['2020'], CORR[t]['2025']
    variants = [('Single model (re-run)', MAPS[t][0], MAPS[t][1], joint, envelope(RES[(t, 'Class-weighted')]['cm'])),
                ('Label migration', m20, m25, joint, envelope(cv20['Per-pixel']['cm'], cv25['Per-pixel']['cm'])),
                ('Label migration + 3×3 filter', f20, f25, joint, envelope(cv20['3×3 majority filter']['cm'], cv25['3×3 majority filter']['cm'])),
                ('+ probability ≥ 0.6 both epochs', f20, f25, conf, envelope(cv20['Filter, probability ≥ 0.6']['cm'], cv25['Filter, probability ≥ 0.6']['cm']))]
    rows = []
    for name, a, b, msk, env in variants:
        rows.append({'variant': name, 'assessed_ha': msk.sum() / 100, 'observed': (a != b)[msk].mean(), 'envelope': env,
                     'built_gain_ha': (msk & (a != 50) & (b == 50)).sum() / 100, 'built_loss_ha': (msk & (a == 50) & (b != 50)).sum() / 100})
    VAR[t] = pd.DataFrame(rows).set_index('variant'); print(f'\n{t}'); display(VAR[t].style.format({'assessed_ha': '{:,.0f}', 'observed': '{:.1%}', 'envelope': '{:.1%}', 'built_gain_ha': '{:.1f}', 'built_loss_ha': '{:.1f}'}))
    VAR[t + '_maps'] = (f20, f25, conf, joint)
rep_ny = [('Single model (re-run)', 51.1, 51.8), ('Label migration', 45.5, 53.0), ('Label migration + 3×3 filter', 35.2, 42.5), ('+ probability ≥ 0.6 both epochs', 12.4, 27.5)]
rep_ks = [('Label migration', 27.6, 31.8), ('Label migration + 3×3 filter', 17.4, 22.3), ('+ probability ≥ 0.6 both epochs', 6.6, 12.7)]
display(compare([(f'Nyeri {v} observed %', o, round(100 * VAR['Nyeri'].loc[v, 'observed'], 1)) for v, o, e in rep_ny] + [(f'Nyeri {v} envelope %', e, round(100 * VAR['Nyeri'].loc[v, 'envelope'], 1)) for v, o, e in rep_ny] +
        [(f'Kisii {v} observed %', o, round(100 * VAR['Kisii'].loc[v, 'observed'], 1)) for v, o, e in rep_ks] + [(f'Kisii {v} envelope %', e, round(100 * VAR['Kisii'].loc[v, 'envelope'], 1)) for v, o, e in rep_ks]))
for t in TOWNS_EO:
    m = 100 * (VAR[t].observed - VAR[t].envelope)
    print(f'{t}: observed minus error-only envelope (points):', ', '.join(f'{k} {x:+.1f}' for k, x in m.items()))
print('Verdict (RQ 2.2): every corrected variant lies inside the error-only envelope:', all((VAR[t].observed <= VAR[t].envelope).iloc[1:].all() for t in TOWNS_EO),
      '— the uncorrected single model sits at its envelope (report: Nyeri 51.1 % vs 51.8 %), so none of the apparent change can be told apart from classification error.')

# %%
fig, ax = plt.subplots(1, 2, figsize=(15, 4.5))
f20, f25, conf, joint = VAR['Nyeri_maps']
pd.DataFrame({'archived 2020': SUMMARY['Nyeri']['areas']['2020'], 'archived 2025': SUMMARY['Nyeri']['areas']['2025'],
              'corrected 2020': [(f20[joint] == c).sum() / 100 for c in CLASSES], 'corrected 2025': [(f25[joint] == c).sum() / 100 for c in CLASSES]}, index=NAMES).plot.bar(ax=ax[0])
ax[0].set_ylabel('ha'); ax[0].set_title('Figure 4.6a · Nyeri class areas')
v = VAR['Nyeri']; x = np.arange(len(v)); ax[1].bar(x - 0.2, 100 * v.observed, 0.4, label='Observed'); ax[1].bar(x + 0.2, 100 * v.envelope, 0.4, label='Error alone')
ax[1].set_xticks(x, ['Single model', 'Label migration', '+ filter', '+ p ≥ 0.6'], rotation=0); ax[1].legend(); ax[1].set_title('Figure 4.6b · Nyeri change vs envelope'); plt.tight_layout(); plt.show()
print('Report: corrected built-up 433 → 453 ha; tree cover 2,202 → 2,267 ha; shrubland 780 → 514 ha.')

# %% [markdown]
# ## 4.6.3 · Corridor screen (Table 4.9) and threshold sensitivity (Tables 4.11a, 4.14e)
# Each parcel is assessed in a 10 m internal corridor along its RIM boundary. Archived screen: candidate when ≥ 25% of jointly observed, class-supported corridor cells changed, with ≥ 3 cells and ≥ 80% coverage. Corrected screen: confident cells (filtered maps, probability ≥ 0.6 in both epochs), ≥ 3 cells and ≥ 50% coverage.

# %%
from rasterio.features import rasterize
def corridor_screen(t, changed, valid, min_cov):
    P = D['parcels'][t].to_crs(UTM[t]).reset_index(drop=True); gb = G[t]
    corr = [g.difference(g.buffer(-10)) for g in P.geometry]
    lab = rasterize(((c, i + 1) for i, c in enumerate(corr) if not c.is_empty), out_shape=gb.shape, transform=gb.affine, fill=0, dtype='int32')
    tot = np.bincount(lab.ravel(), minlength=len(P) + 1)[1:]
    val = np.bincount(lab.ravel(), weights=valid.ravel().astype(float), minlength=len(P) + 1)[1:]
    chg = np.bincount(lab.ravel(), weights=(changed & valid).ravel().astype(float), minlength=len(P) + 1)[1:]
    frac = np.where(val > 0, chg / np.maximum(val, 1), np.nan); cov = val / np.maximum(tot, 1)
    status = np.where((val >= 3) & (cov >= min_cov), np.where(frac >= 0.25, 'candidate', 'below'), 'insufficient')
    return pd.DataFrame({'uid': P.uid, 'n': val, 'k': chg, 'frac': frac, 'coverage': cov, 'status': status})
SCREEN = {}
for t in TOWNS_EO:
    m20, m25, joint = MAPS[t]; SCREEN[(t, 'archived')] = corridor_screen(t, m20 != m25, joint, 0.8)
    f20, f25, conf, joint = VAR[t + '_maps']; SCREEN[(t, 'corrected')] = corridor_screen(t, f20 != f25, conf, 0.5)
t49 = pd.DataFrame({f'{t} · {k}': SCREEN[(t, k)].status.value_counts() for t in TOWNS_EO for k in ('archived', 'corrected')}).T.fillna(0).astype(int); display(t49)
compare([('Nyeri archived candidates', 2112, t49.loc['Nyeri · archived', 'candidate']), ('… below', 501, t49.loc['Nyeri · archived', 'below']), ('… insufficient', 475, t49.loc['Nyeri · archived', 'insufficient']),
         ('Kisii archived candidates', 795, t49.loc['Kisii · archived', 'candidate']), ('… below', 394, t49.loc['Kisii · archived', 'below']), ('… insufficient', 271, t49.loc['Kisii · archived', 'insufficient']),
         ('Nyeri corrected candidates', 30, t49.loc['Nyeri · corrected', 'candidate']), ('… below', 368, t49.loc['Nyeri · corrected', 'below']), ('… insufficient', 2690, t49.loc['Nyeri · corrected', 'insufficient']),
         ('Kisii corrected candidates', 52, t49.loc['Kisii · corrected', 'candidate']), ('… below', 393, t49.loc['Kisii · corrected', 'below']), ('… insufficient', 1015, t49.loc['Kisii · corrected', 'insufficient'])])

# %%
from scipy.stats import binom
def sensitivity(t, taus):
    f20, f25, conf, joint = VAR[t + '_maps']; ch = (f20 != f25) & conf
    pi0 = ch[conf].mean()
    a, b = ch[:, :-1][conf[:, :-1] & conf[:, 1:]].astype(float), ch[:, 1:][conf[:, :-1] & conf[:, 1:]].astype(float); r = np.corrcoef(a, b)[0, 1]
    s = SCREEN[(t, 'corrected')]; s = s[s.status != 'insufficient']; n, k = s.n.values, s.k.values; ne = np.maximum(1, np.round(n * (1 - r) / (1 + r)))
    rows = []
    for tau in taus:
        rows.append({'τ': tau, 'candidates': int((k / n >= tau).sum()), 'expected false, independent': binom.sf(np.ceil(tau * n) - 1, n, pi0).sum(),
                     'expected false, autocorrelated': binom.sf(np.ceil(tau * ne) - 1, ne, pi0).sum()})
    def bh(p, q=0.10):
        p = np.sort(p); m = len(p); ok = p <= q * np.arange(1, m + 1) / m; return int(np.max(np.flatnonzero(ok)) + 1) if ok.any() else 0
    p_ind = binom.sf(k - 1, n, pi0); p_ac = binom.sf(np.round(k / n * ne) - 1, ne, pi0)
    return pi0, r, len(s), pd.DataFrame(rows).set_index('τ'), bh(p_ind), bh(p_ac)
for t, taus, rep in [('Nyeri', [0.10, 0.20, 0.25, 0.30, 0.40, 0.60], (0.124, 0.71, 398, 30, 100.2, 59.6, 2, 0)), ('Kisii', [0.10, 0.25, 0.40, 0.60], (0.066, 0.57, 445, 52, 60.0, 38.3, 18, 0))]:
    pi0, r, ns, tab, b1, b2 = sensitivity(t, taus); print(f'\n{t}'); display(tab.round(1))
    display(compare([(f'{t} π₀', rep[0], round(pi0, 3)), (f'{t} lag-1 correlation', rep[1], round(r, 2)), (f'{t} screenable parcels', rep[2], ns), (f'{t} candidates at τ = 0.25', rep[3], tab.loc[0.25, 'candidates']),
                     (f'{t} expected false at 0.25, independent', rep[4], round(tab.loc[0.25, 'expected false, independent'], 1)), (f'{t} … autocorrelated', rep[5], round(tab.loc[0.25, 'expected false, autocorrelated'], 1)),
                     (f'{t} significant at FDR 10%, independent', rep[6], b1), (f'{t} … autocorrelated', rep[7], b2)]))

# %% [markdown]
# **Reading the screen and sensitivity numbers.** The corrected screen keeps only cells that pass probability ≥ 0.6 in *both* epochs, so the number of screenable parcels and candidates moves with the classifier's random draws (the report's draws are not recoverable; Tables 4.3–4.4a agree to 1–4 points). The counts therefore differ from O2v13, most for Kisii where the confident share is smallest. What the report concludes is the comparison inside each run, and that reproduces: at τ = 0.25 the number of candidates is no larger than the number expected from classification error alone, and **no parcel remains significant at FDR 10 % once spatial autocorrelation is allowed for** (last row, both towns). The corridor screen is a field-checking filter, not evidence of boundary change.

# %% [markdown]
# ## RQ 2.3 · EO change against GNSS discrepancy (Section 4.8.3, Figure 4.11)
# At each parcel with at least one Tier C RTK observation: the parcel's median RTK–RIM line distance against its corridor changed fraction (Spearman's ρ; Pearson's r on log(1 + distance)); flagged against unflagged parcels (Mann–Whitney).

# %%
def rtk_by_parcel(t, in_domain=False):
    P = D['parcels'][t].to_crs(UTM[t]).reset_index(drop=True); o = D['rtk_db'][D['rtk_db'].town == t].to_crs(UTM[t])
    if in_domain: o = o[o.domain_report == 'in_domain']
    lines = P.boundary.values; (oi, pi), d = shapely.STRtree(lines).query_nearest(o.geometry.values, return_distance=True, all_matches=False)
    return pd.DataFrame({'uid': P.uid.values[pi], 'd': d}).groupby('uid').d.median()
out = []
for t in TOWNS_EO:
    for k, dom in [('archived', False), ('corrected', True)]:
        s = SCREEN[(t, k)]; s = s[s.status != 'insufficient'].set_index('uid').join(rtk_by_parcel(t, dom), how='inner')
        rho, p = stats.spearmanr(s.frac, s.d); r, pr = stats.pearsonr(s.frac, np.log1p(s.d))
        fl, un = s.d[s.status == 'candidate'], s.d[s.status == 'below']
        out.append({'case': f'{t} · {k}', 'parcels': len(s), 'rho': rho, 'p': p, 'pearson_log': r, 'p_pearson': pr,
                    'median flagged': fl.median(), 'median unflagged': un.median(), 'MW p': stats.mannwhitneyu(fl, un).pvalue if len(fl) and len(un) else np.nan})
rq23 = pd.DataFrame(out).set_index('case'); display(rq23.round(3))
compare([('Nyeri archived parcels', 289, rq23.loc['Nyeri · archived', 'parcels']), ('Nyeri ρ', -0.09, round(rq23.loc['Nyeri · archived', 'rho'], 2)), ('Nyeri p', 0.12, round(rq23.loc['Nyeri · archived', 'p'], 2)),
         ('Kisii archived parcels', 181, rq23.loc['Kisii · archived', 'parcels']), ('Kisii ρ', 0.07, round(rq23.loc['Kisii · archived', 'rho'], 2)), ('Kisii p', 0.37, round(rq23.loc['Kisii · archived', 'p'], 2)),
         ('Nyeri corrected parcels', 40, rq23.loc['Nyeri · corrected', 'parcels']), ('Nyeri corrected ρ', 0.09, round(rq23.loc['Nyeri · corrected', 'rho'], 2)),
         ('Kisii corrected parcels', 83, rq23.loc['Kisii · corrected', 'parcels']), ('Kisii corrected ρ', -0.12, round(rq23.loc['Kisii · corrected', 'rho'], 2))])
print('Verdict (RQ 2.3): no significant association in any case:', bool((rq23.p >= 0.05).all()))
s = SCREEN[('Nyeri', 'archived')]; s = s[s.status != 'insufficient'].set_index('uid').join(rtk_by_parcel('Nyeri'), how='inner')
plt.figure(figsize=(7, 4.5)); plt.scatter(s.frac, s.d, s=10, alpha=0.6); plt.yscale('log'); plt.axvline(0.25, ls='--', c='grey')
plt.xlabel('Corridor changed fraction'); plt.ylabel('Median RTK–RIM line distance (m)'); plt.title('Figure 4.11 · Nyeri'); plt.show()

# %% [markdown]
# ## 4.5.2 · Boundary-feature detection on Sentinel-2 (Table 4.5)
# Canny edges on the 2025 composite (10 m). Share of RIM line length within 10 m and 20 m of an edge, against 48 randomly shifted copies of the lines (a null model: in edge-dense imagery any line lies near some edge).

# %%
from skimage.feature import canny
def edge_test(t, dists=(10, 20), shifts=48, seed=3):
    s = S[(t, '2025')]; img = np.nan_to_num((s['B02'] + s['B03'] + s['B04']) / 3)
    edges = canny(img, sigma=1.0); dt = ndimage.distance_transform_edt(~edges) * 10.0
    gb = G[t]; inv = ~gb.affine
    P = D['parcels'][t].to_crs(UTM[t]); L = shapely.line_merge(shapely.union_all(P.boundary.values))
    pts = shapely.get_coordinates(shapely.segmentize(L, 2.0))
    def share(xy):
        c, r = inv * (xy[:, 0], xy[:, 1]); c, r = np.floor(c).astype(int), np.floor(r).astype(int)
        ok = (r >= 0) & (r < dt.shape[0]) & (c >= 0) & (c < dt.shape[1]); v = dt[r[ok], c[ok]]
        return [(v <= d).mean() for d in dists]
    obs = share(pts); rng = np.random.default_rng(seed); sh = []
    for _ in range(shifts):
        a = rng.uniform(0, 2 * np.pi); m = rng.uniform(50, 150); sh.append(share(pts + [m * np.cos(a), m * np.sin(a)]))
    sh = np.array(sh)
    return pd.DataFrame({'distance (m)': dists, 'mapped': obs, 'shifted mean': sh.mean(0), 'shifted p95': np.percentile(sh, 95, 0), 'excess (pp)': 100 * (np.array(obs) - sh.mean(0))})
for t in TOWNS_EO:
    print(t); display(edge_test(t).round(4))
print('Report (Table 4.5): Kisii 10 m — mapped 44.45%, shifted 39.92%, +4.52 pp; 20 m — 71.63% vs 67.44%, +4.19 pp. (Nyeri was tested on a 1 m RGB product: −0.51 pp.)')

# %% [markdown]
# **Not re-run here (inputs not in this package):** everything that uses the WorldView 2020 mosaics (Tables 4.5a, 4.9b, 4.14c, 4.14d; Figures 4.1b, 4.6c) — the mosaics are licensed imagery several GB in size, and the reference labels drawn on them are kept with the candidate's data. The Nyeri 1 m RGB edge test (first row of Table 4.5) used a product derived from the same imagery.
