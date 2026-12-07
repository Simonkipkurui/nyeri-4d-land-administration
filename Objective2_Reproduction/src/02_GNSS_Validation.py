# %% [markdown]
# # Objective Two · Notebook 2 — Validation accuracies against RTK GNSS (RQ 2.1)
# **Reproduces O2v13 Section 4.8 and the GNSS parts of 4.14 (Kisii) and 4.15 (Kitale):** evidence tiers B and C (Table 4.12), search-radius sensitivity (Table 4.13), error vectors (Figures 4.9–4.10), the assumption-checking loop and tests (Table 4.14), effect sizes, Bland–Altman agreement and Pearson's r (Table 4.15), the RTK audit and comparison domain (Tables 4.15a–b), boundary regime (Table 4.15c, Figure 4.11a), Kisii (Table 4.14a) and Kitale (Table 4.15b).
#
# **Conventions (as in the report).** ΔE = E(RTK) − E(map), ΔN = N(RTK) − N(map). Tier B pairs coded points with RIM vertices (one-to-one optimal assignment within a search radius; 6 m primary) or, for line-coded points, with the closest point on a RIM segment. Tier C measures every point to the nearest RIM line or vertex with no code interpretation. Confidence intervals are 250 m spatial-block bootstraps with 1,999 replicates.
#
# *Run in Colab: Runtime → Run all (about 3 minutes).*

# %%
import os, sys, subprocess, urllib.request
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'geopandas', 'shapely>=2', 'pyogrio', 'scipy', 'matplotlib'], check=False)
if not os.path.exists('o2lib.py'):
    for b in ['o2-workbench-20261207', 'general-4d-platform-70cfbca4', 'main']:
        try: urllib.request.urlretrieve(f'https://raw.githubusercontent.com/Simonkipkurui/nyeri-4d-land-administration/{b}/Objective2_Reproduction/o2lib.py', 'o2lib.py'); break
        except Exception: pass
import o2lib
from o2lib import compare, UTM, rmse, nmad, block_ids, block_bootstrap, test_loop
o2lib.get_data(); D = o2lib.load()
import numpy as np, pandas as pd, geopandas as gpd, shapely, matplotlib.pyplot as plt, warnings
from scipy import stats
from scipy.optimize import linear_sum_assignment
from scipy.spatial import cKDTree
warnings.filterwarnings('ignore')

def town_data(t):
    P = D['parcels'][t].to_crs(UTM[t]).reset_index(drop=True)
    db = D['rtk_db'][D['rtk_db'].town == t].to_crs(UTM[t])
    if t in ('Nyeri', 'Kisii'):
        raw = D['rtk_raw'][D['rtk_raw'].town == t]
        raw = gpd.GeoDataFrame(raw.drop(columns='geometry'), geometry=gpd.points_from_xy(raw.easting, raw.northing), crs=UTM[t])
        o = gpd.sjoin_nearest(raw, db[['obs_id', 'domain_report', 'distance_linework_m', 'geometry']], max_distance=0.01).drop(columns='index_right')
        o['x'], o['y'] = o.easting, o.northing
    else:
        o = db.copy(); o['x'], o['y'] = o.geometry.x, o.geometry.y; o['code'] = 'cn'
    o = o.reset_index(drop=True)
    lines = P.boundary.values
    xy = np.vstack([shapely.get_coordinates(g) for g in P.geometry]); V = np.unique(np.round(xy, 2), axis=0)    # distinct RIM vertices
    return P, o, lines, V

def tier_c(o, lines, V):
    pts = shapely.points(o[['x', 'y']].values)
    (oi, pi), d = shapely.STRtree(lines).query_nearest(pts, return_distance=True, all_matches=False)
    xy = shapely.get_coordinates(shapely.shortest_line(lines[pi], pts[oi])).reshape(-1, 2, 2)
    out = pd.DataFrame({'d_line': d, 'dE_line': xy[:, 1, 0] - xy[:, 0, 0], 'dN_line': xy[:, 1, 1] - xy[:, 0, 1], 'parcel': pi}, index=oi).sort_index()
    dv, vi = cKDTree(V).query(o[['x', 'y']].values)
    out['d_vertex'] = dv; out['dE_vertex'] = o.x.values - V[vi, 0]; out['dN_vertex'] = o.y.values - V[vi, 1]
    return out

