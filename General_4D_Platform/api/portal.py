"""Self-service accounts: create an account with identity and phone verification, sign in with ID number, phone or
e-mail, and reset a forgotten password with a code sent by SMS.

The flow follows the national pattern (eCitizen, Ardhisasa, IremboGov): account type, identity number with first name
and year of birth, mobile number confirmed with a one-time code, e-mail address, password and consent. Professional
roles are requested at sign-up and approved by an administrator, as Ardhisasa does for its professional accounts.

Identity numbers are never stored: only a keyed hash (for uniqueness and sign-in) and the last three characters
(so the holder can recognise the record). Unfinished registrations are deleted after one day.

No SMS gateway is connected to the research deployment. Codes are written to app.sms_outbox like every other message,
and, while O3_SMS_GATEWAY is unset, also returned to the page in a clearly marked test-mode notice.
"""
import os, re, hmac, hashlib, secrets, json, time, datetime as dt, collections, threading
import bcrypt
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from pydantic import BaseModel, Field

GATEWAY = bool(os.environ.get('O3_SMS_GATEWAY'))
CODE_MIN = 10                    # minutes a code stays valid
MAX_TRIES = 5
PROFESSIONS = {'surveyor': ('Licensed surveyor', 'surveyor'), 'advocate': ('Advocate of the High Court', None),
               'valuer': ('Registered valuer', None), 'planner': ('Registered physical planner', None),
               'county': ('County land officer', None)}
ID_RULES = {'individual': ('national_id', r'^\d{6,9}$'), 'resident': ('alien_id', r'^\d{6,10}$'),
            'organisation': ('business_reg', r'^[A-Z0-9][A-Z0-9/-]{4,23}$')}
NAME = r"^[A-Za-zÀ-ÿ' .-]{2,40}$"

_hits = collections.defaultdict(collections.deque); _lock = threading.Lock()
def _limit(key, n, seconds):
    now = time.time()
    with _lock:
        q = _hits[key]
        while q and q[0] < now - seconds: q.popleft()
        if len(q) >= n: return False
        q.append(now); return True


def norm_phone(s):
    """Kenyan numbers to +254XXXXXXXXX; other numbers must already be in international form."""
    d = re.sub(r'[\s()-]', '', s or '')
    if re.fullmatch(r'0[17]\d{8}', d): return '+254' + d[1:]
    if re.fullmatch(r'254[17]\d{8}', d): return '+' + d
    if re.fullmatch(r'\+254[17]\d{8}', d): return d
    if re.fullmatch(r'\+(?!254)\d{8,15}', d): return d
    return None


def norm_id(s): return re.sub(r'\s', '', (s or '')).upper()


class Fields(Exception):
    def __init__(self, errors): self.errors = errors


