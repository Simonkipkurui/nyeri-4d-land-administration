"""GIS web cadastral test platform: API for the gazetteer, the 4D cadastre, service requests, payments, feedback and audit."""
import os, sys, json, re, time, datetime as dt, subprocess, secrets, mimetypes
mimetypes.add_type("application/manifest+json", ".webmanifest")
for _k in list(os.environ):
    if _k != _k.lower() and _k.lower() in os.environ: del os.environ[_k]
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'wps'))
import bcrypt, jwt
from fastapi import FastAPI, Depends, HTTPException, Request, Response, Query, Header
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from psycopg_pool import ConnectionPool
from psycopg.rows import dict_row, tuple_row
import geocoder, geonames, ecitizen, national, hosted, mapcache, portal

DSN = os.environ.get('PLATFORM_DSN', 'host=localhost dbname=cadastre user=web_app password=web_app_pw')
import hashlib, hmac
# hosted: the signing key can be derived from the database secret so that all workers share it without another setting
SECRET = os.environ.get('JWT_SECRET') or (hmac.new(os.environ['O3_DB_SECRET'].encode(), b'o3-jwt', hashlib.sha256).hexdigest() if os.environ.get('O3_DB_SECRET') else 'change-me-' + secrets.token_hex(8))
TOKEN_MIN = int(os.environ.get('O3_TOKEN_MIN', 60))
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
MAPFILE = os.path.join(ROOT, 'ogc', 'cadastre.map')
def _reset(conn): conn.row_factory = tuple_row
pool = ConnectionPool(DSN, min_size=2, max_size=int(os.environ.get('POOL_SIZE', 12)), kwargs=dict(autocommit=False), reset=_reset, open=True)
gateway = ecitizen.SandboxGateway()
app = FastAPI(title='4D Cadastral Test Platform API', version='1.0', description='Gazetteer, bitemporal cadastre, service requests, eCitizen sandbox payments, feedback and audit (research prototype).')
RANK = {'public': 0, 'citizen': 1, 'surveyor': 2, 'registrar': 3, 'admin': 4}

# ---------------- helpers ----------------
class User(BaseModel):
    user_id: int | None = None
    username: str = 'anonymous'
    role: str = 'public'

def current_user(authorization: str | None = Header(default=None)) -> User:
    if not authorization: return User()
    if not authorization.lower().startswith('bearer '): raise HTTPException(401, 'invalid authorization header')
    try: p = jwt.decode(authorization[7:], SECRET, algorithms=['HS256'])
    except jwt.ExpiredSignatureError: raise HTTPException(401, 'token expired')
    except jwt.PyJWTError: raise HTTPException(401, 'invalid token')
    return User(user_id=int(p['sub']), username=p['usr'], role=p['role'])

def need(role):
    def dep(u: User = Depends(current_user)):
        if RANK[u.role] < RANK[role]: raise HTTPException(403 if u.role != 'public' else 401, f'requires role {role} or higher')
        return u
    return dep

class Tx:
    """Connection with the caller's identity set for row-level security."""
    def __init__(self, u: User): self.u = u
    def __enter__(self):
        self.cm = pool.connection(); self.c = self.cm.__enter__(); self.c.row_factory = dict_row
        self.c.execute("SELECT set_config('app.user_id', %s, true), set_config('app.role', %s, true)", [str(self.u.user_id or ''), self.u.role])
        return self.c
    def __exit__(self, *a):
        if a[0] is None: self.c.commit()
        else: self.c.rollback()
        return self.cm.__exit__(*a)

def audit(c, u: User, action, otype=None, oid=None, details=None):
    c.execute("INSERT INTO app.audit_log(user_id, role, action, object_type, object_id, details, prev_hash, hash) VALUES (%s,%s,%s,%s,%s,%s,'','')",
              [u.user_id, u.role, action, otype, oid, json.dumps(details, default=str) if details is not None else None])

def iso(d):
    if d in (None, ''): return None
    try: return dt.date.fromisoformat(str(d)).isoformat()
    except ValueError: raise HTTPException(422, f'invalid date {d!r}; use YYYY-MM-DD')

