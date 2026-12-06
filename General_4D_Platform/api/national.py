"""National-readiness features, drawn from the worldwide review of land information services:
- Kenya Unique Parcel Identifier (KE-UPI) with a MOD 97-10 check (after Rwanda's UPI and India's Bhu-Aadhaar/ULPIN)
- USSD menu and SMS commands for feature phones, in English and Kiswahili (after Rwanda *651# and SMS alerts, eCitizen *2222#)
- a light HTML service that needs no JavaScript, for low bandwidth and basic browsers
- Mapbox vector tiles of the parcels valid on a date (smaller transfers for mobile data users)
- Data Protection Act 2019: privacy notice, consent, access to one's data, data-subject requests
- service-charter targets for requests and a charter report (after Ghana's turnaround targets)
- recurring (seasonal) rights, after the pastoral spatio-temporal rights proposed for Kenya's LADM profile
The USSD and SMS endpoints follow the form fields used by Kenyan USSD/SMS aggregators (sessionId, serviceCode, phoneNumber, text;
from, to, text). No live gateway is connected: outgoing SMS are written to app.sms_outbox.
"""
import re, json, html, datetime as dt
from fastapi import Depends, HTTPException, Query, Request, Form
from fastapi.responses import HTMLResponse, PlainTextResponse, Response, JSONResponse
from psycopg.rows import dict_row, tuple_row

UPI_RE = re.compile(r'^\d{3}-?\d{3}-?\d{2}-?\d{6}-?\d{2}$')
PHONE_RE = re.compile(r'^(?:\+?254|0)([17]\d{8})$')
USSD_MAX = 182          # characters a USSD screen can carry
PRIVACY_VERSION = '2026-12'

T = {
 'en': dict(welcome='Land information (test)', menu='1. Parcel status\n2. Parcel history\n3. Find a place\n4. Track my request\n5. SMS alerts for a parcel\n6. Verify an extract\n0. Exit',
            ask_code='Enter the extract code, e.g. 7KQ2M-9XPAH',
            ask_parcel='Enter parcel UPI or block and parcel, e.g. Gatua 463', ask_place='Enter a place name', ask_req='Enter request number, e.g. REQ-20261203-ABC123',
            not_found='No parcel found for "{q}". Check the number and try again.', no_place='No place found for "{q}".', bye='Asante. Goodbye.', invalid='Invalid choice.',
            status='{name} UPI {upi}. {state}. Area {area} m2. Versions {n}. Last change {last}.', current='In force since {d}', current_nd='In force', retired='Retired on {d}',
            history='{name}: ', hist_item='{d} {t}', no_events='no registered change',
            confirm_watch='Send SMS alerts on {name} to {phone}?\n1. Yes\n2. No', watching='Alerts on {name} will be sent to {phone}. Reply STOP {fid} to end.', cancelled='Cancelled.',
            req='Request {r}: {s}. Lodged {d}.', req_none='No request {r} for this phone number.',
            sms_help='Commands: SEARCH <parcel>, HISTORY <parcel>, WATCH <parcel>, STOP <parcel>, VERIFY <code>, LANG SW', stopped='Alerts on {fid} stopped.', lang_set='Language set to English.'),
 'sw': dict(welcome='Taarifa za ardhi (majaribio)', menu='1. Hali ya kipande\n2. Historia ya kipande\n3. Tafuta mahali\n4. Fuatilia ombi\n5. Arifa za SMS za kipande\n6. Thibitisha nakala\n0. Toka',
            ask_code='Weka msimbo wa nakala, mf. 7KQ2M-9XPAH',
            ask_parcel='Weka UPI ya kipande au block na nambari, mf. Gatua 463', ask_place='Weka jina la mahali', ask_req='Weka nambari ya ombi, mf. REQ-20261203-ABC123',
            not_found='Hakuna kipande kilichopatikana kwa "{q}". Kagua nambari ujaribu tena.', no_place='Hakuna mahali palipopatikana kwa "{q}".', bye='Asante. Kwaheri.', invalid='Chaguo si sahihi.',
            status='{name} UPI {upi}. {state}. Eneo {area} m2. Matoleo {n}. Badiliko la mwisho {last}.', current='Kinatumika tangu {d}', current_nd='Kinatumika', retired='Kilifutwa {d}',
            history='{name}: ', hist_item='{d} {t}', no_events='hakuna badiliko lililosajiliwa',
            confirm_watch='Tuma arifa za SMS za {name} kwa {phone}?\n1. Ndiyo\n2. Hapana', watching='Arifa za {name} zitatumwa kwa {phone}. Jibu STOP {fid} kusitisha.', cancelled='Imesitishwa.',
            req='Ombi {r}: {s}. Liliwasilishwa {d}.', req_none='Hakuna ombi {r} kwa nambari hii ya simu.',
            sms_help='Amri: TAFUTA <kipande>, HISTORIA <kipande>, FUATILIA <kipande>, STOP <kipande>, THIBITISHA <msimbo>, LANG EN', stopped='Arifa za {fid} zimesitishwa.', lang_set='Lugha imewekwa Kiswahili.'),
}
VERIFY = None   # extract verification, set by intl.install (W3C Verifiable Credentials research extracts)
EVENT_SW = {'subdivision/creation': 'ugawaji/kuundwa', 'subdivision': 'ugawaji', 'amalgamation': 'uunganishaji', 'creation': 'kuundwa', 'replacement': 'ubadilishaji', 'resurvey': 'upimaji upya'}
STATUS_SW = {'submitted': 'limewasilishwa', 'awaiting_payment': 'linasubiri malipo', 'paid': 'limelipiwa', 'in_review': 'linakaguliwa', 'completed': 'limekamilika', 'rejected': 'limekataliwa', 'cancelled': 'limefutwa'}

