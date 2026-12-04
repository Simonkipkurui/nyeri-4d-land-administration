"""Settings for running the platform as a private hosted service (Render or any container host).
When O3_HOSTED=1:
- every page, map service, tile and API call requires a signed-in user (session cookie or bearer token), except the
  sign-in page, the health check and the privacy notice; parcel identifiers are therefore never public;
- self-registration is closed unless O3_OPEN_SIGNUP=1; administrators create accounts;
- USSD and SMS callbacks are accepted only with the gateway key in O3_GATEWAY_KEY (header X-Gateway-Key).
Locally (O3_HOSTED unset) nothing changes, so the test suites run as before."""
import os, re, json, html, secrets, datetime as dt
import bcrypt, jwt
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

HOSTED = os.environ.get('O3_HOSTED') == '1'
REQUIRE_LOGIN = HOSTED and os.environ.get('O3_REQUIRE_LOGIN', '1') == '1'
OPEN_SIGNUP = (not HOSTED) or os.environ.get('O3_OPEN_SIGNUP') == '1'
GATEWAY_KEY = os.environ.get('O3_GATEWAY_KEY', '')
COOKIE = 'o3_session'
OPEN_PATHS = ('/api/selfcheck', '/signin', '/api/auth/login', '/api/auth/cookie', '/api/auth/logout', '/api/health', '/api/config', '/privacy', '/api/privacy',
              '/app/icon-192.png', '/app/icon-512.png', '/favicon.ico')
API_PREFIXES = ('/api/', '/ogc/', '/oapi', '/tiles/', '/ussd', '/sms/', '/sandbox/', '/docs', '/openapi.json', '/redoc')


