"""Tests of the hosted (private) mode: sign-in gate, cookies, account administration, gateway key, and that the platform
works end to end for signed-in users. Run against a hosted-mode server (default http://127.0.0.1:8100). Writes results_hosted.json."""
import httpx, json, os, sys, subprocess, secrets
B = os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8100'); ADMIN_PW = os.environ['O3_TEST_ADMIN_PW']; GW = os.environ['O3_TEST_GATEWAY_KEY']
R = []
def case(area, name, cond, detail=''):
    R.append(dict(area=area, test=name, passed=bool(cond), detail=str(detail)[:200])); print(('PASS' if cond else 'FAIL'), area, '|', name, '|', str(detail)[:120])
anon = httpx.Client(base_url=B, timeout=60, follow_redirects=False)
r = anon.get('/app/'); case('Gate', 'The web client redirects to the sign-in page', r.status_code == 303 and r.headers['location'].startswith('/signin'), r.headers.get('location'))
r = anon.get('/'); case('Gate', 'The home address also leads to sign-in', r.status_code in (303, 307), r.status_code)
for path in ['/api/gazetteer/search?q=Gatua', '/api/parcels/asof?town=Kitale&valid=2016-07-01&known=2016-07-01', '/ogc/ms?SERVICE=WMS&REQUEST=GetCapabilities',
             '/oapi/collections', '/tiles/parcels/16/39148/32586.pbf', '/ogc/wps/?service=WPS&request=GetCapabilities', '/api/upi/026-001-13-000463-30', '/docs', '/openapi.json']:
    r = anon.get(path); case('Gate', f'Anonymous {path.split("?")[0]} is refused', r.status_code == 401, r.status_code)
r = anon.get('/lite?q=Gatua'); case('Gate', 'Light pages need sign-in', r.status_code == 303, r.status_code)
r = anon.get('/signin'); case('Gate', 'The sign-in page is open', r.status_code == 200 and 'Sign in' in r.text, r.status_code)
r = anon.get('/api/gazetteer/search?q=x'); case('Gate', 'Refusals also carry the security headers', 'x-frame-options' in r.headers, r.headers.get('x-frame-options'))
r = anon.get('/api/health'); case('Gate', 'The health check is open', r.status_code == 200, r.text[:60])
r = anon.get('/privacy'); case('Gate', 'The privacy notice is open', r.status_code == 200, r.status_code)
c = anon.get('/api/config').json(); case('Gate', 'Configuration reports hosted mode with closed sign-up', c == dict(hosted=True, require_login=True, open_signup=False), c)
r = anon.post('/api/auth/register', json=dict(username='x' + secrets.token_hex(3), display_name='X', email='x@example.org', password='LongEnough123', consent=True))
case('Gate', 'Self-registration is closed', r.status_code == 403, r.status_code)
r = anon.post('/ussd', data=dict(sessionId='h1', phoneNumber='+254712000111', text=''))
case('Gate', 'USSD without the gateway key is refused', r.status_code == 401, r.status_code)
r = anon.post('/ussd', data=dict(sessionId='h1', phoneNumber='+254712000111', text=''), headers={'X-Gateway-Key': GW})
case('Gate', 'USSD with the gateway key works', r.status_code == 200 and r.text.startswith('CON'), r.text[:40])
r = anon.post('/ussd', data=dict(sessionId='h2', phoneNumber='+254712000111', text='1*1*Gatua 463'), headers={'X-Gateway-Key': GW})
case('Gate', 'USSD parcel status through the gateway', 'UPI 026-001-13-000463-30' in r.text, r.text[:80])
r = anon.post('/api/auth/login', json=dict(username='admin', password='wrong-password-1'))
case('Accounts', 'A wrong password is refused', r.status_code == 401, r.status_code)

def session(user, pw):
    s = httpx.Client(base_url=B, timeout=120, follow_redirects=False)
    t = s.post('/api/auth/login', json=dict(username=user, password=pw)).json()['access_token']
    rr = s.post('/api/auth/cookie', headers={'Authorization': 'Bearer ' + t})
    return s, {'Authorization': 'Bearer ' + t}, rr