# ---------------- authentication ----------------
class RegisterIn(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r'^[a-zA-Z0-9_.-]+$')
    display_name: str = Field(min_length=2, max_length=80)
    email: str = Field(pattern=r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
    password: str = Field(min_length=10, max_length=128)
    consent: bool = False      # Data Protection Act 2019: agreement to the privacy notice is recorded with its version
    lang: str = Field(default='en', pattern='^(en|sw)$')
class LoginIn(BaseModel):
    username: str; password: str

@app.post('/api/auth/register', status_code=201)
def register(b: RegisterIn):
    if not (re.search(r'[A-Za-z]', b.password) and re.search(r'\d', b.password)): raise HTTPException(422, 'password must contain letters and digits')
    if not b.consent: raise HTTPException(422, 'please read and accept the privacy notice (/privacy) to open an account')
    h = bcrypt.hashpw(b.password.encode(), bcrypt.gensalt(rounds=10)).decode()
    with Tx(User()) as c:
        if c.execute('SELECT 1 FROM app.account WHERE username=%s OR email=%s', [b.username, b.email]).fetchone(): raise HTTPException(409, 'username or email already registered')
        uid = c.execute("INSERT INTO app.account(username, display_name, email, role, password_hash, consent_version, consent_at, lang) VALUES (%s,%s,%s,'citizen',%s,%s,now(),%s) RETURNING user_id",
                        [b.username, b.display_name, b.email, h, national.PRIVACY_VERSION, b.lang]).fetchone()['user_id']
        audit(c, User(user_id=uid, username=b.username, role='citizen'), 'account.register', 'account', str(uid))
    return dict(user_id=uid, role='citizen')

@app.post('/api/auth/login')
def login(b: LoginIn):
    fail = None
    with Tx(User()) as c:
        # sign in with the user name, e-mail address, mobile number or identity number
        ident = b.username.strip(); idf = getattr(app.state, 'identity', None)
        ph = (idf['norm_phone'](ident) if idf else None) or '-'
        ih = idf['id_hash'](ident) if idf else '-'
        a = c.execute('SELECT * FROM app.account WHERE username=%s OR lower(email)=lower(%s) OR phone=%s OR id_hash=%s '
                      'ORDER BY (username=%s) DESC, user_id LIMIT 1 FOR UPDATE', [ident, ident, ph, ih, ident]).fetchone()
        if a and a['locked_until'] and a['locked_until'] > dt.datetime.now(dt.timezone.utc): fail = (423, 'account temporarily locked after repeated failed logins')
        elif not a or not a['active'] or not bcrypt.checkpw(b.password.encode(), a['password_hash'].encode()):
            # the failure is committed before the error is returned, so the counter survives
            if a:
                n = a['failed_logins'] + 1
                c.execute("UPDATE app.account SET failed_logins=%s, locked_until=CASE WHEN %s >= 5 THEN now() + interval '15 minutes' END WHERE user_id=%s", [n, n, a['user_id']])
                audit(c, User(user_id=a['user_id'], username=a['username'], role=a['role']), 'auth.login_failed', 'account', str(a['user_id']), dict(failed=n))
            fail = (401, 'the sign-in details are not right')
    if fail: raise HTTPException(*fail)
    with Tx(User()) as c:
        c.execute('UPDATE app.account SET failed_logins=0, locked_until=NULL WHERE user_id=%s', [a['user_id']])
        u = User(user_id=a['user_id'], username=a['username'], role=a['role']); audit(c, u, 'auth.login', 'account', str(a['user_id']))
    exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=TOKEN_MIN)
    tok = jwt.encode(dict(sub=str(a['user_id']), usr=a['username'], role=a['role'], exp=exp), SECRET, algorithm='HS256')
    return dict(access_token=tok, token_type='bearer', role=a['role'], display_name=a['display_name'], expires_in=TOKEN_MIN * 60)

@app.get('/api/auth/me')
def me(u: User = Depends(current_user)): return u

# ---------------- gazetteer ----------------
@app.get('/api/gazetteer/search')
def gz_search(q: str = Query(min_length=1, max_length=120), at: str | None = None, town: str | None = None, limit: int = Query(10, le=50), cls: str | None = None,
              focus: str | None = Query(None, pattern='^(Nyeri|Kisii|Kitale)$')):
    """town filters to one town; focus only ranks features near the town in view higher."""
    with pool.connection() as c:
        u = national.upi_norm(q) if national.UPI_RE.match(q.replace(' ', '')) else None
        if u:   # a Kenya Unique Parcel Identifier goes straight to its parcel
            r = c.execute("SELECT f.feature_id, f.class, f.preferred_name, f.town, f.status, ST_X(f.pt), ST_Y(f.pt) FROM ladm.ke_parcel_upi p JOIN gaz.feature f USING (feature_id) WHERE p.upi=%s", [u]).fetchone()
            return dict(query=q, at=iso(at), results=[dict(feature_id=r[0], cls=r[1], name=r[2], town=r[3], status=r[4], score=1.0, valid_at=None, lon=r[5], lat=r[6], matched=u)] if r else [])
        return dict(query=q, at=iso(at), results=geocoder.search(c, q, at=iso(at), town=town, limit=limit, classes=cls.split(',') if cls else None, focus=focus))

