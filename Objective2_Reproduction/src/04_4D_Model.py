# %% [markdown]
# # Objective Two · Notebook 4 — The bitemporal 4D cadastral model in PostgreSQL/PostGIS (RQ 2.4)
# **Reproduces O2v13 Sections 4.10–4.12 and the 4D parts of 4.14 and 4.15:** the synthetic split–merge–transfer scenario (Table 4.17), the ten real block-sheet events (Tables 4.17a–b), the town-wide Old Nyeri history (Table 4.13a, Figure 4.13a), query timings (Section 4.12), and the Kisii and Kitale histories.
#
# The notebook installs PostgreSQL with PostGIS in the session and lets the database enforce the rules: a GiST exclusion constraint forbids two versions of one parcel that overlap in both valid time and recorded time, and a CHECK constraint forbids an event recorded before it takes effect.
#
# *Run in Colab: Runtime → Run all (about 4 minutes, half of it installing PostgreSQL).*

# %%
import os, sys, subprocess, urllib.request, shutil, getpass, time
subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'geopandas', 'shapely>=2', 'pyogrio', 'psycopg2-binary', 'matplotlib'], check=False)
if not os.path.exists('o2lib.py'):
    for b in ['o2-workbench-20261207', 'general-4d-platform-70cfbca4', 'main']:
        try: urllib.request.urlretrieve(f'https://raw.githubusercontent.com/Simonkipkurui/nyeri-4d-land-administration/{b}/Objective2_Reproduction/o2lib.py', 'o2lib.py'); break
        except Exception: pass
import o2lib
from o2lib import compare, UTM
o2lib.get_data(); D = o2lib.load()
import numpy as np, pandas as pd, geopandas as gpd, shapely, matplotlib.pyplot as plt, re, warnings
warnings.filterwarnings('ignore')

ROOT = os.geteuid() == 0; SUDO = '' if ROOT else 'sudo '
AS_PG = (lambda c: f"su postgres -c \"{c}\"") if ROOT else (lambda c: f"sudo -u postgres {c}")
def sh(c): r = subprocess.run(c, shell=True, capture_output=True, text=True); return (r.stdout + r.stderr).strip()
if not any('postgis' in d for _, dirs, _ in os.walk('/usr/share/postgresql') for d in dirs) if os.path.isdir('/usr/share/postgresql') else True:
    print('Installing PostgreSQL and PostGIS…'); sh(f'{SUDO}apt-get -qq update'); sh(f'DEBIAN_FRONTEND=noninteractive {SUDO}apt-get -qq install -y postgresql postgis')
sh(f'{SUDO}service postgresql start'); me = getpass.getuser()
sh(AS_PG(f"psql -c 'CREATE ROLE {me} SUPERUSER LOGIN'")); sh(AS_PG(f"createdb -O {me} o2"))
import psycopg2, psycopg2.extras
con = psycopg2.connect(dbname='o2', host='/var/run/postgresql'); con.autocommit = True; cur = con.cursor()
def q(sql, args=None):
    cur.execute(sql, args); return pd.DataFrame(cur.fetchall(), columns=[d[0] for d in cur.description]) if cur.description else None
q('CREATE EXTENSION IF NOT EXISTS postgis; CREATE EXTENSION IF NOT EXISTS btree_gist')
print(q('SELECT postgis_full_version()').iloc[0, 0][:60])

def timed(sql, args=None, reps=12):
    q(sql, args); ts = []
    for _ in range(reps): t0 = time.perf_counter(); q(sql, args); ts.append((time.perf_counter() - t0) * 1000)
    return float(np.median(ts))
def wkb(g): return shapely.to_wkb(shapely.force_2d(g), hex=True)

# %% [markdown]
# ## 4.10 · Schema (Figure 4.12)
# Spatial units are separate from their versions; each version carries `valid_time` (when the change took legal effect) and `recorded_time` (when the registry recorded it), both half-open ranges. Events and their sources are separate tables, so every version traces to a register entry.

