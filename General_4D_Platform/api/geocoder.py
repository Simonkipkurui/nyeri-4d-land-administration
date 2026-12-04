"""Gazetteer search, geocoding and reverse geocoding on PostgreSQL/PostGIS (schema gaz)."""
import re
from gazlib import norm
ROMAN = {'1': 'i', '2': 'ii', '3': 'iii', '4': 'iv'}
CLASS_W = {'parcel': 1.0, 'registration_block': 1.0, 'registration_section': 1.0, 'municipality': 1.05, 'rim_sheet': 0.9, 'ward': 0.95,
           'constituency': 0.9, 'county': 1.0, 'populated_place': 1.05, 'province': 0.8, 'country': 0.8}
TOWNS = {'nyeri': 'NY', 'kisii': 'KS', 'kitale': 'KT'}
FOCUS = {'Nyeri': (36.951, -0.420), 'Kisii': (34.766, -0.678), 'Kitale': (35.006, 1.016)}

def _variants(prefix):
    """Block-name variants: arabic <-> roman numerals (Block 3 <-> Block III)."""
    out = {prefix}
    out.add(re.sub(r'\bblock (\d)\b', lambda m: 'block ' + ROMAN.get(m.group(1), m.group(1)), prefix))
    return [v for v in out if v]

R2A = {'i': 1, 'ii': 2, 'iii': 3, 'iv': 4, 'v': 5, 'vi': 6, 'vii': 7, 'viii': 8, 'ix': 9, 'x': 10, 'xi': 11, 'xii': 12, 'xiii': 13}
def _lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1): cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]
def _town_of(txt):
    """Town named in the query, allowing for a misspelling (neyri, kisi, kitael)."""
    for w in txt.split()[:3]:
        for t, code in TOWNS.items():
            if len(w) >= 4 and _lev(w, t) <= (1 if len(w) < 5 else 2): return code
    return None
def _designator(txt):
    """Block designator written just before the parcel number: ('iii', 3, 'roman') for 'block iii', ('4', 4, 'arabic') for 'block 4'.
    The word 'block' may be misspelt (blok, lbock, bkock)."""
    m = re.search(r'\b([a-z]{2,6})\.?\s*([ivx]{1,5}|\d{1,2})\s*$', txt)
    if not m or not (m.group(1) in ('blk', 'bl', 'blok') or _lev(m.group(1), 'block') <= 2): return None
    t = m.group(2)
    return (t, int(t), 'arabic') if t.isdigit() else ((t, R2A[t], 'roman') if t in R2A else None)
_BLKDES = {}
def _block_designator(conn, bid):
    if bid not in _BLKDES:
        names = [norm(n) for (n,) in conn.execute("SELECT name FROM gaz.name WHERE feature_id=%s", [bid]).fetchall()]
        _BLKDES[bid] = [d for d in (_designator(n) for n in names) if d]
    return _BLKDES[bid]