@app.get('/api/gazetteer/feature/{fid}')
def gz_feature(fid: str, geometry: bool = True):
    with pool.connection() as c:
        c.row_factory = dict_row
        f = c.execute(f"""SELECT feature_id, class, preferred_name, town, parent_id, lower(valid_time) valid_from, upper(valid_time) valid_to, status, source_id, external_ids, attrs,
            {"ST_AsGeoJSON(geom, 7)::json" if geometry else "NULL"} AS geometry, ST_AsGeoJSON(pt, 7)::json AS point FROM gaz.feature WHERE feature_id = %s""", [fid]).fetchone()
        if not f: raise HTTPException(404, 'feature not found')
        f['names'] = c.execute('SELECT name, name_type, lang, lower(valid_time) valid_from, upper(valid_time) valid_to, source_id FROM gaz.name WHERE feature_id=%s ORDER BY name_type, name', [fid]).fetchall()
        f['hierarchy'] = [dict(feature_id=r[0], cls=r[1], name=r[2]) if not isinstance(r, dict) else dict(feature_id=r['feature_id'], cls=r['class'], name=r['preferred_name']) for r in geocoder.hierarchy(c, fid)]
        f['located_in'] = c.execute("""SELECT r.b feature_id, g.preferred_name name, g.class, r.share FROM gaz.relation r JOIN gaz.feature g ON g.feature_id = r.b
                                       WHERE r.a=%s AND r.rel='located_in' ORDER BY r.share DESC NULLS LAST""", [fid]).fetchall()
        f['mentions'] = c.execute('SELECT count(*) n FROM gaz.mention WHERE feature_id=%s', [fid]).fetchone()['n']
        return f

@app.get('/api/gazetteer/reverse')
def gz_reverse(lon: float = Query(ge=-180, le=180), lat: float = Query(ge=-90, le=90), at: str | None = None):
    with pool.connection() as c: return geocoder.reverse(c, lon, lat, iso(at))

@app.get('/api/gazetteer/feature/{fid}/records')
def gz_records(fid: str, u: User = Depends(need('surveyor'))):
    with Tx(u) as c:
        rows = c.execute("""SELECT r.record_id, r.source_id, r.sheet, r.entry, r.raw_text, m.role, m.span, m.link_method FROM gaz.mention m JOIN gaz.record r USING (record_id)
                            WHERE m.feature_id = %s ORDER BY r.record_id""", [fid]).fetchall()
        audit(c, u, 'gazetteer.read_records', 'feature', fid, dict(n=len(rows)))
        return dict(feature_id=fid, records=rows)

@app.get('/api/geonames/{gid}')
def gn(gid: int):
    with pool.connection() as c: return geonames.lookup(c, gid)

@app.get('/api/stats')
def stats():
    with pool.connection() as c:
        c.row_factory = dict_row
        return dict(features=c.execute('SELECT class, count(*) n, count(geom) with_geometry FROM gaz.feature GROUP BY 1 ORDER BY 1').fetchall(),
                    names=c.execute('SELECT name_type, count(*) n FROM gaz.name GROUP BY 1 ORDER BY 2 DESC').fetchall(),
                    parcels=c.execute("SELECT town, count(*) FILTER (WHERE kind='mapped') mapped, count(*) FILTER (WHERE kind='reconstructed') reconstructed, count(*) FILTER (WHERE kind='proposed') proposed FROM cadastre.la_spatialunit_version GROUP BY 1 ORDER BY 1").fetchall())

# ---------------- 4D cadastre ----------------
@app.get('/api/parcels/asof')
def asof(town: str = Query(pattern='^(Nyeri|Kisii|Kitale)$'), valid: str | None = None, known: str | None = None, bbox: str | None = None, limit: int = Query(5000, le=8000)):
    v = iso(valid) or dt.date.today().isoformat(); k = iso(known) or dt.date.today().isoformat()
    bb = [float(x) for x in bbox.split(',')] if bbox else None
    if bb and len(bb) != 4: raise HTTPException(422, 'bbox must be minlon,minlat,maxlon,maxlat')
    with pool.connection() as c:
        r = c.execute("""SELECT json_build_object('type','FeatureCollection','valid',%s::text,'known',%s::text,'features', coalesce(json_agg(json_build_object('type','Feature','id', version_id,
            'properties', json_build_object('block', block, 'parcel_no', parcel_no, 'kind', kind, 'valid_from', lower(valid_time), 'valid_to', upper(valid_time)),
            'geometry', ST_AsGeoJSON(g, 7)::json)), '[]'::json)) FROM (SELECT * FROM cadastre.parcels_asof(%s, %s, %s::date + 1)
            WHERE (%s::float8 IS NULL OR g && ST_MakeEnvelope(%s, %s, %s, %s, 4326)) LIMIT %s) p""",
            [v, k, town, v, k] + ([bb[0]] + bb if bb else [None] * 5) + [limit]).fetchone()[0]
    return JSONResponse(r)