def tier_b_vertex(o, V, radius):
    """Optimal one-to-one assignment of coded corner points to RIM vertices within the radius."""
    P = o[['x', 'y']].values; tree = cKDTree(V)
    cand = sorted(set(j for js in tree.query_ball_point(P, radius) for j in js))
    if not cand: return pd.DataFrame(columns=['i', 'd', 'dE', 'dN'])
    C = np.hypot(*(P[:, None, :] - V[cand][None, :, :]).transpose(2, 0, 1)); C = np.where(C <= radius, C, 1e6)
    r, c = linear_sum_assignment(C); ok = C[r, c] <= radius
    r, c = r[ok], np.array(cand)[c[ok]]
    return pd.DataFrame({'i': r, 'd': np.hypot(P[r, 0] - V[c, 0], P[r, 1] - V[c, 1]), 'dE': P[r, 0] - V[c, 0], 'dN': P[r, 1] - V[c, 1]})

def summary(d, dE, dN, x, y):
    ci, nb = block_bootstrap(d, block_ids(x, y))
    return {'n': len(d), 'RMSE': rmse(d), 'Median': np.median(d), '68.3% q': np.quantile(d, .683), 'P95': np.quantile(d, .95), 'Max': np.max(d),
            'NMAD E': nmad(dE), 'NMAD N': nmad(dN), 'CI RMSE': f'{ci[0]:.2f}–{ci[1]:.2f}', 'blocks': nb}

T = {t: town_data(t) for t in o2lib.TOWNS}
C = {t: tier_c(T[t][1], T[t][2], T[t][3]) for t in o2lib.TOWNS}
print({t: (len(T[t][1]), len(T[t][3])) for t in T}, '(RTK points, distinct RIM vertices)')

# %% [markdown]
# ## Table 4.12 · Horizontal RTK–RIM separations by tier

# %%
rows = {}
BV, BL = {}, {}
for t in ['Nyeri', 'Kisii']:
    P, o, lines, V = T[t]; c = C[t]
    corner = o.code.str.strip().isin(['CN', 'cn'])
    bv = tier_b_vertex(o[corner].reset_index(drop=True), V, 6.0); bv['i'] = o.index[corner][bv.i.astype(int)]; BV[t] = bv
    rows[f'{t} · B vertex'] = summary(bv.d.values, bv.dE.values, bv.dN.values, o.x[bv.i].values, o.y[bv.i].values)
    if t == 'Nyeri':
        lc = o.code.str.strip().str.split().str[0].isin(['fc', 'wc', 'fl'])
        s = c[lc.values & (c.d_line.values <= 6.0)]; BL[t] = s
        rows[f'{t} · B line'] = summary(s.d_line.values, s.dE_line.values, s.dN_line.values, o.x[s.index].values, o.y[s.index].values)
    rows[f'{t} · C line'] = summary(c.d_line.values, c.dE_line.values, c.dN_line.values, o.x.values, o.y.values)
    rows[f'{t} · C vertex'] = summary(c.d_vertex.values, c.dE_vertex.values, c.dN_vertex.values, o.x.values, o.y.values)
t412 = pd.DataFrame(rows).T; display(t412.round(2))
R412 = {'Nyeri · B vertex': (86, 4.28, 4.12, 4.79, 5.86, 5.99, 2.24, 1.70), 'Nyeri · B line': (324, 3.24, 2.75, 3.83, 5.53, 5.95, 1.50, 2.35),
        'Nyeri · C line': (598, 18.85, 3.50, 5.16, 15.46, 196.12, 2.49, 2.73), 'Nyeri · C vertex': (598, 21.12, 5.57, 6.95, 17.46, 201.86, 4.03, 2.91),
        'Kisii · B vertex': (232, 3.40, 2.92, 3.77, 5.51, 5.98, 2.63, 2.40), 'Kisii · C line': (333, 7.18, 2.53, 3.86, 14.86, 46.89, 2.02, 2.06),
        'Kisii · C vertex': (333, 9.61, 3.89, 5.47, 19.27, 70.21, 3.38, 3.46)}
cols = ['n', 'RMSE', 'Median', '68.3% q', 'P95', 'Max', 'NMAD E', 'NMAD N']
compare([(f'{k} {c}', v[i], round(float(t412.loc[k, c]), 2)) for k, v in R412.items() for i, c in enumerate(cols) if k in t412.index])

