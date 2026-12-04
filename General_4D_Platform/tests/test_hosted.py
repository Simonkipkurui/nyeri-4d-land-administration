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
c = anon.get('/api/config').json(); case('Gate', 'Configuration reports hosted mode with verified self-service sign-up', c == dict(hosted=True, require_login=True, open_signup=True), c)
r = anon.post('/api/auth/register', json=dict(username='x' + secrets.token_hex(3), display_name='X', email='x@example.org', password='LongEnough123', consent=True))
case('Gate', 'The unverified registration endpoint is closed (accounts open through phone confirmation)', r.status_code == 403, r.status_code)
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

# ---------------- self-service accounts ----------------
import random
idn = str(random.randint(20000000, 39999999)); ph = '0711' + str(random.randint(100000, 999999)); em = f'surveyor{random.randint(100000, 999999)}@example.org'
base = dict(account_type='individual', id_number=idn, first_name='Otieno', last_name='Odhiambo', birth_year=1984, phone=ph, email=em)
r = anon.post('/api/register/start', json={**base, 'website': 'http://spam.example'}); case('Self-service', 'Form-filling robots are refused (hidden field)', r.status_code == 400, r.status_code)
r = anon.post('/api/register/start', json={**base, 'birth_year': 2015}); case('Self-service', 'Under-18s cannot open an account', r.status_code == 422 and 'birth_year' in r.json().get('errors', {}), r.json())
r = anon.post('/api/register/start', json=base); d = r.json(); case('Self-service', 'Registration starts and an SMS code is queued', r.status_code == 200 and len(d.get('test_code', '')) == 6, d.get('phone_masked'))
ver, code = d['ver_id'], d['test_code']
r = anon.post('/api/register/complete', json=dict(ver_id=ver, password='Kipimo2026ardhi', consent=True)); case('Self-service', 'An account cannot be completed before the phone is confirmed', r.status_code == 410, r.status_code)
for k in range(5): anon.post('/api/register/verify', json=dict(ver_id=ver, code='%06d' % ((int(code) + 1 + k) % 10**6)))
r = anon.post('/api/register/verify', json=dict(ver_id=ver, code=code)); case('Self-service', 'Five wrong codes block the request', r.status_code == 429, r.status_code)
r = anon.post('/api/register/resend', json=dict(ver_id=ver)); time_ok = r.status_code in (200, 429)
import time as _t
if r.status_code == 429: _t.sleep(31); r = anon.post('/api/register/resend', json=dict(ver_id=ver))
code = r.json().get('test_code'); case('Self-service', 'A new code can be sent', r.status_code == 200 and code, r.status_code)
r = anon.post('/api/register/verify', json=dict(ver_id=ver, code=code)); case('Self-service', 'The right code confirms the phone', r.status_code == 200, r.status_code)
r = anon.post('/api/register/complete', json=dict(ver_id=ver, password='Kipimo2026ardhi', consent=True, profession='surveyor', profession_reg_no='LS/2207'))
case('Self-service', 'The account is created as a citizen with a pending surveyor request', r.status_code == 201 and r.json()['profession_pending'], r.json())
r = anon.post('/api/register/complete', json=dict(ver_id=ver, password='Kipimo2026ardhi', consent=True)); case('Self-service', 'A confirmation cannot be used twice', r.status_code == 410, r.status_code)
if os.environ.get('O3_TEST_DB'):
    raw = subprocess.run(['psql', '-h', 'localhost', '-U', 'o3', os.environ['O3_TEST_DB'], '-Atc', f"select count(*) from app.account a where a::text like '%{idn}%'"], capture_output=True, text=True, env={**os.environ, 'PGPASSWORD': 'o3pass'}).stdout.strip()
    case('Self-service', 'The ID number itself is not stored (only a keyed hash and the last 3 digits)', raw == '0', raw)
s2 = httpx.Client(base_url=B, timeout=60)
lg = s2.post('/api/auth/login', json=dict(username=idn, password='Kipimo2026ardhi')); case('Self-service', 'Sign in with the ID number', lg.status_code == 200 and lg.json()['role'] == 'citizen', lg.status_code)
nh = {'Authorization': 'Bearer ' + lg.json()['access_token']}
case('Self-service', 'A new citizen cannot see the accounts list', s2.get('/api/admin/users', headers=nh).status_code == 403, '')

adm2, ah2, _ = session('admin', ADMIN_PW)
pend = [x for x in adm2.get('/api/admin/users', headers=ah2).json() if x.get('profession_status') == 'pending' and x['email'] == em]
case('Self-service', 'The administrator sees the pending professional registration', len(pend) == 1, len(pend))
r = adm2.post(f"/api/admin/users/{pend[0]['user_id']}/profession", headers=ah2, json=dict(decision='approve')) if pend else None
case('Self-service', 'Approving a licensed surveyor gives the surveyor role', r is not None and r.json().get('role') == 'surveyor', r.json() if r is not None else '')
lg = httpx.post(B + '/api/auth/login', json=dict(username='+254' + ph[1:], password='Kipimo2026ardhi')); case('Self-service', 'Sign in with the phone number in international form', lg.status_code == 200 and lg.json()['role'] == 'surveyor', lg.status_code)
r = anon.post('/api/password/forgot', json=dict(identifier='no-such-person@example.org')); case('Self-service', 'Password reset answers the same way for unknown accounts', r.status_code == 200 and 'test_code' not in r.json() and r.json().get('ver_id'), r.json().keys())
r = adm.post('/api/auth/logout'); adm.cookies.clear()
case('Gate', 'After sign-out the web client asks for sign-in again', r.json().get('redirect') == '/signin' and adm.get('/app/').status_code == 303, r.json())
out = dict(cases=R, total=len(R), passed=sum(x['passed'] for x in R))
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results_hosted.json'), 'w'), indent=1); print(out['passed'], '/', out['total'])