@app.get('/api/parcels/{fid}/history')
def history(fid: str, u: User = Depends(current_user)):
    m = re.match(r'^P-(NY|KS|KT)-(\w+)-(\d+)$', fid)
    if not m: raise HTTPException(404, 'not a parcel identifier')
    town = {'NY': 'Nyeri', 'KS': 'Kisii', 'KT': 'Kitale'}[m.group(1)]
    with Tx(u) as c:
        vers = c.execute("""SELECT version_id, kind, lower(valid_time) valid_from, upper(valid_time) valid_to, lower(recorded_time) recorded_from, upper(recorded_time) recorded_to, event_id,
                            round(ST_Area(g::geography)) area_m2 FROM cadastre.la_spatialunit_version WHERE town=%s AND block=%s AND parcel_no=%s ORDER BY recorded_from, valid_from""",
                         [town, m.group(2), int(m.group(3))]).fetchall()
        ev = c.execute("""SELECT e.event_id, e.type, e.parents, e.children, e.valid_date, e.recorded_date, s.sheet, s.entry, s.file_ref FROM cadastre.lineage_event e JOIN cadastre.la_administrativesource s USING (source_id)
                          WHERE e.town=%s AND e.block=%s AND (%s = ANY(e.parents) OR %s = ANY(e.children)) ORDER BY e.valid_date""", [town, m.group(2), int(m.group(3)), int(m.group(3))]).fetchall()
        if RANK[u.role] < RANK['surveyor']:
            for e in ev: e.pop('file_ref', None)
        return dict(feature_id=fid, versions=vers, events=ev, detail='full' if RANK[u.role] >= 2 else 'public')

# ---------------- service requests and payments ----------------
class RequestIn(BaseModel):
    service: str; feature_id: str; description: str = Field(default='', max_length=1000)

@app.post('/api/requests', status_code=201)
def create_request(b: RequestIn, u: User = Depends(need('citizen'))):
    with Tx(u) as c:
        fee = c.execute('SELECT fee_kes, label FROM app.fee_schedule WHERE service=%s', [b.service]).fetchone()
        if not fee: raise HTTPException(422, 'unknown service')
        f = c.execute("SELECT class, status FROM gaz.feature WHERE feature_id=%s", [b.feature_id]).fetchone()
        if not f or f['class'] != 'parcel': raise HTTPException(422, 'feature_id must be a parcel in the gazetteer')
        rid = 'REQ-' + dt.date.today().strftime('%Y%m%d') + '-' + secrets.token_hex(3).upper()
        st = 'awaiting_payment' if fee['fee_kes'] > 0 else 'submitted'
        c.execute('INSERT INTO app.service_request(request_id, user_id, service, feature_id, description, status) VALUES (%s,%s,%s,%s,%s,%s)', [rid, u.user_id, b.service, b.feature_id, b.description, st])
        c.execute('INSERT INTO app.request_event(request_id, actor, from_status, to_status, note) VALUES (%s,%s,NULL,%s,%s)', [rid, u.user_id, st, 'request lodged'])
        bill = None
        if fee['fee_kes'] > 0:
            bill = gateway.create_bill(rid, fee['fee_kes'], fee['label'], u.username)
            c.execute('INSERT INTO app.payment(request_id, provider, bill_ref, amount_kes) VALUES (%s,%s,%s,%s)', [rid, gateway.name, bill['bill_ref'], fee['fee_kes']])
        audit(c, u, 'request.create', 'service_request', rid, dict(service=b.service, feature_id=b.feature_id, fee=float(fee['fee_kes'])))
        # anyone watching the parcel is told that a search or other request was lodged on it (cf. Ardhisasa owner notification)
        c.execute('SELECT app.notify_watchers(%s, %s, %s, %s, %s)', [b.feature_id, 'request.lodged', f"{fee['label']} requested on {b.feature_id}", rid, u.user_id])
    return dict(request_id=rid, status=st, bill=bill)

@app.get('/api/requests')
def list_requests(u: User = Depends(need('citizen'))):
    with Tx(u) as c:
        return c.execute("""SELECT r.request_id, r.service, r.feature_id, r.status, r.created_at, r.updated_at, r.result, a.username, p.bill_ref, p.status payment_status, p.amount_kes
                            FROM app.service_request r JOIN app.account a USING (user_id) LEFT JOIN app.payment p USING (request_id) ORDER BY r.created_at DESC LIMIT 500""").fetchall()

@app.get('/api/requests/{rid}')
def get_request(rid: str, u: User = Depends(need('citizen'))):
    with Tx(u) as c:
        r = c.execute('SELECT * FROM app.service_request WHERE request_id=%s', [rid]).fetchone()
        if not r: raise HTTPException(404, 'request not found')
        r['events'] = c.execute('SELECT at, from_status, to_status, note FROM app.request_event WHERE request_id=%s ORDER BY event_id', [rid]).fetchall()
        r['payments'] = c.execute('SELECT bill_ref, amount_kes, status, paid_at, provider_ref FROM app.payment WHERE request_id=%s', [rid]).fetchall()
        return r