# %%
for t in ['Nyeri', 'Kisii']:
    d = C[t].d_line.values; q1, q3 = np.percentile(d, [25, 75]); keep = d <= q3 + 1.5 * (q3 - q1)
    print(f'{t}: points > 20 m from a RIM line: {(d > 20).sum()} ({(d > 20).mean():.1%}); excluding upper Tukey outliers: RMSE {rmse(d[keep]):.2f} m (n = {keep.sum()})')
print('Report: Nyeri 20 (3.3%), 4.64 m (n = 556); Kisii 10 (3.0%), 3.66 m (n = 307). NSSDA comparator 1.7308 × RMSE: Nyeri B vertex', round(1.7308 * t412.loc['Nyeri · B vertex', 'RMSE'], 2), '(report 7.40); Kisii', round(1.7308 * t412.loc['Kisii · B vertex', 'RMSE'], 2), '(5.89)')

# %%
fig, ax = plt.subplots(figsize=(9, 5))
for t, col in [('Nyeri', '#1f77b4'), ('Kisii', '#ff7f0e')]:
    x = np.sort(C[t].d_line.values); ax.plot(x, np.arange(1, len(x) + 1) / len(x), color=col, label=t)
    ax.plot(np.median(x), 0.5, 'o', color=col)
ax.set_xscale('log'); ax.axvline(3, ls='--', c='grey'); ax.axvline(6, ls='--', c='grey'); ax.set_xlim(0.05, 300)
ax.set_xlabel('RTK to nearest RIM line (m)'); ax.set_ylabel('Cumulative share'); ax.legend(); ax.set_title('Figure 4.8 · Tier C, all points'); plt.show()

# %% [markdown]
# ## Table 4.13 · Search-radius sensitivity of Tier B vertex matching

# %%
rows = []
for t in ['Nyeri', 'Kisii']:
    P, o, lines, V = T[t]; corner = o.code.str.strip().isin(['CN', 'cn'])
    for r in (3, 6, 12):
        b = tier_b_vertex(o[corner].reset_index(drop=True), V, r)
        rows.append(dict(case=t, radius=r, matched=len(b), of=int(corner.sum()), RMSE=rmse(b.d), median=np.median(b.d)))
t413 = pd.DataFrame(rows); display(t413.round(2))
rep = [(20, 2.09, 2.14), (86, 4.28, 4.12), (106, 5.11, 4.72), (121, 2.03, 2.01), (232, 3.40, 2.92), (290, 5.03, 3.58)]
compare([(f"{r.case} {r.radius} m {k}", rep[i][j], round(getattr(r, k), 2)) for i, r in enumerate(t413.itertuples()) for j, k in enumerate(['matched', 'RMSE', 'median'])])

# %% [markdown]
# ## Figures 4.9 and 4.10 · Tier C error vectors (×10)

# %%
fig, ax = plt.subplots(1, 2, figsize=(18, 7))
for a, t in zip(ax, ['Nyeri', 'Kisii']):
    P, o, lines, V = T[t]; c = C[t]
    P.boundary.plot(ax=a, lw=0.15, color='grey')
    a.quiver(o.x - c.dE_line, o.y - c.dN_line, c.dE_line * 10, c.dN_line * 10, angles='xy', scale_units='xy', scale=1, color='crimson', width=0.0018)
    a.set_title(f'{t} · Tier C vectors from the nearest RIM line point to the RTK observation (×10)'); a.set_axis_off()
plt.tight_layout(); plt.show()

# %% [markdown]
# ## Table 4.14 · Assumption checks and selected tests for the signed axes
# The flowchart's loop: Shapiro–Wilk, |skew| < 1 and Moran's I (999 permutations, neighbours within 150 m). If all pass, the paired t-test; otherwise the Wilcoxon signed-rank test. The spatial block sign test uses 250 m block sums as the unit.

# %%
rows = []
for t in ['Nyeri', 'Kisii']:
    o = T[t][1]
    for tier, df, e, n, idx in [('B vertex', BV[t], 'dE', 'dN', BV[t].i.values), ('C line', C[t], 'dE_line', 'dN_line', C[t].index.values)]:
        x, y = o.x.values[idx], o.y.values[idx]; blocks = block_ids(x, y)
        for ax_, col in [('E', e), ('N', n)]:
            r = test_loop(df[col].values, x, y, blocks); r.update(case=f'{t} · {tier} · {ax_}'); rows.append(r)