adm, ah, rr = session('admin', ADMIN_PW)
ck = adm.post('/api/auth/cookie', headers={**ah, 'X-Forwarded-Proto': 'https'}).headers.get('set-cookie', '')
case('Accounts', 'Behind HTTPS, sign-in sets a Secure, HTTP-only, SameSite session cookie', rr.status_code == 200 and 'HttpOnly' in ck and 'Secure' in ck and 'samesite=lax' in ck.lower(), ck.split(';', 1)[-1][:80])
adm.cookies.clear(); adm.post('/api/auth/cookie', headers=ah)
r = adm.get('/app/'); case('Signed in', 'The web client opens with the cookie', r.status_code == 200 and 'map' in r.text, r.status_code)
for h in ('x-content-type-options', 'x-frame-options', 'strict-transport-security', 'referrer-policy'):
    case('Signed in', f'Security header {h}', h in r.headers, r.headers.get(h))
r = adm.get('/lite', params=dict(q='Gatua 463')); case('Signed in', 'Light pages open with the cookie', r.status_code == 200 and 'Gatua' in r.text, r.status_code)
r = adm.get('/ogc/ms', params=dict(SERVICE='WMS', VERSION='1.1.1', REQUEST='GetMap', LAYERS='parcels', STYLES='', SRS='EPSG:4326', BBOX='35.02,0.98,35.075,1.012',
                                    WIDTH=256, HEIGHT=256, FORMAT='image/png', town='Kitale', valid='2016-07-01', known='2016-07-01'))
case('Signed in', 'WMS map images render from the hosted database', r.status_code == 200 and r.headers['content-type'].startswith('image/png') and len(r.content) > 2000, f'{len(r.content)} bytes')
r = adm.get('/ogc/ms', params=dict(SERVICE='WFS', VERSION='2.0.0', REQUEST='GetFeature', TYPENAMES='parcels', OUTPUTFORMAT='geojson', town='Kitale', valid='2016-07-01', known='2016-07-01', COUNT=5000))
nf = len(r.json().get('features', [])) if r.status_code == 200 else -1
if os.environ.get('O3_TEST_DB'):
    db = subprocess.run(['psql', '-h', 'localhost', '-U', 'o3', os.environ['O3_TEST_DB'], '-Atc', "select count(*) from cadastre.parcels_asof('Kitale','2016-07-01','2016-07-02')"], capture_output=True, text=True, env={**os.environ, 'PGPASSWORD': 'o3pass'}).stdout.strip()
else:   # remote service: compare with the OGC API count for the same instants
    db = str(adm.get('/oapi/collections/cadastralparcels/items', params=dict(datetime='2016-07-01', recorded='2016-07-01', town='Kitale', limit=1)).json()['numberMatched'])