@app.post('/sandbox/ecitizen/pay/{bill_ref}')
def sandbox_pay(bill_ref: str, outcome: str = 'settled', u: User = Depends(need('citizen'))):
    """Stands in for the citizen paying on the gateway. The gateway's signed callback is then delivered to /api/payments/callback."""
    if outcome not in ('settled', 'failed'): raise HTTPException(422, 'outcome must be settled or failed')
    with Tx(u) as c:
        p = c.execute('SELECT p.request_id, p.amount_kes FROM app.payment p JOIN app.service_request r USING (request_id) WHERE p.bill_ref=%s', [bill_ref]).fetchone()
        if not p: raise HTTPException(404, 'unknown bill')
    body, sig = gateway.settle(bill_ref, p['request_id'], p['amount_kes'], outcome)
    return payment_callback_core(body, sig)

@app.post('/api/payments/callback')
async def payment_callback(request: Request, x_signature: str | None = Header(default=None)):
    return payment_callback_core(await request.body(), x_signature)

def payment_callback_core(body: bytes, sig: str | None):
    system = User(user_id=None, username='ecitizen-gateway', role='registrar')
    if not gateway.verify_callback(body, sig):
        with Tx(system) as c: audit(c, system, 'payment.callback_rejected', 'payment', None, dict(reason='bad signature'))
        raise HTTPException(401, 'callback signature not valid')
    d = json.loads(body)
    with Tx(system) as c:
        p = c.execute('SELECT * FROM app.payment WHERE bill_ref=%s FOR UPDATE', [d['bill_ref']]).fetchone()
        if not p: raise HTTPException(404, 'unknown bill')
        if p['status'] == 'paid': return dict(bill_ref=p['bill_ref'], status='paid', duplicate=True)
        if abs(float(p['amount_kes']) - float(d['amount_kes'])) > 0.001: raise HTTPException(422, 'amount does not match the bill')
        new = 'paid' if d['status'] == 'settled' else 'failed'
        c.execute('UPDATE app.payment SET status=%s, paid_at=CASE WHEN %s=%s THEN now() END, provider_ref=%s, callback=%s WHERE bill_ref=%s', [new, new, 'paid', d.get('provider_ref'), json.dumps(d), d['bill_ref']])
        if new == 'paid':
            c.execute("UPDATE app.service_request SET status='in_review', updated_at=now() WHERE request_id=%s AND status='awaiting_payment'", [p['request_id']])
            c.execute("INSERT INTO app.request_event(request_id, actor, from_status, to_status, note) VALUES (%s,NULL,'awaiting_payment','in_review','payment confirmed by gateway')", [p['request_id']])
        audit(c, system, 'payment.' + new, 'payment', d['bill_ref'], dict(request_id=p['request_id'], amount=d['amount_kes']))
    return dict(bill_ref=d['bill_ref'], status=new, duplicate=False)

class DecideIn(BaseModel):
    decision: str = Field(pattern='^(completed|rejected)$'); note: str = Field(default='', max_length=1000)

@app.post('/api/requests/{rid}/decide')
def decide_request(rid: str, b: DecideIn, u: User = Depends(need('registrar'))):
    with Tx(u) as c:
        r = c.execute('SELECT * FROM app.service_request WHERE request_id=%s FOR UPDATE', [rid]).fetchone()
        if not r: raise HTTPException(404, 'request not found')
        if r['status'] not in ('in_review', 'submitted', 'paid'): raise HTTPException(409, f"request is {r['status']}; only paid or submitted requests can be decided")
        result = None
        if b.decision == 'completed' and r['service'] == 'official_search':
            f = c.execute("SELECT preferred_name, status, lower(valid_time) vf, upper(valid_time) vt FROM gaz.feature WHERE feature_id=%s", [r['feature_id']]).fetchone()
            result = dict(parcel=f['preferred_name'], status=f['status'], valid_from=str(f['vf']) if f['vf'] else None, valid_to=str(f['vt']) if f['vt'] else None,
                          note='Test-platform search result from research data; not an official search certificate.')
        c.execute('UPDATE app.service_request SET status=%s, updated_at=now(), assigned_to=%s, result=%s WHERE request_id=%s', [b.decision, u.user_id, json.dumps(result) if result else None, rid])
        c.execute('INSERT INTO app.request_event(request_id, actor, from_status, to_status, note) VALUES (%s,%s,%s,%s,%s)', [rid, u.user_id, r['status'], b.decision, b.note])
        audit(c, u, 'request.decide', 'service_request', rid, dict(decision=b.decision))
        c.execute('INSERT INTO app.notification(user_id, feature_id, kind, message, ref) VALUES (%s,%s,%s,%s,%s)',
                  [r['user_id'], r['feature_id'], 'request.' + b.decision, f"Your request {rid} was {b.decision}", rid])
    return dict(request_id=rid, status=b.decision, result=result)

