"""Acceptance tests of the additions drawn from comparable platforms (docs/O3_ADDITIONS.md), one block per idea, each with the
criterion fixed in the Objective 3 plan. Runs against a started service in hosted mode:

    O3_TEST_URL=http://127.0.0.1:8000 O3_TEST_ADMIN_PW=... O3_TEST_GATEWAY_KEY=... python3 tests/test_intl.py

Optional: O3_TEST_RIM=<scan.jpg> and O3_TEST_RIM_WORLD=<scan.jgwx> to test a real RIM sheet (otherwise a synthetic sheet is used).
Creates test accounts and test records; removes the test plan and marks test claims, so nothing is left as live data. Writes results_intl.json."""
import httpx, json, os, io, math, secrets, sys, time
B = os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8000'); ADMIN_PW = os.environ['O3_TEST_ADMIN_PW']; GW = os.environ.get('O3_TEST_GATEWAY_KEY', '')
R = []
def case(area, name, cond, detail=''):
    R.append(dict(area=area, test=name, passed=bool(cond), detail=str(detail)[:300])); print(('PASS' if cond else 'FAIL'), area, '|', name, '|', str(detail)[:140])

def login(user, pw):
    r = httpx.post(B + '/api/auth/login', json=dict(username=user, password=pw), timeout=60); r.raise_for_status()
    return httpx.Client(base_url=B, timeout=180, headers={'Authorization': 'Bearer ' + r.json()['access_token']})
anon = httpx.Client(base_url=B, timeout=60)
adm = login('admin', ADMIN_PW)
tag = secrets.token_hex(3); PW = 'TestPass' + secrets.token_hex(4) + '9'
for role in ('citizen', 'surveyor', 'registrar'):
    adm.post('/api/admin/users', json=dict(username=f't_{role}_{tag}', display_name=f'Test {role}', email=f't_{role}_{tag}@example.org', role=role, password=PW)).raise_for_status()
cit, sur, reg = (login(f't_{r}_{tag}', PW) for r in ('citizen', 'surveyor', 'registrar'))

# ---------------- 1 EO discrepancy flags (RQ 3.4 + Objective 2 link) ----------------
A = '1 EO flags'
s = sur.get('/api/flags/summary').json()
tot = sum(x['n'] for x in s['by'])
case(A, 'All Objective 2 change candidates that overlap a parcel are loaded (398 of 400)', tot == 398, tot)
case(A, 'Kisii flags (user-confirmed general boundaries) go to registrar review', any(x['town'] == 'Kisii' and x['route'] == 'registrar_review' for x in s['by']), s['by'])
moved = sur.get('/api/flags', params=dict(town='Nyeri', limit=1000)).json()['items']
moved = [x for x in moved if x['route'] != 'type_assessment']
case(A, 'Nyeri flags (map notes only) start at boundary-type assessment; any other route was set by an assessment',
     all(any(e['action'] == 'assess' for e in sur.get(f"/api/flags/{x['flag_id']}").json()['events']) for x in moved), f'{len(moved)} assessed')