t414 = pd.DataFrame(rows).set_index('case')
display(t414[['Shapiro', 'Skew', 'Moran', 'test', 'bias', 'p', 'block_sign_p']].style.format({'bias': '{:+.2f}', 'p': '{:.1e}', 'block_sign_p': '{:.3f}'}))
rep = {'Nyeri · B vertex · E': ('Wilcoxon', 2.25), 'Nyeri · B vertex · N': ('Paired t', -0.84), 'Kisii · B vertex · E': ('Paired t', 0.72), 'Kisii · B vertex · N': ('Paired t', 0.37),
       'Nyeri · C line · E': ('Wilcoxon', 2.43), 'Nyeri · C line · N': ('Wilcoxon', -2.11), 'Kisii · C line · E': ('Wilcoxon', 0.90), 'Kisii · C line · N': ('Wilcoxon', -0.18)}
compare([(f'{k} bias (m)', v[1], round(t414.loc[k, 'bias'], 2)) for k, v in rep.items()] + [(f'{k} selected test', v[0], t414.loc[k, 'test']) for k, v in rep.items()])

# %% [markdown]
# ## Table 4.15 · Association and agreement (Tier B vertex)
# Effect size: paired Cohen's d for the t-test, matched rank-biserial correlation for the Wilcoxon test (95% bootstrap CI). Agreement: Bland–Altman limits, bias ± 1.96 SD. Pearson's r between RTK and map coordinates — near 1 whatever the disagreement, which is the point of reporting it beside the limits.

# %%
rows = []
for t in ['Nyeri', 'Kisii']:
    o = T[t][1]; b = BV[t]; V = T[t][3]
    for ax_, col, coord in [('E', 'dE', 'x'), ('N', 'dN', 'y')]:
        v = b[col].values; sel = t414.loc[f'{t} · B vertex · {ax_}']
        eff = lambda z: (np.mean(z) / np.std(z, ddof=1)) if sel.test == 'Paired t' else ((lambda r: (r[z > 0].sum() - r[z < 0].sum()) / r.sum())(stats.rankdata(np.abs(z))))
        rng = np.random.default_rng(7); boots = [eff(rng.choice(v, len(v))) for _ in range(1999)]
        rtk = o[coord].values[b.i.values]; mp = rtk - v
        rows.append({'case': f'{t} · {ax_}', 'bias': v.mean(), 'effect': eff(v), 'CI': f'{np.percentile(boots, 2.5):.2f} to {np.percentile(boots, 97.5):.2f}',
                     'agreement': f'{v.mean() - 1.96 * v.std(ddof=1):.2f} to {v.mean() + 1.96 * v.std(ddof=1):.2f}', 'Pearson r': stats.pearsonr(rtk, mp)[0]})
t415 = pd.DataFrame(rows).set_index('case'); display(t415.round(6))
compare([('Nyeri E effect', 0.67, round(t415.loc['Nyeri · E', 'effect'], 2)), ('Nyeri N effect', -0.50, round(t415.loc['Nyeri · N', 'effect'], 2)),
         ('Kisii E effect', 0.31, round(t415.loc['Kisii · E', 'effect'], 2)), ('Kisii N effect', 0.16, round(t415.loc['Kisii · N', 'effect'], 2)),
         ('Nyeri E agreement', '−3.88 to 8.38', t415.loc['Nyeri · E', 'agreement']), ('Kisii E agreement', '−3.89 to 5.34', t415.loc['Kisii · E', 'agreement'])])

# %% [markdown]
# ## Table 4.15a · RTK data audit (Nyeri; Kisii in Section 4.14)