@app.get('/api/reports/requests')
def report_requests(u: User = Depends(need('registrar'))):
    with Tx(u) as c:
        return dict(by_status=c.execute('SELECT status, count(*) n FROM app.service_request GROUP BY 1 ORDER BY 1').fetchall(),
                    by_service=c.execute('SELECT service, count(*) n FROM app.service_request GROUP BY 1 ORDER BY 1').fetchall(),
                    by_town=c.execute('SELECT f.town, count(*) n FROM app.service_request r JOIN gaz.feature f USING (feature_id) GROUP BY 1 ORDER BY 1').fetchall(),
                    revenue_kes=c.execute("SELECT coalesce(sum(amount_kes),0) s FROM app.payment WHERE status='paid'").fetchone()['s'],
                    median_turnaround_min=c.execute("""SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM updated_at - created_at)) / 60)::numeric, 2) m
                                                       FROM app.service_request WHERE status IN ('completed','rejected')""").fetchone()['m'])

# ---------------- feedback and updates ----------------
class FeedbackIn(BaseModel):
    kind: str = Field(pattern='^(name_correction|missing_name|attribute_error|geometry_issue|other)$')
    feature_id: str | None = None; proposed_name: str | None = Field(default=None, max_length=120); comment: str = Field(min_length=5, max_length=2000)
    geometry: dict | None = None

@app.post('/api/feedback', status_code=201)
def create_feedback(b: FeedbackIn, u: User = Depends(need('citizen'))):
    with Tx(u) as c:
        if b.feature_id and not c.execute('SELECT 1 FROM gaz.feature WHERE feature_id=%s', [b.feature_id]).fetchone(): raise HTTPException(422, 'unknown feature')
        if b.kind in ('name_correction', 'missing_name') and not b.proposed_name: raise HTTPException(422, 'proposed_name is required for name feedback')
        if b.kind == 'geometry_issue':
            if not b.geometry or not b.feature_id: raise HTTPException(422, 'geometry feedback needs a parcel and a geometry')
            ok = c.execute("""SELECT ST_IsValid(g) AND GeometryType(g) IN ('POLYGON','MULTIPOLYGON') AND ST_Intersects(g, (SELECT geom FROM gaz.feature WHERE feature_id=%s)) v
                              FROM (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326) g) x""", [b.feature_id, json.dumps(b.geometry)]).fetchone()['v']
            if not ok: raise HTTPException(422, 'geometry must be a valid polygon that overlaps the parcel')
        fid = c.execute("""INSERT INTO app.feedback(user_id, kind, feature_id, proposed_name, comment, geom) VALUES (%s,%s,%s,%s,%s,
                           CASE WHEN %s::text IS NULL THEN NULL ELSE ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326) END) RETURNING feedback_id""",
                        [u.user_id, b.kind, b.feature_id, b.proposed_name, b.comment, json.dumps(b.geometry) if b.geometry else None, json.dumps(b.geometry) if b.geometry else None]).fetchone()['feedback_id']
        audit(c, u, 'feedback.create', 'feedback', str(fid), dict(kind=b.kind, feature_id=b.feature_id))
    return dict(feedback_id=fid, status='open')

@app.get('/api/feedback')
def list_feedback(status: str | None = None, u: User = Depends(need('citizen'))):
    with Tx(u) as c:
        return c.execute("""SELECT f.feedback_id, f.kind, f.feature_id, f.proposed_name, f.comment, f.status, f.created_at, f.decided_at, f.decision_note, f.applied_ref, a.username
                            FROM app.feedback f JOIN app.account a USING (user_id) WHERE (%s::text IS NULL OR f.status=%s) ORDER BY f.created_at DESC LIMIT 500""", [status, status]).fetchall()

class FeedbackDecision(BaseModel):
    decision: str = Field(pattern='^(accepted|rejected)$'); note: str = Field(default='', max_length=1000)