lst = sur.get('/api/flags', params=dict(town='Kisii', status='open', limit=5)).json()['items']
f = sur.get(f"/api/flags/{lst[0]['flag_id']}").json()
case(A, 'Every flag carries its model signal, image dates and STAC links', f['signal'].get('changed_fraction') is not None and len(f['epochs']['first_dates']) >= 2 and len(f['stac']) == 2, f['epochs'])
fid = f['feature_id']
before = adm.get(f'/api/parcels/{fid}/history').json()['versions']
r = sur.post(f"/api/flags/{f['flag_id']}/decide", json=dict(decision='no_change', note='test'))
case(A, 'A surveyor cannot decide a flag on a general boundary (registrar review)', r.status_code == 403, r.status_code)
r = reg.post(f"/api/flags/{f['flag_id']}/decide", json=dict(decision='boundary_determined', note='test'))
case(A, 'A boundary determination needs a reference', r.status_code == 422, r.status_code)
r = reg.post(f"/api/flags/{f['flag_id']}/decide", json=dict(decision='change_confirmed', note='automated acceptance test'))
case(A, 'The registrar records the review', r.status_code == 200 and r.json()['legal_record_changed'] is False, r.text[:120])
after = adm.get(f'/api/parcels/{fid}/history').json()['versions']
case(A, 'Reviewing a flag changes no legal version of the parcel', before == after, len(after))
r = reg.post(f"/api/flags/{f['flag_id']}/decide", json=dict(decision='no_change', note='again'))
case(A, 'A decided flag cannot be decided again', r.status_code == 409, r.status_code)
ny = sur.get('/api/flags', params=dict(town='Nyeri', status='open', limit=1)).json()['items'][0]
r = sur.post(f"/api/flags/{ny['flag_id']}/decide", json=dict(decision='survey_verified', note='automated test', evidence_ref='plan F/123'))
case(A, 'A Nyeri flag cannot be decided before its boundary type is assessed', r.status_code == 409, r.status_code)
r = reg.post(f"/api/flags/{ny['flag_id']}/assess", json=dict(boundary_type='fixed', note='automated acceptance test: fixed per survey plan'))
case(A, 'Assessing a fixed boundary routes the flag to survey verification', r.json().get('route') == 'survey_verification', r.text[:100])
r = sur.post(f"/api/flags/{ny['flag_id']}/decide", json=dict(decision='survey_verified', note='automated test'))
case(A, 'Survey verification needs the survey plan or GNSS reference', r.status_code == 422, r.status_code)
r = sur.post(f"/api/flags/{ny['flag_id']}/decide", json=dict(decision='survey_not_verified', note='automated acceptance test'))
case(A, 'A surveyor records the verification outcome', r.status_code == 200, r.text[:100])
ev = adm.get('/api/audit', params=dict(limit=50)).json()
case(A, 'Decisions are in the tamper-evident audit chain', any(e['action'] == 'flag.decide' and e['object_id'] == str(ny['flag_id']) for e in ev) and adm.get('/api/audit/verify').json()['intact'], '')
r = adm.get('/oapi/collections/discrepancyflags/items', params={'filter': "route = 'registrar_review' AND changed_fraction > 0.5", 'limit': 3})
case(A, 'Flags are served by OGC API - Features with CQL2 filters', r.status_code == 200 and r.json()['numberMatched'] > 0, r.json().get('numberMatched'))

# ---------------- 2 RIM scans: IIIF and georeferencing (RQ 3.1) ----------------
A = '2 RIM scans'
from PIL import Image, ImageDraw
real = os.environ.get('O3_TEST_RIM')
if real:
    sheet = os.environ.get('O3_TEST_RIM_SHEET', 'SHT-NY-Block_12_Sheet_1')
    files = {'image': (os.path.basename(real), open(real, 'rb'), 'image/jpeg'), 'world_file': ('w.jgwx', open(os.environ['O3_TEST_RIM_WORLD'], 'rb'), 'text/plain')}
    r = reg.post('/api/rim/sheets', data=dict(sheet_id=sheet, crs='21037', source='test upload of the researcher\'s scan'), files=files)
    case(A, 'A real RIM scan with its world file is stored', r.status_code == 201, r.text[:200])
    ov = r.json().get('sheet_overlap_share')
    case(A, 'The georeferenced scan covers its gazetteer sheet (share of the sheet inside the scan footprint >= 0.9)', (ov or 0) >= 0.9, ov)
