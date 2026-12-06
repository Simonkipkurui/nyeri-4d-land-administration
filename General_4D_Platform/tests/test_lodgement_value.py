"""Checks for addition 12 (survey plan lodgement with automatic checks) and addition 13 (land value records, ISO 19152-4).

Fixtures (a real parcel split into two, a LandXML plan) are made with PostGIS from the platform database, so the script needs
O3_TEST_DSN (a read-only connection is enough) besides O3_TEST_URL and O3_TEST_ADMIN_PW. Everything it creates is marked
'test' (lodgements, values, prices) except two test accounts, which it disables at the end.
"""
import os, sys, json, secrets, datetime as dt
import requests, psycopg

B = os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8000'); ADMIN_PW = os.environ['O3_TEST_ADMIN_PW']; DSN = os.environ['O3_TEST_DSN']
ok, bad = [], []
def check(name, cond, info=''):
    (ok if cond else bad).append(name); print(('PASS ' if cond else 'FAIL ') + name + (f'  [{info}]' if info and not cond else ''))

def login(user, pw):
    r = requests.post(B + '/api/auth/login', json=dict(username=user, password=pw), timeout=30); r.raise_for_status()
    return {'Authorization': 'Bearer ' + r.json()['access_token']}
def api(h, method, path, **kw): return requests.request(method, B + path, headers=h, timeout=60, **kw)

admin = login('admin', ADMIN_PW); tag = secrets.token_hex(3); pw = 'Test' + secrets.token_hex(6) + '9'
ids = {}
for role in ('surveyor', 'registrar', 'citizen'):
    r = api(admin, 'POST', '/api/admin/users', json=dict(username=f't_{role}_{tag}', display_name=f'Test {role}', email=f't_{role}_{tag}@example.invalid', role=role, password=pw))
    ids[role] = r.json()['user_id']
sur, reg, cit = (login(f't_{r}_{tag}', pw) for r in ('surveyor', 'registrar', 'citizen'))

# ---------- fixtures from the cadastre: a Nyeri parcel in force today, cut in two along its centroid ----------
with psycopg.connect(DSN) as c:
    fid, area, halves, lxml_ring = c.execute("""
      WITH p AS (SELECT 'P-NY-' || block || '-' || parcel_no fid, ST_Transform(g, 21037) g FROM cadastre.la_spatialunit_version
                 WHERE town = 'Nyeri' AND kind = 'mapped' AND upper_inf(valid_time) AND upper_inf(recorded_time) AND ST_NumGeometries(g) = 1
                   AND ST_Area(ST_Transform(g, 32737)) BETWEEN 800 AND 3000 AND EXISTS (SELECT 1 FROM gaz.feature f WHERE f.feature_id = 'P-NY-' || block || '-' || parcel_no)
                 ORDER BY version_id LIMIT 1),
           cut AS (SELECT fid, g, ST_SetSRID(ST_MakeLine(ST_MakePoint(ST_X(ST_Centroid(g)), ST_YMin(g) - 10), ST_MakePoint(ST_X(ST_Centroid(g)), ST_YMax(g) + 10)), 21037) l FROM p)
      SELECT fid, ST_Area(ST_Transform(ST_Transform(g, 4326), 32737)),
             (SELECT json_agg(ST_AsGeoJSON(d.geom, 4)::json) FROM ST_Dump(ST_Split(ST_GeometryN(g, 1), l)) d),
             (SELECT json_agg(json_build_array(ST_X(pt.geom), ST_Y(pt.geom))) FROM ST_DumpPoints(ST_ExteriorRing(ST_GeometryN(g, 1))) pt)
      FROM cut""").fetchone()
    a_h = [c.execute('SELECT ST_Area(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%s), 21037), 32737))', [json.dumps(h)]).fetchone()[0] for h in halves]
print('fixture parcel', fid, round(area, 1), 'm², halves', [round(a, 1) for a in a_h])
FC = lambda feats: json.dumps(dict(type='FeatureCollection', crs=dict(type='name', properties=dict(name='urn:ogc:def:crs:EPSG::21037')), features=feats))
feat = lambda g, label, area: dict(type='Feature', geometry=g, properties=dict(label=label, area_m2=round(area, 1)))
sub = FC([feat(h, f'{fid}/A{i + 1}', a) for i, (h, a) in enumerate(zip(halves, a_h))])
today = dt.date.today().isoformat()
body = lambda content, **k: dict(dict(town='Nyeri', plan_type='subdivision', format='geojson', content=content, parents=[fid], plan_no='TEST-' + tag, test=True), **k)