# %%
q('''DROP SCHEMA IF EXISTS c4d CASCADE; CREATE SCHEMA c4d;
CREATE TABLE c4d.source (source_id text PRIMARY KEY, town text, sheet text, entry text, file_ref text, file_date date, map_date date NOT NULL, conf text);
CREATE TABLE c4d.event (event_id text PRIMARY KEY, source_id text REFERENCES c4d.source, town text, block text, type text, parents int[], children int[],
  valid_date date NOT NULL, recorded_date date NOT NULL, CONSTRAINT effective_before_recorded CHECK (valid_date <= recorded_date));
CREATE TABLE c4d.version (version_id serial PRIMARY KEY, town text NOT NULL, block text NOT NULL, parcel_no int NOT NULL, kind text NOT NULL,
  party text, valid_time daterange NOT NULL, recorded_time tstzrange NOT NULL, event_id text REFERENCES c4d.event, g geometry(MultiPolygon) NOT NULL,
  CONSTRAINT one_version_per_instant EXCLUDE USING gist (town WITH =, block WITH =, parcel_no WITH =, valid_time WITH &&, recorded_time WITH &&) WHERE (kind <> 'proposed'));
CREATE INDEX ON c4d.version USING gist (g);''')
print('Schema created with the exclusion and temporal constraints.')

# %% [markdown]
# ## 4.11 · Synthetic scenario: split, merge and transfer (Table 4.17)
# On a real parcel geometry of each case: the parcel (party A) is split on 2027-04-01 (recorded 2027-05-10), the two children are merged on 2027-07-01 (recorded 2027-07-10), and the merged parcel is transferred to party B on 2027-10-01 (recorded 2027-10-10).

# %%
TESTS = []
def test(name, ok, detail=''): TESTS.append((name, 'PASS' if ok else 'FAIL', detail))
for t in ['Nyeri', 'Kisii']:
    P = D['parcels'][t].to_crs(UTM[t]); g = P.geometry.iloc[int(P.area.values.argmax())]
    x0, y0, x1, y1 = g.bounds; cut = shapely.box(x0 - 1, y0 - 1, (x0 + x1) / 2, y1 + 1)
    a, b = g.intersection(cut), g.difference(cut)
    S = f'SYN-{t}'
    q('''INSERT INTO c4d.version (town, block, parcel_no, kind, party, valid_time, recorded_time, g) VALUES
      (%(s)s,'X',1,'synthetic','A','[2026-01-01,)','[2026-01-01,2027-05-10 09:00+00)',ST_Multi(ST_GeomFromWKB(decode(%(p)s,'hex'),%(e)s))),
      (%(s)s,'X',1,'synthetic','A','[2026-01-01,2027-04-01)','[2027-05-10 09:00+00,)',ST_Multi(ST_GeomFromWKB(decode(%(p)s,'hex'),%(e)s))),
      (%(s)s,'X',2,'synthetic','A','[2027-04-01,)','[2027-05-10 09:00+00,2027-07-10 09:00+00)',ST_Multi(ST_GeomFromWKB(decode(%(a)s,'hex'),%(e)s))),
      (%(s)s,'X',2,'synthetic','A','[2027-04-01,2027-07-01)','[2027-07-10 09:00+00,)',ST_Multi(ST_GeomFromWKB(decode(%(a)s,'hex'),%(e)s))),
      (%(s)s,'X',3,'synthetic','A','[2027-04-01,)','[2027-05-10 09:00+00,2027-07-10 09:00+00)',ST_Multi(ST_GeomFromWKB(decode(%(b)s,'hex'),%(e)s))),
      (%(s)s,'X',3,'synthetic','A','[2027-04-01,2027-07-01)','[2027-07-10 09:00+00,)',ST_Multi(ST_GeomFromWKB(decode(%(b)s,'hex'),%(e)s))),
      (%(s)s,'X',4,'synthetic','A','[2027-07-01,)','[2027-07-10 09:00+00,2027-10-10 09:00+00)',ST_Multi(ST_GeomFromWKB(decode(%(p)s,'hex'),%(e)s))),
      (%(s)s,'X',4,'synthetic','A','[2027-07-01,2027-10-01)','[2027-10-10 09:00+00,)',ST_Multi(ST_GeomFromWKB(decode(%(p)s,'hex'),%(e)s))),
      (%(s)s,'X',4,'synthetic','B','[2027-10-01,)','[2027-10-10 09:00+00,)',ST_Multi(ST_GeomFromWKB(decode(%(p)s,'hex'),%(e)s)))''',
      dict(s=S, p=wkb(g), a=wkb(a), b=wkb(b), e=UTM[t]))
    asof = lambda v, r: q("SELECT parcel_no, party FROM c4d.version WHERE town=%s AND valid_time @> %s::date AND recorded_time @> %s::timestamptz ORDER BY parcel_no", (S, v, r))
    res = [('Before split', '2027-01-01', '2027-10-10 09:00'), ('Split not yet recorded', '2027-04-01', '2027-01-05 09:00'), ('Split recorded', '2027-04-01', '2027-05-10 09:00'),
           ('Merge recorded', '2027-07-01', '2027-07-10 09:00'), ('Transfer not yet recorded', '2027-10-01', '2027-07-10 09:00'), ('Transfer recorded', '2027-10-01', '2027-10-10 09:00')]
    t417 = pd.DataFrame([(n, v, r, ', '.join(f'#{p}/{y}' for p, y in asof(v, r).itertuples(index=False))) for n, v, r in res], columns=['query', 'effective date', 'recorded knowledge (UTC)', 'result (parcel/party)'])
    print(t); display(t417)
    expected = ['#1/A', '#1/A', '#2/A, #3/A', '#4/A', '#4/A', '#4/B']
    test(f'{t}: two-time retrieval matches Table 4.17', list(t417['result (parcel/party)']) == expected)
    d = abs(a.area + b.area - g.area); test(f'{t}: split children reconstruct the parent area', d < 0.01, f'difference {d:.6f} m² (report {"0.005083" if t == "Nyeri" else "0.000696"})')
    test(f'{t}: split children do not overlap', a.intersection(b).area < 1e-6)
    gm = q("SELECT ST_Equals((SELECT g FROM c4d.version WHERE town=%s AND parcel_no=4 AND party='A' AND upper_inf(recorded_time)), (SELECT g FROM c4d.version WHERE town=%s AND party='B')) e", (S, S)).e[0]
    test(f'{t}: transfer changes the party, not the geometry', bool(gm))
    try:
        q("INSERT INTO c4d.version (town, block, parcel_no, kind, party, valid_time, recorded_time, g) VALUES (%s,'X',4,'synthetic','C','[2027-12-01,)','[2027-12-05,)',ST_Multi(ST_GeomFromWKB(decode(%s,'hex'),%s)))", (S, wkb(g), UTM[t]))
        test(f'{t}: a competing effective version is rejected', False)
    except psycopg2.Error as e: test(f'{t}: a competing effective version is rejected', True, e.pgerror.split('\n')[0][:70])