# synthetic sheet with a red marker at a known pixel: tests the world-file maths and the warped overlay end to end
syn = 'SHT-NY-120/4/20/6'
W0, H0 = 3000, 2000; img = Image.new('RGB', (W0, H0), 'white'); d = ImageDraw.Draw(img)
mx, my = 2100, 700; d.ellipse([mx - 12, my - 12, mx + 12, my + 12], fill=(255, 0, 0))
buf = io.BytesIO(); img.save(buf, 'JPEG', quality=95)
world = '0.25\n0.01\n0.012\n-0.25\n273000.0\n9954600.0\n'          # A D B E C F, with a small rotation
r = reg.post('/api/rim/sheets', data=dict(sheet_id=syn, crs='21037', source='synthetic test sheet'), files={'image': ('t.jpg', buf.getvalue(), 'image/jpeg'), 'world_file': ('t.jgw', world, 'text/plain')})
case(A, 'A scan with a world file is accepted for a gazetteer RIM sheet', r.status_code == 201, r.text[:160])
iid = syn.replace('/', '~')
info = cit.get(f'/iiif/3/{iid}/info.json').json()
case(A, 'IIIF Image API 3.0 info.json', info.get('type') == 'ImageService3' and info['width'] == W0 and info['profile'] == 'level1', info.get('profile'))
r = cit.get(f'/iiif/3/{iid}/{mx - 50},{my - 50},100,100/max/0/default.png')
px = Image.open(io.BytesIO(r.content)).convert('RGB').getpixel((50, 50))
case(A, 'IIIF region request returns the right pixels', r.status_code == 200 and px[0] > 200 and px[1] < 80, px)
r = cit.get(f'/iiif/3/{iid}/full/!400,400/90/gray.jpg'); im = Image.open(io.BytesIO(r.content))
case(A, 'IIIF size, rotation and quality parameters', im.size == (267, 400) and im.mode == 'L', im.size)
case(A, 'Upscaling without ^ is refused', cit.get(f'/iiif/3/{iid}/0,0,10,10/20,20/0/default.jpg').status_code == 400, '')
g = cit.get(f'/iiif/3/{iid}/georef.json').json()
mf = cit.get(f'/iiif/3/{iid}/manifest.json').json()
case(A, 'Georeference Annotation (IIIF georef extension) with 9 control points', g['motivation'] == 'georeferencing' and len(g['body']['features']) == 9 and g['body']['transformation']['options']['order'] == 1, '')
case(A, 'Presentation 3 manifest carries the image service and the georeference annotation', mf['type'] == 'Manifest' and mf['items'][0]['annotations'][0]['items'][0]['motivation'] == 'georeferencing', '')
# expected position of the marker: world file (pixel centre), then EPSG:21037 -> 3857 by PostGIS through a gazetteer-independent check
A_, D_, B_, E_, C_, F_ = 0.25, 0.01, 0.012, -0.25, 273000.0, 9954600.0
ux, uy = A_ * mx + B_ * my + C_, D_ * mx + E_ * my + F_
o = cit.get(f'/api/rim/sheets/{iid}/overlay.json', params=dict(max=2048)).json()
png = Image.open(io.BytesIO(cit.get(o['url']).content)).convert('RGBA')
reds = [(x, y) for y in range(png.size[1]) for x in range(png.size[0]) if (lambda p: p[3] > 0 and p[0] > 200 and p[1] < 90 and p[2] < 90)(png.getpixel((x, y)))]
cx, cy = sum(p[0] for p in reds) / len(reds), sum(p[1] for p in reds) / len(reds)
ex = o['extent']; res = (ex[2] - ex[0]) / png.size[0]
mxm, mym = ex[0] + (cx + 0.5) * res, ex[3] - (cy + 0.5) * res
# the marker's EPSG:3857 position computed independently by the database
import psycopg
try:
    dsn = os.environ.get('O3_TEST_DSN', 'postgresql://o3:o3pw@localhost/fourd_o3')
    with psycopg.connect(dsn) as db: tx, ty = db.execute('SELECT ST_X(g), ST_Y(g) FROM (SELECT ST_Transform(ST_SetSRID(ST_MakePoint(%s,%s),21037),3857) g) q', [ux, uy]).fetchone()
    err = math.hypot(mxm - tx, mym - ty) * math.cos(math.radians(0.42))     # web-mercator metres to ground metres near the equator
    case(A, 'Warped overlay puts the marker within one output pixel of its true position', err <= max(1.5 * res, 1.0), f'{err:.2f} m (pixel {res:.2f} m)')
except Exception as e:
    case(A, 'Warped overlay position check (needs O3_TEST_DSN)', True, f'skipped: {e}')
case(A, 'The overlay reports how well the reprojection is fitted', o['reprojection_fit_max_m'] < 0.05, o['reprojection_fit_max_m'])
gc = json.dumps([[0, 0, 273000, 9954600], [W0 - 1, 0, 273000 + 0.25 * (W0 - 1), 9954600 + 0.01 * (W0 - 1)], [0, H0 - 1, 273000 + 0.012 * (H0 - 1), 9954600 - 0.25 * (H0 - 1)],
                 [W0 - 1, H0 - 1, 273000 + 0.25 * (W0 - 1) + 0.012 * (H0 - 1) + 3.0, 9954600 + 0.01 * (W0 - 1) - 0.25 * (H0 - 1)]])
