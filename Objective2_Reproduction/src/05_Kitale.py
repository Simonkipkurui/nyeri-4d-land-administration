# %% [markdown]
# # Objective Two · Notebook 5 — Kitale: orthophoto evidence, land cover and verification routes
# **Reproduces the remaining parts of O2v13 Section 4.15:** the boundary edge-support test on the orthophoto, the Random Forest land-cover map and its class areas (Table 4.15c, Figure 4.15f), per-parcel land cover, and the verification route of every parcel (Section 4.15.1, Figure 4.15g). The fabric, parcel numbers, registers, RTK statistics and 4D history of Kitale are in Notebooks 1, 2 and 4.
#
# The orthophoto in this package is the 1.2 m working grid used for the classification (the 0.62 m source tiles are 2 × 255 MB).
#
# *Run in Colab: Runtime → Run all (about 2 minutes).*

# %%
import os, sys, subprocess, urllib.request
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'geopandas', 'shapely>=2', 'pyogrio', 'rasterio', 'scipy', 'matplotlib'], check=False)
if not os.path.exists('o2lib.py'):
    for b in ['o2-workbench-20261207', 'general-4d-platform-70cfbca4', 'main']:
        try: urllib.request.urlretrieve(f'https://raw.githubusercontent.com/Simonkipkurui/nyeri-4d-land-administration/{b}/Objective2_Reproduction/o2lib.py', 'o2lib.py'); break
        except Exception: pass
import o2lib
from o2lib import compare, UTM
o2lib.get_data(); D = o2lib.load()
import numpy as np, pandas as pd, geopandas as gpd, shapely, rasterio, matplotlib.pyplot as plt, warnings
from rasterio.features import rasterize
from scipy import ndimage
warnings.filterwarnings('ignore')
KT = D['parcels']['Kitale'].to_crs(32636).reset_index(drop=True)
ortho = rasterio.open('data/raster/kt_ortho_1p2m.tif'); rgb = ortho.read().astype(float)
lc = rasterio.open('data/raster/kt_landcover_rf.tif'); L = lc.read(1)
print('Orthophoto', ortho.width, '×', ortho.height, 'at', ortho.res[0], 'm; land-cover grid', lc.width, '×', lc.height)

# %% [markdown]
# ## Edge support of the boundaries (Section 4.15, Orthophoto)
# Sobel gradient of the image intensity above its 85th percentile marks an image edge. The share of boundary samples within 1.2 m of an edge is compared with the fabric displaced 15–30 m in random directions.

# %%
I = rgb.mean(0); valid = rgb.sum(0) > 0
gx, gy = ndimage.sobel(I, 1), ndimage.sobel(I, 0); gm = np.hypot(gx, gy)
edge = gm > np.percentile(gm[valid], 85); dist = ndimage.distance_transform_edt(~edge) * ortho.res[0]
inv = ~ortho.transform
pts = shapely.get_coordinates(shapely.segmentize(shapely.line_merge(shapely.union_all(KT.boundary.values)), 1.0))
def share(xy):
    c, r = inv * (xy[:, 0], xy[:, 1]); c, r = np.floor(c).astype(int), np.floor(r).astype(int)
    ok = (r >= 0) & (r < I.shape[0]) & (c >= 0) & (c < I.shape[1]); ok[ok] = valid[r[ok], c[ok]]
    return (dist[r[ok], c[ok]] <= 1.2).mean()
obs = share(pts); rng = np.random.default_rng(5)
ctrl = np.array([share(pts + rng.uniform(15, 30) * np.array([np.cos(a), np.sin(a)])) for a in rng.uniform(0, 2 * np.pi, 48)])
z = (obs - ctrl.mean()) / ctrl.std()
compare([('Boundary samples on an image edge %', 43.0, round(100 * obs, 1)), ('Displaced fabric %', 40.8, round(100 * ctrl.mean(), 1)), ('SD of controls (pp)', 0.6, round(100 * ctrl.std(), 1)),
         ('Excess (pp)', 2.2, round(100 * (obs - ctrl.mean()), 1)), ('z', 3.7, round(z, 1)),
         ('Median parcel share of boundary on an edge (attribute table) %', 45, round(100 * KT.ortho_edge_support.astype(float).median())),
         ('Parcels with more than half on an edge %', 41, round(100 * (KT.ortho_edge_support.astype(float) > 0.5).mean()))])

# %% [markdown]
# ## Land cover (Table 4.15c, Figure 4.15f)
# Four classes distinguishable without near-infrared at sub-metre scale: built-up and roof, tree and shrub, grass/pasture/crop, bare soil/murram/tracks. The class areas below are the map shares; the area-weighted accuracy in Table 4.15c used 300 photo-interpreted reference points, which are kept with the candidate's data.

# %%
names = ['Built-up / roof', 'Tree and shrub', 'Grass, pasture, crop', 'Bare soil, murram, tracks']
cells = np.bincount(L[L != 255].ravel(), minlength=4); ha = cells * lc.res[0] * lc.res[1] / 1e4
share_ = ha / ha.sum()
display(pd.DataFrame({'map area (ha)': ha.round(1), 'map share': (100 * share_).round(1)}, index=names))
display(compare([('Built-up map share %', 7.3, round(100 * share_[0], 1)), ('Tree map share %', 25.8, round(100 * share_[1], 1)), ('Grass/crop map share %', 44.4, round(100 * share_[2], 1)),
         ('Bare/track map share %', 22.6, round(100 * share_[3], 1)), ('Fabric area (ha)', 650.4, round(KT.area.sum() / 1e4, 1))]))