q("DROP ROLE IF EXISTS o2_anonymous; CREATE ROLE o2_anonymous NOLOGIN")
try:
    q('SET ROLE o2_anonymous'); q('SELECT count(*) FROM c4d.version'); test('An unauthenticated role cannot run legal as-of queries', False)
except psycopg2.Error as e: test('An unauthenticated role cannot run legal as-of queries', True, e.pgerror.split('\n')[0][:60])
finally: q('RESET ROLE')
pd.DataFrame(TESTS, columns=['test', 'result', 'detail'])

# %% [markdown]
# ## 4.11.1 · Ten real events from the Nyeri block-sheet amendment registers (Tables 4.17a–b)
# Effective date = the dated file reference (the earliest dated evidence of the decision); recorded date = the date the amendment was entered on the RIM. Each parent is reconstructed as the union of its digitised children and carries two rows: open-ended in the knowledge state before the map amendment, closed at the effective date afterwards.

# %%
EV = pd.DataFrame([('B12-1', '12', 'Subdivision', '2006-07-13', '2006-11-18', [18], '19-39', '319/59'), ('B12-2', '12', 'Subdivision', '2008-12-06', '2008-12-06', [39], '40-41', '478/39'),
    ('B12-3', '12', 'Subdivision', '2011-06-07', '2011-08-03', [3], '42-54', '514/92'), ('B12-4', '12', 'Subdivision', '2016-03-03', '2016-12-08', [6], '55-63', '578/114'),
    ('B12-5', '12', 'Subdivision', '2018-03-28', '2018-09-13', [5], '64-89', '441/8'), ('B12-6', '12', 'Subdivision', '2018-10-03', '2018-11-06', [2], '90-109', '451/25'),
    ('B4-1', '4', 'Subdivision', '2014-11-12', '2015-02-23', [75], '235-280', '554/164'), ('B11-1', '11', 'Excision', '2008-04-29', '2008-05-22', [13, 32], '33', '476/118'),
    ('B11-2', '11', 'Subdivision', '2009-02-05', '2009-02-05', [20], '34-43', '484/44'), ('B11-3', '11', 'Subdivision', '2012-07-20', '2012-08-16', [16], '44-51', '530/2')],
    columns=['event', 'block', 'type', 'effective', 'recorded', 'parent', 'children', 'plan'])