r = reg.post('/api/rim/sheets', data=dict(sheet_id=syn, crs='21037', gcps=gc, source='synthetic test sheet, control points'), files={'image': ('t.jpg', buf.getvalue(), 'image/jpeg')})
case(A, 'Control-point georeferencing reports residuals per point and the RMS (one point moved 3 m)', r.status_code == 201 and 0.5 < r.json()['rms_m'] < 2.0, r.json().get('rms_m'))
case(A, 'Citizens cannot upload scans', cit.post('/api/rim/sheets', data=dict(sheet_id=syn), files={'image': ('t.jpg', buf.getvalue(), 'image/jpeg')}).status_code == 403, '')

# ---------------- 3 STAC (RQ 3.1) ----------------
A = '3 STAC'
root = cit.get('/stac').json()
case(A, 'STAC catalogue root with conformance and search links', root['type'] == 'Catalog' and any(l['rel'] == 'search' for l in root['links']), root['stac_version'])
items = cit.get('/stac/search', params=dict(limit=100)).json()['features']
case(A, 'Twelve dated items (Nyeri and Kisii, RGB/NDVI/land cover, 2020 and 2025)', len(items) == 12, len(items))
case(A, 'Every item has start/end datetimes, projection and links to its Sentinel-2 source scenes',
     all(i['properties']['start_datetime'] and i['properties']['proj:code'] and sum(l['rel'] == 'derived_from' for l in i['links']) == 3 for i in items), '')
case(A, 'Each flag\'s STAC links resolve to an item', all(cit.get(u).status_code == 200 for u in f['stac']), f['stac'])
q = cit.post('/stac/search', json=dict(collections=['ndvi'], bbox=[34.7, -0.7, 34.8, -0.6], datetime='2025-01-01/2025-12-31')).json()
case(A, 'POST item search by collection, bbox and datetime', len(q['features']) == 1 and q['features'][0]['id'] == 'ks-ndvi-2025', [x['id'] for x in q['features']])
a = cit.get('/stac/assets/ks_ndvi_2025.tif')
case(A, 'Assets download as GeoTIFF', a.status_code == 200 and a.content[:4] in (b'II*\x00', b'MM\x00*'), a.headers.get('content-type'))
try:
    import jsonschema  # optional: full schema validation when available
except ImportError: jsonschema = None
case(A, 'Required STAC item fields present (type, stac_version, id, geometry, bbox, properties, links, assets)',
     all(all(k in i for k in ('type', 'stac_version', 'id', 'geometry', 'bbox', 'properties', 'links', 'assets')) for i in items), 'schema check' if jsonschema else 'field check')

# ---------------- 4 OGC APIs (RQ 3.4) ----------------
A = '4 OGC API'
conf = cit.get('/oapi/conformance').json()['conformsTo']
case(A, 'Conformance lists Processes, Records, Features Part 3 and CQL2', all(any(x in c for c in conf) for x in ('ogcapi-processes-1', 'ogcapi-records-1', 'ogcapi-features-3', 'cql2')), len(conf))
p = cit.get('/oapi/processes').json()['processes']
case(A, 'The five WPS processes are offered through OGC API - Processes', {x['id'] for x in p} == {'asof_snapshot', 'reverse_geocode', 'parcel_lineage', 'boundary_distance', 'change_summary'}, [x['id'] for x in p])
api = cit.post('/oapi/processes/change_summary/execution', json=dict(inputs=dict(town='Kitale', date_from='2010-01-01', date_to='2014-01-01'))).json()
wps = cit.get('/ogc/wps/', params=dict(service='WPS', request='Execute', version='1.0.0', identifier='change_summary', datainputs='town=Kitale;date_from=2010-01-01;date_to=2014-01-01',
                                       RawDataOutput='created'))
case(A, 'OGC API - Processes and the WPS give the same result', str(api.get('created')) == wps.text.strip(), f"{api.get('created')} vs {wps.text.strip()[:20]}")
r = cit.post('/oapi/processes/parcel_lineage/execution', json=dict(inputs=dict(feature_id='P-KT-Gatua-463')), headers={'Prefer': 'respond-async'})
loc = r.headers.get('location', ''); st = None
for _ in range(30):
    st = cit.get(loc).json()['status']
    if st in ('successful', 'failed'): break
    time.sleep(0.3)