# ---------- 12 plan checks ----------
r = api(cit, 'POST', '/api/lodgements/check', json=body(sub)); check('every signed-in user can check a plan', r.status_code == 200, r.status_code)
r = api(cit, 'POST', '/api/lodgements', json=body(sub)); check('citizens cannot lodge plans', r.status_code == 403, r.status_code)
r = api(sur, 'POST', '/api/lodgements/check', json=body(sub)); rep = r.json()
check('exact subdivision is not failed', r.status_code == 200 and rep['result'] in ('pass', 'warn'), json.dumps([i for i in rep.get('items', []) if i['level'] == 'fail'])[:400])
check('coverage passes for an exact split', any(i['check'] == 'coverage' and i['level'] == 'pass' for i in rep['items']))
check('parent found in force', any(i['check'] == 'parents' and i['level'] == 'pass' for i in rep['items']))
check('closure passes', any(i['check'] == 'closure' and i['level'] == 'pass' for i in rep['items']))
check('areas computed in metres', abs(sum(p['computed_area_m2'] for p in rep['parcels']) - area) < 1.0, [p['computed_area_m2'] for p in rep['parcels']])
check('geometry returned in WGS 84', rep['geometry']['type'] == 'FeatureCollection' and len(rep['geometry']['features']) == 2)

# a plan that leaves part of the parent out
small = json.loads(sub); ring = small['features'][0]['geometry']['coordinates'][0]
cx = sum(p[0] for p in ring[:-1]) / (len(ring) - 1); cy = sum(p[1] for p in ring[:-1]) / (len(ring) - 1)
small['features'][0]['geometry']['coordinates'][0] = [[cx + (x - cx) * 0.8, cy + (y - cy) * 0.8] for x, y in ring]
r = api(sur, 'POST', '/api/lodgements/check', json=body(json.dumps(small))); rep2 = r.json()
check('gap against the parent fails coverage', rep2['result'] == 'fail' and any(i['check'] == 'coverage' and i['level'] == 'fail' for i in rep2['items']))
check('stated area mismatch is reported', any(i['check'] == 'area' and i['level'] == 'warn' for i in rep2['items']))

# a new grant over existing parcels
r = api(sur, 'POST', '/api/lodgements/check', json=body(sub, plan_type='new_grant', parents=[])); rep3 = r.json()
check('new grant over a registered parcel fails overlap', any(i['check'] == 'overlap' and i['level'] == 'fail' for i in rep3['items']))

# a parent that is not a parcel id / missing parents
r = api(sur, 'POST', '/api/lodgements/check', json=body(sub, parents=['P-NY-M11-999999'])); rep4 = r.json()
check('unknown parent fails', any(i['check'] == 'parents' and i['level'] == 'fail' for i in rep4['items']))
r = api(sur, 'POST', '/api/lodgements/check', json=body(sub, parents=[])); check('subdivision without parents fails', r.json()['result'] == 'fail')

# overlapping children
dup = json.loads(sub); dup['features'][1] = dup['features'][0] | dict(properties=dict(label='dup', area_m2=a_h[0]))
r = api(sur, 'POST', '/api/lodgements/check', json=body(json.dumps(dup))); check('children that overlap each other fail', any(i['check'] == 'internal overlap' and i['level'] == 'fail' for i in r.json()['items']))

# LandXML: the parent as one parcel (a resurvey), first closed, then with a 0.4 m misclosure
def landxml(ring, shift=0.0):
    pts = ''.join(f'<CgPoint name="{i}">{y:.3f} {x:.3f}</CgPoint>' for i, (x, y) in enumerate(ring[:-1], 1))
    n = len(ring) - 1; segs = ''.join(f'<Line><Start pntRef="{i}"/><End pntRef="{i % n + 1}"/></Line>' for i in range(1, n + 1))
    if shift: segs = segs.rsplit('<Line>', 1)[0] + f'<Line><Start pntRef="{n}"/><End>{ring[0][1] + shift:.3f} {ring[0][0]:.3f}</End></Line>'
    return (f'<?xml version="1.0"?><LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" version="1.2"><Units><Metric linearUnit="meter" areaUnit="squareMeter"/></Units>'
            f'<CoordinateSystem epsgCode="21037"/><CgPoints>{pts}</CgPoints><Parcels><Parcel name="{fid}" area="{area:.1f}"><CoordGeom>{segs}</CoordGeom></Parcel></Parcels></LandXML>')
r = api(sur, 'POST', '/api/lodgements/check', json=body(landxml(lxml_ring), format='landxml', plan_type='resurvey')); rep5 = r.json()
check('LandXML resurvey read and not failed', r.status_code == 200 and rep5['result'] in ('pass', 'warn'), r.text[:300])
r = api(sur, 'POST', '/api/lodgements/check', json=body(landxml(lxml_ring, shift=0.4), format='landxml', plan_type='resurvey')); rep6 = r.json()
check('LandXML misclosure fails closure', any(i['check'] == 'closure' and i['level'] == 'fail' and 0.35 < i['value'] < 0.45 for i in rep6['items']), json.dumps(rep6.get('items', []))[:300])

