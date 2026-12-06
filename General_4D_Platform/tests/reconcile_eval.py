"""RQ 3.3 check for the Reconciliation Service API: the 630 parcel queries of the Objective 3 geocoding evaluation
(210 parcels x 3 written forms, the same sampling as tests/geocode_eval.py) are sent through /reconcile and through the
platform search; top-1 accuracy and mean reciprocal rank must be equal. Writes tests/results_reconcile.json.

    O3_TEST_URL=... O3_TEST_ADMIN_PW=... O3_TEST_DSN=postgresql://... python3 tests/reconcile_eval.py"""
import httpx, json, os, random, re
import psycopg
random.seed(2026)
B = os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8000')
tok = httpx.post(B + '/api/auth/login', json=dict(username='admin', password=os.environ['O3_TEST_ADMIN_PW'])).json()['access_token']
C = httpx.Client(base_url=B, timeout=120, headers={'Authorization': 'Bearer ' + tok})
KEY = C.post('/api/me/apikey', json=dict(label='reconcile_eval')).json()['key']
db = psycopg.connect(os.environ.get('O3_TEST_DSN', 'postgresql://o3:o3pw@localhost/fourd_o3'))
ROM = {'1': 'I', '2': 'II', '3': 'III', '4': 'IV', '11': 'XI', '12': 'XII', '13': 'XIII'}; ARB = {v: k for k, v in ROM.items()}
def typo(s):
    w = [i for i, ch in enumerate(s) if ch.isalpha()]
    if len(w) < 5: return s
    i = random.choice(w[1:-1]); k = random.random()
    if k < 0.4: return s[:i] + s[i + 1:]
    if k < 0.75 and s[i + 1:i + 2].isalpha(): return s[:i] + s[i + 1] + s[i] + s[i + 2:]
    return s[:i] + random.choice('aeiouklmnrst') + s[i + 1:]
def swapnum(s): return re.sub(r'\bBlock ([IVX]+|\d+)\b', lambda m: 'Block ' + (ARB.get(m.group(1)) or ROM.get(m.group(1)) or m.group(1)), s)

par = []
for town in ('Nyeri', 'Kisii', 'Kitale'):
    rows = db.execute("""SELECT f.feature_id, f.status, lower(f.valid_time), upper(f.valid_time),
                         (SELECT name FROM gaz.name n WHERE n.feature_id=f.feature_id AND name_type='registry' ORDER BY name_id LIMIT 1),
                         (SELECT name FROM gaz.name n WHERE n.feature_id=f.feature_id AND name_type='alias' AND name ~ ' \\d+$' ORDER BY name_id LIMIT 1)
                         FROM gaz.feature f WHERE class='parcel' AND town=%s AND geom IS NOT NULL AND source_id <> 'NAS' ORDER BY f.feature_id""", [town]).fetchall()
    cur = [r for r in rows if r[1] == 'current']; ret = [r for r in rows if r[1] == 'retired']
    par += random.sample(cur, 55) + random.sample(ret, min(15, len(ret)))
queries = []
for fid, status, vf, vt, reg, alias in par:
    at = (vf + (vt - vf) / 2).isoformat() if status == 'retired' and vf and vt else None
    short = alias or reg.replace('/', ' ')
    for form, q in (('registry', reg), ('short', swapnum(short)), ('typo', typo(swapnum(short).lower()).replace('municipality', 'mun.'))):
        queries.append(dict(q=q, at=at, expect=fid, form=form))

def rank(ids, e): return ids.index(e) + 1 if e in ids else None
def summary(ranks):
    n = len(ranks); return dict(n=n, top1=round(sum(r == 1 for r in ranks) / n, 3), mrr=round(sum(1 / r if r else 0 for r in ranks) / n, 3))
rs, rr, same = [], [], 0
batch = {}
for i, q in enumerate(queries):
    s = [x['feature_id'] for x in C.get('/api/gazetteer/search', params={k: v for k, v in dict(q=q['q'], at=q['at'], limit=10).items() if v}).json()['results']]
    rs.append(rank(s, q['expect'])); q['search'] = s
    batch[f'q{i}'] = dict(query=q['q'], limit=10, **({'properties': [{'pid': 'at', 'v': q['at']}]} if q['at'] else {}))
out = {}
keys = list(batch)
for k in range(0, len(keys), 100):
    part = {kk: batch[kk] for kk in keys[k:k + 100]}
    out.update(httpx.post(B + '/reconcile', params=dict(key=KEY), data=dict(queries=json.dumps(part)), timeout=300).json())
for i, q in enumerate(queries):
    ids = [x['id'] for x in out[f'q{i}']['result']]
    rr.append(rank(ids, q['expect'])); same += ids == q['search']
res = dict(queries=len(queries), search=summary(rs), reconcile=summary(rr), identical_rankings=same,
           matches_flagged=sum(1 for i in range(len(queries)) if out[f'q{i}']['result'] and out[f'q{i}']['result'][0]['match']),
           false_matches=sum(1 for i, q in enumerate(queries) if out[f'q{i}']['result'] and out[f'q{i}']['result'][0]['match'] and out[f'q{i}']['result'][0]['id'] != q['expect']))
C.delete('/api/me/apikey')
json.dump(res, open(os.path.join(os.path.dirname(__file__), 'results_reconcile.json'), 'w'), indent=1)
print(json.dumps(res, indent=1))
ok = res['search'] == res['reconcile'] and res['identical_rankings'] == len(queries)
print('PASS' if ok else 'FAIL', 'reconciliation reproduces the platform search on all queries')
raise SystemExit(0 if ok else 1)