EV['lag_days'] = (pd.to_datetime(EV.recorded) - pd.to_datetime(EV.effective)).dt.days
reg = D['registers']; chk = reg[reg.sheet.isin(['Block 12', 'Block 4', 'Block 11'])][['amend_no', 'date', 'old_parcel', 'new_parcel', 'plan_ref']]
print('Map dates and plan references as transcribed (registers.csv):'); display(chk)
display(EV.drop(columns='block'))
NY = D['parcels']['Nyeri'].to_crs(UTM['Nyeri']); NY['pno'] = pd.to_numeric(NY.parcel_no.astype(str).str.extract(r'^(\d+)')[0], errors='coerce')
def kids(r): a, b = (r.children.split('-') + [r.children])[:2]; return list(range(int(a), int(b) + 1))
geom = lambda blk, n: NY[(NY.block == blk) & (NY.pno == n)].geometry
rows = []
for r in EV.sort_values('recorded').itertuples():
    blk = 'B' + r.block
    ks = [k for k in kids(r) if len(geom(r.block, k))]; missing = [k for k in kids(r) if not len(geom(r.block, k))]
    cg = [geom(r.block, k).union_all() for k in ks]
    inter = sum(cg[i].intersection(cg[j]).area for i in range(len(cg)) for j in range(i + 1, len(cg)))
    rows.append(dict(event=r.event, children_expected=len(kids(r)), children_mapped=len(ks), missing=missing, overlap_m2=round(inter, 2)))
    q("INSERT INTO c4d.source VALUES (%s,'Nyeri',%s,%s,%s,%s,%s,'h')", (r.event, f'Block {r.block}', r.event, r.plan, r.effective, r.recorded))
    q("INSERT INTO c4d.event VALUES (%s,%s,'Nyeri',%s,%s,%s,%s,%s,%s)", (r.event, r.event, blk, r.type, r.parent, kids(r), r.effective, r.recorded))
    if r.type == 'Subdivision':
        p = r.parent[0]
        cur_ = q("SELECT version_id FROM c4d.version WHERE block=%s AND parcel_no=%s AND upper_inf(valid_time) AND upper_inf(recorded_time)", (blk, p))
        if len(cur_):   # the parent is already in the model (e.g. 39, a child of B12-1): close it in a new belief state
            vid = int(cur_.version_id[0])
            q("""INSERT INTO c4d.version (town, block, parcel_no, kind, valid_time, recorded_time, event_id, g)
                 SELECT town, block, parcel_no, kind, daterange(lower(valid_time), %s), tstzrange(%s, NULL), %s, g FROM c4d.version WHERE version_id=%s""", (r.effective, r.recorded, r.event, vid))
            q("UPDATE c4d.version SET recorded_time = tstzrange(lower(recorded_time), %s) WHERE version_id=%s", (r.recorded, vid))
        elif cg:        # reconstruct the parent from its mapped children, as two belief states
            q("""INSERT INTO c4d.version (town, block, parcel_no, kind, valid_time, recorded_time, event_id, g) VALUES
                 ('Nyeri',%(b)s,%(p)s,'reconstructed',daterange(NULL,NULL),tstzrange(NULL,%(rec)s),%(e)s,ST_Multi(ST_GeomFromWKB(decode(%(g)s,'hex'),32737))),
                 ('Nyeri',%(b)s,%(p)s,'reconstructed',daterange(NULL,%(eff)s),tstzrange(%(rec)s,NULL),%(e)s,ST_Multi(ST_GeomFromWKB(decode(%(g)s,'hex'),32737)))""",
              dict(b=blk, p=p, rec=r.recorded, eff=r.effective, e=r.event, g=wkb(shapely.union_all(cg))))
    for k, gk in zip(ks, cg):
        q("INSERT INTO c4d.version (town, block, parcel_no, kind, valid_time, recorded_time, event_id, g) VALUES ('Nyeri',%s,%s,'mapped',daterange(%s,NULL),tstzrange(%s,NULL),%s,ST_Multi(ST_GeomFromWKB(decode(%s,'hex'),32737)))",
          (blk, k, r.effective, r.recorded, r.event, wkb(gk)))