# lodging
r = api(sur, 'POST', '/api/lodgements', json=body(json.dumps(small))); check('a failing plan cannot be lodged', r.status_code == 422)
r = api(sur, 'POST', '/api/lodgements', json=body(sub)); L = r.json(); check('plan lodged as test', r.status_code == 201 and L['ref'].startswith('PL-NY-') and L['status'] == 'test', r.text[:200])
lid = L['lodgement_id']
check('surveyor sees own lodgement', any(x['lodgement_id'] == lid for x in api(sur, 'GET', '/api/lodgements').json()))
d = api(reg, 'GET', f'/api/lodgements/{lid}').json(); check('registrar reads lodgement with geometry and events', len(d['geometry']['features']) == 2 and d['events'][0]['action'] == 'lodge')
r = api(sur, 'POST', f'/api/lodgements/{lid}/decide', json=dict(decision='approved', note='x' * 5)); check('surveyor cannot decide', r.status_code == 403)
r = api(reg, 'POST', f'/api/lodgements/{lid}/decide', json=dict(decision='approved', note='examined in test')); check('test lodgement cannot be decided', r.status_code == 409)
r = api(sur, 'POST', f'/api/lodgements/{lid}/withdraw', json=dict(note='test over')); check('surveyor withdraws own test lodgement, which stays a test', r.json().get('status') == 'test')

# ---------- 13 land values ----------
v1 = dict(feature_id=fid, value_type='market', amount_kes=4_500_000, basis='whole_parcel', valuation_date='2020-06-30', method='comparable_sales', source_ref=f'TEST valuation report {tag}', test=True)
r = api(sur, 'POST', '/api/values', json=v1); check('surveyors cannot record values', r.status_code == 403)
r = api(reg, 'POST', '/api/values', json=dict(v1, valuation_date='2999-01-01')); check('future value date refused', r.status_code == 422)
r = api(reg, 'POST', '/api/values', json=dict(v1, test=False)); va = r.json(); check('registrar records a value', r.status_code == 201 and va['per_m2_kes'] > 0, r.text[:200])
r = api(reg, 'POST', '/api/values', json=dict(v1, amount_kes=6_000_000, valuation_date='2024-06-30', test=False)); vb = r.json()
r = api(reg, 'POST', '/api/prices', json=dict(feature_id=fid, transaction_type='sale', price_kes=5_200_000, transaction_date='2022-03-15', source_ref=f'TEST transfer {tag}')); pr = r.json()
check('registrar records a price', r.status_code == 201)
pv = api(cit, 'GET', f'/api/parcels/{fid}/values?on=2023-01-01').json()
check('value in force on 2023 is the 2020 value', pv['in_force'].get('market') == va['valuation_id'], pv['in_force'])
check('citizen does not see prices', pv['transaction_prices'] is None and pv['transaction_count'] >= 1)
pv = api(reg, 'GET', f'/api/parcels/{fid}/values?on={today}').json()
check('value in force today is the 2024 value', pv['in_force'].get('market') == vb['valuation_id'])
check('registrar sees prices', any(p['price_id'] == pr['price_id'] for p in pv['transaction_prices']))
st = api(reg, 'GET', '/api/values/statistics?town=Nyeri').json(); check('sales statistics per block', st['sales'] >= 1 and st['blocks'][0]['median_per_m2_kes'] > 0)
r = api(reg, 'POST', f"/api/values/{vb['valuation_id']}/withdraw", json=dict(note='entered in test')); check('value withdrawn', r.json().get('history_kept') is True)
pv = api(reg, 'GET', f'/api/parcels/{fid}/values?on={today}').json(); check('withdrawn value gone now', all(v['valuation_id'] != vb['valuation_id'] for v in pv['valuations']))
yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
pv = api(reg, 'GET', f'/api/parcels/{fid}/values?on={today}&known={yesterday}').json()
check('as recorded yesterday, the values entered today are not known', all(v['valuation_id'] not in (va['valuation_id'], vb['valuation_id']) for v in pv['valuations']))

# ---------- clean-up: test values are marked test; accounts disabled ----------
with psycopg.connect(DSN) as c:
    try:
        c.execute("UPDATE ladm.vm_valuation SET status='test' WHERE source_ref LIKE %s", [f'TEST%{tag}']); c.execute("UPDATE ladm.vm_transactionprice SET status='test' WHERE source_ref LIKE %s", [f'TEST%{tag}'])
    except psycopg.Error as e: print('note: could not mark test values (read-only DSN):', e)
for i in ids.values(): api(admin, 'POST', f'/api/admin/users/{i}', json=dict(active=False))
print(f'\n{len(ok)} passed, {len(bad)} failed'); sys.exit(1 if bad else 0)