case('Signed in', 'WFS parcel count equals the database as-of count', str(nf) == db, f'WFS {nf}, database {db}')
r = adm.get('/tiles/parcels/16/39148/32586.pbf', params=dict(valid='2016-07-01', known='2016-07-01')); case('Signed in', 'Vector tiles are served', r.status_code == 200 and len(r.content) > 100, len(r.content))
r = adm.get('/oapi/collections/cadastralparcels/items', params=dict(datetime='2016-07-01', recorded='2016-07-01', town='Kitale', limit=3)); case('Signed in', 'OGC API Features answers', r.status_code == 200 and r.json()['numberMatched'] > 0, r.json().get('numberMatched') if r.status_code == 200 else r.status_code)
r = adm.get('/ogc/wps/', params=dict(service='WPS', request='GetCapabilities')); case('Signed in', 'WPS capabilities with the public address', r.status_code == 200 and b'change_summary' in r.content, r.status_code)
r = adm.get('/api/gazetteer/search', params=dict(q='026-001-13-000463-30')); case('Signed in', 'Search by KE-UPI', r.json()['results'][0]['feature_id'] == 'P-KT-Gatua-463', r.json()['results'][:1])
ac = adm.get('/api/audit?limit=5', headers=ah).json(); case('Signed in', 'The audit trail starts clean on the hosted database', all(x['action'] not in ('account.register',) for x in ac), [x['action'] for x in ac])
# account administration
u1 = 'cit' + secrets.token_hex(3); u2 = 'reg' + secrets.token_hex(3)
r = adm.post('/api/admin/users', headers=ah, json=dict(username=u1, display_name='Test Citizen', email=u1 + '@example.org', role='citizen', password='TempPass2026a'))
case('Accounts', 'The administrator creates a citizen account', r.status_code == 201, r.json())
r = adm.post('/api/admin/users', headers=ah, json=dict(username=u2, display_name='Test Registrar', email=u2 + '@example.org', role='registrar', password='TempPass2026b'))
case('Accounts', 'The administrator creates a registrar account', r.status_code == 201, r.json())
r = adm.post('/api/admin/users', headers=ah, json=dict(username=u1, display_name='Dup', email='dup@example.org', role='citizen', password='TempPass2026a'))
case('Accounts', 'Duplicate usernames are refused', r.status_code == 409, r.status_code)
r = adm.post('/api/admin/users', headers=ah, json=dict(username='weakpw', display_name='W', email='w@example.org', role='citizen', password='onlyletters'))
case('Accounts', 'Weak passwords are refused', r.status_code == 422, r.status_code)
cit, chh, _ = session(u1, 'TempPass2026a')
case('Accounts', 'A citizen cannot list accounts', cit.get('/api/admin/users', headers=chh).status_code == 403, '')
r = cit.post('/api/me/password', headers=chh, json=dict(old_password='TempPass2026a', new_password='MyOwnPass2026z'))
case('Accounts', 'Users change their own password', r.status_code == 200 and anon.post('/api/auth/login', json=dict(username=u1, password='MyOwnPass2026z')).status_code == 200, r.status_code)
case('Accounts', 'The wrong current password is refused', cit.post('/api/me/password', headers=chh, json=dict(old_password='nope', new_password='Another2026zz')).status_code == 403, '')
# a full request cycle
rq = cit.post('/api/requests', headers=chh, json=dict(service='official_search', feature_id='P-KT-Gatua-463', description='hosted test')).json()
cit.post(f"/sandbox/ecitizen/pay/{rq['bill']['bill_ref']}", headers=chh)
reg, rh, _ = session(u2, 'TempPass2026b')
r = reg.post(f"/api/requests/{rq['request_id']}/decide", headers=rh, json=dict(decision='completed', note='certificate issued'))
case('Requests', 'Request, sandbox payment and registrar decision work end to end', r.status_code == 200 and cit.get(f"/api/requests/{rq['request_id']}", headers=chh).json()['status'] == 'completed', r.status_code)
case('Requests', 'Citizens see only their own requests (row-level security on the hosted database)', len(adm.get('/api/requests', headers=ah).json()) >= 1 and all(x['username'] == u1 for x in cit.get('/api/requests', headers=chh).json()), '')
r = adm.post(f"/api/admin/users/{[x for x in adm.get('/api/admin/users', headers=ah).json() if x['username'] == u1][0]['user_id']}", headers=ah, json=dict(active=False))
case('Accounts', 'A disabled account can no longer sign in', r.status_code == 200 and anon.post('/api/auth/login', json=dict(username=u1, password='MyOwnPass2026z')).status_code == 401, r.status_code)
me = [x for x in adm.get('/api/admin/users', headers=ah).json() if x['username'] == 'admin'][0]
case('Accounts', 'Administrators cannot disable themselves', adm.post(f"/api/admin/users/{me['user_id']}", headers=ah, json=dict(active=False)).status_code == 409, '')
case('Audit', 'The audit hash chain is intact', adm.get('/api/audit/verify', headers=ah).json()['broken_at'] is None, '')
r = adm.post('/api/auth/logout'); adm.cookies.clear()
case('Gate', 'After sign-out the web client asks for sign-in again', r.json().get('redirect') == '/signin' and adm.get('/app/').status_code == 303, r.json())
out = dict(cases=R, total=len(R), passed=sum(x['passed'] for x in R))
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results_hosted.json'), 'w'), indent=1); print(out['passed'], '/', out['total'])