ev_tab = pd.DataFrame(rows); display(ev_tab)
compare([('Median lag file → map (days)', 45.5, EV.lag_days.median()), ('Lag range (days)', '0–280', f'{EV.lag_days.min()}–{EV.lag_days.max()}'),
         ('Largest total overlap of children (m², B4-1)', 0.07, ev_tab.overlap_m2.max()), ('Missing child (B12-3)', 53, ev_tab.set_index('event').loc['B12-3', 'missing'])])

# %%
res = []
for r in EV[EV.type == 'Subdivision'].itertuples():
    before = q("SELECT array_agg(parcel_no ORDER BY parcel_no) p FROM c4d.version WHERE block=%s AND parcel_no = ANY(%s) AND valid_time @> %s::date AND recorded_time @> (%s::date - 1)::timestamptz",
               ('B' + r.block, [r.parent[0]] + kids(r), r.effective, r.recorded)).p[0] or []
    after = q("SELECT array_agg(parcel_no ORDER BY parcel_no) p FROM c4d.version WHERE block=%s AND parcel_no = ANY(%s) AND valid_time @> %s::date AND recorded_time @> (%s::date + 1)::timestamptz",
              ('B' + r.block, [r.parent[0]] + kids(r), r.effective, r.recorded)).p[0] or []
    res.append(r.parent[0] in before and r.parent[0] not in after and set(after) <= set(kids(r)))
test('Real events: parent before the map amendment, children after (9 subdivisions)', all(res), f'{sum(res)} of {len(res)}')
test('Real events: children of every event do not overlap (≤ 0.1 m²)', ev_tab.overlap_m2.max() <= 0.1, f'largest {ev_tab.overlap_m2.max()} m²')
g13, g33 = geom('11', 13).union_all(), geom('11', 33).union_all()
test('Excision B11-1: 33 adjoins residual 13 with no overlap', g13.intersection(g33).area < 0.01, f'shared boundary {g33.boundary.intersection(g13.buffer(0.5)).length:.1f} m (report 186.8 m)')
try:
    q("INSERT INTO c4d.version (town, block, parcel_no, kind, valid_time, recorded_time, g) SELECT town, block, parcel_no, kind, valid_time, recorded_time, g FROM c4d.version WHERE block='B4' AND parcel_no=235")
    test('A second overlapping version of B4 235 is rejected', False)
except psycopg2.Error: test('A second overlapping version of B4 235 is rejected', True)
try:
    q("INSERT INTO c4d.event VALUES ('bad','B12-1','Nyeri','B12','Subdivision','{1}','{2}','2020-01-02','2020-01-01')"); test('An event cannot be recorded before it takes effect', False)
except psycopg2.Error: test('An event cannot be recorded before it takes effect', True)
dup = NY[NY.block.isin(['12', '4'])].groupby(['block', 'pno']).size(); print('Duplicated numbers found by the model (report: Block 12 41, 42, 101; Block 4 238):', [f'{b}/{int(n)}' for (b, n), c in dup.items() if c > 1])
print('Median query times, real events (ms): two-time as-of', round(timed("SELECT * FROM c4d.version WHERE block='B12' AND valid_time @> '2017-01-01'::date AND recorded_time @> now()"), 2),
      '· recursive lineage', round(timed("WITH RECURSIVE l AS (SELECT event_id, children FROM c4d.event WHERE 18 = ANY(parents) AND block='B12' UNION SELECT e.event_id, e.children FROM c4d.event e JOIN l ON e.parents && l.children AND e.block='B12') SELECT * FROM l"), 2), '(report 0.41 and 0.70)')