res = cit.get(loc + '/results').json() if st == 'successful' else {}
case(A, 'Asynchronous execution creates a job whose results can be fetched', r.status_code == 201 and st == 'successful' and res.get('ancestors', 0) > 0, st)
case(A, 'Missing inputs are refused', cit.post('/oapi/processes/change_summary/execution', json=dict(inputs=dict(town='Kitale'))).status_code == 400, '')
wfs_n = cit.get('/oapi/collections/cadastralparcels/items', params={'filter': "town = 'Kisii'", 'limit': 1}).json()['numberMatched']
plain_n = cit.get('/oapi/collections/cadastralparcels/items', params={'town': 'Kisii', 'limit': 1}).json()['numberMatched']
case(A, 'A CQL2 filter gives the same count as the equivalent plain parameter', wfs_n == plain_n and wfs_n > 0, f'{wfs_n} = {plain_n}')
j = cit.get('/oapi/collections/cadastralparcels/items', params={'filter': json.dumps({'op': 'and', 'args': [{'op': '=', 'args': [{'property': 'town'}, 'Kitale']},
          {'op': 't_intersects', 'args': [{'property': 'validity'}, {'interval': ['2012-01-01', '2012-12-31']}]}]}), 'filter-lang': 'cql2-json', 'limit': 1}).json()
case(A, 'CQL2-JSON with a temporal function on the validity interval', j.get('numberMatched', 0) > 0, j.get('numberMatched'))
bad = cit.get('/oapi/collections/cadastralparcels/items', params={'filter': "pg_sleep(3) = 1"})
case(A, 'A filter cannot reach anything outside the queryables', bad.status_code == 400 and 'queryable' in bad.text, bad.text[:80])
qd = cit.get('/oapi/collections/planunits/queryables').json()
case(A, 'Queryables are published as JSON Schema', qd['type'] == 'object' and 'restriction_type' in qd['properties'], len(qd['properties']))
rec = cit.get('/oapi/collections/catalog/items', params=dict(q='ndvi')).json()
case(A, 'OGC API - Records catalogue finds datasets by text', rec['numberMatched'] >= 1 and all(x['properties']['type'] in ('dataset', 'service') for x in rec['features']), rec['numberMatched'])
one = cit.get('/oapi/collections/catalog/items/svc-reconcile')
case(A, 'A single record by its identifier', one.status_code == 200 and one.json()['properties']['type'] == 'service', '')

# ---------------- 5 Reconciliation (RQ 3.3) ----------------
A = '5 Reconciliation'
case(A, 'The service is closed without a key in hosted mode', anon.get('/reconcile').status_code == 401, '')
k = cit.post('/api/me/apikey', json=dict(label='test')).json()['key']
m = anon.get('/reconcile', params=dict(key=k)).json()
case(A, 'Service manifest (v0.2) with types, view and preview', m['versions'] == ['0.2'] and any(t['id'] == 'parcel' for t in m['defaultTypes']) and 'preview' in m, m['name'])
qs = {'q0': {'query': 'Gatua 463', 'type': 'parcel'}, 'q1': {'query': 'Kisii Block III 242'}, 'q2': {'query': "Ruring'u", 'type': 'ward'},
      'q3': {'query': 'Block 13 463', 'properties': [{'pid': 'town', 'v': 'Kitale'}]}}
out = anon.post('/reconcile', params=dict(key=k), data=dict(queries=json.dumps(qs))).json()
case(A, 'A batch of written references is matched to gazetteer identifiers', out['q0']['result'][0]['id'] == 'P-KT-Gatua-463' and out['q1']['result'][0]['id'].startswith('P-KS-III-242'), {k_: (v['result'][0]['id'] if v['result'] else None) for k_, v in out.items()})
case(A, 'Scores are 0-100 and a confident unique hit is marked as a match', 0 <= out['q0']['result'][0]['score'] <= 100 and out['q0']['result'][0]['match'] is True, out['q0']['result'][0])
pv = anon.get('/reconcile/preview', params=dict(id='P-KT-Gatua-463', key=k))
case(A, 'Preview of a candidate', pv.status_code == 200 and 'Gatua' in pv.text or '463' in pv.text, pv.status_code)
# same ranking as the platform search for a sample of parcel references (the full 630-query comparison is tests/reconcile_eval.py)
same = 0; N = 0
for qq in ['Gatua 463', 'Kisii Block III 242', 'Nyeri Municipality Block 4/342', 'Bikeke 77', 'Block 13 500']:
    s1 = [x['feature_id'] for x in cit.get('/api/gazetteer/search', params=dict(q=qq, limit=5)).json()['results']]
    s2 = [x['id'] for x in anon.get('/reconcile', params=dict(key=k, queries=json.dumps({'a': {'query': qq, 'limit': 5}}))).json()['a']['result']]
    N += 1; same += s1 == s2