# %%
def audit(t):
    o = T[t][1]; xy = o[['x', 'y']].values; tree = cKDTree(xy)
    pairs = [(i, j) for i, j in tree.query_pairs(0.5)]
    res = []
    for i, (x, y, z) in enumerate(zip(o.x, o.y, o.elevation)):
        nb = [j for j in tree.query_ball_point((x, y), 30.0) if j != i]
        if len(nb) >= 3:
            A = np.c_[o.x.values[nb] - x, o.y.values[nb] - y, np.ones(len(nb))]; c, *_ = np.linalg.lstsq(A, o.elevation.values[nb], rcond=None)
            res.append(z - c[2])
    res = np.array(res); nm = nmad(res)
    return {'files and points': o.groupby('source_file').size().to_dict(), 'codes': o.code.value_counts().to_dict(),
            'E range': f'{o.x.min():,.0f}–{o.x.max():,.0f}', 'N range': f'{o.y.min():,.0f}–{o.y.max():,.0f}',
            'duplicate point IDs within a file': int(o.duplicated(['source_file', 'point_id']).sum()),
            'repeat pairs < 0.5 m': [(round(float(np.hypot(*(xy[i] - xy[j]))), 2), round(abs(float(o.elevation[i] - o.elevation[j])), 2)) for i, j in pairs],
            'heights': f'{o.elevation.min():,.1f}–{o.elevation.max():,.1f} (median {o.elevation.median():,.1f})',
            'local-plane residual NMAD (m)': round(nm, 2), 'points > 5 NMAD': int((np.abs(res - np.median(res)) > 5 * nm).sum())}
for t in ['Nyeri', 'Kisii']:
    print(f'— {t}'); [print(f'   {k}: {v}') for k, v in audit(t).items()]
print('\nReport, Nyeri: NYERI1_053909.csv 463; Nyeri2_054118.csv 135; fc 339; CN 133; wc 119; 2 repeat pairs (0.02 and 0.22 m; 0.02 and 0.14 m); heights 1,712.9–1,855.5 (median 1,795.6); NMAD 0.46 m; 5 points flagged.')
print('Report, Kisii: all "cn"; no repeats within 0.5 m; NMAD 0.47 m; 6 points beyond 5 NMAD.')

# %% [markdown]
# ## Comparison domain (Tables 4.15b, 4.14a, 4.15b)
# Points lying farther outside the digitised fabric than the Tukey extreme fence (Q3 + 3 × IQR of the outside distances) are *outside mapped coverage*; points inside a mapped parcel but farther than the same fence from any line are *candidate unmapped boundaries*.

# %%
def domain(t, dist):
    P, o, lines, V = T[t]; fab = P.unary_union; pts = shapely.points(o[['x', 'y']].values)
    outside = ~shapely.within(pts, fab); dout = shapely.distance(pts, fab)
    q1, q3 = np.percentile(dout[outside], [25, 75]); fence = q3 + 3 * (q3 - q1)
    dom = np.where(outside & (dout > fence), 'outside_mapped_coverage', np.where(~outside & (dist > fence), 'unmapped_boundary_candidate', 'in_domain'))
    return fence, dom
DOM = {}
for t in o2lib.TOWNS:
    dist = C[t].d_line.values if t != 'Kitale' else T[t][1].distance_linework_m.values
    fence, DOM[t] = domain(t, dist)
    if t == 'Kitale':   # the report's Kitale domain was set against the full CAD linework, which is not in the package: use the stored domain
        live = pd.Series(DOM[t]).value_counts().to_dict(); DOM[t] = T[t][1].domain_report.values
        print(f'Kitale (live, against closed parcel faces): fence {fence:.2f} m, {live}; the stored linework-based domain is used below')
    agree = (DOM[t] == T[t][1].domain_report.values).mean()
    print(f'{t}: Tukey extreme fence {fence:.2f} m; ' + ', '.join(f'{k} {v}' for k, v in pd.Series(DOM[t]).value_counts().items()) + f'; agrees with the stored domain for {agree:.1%} of points')
print('Report: Nyeri fence 21.08 m (13 outside, 6 candidates, 579 in domain); Kisii 16.15 m (317 in, 16 outside); Kitale 38.3 m (423 in, 11 beyond).')

# %%
rows = {}
for t in ['Nyeri', 'Kisii']:
    o = T[t][1]; c = C[t]; m = DOM[t] == 'in_domain'
    for lab, s in [('all points', np.ones(len(o), bool)), ('comparison domain', m)]:
        r = summary(c.d_line.values[s], c.dE_line.values[s], c.dN_line.values[s], o.x.values[s], o.y.values[s])
        r.update({'NMAD': nmad(c.d_line.values[s]), 'Mean E': c.dE_line.values[s].mean(), 'Mean N': c.dN_line.values[s].mean()}); rows[f'{t} · {lab}'] = r