@app.post('/api/feedback/{fid}/decide')
def decide_feedback(fid: int, b: FeedbackDecision, u: User = Depends(need('surveyor'))):
    with Tx(u) as c:
        f = c.execute('SELECT * FROM app.feedback WHERE feedback_id=%s FOR UPDATE', [fid]).fetchone()
        if not f: raise HTTPException(404, 'feedback not found')
        if f['status'] != 'open': raise HTTPException(409, 'feedback already decided')
        if f['kind'] in ('name_correction', 'missing_name') and RANK[u.role] < RANK['registrar']: raise HTTPException(403, 'name changes are decided by a registrar')
        applied = None; status = b.decision
        if b.decision == 'accepted':
            if f['kind'] in ('name_correction', 'missing_name'):
                nid = c.execute("""INSERT INTO gaz.name(feature_id, name, name_norm, name_type, source_id, fclass) SELECT %s, %s, gaz.norm(%s), 'alias', 'FEEDBACK', class FROM gaz.feature WHERE feature_id=%s
                                   RETURNING name_id""", [f['feature_id'], f['proposed_name'], f['proposed_name'], f['feature_id']]).fetchone()['name_id']
                applied = f'gaz.name:{nid}'; status = 'applied'
            elif f['kind'] == 'geometry_issue':
                m = re.match(r'^P-(NY|KS|KT)-(\w+)-(\d+)$', f['feature_id'])
                town = {'NY': 'Nyeri', 'KS': 'Kisii', 'KT': 'Kitale'}[m.group(1)]
                vid = c.execute("""INSERT INTO cadastre.la_spatialunit_version(town, block, parcel_no, kind, valid_time, recorded_time, g)
                                   SELECT %s, %s, %s, 'proposed', daterange(current_date, NULL), tstzrange(now(), NULL), ST_Multi(%s::geometry) RETURNING version_id""",
                                [town, m.group(2), int(m.group(3)), f['geom']]).fetchone()['version_id']
                applied = f'cadastre.la_spatialunit_version:{vid} (proposed, no legal effect)'; status = 'applied'
        c.execute('UPDATE app.feedback SET status=%s, reviewer=%s, decision_note=%s, decided_at=now(), applied_ref=%s WHERE feedback_id=%s', [status, u.user_id, b.note, applied, fid])
        audit(c, u, 'feedback.' + status, 'feedback', str(fid), dict(applied=applied))
        if f['feature_id']:
            what = {'applied': 'accepted and applied', 'accepted': 'accepted', 'rejected': 'rejected'}.get(status, status)
            c.execute('SELECT app.notify_watchers(%s, %s, %s, %s, %s)', [f['feature_id'], 'feedback.' + status, f"A {f['kind'].replace('_', ' ')} report on {f['feature_id']} was {what}", str(fid), f['user_id']])
            c.execute('INSERT INTO app.notification(user_id, feature_id, kind, message, ref) VALUES (%s,%s,%s,%s,%s)',
                      [f['user_id'], f['feature_id'], 'feedback.' + status, f"Your report {fid} was {what}", str(fid)])
    return dict(feedback_id=fid, status=status, applied=applied)

# ---------------- audit ----------------
@app.get('/api/audit')
def audit_list(limit: int = Query(100, le=1000), u: User = Depends(need('admin'))):
    with Tx(u) as c: return c.execute('SELECT seq, at, user_id, role, action, object_type, object_id, details, hash FROM app.audit_log ORDER BY seq DESC LIMIT %s', [limit]).fetchall()

@app.get('/api/audit/verify')
def audit_verify(u: User = Depends(need('admin'))):
    with Tx(u) as c:
        r = c.execute('SELECT * FROM app.audit_verify()').fetchone()
        return dict(rows=r['rows'], broken_at=r['broken_at'], intact=r['broken_at'] is None)

# ---------------- OGC services ----------------
MS_ENV = dict(os.environ, MAPSERVER_CONFIG_FILE=os.path.join(ROOT, 'ogc', 'mapserver.conf'), REQUEST_METHOD='GET')
@app.get('/ogc/ms')
def mapserver(request: Request):
    return mapcache.serve(list(request.query_params.multi_items()), lambda: _mapserv('map=' + MAPFILE + '&' + str(request.url.query), ''), _data_version)

@app.get('/ogc/ms/ogcapi/{rest:path}')
def ogcapi(rest: str, request: Request):
    """OGC API - Features, served by MapServer through the map alias."""
    return _mapserv(str(request.url.query), '/cadastre/ogcapi/' + rest)

def _mapserv(qs, path_info):
    env = dict(MS_ENV, QUERY_STRING=qs)
    if path_info: env.update(PATH_INFO=path_info, SCRIPT_NAME='/ogc/ms', HTTP_HOST='localhost:8000', SERVER_NAME='localhost', SERVER_PORT='8000')
    p = subprocess.run(['mapserv'], env=env, capture_output=True, timeout=60)
    out = p.stdout; i = out.find(b'\r\n\r\n'); j = 4
    if i < 0: i = out.find(b'\n\n'); j = 2
    head, body = out[:i].decode(errors='replace'), out[i + j:]
    ct = 'text/plain'; hdr = {}
    for line in head.splitlines():
        if ':' in line:
            k, v = line.split(':', 1)
            if k.lower() == 'content-type': ct = v.strip()
            elif k.lower() == 'content-disposition': hdr['Content-Disposition'] = v.strip()
    # proposed versions change whenever feedback is decided; other map requests are keyed by their dates
    hdr['Cache-Control'] = 'no-store' if 'proposed' in qs.lower() else 'public, max-age=300'
    return Response(body, media_type=ct, headers=hdr)