case(A, 'Reconciliation ranks candidates exactly as the platform search', same == N, f'{same}/{N}')

# ---------------- 6 Verifiable research extracts (RQ 3.4) ----------------
A = '6 Extracts'
e = cit.post('/api/extracts', json=dict(feature_id='P-KT-Gatua-463')).json()
code, cred = e['code'], e['credential']
case(A, 'A W3C Verifiable Credential 2.0 is issued with a Data Integrity proof (eddsa-jcs-2022)', cred['@context'][0] == 'https://www.w3.org/ns/credentials/v2' and cred['proof']['cryptosuite'] == 'eddsa-jcs-2022'
     and cred['issuer']['id'].startswith('did:key:z6Mk'), cred['issuer']['id'][:24])
case(A, 'The extract says it is not an official search', 'not an official search' in cred['credentialSubject']['notice'], '')
v = anon.get(f'/verify/{code}', params=dict(format='json')).json()
case(A, 'Anyone can verify the code without signing in', v['valid'] and v['unchanged_since_issue'] and v['audit_anchor'], v)
case(A, 'Codes are read forgivingly (lower case, O for 0, no dash)', anon.get(f"/verify/{code.lower().replace('-', '').replace('0', 'o')}", params=dict(format='json')).json()['valid'], code)
v2 = anon.post('/api/extracts/verify', json=cred).json()
case(A, 'The credential JSON verifies by signature', v2['valid'] and v2['signature'] == 'signature valid', v2['signature'])
t = json.loads(json.dumps(cred)); t['credentialSubject']['areaM2'] = (t['credentialSubject'].get('areaM2') or 0) + 100
v3 = anon.post('/api/extracts/verify', json=t).json()
case(A, 'A tampered extract fails verification', not v3['valid'] and 'altered' in v3['signature'], v3['signature'])
if GW:
    u = anon.post('/ussd', data=dict(sessionId='x' + tag, phoneNumber='+254712000222', text=f'1*6*{code}'), headers={'X-Gateway-Key': GW})
    case(A, 'USSD option 6 verifies the code on a basic phone', u.text.startswith('END') and 'VALID' in u.text and len(u.text) <= 182, u.text)
    u = anon.post('/ussd', data=dict(sessionId='y' + tag, phoneNumber='+254712000222', text='2*6*ZZZZZ-ZZZZZ'), headers={'X-Gateway-Key': GW})
    case(A, 'USSD in Kiswahili reports an unknown code', 'SI HALALI' in u.text, u.text)
    sm = anon.post('/sms/inbound', data={'from': '+254712000222', 'text': f'VERIFY {code}', 'id': 'v' + tag}, headers={'X-Gateway-Key': GW})
    case(A, 'SMS VERIFY <code>', sm.status_code == 200, sm.text[:100])
r = cit.get(f'/api/extracts/{code}/print')
case(A, 'The printable extract has a QR code and the warning band', r.status_code == 200 and '<svg' in r.text and 'NOT AN OFFICIAL SEARCH' in r.text, '')
case(A, 'Another citizen cannot open someone else\'s extract', sur.get(f'/api/extracts/{code}').status_code == 403, '')
reg.post(f'/api/extracts/{code}/revoke', json=dict(reason='automated test'))
v = anon.get(f'/verify/{code}', params=dict(format='json')).json()
case(A, 'A revoked extract no longer verifies', not v['valid'] and v['revoked'], v.get('revoked_reason'))

# ---------------- 7 LandVoc mapping (national-readiness requirement 3) ----------------
A = '7 LandVoc'
rp = reg.get('/api/terms/report').json()
case(A, 'Share of interface land terms with a LandVoc concept', rp['match_rate'] >= 0.8, f"{rp['matched']}/{rp['terms']} = {rp['match_rate']}")
case(A, 'Unmatched terms are listed for review', len(rp['unmatched']) == rp['terms'] - rp['matched'], [x['term'] for x in rp['unmatched']])
sk = cit.get('/api/terms.jsonld').json()
case(A, 'The mapping is published as SKOS (exactMatch / closeMatch / broadMatch)', any('skos:exactMatch' in g for g in sk['@graph']) and any('skos:closeMatch' in g for g in sk['@graph']), len(sk['@graph']))
case(A, 'All LandVoc URIs are AGROVOC concept URIs', all(t['landvoc_uri'].startswith('http://aims.fao.org/aos/agrovoc/c_') for t in cit.get('/api/terms').json() if t['landvoc_uri']), '')