def phone_norm(p):
    m = PHONE_RE.match(re.sub(r'[\s-]', '', p or ''))
    return '+254' + m.group(1) if m else None

def mask(p): return p[:7] + '***' + p[-2:] if p else p

def upi_norm(s):
    d = re.sub(r'\D', '', s or '')
    return f'{d[0:3]}-{d[3:6]}-{d[6:8]}-{d[8:14]}-{d[14:16]}' if len(d) == 16 else None


def install(app, pool, Tx, current_user, need, audit, User, geocoder):

    def gsearch(c, *a, **k):
        rf = c.row_factory; c.row_factory = tuple_row
        try: return geocoder.search(c, *a, **k)
        finally: c.row_factory = rf

    def q1(c, sql, args=()):
        c.row_factory = dict_row
        return c.execute(sql, args).fetchone()

    # ---------------- parcel lookup shared by all channels ----------------
    def resolve_parcel(c, text):
        text = (text or '').strip()
        if not text: return None
        u = upi_norm(text) if UPI_RE.match(text.replace(' ', '')) else None
        if u:
            r = q1(c, 'SELECT feature_id FROM ladm.ke_parcel_upi WHERE upi=%s', [u])
            return r['feature_id'] if r else None
        if re.match(r'^P-(NY|KS|KT)-\w+-\d+$', text): return text
        res = gsearch(c, text, limit=5, classes=['parcel'])
        # never answer for a different parcel: the number typed must be the parcel number found
        num = re.search(r'(\d+)\s*$', text)
        res = [r for r in res if not num or r['feature_id'].rsplit('-', 1)[1] == str(int(num.group(1)))]
        return res[0]['feature_id'] if res else None

    def parcel_summary(c, fid, on=None):
        on = on or dt.date.today().isoformat()
        m = re.match(r'^P-(NY|KS|KT)-(\w+)-(\d+)$', fid or '')
        if not m: return None
        town = {'NY': 'Nyeri', 'KS': 'Kisii', 'KT': 'Kitale'}[m.group(1)]
        s = q1(c, """SELECT u.upi, u.block_name, u.county, count(v.*) n, min(lower(v.valid_time)) first_valid,
                       (SELECT round(ST_Area(x.g::geography)) FROM cadastre.la_spatialunit_version x WHERE x.town=u.town AND x.block=u.block AND x.parcel_no=u.parcel_no
                          AND x.kind <> 'proposed' AND NOT isempty(x.valid_time) AND x.recorded_time @> now() ORDER BY upper_inf(x.valid_time) DESC, upper(x.valid_time) DESC LIMIT 1) area,
                       bool_or(v.valid_time @> %s::date AND v.recorded_time @> now()) in_force,
                       max(upper(v.valid_time)) FILTER (WHERE NOT upper_inf(v.valid_time) AND v.recorded_time @> now()) ended,
                       bool_or(upper_inf(v.valid_time) AND v.recorded_time @> now()) open_ended
                     FROM ladm.ke_parcel_upi u JOIN cadastre.la_spatialunit_version v ON v.town=u.town AND v.block=u.block AND v.parcel_no=u.parcel_no
                     WHERE u.feature_id=%s AND v.kind <> 'proposed' AND NOT isempty(v.valid_time) GROUP BY u.upi, u.block_name, u.county, u.town, u.block, u.parcel_no""", [on, fid])
        if not s: return None
        c.row_factory = dict_row
        ev = c.execute("""SELECT type, valid_date FROM cadastre.lineage_event WHERE town=%s AND block=%s AND (%s = ANY(parents) OR %s = ANY(children)) ORDER BY valid_date""",
                       [town, m.group(2), int(m.group(3)), int(m.group(3))]).fetchall()
        s.update(feature_id=fid, parcel_no=int(m.group(3)), town=town, name=f"{s['block_name']} {int(m.group(3))}", events=ev,
                 last=str(max([e['valid_date'] for e in ev if e['valid_date']] or [s['first_valid']]) or '-'))
        return s

    def status_line(L, s):
        t = T[L]
        state = (t['current'].format(d=s['first_valid']) if s['first_valid'] else t['current_nd']) if s['open_ended'] else t['retired'].format(d=s['ended'] or '-')
        return t['status'].format(name=s['name'], upi=s['upi'], state=state, area=f"{int(s['area'] or 0):,}", n=s['n'], last=s['last'])

    def history_line(L, s, room=150):
        t = T[L]; items = []; seen = set()
        for e in reversed(s['events']):
            if (e['valid_date'], e['type']) in seen: continue
            seen.add((e['valid_date'], e['type']))
            tt = EVENT_SW.get(e['type'], e['type']) if L == 'sw' else e['type']
            items.append(t['hist_item'].format(d=e['valid_date'], t=tt))
        out = t['history'].format(name=s['name'])
        body = '; '.join(items) if items else t['no_events']
        while len(out + body) > room and items: items.pop(); body = '; '.join(items) + ' ...'
        return out + body

    # ---------------- KE-UPI ----------------
    @app.get('/api/upi/{upi}')
    def upi_lookup(upi: str):
        u = upi_norm(upi)
        if not u: raise HTTPException(422, 'a KE-UPI has 16 digits: county-section-block-parcel-check, e.g. 026-001-13-000463-30')
        with pool.connection() as c:
            if not c.execute('SELECT ladm.ke_upi_valid(%s)', [u]).fetchone()[0]: raise HTTPException(422, 'check digits do not match: the number was mistyped')
            r = q1(c, 'SELECT * FROM ladm.ke_parcel_upi WHERE upi=%s', [u])
        if not r: raise HTTPException(404, 'no parcel with this UPI')
        return r

    @app.get('/api/parcels/{fid}/upi')
    def parcel_upi(fid: str):
        with pool.connection() as c:
            r = q1(c, 'SELECT * FROM ladm.ke_parcel_upi WHERE feature_id=%s', [fid])
        if not r: raise HTTPException(404, 'not a registered parcel')
        return r

    @app.get('/api/parcels/{fid}/summary')
    def summary(fid: str, on: str | None = None, lang: str = Query('en', pattern='^(en|sw)$')):
        with pool.connection() as c:
            s = parcel_summary(c, fid, on)
        if not s: raise HTTPException(404, 'not a registered parcel')
        s['text'] = status_line(lang, s)
        return s

    # ---------------- USSD ----------------
    @app.post('/ussd', response_class=PlainTextResponse)
    def ussd(sessionId: str = Form(...), serviceCode: str = Form(''), phoneNumber: str = Form(...), text: str = Form('')):
        phone = phone_norm(phoneNumber)
        if not phone: return PlainTextResponse('END Invalid phone number / Nambari ya simu si sahihi.')
        parts = text.split('*') if text else []
        sysu = User(user_id=None, username='ussd', role='public')
        with Tx(sysu) as c:
            c.execute("""INSERT INTO app.ussd_session(session_id, phone) VALUES (%s,%s) ON CONFLICT (session_id) DO UPDATE SET last_seen=now(), steps=app.ussd_session.steps+1""", [sessionId, phone])
            out = ussd_step(c, phone, parts)
            if out.startswith('END'): audit(c, sysu, 'ussd.session', 'ussd', sessionId, dict(phone=mask(phone), path='*'.join(parts[:2]), steps=len(parts)))
        if len(out) > USSD_MAX: out = out[:USSD_MAX - 3] + '...'
        return PlainTextResponse(out)

    def ussd_step(c, phone, p):
        if not p: return 'CON Karibu / Welcome\n1. English\n2. Kiswahili'
        if p[0] not in ('1', '2'): return 'END Invalid choice / Chaguo si sahihi.'
        L = 'en' if p[0] == '1' else 'sw'; t = T[L]
        if len(p) == 1: return f"CON {t['welcome']}\n{t['menu']}"
        ch = p[1]
        if ch == '0': return 'END ' + t['bye']
        if ch not in ('1', '2', '3', '4', '5', '6') or (ch == '6' and not VERIFY): return 'END ' + t['invalid']
        if len(p) == 2: return 'CON ' + {'1': t['ask_parcel'], '2': t['ask_parcel'], '5': t['ask_parcel'], '3': t['ask_place'], '4': t['ask_req'], '6': t['ask_code']}[ch]
        q = p[2].strip()
        if ch == '6': return 'END ' + VERIFY(c, q, L)
        if ch in ('1', '2', '5'):
            fid = resolve_parcel(c, q); s = parcel_summary(c, fid) if fid else None
            if not s: return 'END ' + t['not_found'].format(q=q[:40])
            if ch == '1': return 'END ' + status_line(L, s)
            if ch == '2': return 'END ' + history_line(L, s, USSD_MAX - 4)
            if len(p) == 3: return 'CON ' + t['confirm_watch'].format(name=s['name'], phone=mask(phone))
            if p[3] != '1': return 'END ' + t['cancelled']
            c.execute('INSERT INTO app.sms_watch(phone, feature_id, lang) VALUES (%s,%s,%s) ON CONFLICT (phone, feature_id) DO UPDATE SET lang=EXCLUDED.lang', [phone, fid, L])
            return 'END ' + t['watching'].format(name=s['name'], phone=mask(phone), fid=fid)
        if ch == '3':
            res = gsearch(c, q, limit=3)
            if not res: return 'END ' + t['no_place'].format(q=q[:40])
            lines = []
            for r in res:
                w = c.execute("SELECT g.preferred_name AS n FROM gaz.relation r JOIN gaz.feature g ON g.feature_id=r.b WHERE r.a=%s AND r.rel='located_in' AND g.class='ward' ORDER BY r.share DESC NULLS LAST LIMIT 1", [r['feature_id']]).fetchone()
                lines.append(f"{r['name'][:38]} ({r['cls'].replace('_', ' ')}{', ' + w['n'] if w else ''}{', ' + r['town'] if r['town'] else ''})")
            return 'END ' + '\n'.join(lines)
        if ch == '4':
            r = q1(c, 'SELECT * FROM app.request_status_for_phone(%s, %s)', [q.upper(), phone])
            if not r: return 'END ' + t['req_none'].format(r=q.upper()[:30])
            st = STATUS_SW.get(r['status'], r['status']) if L == 'sw' else r['status'].replace('_', ' ')
            return 'END ' + t['req'].format(r=r['request_id'], s=st, d=r['created_at'].date().isoformat())

    # ---------------- SMS ----------------
    def sms_reply(c, phone, text):
        words = (text or '').strip().split(None, 1)
        cmd = words[0].upper() if words else ''; arg = words[1] if len(words) > 1 else ''
        L = (c.execute('SELECT lang FROM app.sms_watch WHERE phone=%s ORDER BY created DESC LIMIT 1', [phone]).fetchone() or {'lang': 'en'})['lang']
        if cmd in ('TAFUTA', 'HISTORIA', 'FUATILIA'): L = 'sw'
        if cmd in ('SEARCH', 'HISTORY', 'WATCH'): L = 'en'
        t = T[L]
        if cmd == 'LANG':
            L = 'sw' if arg.strip().upper() == 'SW' else 'en'
            c.execute('UPDATE app.sms_watch SET lang=%s WHERE phone=%s', [L, phone]); return T[L]['lang_set']
        if cmd in ('SEARCH', 'TAFUTA', 'HISTORY', 'HISTORIA', 'WATCH', 'FUATILIA'):
            fid = resolve_parcel(c, arg); s = parcel_summary(c, fid) if fid else None
            if not s: return t['not_found'].format(q=arg[:40])
            if cmd in ('SEARCH', 'TAFUTA'): return status_line(L, s)
            if cmd in ('HISTORY', 'HISTORIA'): return history_line(L, s, 160)
            c.execute('INSERT INTO app.sms_watch(phone, feature_id, lang) VALUES (%s,%s,%s) ON CONFLICT (phone, feature_id) DO UPDATE SET lang=EXCLUDED.lang', [phone, fid, L])
            return t['watching'].format(name=s['name'], phone=mask(phone), fid=fid)
        if cmd in ('VERIFY', 'THIBITISHA') and VERIFY:
            return VERIFY(c, arg, 'sw' if cmd == 'THIBITISHA' else ('en' if cmd == 'VERIFY' else L))
        if cmd in ('STOP', 'SIMAMISHA'):
            fid = resolve_parcel(c, arg) if arg else None
            if fid: c.execute('DELETE FROM app.sms_watch WHERE phone=%s AND feature_id=%s', [phone, fid])
            else: c.execute('DELETE FROM app.sms_watch WHERE phone=%s', [phone]); fid = 'all parcels' if L == 'en' else 'vipande vyote'
            return t['stopped'].format(fid=fid)
        return t['sms_help']

    @app.post('/sms/inbound')
    def sms_inbound(from_: str = Form(..., alias='from'), to: str = Form(''), text: str = Form(''), id: str = Form('')):
        phone = phone_norm(from_)
        if not phone: raise HTTPException(422, 'invalid sender number')
        sysu = User(user_id=None, username='sms', role='public')
        with Tx(sysu) as c:
            msg = sms_reply(c, phone, text)[:160]
            sid = c.execute('INSERT INTO app.sms_outbox(phone, message, kind, ref) VALUES (%s,%s,%s,%s) RETURNING sms_id', [phone, msg, 'reply', id or None]).fetchone()['sms_id']
            audit(c, sysu, 'sms.inbound', 'sms', str(sid), dict(phone=mask(phone), command=(text or '').split()[0].upper() if text else ''))
        return dict(reply=msg, sms_id=sid)

    @app.get('/api/sms/outbox')
    def sms_outbox(limit: int = Query(100, le=1000), u=Depends(need('admin'))):
        with Tx(u) as c:
            rows = c.execute('SELECT sms_id, phone, message, feature_id, kind, ref, created FROM app.sms_outbox ORDER BY sms_id DESC LIMIT %s', [limit]).fetchall()
        for r in rows: r['phone'] = mask(r['phone'])
        return rows

    # ---------------- light HTML service (no JavaScript) ----------------
    LITE = {'en': dict(title='Land information', search='Search', ph='Parcel UPI, block and parcel, or a place', date='On date', results='Results', none='Nothing found.',
                       versions='Versions', events='Registered changes', valid='Valid', recorded='Recorded', area='Area', back='New search', lang='Kiswahili', other='sw',
                       note='This light page works without JavaScript and on slow connections. Owners’ names are not shown.', privacy='Privacy notice',
                       upi='UPI', status='Status', inforce='in force', retired='retired', county='County', type='Type', date_h='Date', parents='Parents', children='Children',
                       sms='Get SMS alerts: send WATCH followed by the UPI.', none_ev='No registered change.'),
            'sw': dict(title='Taarifa za ardhi', search='Tafuta', ph='UPI ya kipande, block na kipande, au mahali', date='Tarehe', results='Matokeo', none='Hakuna kilichopatikana.',
                       versions='Matoleo', events='Mabadiliko yaliyosajiliwa', valid='Halali', recorded='Ilirekodiwa', area='Eneo', back='Tafuta upya', lang='English', other='en',
                       note='Ukurasa huu mwepesi unafanya kazi bila JavaScript na kwenye mtandao wa polepole. Majina ya wamiliki hayaonyeshwi.', privacy='Ilani ya faragha',
                       upi='UPI', status='Hali', inforce='kinatumika', retired='kimefutwa', county='Kaunti', type='Aina', date_h='Tarehe', parents='Vipande vya awali', children='Vipande vipya',
                       sms='Pata arifa za SMS: tuma FUATILIA ikifuatwa na UPI.', none_ev='Hakuna badiliko lililosajiliwa.')}
    CSS = ('body{font:16px/1.45 system-ui,sans-serif;margin:0;color:#1a1a1a;background:#fff}header,main,footer{max-width:42rem;margin:auto;padding:.6rem 1rem}'
           'header{background:#1f3864;color:#fff;max-width:none}header a{color:#fff}h1{font-size:1.25rem;margin:.2rem 0}h2{font-size:1.1rem}'
           'label{display:block;margin:.4rem 0 .1rem;font-weight:600}input{font-size:1rem;padding:.45rem;width:100%;box-sizing:border-box;border:1px solid #555}'
           'button{font-size:1rem;padding:.5rem 1rem;margin-top:.6rem;background:#1f3864;color:#fff;border:0}table{border-collapse:collapse;width:100%;font-size:.95rem}'
           'th,td{border-bottom:1px solid #bbb;text-align:left;padding:.3rem}a{color:#0b4f8a}.skip{position:absolute;left:-999px}.skip:focus{left:1rem;top:1rem;background:#fff;color:#000;padding:.3rem}'
           'small{color:#444}')

    def page(L, title, body):
        t = LITE[L]
        return HTMLResponse(f"""<!DOCTYPE html><html lang="{L}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} · {t['title']}</title><link rel="icon" href="/app/icon-192.png"><style>{CSS}</style></head><body><a class="skip" href="#main">{'Skip to content' if L == 'en' else 'Ruka hadi maudhui'}</a>
<header><h1>{t['title']}</h1><nav aria-label="{'Language' if L == 'en' else 'Lugha'}"><a href="/lite?lang={t['other']}" lang="{t['other']}">{t['lang']}</a></nav></header>
<main id="main">{body}</main><footer><p><small>{t['note']} <a href="/privacy?lang={L}">{t['privacy']}</a></small></p></footer></body></html>""",
                            headers={'Cache-Control': 'public, max-age=60'})

    def form(L, q='', on=''):
        t = LITE[L]
        return f"""<form method="get" action="/lite" role="search"><input type="hidden" name="lang" value="{L}"><label for="q">{t['search']}</label>
<input id="q" name="q" value="{html.escape(q)}" placeholder="{t['ph']}" autocomplete="off"><label for="on">{t['date']}</label>
<input id="on" name="on" type="date" value="{html.escape(on)}"><button type="submit">{t['search']}</button></form>"""

    @app.get('/lite', response_class=HTMLResponse)
    def lite(q: str = '', on: str = '', lang: str = Query('en', pattern='^(en|sw)$')):
        L = lang; t = LITE[L]
        if on and not re.match(r'^\d{4}-\d{2}-\d{2}$', on): on = ''
        body = form(L, q, on)
        if q.strip():
            with pool.connection() as c:
                fid = resolve_parcel(c, q) if (UPI_RE.match(q.replace(' ', '')) or re.search(r'\d', q)) else None
                res = gsearch(c, q, at=on or None, limit=8) if not fid else [dict(feature_id=fid, cls='parcel', name=q1(c, 'SELECT preferred_name n FROM gaz.feature WHERE feature_id=%s', [fid])['n'], town='')]
            body += f"<h2>{t['results']}</h2>"
            if not res: body += f"<p>{t['none']}</p>"
            else:
                body += '<ul>' + ''.join(f"""<li><a href="/lite/f/{html.escape(r['feature_id'])}?lang={L}{'&on=' + on if on else ''}">{html.escape(r['name'])}</a>
                    <small>{html.escape(r['cls'].replace('_', ' '))}{' · ' + html.escape(r['town']) if r.get('town') else ''}</small></li>""" for r in res) + '</ul>'
        return page(L, t['search'], body)

    @app.get('/lite/f/{fid}', response_class=HTMLResponse)
    def lite_feature(fid: str, on: str = '', lang: str = Query('en', pattern='^(en|sw)$')):
        L = lang; t = LITE[L]
        if on and not re.match(r'^\d{4}-\d{2}-\d{2}$', on): on = ''
        with pool.connection() as c:
            f = q1(c, 'SELECT feature_id, class, preferred_name, town, status, lower(valid_time) vf, upper(valid_time) vt FROM gaz.feature WHERE feature_id=%s', [fid])
            if not f: raise HTTPException(404, 'not found')
            c.row_factory = tuple_row; hier = geocoder.hierarchy(c, fid)
            s = parcel_summary(c, fid, on or None) if f['class'] == 'parcel' else None
            vers = []
            if s:
                c.row_factory = dict_row
                vers = c.execute("""SELECT kind, lower(valid_time) vf, upper(valid_time) vt, lower(recorded_time)::date rf, upper(recorded_time)::date rt, round(ST_Area(g::geography)) a
                                    FROM cadastre.la_spatialunit_version WHERE town=%s AND block=(SELECT block FROM ladm.ke_parcel_upi WHERE feature_id=%s) AND parcel_no=%s
                                    AND kind <> 'proposed' ORDER BY lower(recorded_time), lower(valid_time)""", [s['town'], fid, s['parcel_no']]).fetchall()
        crumbs = ' › '.join(html.escape(h[2] if not isinstance(h, dict) else h['preferred_name']) for h in hier)
        b = f"<p><small>{crumbs}</small></p><h2>{html.escape(s['name'] if s else f['preferred_name'])}</h2><table>"
        if s:
            state = t['inforce'] if s['open_ended'] else t['retired']
            b += f"<tr><th scope='row'>{t['upi']}</th><td>{s['upi']}</td></tr><tr><th scope='row'>{t['county']}</th><td>{html.escape(s['county'])}</td></tr>"
            b += f"<tr><th scope='row'>{t['status']}</th><td>{state}</td></tr><tr><th scope='row'>{t['area']}</th><td>{int(s['area'] or 0):,} m²</td></tr></table>"
            b += f"<h2>{t['versions']}</h2><table><tr><th scope='col'>{t['valid']}</th><th scope='col'>{t['recorded']}</th><th scope='col'>{t['area']}</th></tr>"
            b += ''.join(f"<tr><td>{v['vf'] or '…'} – {v['vt'] or '…'}</td><td>{v['rf'] or '…'} – {v['rt'] or '…'}</td><td>{int(v['a'] or 0):,}</td></tr>" for v in vers) + '</table>'
            b += f"<h2>{t['events']}</h2>"
            b += (f"<table><tr><th scope='col'>{t['date_h']}</th><th scope='col'>{t['type']}</th></tr>" + ''.join(
                  f"<tr><td>{e['valid_date']}</td><td>{html.escape(EVENT_SW.get(e['type'], e['type']) if L == 'sw' else e['type'])}</td></tr>" for e in s['events']) + '</table>') if s['events'] else f"<p>{t['none_ev']}</p>"
            b += f"<p>{t['sms']}</p>"
        else:
            b += f"<tr><th scope='row'>{t['type']}</th><td>{html.escape(f['class'].replace('_', ' '))}</td></tr><tr><th scope='row'>{t['status']}</th><td>{html.escape(f['status'])}</td></tr>"
            b += f"<tr><th scope='row'>{t['valid']}</th><td>{f['vf'] or '…'} – {f['vt'] or '…'}</td></tr></table>"
        b += f"<p><a href='/lite?lang={L}'>{t['back']}</a></p>"
        return page(L, s['name'] if s else f['preferred_name'], b)

    # ---------------- vector tiles ----------------
    @app.get('/tiles/parcels/{z}/{x}/{y}.pbf')
    def tiles(z: int, x: int, y: int, valid: str | None = None, known: str | None = None):
        if not (0 <= z <= 22 and 0 <= x < 2 ** z and 0 <= y < 2 ** z): raise HTTPException(404, 'tile out of range')
        v = valid or dt.date.today().isoformat(); k = known or dt.date.today().isoformat()
        for d in (v, k):
            if not re.match(r'^\d{4}-\d{2}-\d{2}$', d): raise HTTPException(422, 'dates must be YYYY-MM-DD')
        if z < 12: return Response(b'', media_type='application/vnd.mapbox-vector-tile')
        with pool.connection() as c:
            ext = 4096 if z >= 16 else 2048 if z == 15 else 1024     # coarser grids where parcels are drawn small
            b = c.execute(f"""WITH e AS (SELECT ST_TileEnvelope(%s, %s, %s) t)
              SELECT ST_AsMVT(q, 'parcels', {ext}, 'geom') FROM (
                SELECT v.block, v.parcel_no, ST_AsMVTGeom(ST_Transform(v.g, 3857), e.t, {ext}, {ext // 128}, true) geom
                FROM cadastre.la_spatialunit_version v, e WHERE v.g && ST_Transform(e.t, 4326) AND v.kind <> 'proposed' AND v.valid_time @> %s::date AND v.recorded_time @> (%s::date + 1)::timestamptz) q""",
                          [z, x, y, v, k]).fetchone()[0]
        return Response(bytes(b or b''), media_type='application/vnd.mapbox-vector-tile', headers={'Cache-Control': 'public, max-age=300'})

    # ---------------- Data Protection Act 2019 ----------------
    PRIVACY = {
      'controller': 'Research test platform (Objective Three); in production the State Department for Lands and Physical Planning',
      'version': PRIVACY_VERSION, 'law': 'Data Protection Act, 2019 (Cap. 411C) and the Data Protection (General) Regulations, 2021',
      'data': ['account: username, display name, e-mail, optional phone, language', 'requests, payments references, feedback and watch lists you create',
               'an audit trail of actions on your account (kept for accountability)', 'for USSD/SMS: the phone number and the parcels you ask to be alerted about'],
      'purposes': ['to provide land information services you request', 'to tell you about searches and changes on parcels you watch', 'to keep the register accountable'],
      'not_shown': 'Names of registered proprietors are not shown on public pages, USSD or SMS. Phone numbers are masked in logs and administrator views.',
      'rights': ['access your data (GET /api/me/data)', 'ask for correction or erasure, or object to processing (POST /api/me/dsr)',
                 'complain to the Office of the Data Protection Commissioner'],
      'retention': 'Statutory land records and the audit trail are kept as the Land Registration Act requires; account details are erased or anonymised on a granted erasure request.'}
    PRIVACY_SW = {'kichwa': 'Ilani ya faragha', 'muhtasari': 'Tunatumia jina la mtumiaji, barua pepe, simu (hiari) na maombi yako ili kukupa huduma za taarifa za ardhi na kukuarifu kuhusu vipande unavyofuatilia. '
                  'Majina ya wamiliki hayaonyeshwi kwa umma. Una haki ya kuona data yako, kuomba irekebishwe au ifutwe, na kulalamika kwa Ofisi ya Kamishna wa Ulinzi wa Data.'}

    @app.get('/api/privacy')
    def privacy(): return dict(PRIVACY, sw=PRIVACY_SW)

    @app.get('/privacy', response_class=HTMLResponse)
    def privacy_page(lang: str = Query('en', pattern='^(en|sw)$')):
        if lang == 'sw': body = f"<h2>{PRIVACY_SW['kichwa']}</h2><p>{PRIVACY_SW['muhtasari']}</p>"
        else:
            li = lambda xs: '<ul>' + ''.join(f'<li>{html.escape(x)}</li>' for x in xs) + '</ul>'
            body = (f"<h2>Privacy notice (version {PRIVACY_VERSION})</h2><p>{html.escape(PRIVACY['law'])}.</p><h2>What we hold</h2>{li(PRIVACY['data'])}<h2>Why</h2>{li(PRIVACY['purposes'])}"
                    f"<p>{html.escape(PRIVACY['not_shown'])}</p><h2>Your rights</h2>{li(PRIVACY['rights'])}<p>{html.escape(PRIVACY['retention'])}</p>")
        return page(lang, 'Privacy' if lang == 'en' else 'Faragha', body)

    @app.get('/api/me/data')
    def my_data(u=Depends(need('citizen'))):
        with Tx(u) as c:
            acc = c.execute('SELECT user_id, username, display_name, email, phone, lang, role, created_at, consent_version, consent_at FROM app.account WHERE user_id=%s', [u.user_id]).fetchone()
            out = dict(account=acc,
                       requests=c.execute('SELECT request_id, service, feature_id, status, created_at, updated_at FROM app.service_request WHERE user_id=%s ORDER BY created_at', [u.user_id]).fetchall(),
                       feedback=c.execute('SELECT feedback_id, kind, feature_id, proposed_name, comment, status, created_at FROM app.feedback WHERE user_id=%s ORDER BY created_at', [u.user_id]).fetchall(),
                       watches=c.execute('SELECT feature_id, created FROM app.watch WHERE user_id=%s', [u.user_id]).fetchall(),
                       sms_watches=c.execute('SELECT feature_id, created FROM app.sms_watch WHERE phone=%s', [acc['phone']]).fetchall() if acc['phone'] else [],
                       notifications=c.execute('SELECT kind, message, created, read_at FROM app.notification WHERE user_id=%s ORDER BY created', [u.user_id]).fetchall(),
                       audit=c.execute('SELECT at, action, object_type, object_id FROM app.audit_log WHERE user_id=%s ORDER BY seq', [u.user_id]).fetchall(),
                       data_subject_requests=c.execute('SELECT dsr_id, kind, status, created, decided, decision_note FROM app.dsr WHERE user_id=%s', [u.user_id]).fetchall())
            audit(c, u, 'dpa.access', 'account', str(u.user_id))
        return JSONResponse(json.loads(json.dumps(out, default=str)), headers={'Content-Disposition': 'attachment; filename="my-data.json"', 'Cache-Control': 'no-store'})

    from pydantic import BaseModel, Field
    class DsrIn(BaseModel):
        kind: str = Field(pattern='^(rectification|erasure|objection)$'); note: str = Field(default='', max_length=1000)
    class DsrDecision(BaseModel):
        decision: str = Field(pattern='^(completed|refused)$'); note: str = Field(default='', max_length=1000)

    @app.post('/api/me/dsr', status_code=201)
    def dsr_create(b: DsrIn, u=Depends(need('citizen'))):
        with Tx(u) as c:
            i = c.execute('INSERT INTO app.dsr(user_id, kind, note) VALUES (%s,%s,%s) RETURNING dsr_id', [u.user_id, b.kind, b.note]).fetchone()['dsr_id']
            audit(c, u, 'dpa.request', 'dsr', str(i), dict(kind=b.kind))
        return dict(dsr_id=i, status='open', respond_within_days=7 if b.kind != 'erasure' else 14)

    @app.get('/api/dsr')
    def dsr_list(u=Depends(need('citizen'))):
        with Tx(u) as c:
            return c.execute('SELECT d.*, a.username FROM app.dsr d JOIN app.account a USING (user_id) ORDER BY dsr_id DESC').fetchall()

    @app.post('/api/dsr/{i}/decide')
    def dsr_decide(i: int, b: DsrDecision, u=Depends(need('admin'))):
        with Tx(u) as c:
            d = c.execute('SELECT * FROM app.dsr WHERE dsr_id=%s FOR UPDATE', [i]).fetchone()
            if not d: raise HTTPException(404, 'request not found')
            if d['status'] != 'open': raise HTTPException(409, 'already decided')
            if d['kind'] == 'erasure' and b.decision == 'completed':
                # statutory land records stay; identifying account details are removed and the account closed
                c.execute("""UPDATE app.account SET display_name='(erased)', email='erased-' || user_id || '@invalid', phone=NULL, active=false,
                             username='erased-' || user_id, password_hash='!' WHERE user_id=%s""", [d['user_id']])
                c.execute('DELETE FROM app.watch WHERE user_id=%s', [d['user_id']])
            c.execute('UPDATE app.dsr SET status=%s, decided=now(), decision_note=%s WHERE dsr_id=%s', [b.decision, b.note, i])
            audit(c, u, 'dpa.decide', 'dsr', str(i), dict(kind=d['kind'], decision=b.decision))
        return dict(dsr_id=i, status=b.decision)

    @app.post('/api/me/phone')
    def set_phone(phone: str = Form(...), lang: str = Form('en'), u=Depends(need('citizen'))):
        p = phone_norm(phone)
        if not p: raise HTTPException(422, 'use a Kenyan mobile number, e.g. 0712345678')
        if lang not in ('en', 'sw'): raise HTTPException(422, 'lang must be en or sw')
        with Tx(u) as c:
            c.execute('UPDATE app.account SET phone=%s, lang=%s WHERE user_id=%s', [p, lang, u.user_id]); audit(c, u, 'account.phone', 'account', str(u.user_id), dict(phone=mask(p)))
        return dict(phone=mask(p), lang=lang)

    # ---------------- service charter ----------------
    @app.get('/api/charter')
    def charter():
        with pool.connection() as c:
            c.row_factory = dict_row
            return c.execute('SELECT service, label, label_sw, fee_kes, target_days FROM app.fee_schedule ORDER BY fee_kes, service').fetchall()

    @app.get('/api/reports/charter')
    def charter_report(u=Depends(need('registrar'))):
        with Tx(u) as c:
            return c.execute("""WITH d AS (SELECT r.service, r.status, r.created_at, f.target_days,
                       (SELECT min(e.at) FROM app.request_event e WHERE e.request_id=r.request_id AND e.to_status IN ('completed','rejected')) done
                     FROM app.service_request r JOIN app.fee_schedule f USING (service))
               SELECT service, target_days, count(*) lodged, count(done) decided,
                      count(*) FILTER (WHERE done IS NOT NULL AND done <= created_at + make_interval(days => target_days)) within_target,
                      count(*) FILTER (WHERE done IS NULL AND now() > created_at + make_interval(days => target_days)) overdue_open,
                      round(avg(extract(epoch FROM done - created_at) / 3600)::numeric, 2) mean_hours_to_decision
               FROM d GROUP BY service, target_days ORDER BY service""").fetchall()

    # ---------------- recurring (seasonal) rights ----------------
    @app.get('/api/rights/active')
    def rights_active(date: str, bbox: str | None = None, known: str | None = None):
        if not re.match(r'^\d{4}-\d{2}-\d{2}$', date): raise HTTPException(422, 'date must be YYYY-MM-DD')
        bb = [float(v) for v in bbox.split(',')] if bbox else None
        with pool.connection() as c:
            c.row_factory = dict_row
            rows = c.execute("""SELECT right_id, right_type, holder, holder_type, season_start, season_end, lower(valid_time) valid_from, upper(valid_time) valid_to, source, test_fixture,
                                ST_AsGeoJSON(g, 6)::json geometry FROM ladm.rights_active(%s::date, coalesce(%s::date + 1, now()))
                                WHERE (%s::float8 IS NULL OR g && ST_MakeEnvelope(%s, %s, %s, %s, 4326)) ORDER BY right_id""",
                             [date, known] + ([bb[0]] + bb if bb else [None] * 5)).fetchall()
        return dict(date=date, count=len(rows), rights=rows)
