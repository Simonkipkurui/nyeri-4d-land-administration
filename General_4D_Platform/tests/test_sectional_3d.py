"""Checks for addition 14: sectional plans as 3D legal spaces (LADM Part 2, Sectional Properties Act 2020).

The fixture is a demonstration building drawn with PostGIS inside a real Nyeri parcel in force today: a common ground floor and
two units on each of two upper floors. It is not a real sectional plan. Needs O3_TEST_URL, O3_TEST_ADMIN_PW and O3_TEST_DSN.
Everything lodged is marked 'test'; the two test accounts are disabled at the end.
"""
import os, sys, json, copy, secrets
import requests, psycopg

B = os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8000'); ADMIN_PW = os.environ['O3_TEST_ADMIN_PW']; DSN = os.environ['O3_TEST_DSN']
ok, bad = [], []
def check(name, cond, info=''):
    (ok if cond else bad).append(name); print(('PASS ' if cond else 'FAIL ') + name + (f'  [{info}]' if info and not cond else ''))
def login(user, pw):
    r = requests.post(B + '/api/auth/login', json=dict(username=user, password=pw), timeout=30); r.raise_for_status()
    return {'Authorization': 'Bearer ' + r.json()['access_token']}
def api(h, method, path, **kw): return requests.request(method, B + path, headers=h, timeout=60, **kw)

admin = login('admin', ADMIN_PW); tag = secrets.token_hex(3); pw = 'Test' + secrets.token_hex(6) + '9'; ids = {}
for role in ('surveyor', 'citizen'):
    ids[role] = api(admin, 'POST', '/api/admin/users', json=dict(username=f't3_{role}_{tag}', display_name=f'Test {role}', email=f't3_{role}_{tag}@example.invalid', role=role, password=pw)).json()['user_id']
sur, cit = login(f't3_surveyor_{tag}', pw), login(f't3_citizen_{tag}', pw)

with psycopg.connect(DSN) as c:
    fid, fc = c.execute("""
      WITH p AS (SELECT 'P-NY-' || block || '-' || parcel_no fid, ST_Transform(ST_GeometryN(g, 1), 21037) g FROM cadastre.la_spatialunit_version
                 WHERE town = 'Nyeri' AND kind = 'mapped' AND upper_inf(valid_time) AND upper_inf(recorded_time) AND ST_NumGeometries(g) = 1
                   AND ST_Area(ST_Transform(g, 32737)) BETWEEN 600 AND 3000 AND EXISTS (SELECT 1 FROM gaz.feature f WHERE f.feature_id = 'P-NY-' || block || '-' || parcel_no)
                 ORDER BY version_id LIMIT 1),
           b AS (SELECT fid, ST_Buffer(g, -2, 'join=mitre') fp FROM p),
           c AS (SELECT fid, fp, ST_SetSRID(ST_MakeLine(ST_MakePoint(ST_X(ST_Centroid(fp)), ST_YMin(fp) - 5), ST_MakePoint(ST_X(ST_Centroid(fp)), ST_YMax(fp) + 5)), 21037) l FROM b),
           h AS (SELECT c.fid, d.path[1] i, d.geom FROM c, ST_Dump(ST_Split(c.fp, c.l)) d),
           parts AS (SELECT fid, 'Common ground floor' label, 0 lvl, 0.0 zf, 2.8 zc, 'common' kind, fp geom FROM b
                     UNION ALL SELECT h.fid, 'Unit ' || l.lvl || CASE h.i WHEN 1 THEN 'A' ELSE 'B' END, l.lvl, l.lvl * 3.0, l.lvl * 3.0 + 2.8, 'unit', h.geom FROM h CROSS JOIN (VALUES (1), (2)) l(lvl))
      SELECT min(fid), json_build_object('type', 'FeatureCollection', 'crs', json_build_object('type', 'name', 'properties', json_build_object('name', 'urn:ogc:def:crs:EPSG::21037')),
             'features', json_agg(json_build_object('type', 'Feature', 'geometry', ST_AsGeoJSON(geom, 3)::json, 'properties', json_build_object(
               'label', label, 'level', lvl, 'z_floor', zf, 'z_ceiling', zc, 'kind', kind,
               'floor_area_m2', round(ST_Area(ST_Transform(ST_Transform(geom, 4326), 32737))::numeric, 1))) ORDER BY lvl, label))
      FROM parts""").fetchone()