tdom = pd.DataFrame(rows).T; display(tdom[['n', 'RMSE', 'CI RMSE', 'Median', 'NMAD', '68.3% q', 'P95', 'Mean E', 'Mean N', 'blocks']].round(2))
compare([('Nyeri domain n', 579, tdom.loc['Nyeri · comparison domain', 'n']), ('Nyeri domain RMSE', 5.51, round(tdom.loc['Nyeri · comparison domain', 'RMSE'], 2)),
         ('Nyeri domain CI', '4.95–6.10', tdom.loc['Nyeri · comparison domain', 'CI RMSE']), ('Nyeri domain median', 3.42, round(tdom.loc['Nyeri · comparison domain', 'Median'], 2)),
         ('Nyeri domain 68.3%', 4.86, round(tdom.loc['Nyeri · comparison domain', '68.3% q'], 2)), ('Nyeri domain P95', 11.94, round(tdom.loc['Nyeri · comparison domain', 'P95'], 2)),
         ('Nyeri domain mean E', 1.14, round(tdom.loc['Nyeri · comparison domain', 'Mean E'], 2)), ('Nyeri domain mean N', -0.70, round(tdom.loc['Nyeri · comparison domain', 'Mean N'], 2)),
         ('Nyeri blocks in bootstrap', 67, tdom.loc['Nyeri · comparison domain', 'blocks']), ('Nyeri all-points CI', '8.99–27.49', tdom.loc['Nyeri · all points', 'CI RMSE']),
         ('Kisii all RMSE CI', '5.44–9.20', tdom.loc['Kisii · all points', 'CI RMSE']), ('Kisii domain RMSE', 4.30, round(tdom.loc['Kisii · comparison domain', 'RMSE'], 2)),
         ('Kisii domain CI', '3.60–5.06', tdom.loc['Kisii · comparison domain', 'CI RMSE']), ('Kisii domain median', 2.39, round(tdom.loc['Kisii · comparison domain', 'Median'], 2)),
         ('Kisii domain NMAD', 2.45, round(tdom.loc['Kisii · comparison domain', 'NMAD'], 2)), ('Kisii domain P95', 9.50, round(tdom.loc['Kisii · comparison domain', 'P95'], 2))])

# %% [markdown]
# ## Table 4.15c and Figure 4.11a · Nyeri distances by boundary regime (comparison domain)

# %%
o = T['Nyeri'][1]; P = T['Nyeri'][0]; c = C['Nyeri']; m = DOM['Nyeri'] == 'in_domain'
labelled = {'120/4/19/4', '120/4/19/7', '120/4/19/12', '120/4/20/1', '120/4/20/9', '120/4/20/10'}
sheet = P.rim_sheet.values[c.parcel.values]; regime = P.regime.values[c.parcel.values]
grp = np.where(regime == 'fixed', 'Fixed-boundary block sheets', np.where(np.isin(sheet, list(labelled)), 'General, previously labelled', 'General, formerly "unconfirmed"'))
d = c.d_line.values
rows = {}
for g in ['Fixed-boundary block sheets', 'General, previously labelled', 'General, formerly "unconfirmed"']:
    x = d[m & (grp == g)]; rows[g] = dict(n=len(x), median=np.median(x), q68=np.quantile(x, .683), RMSE=rmse(x), P95=np.quantile(x, .95))
x = d[m & (regime == 'general')]; rows['All general-boundary sheets'] = dict(n=len(x), median=np.median(x), q68=np.quantile(x, .683), RMSE=rmse(x), P95=np.quantile(x, .95))
t415c = pd.DataFrame(rows).T; display(t415c.round(2))
f, g_ = d[m & (regime == 'fixed')], d[m & (regime == 'general')]
kw = stats.kruskal(*[d[m & (grp == g)] for g in rows if g != 'All general-boundary sheets']).pvalue
mw_old = stats.mannwhitneyu(f, d[m & (grp == 'General, previously labelled')]).pvalue
mw1 = stats.mannwhitneyu(f, g_, alternative='less').pvalue
hl = np.median(np.subtract.outer(g_, f))
compare([('Fixed n', 54, int(t415c.loc['Fixed-boundary block sheets', 'n'])), ('Fixed median', 2.31, round(t415c.loc['Fixed-boundary block sheets', 'median'], 2)),
         ('Fixed RMSE', 2.78, round(t415c.loc['Fixed-boundary block sheets', 'RMSE'], 2)), ('Previously labelled n', 220, int(t415c.loc['General, previously labelled', 'n'])),
         ('Previously labelled median', 3.50, round(t415c.loc['General, previously labelled', 'median'], 2)), ('Formerly unconfirmed n', 305, int(t415c.loc['General, formerly "unconfirmed"', 'n'])),
         ('Formerly unconfirmed median', 3.83, round(t415c.loc['General, formerly "unconfirmed"', 'median'], 2)), ('All general median', 3.67, round(t415c.loc['All general-boundary sheets', 'median'], 2)),
         ('Kruskal–Wallis p', 4.6e-05, float(f'{kw:.1e}')), ('Fixed vs Old Nyeri general, Mann–Whitney p', 0.004, round(mw_old, 3)),
         ('One-sided Mann–Whitney p', 4.5e-05, float(f'{mw1:.1e}')), ('Hodges–Lehmann shift (m)', 1.32, round(hl, 2)), ('NSSDA comparator, fixed (m)', 4.82, round(1.7308 * t415c.loc['Fixed-boundary block sheets', 'RMSE'], 2))])