_mapserv = mapcache.limited(_mapserv)
_ver = [0.0, None]
def _data_version():
    """Latest map-changing audit entry (logins, reads and messages excluded); re-read at most every 5 s."""
    if time.time() - _ver[0] > 5:
        with pool.connection() as c:
            _ver[1] = c.execute("""SELECT coalesce(max(seq), 0) FROM app.audit_log WHERE NOT (action LIKE ANY (ARRAY['auth.%%','account.%%',
                'ussd.%%','sms.%%','watch.%%','dpa.%%','gazetteer.read%%','payment.%%']))""").fetchone()[0]
        _ver[0] = time.time()
    return _ver[1]

def _warm_tiles():
    import urllib.parse as _up
    towns = {}
    layers_for = {'MUN-NY': ('Nyeri', 'ny_s2_2020'), 'MUN-KS': ('Kisii', 'ks_s2_2020'), 'MUN-KT': ('Kitale', 'kt_ortho')}
    html = open(os.path.join(ROOT, 'web', 'dist', 'index.html'), encoding='utf-8').read()
    d = dict(re.findall(r'id="(valid|known)" type="date" value="([0-9-]+)"', html))
    eat_day = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)).date().isoformat()
    utc_day = dt.datetime.now(dt.timezone.utc).date().isoformat()
    days = [d['valid']] if d.get('valid') else (list(dict.fromkeys([eat_day, utc_day])))
    try:
        with pool.connection() as c:
            for fid, (town, base) in layers_for.items():
                r = c.execute("SELECT ST_XMin(b), ST_YMin(b), ST_XMax(b), ST_YMax(b) FROM (SELECT ST_Transform(ST_Envelope(geom), 3857) b FROM gaz.feature WHERE feature_id=%s) q", [fid]).fetchone()
                if r and r[0] is not None:
                    w, h = r[2] - r[0], r[3] - r[1]          # the opening view reaches beyond the town boundary
                    box = (r[0] - w, r[1] - h, r[2] + w, r[3] + h)
                    lay = [('parcels', 'image/png', (('town', town), ('valid', day), ('known', d.get('known', day)))) for day in days]
                    lay += [(base, 'image/jpeg', ()), ('blocks', 'image/png', ()), ('places', 'image/png', ()), ('proposed', 'image/png', ())]
                    towns[fid] = (box, (r[0], r[1], r[2], r[3]), lay)
    except Exception as e:
        print('[tiles] warm-up skipped:', e, flush=True); return
    mapcache.warm(towns, lambda q: mapcache.serve(q, lambda: _mapserv('map=' + MAPFILE + '&' + _up.urlencode(q), ''), _data_version))

if os.environ.get('O3_TILE_WARMUP', '1' if os.environ.get('O3_HOSTED') == '1' else '0') == '1':
    _warm_tiles()

import ext
ext.install(app, pool, Tx, current_user, need, audit, User)
national.install(app, pool, Tx, current_user, need, audit, User, geocoder)
hosted.install(app, pool, Tx, current_user, need, audit, User, SECRET, TOKEN_MIN)
portal.install(app, pool, Tx, User, audit, hosted.OPEN_SIGNUP)
import intl   # additions drawn from comparable platforms (see docs/O3_ADDITIONS.md)
intl.install(app, pool, Tx, current_user, need, audit, User, geocoder)
import lodgement, valuation   # December 2026: survey plan lodgement with automatic checks; land value records (ISO 19152-4)
lodgement.install(app, pool, Tx, current_user, need, audit, User)
valuation.install(app, pool, Tx, current_user, need, audit, User)
import buildings   # December 2026: OpenStreetMap building footprints for the 3D view and draft sectional plans
buildings.install(app, pool, Tx, current_user, need, audit, User)
import opendata   # December 2026: Overture buildings, Google 2.5D heights and the Copernicus DEM (data/open)
opendata.install(app, pool, Tx, current_user, need, audit, User)

from a2wsgi import WSGIMiddleware
from processes import PROCESSES
from pywps import Service
wps = Service(PROCESSES, [os.path.join(ROOT, 'wps', 'pywps.cfg')])
app.mount('/ogc/wps', WSGIMiddleware(wps))
app.mount('/app', StaticFiles(directory=os.path.join(ROOT, 'web', 'dist'), html=True), name='web')
@app.get('/')
def root(): return RedirectResponse('/app/')
@app.get('/api/health')
def health():
    with pool.connection() as c: return dict(status='ok', postgis=c.execute('SELECT postgis_lib_version()').fetchone()[0], time=dt.datetime.now().isoformat())