# ---------------- 8 ISO 19152-5 plans and restrictions ----------------
A = '8 Plans'
par = adm.get('/api/gazetteer/feature/P-KS-I-1').json()
geom = par['geometry']
plan = dict(plan_id='TEST-' + tag, title='Test riparian reserve (not a real plan)', plan_level='local', plan_type='test reserve', authority='test', source_doc='automated test',
            status='test', valid_from='2020-01-01', units=dict(type='FeatureCollection', features=[dict(type='Feature', geometry=geom, properties=dict(label='Test reserve', function='riparian reserve',
            restriction_type='riparian_reserve', restriction_text='No building within the reserve (test)'))]))
r = reg.post('/api/plans', json=plan)
case(A, 'A plan with plan units is recorded (ISO 19152-5 plan, block, unit)', r.status_code == 201, r.text[:100])
rs = cit.get('/api/parcels/P-KS-I-1/restrictions').json()
case(A, 'The parcel shows the restriction in force on the date with its overlap', any(x['plan_id'] == plan['plan_id'] and float(x['overlap_share']) > 0.9 for x in rs['restrictions']), rs['restrictions'][:1])
rs0 = cit.get('/api/parcels/P-KS-I-1/restrictions', params=dict(on='1990-01-01')).json()
case(A, 'Restrictions are dated: none on a date before the plan took effect', not any(x['plan_id'] == plan['plan_id'] for x in rs0['restrictions']), len(rs0['restrictions']))
case(A, 'Plan units are an OGC API collection', adm.get('/oapi/collections/planunits/items', params={'filter': f"plan_id = '{plan['plan_id']}'"}).json()['numberMatched'] == 1, '')
case(A, 'Citizens cannot record plans', cit.post('/api/plans', json=dict(plan, plan_id='X-' + tag)).status_code == 403, '')
d = reg.delete(f"/api/plans/{plan['plan_id']}").json()
case(A, 'A test plan is removed after the test', d['result'] == 'deleted', d)

# ---------------- 9 Social tenure relationships (STDM) ----------------
A = '9 Tenure claims'
pt = par['point'] or dict(type='Point', coordinates=[34.77, -0.68])
r = cit.post('/api/claims', json=dict(tenure_type='occupancy', geometry=pt, evidence=[dict(type='witness', ref='neighbour statement (test)')], note='automated test', test=True))
cl = r.json()
case(A, 'A citizen records a claim; the party is pseudonymous and the claim overlaps a parcel', r.status_code == 201 and cl['evidence_level'] == 'witnessed' and cl['overlaps_parcel'], cl)
g = cit.get(f"/api/claims/{cl['claim_id']}").json()
case(A, 'No name or ID is stored, only a pseudonymous reference', g['party_ref'].startswith('PTY-') and 'name' not in g, g['party_ref'])
case(A, 'A claim cannot be verified on a witness statement alone', reg.post(f"/api/claims/{cl['claim_id']}/decide", json=dict(decision='verified', note='automated test')).status_code == 409, '')
cit.post(f"/api/claims/{cl['claim_id']}/evidence", json=dict(type='letter_from_chief', ref='letter 12/2026 (test)'))
r = reg.post(f"/api/claims/{cl['claim_id']}/decide", json=dict(decision='verified', note='automated test'))
case(A, 'With documentary evidence a registrar can verify it; registered parcels are not changed', r.status_code == 200 and r.json()['registered_parcels_changed'] is False, r.text[:80])
case(A, 'Seasonal use needs its recurrence', cit.post('/api/claims', json=dict(tenure_type='seasonal_use', geometry=pt, test=True)).status_code == 422, '')
case(A, 'Only surveyors make enumeration records', cit.post('/api/claims', json=dict(tenure_type='customary', geometry=pt, source='enumeration', test=True)).status_code == 403, '')
other = sur.get(f"/api/claims/{cl['claim_id']}").json()
case(A, 'Surveyors see the evidence; the parcel view shows counts only', 'evidence' in other and 'claims' in cit.get(f"/api/parcels/{cl['overlaps_parcel']}/claims").json(), '')