# %%
fig, ax = plt.subplots(figsize=(9, 5))
for g, col in [('Fixed-boundary block sheets', '#17becf'), ('General, previously labelled', '#1f77b4'), ('General, formerly "unconfirmed"', '#ff7f0e')]:
    x = np.sort(d[m & (grp == g)]); ax.plot(x, np.arange(1, len(x) + 1) / len(x), color=col, label=f'{g} (n = {len(x)}, median {np.median(x):.2f} m)')
ax.set_xscale('log'); ax.set_xlabel('RTK to nearest RIM line (m)'); ax.set_ylabel('Cumulative share'); ax.legend(fontsize=9); ax.set_title('Figure 4.11a · Nyeri, comparison domain'); plt.show()

# %% [markdown]
# ## Kisii details (Section 4.14) and RTK points inside parcels (Section 4.9.2)

# %%
o = T['Kisii'][1]; P = T['Kisii'][0]; c = C['Kisii']; m = DOM['Kisii'] == 'in_domain'
sh = P.sheet.values[c.parcel.values]
k6, k15 = c.d_line.values[sh == '130/2/16/6'], c.d_line.values[sh == '130/2/16/15']
compare([('Kisii points on sheet 130/2/16/6', 303, len(k6)), ('… median (m)', 2.29, round(np.median(k6), 2)), ('Points on 130/2/16/15', 6, len(k15)), ('… median (m)', 10.93, round(np.median(k15), 2))])
for t, rep in [('Nyeri', (182, 133, 164)), ('Kisii', (87, 68, 75))]:
    P, o = T[t][0], T[t][1]; j = gpd.sjoin(gpd.GeoDataFrame(o[['x', 'y']], geometry=gpd.points_from_xy(o.x, o.y), crs=UTM[t]), P[['uid', 'parcel_no', 'geometry']], predicate='within')
    print(f'{t}: {j.index.nunique()} RTK points fall inside {j.uid.nunique()} parcels, {j[j.parcel_no.notna()].index.nunique()} inside a numbered parcel (report {rep[0]} / {rep[1]} / {rep[2]})')

# %% [markdown]
# ## Kitale (Section 4.15, Table 4.15b)
# Kitale's distances in the report were measured to the delivered CAD linework (3,938 lines, including 213 dangling ends that close no parcel). Those per-point distances are stored with the data and summarised here exactly; the live distance to the closed parcel faces is shown beside them.

# %%
P, o, lines, V = T['Kitale']; m = DOM['Kitale'] == 'in_domain'; d = o.distance_linework_m.values
rows = {}
for lab, s in [('Shapefile linework, all', np.ones(len(o), bool)), ('Shapefile linework, in domain', m)]:
    ci, nb = block_bootstrap(d[s], block_ids(o.x.values[s], o.y.values[s]))
    rows[lab] = dict(n=int(s.sum()), RMSE=rmse(d[s]), CI=f'{ci[0]:.2f}–{ci[1]:.2f}', Median=np.median(d[s]), NMAD=nmad(d[s]), q68=np.quantile(d[s], .683), q95=np.quantile(d[s], .95), within_2_5m=(d[s] <= 2.5).mean())