def search(conn, q, at=None, town=None, limit=10, classes=None, focus=None):
    qn = norm(q)
    if not qn: return []
    res = []
    m = re.match(r'^(.*?)[\s/]*(?:parcel\s*)?(\d{1,5})$', qn)
    if m and m.group(1) and not re.fullmatch(r'\d+/\d+/\d+', qn):
        prefix, num = m.group(1).strip(' /'), int(m.group(2))
        qdes = _designator(prefix); qtown = _town_of(prefix)
        if qdes and qtown:   # a clean 'town block n' key gives the trigram step a fair chance when words are misspelt
            prefix_clean = {'NY': 'nyeri', 'KS': 'kisii', 'KT': 'kitale'}[qtown] + ' block ' + qdes[0]
        else: prefix_clean = None
        cand = [(pv, 1.0 if pv == prefix else 0.9) for pv in _variants(prefix)] + ([(pv, 0.95 if pv == prefix_clean else 0.85) for pv in _variants(prefix_clean)] if prefix_clean else [])
        for pv, vw in cand:
            rows = conn.execute("""
              SELECT f.feature_id, f.town, max(greatest(similarity(n.name_norm, %(p)s), word_similarity(%(p)s, n.name_norm))) s
              FROM gaz.name n JOIN gaz.feature f USING (feature_id)
              WHERE n.fclass = 'registration_block' AND (n.name_norm %% %(p)s OR %(p)s <%% n.name_norm) AND (%(town)s::text IS NULL OR f.town = %(town)s)
              GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 6""", dict(p=pv, town=town)).fetchall()
            for bid, btown, s in rows:
                pid = bid.replace('BLK-', 'P-') + f'-{num}'
                s = float(s) * vw
                if qdes:   # the block number decides between blocks whose names are otherwise alike
                    bd = _block_designator(conn, bid)
                    if any(d[1] == qdes[1] and d[2] == qdes[2] for d in bd): s = float(s) * 1.35
                    elif any(d[1] == qdes[1] for d in bd): s = float(s) * 1.2
                    elif bd: s = float(s) * 0.6
                if qtown: s = float(s) * (1.15 if bid.split('-')[1] == qtown else 0.7)
                elif focus and bid.split('-')[1] == {'Nyeri': 'NY', 'Kisii': 'KS', 'Kitale': 'KT'}.get(focus): s = float(s) * 1.1
                r = conn.execute("""SELECT feature_id, class, preferred_name, town, status, (%(at)s::date IS NULL OR valid_time @> %(at)s::date) ok, geom IS NOT NULL hasg,
                                    ST_X(pt), ST_Y(pt) FROM gaz.feature WHERE feature_id = %(pid)s""", dict(pid=pid, at=at)).fetchone()
                if r: res.append(dict(feature_id=r[0], cls=r[1], name=r[2], town=r[3], status=r[4], score=round(float(s) * (1 if r[5] else 0.85) * (1 if r[6] else 0.9), 4),
                                      valid_at=r[5], lon=r[7], lat=r[8], matched=f'{pv} + parcel {num}'))
    rows = conn.execute("""
      WITH c AS (SELECT n.feature_id, n.name, n.name_type, greatest(similarity(n.name_norm, %(q)s), word_similarity(%(q)s, n.name_norm) * 0.95) s
                 FROM gaz.name n WHERE (n.name_norm %% %(q)s OR %(q)s <%% n.name_norm) AND (%(digits)s OR n.fclass <> 'parcel')
                 ORDER BY s DESC LIMIT 400)
      SELECT DISTINCT ON (f.feature_id) f.feature_id, f.class, f.preferred_name, f.town, f.status, c.s, (%(at)s::date IS NULL OR f.valid_time @> %(at)s::date) ok,
             ST_X(f.pt), ST_Y(f.pt), c.name
      FROM c JOIN gaz.feature f USING (feature_id)
      WHERE (%(cls)s::text[] IS NULL OR f.class = ANY(%(cls)s)) AND (%(town)s::text IS NULL OR f.town = %(town)s OR f.town IS NULL)
      ORDER BY f.feature_id, c.s DESC""", dict(q=qn, at=at, cls=classes, town=town, digits=bool(re.search(r'\d', qn)) and not res)).fetchall()
    if not re.search(r'\d', qn) and 4 <= len(qn) <= 24:
        # edit-distance pass for short misspelt names that trigrams miss (kwnaza -> Kwanza, keyio -> Keiyo)
        k = 1 if len(qn) < 5 else 2
        rows = list(rows) + conn.execute("""
          SELECT DISTINCT ON (f.feature_id) f.feature_id, f.class, f.preferred_name, f.town, f.status,
                 0.8 * (1 - levenshtein_less_equal(n.name_norm, %(q)s, %(k)s)::float / greatest(length(%(q)s), 1)), (%(at)s::date IS NULL OR f.valid_time @> %(at)s::date),
                 ST_X(f.pt), ST_Y(f.pt), n.name
          FROM gaz.name n JOIN gaz.feature f USING (feature_id)
          WHERE n.fclass <> 'parcel' AND length(n.name_norm) BETWEEN length(%(q)s) - %(k)s AND length(%(q)s) + %(k)s
            AND levenshtein_less_equal(n.name_norm, %(q)s, %(k)s) <= %(k)s AND (%(cls)s::text[] IS NULL OR f.class = ANY(%(cls)s))
          ORDER BY f.feature_id, levenshtein_less_equal(n.name_norm, %(q)s, %(k)s)""", dict(q=qn, k=k, at=at, cls=classes)).fetchall()
    focus = FOCUS.get(focus or town)
    near = set()
    if focus:   # features within about 40 km of the town in view rank above same-named features elsewhere in Kenya
        ids = list({r[0] for r in rows})
        if ids: near = {x for (x,) in conn.execute("SELECT feature_id FROM gaz.feature WHERE feature_id = ANY(%s) AND ST_DWithin(pt::geography, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, 40000)", [ids, *focus]).fetchall()}
    qd = re.findall(r'\d+', qn)
    for r in rows:
        if r[1] == 'parcel' and not re.search(r'\d', qn): continue
        sc = float(r[5]) * CLASS_W.get(r[1], 1) * (1 if r[6] else 0.85)
        if qd and re.findall(r'\d+', norm(r[9])) and qd[-1] not in re.findall(r'\d+', norm(r[9])): sc *= 0.5
        if town and r[3] == town: sc *= 1.1
        elif r[0] in near: sc *= 1.15
        res.append(dict(feature_id=r[0], cls=r[1], name=r[2], town=r[3], status=r[4], score=round(sc, 4), valid_at=r[6], lon=r[7], lat=r[8], matched=r[9]))
    best = {}
    for r in res:
        if r['feature_id'] not in best or r['score'] > best[r['feature_id']]['score']: best[r['feature_id']] = r
    out = sorted(best.values(), key=lambda r: -r['score'])[:limit]
    if len(out) > 1 and out[0]['cls'] == out[1]['cls'] == 'parcel' and out[1]['score'] >= 0.97 * out[0]['score']:
        out[0]['ambiguous'] = out[1]['ambiguous'] = True   # e.g. 'Kitale Block 13' is written for two different registration blocks
    return out