lab = rasterize(((g, i + 1) for i, g in enumerate(KT.geometry)), out_shape=L.shape, transform=lc.transform, fill=0, dtype='int32')
cnt = np.zeros((len(KT) + 1, 4))
for k in range(4): cnt[:, k] = np.bincount(lab.ravel(), weights=(L == k).ravel(), minlength=len(KT) + 1)
dom = pd.Series(np.array(['built-up', 'tree', 'grass/crop', 'bare/track'])[cnt[1:].argmax(1)])[cnt[1:].sum(1) > 0]
built = cnt[1:, 0] / np.maximum(cnt[1:].sum(1), 1)
display(compare([('Parcels dominated by grass/crop', 580, int((dom == 'grass/crop').sum())), ('… bare/track', 352, int((dom == 'bare/track').sum())), ('… tree', 301, int((dom == 'tree').sum())),
         ('… built-up', 73, int((dom == 'built-up').sum())), ('Median parcel built-up share %', 6.6, round(100 * np.median(built[cnt[1:].sum(1) > 0]), 1))]))
fig, ax = plt.subplots(1, 2, figsize=(18, 7))
ax[0].imshow(np.moveaxis(rgb / 255, 0, -1), extent=[ortho.bounds.left, ortho.bounds.right, ortho.bounds.bottom, ortho.bounds.top]); KT.boundary.plot(ax=ax[0], color='red', lw=0.3)
ax[0].set_title('Figure 4.15e · Kitale linework on the orthophoto')
cm = plt.matplotlib.colors.ListedColormap(['#b22222', '#226633', '#b4d278', '#cdaa7d'])
ax[1].imshow(np.ma.masked_equal(L, 255), cmap=cm, vmin=-0.5, vmax=3.5, extent=[lc.bounds.left, lc.bounds.right, lc.bounds.bottom, lc.bounds.top], interpolation='nearest')
KT.boundary.plot(ax=ax[1], color='k', lw=0.15); ax[1].set_title('Figure 4.15f · Random Forest land cover (single epoch)')
for a in ax: a.set_axis_off()
plt.tight_layout(); plt.show()

# %% [markdown]
# ## Verification routes (Section 4.15.1, Figure 4.15g)
# Seven flags per parcel: no RIM number, a low-confidence number, a number conflict, a CAD-only face, weak image edge support (below the lower quartile, 0.31), KML face IoU below 0.5, and an RTK point more than 5 m from its boundary. Slivers, part-parcels and road/open land are not expected to carry a number and are not flagged for it. Route **A** (accept the RIM general boundary) when there is no flag; **B** (desk review against the RIM and the orthophoto) with one flag; **C** (field verification) with two or more flags, an RTK offset above 10 m or a number conflict.

# %%
K = D['parcels']['Kitale'].copy()
es, iou, off = K.ortho_edge_support.astype(float), K.kml_face_iou.astype(float), K.rtk_max_offset_m.astype(float)
q1 = np.nanpercentile(es, 25)
rimless = K.parcel_no.isna() & ~K.rim_code.astype(str).str.match('sliver|part-parcel|road')   # slivers, part-parcels and road/open land are not expected to carry a number
flags = pd.DataFrame({'no RIM number': rimless, 'low-confidence number': K.no_conf.eq('l') & K.parcel_no.notna(),
                      'number conflict': K.dup_kind.eq('number_conflict'), 'CAD-only face': K.rim_code.astype(str).str.startswith('no RIM'),
                      'weak image edge support': es < q1, 'KML face IoU < 0.5': iou < 0.5, 'RTK point > 5 m from boundary': off > 5})
n = flags.sum(1); hard = (off > 10) | flags['number conflict']
route = np.where((n >= 2) | hard, 'C', np.where(n == 1, 'B', 'A'))
K['route_live'] = route; K['area_ha'] = K.to_crs(32636).area / 1e4
tab = K.groupby('route_live').agg(parcels=('uid', 'size'), area_ha=('area_ha', 'sum')); display(tab.round(1))
print('Lower quartile of edge support:', round(q1, 2), '(report 0.31)')
agree = (K.route_live == K.verification_route.str[0]).mean()
display(compare([('Route A parcels', 639, tab.loc['A', 'parcels']), ('Route A ha', 321.1, round(tab.loc['A', 'area_ha'], 1)), ('Route B parcels', 457, tab.loc['B', 'parcels']), ('Route B ha', 227.3, round(tab.loc['B', 'area_ha'], 1)),
         ('Route C parcels', 214, tab.loc['C', 'parcels']), ('Route C ha', 102.0, round(tab.loc['C', 'area_ha'], 1)),
         ('Gatua in route C', 102, int(((K.sheet == 'Gatua') & (K.route_live == 'C')).sum())), ('Bikeke in route C', 112, int(((K.sheet == 'Bikeke') & (K.route_live == 'C')).sum())),
         ('Parcels whose live route equals the published route %', 100, round(100 * agree, 1))]))
fig, ax = plt.subplots(figsize=(14, 7))
K.to_crs(32636).plot(column='route_live', categorical=True, legend=True, cmap=plt.matplotlib.colors.ListedColormap(['#4daf4a', '#ff9f1c', '#c2185b']), ax=ax, lw=0.1, edgecolor='grey')
ax.set_title('Figure 4.15g · Kitale verification route: A accept, B desk review, C field verification'); ax.set_axis_off(); plt.show()