dl = C['Kitale'].d_line.values
rows['Closed parcel faces (live), in domain'] = dict(n=int(m.sum()), RMSE=rmse(dl[m]), Median=np.median(dl[m]), NMAD=nmad(dl[m]), q68=np.quantile(dl[m], .683), q95=np.quantile(dl[m], .95), within_2_5m=(dl[m] <= 2.5).mean())
t415b = pd.DataFrame(rows).T; display(t415b)
sec = P.sheet.values[C['Kitale'].parcel.values]
bik, gat = d[m & (sec == 'Bikeke')], d[m & (sec == 'Gatua')]
compare([('All RMSE', 12.70, round(t415b.iloc[0].RMSE, 2)), ('All CI', '10.08–15.55', t415b.iloc[0].CI), ('All median', 4.11, round(t415b.iloc[0].Median, 2)), ('All NMAD', 4.67, round(t415b.iloc[0].NMAD, 2)),
         ('All 68.3%', 8.15, round(t415b.iloc[0].q68, 2)), ('All 95%', 29.09, round(t415b.iloc[0].q95, 2)), ('All ≤ 2.5 m', '34%', f'{t415b.iloc[0].within_2_5m:.0%}'),
         ('In domain n', 423, t415b.iloc[1].n), ('In domain RMSE', 10.33, round(t415b.iloc[1].RMSE, 2)), ('In domain CI', '8.76–11.96', t415b.iloc[1].CI), ('In domain median', 3.93, round(t415b.iloc[1].Median, 2)),
         ('Bikeke in-domain n', 250, len(bik)), ('Bikeke RMSE', 11.25, round(rmse(bik), 2)), ('Bikeke median', 4.33, round(np.median(bik), 2)),
         ('Gatua in-domain n', 173, len(gat)), ('Gatua RMSE', 8.82, round(rmse(gat), 2)), ('Gatua median', 3.28, round(np.median(gat), 2)),
         ('Bikeke vs Gatua, Mann–Whitney p', 0.008, round(stats.mannwhitneyu(bik, gat).pvalue, 3))])

# %%
# Kitale assumption checks: points within 5 m of a parcel vertex; differences map − RTK as in the report
dv, vi = cKDTree(V).query(o[['x', 'y']].values); s = dv <= 5
dE, dN = V[vi[s], 0] - o.x.values[s], V[vi[s], 1] - o.y.values[s]; x, y = o.x.values[s], o.y.values[s]
rE, rN = test_loop(dE, x, y, block_ids(x, y)), test_loop(dN, x, y, block_ids(x, y))
ba = lambda v: f'{v.mean() - 1.96 * v.std(ddof=1):+.2f} to {v.mean() + 1.96 * v.std(ddof=1):+.2f}'
compare([('Points within 5 m of a vertex', 158, int(s.sum())), ('Mean ΔE map − RTK (m)', 0.45, round(dE.mean(), 2)), ('SD ΔE', 2.13, round(dE.std(ddof=1), 2)),
         ('Mean ΔN (m)', 0.04, round(dN.mean(), 2)), ('SD ΔN', 2.29, round(dN.std(ddof=1), 2)), ('Shapiro p, E', 0.37, round(rE['shapiro_p'], 2)), ('Shapiro p, N', 0.006, round(rN['shapiro_p'], 3)),
         ("Moran's I, E", 0.06, round(rE['moran_I'], 2)), ("Moran's I, N", 0.14, round(rN['moran_I'], 2)), ('Test selected, E', 'Paired t', rE['test']), ('p, E', 0.009, round(rE['p'], 3)),
         ('Test selected, N', 'Wilcoxon', rN['test']), ('p, N', 0.89, round(rN['p'], 2)), ('Bland–Altman E', '−3.73 to +4.62', ba(dE)), ('Bland–Altman N', '−4.45 to +4.52', ba(dN)),
         ('r(ΔE, ΔN)', -0.06, round(stats.pearsonr(dE, dN)[0], 2))])
pa = P.iloc[C['Kitale'].parcel.values]   # nearest parcel of each RTK point
r1 = stats.spearmanr(d[m], pa.ortho_edge_support.astype(float).values[m]); r2 = stats.spearmanr(d[m], pa.kml_face_iou.astype(float).values[m])
compare([('RTK distance vs image edge support, rho', -0.10, round(r1[0], 2)), ('… p', 0.044, round(r1[1], 3)), ('RTK distance vs KML agreement, rho', 0.17, round(r2[0], 2))])

# %% [markdown]
# **Not re-run here:** the KML comparison (Figure 4.15d; KML rows of Table 4.15b) needs the delivered KML, which is not in the package; its summary is stored per parcel as `kml_face_iou`.