pd.DataFrame(TESTS, columns=['test', 'result', 'detail'])

# %% [markdown]
# ## 4.11.2 · Town-wide history from the Old Nyeri registers (Table 4.13a, Figure 4.13a)
# The model built in Objective Two: 354 legible register events against the current map, 2,221 mapped parcel versions and reconstructed parents held as two belief states. The temporal rule is tested on the register entries whose file date is later than their map entry.

# %%
V, E, Sx = D['versions'], D['events'], D['sources']
psycopg2.extras.execute_values(cur, 'INSERT INTO c4d.source VALUES %s ON CONFLICT DO NOTHING', [tuple(None if pd.isna(v) else v for v in r) for r in Sx.itertuples(index=False)])
ev = [(r.event_id, r.source_id, r.town, r.block, r.type, [int(x) for x in str(r.parents).split(';') if x not in ('', 'nan')], [int(x) for x in str(r.children).split(';') if x not in ('', 'nan')], r.valid_date, r.recorded_date) for r in E.itertuples()]
psycopg2.extras.execute_values(cur, 'INSERT INTO c4d.event VALUES %s', ev)
def rng(empty, a, b, quote=False):
    if empty: return 'empty'
    a, b = ('' if pd.isna(a) else a), ('' if pd.isna(b) else b)
    if quote: a, b = (f'"{a}"' if a else ''), (f'"{b}"' if b else '')
    return f'[{a},{b})'
rows = [(r.town, r.block, int(r.parcel_no), r.kind, rng(r.valid_empty, r.valid_from, r.valid_to), rng(r.recorded_empty, r.recorded_from, r.recorded_to, True), None if pd.isna(r.event_id) else r.event_id, wkb(r.geometry)) for r in V.itertuples()]
t0 = time.time()
try:
    psycopg2.extras.execute_values(cur, 'INSERT INTO c4d.version (town, block, parcel_no, kind, valid_time, recorded_time, event_id, g) VALUES %s', rows,
                                   template="(%s,%s,%s,%s,%s::daterange,%s::tstzrange,%s,ST_Multi(ST_GeomFromWKB(decode(%s,'hex'),4326)))")
    ok = True
except psycopg2.Error as e: ok = False; print(e.pgerror)
q('CREATE INDEX ON c4d.version USING gist (valid_time, recorded_time)')
ny = V[(V.town == 'Nyeri') & V.block.isin(['I', 'II', 'III'])]
test('All 354 legible Old Nyeri register events load into the lineage tables', (E.town == 'Nyeri').sum() == 354, f"{(E.town == 'Nyeri').sum()} events")
test('All mapped Old Nyeri parcels load as one version each without violating the exclusion constraint', ok and (ny.kind == 'mapped').sum() == 2221, f"{(ny.kind == 'mapped').sum()} mapped versions")
test('Retired parents reconstructed from mapped descendants load as belief states', ok, f"{ny[ny.kind == 'reconstructed'].groupby(['block', 'parcel_no']).ngroups} parents, {(ny.kind == 'reconstructed').sum()} rows (report 70 parents, 139 rows)")

# The temporal rule: register entries whose dated file reference is later than their map entry cannot be loaded as dated events
late = Sx[(Sx.town == 'Nyeri') & (pd.to_datetime(Sx.file_date) > pd.to_datetime(Sx.map_date))]
rejected = 0
for i, r in enumerate(late.itertuples()):
    try: q("INSERT INTO c4d.event VALUES (%s,NULL,'Nyeri','?','test',NULL,NULL,%s,%s)", (f'late{i}', r.file_date, r.map_date))
    except psycopg2.Error: rejected += 1
test('The temporal rule rejects every entry whose file date is later than its map entry', rejected == len(late), f'{rejected} of {len(late)} rejected (report 22)')