print('demo building on', fid, len(fc['features']), 'parts')
body = lambda f, **k: dict(dict(town='Nyeri', plan_type='sectional', format='geojson', content=json.dumps(f), parents=[fid], plan_no='TEST-SP-' + tag, test=True), **k)
items = lambda r: r.json().get('items', [])
has = lambda r, chk, lvl: any(i['check'] == chk and i['level'] == lvl for i in items(r))

r = api(cit, 'POST', '/api/lodgements/check', json=body(fc)); check('citizens cannot check sectional plans', r.status_code == 403)
r = api(sur, 'POST', '/api/lodgements/check', json=body(fc)); rep = r.json()
check('demo sectional plan is not failed', r.status_code == 200 and rep['result'] in ('pass', 'warn'), json.dumps([i for i in rep.get('items', []) if i['level'] == 'fail'])[:400])
check('no 3D overlap between stacked units', has(r, '3D overlap', 'pass'))
check('units lie within the parcel', has(r, 'containment', 'pass'))
check('heights and levels pass', has(r, 'heights', 'pass') and has(r, 'levels', 'pass'))
check('4 units and 1 common part counted', any(i['check'] == 'units' and '4 unit(s) and 1 common' in i['message'] for i in items(r)))
check('geo-reference reported', has(r, 'geo-reference', 'pass'))
check('report keeps heights', all(p['z_ceiling'] > p['z_floor'] for p in rep['parcels']) and rep['height_datum'] == 'ground')
check('geometry carries 3D properties', all('z_floor' in f['properties'] for f in rep['geometry']['features']))

# a unit pushed down 0.8 m into the floor below
clash = copy.deepcopy(fc); u2a = next(f for f in clash['features'] if f['properties']['label'] == 'Unit 2A'); u2a['properties']['z_floor'] = 5.0; u2a['properties']['z_ceiling'] = 7.8
r = api(sur, 'POST', '/api/lodgements/check', json=body(clash)); check('units sharing space fail the 3D check', has(r, '3D overlap', 'fail') and r.json()['result'] == 'fail')
check('the shared volume is reported in m³', any(i['check'] == '3D overlap' and i['value'] and i['value'] > 1 for i in items(r)))
# a unit with its ceiling below its floor, and one without heights
bad_h = copy.deepcopy(fc); bad_h['features'][1]['properties'].update(z_floor=6.0, z_ceiling=5.0); bad_h['features'][2]['properties'].pop('z_floor'); bad_h['features'][2]['properties'].pop('z_ceiling')
r = api(sur, 'POST', '/api/lodgements/check', json=body(bad_h)); check('missing or inverted heights fail', has(r, 'heights', 'fail') and r.json()['result'] == 'fail')
# a unit outside the parcel
out = copy.deepcopy(fc); ring = out['features'][1]['geometry']['coordinates'][0][0] if out['features'][1]['geometry']['type'] == 'MultiPolygon' else out['features'][1]['geometry']['coordinates'][0]
for pt in ring: pt[0] += 60
r = api(sur, 'POST', '/api/lodgements/check', json=body(out)); check('a unit outside the parcel fails containment', has(r, 'containment', 'fail'))
# no parent / LandXML refused
r = api(sur, 'POST', '/api/lodgements/check', json=body(fc, parents=[])); check('a sectional plan must name its parcel', r.json()['result'] == 'fail')
r = api(sur, 'POST', '/api/lodgements/check', json=body(fc, format='landxml')); check('sectional plans must be GeoJSON', r.status_code == 422)

# lodge as test; units listed for staff, not for citizens until approved
r = api(sur, 'POST', '/api/lodgements', json=body(fc)); L = r.json(); check('sectional plan lodged as test', r.status_code == 201 and L['status'] == 'test', r.text[:200])
d = api(sur, 'GET', f"/api/lodgements/{L['lodgement_id']}").json(); check('lodgement keeps the 3D units', len(d['geometry']['features']) == 5 and d['height_datum'] == 'ground')
check('stored units have levels and heights', all(f['properties']['level'] is not None and f['properties']['z_ceiling'] > f['properties']['z_floor'] for f in d['geometry']['features']))
r = api(cit, 'GET', f'/api/parcels/{fid}/units3d'); check('citizens do not see unapproved sectional plans', r.status_code == 200 and all(p['status'] == 'approved' for p in r.json()['plans']))
api(sur, 'POST', f"/api/lodgements/{L['lodgement_id']}/withdraw", json=dict(note='test over'))

for i in ids.values(): api(admin, 'POST', f'/api/admin/users/{i}', json=dict(active=False))
print(f'\n{len(ok)} passed, {len(bad)} failed'); sys.exit(1 if bad else 0)