def install(app, pool, Tx, User, audit, open_signup):
    key_cache = {}

    def id_key():
        if 'k' not in key_cache:
            with pool.connection() as c:
                key_cache['k'] = c.execute("SELECT value FROM app.keyring WHERE name='id_hash'").fetchone()[0].encode()
        return key_cache['k']

    def id_hash(s): return hmac.new(id_key(), norm_id(s).encode(), hashlib.sha256).hexdigest()
    def code_hash(ver, code): return hmac.new(id_key(), f'{ver}:{code}'.encode(), hashlib.sha256).hexdigest()

    app.state.identity = dict(norm_phone=norm_phone, id_hash=id_hash)   # used by the sign-in endpoint

    @app.exception_handler(Fields)
    def _fields(request, e): return JSONResponse({'detail': 'check the highlighted fields', 'errors': e.errors}, status_code=422)

    def send_code(c, ver_id, phone, purpose, lang):
        code = '%06d' % secrets.randbelow(10 ** 6)
        msg = (f'4D Land Admin: msimbo wako ni {code}. Unatumika dakika {CODE_MIN}. Usimpe mtu yeyote.' if lang == 'sw'
               else f'4D Land Admin: your code is {code}. It is valid for {CODE_MIN} minutes. Do not share it.')
        c.execute('INSERT INTO app.sms_outbox(phone, message, kind, ref) VALUES (%s,%s,%s,%s)', [phone, msg, 'otp.' + purpose, ver_id])
        return code

    def check_password(pw, errors, field='password'):
        if len(pw) < 10: errors[field] = 'use at least 10 characters'
        elif not (re.search(r'[A-Za-z]', pw) and re.search(r'\d', pw)): errors[field] = 'use letters and at least one number'

    # ---------------- create an account ----------------
    class Start(BaseModel):
        account_type: str = Field(pattern='^(individual|resident|organisation)$')
        id_number: str = ''; first_name: str = ''; last_name: str = ''; birth_year: int | None = None
        org_name: str = ''; phone: str = ''; email: str = ''; lang: str = Field(default='en', pattern='^(en|sw)$')
        website: str = ''          # left empty by people; filled in by form-filling robots

    @app.post('/api/register/start')
    def reg_start(b: Start, request: Request):
        if not open_signup: raise HTTPException(403, 'accounts are created by the administrator')
        ip = request.client.host if request.client else '-'
        if b.website: raise HTTPException(400, 'request refused')
        if not _limit('reg:' + ip, 20, 600): raise HTTPException(429, 'too many attempts from this connection; try again in a few minutes')
        e = {}
        id_type, rule = ID_RULES[b.account_type]
        idn = norm_id(b.id_number)
        if not re.fullmatch(rule, idn):
            e['id_number'] = {'individual': 'enter the 6 to 9 digits of your national ID card',
                              'resident': 'enter the number on your alien or foreign certificate',
                              'organisation': 'enter the registration number, for example PVT-AB1234 or CPR/2015/123456'}[b.account_type]
        if b.account_type == 'organisation':
            if not (3 <= len(b.org_name.strip()) <= 120): e['org_name'] = 'enter the registered name of the organisation'
        else:
            if not re.fullmatch(NAME, b.first_name.strip()): e['first_name'] = 'enter your first name as it appears on your ID'
            if not re.fullmatch(NAME, b.last_name.strip()): e['last_name'] = 'enter your last name as it appears on your ID'
            y = dt.date.today().year
            if not b.birth_year or not (1900 <= b.birth_year <= y): e['birth_year'] = 'enter your year of birth, for example 1988'
            elif b.birth_year > y - 18: e['birth_year'] = 'you must be 18 or older to hold an account'
        if b.account_type == 'organisation' and not re.fullmatch(NAME, b.first_name.strip()):
            e['first_name'] = 'enter the first name of the person managing the account'
        phone = norm_phone(b.phone)
        if not phone: e['phone'] = 'enter a mobile number like 0712 345 678 or +254 712 345 678'
        email = b.email.strip().lower()
        if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[A-Za-z]{2,}', email): e['email'] = 'enter an e-mail address like name@example.com'
        if e: raise Fields(e)
        if not _limit('regphone:' + phone, 4, 3600): raise HTTPException(429, 'too many codes sent to this number; try again later')
        h = id_hash(idn)
        with Tx(User()) as c:
            dup = c.execute('SELECT id_hash=%s AS same_id, phone=%s AS same_phone, lower(email)=%s AS same_email FROM app.account '
                            'WHERE id_hash=%s OR phone=%s OR lower(email)=%s LIMIT 1', [h, phone, email, h, phone, email]).fetchone()
            if dup:
                if dup['same_id']: e['id_number'] = 'an account already exists for this number; sign in or reset your password'
                elif dup['same_phone']: e['phone'] = 'this number is already linked to an account'
                else: e['email'] = 'this e-mail address is already linked to an account'
                raise Fields(e)
            ver = secrets.token_urlsafe(18)
            name = b.org_name.strip() if b.account_type == 'organisation' else f'{b.first_name.strip()} {b.last_name.strip()}'
            payload = dict(account_type=b.account_type, id_type=id_type, id_hash=h, id_hint=idn[-3:], first_name=b.first_name.strip(),
                           last_name=b.last_name.strip(), birth_year=b.birth_year, display_name=name, email=email, lang=b.lang)
            code = send_code(c, ver, phone, 'register', b.lang)
            c.execute("INSERT INTO app.verification(ver_id, purpose, payload, phone, code_hash, expires) VALUES (%s,'register',%s,%s,%s, now() + %s * interval '1 minute')",
                      [ver, json.dumps(payload), phone, code_hash(ver, code), CODE_MIN])
        out = dict(ver_id=ver, phone_masked=phone[:-7] + '•••' + phone[-4:], minutes=CODE_MIN)
        if not GATEWAY: out['test_code'] = code
        return out

    class Verify(BaseModel):
        ver_id: str; code: str = Field(pattern=r'^\s*\d{6}\s*$')

    def check_code(c, b, purpose):
        v = c.execute('SELECT * FROM app.verification WHERE ver_id=%s AND purpose=%s FOR UPDATE', [b.ver_id, purpose]).fetchone()
        if not v or v['used_at']: raise HTTPException(410, 'this code request is no longer valid; start again')
        if v['expires'] < dt.datetime.now(dt.timezone.utc): raise HTTPException(410, 'the code has expired; ask for a new one')
        if v['attempts'] >= MAX_TRIES: raise HTTPException(429, 'too many wrong codes; ask for a new one')
        if not hmac.compare_digest(v['code_hash'], code_hash(b.ver_id, b.code.strip())):
            c.execute('UPDATE app.verification SET attempts=attempts+1 WHERE ver_id=%s', [b.ver_id])
            return None, MAX_TRIES - v['attempts'] - 1
        return v, None

    @app.post('/api/register/verify')
    def reg_verify(b: Verify):
        with Tx(User()) as c:
            v, left = check_code(c, b, 'register')
            if v: c.execute('UPDATE app.verification SET verified_at=now(), expires=now() + interval \'30 minutes\' WHERE ver_id=%s', [b.ver_id])
        if not v: raise Fields({'code': f'that code is not right; {left} tries left' if left > 0 else 'too many wrong codes; ask for a new one'})
        return dict(ok=True)

    class Resend(BaseModel):
        ver_id: str

    @app.post('/api/register/resend')
    def reg_resend(b: Resend):
        with Tx(User()) as c:
            v = c.execute("SELECT * FROM app.verification WHERE ver_id=%s AND used_at IS NULL FOR UPDATE", [b.ver_id]).fetchone()
            if not v: raise HTTPException(410, 'this request is no longer valid; start again')
            if v['sends'] >= 3: raise HTTPException(429, 'no more codes can be sent for this request; start again later')
            if (dt.datetime.now(dt.timezone.utc) - v['created']).total_seconds() < 30 * v['sends']: raise HTTPException(429, 'wait a moment before asking for another code')
            code = send_code(c, b.ver_id, v['phone'], v['purpose'], (v['payload'] or {}).get('lang', 'en'))
            c.execute("UPDATE app.verification SET code_hash=%s, attempts=0, sends=sends+1, expires=now() + %s * interval '1 minute' WHERE ver_id=%s",
                      [code_hash(b.ver_id, code), CODE_MIN, b.ver_id])
        return dict(ok=True, **({} if GATEWAY else dict(test_code=code)))

    class Complete(BaseModel):
        ver_id: str; password: str = Field(max_length=128); consent: bool = False
        profession: str = Field(default='', pattern='^(|surveyor|advocate|valuer|planner|county)$'); profession_reg_no: str = Field(default='', max_length=40)

    @app.post('/api/register/complete', status_code=201)
    def reg_complete(b: Complete):
        e = {}
        check_password(b.password, e)
        if not b.consent: e['consent'] = 'you need to agree to the privacy notice to open an account'
        if b.profession and not re.fullmatch(r'[A-Za-z0-9/ .-]{2,40}', b.profession_reg_no.strip()): e['profession_reg_no'] = 'enter your practising or registration number'
        if e: raise Fields(e)
        with Tx(User()) as c:
            v = c.execute("SELECT * FROM app.verification WHERE ver_id=%s AND purpose='register' FOR UPDATE", [b.ver_id]).fetchone()
            if not v or v['used_at'] or not v['verified_at'] or v['expires'] < dt.datetime.now(dt.timezone.utc):
                raise HTTPException(410, 'your phone number has not been confirmed or the request has expired; start again')
            p = v['payload']
            if c.execute('SELECT 1 FROM app.account WHERE id_hash=%s OR phone=%s OR lower(email)=%s', [p['id_hash'], v['phone'], p['email']]).fetchone():
                raise HTTPException(409, 'an account with these details was opened in the meantime; sign in instead')
            base = re.sub(r'[^a-z]', '', (p.get('first_name') or p['display_name']).lower())[:12] or 'user'
            username = base + p['id_hint'].lower()
            while c.execute('SELECT 1 FROM app.account WHERE username=%s', [username]).fetchone():
                username = base + p['id_hint'].lower() + str(secrets.randbelow(90) + 10)
            pw = bcrypt.hashpw(b.password.encode(), bcrypt.gensalt(rounds=10)).decode()
            uid = c.execute("""INSERT INTO app.account(username, display_name, email, role, password_hash, phone, phone_verified_at, lang,
                    consent_version, consent_at, account_type, id_type, id_hash, id_hint, first_name, last_name, birth_year,
                    profession, profession_reg_no, profession_status, self_registered)
                VALUES (%s,%s,%s,'citizen',%s,%s,now(),%s,%s,now(),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true) RETURNING user_id""",
                [username, p['display_name'], p['email'], pw, v['phone'], p.get('lang', 'en'), os.environ.get('O3_PRIVACY_VERSION', '2026-12'),
                 p['account_type'], p['id_type'], p['id_hash'], p['id_hint'], p.get('first_name') or None, p.get('last_name') or None, p.get('birth_year'),
                 b.profession or None, b.profession_reg_no.strip() or None, 'pending' if b.profession else None]).fetchone()['user_id']
            c.execute('UPDATE app.verification SET used_at=now(), payload=%s WHERE ver_id=%s', ['{}', b.ver_id])
            audit(c, User(user_id=uid, username=username, role='citizen'), 'account.register', 'account', str(uid),
                  dict(account_type=p['account_type'], profession=b.profession or None))
        return dict(username=username, display_name=p['display_name'], profession_pending=bool(b.profession))

    # ---------------- forgotten password ----------------
    class Forgot(BaseModel):
        identifier: str = Field(min_length=3, max_length=120); lang: str = Field(default='en', pattern='^(en|sw)$')

    def find_account(c, ident):
        ident = ident.strip(); ph = norm_phone(ident)
        return c.execute('SELECT * FROM app.account WHERE active AND (username=%s OR lower(email)=lower(%s) OR phone=%s OR id_hash=%s) LIMIT 1',
                         [ident, ident, ph or '-', id_hash(ident)]).fetchone()

    @app.post('/api/password/forgot')
    def forgot(b: Forgot, request: Request):
        ip = request.client.host if request.client else '-'
        if not _limit('forgot:' + ip, 6, 600): raise HTTPException(429, 'too many attempts; try again in a few minutes')
        ver = secrets.token_urlsafe(18); out = dict(ver_id=ver, minutes=CODE_MIN)
        with Tx(User()) as c:
            a = find_account(c, b.identifier)
            if a and a['phone']:
                code = send_code(c, ver, a['phone'], 'reset', a.get('lang') or b.lang)
                c.execute("INSERT INTO app.verification(ver_id, purpose, user_id, phone, code_hash, expires) VALUES (%s,'reset',%s,%s,%s, now() + %s * interval '1 minute')",
                          [ver, a['user_id'], a['phone'], code_hash(ver, code), CODE_MIN])
                out['phone_masked'] = a['phone'][:-7] + '•••' + a['phone'][-4:]
                if not GATEWAY: out['test_code'] = code
        return out          # the same answer whether or not an account exists

    class Reset(BaseModel):
        ver_id: str; code: str = Field(pattern=r'^\s*\d{6}\s*$'); new_password: str = Field(max_length=128)

    @app.post('/api/password/reset')
    def reset(b: Reset):
        e = {}; check_password(b.new_password, e, 'new_password')
        if e: raise Fields(e)
        with Tx(User()) as c:
            try: v, left = check_code(c, Verify(ver_id=b.ver_id, code=b.code), 'reset')
            except HTTPException:
                raise HTTPException(410, 'this reset request is no longer valid; start again')
            if v:
                c.execute('UPDATE app.account SET password_hash=%s, failed_logins=0, locked_until=NULL WHERE user_id=%s',
                          [bcrypt.hashpw(b.new_password.encode(), bcrypt.gensalt(rounds=10)).decode(), v['user_id']])
                c.execute('UPDATE app.verification SET used_at=now() WHERE ver_id=%s', [b.ver_id])
                a = c.execute('SELECT username, role FROM app.account WHERE user_id=%s', [v['user_id']]).fetchone()
                audit(c, User(user_id=v['user_id'], username=a['username'], role=a['role']), 'account.password_reset', 'account', str(v['user_id']))
        if not v: raise Fields({'code': f'that code is not right; {left} tries left' if left > 0 else 'too many wrong codes; start again'})
        return dict(ok=True)

    # ---------------- the sign-in and registration page ----------------
    WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'web', 'dist')

    @app.get('/signin', response_class=HTMLResponse)
    def signin_page():
        html = open(os.path.join(WEB, 'signin.html'), encoding='utf-8').read()
        return HTMLResponse(html.replace('__OPEN_SIGNUP__', 'true' if open_signup else 'false').replace('__TEST_MODE__', 'false' if GATEWAY else 'true'),
                            headers={'Cache-Control': 'no-store'})

    @app.get('/signin.{ext}')
    def signin_asset(ext: str):
        if ext not in ('js', 'css'): raise HTTPException(404)
        return FileResponse(os.path.join(WEB, 'signin.' + ext), media_type='text/javascript' if ext == 'js' else 'text/css',
                            headers={'Cache-Control': 'no-cache'})