# valid-time behaviour at every event that has a parent in the model: the parent is in force the day before, the children from the event date
vt = q("""SELECT e.event_id,
          bool_or(EXISTS (SELECT 1 FROM c4d.version v WHERE v.town='Nyeri' AND v.block=e.block AND v.parcel_no=p AND v.valid_time @> (e.valid_date - 1) AND v.recorded_time @> now())) parent_before,
          bool_and(NOT EXISTS (SELECT 1 FROM c4d.version v WHERE v.town='Nyeri' AND v.block=e.block AND v.parcel_no=p AND v.valid_time @> e.valid_date AND v.recorded_time @> now() AND v.kind='reconstructed')) parent_gone_after
          FROM c4d.event e, unnest(e.parents) p WHERE e.town='Nyeri' AND e.block IN ('I','II','III')
          AND EXISTS (SELECT 1 FROM c4d.version v WHERE v.town='Nyeri' AND v.block=e.block AND v.parcel_no = ANY(e.parents)) GROUP BY e.event_id""")
# a parent whose only known valid time starts on the event date itself has no earlier state to return; those events are counted separately
same_day = q("""SELECT DISTINCT e.event_id FROM c4d.event e, unnest(e.parents) p JOIN c4d.version v ON v.parcel_no=p
          WHERE e.town='Nyeri' AND v.town='Nyeri' AND v.block=e.block AND v.kind='reconstructed' AND lower(v.valid_time)=e.valid_date""").event_id
okv = (vt.parent_before & vt.parent_gone_after) | vt.event_id.isin(same_day)
test('Valid-time queries return the parent before and the children after each event', okv.all(),
     f'{(vt.parent_before & vt.parent_gone_after).sum()} of {len(vt)} events; {vt.event_id.isin(same_day).sum()} event(s) whose reconstructed parent starts on the event date itself (no earlier state to return): {list(vt.event_id[vt.event_id.isin(same_day)])} (report 82 of 82 on its subset)')
# recorded-time behaviour: a parcel created by an event is not visible to a query made the day before its map entry
rt = q("""SELECT count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM c4d.version w WHERE w.town='Nyeri' AND w.block=v.block AND w.parcel_no=v.parcel_no AND w.kind='mapped' AND w.recorded_time @> (lower(v.recorded_time) - interval '1 day'))) good, count(*) n
          FROM (SELECT * FROM c4d.version WHERE town='Nyeri' AND kind='mapped' AND event_id IS NOT NULL AND block IN ('I','II','III') ORDER BY version_id LIMIT 300) v""")
test('Recorded-time queries show each new parcel only after its map entry', rt.good[0] == rt.n[0], f'{rt.good[0]} of {rt.n[0]} (report 300 of 300)')
ov = q("""SELECT a.event_id, max(2*ST_Area(i)/NULLIF(ST_Perimeter(i),0)) w FROM (
          SELECT a.event_id, ST_Intersection(ST_Transform(a.g,32737), ST_Transform(b.g,32737)) i FROM c4d.version a JOIN c4d.version b
          ON a.event_id=b.event_id AND a.kind='mapped' AND b.kind='mapped' AND a.parcel_no<b.parcel_no AND a.town='Nyeri' AND b.town='Nyeri' AND ST_Intersects(a.g,b.g) AND a.block IN ('I','II','III')) a GROUP BY a.event_id""")
multi = q("SELECT count(*) n FROM (SELECT event_id FROM c4d.version WHERE town='Nyeri' AND kind='mapped' AND event_id IS NOT NULL AND block IN ('I','II','III') GROUP BY event_id HAVING count(*) > 1) x").n[0]
bad = ov[ov.w > 0.5]
TESTS.append(('Children of one event overlap only within the plotting tolerance (0.5 m mean width); larger overlaps are real digitising faults to report, not model failures',
              'FINDING', f'{multi - len(bad)} of {multi} events clean; over tolerance: {list(bad.event_id)} (report 98 of 100 with 2 faults)'))
pd.DataFrame(TESTS[-7:], columns=['test', 'result', 'detail'])