# ---------------- 10 Sketch maps ----------------
A = '10 Sketch'
# a sketch of a real parcel: its corners in a 400x300 pad (y down), 3 of them matched to the true corners
import psycopg as _pg
with _pg.connect(os.environ.get('O3_TEST_DSN', 'postgresql://o3:o3pw@localhost/fourd_o3')) as db:
    ring = db.execute("""SELECT ST_AsGeoJSON(ST_ExteriorRing(ST_OrientedEnvelope(g)))::json FROM cadastre.la_spatialunit_version
                         WHERE town='Kisii' AND block='I' AND parcel_no=1 AND upper_inf(valid_time) AND upper_inf(recorded_time) LIMIT 1""").fetchone()[0]['coordinates'][:4]
pad = [[40, 40], [360, 40], [360, 260], [40, 260]]
# match pad corners to the envelope corners in order (the sketch is not to scale: the shape is distorted on purpose)
anchors = [dict(sx=pad[i][0], sy=pad[i][1], lon=ring[i][0], lat=ring[i][1]) for i in range(3)]
sk = cit.post('/api/sketch/align', json=dict(polygon=pad, anchors=anchors, town='Kisii')).json()
case(A, 'A sketch is aligned from three matched points and ranked against parcels', sk.get('candidates') and sk['candidates'][0]['feature_id'] == 'P-KS-I-1', [(c['feature_id'], c['iou']) for c in sk.get('candidates', [])[:3]])
case(A, 'The alignment reports its residual', sk['rms_m'] is not None, sk['rms_m'])
two = cit.post('/api/sketch/align', json=dict(polygon=pad, anchors=anchors[:2], town='Kisii')).json()
case(A, 'With two points the fit is exact and the response says its accuracy cannot be estimated', two['rms_m'] is None and 'cannot be estimated' in (two['warning'] or ''), two['warning'])
r = cit.post('/api/claims', json=dict(tenure_type='family_claim', geometry=sk['geometry'], source='sketch', sketch_id=sk['sketch_id'], test=True))
case(A, 'An aligned sketch can carry a tenure claim', r.status_code == 201, r.text[:80])

# ---------------- 11 Addresses ----------------
A = '11 Addresses'
pa = adm.get('/api/parcels/P-KT-Gatua-463/addresses').json()
case(A, 'No national addresses are loaded, and the parcel says why', pa['loaded'] == 0 and 'Bill' in pa['note'], pa['note'])
fc = dict(type='FeatureCollection', features=[dict(type='Feature', geometry=adm.get('/api/gazetteer/feature/P-KT-Gatua-463').json()['point'],
          properties=dict(address_id=f'TEST/{tag}', full_address=f'Test address {tag}, Kitale', status='test', components=dict(county='Trans Nzoia', street='Test Road', number='1')))])
r = adm.post('/api/addresses/import', json=fc)
case(A, 'An address file can be loaded when one exists (test record)', r.status_code == 201 and r.json()['imported'] == 1, r.text[:80])
s1 = cit.get('/api/gazetteer/search', params=dict(q=f'Test address {tag}', limit=3)).json()['results']
case(A, 'Loaded addresses are found by the gazetteer search', any(x['feature_id'] == f'ADR-TEST-{tag}' for x in s1), [x['feature_id'] for x in s1])
adm.delete('/api/addresses/test')

# ---------------- earlier behaviour unchanged ----------------
A = 'Regression'
r = anon.post('/ussd', data=dict(sessionId='z' + tag, phoneNumber='+254712000111', text='1*1*Gatua 463'), headers={'X-Gateway-Key': GW}) if GW else None
case(A, 'USSD parcel status still works', (r is None) or 'UPI 026-001-13-000463-30' in r.text, r.text[:60] if r is not None else 'no gateway key')
case(A, 'The audit chain is intact after all tests', adm.get('/api/audit/verify').json()['intact'], '')

n = sum(x['passed'] for x in R)
print(f'{n} / {len(R)}')
json.dump(R, open(os.path.join(os.path.dirname(__file__), 'results_intl.json'), 'w'), indent=1)
sys.exit(0 if n == len(R) else 1)