def hierarchy(conn, fid):
    return conn.execute("""WITH RECURSIVE up AS (SELECT feature_id, parent_id, class, preferred_name, 0 d FROM gaz.feature WHERE feature_id = %s
                           UNION ALL SELECT f.feature_id, f.parent_id, f.class, f.preferred_name, d + 1 FROM gaz.feature f JOIN up ON f.feature_id = up.parent_id)
                           SELECT feature_id, class, preferred_name FROM up ORDER BY d DESC""", [fid]).fetchall()

def reverse(conn, lon, lat, at=None):
    """Point -> parcel (valid at date) and the administrative and registration hierarchy."""
    p = 'ST_SetSRID(ST_MakePoint(%(x)s, %(y)s), 4326)'
    parcel = conn.execute(f"""SELECT v.town, v.block, v.parcel_no, v.kind, lower(v.valid_time), upper(v.valid_time) FROM cadastre.la_spatialunit_version v
        WHERE ST_Intersects(v.g, {p}) AND v.kind <> 'proposed' AND v.valid_time @> coalesce(%(at)s::date, current_date) AND upper_inf(v.recorded_time) LIMIT 1""", dict(x=lon, y=lat, at=at)).fetchone()
    admin = conn.execute(f"""SELECT class, feature_id, preferred_name FROM gaz.feature WHERE class IN ('province','county','constituency','ward','municipality','registration_section','registration_block')
        AND ST_Intersects(geom, {p}) AND valid_time @> coalesce(%(at)s::date, current_date) ORDER BY (SELECT rank FROM gaz.feature_class WHERE code = class)""", dict(x=lon, y=lat, at=at)).fetchall()
    out = {c: dict(feature_id=f, name=n) for c, f, n in admin}
    if parcel:
        t = {'Nyeri': 'NY', 'Kisii': 'KS', 'Kitale': 'KT'}[parcel[0]]
        out['parcel'] = dict(feature_id=f'P-{t}-{parcel[1]}-{parcel[2]}', block=parcel[1], parcel_no=parcel[2], kind=parcel[3], valid_from=str(parcel[4]) if parcel[4] else None, valid_to=str(parcel[5]) if parcel[5] else None)
    return out