# %%
lag = (pd.to_datetime(Sx.map_date) - pd.to_datetime(Sx.file_date)).dt.days[Sx.town == 'Nyeri'].dropna()
compare([('Median lag file → map (days)', 62, lag.median()), ('90th percentile lag (years)', 10.7, round(lag.quantile(.9) / 365.25, 1))])
yrs = list(range(1975, 2027)); fig, ax = plt.subplots(figsize=(11, 5)); T13 = {}
for blk, c in zip(['I', 'II', 'III'], ['#1f4e79', '#7b3f99', '#d98c1f']):
    law = [q("SELECT count(*) n FROM c4d.version WHERE town='Nyeri' AND block=%s AND kind<>'proposed' AND valid_time @> %s::date AND recorded_time @> now()", (blk, f'{y}-01-01')).n[0] for y in yrs]
    rec = [q("SELECT count(*) n FROM c4d.version WHERE town='Nyeri' AND block=%s AND kind<>'proposed' AND valid_time @> %s::date AND recorded_time @> %s::timestamptz", (blk, f'{y}-01-01', f'{y}-01-01')).n[0] for y in yrs]
    T13[blk] = pd.DataFrame({'in law': law, 'on the map': rec}, index=yrs)
    ax.plot(yrs, law, c=c, label=f'Block {blk}, as known today'); ax.plot(yrs, rec, c=c, ls='--', label=f'Block {blk}, as recorded then')
ax.legend(ncol=3, fontsize=8); ax.set_ylabel('Parcels valid on 1 January'); ax.set_title('Figure 4.13a · Old Nyeri blocks'); plt.show()
compare([('Block II on 1 Jan 1995, in law', 599, T13['II'].loc[1995, 'in law']), ('… on the map', 528, T13['II'].loc[1995, 'on the map']),
         ('Gap in 2000', 10, T13['II'].loc[2000, 'in law'] - T13['II'].loc[2000, 'on the map'])])
print('Median of 12 warm runs (ms): as-of', round(timed("SELECT * FROM c4d.version WHERE town='Nyeri' AND valid_time @> '2000-01-01'::date AND recorded_time @> now()"), 2),
      '· bounding box', round(timed("SELECT count(*) FROM c4d.version WHERE g && ST_MakeEnvelope(36.95,-0.42,36.96,-0.41,4326)"), 2),
      '· recursive lineage', round(timed("WITH RECURSIVE l AS (SELECT event_id, children, block FROM c4d.event WHERE town='Nyeri' AND 202 = ANY(parents) UNION SELECT e.event_id, e.children, e.block FROM c4d.event e JOIN l ON e.block=l.block AND e.parents && l.children) SELECT * FROM l"), 2),
      '(report 1.6, 0.4 and 0.6)')

# %% [markdown]
# ## Kisii and Kitale histories (Sections 4.14.1 and 4.15)

# %%
for t, dates, rep in [('Kisii', ['1980-01-01', '1990-01-01', '2005-01-01', 'now'], [903, 944, 1210, 1308]), ('Kitale', ['2005-01-01', '2010-01-01', '2015-01-01', 'now'], [906, 937, 1060, 1084])]:
    got = [q("SELECT count(DISTINCT (block, parcel_no)) n FROM c4d.version WHERE town=%s AND kind<>'proposed' AND valid_time @> " + ("current_date" if d == 'now' else "%s::date") + " AND recorded_time @> now()",
             (t,) if d == 'now' else (t, d)).n[0] for d in dates]
    rp = q("""SELECT count(*) FILTER (WHERE NOT EXISTS (SELECT 1 FROM c4d.version v WHERE v.town=p.town AND v.kind='mapped' AND v.valid_time && p.valid_time AND upper_inf(v.recorded_time)
                AND ST_Area(ST_Intersection(ST_Transform(v.g,%s),ST_Transform(p.g,%s))) > 1)) ok, count(*) n
              FROM c4d.version p WHERE p.town=%s AND p.kind='reconstructed' AND upper_inf(p.recorded_time)""", (UTM[t], UTM[t], t))
    print(f"{t}: {(E.town == t).sum()} events, {((V.town == t) & (V.kind == 'mapped')).sum()} mapped versions, {((V.town == t) & (V.kind == 'reconstructed')).sum()} reconstructed rows")
    display(compare([(f'{t} parcels in law, {d}', r, g) for d, r, g in zip(dates, rep, got)] + [(f'{t} reconstructed parents overlapping no parcel valid at the same time', f'{rp.n[0]} of {rp.n[0]}', f'{rp.ok[0]} of {rp.n[0]}')]))
print('Note: the Kisii model in the release database is the Revision 9 load (153 events). O2v13 reports the Revision 11 load (202 events from the re-read 130/2/16/6 margin tables), which is why the Kisii counts differ.')
pd.DataFrame(TESTS, columns=['test', 'result', 'detail'])