def install(app, pool, Tx, current_user, need, audit, User, SECRET, TOKEN_MIN):

    def valid_token(tok):
        try: return jwt.decode(tok, SECRET, algorithms=['HS256'])
        except Exception: return None

    @app.middleware('http')
    async def gate(request: Request, call_next):
        p = request.url.path
        if HOSTED and p == '/api/auth/register' and not OPEN_SIGNUP:
            return harden(JSONResponse({'detail': 'accounts are created by the administrator'}, status_code=403))
        if HOSTED and p in ('/ussd', '/sms/inbound'):
            if not GATEWAY_KEY or not secrets.compare_digest(request.headers.get('x-gateway-key', ''), GATEWAY_KEY):
                return harden(JSONResponse({'detail': 'gateway key required'}, status_code=401))
            return await call_next(request)
        if REQUIRE_LOGIN and not (p in OPEN_PATHS or p.startswith('/signin')):
            auth = request.headers.get('authorization', '')
            tok = auth[7:] if auth.lower().startswith('bearer ') else request.cookies.get(COOKIE, '')
            if not (tok and valid_token(tok)):
                if p.startswith(API_PREFIXES): return harden(JSONResponse({'detail': 'sign in required'}, status_code=401))
                nxt = p + ('?' + request.url.query if request.url.query else '')
                return harden(RedirectResponse('/signin?next=' + re.sub(r'[^\w/?=&.%-]', '', nxt), status_code=303))
        return harden(await call_next(request))

    def harden(resp):
        if HOSTED:
            resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
            resp.headers.setdefault('Referrer-Policy', 'same-origin')
            resp.headers.setdefault('X-Frame-Options', 'DENY')
            resp.headers.setdefault('Strict-Transport-Security', 'max-age=31536000')
        return resp

    @app.get('/api/selfcheck')
    def selfcheck(request: Request):
        """Public health report of each part of the service: status codes, counts and sizes only, never data or secrets."""
        import urllib.request, urllib.error, time as _t
        port = os.environ.get('PORT', '8000'); base = f'http://127.0.0.1:{port}'
        tok = jwt.encode(dict(sub='0', usr='selfcheck', role='citizen', exp=dt.datetime.utcnow() + dt.timedelta(minutes=2)), SECRET, algorithm='HS256')
        h = {'Authorization': 'Bearer ' + tok}
        checks = {
            'web_client': '/app/main.js',
            'search': '/api/gazetteer/search?q=Gatua',
            'parcels_asof': '/api/parcels/asof?town=Kitale&valid=2016-07-01&known=2016-07-01',
            'wms_map': '/ogc/ms?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap&LAYERS=parcels&STYLES=&SRS=EPSG:4326&BBOX=35.02,0.98,35.075,1.012&WIDTH=256&HEIGHT=256&FORMAT=image/png&town=Kitale&valid=2016-07-01&known=2016-07-01',
            'wms_imagery': '/ogc/ms?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetCapabilities',
            'vector_tile': '/tiles/parcels/16/39148/32586.pbf?valid=2016-07-01&known=2016-07-01',
            'oapi': '/oapi/collections',
            'wps': '/ogc/wps/?service=WPS&request=GetCapabilities',
        }
        out = {}
        for k, p in checks.items():
            t0 = _t.time()
            try:
                try:
                    r = urllib.request.urlopen(urllib.request.Request(base + p, headers=h), timeout=60); code, body, ct = r.status, r.read(), r.headers.get('content-type', '')
                except urllib.error.HTTPError as e:
                    code, body, ct = e.code, e.read(), e.headers.get('content-type', '')
                info = dict(status=code, type=ct.split(';')[0], bytes=len(body), ms=int((_t.time() - t0) * 1000))
                if code != 200 or (ct.startswith(('text/', 'application/vnd.ogc')) and b'Exception' in body[:3000]):
                    info['detail'] = re.sub(r'(password|user)=\S+', r'\1=***', body[:400].decode(errors='replace'))
                if k == 'search' and code == 200: info['results'] = len(json.loads(body).get('results', []))
                if k == 'parcels_asof' and code == 200:
                    j = json.loads(body); info['features'] = len(j.get('features', [])) if isinstance(j, dict) else len(j)
            except Exception as e:
                info = dict(error=type(e).__name__, detail=str(e)[:200])
            out[k] = info
        try:
            with pool.connection() as cn:
                out['database'] = dict(gazetteer=cn.execute('select count(*) from gaz.feature').fetchone()[0])
        except Exception as e:
            out['database'] = dict(error=type(e).__name__, detail=str(e)[:200])
        out['ok'] = all(isinstance(v, dict) and v.get('status', 200) == 200 and 'error' not in v for v in out.values())
        return out

    @app.get('/api/config')
    def config(): return dict(hosted=HOSTED, require_login=REQUIRE_LOGIN, open_signup=OPEN_SIGNUP)

    @app.post('/api/auth/cookie')
    def set_cookie(request: Request):
        auth = request.headers.get('authorization', '')
        claims = valid_token(auth[7:]) if auth.lower().startswith('bearer ') else None
        if not claims: raise HTTPException(401, 'invalid token')
        r = JSONResponse({'ok': True})
        r.set_cookie(COOKIE, auth[7:], max_age=TOKEN_MIN * 60, httponly=True, secure=(request.url.scheme == 'https' or os.environ.get('O3_COOKIE_SECURE') == '1'), samesite='lax', path='/')
        return r

    @app.post('/api/auth/logout')
    def logout():
        r = JSONResponse({'ok': True, 'redirect': '/signin' if REQUIRE_LOGIN else None})
        r.delete_cookie(COOKIE, path='/'); return r

    @app.get('/signin', response_class=HTMLResponse)
    def signin_page(next: str = '/app/'):
        nxt = next if next.startswith('/') and not next.startswith('//') else '/app/'
        return HTMLResponse(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in · 4D Land Administration</title><link rel="icon" href="/app/icon-192.png"><style>
body{{margin:0;font:16px/1.45 system-ui,sans-serif;background:#eef2f7;color:#1a1a1a;display:flex;min-height:100vh;align-items:center;justify-content:center}}
main{{background:#fff;padding:28px 30px;border-radius:10px;box-shadow:0 2px 14px rgba(0,0,0,.12);width:min(360px,90vw)}}
h1{{font-size:1.25rem;margin:0 0 4px;color:#1f3864}}p{{margin:.2rem 0 1rem;color:#444;font-size:.92rem}}label{{display:block;font-weight:600;margin:.6rem 0 .2rem}}
input{{width:100%;box-sizing:border-box;font-size:1rem;padding:.55rem;border:1px solid #888;border-radius:4px}}
button{{margin-top:1rem;width:100%;font-size:1rem;padding:.6rem;background:#1f3864;color:#fff;border:0;border-radius:4px;cursor:pointer}}
.err{{color:#b3261e;min-height:1.2em;margin-top:.6rem}}small a{{color:#0b4f8a}}</style></head><body><main>
<h1>4D Land Administration</h1><p>Nyeri · Kisii · Kitale. Research platform: sign in with the account given to you by the administrator.</p>
<form id="f"><label for="u">Username</label><input id="u" autocomplete="username" required>
<label for="p">Password</label><input id="p" type="password" autocomplete="current-password" required>
<button type="submit">Sign in</button><div class="err" id="e" role="alert"></div></form>
<p><small><a href="/privacy">Privacy notice</a> · <a href="/privacy?lang=sw">Ilani ya faragha</a></small></p></main>
<script>
const nxt = {json.dumps(nxt)};
document.getElementById('f').onsubmit = async (ev) => {{
  ev.preventDefault(); const e = document.getElementById('e'); e.textContent = '';
  try {{
    const r = await fetch('/api/auth/login', {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, body: JSON.stringify({{username: document.getElementById('u').value, password: document.getElementById('p').value}})}});
    const d = await r.json(); if (!r.ok) throw new Error(d.detail || 'sign-in failed');
    await fetch('/api/auth/cookie', {{method: 'POST', headers: {{Authorization: 'Bearer ' + d.access_token}}}});
    try {{ sessionStorage.setItem('tok', d.access_token); sessionStorage.setItem('role', d.role); sessionStorage.setItem('name', d.display_name); }} catch (x) {{}}
    location.href = nxt;
  }} catch (x) {{ e.textContent = x.message; }}
}};
</script></body></html>""", headers={'Cache-Control': 'no-store'})

    # ---------------- account administration ----------------
    class NewUser(BaseModel):
        username: str = Field(pattern=r'^[a-zA-Z0-9_.-]{3,40}$'); display_name: str = Field(min_length=1, max_length=120)
        email: str = Field(pattern=r'^[^@\s]+@[^@\s]+\.[^@\s]+$'); role: str = Field(pattern='^(citizen|surveyor|registrar|admin)$')
        password: str = Field(min_length=10, max_length=128)
    class UserChange(BaseModel):
        role: str | None = Field(default=None, pattern='^(citizen|surveyor|registrar|admin)$'); active: bool | None = None
        password: str | None = Field(default=None, min_length=10, max_length=128)
    class PwChange(BaseModel):
        old_password: str; new_password: str = Field(min_length=10, max_length=128)

    def strong(pw):
        if not (re.search(r'[A-Za-z]', pw) and re.search(r'\d', pw)): raise HTTPException(422, 'password must contain letters and digits')
        return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=10)).decode()

    @app.get('/api/admin/users')
    def users(u=Depends(need('admin'))):
        with Tx(u) as c:
            return c.execute('SELECT user_id, username, display_name, email, role, active, created_at FROM app.account ORDER BY user_id').fetchall()

    @app.post('/api/admin/users', status_code=201)
    def create_user(b: NewUser, u=Depends(need('admin'))):
        h = strong(b.password)
        with Tx(u) as c:
            if c.execute('SELECT 1 FROM app.account WHERE username=%s OR email=%s', [b.username, b.email]).fetchone(): raise HTTPException(409, 'username or email already in use')
            i = c.execute('INSERT INTO app.account(username, display_name, email, role, password_hash) VALUES (%s,%s,%s,%s,%s) RETURNING user_id',
                          [b.username, b.display_name, b.email, b.role, h]).fetchone()['user_id']
            audit(c, u, 'account.create', 'account', str(i), dict(role=b.role))
        return dict(user_id=i, username=b.username, role=b.role)

    @app.post('/api/admin/users/{i}')
    def change_user(i: int, b: UserChange, u=Depends(need('admin'))):
        with Tx(u) as c:
            if not c.execute('SELECT 1 FROM app.account WHERE user_id=%s', [i]).fetchone(): raise HTTPException(404, 'no such account')
            if i == u.user_id and (b.active is False or (b.role and b.role != 'admin')): raise HTTPException(409, 'you cannot demote or disable your own account')
            if b.role: c.execute('UPDATE app.account SET role=%s WHERE user_id=%s', [b.role, i])
            if b.active is not None: c.execute('UPDATE app.account SET active=%s WHERE user_id=%s', [b.active, i])
            if b.password: c.execute('UPDATE app.account SET password_hash=%s, failed_logins=0, locked_until=NULL WHERE user_id=%s', [strong(b.password), i])
            audit(c, u, 'account.change', 'account', str(i), dict(role=b.role, active=b.active, password_reset=bool(b.password)))
        return dict(user_id=i, ok=True)

    @app.post('/api/me/password')
    def change_password(b: PwChange, u=Depends(need('citizen'))):
        with Tx(u) as c:
            a = c.execute('SELECT password_hash FROM app.account WHERE user_id=%s', [u.user_id]).fetchone()
            if not a or not bcrypt.checkpw(b.old_password.encode(), a['password_hash'].encode()): raise HTTPException(403, 'current password is wrong')
            c.execute('UPDATE app.account SET password_hash=%s WHERE user_id=%s', [strong(b.new_password), u.user_id])
            audit(c, u, 'account.password', 'account', str(u.user_id))
        return dict(ok=True)
