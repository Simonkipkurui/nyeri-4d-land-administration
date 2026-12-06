"""Objective 3 additions drawn from comparable platforms worldwide (December 2026). See docs/O3_ADDITIONS.md.

 1 EO discrepancy flags from Objective 2, routed as in the methodology flowchart: general boundary -> registrar review,
   fixed boundary -> professional survey verification, unconfirmed -> boundary-type assessment first (its4land: reviewable candidates).
 2 RIM sheet scans with their georeferencing: IIIF Image API 3.0, Presentation 3 manifest, IIIF Georeference Annotation (Allmaps)
   and a warped overlay for the web map.
 3 STAC catalogue (1.1) of the dated Sentinel-2 products behind the flags, linked to the source scenes.
 4 OGC API - Processes (successor of WPS) over the same processes, OGC API - Records catalogue of datasets and services.
 5 W3C Reconciliation Service API (v0.2) over the gazetteer search, for OpenRefine and similar clients.
 6 Verifiable research extracts: W3C Verifiable Credentials 2.0, Data Integrity eddsa-jcs-2022, short code checked by web, USSD or SMS.
 7 LandVoc / AGROVOC mapping of the land terms used in English and Kiswahili.
 8 Spatial plan information after ISO 19152-5:2025 and parcel restrictions on a date.
 9 Social tenure relationships for non-formal claims (STDM), with evidence levels; they never change registered parcels.
10 Sketch maps aligned to the map from two or more matched points (after its4land SmartSkeMa), with candidate parcels.
11 National addresses (National Addressing System), loaded when the law is in force.
"""
import os, io, re, json, math, time, base64, hashlib, hmac, secrets, threading, datetime as dt, html as H
from collections import OrderedDict
from fastapi import Depends, HTTPException, Query, Request, UploadFile, File, Form, Header
from fastapi.responses import JSONResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from psycopg.rows import dict_row, tuple_row

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
RASTER = os.path.join(ROOT, 'data', 'raster')
TCODE = {'Nyeri': 'NY', 'Kisii': 'KS', 'Kitale': 'KT'}; CODET = {v: k for k, v in TCODE.items()}
UTM = {'Nyeri': 32737, 'Kisii': 32736, 'Kitale': 32636}
PARCEL_RE = re.compile(r'^P-(NY|KS|KT)-(\w+)-(\d+)$')
NOTICE = 'Research extract from the 4D cadastral test platform. It is not an official search, a certificate of title or evidence of ownership.'
VERIFY = None   # set by install(); used by the USSD and SMS channels in national.py

def _json(o): return json.loads(json.dumps(o, default=str))
def _base(request): return str(request.base_url).rstrip('/')
def _iso(d, name='date'):
    if d in (None, ''): return None
    try: return dt.date.fromisoformat(str(d)[:10]).isoformat()
    except ValueError: raise HTTPException(422, f'{name} must be YYYY-MM-DD')

# ---------------- small numeric helpers (no numpy in the image) ----------------
def _solve3(A, b):
    """Solve a 3x3 system by Cramer's rule."""
    def det(m): return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0]) + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    D = det(A)
    if abs(D) < 1e-18: raise ValueError('control points are collinear')
    out = []
    for i in range(3):
        M = [row[:] for row in A]
        for r in range(3): M[r][i] = b[r]
        out.append(det(M) / D)
    return out

def fit_affine(src, dst):
    """Least-squares affine dst = [a b c; d e f] * [x y 1] from >= 3 point pairs. Returns (a,b,c,d,e,f), residuals."""
    if len(src) < 3: raise ValueError('at least three control points are needed for an affine fit')
    n = len(src)   # centred, so that large projected coordinates do not swamp the normal equations
    mx = sum(p[0] for p in src) / n; my = sum(p[1] for p in src) / n; mu = sum(p[0] for p in dst) / n; mv = sum(p[1] for p in dst) / n
    N = [[0.0] * 3 for _ in range(3)]; bx = [0.0] * 3; by = [0.0] * 3
    for (x, y), (u, v) in zip(src, dst):
        r = (x - mx, y - my, 1.0)
        for i in range(3):
            for j in range(3): N[i][j] += r[i] * r[j]
            bx[i] += r[i] * (u - mu); by[i] += r[i] * (v - mv)
    a, b, c = _solve3(N, bx); d, e, f = _solve3(N, by)
    c = c + mu - a * mx - b * my; f = f + mv - d * mx - e * my
    res = [math.hypot(a * x + b * y + c - u, d * x + e * y + f - v) for (x, y), (u, v) in zip(src, dst)]
    return (a, b, c, d, e, f), res

def fit_similarity(src, dst):
    """Two-point (or more, least-squares) similarity: scale, rotation, translation."""
    n = len(src); mx = sum(p[0] for p in src) / n; my = sum(p[1] for p in src) / n; mu = sum(p[0] for p in dst) / n; mv = sum(p[1] for p in dst) / n
    sxx = sum((x - mx) ** 2 + (y - my) ** 2 for x, y in src)
    if sxx == 0: raise ValueError('the matched points must be different')
    p = sum((x - mx) * (u - mu) + (y - my) * (v - mv) for (x, y), (u, v) in zip(src, dst)) / sxx
    q = sum((x - mx) * (v - mv) - (y - my) * (u - mu) for (x, y), (u, v) in zip(src, dst)) / sxx
    a, b, d, e = p, -q, q, p
    c = mu - a * mx - b * my; f = mv - d * mx - e * my
    res = [math.hypot(a * x + b * y + c - u, d * x + e * y + f - v) for (x, y), (u, v) in zip(src, dst)]
    return (a, b, c, d, e, f), res

def invert_affine(t):
    a, b, c, d, e, f = t; D = a * e - b * d
    if abs(D) < 1e-18: raise ValueError('affine transform is not invertible')
    return (e / D, -b / D, (b * f - c * e) / D, -d / D, a / D, (c * d - a * f) / D)

def compose(t2, t1):
    """t2 after t1."""
    a1, b1, c1, d1, e1, f1 = t1; a2, b2, c2, d2, e2, f2 = t2
    return (a2 * a1 + b2 * d1, a2 * b1 + b2 * e1, a2 * c1 + b2 * f1 + c2, d2 * a1 + e2 * d1, d2 * b1 + e2 * e1, d2 * c1 + e2 * f1 + f2)

def apply(t, x, y): return (t[0] * x + t[1] * y + t[2], t[3] * x + t[4] * y + t[5])

# ---------------- base58 / multibase and JSON canonicalisation (RFC 8785 for the strings and integers used here) ----------------
B58 = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
def b58(b):
    n = int.from_bytes(b, 'big'); s = ''
    while n: n, r = divmod(n, 58); s = B58[r] + s
    return '1' * (len(b) - len(b.lstrip(b'\0'))) + s
def b58d(s):
    n = 0
    for ch in s: n = n * 58 + B58.index(ch)
    raw = n.to_bytes((n.bit_length() + 7) // 8, 'big') if n else b''
    return b'\0' * (len(s) - len(s.lstrip('1'))) + raw
def jcs(o):
    def chk(x):
        if isinstance(x, float): raise ValueError('floats are not used in credentials')
        if isinstance(x, dict): [chk(v) for v in x.values()]
        if isinstance(x, list): [chk(v) for v in x]
    chk(o)
    return json.dumps(o, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')

CROCK = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
def new_code(): return ''.join(secrets.choice(CROCK) for _ in range(5)) + '-' + ''.join(secrets.choice(CROCK) for _ in range(5))
def norm_code(s):
    s = re.sub(r'[\s-]', '', (s or '').upper()).replace('O', '0').replace('I', '1').replace('L', '1')
    return s[:5] + '-' + s[5:10] if len(s) == 10 and all(ch in CROCK for ch in s) else None


def install(app, pool, Tx, current_user, need, audit, User, geocoder):
    global VERIFY
    import ext, cql2, hosted
    RANK = {'public': 0, 'citizen': 1, 'surveyor': 2, 'registrar': 3, 'admin': 4}

    def q1(c, sql, args=()):
        c.row_factory = dict_row; return c.execute(sql, args).fetchone()
    def qa(c, sql, args=()):
        c.row_factory = dict_row; return c.execute(sql, args).fetchall()
    def parcel_parts(fid):
        m = PARCEL_RE.match(fid or '')
        if not m: raise HTTPException(404, 'not a parcel identifier')
        return CODET[m.group(1)], m.group(2), int(m.group(3))
    def notify(c, fid, kind, msg, ref, actor):
        c.execute('SELECT app.notify_watchers(%s, %s, %s, %s, %s)', [fid, kind, msg, ref, actor])

    # ======================= 1 EO discrepancy flags =======================
    FLAG_COLS = """f.flag_id, f.o2_uid, f.town, f.feature_id, g.preferred_name AS parcel, f.source_note, f.boundary_type, f.route, f.status, f.signal,
                   f.overlap_o2, f.overlap_o3, f.decided_at, f.decision_note, f.evidence_ref, a.username AS decided_by"""
    def flag_row(c, i):
        f = q1(c, f'SELECT {FLAG_COLS} FROM cadastre.eo_flag f JOIN gaz.feature g USING (feature_id) LEFT JOIN app.account a ON a.user_id = f.decided_by WHERE f.flag_id=%s', [i])
        if not f: raise HTTPException(404, 'flag not found')
        f['epochs'] = q1(c, 'SELECT method, first_dates, second_dates, threshold, grid_m FROM cadastre.eo_epoch WHERE town=%s', [f['town']])
        f['events'] = qa(c, 'SELECT e.at, e.action, e.from_value, e.to_value, e.note, a.username FROM cadastre.eo_flag_event e LEFT JOIN app.account a ON a.user_id = e.actor WHERE flag_id=%s ORDER BY event_id', [i])
        f['stac'] = [f'/stac/collections/sentinel2-rgb-composites/items/{TCODE[f["town"]].lower()}-s2-{y}' for y in (2020, 2025)]
        f['interpretation'] = ('Exploratory screen of two dated Sentinel-2 composites (10 m pixels). A flag asks for review; it is not a legal boundary change, '
                               'a measure of cadastral accuracy or independent validation. Reviewing it never changes the registered parcel.')
        return f

    @app.get('/api/flags')
    def flags(town: str | None = None, route: str | None = None, status: str | None = None, limit: int = Query(200, le=1000), offset: int = 0, u=Depends(need('surveyor'))):
        with Tx(u) as c:
            rows = qa(c, f"""SELECT {FLAG_COLS} FROM cadastre.eo_flag f JOIN gaz.feature g USING (feature_id) LEFT JOIN app.account a ON a.user_id = f.decided_by
                            WHERE (%(t)s::text IS NULL OR f.town=%(t)s) AND (%(r)s::text IS NULL OR f.route=%(r)s) AND (%(s)s::text IS NULL OR f.status=%(s)s)
                            ORDER BY f.status = 'open' DESC, (f.signal->>'changed_fraction')::float8 DESC, f.flag_id LIMIT %(l)s OFFSET %(o)s""",
                      dict(t=town, r=route, s=status, l=limit, o=offset))
            n = q1(c, """SELECT count(*) n FROM cadastre.eo_flag WHERE (%(t)s::text IS NULL OR town=%(t)s) AND (%(r)s::text IS NULL OR route=%(r)s)
                         AND (%(s)s::text IS NULL OR status=%(s)s)""", dict(t=town, r=route, s=status))['n']
        return dict(total=n, items=rows)

    @app.get('/api/flags/summary')
    def flags_summary(u=Depends(need('surveyor'))):
        with Tx(u) as c:
            return dict(by=qa(c, 'SELECT town, route, status, count(*) n FROM cadastre.eo_flag GROUP BY 1,2,3 ORDER BY 1,2,3'),
                        epochs=qa(c, 'SELECT * FROM cadastre.eo_epoch ORDER BY town'),
                        note='Objective 2 change candidates (eo_change_candidate) matched to Objective 3 parcels; 398 of 400 overlap a current parcel.')

    @app.get('/api/flags/{i}')
    def flag_get(i: int, u=Depends(need('citizen'))):
        with Tx(u) as c: return flag_row(c, i)

    @app.get('/api/parcels/{fid}/flags')
    def parcel_flags(fid: str, u=Depends(current_user)):
        with pool.connection() as c:
            ids = [r['flag_id'] for r in qa(c, 'SELECT flag_id FROM cadastre.eo_flag WHERE feature_id=%s ORDER BY flag_id', [fid])]
            return dict(feature_id=fid, flags=[flag_row(c, i) for i in ids])

    class AssessIn(BaseModel):
        boundary_type: str = Field(pattern='^(general|fixed)$'); note: str = Field(min_length=3, max_length=1000)

    @app.post('/api/flags/{i}/assess')
    def flag_assess(i: int, b: AssessIn, u=Depends(need('registrar'))):
        """Boundary-type assessment (the diamond in the flowchart): general -> registrar review, fixed -> survey verification."""
        route = 'registrar_review' if b.boundary_type == 'general' else 'survey_verification'
        with Tx(u) as c:
            f = q1(c, 'SELECT * FROM cadastre.eo_flag WHERE flag_id=%s FOR UPDATE', [i])
            if not f: raise HTTPException(404, 'flag not found')
            if f['status'] != 'open': raise HTTPException(409, 'the flag is already decided')
            c.execute('UPDATE cadastre.eo_flag SET boundary_type=%s, route=%s WHERE flag_id=%s', [b.boundary_type, route, i])
            c.execute('INSERT INTO cadastre.eo_flag_event(flag_id, actor, action, from_value, to_value, note) VALUES (%s,%s,%s,%s,%s,%s)',
                      [i, u.user_id, 'assess', f['route'], route, b.note])
            audit(c, u, 'flag.assess', 'eo_flag', str(i), dict(boundary_type=b.boundary_type, route=route))
        return dict(flag_id=i, boundary_type=b.boundary_type, route=route)

    class FlagDecideIn(BaseModel):
        decision: str = Field(pattern='^(no_change|change_confirmed|boundary_determined|survey_verified|survey_not_verified|dismissed)$')
        note: str = Field(min_length=3, max_length=1000); evidence_ref: str | None = Field(default=None, max_length=300)

    @app.post('/api/flags/{i}/decide')
    def flag_decide(i: int, b: FlagDecideIn, u=Depends(need('surveyor'))):
        with Tx(u) as c:
            f = q1(c, 'SELECT * FROM cadastre.eo_flag WHERE flag_id=%s FOR UPDATE', [i])
            if not f: raise HTTPException(404, 'flag not found')
            if f['status'] != 'open': raise HTTPException(409, 'the flag is already decided')
            if f['route'] == 'type_assessment': raise HTTPException(409, 'assess the boundary type first (general or fixed)')
            if f['route'] == 'registrar_review':
                if RANK[u.role] < RANK['registrar']: raise HTTPException(403, 'flags on general boundaries are reviewed by a registrar')
                if b.decision not in ('no_change', 'change_confirmed', 'boundary_determined', 'dismissed'): raise HTTPException(422, 'decisions for registrar review: no_change, change_confirmed, boundary_determined, dismissed')
            else:
                if b.decision not in ('survey_verified', 'survey_not_verified', 'dismissed'): raise HTTPException(422, 'decisions for survey verification: survey_verified, survey_not_verified, dismissed')
                if b.decision == 'survey_verified' and not b.evidence_ref: raise HTTPException(422, 'give the survey plan or GNSS file reference that verifies the boundary')
            if b.decision == 'boundary_determined' and not b.evidence_ref: raise HTTPException(422, 'give the reference of the boundary determination')
            c.execute('UPDATE cadastre.eo_flag SET status=%s, decided_by=%s, decided_at=now(), decision_note=%s, evidence_ref=%s WHERE flag_id=%s',
                      [b.decision, u.user_id, b.note, b.evidence_ref, i])
            c.execute('INSERT INTO cadastre.eo_flag_event(flag_id, actor, action, from_value, to_value, note) VALUES (%s,%s,%s,%s,%s,%s)',
                      [i, u.user_id, 'decide', 'open', b.decision, b.note])
            audit(c, u, 'flag.decide', 'eo_flag', str(i), dict(decision=b.decision, route=f['route'], evidence_ref=b.evidence_ref))
            notify(c, f['feature_id'], 'flag.' + b.decision, f"The EO discrepancy flag on {f['feature_id']} was reviewed: {b.decision.replace('_', ' ')}", str(i), u.user_id)
        return dict(flag_id=i, status=b.decision, legal_record_changed=False)

    # ======================= 2 RIM sheet scans: IIIF and georeferencing =======================
    MAX_SIDE = int(os.environ.get('O3_RIM_MAX_SIDE', 6000))
    _img_cache: OrderedDict = OrderedDict(); _lock = threading.Lock()

    def iiif_id(sheet_id): return sheet_id.replace('/', '~')
    def sheet_of(iid): return iid.replace('~', '/')

    def load_image(sheet_id):
        from PIL import Image
        with _lock:
            if sheet_id in _img_cache: _img_cache.move_to_end(sheet_id); return _img_cache[sheet_id]
        with pool.connection() as c:
            r = c.execute('SELECT image FROM gaz.rim_image WHERE sheet_id=%s', [sheet_id]).fetchone()
        if not r: raise HTTPException(404, 'no scan for this sheet')
        im = Image.open(io.BytesIO(r[0])); im.load()
        with _lock:
            _img_cache[sheet_id] = im
            while len(_img_cache) > 3: _img_cache.popitem(last=False)
        return im

    def tuples(c, sql, args=()):
        rf = c.row_factory; c.row_factory = tuple_row
        try: return c.execute(sql, args).fetchall()
        finally: c.row_factory = rf

    def to_wgs84(c, crs, pts, srid=4326):
        rows = tuples(c, "SELECT ST_X(g), ST_Y(g) FROM (SELECT k, ST_Transform(ST_SetSRID(ST_MakePoint(x, y), %s), %s) g FROM unnest(%s::float8[], %s::float8[]) WITH ORDINALITY AS t(x, y, k)) q ORDER BY k",
                      [crs, srid, [p[0] for p in pts], [p[1] for p in pts]])
        return [(r[0], r[1]) for r in rows]

    def sheet_meta(c, sheet_id):
        r = q1(c, 'SELECT sheet_id, title, width, height, orig_width, orig_height, crs, affine, gcps, rms_m, method, source, uploaded_at, ST_AsGeoJSON(footprint)::json footprint FROM gaz.rim_image WHERE sheet_id=%s', [sheet_id])
        if not r: raise HTTPException(404, 'no scan for this sheet')
        return r

    def parse_world(text):
        v = [float(x) for x in re.findall(r'[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?', text or '')]
        if len(v) != 6: raise HTTPException(422, 'a world file has six numbers')
        A, D, B, E, C, F = v
        return (A, B, C, D, E, F)

    @app.post('/api/rim/sheets', status_code=201)
    async def rim_upload(sheet_id: str = Form(...), image: UploadFile = File(...), world_file: UploadFile | None = File(None), crs: int = Form(21037),
                         gcps: str | None = Form(None), source: str = Form('scan supplied by the researcher'), u=Depends(need('registrar'))):
        """Upload a RIM scan with a world file (.jgw/.jgwx, pixel centre convention) or with control points
        [[col, row, x, y], ...] in original-image pixels and the coordinates of `crs`."""
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 400_000_000
        raw = await image.read()
        if len(raw) > 80_000_000: raise HTTPException(413, 'image larger than 80 MB')
        try: im = Image.open(io.BytesIO(raw)); im.load()
        except Exception: raise HTTPException(422, 'the image could not be read')
        ow, oh = im.size
        if im.mode not in ('L', 'RGB'): im = im.convert('RGB')
        s = max(ow, oh) / MAX_SIDE if max(ow, oh) > MAX_SIDE else 1.0
        if s > 1: im = im.resize((round(ow / s), round(oh / s)), Image.LANCZOS)
        sw, sh = im.size; sx, sy = ow / sw, oh / sh
        with Tx(u) as c:
            feat = q1(c, "SELECT feature_id, preferred_name FROM gaz.feature WHERE feature_id=%s AND class='rim_sheet'", [sheet_id])
            if not feat: raise HTTPException(422, 'sheet_id must be a RIM sheet in the gazetteer, e.g. SHT-NY-Block_12_Sheet_1')
            if not c.execute('SELECT 1 FROM spatial_ref_sys WHERE srid=%s', [crs]).fetchone(): raise HTTPException(422, 'unknown EPSG code')
            if world_file is not None:
                A, B, C, D, E, F = parse_world((await world_file.read()).decode('latin-1'))
                # original pixel centre (col', row') = (col + .5) * s - .5 for stored pixel (col, row)
                aff = (A * sx, B * sy, C + (A * sx + B * sy - A - B) * 0.5, D * sx, E * sy, F + (D * sx + E * sy - D - E) * 0.5)
                method, rms, pts = 'world_file', 0.0, []
            elif gcps:
                try: P = json.loads(gcps); assert len(P) >= 3 and all(len(p) == 4 for p in P)
                except Exception: raise HTTPException(422, 'gcps must be [[col, row, x, y], ...] with at least three points')
                src = [((p[0] + 0.5) / sx - 0.5, (p[1] + 0.5) / sy - 0.5) for p in P]; dst = [(p[2], p[3]) for p in P]
                aff, res = fit_affine(src, dst)
                unit = 1.0
                if crs == 4326: unit = 111_320.0   # degrees to metres, for the report only
                rms = math.sqrt(sum(r * r for r in res) / len(res)) * unit
                method = 'control_points'; pts = [dict(col=p[0], row=p[1], x=p[2], y=p[3], residual_m=round(r * unit, 3)) for p, r in zip(P, res)]
            else: raise HTTPException(422, 'send a world file or control points')
            corners = [apply(aff, x, y) for x, y in ((-0.5, -0.5), (sw - 0.5, -0.5), (sw - 0.5, sh - 0.5), (-0.5, sh - 0.5))]
            ll = to_wgs84(c, crs, corners)
            ring = ll + [ll[0]]
            fp = json.dumps(dict(type='Polygon', coordinates=[[list(p) for p in ring]]))
            ov = q1(c, "SELECT ST_Area(ST_Intersection(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326), geom)::geography) / NULLIF(ST_Area(geom::geography),0) share FROM gaz.feature WHERE feature_id=%s", [fp, sheet_id])
            buf = io.BytesIO(); im.save(buf, 'JPEG', quality=80, optimize=True)
            c.execute("""INSERT INTO gaz.rim_image(sheet_id, title, image, width, height, orig_width, orig_height, crs, affine, gcps, rms_m, method, footprint, source, uploaded_by)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s,%s)
                         ON CONFLICT (sheet_id) DO UPDATE SET title=EXCLUDED.title, image=EXCLUDED.image, width=EXCLUDED.width, height=EXCLUDED.height, orig_width=EXCLUDED.orig_width,
                           orig_height=EXCLUDED.orig_height, crs=EXCLUDED.crs, affine=EXCLUDED.affine, gcps=EXCLUDED.gcps, rms_m=EXCLUDED.rms_m, method=EXCLUDED.method,
                           footprint=EXCLUDED.footprint, source=EXCLUDED.source, uploaded_by=EXCLUDED.uploaded_by, uploaded_at=now()""",
                      [sheet_id, feat['preferred_name'], buf.getvalue(), sw, sh, ow, oh, crs, list(aff), json.dumps(pts), rms, method, fp, source, u.user_id])
            audit(c, u, 'rim.upload', 'rim_sheet', sheet_id, dict(method=method, rms_m=round(rms, 3), size=[ow, oh], stored=[sw, sh], crs=crs))
        with _lock: _img_cache.pop(sheet_id, None); _ov_cache.clear()
        return dict(sheet_id=sheet_id, iiif=f'/iiif/3/{iiif_id(sheet_id)}/info.json', method=method, rms_m=round(rms, 3), stored=[sw, sh],
                    sheet_overlap_share=round(ov['share'] or 0, 3) if ov else None)

    @app.get('/api/rim/sheets')
    def rim_list(town: str | None = None, u=Depends(current_user)):
        with pool.connection() as c:
            return qa(c, """SELECT r.sheet_id, r.title, f.town, r.method, r.rms_m, r.crs, r.width, r.height, r.orig_width, r.orig_height, r.uploaded_at,
                                   ST_XMin(r.footprint) minx, ST_YMin(r.footprint) miny, ST_XMax(r.footprint) maxx, ST_YMax(r.footprint) maxy
                            FROM gaz.rim_image r JOIN gaz.feature f ON f.feature_id = r.sheet_id WHERE (%s::text IS NULL OR f.town=%s) ORDER BY r.sheet_id""", [town, town])

    @app.get('/api/parcels/{fid}/sheets')
    def parcel_sheets(fid: str):
        with pool.connection() as c:
            return qa(c, """SELECT r.sheet_id, r.title, r.method, r.rms_m FROM gaz.rim_image r JOIN gaz.feature p ON p.feature_id=%s
                            WHERE ST_Intersects(r.footprint, coalesce(p.geom, p.pt)) ORDER BY r.sheet_id""", [fid])

    # ---- IIIF Image API 3.0 ----
    def info_doc(request, sheet_id):
        with pool.connection() as c: m = sheet_meta(c, sheet_id)
        b = _base(request); iid = iiif_id(sheet_id)
        sf = [1, 2, 4, 8, 16]
        return {'@context': 'http://iiif.io/api/image/3/context.json', 'id': f'{b}/iiif/3/{iid}', 'type': 'ImageService3', 'protocol': 'http://iiif.io/api/image',
                'profile': 'level1', 'width': m['width'], 'height': m['height'], 'maxWidth': m['width'], 'maxHeight': m['height'],
                'tiles': [{'width': 512, 'scaleFactors': [s for s in sf if s == 1 or max(m['width'], m['height']) / s >= 256]}],
                'extraFormats': ['png'], 'extraQualities': ['gray'], 'extraFeatures': ['sizeByW', 'sizeByH', 'sizeByWh', 'sizeByPct', 'regionByPct', 'regionSquare', 'rotationBy90s', 'mirroring']}

    @app.get('/iiif/3/{iid}/info.json')
    def iiif_info(iid: str, request: Request):
        return JSONResponse(info_doc(request, sheet_of(iid)), media_type='application/ld+json;profile="http://iiif.io/api/image/3/context.json"',
                            headers={'Access-Control-Allow-Origin': '*'})

    @app.get('/iiif/3/{iid}/{region}/{size}/{rotation}/{qf}')
    def iiif_image(iid: str, region: str, size: str, rotation: str, qf: str):
        from PIL import Image, ImageOps
        m = re.match(r'^(default|color|gray|bitonal)\.(jpg|png|webp)$', qf)
        if not m: raise HTTPException(400, 'quality.format must be default|color|gray|bitonal . jpg|png|webp')
        quality, fmt = m.groups()
        im = load_image(sheet_of(iid)); W, Hh = im.size
        # region
        if region == 'full': x, y, w, h = 0, 0, W, Hh
        elif region == 'square': s = min(W, Hh); x, y, w, h = (W - s) // 2, (Hh - s) // 2, s, s
        else:
            pct = region.startswith('pct:'); vals = region[4:] if pct else region
            try: x, y, w, h = [float(v) for v in vals.split(',')]
            except ValueError: raise HTTPException(400, 'region not understood')
            if pct: x, y, w, h = x * W / 100, y * Hh / 100, w * W / 100, h * Hh / 100
            x, y = max(0, int(round(x))), max(0, int(round(y))); w, h = min(int(round(w)), W - x), min(int(round(h)), Hh - y)
            if w <= 0 or h <= 0: raise HTTPException(400, 'region outside the image')
        # size
        up = size.startswith('^'); sz = size[1:] if up else size
        if sz == 'max': ow, oh = w, h
        elif sz.startswith('pct:'):
            p = float(sz[4:]); ow, oh = max(1, round(w * p / 100)), max(1, round(h * p / 100))
        else:
            keep = sz.startswith('!'); sz = sz.lstrip('!')
            try: a, bb = sz.split(',')
            except ValueError: raise HTTPException(400, 'size not understood')
            if a and bb:
                ow, oh = int(a), int(bb)
                if keep: r = min(ow / w, oh / h); ow, oh = max(1, round(w * r)), max(1, round(h * r))
            elif a: ow = int(a); oh = max(1, round(h * ow / w))
            elif bb: oh = int(bb); ow = max(1, round(w * oh / h))
            else: raise HTTPException(400, 'size not understood')
        if not up and (ow > w or oh > h): raise HTTPException(400, 'upscaling needs the ^ prefix')
        if ow * oh > 40_000_000: raise HTTPException(400, 'requested image too large')
        out = im.crop((x, y, x + w, y + h)).resize((ow, oh), Image.BILINEAR if (ow < w) else Image.NEAREST)
        mirror = rotation.startswith('!'); rot = rotation.lstrip('!')
        if rot not in ('0', '90', '180', '270'): raise HTTPException(400, 'rotation must be a multiple of 90')
        if mirror: out = ImageOps.mirror(out)
        if rot != '0': out = out.rotate(-int(rot), expand=True)
        if quality == 'gray': out = out.convert('L')
        elif quality == 'bitonal': out = out.convert('1')
        buf = io.BytesIO(); out.save(buf, {'jpg': 'JPEG', 'png': 'PNG', 'webp': 'WEBP'}[fmt], **({'quality': 82} if fmt == 'jpg' else {}))
        return Response(buf.getvalue(), media_type={'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}[fmt],
                        headers={'Cache-Control': 'private, max-age=3600', 'Access-Control-Allow-Origin': '*'})

    def georef_points(c, m):
        aff = m['affine']; W, Hh = m['width'], m['height']
        px = [(cx, cy) for cy in (0, Hh / 2, Hh) for cx in (0, W / 2, W)]
        mapped = [apply(aff, x - 0.5, y - 0.5) for x, y in px]
        return px, to_wgs84(c, m['crs'], mapped)

    def georef_doc(request, sheet_id):
        b = _base(request); iid = iiif_id(sheet_id)
        with pool.connection() as c:
            m = sheet_meta(c, sheet_id); px, ll = georef_points(c, m)
        W, Hh = m['width'], m['height']
        return {'@context': ['http://iiif.io/api/extension/georef/1/context.json', 'http://iiif.io/api/presentation/3/context.json'],
                'id': f'{b}/iiif/3/{iid}/georef.json', 'type': 'Annotation', 'motivation': 'georeferencing',
                'target': {'type': 'SpecificResource', 'source': {'id': f'{b}/iiif/3/{iid}/canvas', 'type': 'Canvas', 'width': W, 'height': Hh,
                                                                  'partOf': [{'id': f'{b}/iiif/3/{iid}/manifest.json', 'type': 'Manifest'}]},
                           'selector': {'type': 'SvgSelector', 'value': f'<svg width="{W}" height="{Hh}"><polygon points="0,0 {W},0 {W},{Hh} 0,{Hh}" /></svg>'}},
                'body': {'type': 'FeatureCollection', 'transformation': {'type': 'polynomial', 'options': {'order': 1}},
                         'features': [{'type': 'Feature', 'properties': {'resourceCoords': [round(x, 2), round(y, 2)]},
                                       'geometry': {'type': 'Point', 'coordinates': [round(lo, 8), round(la, 8)]}} for (x, y), (lo, la) in zip(px, ll)]},
                'o3:method': m['method'], 'o3:rms_m': m['rms_m'], 'o3:crs': f"EPSG:{m['crs']}"}

    @app.get('/iiif/3/{iid}/georef.json')
    def iiif_georef(iid: str, request: Request):
        return JSONResponse(georef_doc(request, sheet_of(iid)), media_type='application/ld+json', headers={'Access-Control-Allow-Origin': '*'})

    @app.get('/iiif/3/{iid}/manifest.json')
    def iiif_manifest(iid: str, request: Request):
        b = _base(request); sheet_id = sheet_of(iid)
        with pool.connection() as c: m = sheet_meta(c, sheet_id)
        svc = info_doc(request, sheet_id)
        canvas = f'{b}/iiif/3/{iid}/canvas'
        doc = {'@context': 'http://iiif.io/api/presentation/3/context.json', 'id': f'{b}/iiif/3/{iid}/manifest.json', 'type': 'Manifest',
               'label': {'en': [m['title']]}, 'summary': {'en': [f"Registry Index Map scan, georeferenced by {m['method'].replace('_', ' ')} in EPSG:{m['crs']}"]},
               'rights': 'http://rightsstatements.org/vocab/InC/1.0/', 'requiredStatement': {'label': {'en': ['Notice']}, 'value': {'en': ['Research copy of a Survey of Kenya / Ministry of Lands RIM sheet. Not an official map.']}},
               'items': [{'id': canvas, 'type': 'Canvas', 'width': m['width'], 'height': m['height'],
                          'items': [{'id': f'{canvas}/page', 'type': 'AnnotationPage', 'items': [{'id': f'{canvas}/page/image', 'type': 'Annotation', 'motivation': 'painting', 'target': canvas,
                                    'body': {'id': f'{b}/iiif/3/{iid}/full/max/0/default.jpg', 'type': 'Image', 'format': 'image/jpeg', 'width': m['width'], 'height': m['height'],
                                             'service': [{'id': svc['id'], 'type': 'ImageService3', 'profile': 'level1'}]}}]}],
                          'annotations': [{'id': f'{canvas}/georef-page', 'type': 'AnnotationPage', 'items': [georef_doc(request, sheet_id)]}]}]}
        return JSONResponse(doc, media_type='application/ld+json', headers={'Access-Control-Allow-Origin': '*'})

    # ---- warped overlay for the web map (EPSG:3857, north up) ----
    _ov_cache: OrderedDict = OrderedDict()
    @app.get('/api/rim/sheets/{iid}/overlay.json')
    def rim_overlay_meta(iid: str, max: int = Query(2048, ge=256, le=4096)):
        return overlay(sheet_of(iid), max)[0]

    @app.get('/api/rim/sheets/{iid}/overlay.png')
    def rim_overlay_png(iid: str, max: int = Query(2048, ge=256, le=4096)):
        return Response(overlay(sheet_of(iid), max)[1], media_type='image/png', headers={'Cache-Control': 'private, max-age=3600'})

    def overlay(sheet_id, side):
        from PIL import Image
        key = (sheet_id, side)
        if key in _ov_cache: return _ov_cache[key]
        im = load_image(sheet_id)
        with pool.connection() as c:
            m = sheet_meta(c, sheet_id); aff = tuple(m['affine']); W, Hh = m['width'], m['height']
            grid = [(x, y) for y in (-0.5, Hh / 2, Hh - 0.5) for x in (-0.5, W / 2, W - 0.5)]
            native = [apply(aff, x, y) for x, y in grid]
            merc = to_wgs84(c, m['crs'], native, 3857)
        # 3857 -> native is close to affine over one sheet; the residual of that fit is reported
        m2n, res = fit_affine(merc, native)
        minx, maxx = min(p[0] for p in merc), max(p[0] for p in merc); miny, maxy = min(p[1] for p in merc), max(p[1] for p in merc)
        res_px = (maxx - minx) / side if (maxx - minx) >= (maxy - miny) else (maxy - miny) / side
        ow, oh = max(1, round((maxx - minx) / res_px)), max(1, round((maxy - miny) / res_px))
        out2merc = (res_px, 0.0, minx + res_px / 2, 0.0, -res_px, maxy - res_px / 2)
        t = compose(invert_affine(aff), compose(m2n, out2merc))          # output pixel -> source pixel (centre convention)
        # Pillow evaluates the transform at output pixel centres (i + .5) and reads input coordinates in which pixel k spans [k, k + 1)
        pil = (t[0], t[1], t[2] - 0.5 * (t[0] + t[1]) + 0.5, t[3], t[4], t[5] - 0.5 * (t[3] + t[4]) + 0.5)
        rgb = im.convert('RGB').transform((ow, oh), Image.AFFINE, pil, resample=Image.BILINEAR)
        mask = Image.new('L', im.size, 255).transform((ow, oh), Image.AFFINE, pil, resample=Image.NEAREST, fillcolor=0)
        rgba = rgb.convert('RGBA'); rgba.putalpha(mask)
        buf = io.BytesIO(); rgba.save(buf, 'PNG', optimize=True)
        meta = dict(sheet_id=sheet_id, extent=[minx, miny, maxx, maxy], projection='EPSG:3857', size=[ow, oh], method=m['method'], rms_m=m['rms_m'],
                    reprojection_fit_max_m=round(max(res), 3), url=f'/api/rim/sheets/{iiif_id(sheet_id)}/overlay.png?max={side}',
                    iiif=f'/iiif/3/{iiif_id(sheet_id)}/manifest.json', georef=f'/iiif/3/{iiif_id(sheet_id)}/georef.json')
        _ov_cache[key] = (meta, buf.getvalue())
        while len(_ov_cache) > 6: _ov_cache.popitem(last=False)
        return _ov_cache[key]

    # ======================= 3 STAC =======================
    SCENES = {'Nyeri': {'2020': ['S2B_MSIL2A_20200208T074009_R092_T37MBV_20201001T094217', 'S2A_MSIL2A_20200203T074121_R092_T37MBV_20200930T144812', 'S2B_MSIL2A_20200228T073839_R092_T37MBV_20200929T004932'],
                        '2025': ['S2B_MSIL2A_20250303T073729_R092_T37MBV_20250303T095920', 'S2A_MSIL2A_20250107T074311_R092_T37MBV_20250107T114653', 'S2B_MSIL2A_20250221T073839_R092_T37MBV_20250221T095937']},
              'Kisii': {'2020': ['S2B_MSIL2A_20200211T074959_R135_T36MXE_20201001T175426', 'S2A_MSIL2A_20200216T075011_R135_T36MXE_20200929T093213', 'S2A_MSIL2A_20200107T075311_R135_T36MXE_20201029T110019'],
                        '2025': ['S2C_MSIL2A_20250301T074901_R135_T36MXE_20250301T112614', 'S2C_MSIL2A_20250219T075011_R135_T36MXE_20250219T114112', 'S2B_MSIL2A_20250105T075229_R135_T36MXE_20250105T095149']}}
    PC = 'https://planetarycomputer.microsoft.com/api/stac/v1/collections/sentinel-2-l2a/items/'
    STAC_COLL = {
        'sentinel2-rgb-composites': dict(title='Sentinel-2 true-colour median composites', product='rgb', file='{t}_s2_{y}_rgb.tif', layer='{t}_s2_{y}',
                                         description='Per-band median of clear Sentinel-2 L2A observations (at least two clear dates per pixel), 10 m, used as the image pair of the Objective 2 change screen.'),
        'ndvi': dict(title='NDVI from the Sentinel-2 composites', product='ndvi', file='{t}_ndvi_{y}.tif', layer='{t}_ndvi_{y}',
                     description='Normalised difference vegetation index of each composite; the change screen compares the two epochs with an absolute threshold of 0.2.'),
        'landcover-rf': dict(title='Random-forest land cover of the composites', product='lulc', file='{t}_lulc_{y}.tif', layer='{t}_lulc_{y}',
                             description='Exploratory random-forest classification trained on ESA WorldCover 2020 labels (proxy labels, not independent ground truth).')}
    STAC_EXT = ['https://stac-extensions.github.io/projection/v2.0.0/schema.json', 'https://stac-extensions.github.io/raster/v1.1.0/schema.json']
    _stac = {}

    def stac_items(b):
        if 'items' not in _stac:
            from PIL import Image
            items = []
            with pool.connection() as c:
                ep = {r[0]: (r[1], r[2]) for r in c.execute('SELECT town, first_dates, second_dates FROM cadastre.eo_epoch').fetchall()}
                for cid, d in STAC_COLL.items():
                    for town, code in (('Nyeri', 'ny'), ('Kisii', 'ks')):
                        for y in ('2020', '2025'):
                            f = os.path.join(RASTER, d['file'].format(t=code, y=y))
                            if not os.path.exists(f): continue
                            im = Image.open(f); w, h = im.size; tg = im.tag_v2; sxp, syp = tg[33550][:2]; tp = tg[33922]
                            x0, y1 = tp[3], tp[4]; x1, y0 = x0 + w * sxp, y1 - h * syp
                            bb = c.execute('SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e), ST_AsGeoJSON(e, 7) FROM (SELECT ST_Transform(ST_MakeEnvelope(%s,%s,%s,%s,%s), 4326) e) q',
                                           [x0, y0, x1, y1, UTM[town]]).fetchone()
                            dates = ep[town][0] if y == '2020' else ep[town][1]
                            iid = f'{code}-{ {"rgb": "s2", "ndvi": "ndvi", "lulc": "lulc"}[d["product"]] }-{y}'.replace(' ', '')
                            items.append(dict(cid=cid, id=iid, town=town, bbox=[round(v, 7) for v in bb[:4]], geometry=json.loads(bb[4]),
                                              start=min(dates).isoformat() + 'T00:00:00Z', end=max(dates).isoformat() + 'T23:59:59Z', epsg=UTM[town],
                                              shape=[h, w], transform=[sxp, 0, x0, 0, -syp, y1], file=os.path.basename(f), layer=d['layer'].format(t=code, y=y),
                                              scenes=SCENES[town][y], product=d['product'], dtype={'RGB': 'uint8', 'L': 'uint8', 'F': 'float32'}.get(im.mode, 'uint8')))
            _stac['items'] = items
        return _stac['items']

    def stac_item_doc(it, b):
        cid = it['cid']
        return {'type': 'Feature', 'stac_version': '1.1.0', 'stac_extensions': STAC_EXT, 'id': it['id'], 'collection': cid, 'bbox': it['bbox'], 'geometry': it['geometry'],
                'properties': {'datetime': None, 'start_datetime': it['start'], 'end_datetime': it['end'], 'title': f"{it['town']} {STAC_COLL[cid]['title'].lower()} {it['start'][:4]}",
                               'platform': 'sentinel-2', 'instruments': ['msi'], 'gsd': 10, 'proj:code': f"EPSG:{it['epsg']}", 'proj:shape': it['shape'], 'proj:transform': it['transform'],
                               'o3:town': it['town'], 'o3:scene_count': len(it['scenes']),
                               'o3:interpretation': 'Composite of the acquisition dates given; the dates are image dates, not dates of legal effect.'},
                'links': [{'rel': 'self', 'href': f"{b}/stac/collections/{cid}/items/{it['id']}", 'type': 'application/geo+json'},
                          {'rel': 'parent', 'href': f'{b}/stac/collections/{cid}', 'type': 'application/json'},
                          {'rel': 'collection', 'href': f'{b}/stac/collections/{cid}', 'type': 'application/json'},
                          {'rel': 'root', 'href': f'{b}/stac', 'type': 'application/json'}] +
                         [{'rel': 'derived_from', 'href': PC + s, 'type': 'application/geo+json', 'title': s} for s in it['scenes']],
                'assets': {'data': {'href': f"{b}/stac/assets/{it['file']}", 'type': 'image/tiff; application=geotiff', 'roles': ['data'],
                                    'raster:bands': [{'data_type': it['dtype'], 'spatial_resolution': 10}]},
                           'visual': {'href': f"{b}/ogc/ms?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS={it['layer']}&STYLES=&CRS=EPSG:4326&BBOX={it['bbox'][1]},{it['bbox'][0]},{it['bbox'][3]},{it['bbox'][2]}&WIDTH=800&HEIGHT=500&FORMAT=image/png",
                                      'type': 'image/png', 'roles': ['visual', 'overview'], 'title': 'WMS rendering'}}}

    def stac_coll_doc(cid, b):
        its = [i for i in stac_items(b) if i['cid'] == cid]
        bbs = [i['bbox'] for i in its]
        return {'type': 'Collection', 'stac_version': '1.1.0', 'stac_extensions': [], 'id': cid, 'title': STAC_COLL[cid]['title'], 'description': STAC_COLL[cid]['description'],
                'license': 'CC-BY-4.0', 'keywords': ['Sentinel-2', 'Kenya', 'cadastre', 'change detection', 'Nyeri', 'Kisii'],
                'providers': [{'name': 'ESA / Copernicus', 'roles': ['producer'], 'url': 'https://sentinel.esa.int'},
                              {'name': 'Microsoft Planetary Computer', 'roles': ['host'], 'url': 'https://planetarycomputer.microsoft.com'},
                              {'name': '4D cadastral test platform (PhD research)', 'roles': ['processor']}],
                'extent': {'spatial': {'bbox': [[min(b_[0] for b_ in bbs), min(b_[1] for b_ in bbs), max(b_[2] for b_ in bbs), max(b_[3] for b_ in bbs)]] + bbs if bbs else [[-180, -90, 180, 90]]},
                           'temporal': {'interval': [[min(i['start'] for i in its), max(i['end'] for i in its)]] if its else [[None, None]]}},
                'summaries': {'platform': ['sentinel-2'], 'gsd': [10]},
                'links': [{'rel': 'self', 'href': f'{b}/stac/collections/{cid}', 'type': 'application/json'}, {'rel': 'root', 'href': f'{b}/stac', 'type': 'application/json'},
                          {'rel': 'parent', 'href': f'{b}/stac', 'type': 'application/json'}, {'rel': 'items', 'href': f'{b}/stac/collections/{cid}/items', 'type': 'application/geo+json'}]}

    STAC_CONF = ['https://api.stacspec.org/v1.0.0/core', 'https://api.stacspec.org/v1.0.0/collections', 'https://api.stacspec.org/v1.0.0/ogcapi-features',
                 'https://api.stacspec.org/v1.0.0/item-search', 'http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/core', 'http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/geojson']

    @app.get('/stac')
    def stac_root(request: Request):
        b = _base(request)
        return {'type': 'Catalog', 'stac_version': '1.1.0', 'id': 'o3-4d-cadastre', 'title': '4D cadastral test platform: Earth observation evidence',
                'description': 'Dated Sentinel-2 products behind the Objective 2 change screen for Nyeri and Kisii. The Kitale orthophoto and its land-cover product are undated, so they are not catalogued here: a STAC item needs an acquisition time.',
                'conformsTo': STAC_CONF,
                'links': [{'rel': 'self', 'href': f'{b}/stac', 'type': 'application/json'}, {'rel': 'root', 'href': f'{b}/stac', 'type': 'application/json'},
                          {'rel': 'conformance', 'href': f'{b}/stac/conformance', 'type': 'application/json'},
                          {'rel': 'data', 'href': f'{b}/stac/collections', 'type': 'application/json'},
                          {'rel': 'search', 'href': f'{b}/stac/search', 'type': 'application/geo+json', 'method': 'GET'},
                          {'rel': 'search', 'href': f'{b}/stac/search', 'type': 'application/geo+json', 'method': 'POST'}] +
                         [{'rel': 'child', 'href': f'{b}/stac/collections/{c}', 'type': 'application/json', 'title': d['title']} for c, d in STAC_COLL.items()]}

    @app.get('/stac/conformance')
    def stac_conf(): return {'conformsTo': STAC_CONF}

    @app.get('/stac/collections')
    def stac_colls(request: Request):
        b = _base(request)
        return {'collections': [stac_coll_doc(c, b) for c in STAC_COLL], 'links': [{'rel': 'self', 'href': f'{b}/stac/collections', 'type': 'application/json'}]}

    @app.get('/stac/collections/{cid}')
    def stac_coll(cid: str, request: Request):
        if cid not in STAC_COLL: raise HTTPException(404, 'no such collection')
        return stac_coll_doc(cid, _base(request))

    def stac_filter(b, collections=None, ids=None, bbox=None, datetime=None):
        out = stac_items(b)
        if collections: out = [i for i in out if i['cid'] in collections]
        if ids: out = [i for i in out if i['id'] in ids]
        if bbox:
            x0, y0, x1, y1 = bbox; out = [i for i in out if not (i['bbox'][2] < x0 or i['bbox'][0] > x1 or i['bbox'][3] < y0 or i['bbox'][1] > y1)]
        if datetime:
            a, _, z = datetime.partition('/') if '/' in datetime else (datetime, None, datetime)
            a = None if a in ('', '..') else a[:10]; z = None if z in ('', '..', None) else z[:10]
            out = [i for i in out if (a is None or i['end'][:10] >= a) and (z is None or i['start'][:10] <= z)]
        return out

    def fc(items, b, links):
        return JSONResponse({'type': 'FeatureCollection', 'features': [stac_item_doc(i, b) for i in items], 'numberMatched': len(items), 'numberReturned': len(items), 'links': links},
                            media_type='application/geo+json')

    def _bbox(s):
        if not s: return None
        try: v = [float(x) for x in s.split(',')]; assert len(v) == 4; return v
        except Exception: raise HTTPException(400, 'bbox must be minx,miny,maxx,maxy')

    @app.get('/stac/collections/{cid}/items')
    def stac_coll_items(cid: str, request: Request, bbox: str | None = None, datetime: str | None = None, limit: int = Query(100, le=1000)):
        if cid not in STAC_COLL: raise HTTPException(404, 'no such collection')
        b = _base(request)
        return fc(stac_filter(b, [cid], None, _bbox(bbox), datetime)[:limit], b, [{'rel': 'self', 'href': f'{b}/stac/collections/{cid}/items', 'type': 'application/geo+json'}])

    @app.get('/stac/collections/{cid}/items/{iid}')
    def stac_item(cid: str, iid: str, request: Request):
        b = _base(request); its = stac_filter(b, [cid], [iid])
        if not its: raise HTTPException(404, 'no such item')
        return JSONResponse(stac_item_doc(its[0], b), media_type='application/geo+json')

    @app.get('/stac/search')
    def stac_search(request: Request, collections: str | None = None, ids: str | None = None, bbox: str | None = None, datetime: str | None = None, limit: int = Query(100, le=1000)):
        b = _base(request)
        return fc(stac_filter(b, collections.split(',') if collections else None, ids.split(',') if ids else None, _bbox(bbox), datetime)[:limit], b,
                  [{'rel': 'self', 'href': str(request.url), 'type': 'application/geo+json'}])

    @app.post('/stac/search')
    async def stac_search_post(request: Request):
        b = _base(request)
        try: q = await request.json()
        except Exception: q = {}
        bb = q.get('bbox')
        return fc(stac_filter(b, q.get('collections'), q.get('ids'), bb if bb and len(bb) == 4 else None, q.get('datetime'))[:int(q.get('limit', 100))], b,
                  [{'rel': 'self', 'href': f'{b}/stac/search', 'type': 'application/geo+json', 'method': 'POST'}])

    @app.get('/stac/assets/{name}')
    def stac_asset(name: str):
        if not re.match(r'^(ny|ks)_(s2_\d{4}_rgb|ndvi_\d{4}|lulc_\d{4})\.tif$', name): raise HTTPException(404, 'no such asset')
        f = os.path.join(RASTER, name)
        if not os.path.exists(f): raise HTTPException(404, 'no such asset')
        return Response(open(f, 'rb').read(), media_type='image/tiff; application=geotiff', headers={'Content-Disposition': f'attachment; filename="{name}"'})

    # ======================= 4a OGC API - Processes =======================
    from processes import PROCESSES

    class _In:
        def __init__(self, v): self.data = v
    class _Out:
        def __init__(self): self.data = None
    class _Req:
        def __init__(self, inputs): self.inputs = {k: [_In(v)] for k, v in inputs.items() if v is not None}
    class _Resp:
        def __init__(self, outs): self.outputs = {o: _Out() for o in outs}

    PROC = {p.identifier: p for p in PROCESSES}
    TYPEMAP = {'string': {'type': 'string'}, 'integer': {'type': 'integer'}, 'float': {'type': 'number'}, 'date': {'type': 'string', 'format': 'date'}, 'boolean': {'type': 'boolean'}}

    def proc_desc(p, b, full=True):
        d = {'id': p.identifier, 'title': p.title, 'description': p.abstract, 'version': '1.0.0', 'jobControlOptions': ['sync-execute', 'async-execute'], 'outputTransmission': ['value'],
             'links': [{'rel': 'self', 'href': f'{b}/oapi/processes/{p.identifier}', 'type': 'application/json'},
                       {'rel': 'http://www.opengis.net/def/rel/ogc/1.0/execute', 'href': f'{b}/oapi/processes/{p.identifier}/execution', 'type': 'application/json'}]}
        if full:
            ins = {}
            for i in p.inputs:
                s = dict(TYPEMAP.get(getattr(i, 'data_type', 'string') or 'string', {'type': 'string'}))
                av = [v.value for v in (getattr(i, 'allowed_values', None) or []) if getattr(v, 'value', None) is not None]
                if av: s['enum'] = av
                ins[i.identifier] = {'title': i.title, 'schema': s, 'minOccurs': i.min_occurs, 'maxOccurs': 1}
            outs = {}
            for o in p.outputs:
                if hasattr(o, 'data_type') and o.data_type: outs[o.identifier] = {'title': o.title, 'schema': TYPEMAP.get(o.data_type, {'type': 'string'})}
                else: outs[o.identifier] = {'title': o.title, 'schema': {'type': 'object', 'contentMediaType': 'application/json'}}
            d.update(inputs=ins, outputs=outs)
        return d

    def run_process(pid, inputs):
        p = PROC[pid]
        missing = [i.identifier for i in p.inputs if i.min_occurs > 0 and inputs.get(i.identifier) in (None, '')]
        if missing: raise HTTPException(400, f'missing inputs: {", ".join(missing)}')
        conv = {}
        for i in p.inputs:
            v = inputs.get(i.identifier)
            if v is None: continue
            t = getattr(i, 'data_type', 'string')
            try:
                if t == 'date': v = dt.date.fromisoformat(str(v)[:10])
                elif t == 'float': v = float(v)
                elif t == 'integer': v = int(v)
            except ValueError: raise HTTPException(400, f'input {i.identifier} is not a valid {t}')
            av = [x.value for x in (getattr(i, 'allowed_values', None) or []) if getattr(x, 'value', None) is not None]
            if av and v not in av: raise HTTPException(400, f'input {i.identifier} must be one of {av}')
            conv[i.identifier] = v
        resp = _Resp([o.identifier for o in p.outputs])
        p.handler(_Req(conv), resp)
        out = {}
        for k, o in resp.outputs.items():
            v = o.data
            if isinstance(v, str) and v[:1] in '{[':
                try: v = json.loads(v)
                except ValueError: pass
            out[k] = v
        return out

    @app.get('/oapi/processes')
    def processes(request: Request):
        b = _base(request)
        return {'processes': [proc_desc(p, b, False) for p in PROCESSES], 'links': [{'rel': 'self', 'href': f'{b}/oapi/processes', 'type': 'application/json'}]}

    @app.get('/oapi/processes/{pid}')
    def process(pid: str, request: Request):
        if pid not in PROC: raise HTTPException(404, 'no such process')
        return proc_desc(PROC[pid], _base(request))

    @app.post('/oapi/processes/{pid}/execution')
    async def execute(pid: str, request: Request, prefer: str | None = Header(default=None), u=Depends(current_user)):
        if pid not in PROC: raise HTTPException(404, 'no such process')
        try: body = await request.json()
        except Exception: body = {}
        inputs = body.get('inputs', {}) if isinstance(body, dict) else {}
        b = _base(request)
        if prefer and 'respond-async' in prefer:
            jid = secrets.token_hex(8)
            with Tx(u) as c:
                c.execute("INSERT INTO app.job(job_id, process_id, status, user_id, inputs) VALUES (%s,%s,'accepted',%s,%s)", [jid, pid, u.user_id, json.dumps(inputs)])
            def work():
                with pool.connection() as c:
                    c.execute("UPDATE app.job SET status='running', started=now() WHERE job_id=%s", [jid]); c.commit()
                    try:
                        r = run_process(pid, inputs)
                        c.execute("UPDATE app.job SET status='successful', results=%s, finished=now() WHERE job_id=%s", [json.dumps(r, default=str), jid])
                    except Exception as e:
                        c.rollback(); c.execute("UPDATE app.job SET status='failed', message=%s, finished=now() WHERE job_id=%s", [str(getattr(e, 'detail', e))[:500], jid])
                    c.commit()
            threading.Thread(target=work, daemon=True).start()
            return JSONResponse(job_doc(dict(job_id=jid, process_id=pid, status='accepted', created=dt.datetime.now(dt.timezone.utc), started=None, finished=None, message=None), b),
                                status_code=201, headers={'Location': f'{b}/oapi/jobs/{jid}', 'Preference-Applied': 'respond-async'})
        return JSONResponse(_json(run_process(pid, inputs)))

    def job_doc(j, b):
        return {'jobID': j['job_id'], 'processID': j['process_id'], 'type': 'process', 'status': j['status'], 'message': j.get('message'),
                'created': j['created'].isoformat() if j.get('created') else None, 'started': j['started'].isoformat() if j.get('started') else None,
                'finished': j['finished'].isoformat() if j.get('finished') else None,
                'links': [{'rel': 'self', 'href': f"{b}/oapi/jobs/{j['job_id']}", 'type': 'application/json'}] +
                         ([{'rel': 'http://www.opengis.net/def/rel/ogc/1.0/results', 'href': f"{b}/oapi/jobs/{j['job_id']}/results", 'type': 'application/json'}] if j['status'] == 'successful' else [])}

    @app.get('/oapi/jobs')
    def jobs(request: Request, u=Depends(current_user)):
        b = _base(request)
        with pool.connection() as c:
            rows = qa(c, 'SELECT * FROM app.job WHERE user_id IS NOT DISTINCT FROM %s ORDER BY created DESC LIMIT 100', [u.user_id])
        return {'jobs': [job_doc(j, b) for j in rows], 'links': [{'rel': 'self', 'href': f'{b}/oapi/jobs', 'type': 'application/json'}]}

    @app.get('/oapi/jobs/{jid}')
    def job(jid: str, request: Request, u=Depends(current_user)):
        with pool.connection() as c: j = q1(c, 'SELECT * FROM app.job WHERE job_id=%s AND user_id IS NOT DISTINCT FROM %s', [jid, u.user_id])
        if not j: raise HTTPException(404, 'no such job')
        return job_doc(j, _base(request))

    @app.get('/oapi/jobs/{jid}/results')
    def job_results(jid: str, u=Depends(current_user)):
        with pool.connection() as c: j = q1(c, 'SELECT * FROM app.job WHERE job_id=%s AND user_id IS NOT DISTINCT FROM %s', [jid, u.user_id])
        if not j: raise HTTPException(404, 'no such job')
        if j['status'] != 'successful': raise HTTPException(404, f"results not ready (job is {j['status']})")
        return j['results']

    ext.CONFORMANCE += ['http://www.opengis.net/spec/ogcapi-processes-1/1.0/conf/core', 'http://www.opengis.net/spec/ogcapi-processes-1/1.0/conf/ogc-process-description',
                        'http://www.opengis.net/spec/ogcapi-processes-1/1.0/conf/json', 'http://www.opengis.net/spec/ogcapi-processes-1/1.0/conf/job-list',
                        'http://www.opengis.net/spec/ogcapi-records-1/1.0/conf/core', 'http://www.opengis.net/spec/ogcapi-records-1/1.0/conf/record-core',
                        'http://www.opengis.net/spec/ogcapi-records-1/1.0/conf/record-collection', 'http://www.opengis.net/spec/ogcapi-records-1/1.0/conf/json']
    ext.LANDING_LINKS += [('processes', 'http://www.opengis.net/def/rel/ogc/1.0/processes', 'Processes (OGC API - Processes)'),
                          ('jobs', 'http://www.opengis.net/def/rel/ogc/1.0/job-list', 'Jobs')]

    # ======================= 4b OGC API - Records (catalogue collection) =======================
    def records(b):
        recs = []
        def rec(rid, typ, title, desc, kw, links, geom=None, time_=None, themes=None):
            recs.append({'id': rid, 'type': 'Feature', 'geometry': geom, 'time': time_, 'conformsTo': ['http://www.opengis.net/spec/ogcapi-records-1/1.0/req/record-core'],
                         'properties': {'type': typ, 'title': title, 'description': desc, 'keywords': kw, 'language': {'code': 'en'}, 'license': 'research use',
                                        'themes': themes or [], 'formats': sorted({l.get('type', '') for l in links if l.get('type')})},
                         'links': links})
        for cid, m in ext.COLL.items():
            rec(f'oapi-{cid}', 'dataset', m['title'], f"OGC API - Features collection {cid}.", ['OGC API Features', 'cadastre', 'Kenya'],
                [{'rel': 'item', 'href': f'{b}/oapi/collections/{cid}/items', 'type': 'application/geo+json', 'title': 'Features'},
                 {'rel': 'describedby', 'href': f'{b}/oapi/collections/{cid}/queryables', 'type': 'application/schema+json', 'title': 'Queryables'}])
        for cid, d in STAC_COLL.items():
            its = [i for i in stac_items(b) if i['cid'] == cid]
            bb = [min(i['bbox'][0] for i in its), min(i['bbox'][1] for i in its), max(i['bbox'][2] for i in its), max(i['bbox'][3] for i in its)] if its else None
            rec(f'stac-{cid}', 'dataset', d['title'], d['description'], ['Sentinel-2', 'STAC', 'Earth observation'],
                [{'rel': 'item', 'href': f'{b}/stac/collections/{cid}', 'type': 'application/json', 'title': 'STAC collection'}],
                {'type': 'Polygon', 'coordinates': [[[bb[0], bb[1]], [bb[2], bb[1]], [bb[2], bb[3]], [bb[0], bb[3]], [bb[0], bb[1]]]]} if bb else None,
                {'interval': [min(i['start'] for i in its)[:10], max(i['end'] for i in its)[:10]]} if its else None)
        with pool.connection() as c:
            for sid, kind, title, pub, url, lic, sdate in c.execute('SELECT source_id, kind, title, publisher, url, licence, source_date FROM gaz.source ORDER BY 1').fetchall():
                rec(f'source-{sid}', 'dataset', title, f'Gazetteer source ({kind}){", " + pub if pub else ""}{", " + sdate if sdate else ""}.', ['gazetteer', kind],
                    [{'rel': 'item', 'href': url, 'type': 'text/html', 'title': 'Publisher'}] if url else [], themes=[{'concepts': [{'id': kind}], 'scheme': 'o3-source-kind'}])
            for sid, title, method, rms, bb in c.execute('SELECT sheet_id, title, method, rms_m, ST_AsGeoJSON(footprint, 7) FROM gaz.rim_image ORDER BY 1').fetchall():
                rec(f'rim-{iiif_id(sid)}', 'dataset', f'{title} (scan)', f'Registry Index Map scan, georeferenced by {method.replace("_", " ")}; RMS {rms or 0:.2f} m.', ['RIM', 'IIIF', 'historical map'],
                    [{'rel': 'item', 'href': f'{b}/iiif/3/{iiif_id(sid)}/manifest.json', 'type': 'application/ld+json', 'title': 'IIIF manifest'},
                     {'rel': 'alternate', 'href': f'{b}/iiif/3/{iiif_id(sid)}/georef.json', 'type': 'application/ld+json', 'title': 'Georeference Annotation'}], json.loads(bb) if bb else None)
        for rid, title, desc, href, typ in [('svc-wms', 'WMS / WFS / WCS (MapServer)', 'Classic OGC web services for the 4D cadastre, gazetteer and rasters.', f'{b}/ogc/ms?SERVICE=WMS&REQUEST=GetCapabilities', 'application/xml'),
                                            ('svc-wps', 'WPS 1.0.0 (PyWPS)', 'Classic OGC processing service.', f'{b}/ogc/wps?service=WPS&request=GetCapabilities', 'application/xml'),
                                            ('svc-processes', 'OGC API - Processes', 'The same processes as the WPS, with jobs.', f'{b}/oapi/processes', 'application/json'),
                                            ('svc-stac', 'STAC API', 'Catalogue of the dated Earth observation products.', f'{b}/stac', 'application/json'),
                                            ('svc-reconcile', 'Reconciliation Service API v0.2', 'Match lists of parcel and place references to gazetteer identifiers (OpenRefine).', f'{b}/reconcile', 'application/json'),
                                            ('svc-lpf', 'Linked Places Format export', 'Gazetteer records for the World Historical Gazetteer.', f'{b}/api/gazetteer/lpf', 'application/ld+json'),
                                            ('svc-terms', 'Land terms mapped to LandVoc', 'English and Kiswahili land terms with LandVoc concept URIs (SKOS).', f'{b}/api/terms.jsonld', 'application/ld+json')]:
            rec(rid, 'service', title, desc, ['service'], [{'rel': 'service-desc' if rid.startswith('svc') else 'item', 'href': href, 'type': typ}])
        return recs

    def records_items(request, bbox=None, datetime=None, q=None, type=None, limit=100, offset=0):
        b = _base(request); rs = records(b)
        if q:
            words = [w.lower() for w in q.split(',') if w.strip()]
            rs = [r for r in rs if any(w.strip() in (r['properties']['title'] + ' ' + r['properties']['description'] + ' ' + ' '.join(r['properties']['keywords'])).lower() for w in words)]
        if type: rs = [r for r in rs if r['properties']['type'] == type]
        if bbox:
            x0, y0, x1, y1 = _bbox(bbox)
            def inter(r):
                g = r.get('geometry')
                if not g: return False
                xs = [p[0] for p in g['coordinates'][0]]; ys = [p[1] for p in g['coordinates'][0]]
                return not (max(xs) < x0 or min(xs) > x1 or max(ys) < y0 or min(ys) > y1)
            rs = [r for r in rs if inter(r)]
        if datetime:
            a, _, z = datetime.partition('/') if '/' in datetime else (datetime, '', datetime)
            rs = [r for r in rs if r.get('time') and (a in ('', '..') or r['time']['interval'][1] >= a[:10]) and (z in ('', '..') or r['time']['interval'][0] <= z[:10])]
        page = rs[offset:offset + limit]
        return JSONResponse({'type': 'FeatureCollection', 'features': page, 'numberMatched': len(rs), 'numberReturned': len(page),
                             'links': [{'rel': 'self', 'href': f'{b}/oapi/collections/catalog/items', 'type': 'application/geo+json'}]}, media_type='application/geo+json')

    def records_one(request, rid):
        for r in records(_base(request)):
            if r['id'] == rid: return JSONResponse(r, media_type='application/geo+json')
        raise HTTPException(404, 'no such record')

    def records_coll(b):
        return {'id': 'catalog', 'title': 'Catalogue of datasets and services', 'itemType': 'record', 'type': 'Catalog',
                'description': 'OGC API - Records catalogue of the platform: feature collections, STAC collections, gazetteer sources, RIM scans and services.',
                'links': [{'rel': 'items', 'href': f'{b}/oapi/collections/catalog/items', 'type': 'application/geo+json', 'title': 'Records'},
                          {'rel': 'self', 'href': f'{b}/oapi/collections/catalog', 'type': 'application/json'}]}
    ext.CUSTOM['catalog'] = dict(doc=records_coll, items=records_items, item=records_one)

    # ======================= 5 Reconciliation Service API v0.2 =======================
    REC_TYPES = [('parcel', 'Land parcel'), ('registration_block', 'Registration block'), ('registration_section', 'Registration section'), ('rim_sheet', 'Registry Index Map sheet'),
                 ('populated_place', 'Populated place'), ('ward', 'County assembly ward'), ('constituency', 'Constituency / sub-county'), ('county', 'County'),
                 ('municipality', 'Municipality'), ('address', 'Address')]

    def api_key_user(key):
        if not key: return None
        with Tx(User()) as c:
            r = q1(c, 'SELECT k.user_id, a.username, a.role FROM app.api_key k JOIN app.account a USING (user_id) WHERE k.key_hash=%s AND k.revoked_at IS NULL AND a.active', [hashlib.sha256(key.encode()).hexdigest()])
            if r: c.execute('UPDATE app.api_key SET last_used=now() WHERE key_hash=%s', [hashlib.sha256(key.encode()).hexdigest()])
        return User(user_id=r['user_id'], username=r['username'], role=r['role']) if r else None

    def rec_user(request, key):
        u = api_key_user(key) if key else None
        if u: return u
        auth = request.headers.get('authorization', ''); tok = auth[7:] if auth.lower().startswith('bearer ') else request.cookies.get(hosted.COOKIE, '')
        if tok:
            try: return current_user('Bearer ' + tok)
            except HTTPException: pass
        if hosted.REQUIRE_LOGIN: raise HTTPException(401, 'add ?key=<your API key> to the service URL (create one under My account)')
        return User()

    def reconcile_one(c, q):
        text = str(q.get('query', '')).strip()
        if not text: return {'result': []}
        typ = q.get('type'); typ = typ if isinstance(typ, str) else None
        props = {p.get('pid'): p.get('v') for p in q.get('properties', []) if isinstance(p, dict)}
        town = props.get('town') if props.get('town') in TCODE else None
        at = _iso(props.get('at') or props.get('date')) if (props.get('at') or props.get('date')) else None
        limit = max(1, min(int(q.get('limit', 5) or 5), 25))
        c.row_factory = tuple_row
        res = geocoder.search(c, text, at=at, town=town, limit=limit, classes=[typ] if typ else None)
        out = []
        for k, r in enumerate(res):
            s = float(r.get('score') or 0)
            nxt = float(res[k + 1].get('score') or 0) if k + 1 < len(res) else 0
            match = k == 0 and s >= 0.95 and (s - nxt) >= 0.1 and not r.get('ambiguous')
            out.append({'id': r['feature_id'], 'name': r['name'], 'score': round(100 * s, 1), 'match': match,
                        'type': [{'id': r['cls'], 'name': dict(REC_TYPES).get(r['cls'], r['cls'])}],
                        'description': ' · '.join(x for x in (r.get('town'), r.get('status')) if x)})
        return {'result': out}

    def manifest(b, key):
        k = f'?key={key}' if key else ''
        return {'versions': ['0.2'], 'name': '4D cadastral test platform gazetteer (Nyeri, Kisii, Kitale)',
                'identifierSpace': f'{b}/api/gazetteer/feature/', 'schemaSpace': f'{b}/api/gazetteer/classes#',
                'defaultTypes': [{'id': t, 'name': n} for t, n in REC_TYPES],
                'view': {'url': f'{b}/app/?feature={{{{id}}}}'},
                'preview': {'url': f'{b}/reconcile/preview?id={{{{id}}}}' + (f'&key={key}' if key else ''), 'width': 360, 'height': 160},
                'suggest': {'entity': {'service_url': b, 'service_path': '/reconcile/suggest' + k}},
                'documentation': f'{b}/docs#/default/reconcile_reconcile_get'}

    @app.get('/reconcile')
    def reconcile(request: Request, queries: str | None = None, key: str | None = None, callback: str | None = None):
        u = rec_user(request, key); b = _base(request)
        if not queries: return JSONResponse(manifest(b, key), headers={'Access-Control-Allow-Origin': '*'})
        try: Q = json.loads(queries); assert isinstance(Q, dict) and len(Q) <= 200
        except Exception: raise HTTPException(400, 'queries must be a JSON object of at most 200 queries')
        with pool.connection() as c:
            out = {k: reconcile_one(c, v if isinstance(v, dict) else {'query': v}) for k, v in Q.items()}
            with Tx(u) as cc: audit(cc, u, 'reconcile.batch', 'gazetteer', None, dict(n=len(Q)))
        return JSONResponse(out, headers={'Access-Control-Allow-Origin': '*'})

    @app.post('/reconcile')
    async def reconcile_post(request: Request, key: str | None = None):
        form = await request.form()
        return reconcile(request, form.get('queries'), key or form.get('key'))

    @app.get('/reconcile/suggest')
    def reconcile_suggest(request: Request, prefix: str = '', key: str | None = None):
        rec_user(request, key)
        with pool.connection() as c:
            c.row_factory = tuple_row
            res = geocoder.search(c, prefix, limit=10) if prefix.strip() else []
        return {'result': [{'id': r['feature_id'], 'name': r['name'], 'description': r['cls']} for r in res]}

    @app.get('/reconcile/preview', response_class=HTMLResponse)
    def reconcile_preview(request: Request, id: str, key: str | None = None):
        rec_user(request, key)
        with pool.connection() as c:
            f = q1(c, 'SELECT feature_id, class, preferred_name, town, status, lower(valid_time) vf, upper(valid_time) vt FROM gaz.feature WHERE feature_id=%s', [id])
        if not f: raise HTTPException(404, 'not found')
        return f"""<html><body style="font:13px sans-serif;margin:6px"><b>{H.escape(f['preferred_name'])}</b><br>{H.escape(f['class'].replace('_', ' '))}{' · ' + H.escape(f['town']) if f['town'] else ''}
                   <br>status: {H.escape(f['status'] or '')}; valid {H.escape(str(f['vf'] or '…'))} – {H.escape(str(f['vt'] or 'now'))}<br><small>{H.escape(f['feature_id'])}</small></body></html>"""

    class KeyIn(BaseModel):
        label: str = Field(default='OpenRefine', max_length=60)

    @app.post('/api/me/apikey', status_code=201)
    def new_key(b: KeyIn, u=Depends(need('citizen'))):
        k = 'o3k_' + secrets.token_urlsafe(24)
        with Tx(u) as c:
            if q1(c, 'SELECT count(*) n FROM app.api_key WHERE user_id=%s AND revoked_at IS NULL', [u.user_id])['n'] >= 5: raise HTTPException(409, 'at most five active keys; revoke one first')
            c.execute('INSERT INTO app.api_key(key_hash, user_id, label) VALUES (%s,%s,%s)', [hashlib.sha256(k.encode()).hexdigest(), u.user_id, b.label])
            audit(c, u, 'apikey.create', 'account', str(u.user_id), dict(label=b.label))
        return dict(key=k, note='Shown once. Use it as ?key=... in the reconciliation service URL. Revoke it under My account.')

    @app.delete('/api/me/apikey')
    def revoke_keys(u=Depends(need('citizen'))):
        with Tx(u) as c:
            n = c.execute('UPDATE app.api_key SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL', [u.user_id]).rowcount
            audit(c, u, 'apikey.revoke', 'account', str(u.user_id), dict(n=n))
        return dict(revoked=n)

    # ======================= 6 Verifiable research extracts =======================
    def signing_key():
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        if 'sk' not in _stac:
            with Tx(User()) as c:
                seed = bytes.fromhex(q1(c, "SELECT value FROM app.keyring WHERE name='vc_ed25519_seed'")['value'])
            sk = Ed25519PrivateKey.from_private_bytes(seed)
            pk = sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
            mb = 'z' + b58(b'\xed\x01' + pk)
            _stac['sk'] = (sk, pk, f'did:key:{mb}', f'did:key:{mb}#{mb}')
        return _stac['sk']

    def did_key_public(vm):
        m = re.match(r'^did:key:(z[1-9A-HJ-NP-Za-km-z]+)#\1$', vm or '')
        if not m: raise ValueError('verificationMethod must be a did:key fragment')
        raw = b58d(m.group(1)[1:])
        if raw[:2] != b'\xed\x01' or len(raw) != 34: raise ValueError('not an Ed25519 did:key')
        return raw[2:]

    def parcel_state(c, fid):
        town, block, no = parcel_parts(fid)
        vers = tuples(c, """SELECT version_id, kind, lower(valid_time)::text, upper(valid_time)::text, lower(recorded_time)::text, upper(recorded_time)::text, md5(ST_AsBinary(g))
                             FROM cadastre.la_spatialunit_version WHERE town=%s AND block=%s AND parcel_no=%s AND kind <> 'proposed' ORDER BY version_id""", [town, block, no])
        flags = tuples(c, 'SELECT flag_id, status FROM cadastre.eo_flag WHERE feature_id=%s ORDER BY 1', [fid])
        return hashlib.sha256(json.dumps([[list(v) for v in vers], [list(f) for f in flags]], default=str).encode()).hexdigest()

    def build_subject(c, fid, b):
        f = q1(c, 'SELECT feature_id, preferred_name, town, status, lower(valid_time) vf, upper(valid_time) vt FROM gaz.feature WHERE feature_id=%s', [fid])
        if not f or not PARCEL_RE.match(fid): raise HTTPException(404, 'parcel not found')
        town, block, no = parcel_parts(fid)
        upi = q1(c, 'SELECT upi FROM ladm.ke_parcel_upi WHERE feature_id=%s', [fid])
        v = q1(c, """SELECT count(*) n, round(max(ST_Area(g::geography)) FILTER (WHERE upper_inf(valid_time)))::int area FROM cadastre.la_spatialunit_version
                     WHERE town=%s AND block=%s AND parcel_no=%s AND kind <> 'proposed' AND recorded_time @> now()""", [town, block, no])
        ev = qa(c, """SELECT e.type, e.valid_date::text d, s.sheet FROM cadastre.lineage_event e LEFT JOIN cadastre.la_administrativesource s USING (source_id)
                      WHERE e.town=%s AND e.block=%s AND (%s = ANY(e.parents) OR %s = ANY(e.children)) ORDER BY e.valid_date""", [town, block, no, no])
        fl = qa(c, 'SELECT flag_id, status, route FROM cadastre.eo_flag WHERE feature_id=%s', [fid])
        rs = qa(c, 'SELECT unit_id, label, restriction_type, plan_status FROM ladm.parcel_restrictions(%s, current_date)', [fid])
        sub = {'id': f'{b}/api/gazetteer/feature/{fid}', 'type': 'ResearchParcelRecord', 'parcel': f['preferred_name'], 'featureId': fid, 'town': town,
               'recordStatus': f['status'], 'validFrom': str(f['vf']) if f['vf'] else 'not recorded', 'validTo': str(f['vt']) if f['vt'] else 'open',
               'versions': v['n'], 'registeredEvents': [{'type': e['type'], 'date': e['d'] or 'undated', 'sheet': e['sheet'] or ''} for e in ev][-10:],
               'eoFlags': [{'flag': str(x['flag_id']), 'status': x['status'], 'route': x['route']} for x in fl],
               'restrictions': [{'unit': r['unit_id'], 'label': r['label'], 'type': r['restriction_type'], 'planStatus': r['plan_status']} for r in rs],
               'notice': NOTICE}
        if v['area'] is not None: sub['areaM2'] = v['area']
        if upi: sub['upi'] = upi['upi']
        return sub, (upi or {}).get('upi')

    def sign(doc):
        sk, pk, did, vm = signing_key()
        proof = {'type': 'DataIntegrityProof', 'cryptosuite': 'eddsa-jcs-2022', 'created': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                 'verificationMethod': vm, 'proofPurpose': 'assertionMethod'}
        cfg = dict(proof, **{'@context': doc['@context']})
        data = hashlib.sha256(jcs(cfg)).digest() + hashlib.sha256(jcs(doc)).digest()
        proof['proofValue'] = 'z' + b58(sk.sign(data))
        return dict(doc, proof=proof)

    def verify_signature(cred):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.exceptions import InvalidSignature
        try:
            proof = dict(cred['proof']); doc = {k: v for k, v in cred.items() if k != 'proof'}
            pv = proof.pop('proofValue')
            if proof.get('cryptosuite') != 'eddsa-jcs-2022' or not pv.startswith('z'): return False, 'unsupported proof'
            pk = did_key_public(proof['verificationMethod'])
            data = hashlib.sha256(jcs(dict(proof, **{'@context': doc['@context']}))).digest() + hashlib.sha256(jcs(doc)).digest()
            Ed25519PublicKey.from_public_bytes(pk).verify(b58d(pv[1:]), data)
            if proof['verificationMethod'] != signing_key()[3]: return False, 'signed by a key that is not this platform\'s'
            return True, 'signature valid'
        except InvalidSignature: return False, 'signature does not match the content (the extract was altered)'
        except (KeyError, ValueError, TypeError) as e: return False, f'not a valid credential: {e}'

    class ExtractIn(BaseModel):
        feature_id: str

    @app.post('/api/extracts', status_code=201)
    def extract_issue(b_: ExtractIn, request: Request, u=Depends(need('citizen'))):
        b = _base(request)
        with Tx(u) as c:
            sub, upi = build_subject(c, b_.feature_id, b)
            for _ in range(5):
                code = new_code()
                if not c.execute('SELECT 1 FROM app.extract WHERE code=%s', [code]).fetchone(): break
            sk, pk, did, vm = signing_key()
            doc = {'@context': ['https://www.w3.org/ns/credentials/v2', {'@vocab': f'{b}/ns/o3#'}], 'id': f'urn:o3:extract:{code}',
                   'type': ['VerifiableCredential', 'ResearchParcelExtract'], 'name': 'Research parcel extract (not an official search)',
                   'issuer': {'id': did, 'name': '4D Cadastral Test Platform (research prototype)'},
                   'validFrom': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'credentialSubject': sub,
                   'evidence': [{'type': ['Evidence'], 'verifyAt': f'{b}/verify/{code}', 'code': code}]}
            cred = sign(doc); h = hashlib.sha256(jcs(cred)).hexdigest()
            c.execute('INSERT INTO app.extract(code, feature_id, upi, issued_by, credential, credential_hash, state_hash) VALUES (%s,%s,%s,%s,%s,%s,%s)',
                      [code, b_.feature_id, upi, u.user_id, json.dumps(cred), h, parcel_state(c, b_.feature_id)])
            audit(c, u, 'extract.issue', 'extract', code, dict(feature_id=b_.feature_id, credential_sha256=h))
            notify(c, b_.feature_id, 'extract.issued', f'A research extract was issued on {b_.feature_id}', code, u.user_id)
        return dict(code=code, verify=f'{b}/verify/{code}', print=f'{b}/api/extracts/{code}/print', credential=cred)

    def own_or_staff(c, code, u):
        r = q1(c, 'SELECT * FROM app.extract WHERE code=%s', [code])
        if not r: raise HTTPException(404, 'extract not found')
        if r['issued_by'] != u.user_id and RANK[u.role] < RANK['registrar']: raise HTTPException(403, 'only the person who requested it, or a registrar, can open the full extract')
        return r

    @app.get('/api/extracts')
    def extract_list(u=Depends(need('citizen'))):
        with Tx(u) as c:
            return qa(c, """SELECT e.code, e.feature_id, e.upi, e.issued_at, e.revoked_at, a.username FROM app.extract e LEFT JOIN app.account a ON a.user_id = e.issued_by
                            WHERE e.issued_by = %s OR %s ORDER BY e.issued_at DESC LIMIT 200""", [u.user_id, RANK[u.role] >= RANK['registrar']])

    @app.get('/api/extracts/{code}')
    def extract_get(code: str, u=Depends(need('citizen'))):
        with Tx(u) as c: return own_or_staff(c, norm_code(code) or code, u)['credential']

    def check(c, code, cred=None):
        """The status of an extract: signature, revocation, audit-chain anchor and whether the parcel record has changed since."""
        r = q1(c, 'SELECT * FROM app.extract WHERE code=%s', [code]) if code else None
        if cred is None:
            if not r: return dict(valid=False, reason='no extract with this code')
            cred = r['credential']
        ok, why = verify_signature(cred)
        if r is None and ok:
            m = re.search(r'urn:o3:extract:([0-9A-Z]{5}-[0-9A-Z]{5})', json.dumps(cred.get('id', ''))); code = m.group(1) if m else None
            r = q1(c, 'SELECT * FROM app.extract WHERE code=%s', [code]) if code else None
        h = hashlib.sha256(jcs(cred)).hexdigest() if ok else None
        anchored = bool(r) and bool(q1(c, "SELECT 1 x FROM app.audit_log WHERE action='extract.issue' AND object_id=%s AND details->>'credential_sha256'=%s", [r['code'], r['credential_hash']]))
        out = dict(valid=ok and bool(r) and r['credential_hash'] == h and anchored and not r['revoked_at'], signature=why, code=r['code'] if r else code,
                   issued=r['issued_at'].strftime('%Y-%m-%d') if r else None, parcel=cred.get('credentialSubject', {}).get('parcel'), upi=cred.get('credentialSubject', {}).get('upi'),
                   registered=bool(r), matches_register=bool(r) and r['credential_hash'] == h, audit_anchor=anchored, revoked=bool(r and r['revoked_at']), notice=NOTICE)
        if r: out['unchanged_since_issue'] = parcel_state(c, r['feature_id']) == r['state_hash']
        if r and r['revoked_at']: out['revoked_reason'] = r['revoked_reason']
        return out

    @app.get('/verify/{code}')
    def verify_page(code: str, request: Request, format: str | None = None):
        k = norm_code(code)
        with Tx(User(username='verify')) as c:
            res = check(c, k) if k else dict(valid=False, reason='not a valid code')
            audit(c, User(username='verify'), 'extract.verify', 'extract', k, dict(valid=res['valid'], channel='web'))
        if format == 'json' or 'application/json' in request.headers.get('accept', ''): return res
        col = '#1a7f37' if res['valid'] else '#b42318'
        state = 'VALID research extract' if res['valid'] else 'NOT VALID'
        detail = ''
        if res.get('parcel'):
            detail = f"""<p><b>{H.escape(res['parcel'])}</b>{' · UPI ' + H.escape(res['upi']) if res.get('upi') else ''}<br>Issued {H.escape(res['issued'] or '')}</p>
            <p>{'The parcel record has not changed since the extract was issued.' if res.get('unchanged_since_issue') else 'The parcel record HAS CHANGED since the extract was issued; ask for a new one.'}</p>"""
        reason = H.escape(res.get('reason') or ('revoked: ' + (res.get('revoked_reason') or '') if res.get('revoked') else res.get('signature', '')))
        return HTMLResponse(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Verify extract {H.escape(code)}</title>
            <style>body{{font:16px system-ui,sans-serif;max-width:34rem;margin:2rem auto;padding:0 1rem;color:#1b1b1b}} .s{{color:{col};font-size:1.4rem;font-weight:700}} small{{color:#555}}</style></head>
            <body><h1>Extract {H.escape(k or code)}</h1><p class="s">{state}</p>{detail}<p><small>{reason}</small></p><p><small>{H.escape(NOTICE)}</small></p></body></html>""")

    @app.post('/api/extracts/verify')
    async def verify_credential(request: Request):
        try: cred = await request.json(); assert isinstance(cred, dict)
        except Exception: raise HTTPException(422, 'send the credential JSON')
        with Tx(User(username='verify')) as c:
            res = check(c, None, cred)
            audit(c, User(username='verify'), 'extract.verify', 'extract', res.get('code'), dict(valid=res['valid'], channel='json'))
        return res

    class RevokeIn(BaseModel):
        reason: str = Field(min_length=3, max_length=300)

    @app.post('/api/extracts/{code}/revoke')
    def extract_revoke(code: str, b: RevokeIn, u=Depends(need('registrar'))):
        with Tx(u) as c:
            n = c.execute('UPDATE app.extract SET revoked_at=now(), revoked_reason=%s WHERE code=%s AND revoked_at IS NULL', [b.reason, code]).rowcount
            if not n: raise HTTPException(404, 'extract not found or already revoked')
            audit(c, u, 'extract.revoke', 'extract', code, dict(reason=b.reason))
        return dict(code=code, revoked=True)

    @app.get('/api/extracts/{code}/print', response_class=HTMLResponse)
    def extract_print(code: str, request: Request, u=Depends(need('citizen'))):
        import qrcode, qrcode.image.svg
        b = _base(request)
        with Tx(u) as c: r = own_or_staff(c, code, u)
        s = r['credential']['credentialSubject']; url = f'{b}/verify/{code}'
        svg = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2).to_string(encoding='unicode')
        rows = ''.join(f"<tr><th>{H.escape(k)}</th><td>{H.escape(str(v))}</td></tr>" for k, v in [('Parcel', s['parcel']), ('UPI', s.get('upi', '–')), ('Town', s['town']), ('Record status', s['recordStatus']),
                       ('Valid from', s['validFrom']), ('Valid to', s['validTo']), ('Versions', s['versions']), ('Area (m²)', s.get('areaM2', '–')),
                       ('Registered events', '; '.join(f"{e['date']} {e['type']}" for e in s['registeredEvents']) or 'none'),
                       ('EO flags', '; '.join(f"#{x['flag']} {x['status']}" for x in s['eoFlags']) or 'none'),
                       ('Plan restrictions', '; '.join(f"{x['label']} ({x['type']})" for x in s['restrictions']) or 'none loaded')])
        return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Research extract {H.escape(code)}</title>
          <style>body{{font:14px system-ui,sans-serif;max-width:46rem;margin:1.5rem auto;color:#1b1b1b}} .band{{border:3px dashed #8a6d00;padding:.6rem 1rem;background:#fff8e1}}
          th{{text-align:left;padding:.25rem .8rem .25rem 0;vertical-align:top}} .qr{{float:right;width:150px}} @media print{{button{{display:none}}}}</style></head><body>
          <div class="qr">{svg}<br><small>Scan or dial the USSD menu, option 6, and enter {H.escape(code)}</small></div>
          <h1>RESEARCH EXTRACT {H.escape(code)}</h1><p class="band"><b>NOT AN OFFICIAL SEARCH OR TITLE.</b> {H.escape(NOTICE)}</p>
          <table>{rows}</table><p><small>Issued {r['issued_at']:%Y-%m-%d %H:%M} UTC. Signed as a W3C Verifiable Credential (eddsa-jcs-2022) by {H.escape(r['credential']['issuer']['id'][:40])}…
          Verify at {H.escape(url)}</small></p><button onclick="print()">Print</button></body></html>"""

    def verify_text(c, code, L='en'):
        k = norm_code(code)
        res = check(c, k) if k else dict(valid=False, reason='not a valid code')
        audit(c, User(username='ussd'), 'extract.verify', 'extract', k, dict(valid=res['valid'], channel='ussd/sms'))
        if not res['valid']:
            why = 'revoked' if res.get('revoked') else ('unknown code' if not res.get('registered') else 'altered')
            return f"Extract {k or code}: NOT VALID ({why})." if L == 'en' else f"Nakala {k or code}: SI HALALI ({ {'revoked': 'imefutwa', 'unknown code': 'msimbo haujulikani', 'altered': 'imebadilishwa'}[why] })."
        ch = '' if res.get('unchanged_since_issue') else (' Parcel record changed since.' if L == 'en' else ' Rekodi ya kipande imebadilika tangu hapo.')
        if L == 'en': return f"Extract {k}: VALID research extract for {res['parcel']}, issued {res['issued']}. Not an official search.{ch}"
        return f"Nakala {k}: HALALI (utafiti) ya {res['parcel']}, ilitolewa {res['issued']}. Si upekuzi rasmi.{ch}"
    VERIFY = verify_text
    import national; national.VERIFY = verify_text

    @app.get('/ns/o3')
    def vocab():
        return {'@context': {'o3': '/ns/o3#'}, 'description': 'Terms used in the research extracts of the 4D cadastral test platform; each is a plain property of the parcel record.'}

    # ======================= 7 LandVoc term mapping =======================
    @app.get('/api/terms')
    def terms():
        with pool.connection() as c:
            return qa(c, 'SELECT term_key, en, sw_platform, landvoc_uri, landvoc_en, landvoc_sw, match, review_status, note FROM app.term ORDER BY term_key')

    @app.get('/api/terms/report')
    def terms_report(u=Depends(need('registrar'))):
        with Tx(u) as c:
            t = qa(c, 'SELECT * FROM app.term ORDER BY term_key')
        n = len(t); by = {}
        for r in t: by[r['match']] = by.get(r['match'], 0) + 1
        sw_same = [r['term_key'] for r in t if r['landvoc_sw'] and r['sw_platform'] and r['landvoc_sw'].strip().lower() == r['sw_platform'].strip().lower()]
        return dict(terms=n, matched=n - by.get('none', 0), match_rate=round((n - by.get('none', 0)) / n, 3) if n else 0, by_match=by,
                    with_landvoc_kiswahili=sum(1 for r in t if r['landvoc_sw']), kiswahili_agrees_with_platform=sw_same,
                    unmatched=[dict(term=r['en'], note=r['note']) for r in t if r['match'] == 'none'],
                    for_translator_review=[dict(term=r['en'], platform=r['sw_platform'], landvoc=r['landvoc_sw'], note=r['note']) for r in t
                                           if r['match'] != 'none' and r['review_status'] != 'approved' and (not r['landvoc_sw'] or r['term_key'] not in sw_same)])

    class TermReview(BaseModel):
        review_status: str = Field(pattern='^(approved|needs_review)$'); sw_platform: str | None = Field(default=None, max_length=120); note: str | None = Field(default=None, max_length=300)

    @app.post('/api/terms/{key}/review')
    def term_review(key: str, b: TermReview, u=Depends(need('registrar'))):
        with Tx(u) as c:
            n = c.execute('UPDATE app.term SET review_status=%s, sw_platform=coalesce(%s, sw_platform), note=coalesce(%s, note), reviewed_by=%s, reviewed_at=now() WHERE term_key=%s',
                          [b.review_status, b.sw_platform, b.note, u.user_id, key]).rowcount
            if not n: raise HTTPException(404, 'no such term')
            audit(c, u, 'term.review', 'term', key, b.model_dump())
        return dict(term=key, review_status=b.review_status)

    @app.get('/api/terms.jsonld')
    def terms_skos(request: Request):
        b = _base(request)
        with pool.connection() as c: t = qa(c, 'SELECT * FROM app.term ORDER BY term_key')
        rel = {'exact': 'skos:exactMatch', 'close': 'skos:closeMatch', 'broader': 'skos:broadMatch'}
        g = []
        for r in t:
            d = {'@id': f'{b}/api/terms#{r["term_key"]}', '@type': 'skos:Concept', 'skos:prefLabel': [{'@value': r['en'], '@language': 'en'}] + ([{'@value': r['sw_platform'], '@language': 'sw'}] if r['sw_platform'] else []),
                 'skos:inScheme': {'@id': f'{b}/api/terms'}}
            if r['landvoc_uri'] and r['match'] in rel: d[rel[r['match']]] = {'@id': r['landvoc_uri']}
            if r['note']: d['skos:editorialNote'] = r['note']
            g.append(d)
        return JSONResponse({'@context': {'skos': 'http://www.w3.org/2004/02/skos/core#'}, '@graph': [{'@id': f'{b}/api/terms', '@type': 'skos:ConceptScheme', 'skos:prefLabel': 'Land terms of the 4D cadastral test platform'}] + g},
                            media_type='application/ld+json')

    # ======================= 8 Spatial plan information (ISO 19152-5) =======================
    class PlanIn(BaseModel):
        plan_id: str = Field(pattern=r'^[A-Za-z0-9_.-]{3,60}$'); title: str = Field(min_length=3, max_length=200)
        plan_level: str = Field(pattern='^(national|county|local|reserve_declaration)$'); plan_type: str = Field(min_length=3, max_length=120)
        authority: str = Field(min_length=2, max_length=160); approval_ref: str | None = Field(default=None, max_length=160); approved_on: str | None = None
        valid_from: str | None = None; valid_to: str | None = None; source_doc: str = Field(min_length=3, max_length=300)
        status: str = Field(default='approved', pattern='^(draft|approved|test)$'); units: dict

    @app.post('/api/plans', status_code=201)
    def plan_create(b: PlanIn, u=Depends(need('registrar'))):
        feats = (b.units or {}).get('features') or []
        if not feats: raise HTTPException(422, 'units must be a GeoJSON FeatureCollection of plan units')
        with Tx(u) as c:
            if c.execute('SELECT 1 FROM ladm.sp_spatialplan WHERE plan_id=%s', [b.plan_id]).fetchone(): raise HTTPException(409, 'plan already exists')
            c.execute("""INSERT INTO ladm.sp_spatialplan(plan_id, title, plan_level, plan_type, authority, approval_ref, approved_on, status, valid_time, source_doc, created_by)
                         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,daterange(%s::date, %s::date),%s,%s)""",
                      [b.plan_id, b.title, b.plan_level, b.plan_type, b.authority, b.approval_ref, _iso(b.approved_on), b.status, _iso(b.valid_from), _iso(b.valid_to), b.source_doc, u.user_id])
            blocks = {}
            for k, f in enumerate(feats):
                p = f.get('properties') or {}
                rt = p.get('restriction_type', 'land_use_zone')
                if rt not in ('land_use_zone', 'riparian_reserve', 'road_reserve', 'wayleave', 'building_line', 'heritage', 'other'): raise HTTPException(422, f'unit {k}: unknown restriction_type')
                if not p.get('function') or not p.get('restriction_text'): raise HTTPException(422, f'unit {k}: function and restriction_text are required')
                blk = p.get('block')
                if blk and blk not in blocks:
                    bid = f'{b.plan_id}/B{len(blocks) + 1}'; blocks[blk] = bid
                    c.execute('INSERT INTO ladm.sp_planblock(block_id, plan_id, label) VALUES (%s,%s,%s)', [bid, b.plan_id, blk])
                ok = q1(c, "SELECT GeometryType(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326))) t", [json.dumps(f.get('geometry'))])
                if not ok or ok['t'] not in ('POLYGON', 'MULTIPOLYGON', 'GEOMETRYCOLLECTION'): raise HTTPException(422, f'unit {k}: geometry must be a polygon')
                c.execute("""INSERT INTO ladm.sp_planunit(unit_id, plan_id, block_id, label, function, restriction_type, restriction_text, min_plot_m2, max_coverage, max_floors, valid_time, g)
                             VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,daterange(%s::date, %s::date),ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)),3)))""",
                          [f'{b.plan_id}/U{k + 1}', b.plan_id, blocks.get(blk), p.get('label') or f'Unit {k + 1}', p['function'], rt, p['restriction_text'], p.get('min_plot_m2'),
                           p.get('max_coverage'), p.get('max_floors'), _iso(b.valid_from), _iso(b.valid_to), json.dumps(f.get('geometry'))])
            audit(c, u, 'plan.create', 'spatial_plan', b.plan_id, dict(units=len(feats), status=b.status, source_doc=b.source_doc))
        return dict(plan_id=b.plan_id, units=len(feats), blocks=len(blocks))

    @app.get('/api/plans')
    def plan_list(u=Depends(current_user)):
        with pool.connection() as c:
            return qa(c, """SELECT s.plan_id, s.title, s.plan_level, s.plan_type, s.authority, s.approval_ref, s.approved_on, s.status, lower(s.valid_time) valid_from, upper(s.valid_time) valid_to,
                                   s.source_doc, (SELECT count(*) FROM ladm.sp_planunit WHERE plan_id = s.plan_id) units FROM ladm.sp_spatialplan s WHERE upper_inf(s.recorded_time) ORDER BY s.plan_id""")

    @app.get('/api/plans/{pid:path}/units')
    def plan_units(pid: str):
        with pool.connection() as c:
            r = c.execute("""SELECT json_build_object('type','FeatureCollection','features', coalesce(json_agg(json_build_object('type','Feature','id', unit_id,
                               'properties', json_build_object('label', label, 'function', function, 'restriction_type', restriction_type, 'restriction_text', restriction_text,
                               'min_plot_m2', min_plot_m2, 'max_coverage', max_coverage, 'max_floors', max_floors, 'plan_status', plan_status),
                               'geometry', ST_AsGeoJSON(geometry, 7)::json)), '[]'::json)) FROM ladm.sp_planunit_v WHERE plan_id=%s""", [pid]).fetchone()[0]
        return JSONResponse(r, media_type='application/geo+json')

    @app.delete('/api/plans/{pid:path}')
    def plan_delete(pid: str, u=Depends(need('registrar'))):
        """Test plans can be deleted; approved plans are superseded instead, so their history stays."""
        with Tx(u) as c:
            p = q1(c, 'SELECT status FROM ladm.sp_spatialplan WHERE plan_id=%s', [pid])
            if not p: raise HTTPException(404, 'plan not found')
            if p['status'] == 'test': c.execute('DELETE FROM ladm.sp_spatialplan WHERE plan_id=%s', [pid]); act = 'deleted'
            else:
                c.execute("UPDATE ladm.sp_spatialplan SET status='superseded', recorded_time=tstzrange(lower(recorded_time), now()) WHERE plan_id=%s", [pid])
                c.execute("UPDATE ladm.sp_planunit SET recorded_time=tstzrange(lower(recorded_time), now()) WHERE plan_id=%s AND upper_inf(recorded_time)", [pid]); act = 'superseded'
            audit(c, u, 'plan.' + act, 'spatial_plan', pid)
        return dict(plan_id=pid, result=act)

    @app.get('/api/parcels/{fid}/restrictions')
    def parcel_restrictions(fid: str, on: str | None = None):
        d = _iso(on) or dt.date.today().isoformat()
        with pool.connection() as c:
            rows = qa(c, 'SELECT * FROM ladm.parcel_restrictions(%s, %s::date)', [fid, d])
            n = q1(c, "SELECT count(*) n FROM ladm.sp_spatialplan WHERE status='approved' AND upper_inf(recorded_time)")['n']
        return dict(feature_id=fid, on=d, restrictions=_json(rows), approved_plans_loaded=n,
                    note=None if n else 'No approved spatial plan has been loaded yet, so no restriction can be shown. This does not mean the parcel has none.')

    # ======================= 9 Social tenure relationships (STDM) =======================
    def evidence_level(ev):
        kinds = {e.get('type') for e in ev}
        if kinds & {'letter_from_chief', 'receipt', 'agreement', 'survey', 'court_order'}: return 'documented'
        if 'witness' in kinds: return 'witnessed'
        return 'claimed'

    def party_ref_for(u):
        with Tx(User()) as c: key = bytes.fromhex(q1(c, "SELECT value FROM app.keyring WHERE name='id_hash'")['value'])
        return 'PTY-' + hmac.new(key, f'user:{u.user_id}'.encode(), hashlib.sha256).hexdigest()[:12].upper()

    class ClaimIn(BaseModel):
        tenure_type: str = Field(pattern='^(occupancy|customary|tenancy|informal_ownership|use_right|seasonal_use|family_claim|other)$')
        party_type: str = Field(default='individual', pattern='^(individual|household|group|community)$')
        party_ref: str | None = Field(default=None, pattern=r'^[A-Za-z0-9_.-]{3,40}$')
        geometry: dict; valid_from: str | None = None; recurrence: str | None = Field(default=None, max_length=80)
        evidence: list[dict] = Field(default_factory=list); source: str = Field(default='self', pattern='^(self|enumeration|sketch|survey)$')
        sketch_id: int | None = None; note: str | None = Field(default=None, max_length=1000); test: bool = False

    EV_TYPES = {'witness', 'letter_from_chief', 'receipt', 'agreement', 'photo', 'survey', 'court_order', 'other'}

    @app.post('/api/claims', status_code=201)
    def claim_create(b: ClaimIn, u=Depends(need('citizen'))):
        if b.source in ('enumeration', 'survey') and RANK[u.role] < RANK['surveyor']: raise HTTPException(403, 'enumeration and survey records are made by surveyors')
        if b.tenure_type == 'seasonal_use' and not b.recurrence: raise HTTPException(422, 'say when the seasonal use recurs, e.g. "Jan-Mar yearly"')
        for e in b.evidence:
            if e.get('type') not in EV_TYPES: raise HTTPException(422, f'evidence type must be one of {sorted(EV_TYPES)}')
        pref = b.party_ref if (b.party_ref and RANK[u.role] >= RANK['surveyor']) else party_ref_for(u)
        ev = [dict(type=e['type'], ref=str(e.get('ref', ''))[:120], added_by=u.username, at=dt.date.today().isoformat()) for e in b.evidence]
        with Tx(u) as c:
            g = q1(c, """SELECT GeometryType(x) t, ST_IsValid(x) v, (SELECT town FROM gaz.feature m WHERE m.class='municipality' AND ST_Intersects(m.geom, x) LIMIT 1) town
                         FROM (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s),4326) x) q""", [json.dumps(b.geometry)])
            if not g or g['t'] not in ('POLYGON', 'MULTIPOLYGON', 'POINT') or not g['v']: raise HTTPException(422, 'geometry must be a valid polygon or point')
            if b.sketch_id and not c.execute('SELECT 1 FROM app.sketch WHERE sketch_id=%s AND user_id=%s', [b.sketch_id, u.user_id]).fetchone(): raise HTTPException(422, 'unknown sketch')
            par = q1(c, """SELECT 'P-' || CASE v.town WHEN 'Nyeri' THEN 'NY' WHEN 'Kisii' THEN 'KS' ELSE 'KT' END || '-' || v.block || '-' || v.parcel_no fid
                           FROM cadastre.la_spatialunit_version v, (SELECT ST_SetSRID(ST_GeomFromGeoJSON(%s),4326) x) q
                           WHERE v.kind <> 'proposed' AND upper_inf(v.valid_time) AND upper_inf(v.recorded_time) AND ST_Intersects(v.g, q.x)
                           ORDER BY CASE WHEN GeometryType(q.x) = 'POINT' THEN 0 ELSE ST_Area(ST_Intersection(v.g, q.x)) END DESC LIMIT 1""", [json.dumps(b.geometry)])
            n = c.execute("SELECT nextval('ladm.st_claim_ref_seq')").fetchone()['nextval']
            ref = f"STR-{TCODE.get(g['town'], 'XX')}-{n:06d}"
            cid = q1(c, """INSERT INTO ladm.st_claim(ref, town, tenure_type, party_ref, party_type, evidence_level, evidence, recurrence, g, parcel_feature_id, valid_time, status, source, sketch_id, note, submitted_by)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s,daterange(%s::date, NULL),%s,%s,%s,%s,%s) RETURNING claim_id""",
                       [ref, g['town'], b.tenure_type, pref, b.party_type, evidence_level(ev), json.dumps(ev), b.recurrence, json.dumps(b.geometry), par['fid'] if par else None,
                        _iso(b.valid_from), 'test' if b.test else 'open', b.source, b.sketch_id, b.note, u.user_id])['claim_id']
            c.execute('INSERT INTO ladm.st_claim_event(claim_id, actor, action, to_value, note) VALUES (%s,%s,%s,%s,%s)', [cid, u.user_id, 'create', evidence_level(ev), b.note])
            audit(c, u, 'claim.create', 'st_claim', ref, dict(tenure_type=b.tenure_type, source=b.source, evidence_level=evidence_level(ev), parcel=par['fid'] if par else None))
        return dict(claim_id=cid, ref=ref, evidence_level=evidence_level(ev), overlaps_parcel=par['fid'] if par else None,
                    note='Recorded as a social tenure relationship. It does not change any registered parcel or right.')

    def claim_doc(c, r, u):
        mine = r['submitted_by'] == u.user_id
        d = {k: r[k] for k in ('claim_id', 'ref', 'town', 'tenure_type', 'party_type', 'evidence_level', 'recurrence', 'parcel_feature_id', 'status', 'source', 'created')}
        d['valid_from'] = r['vf']; d['geometry'] = r['gj']
        if mine or RANK[u.role] >= RANK['surveyor']: d.update(party_ref=r['party_ref'], evidence=r['evidence'], note=r['note'])
        return d

    CLAIM_SEL = 'SELECT *, lower(valid_time) vf, ST_AsGeoJSON(g, 7)::json gj FROM ladm.st_claim'
    @app.get('/api/claims')
    def claim_list(town: str | None = None, status: str | None = None, u=Depends(need('citizen'))):
        with Tx(u) as c:
            rows = qa(c, CLAIM_SEL + """ WHERE (%(t)s::text IS NULL OR town=%(t)s) AND (%(s)s::text IS NULL OR status=%(s)s) AND (submitted_by=%(u)s OR %(staff)s)
                                        ORDER BY created DESC LIMIT 500""", dict(t=town, s=status, u=u.user_id, staff=RANK[u.role] >= RANK['surveyor']))
            return [claim_doc(c, r, u) for r in rows]

    @app.get('/api/claims/{cid}')
    def claim_get(cid: int, u=Depends(need('citizen'))):
        with Tx(u) as c:
            r = q1(c, CLAIM_SEL + ' WHERE claim_id=%s', [cid])
            if not r or (r['submitted_by'] != u.user_id and RANK[u.role] < RANK['surveyor']): raise HTTPException(404, 'claim not found')
            d = claim_doc(c, r, u); d['events'] = qa(c, 'SELECT at, action, from_value, to_value, note FROM ladm.st_claim_event WHERE claim_id=%s ORDER BY event_id', [cid])
            return d

    class EvidenceIn(BaseModel):
        type: str; ref: str = Field(default='', max_length=120)

    @app.post('/api/claims/{cid}/evidence')
    def claim_evidence(cid: int, b: EvidenceIn, u=Depends(need('citizen'))):
        if b.type not in EV_TYPES: raise HTTPException(422, f'evidence type must be one of {sorted(EV_TYPES)}')
        with Tx(u) as c:
            r = q1(c, 'SELECT * FROM ladm.st_claim WHERE claim_id=%s FOR UPDATE', [cid])
            if not r or (r['submitted_by'] != u.user_id and RANK[u.role] < RANK['surveyor']): raise HTTPException(404, 'claim not found')
            ev = r['evidence'] + [dict(type=b.type, ref=b.ref, added_by=u.username, at=dt.date.today().isoformat())]
            lvl = r['evidence_level'] if r['evidence_level'] == 'verified' else evidence_level(ev)
            c.execute('UPDATE ladm.st_claim SET evidence=%s, evidence_level=%s WHERE claim_id=%s', [json.dumps(ev), lvl, cid])
            c.execute('INSERT INTO ladm.st_claim_event(claim_id, actor, action, from_value, to_value, note) VALUES (%s,%s,%s,%s,%s,%s)', [cid, u.user_id, 'evidence', r['evidence_level'], lvl, b.type])
            audit(c, u, 'claim.evidence', 'st_claim', r['ref'], dict(type=b.type, level=lvl))
        return dict(claim_id=cid, evidence_level=lvl)

    class ClaimDecision(BaseModel):
        decision: str = Field(pattern='^(verified|disputed|withdrawn|active)$'); note: str = Field(min_length=3, max_length=1000)

    @app.post('/api/claims/{cid}/decide')
    def claim_decide(cid: int, b: ClaimDecision, u=Depends(need('registrar'))):
        with Tx(u) as c:
            r = q1(c, 'SELECT * FROM ladm.st_claim WHERE claim_id=%s FOR UPDATE', [cid])
            if not r: raise HTTPException(404, 'claim not found')
            if b.decision == 'verified':
                if r['evidence_level'] != 'documented': raise HTTPException(409, 'a claim is verified only after documentary evidence has been added')
                c.execute("UPDATE ladm.st_claim SET evidence_level='verified', status='active' WHERE claim_id=%s", [cid]); frm, to = r['evidence_level'], 'verified'
            else:
                c.execute('UPDATE ladm.st_claim SET status=%s WHERE claim_id=%s', [b.decision, cid]); frm, to = r['status'], b.decision
            c.execute('INSERT INTO ladm.st_claim_event(claim_id, actor, action, from_value, to_value, note) VALUES (%s,%s,%s,%s,%s,%s)', [cid, u.user_id, 'decide', frm, to, b.note])
            audit(c, u, 'claim.decide', 'st_claim', r['ref'], dict(decision=b.decision))
        return dict(claim_id=cid, decision=b.decision, registered_parcels_changed=False)

    @app.get('/api/parcels/{fid}/claims')
    def parcel_claims(fid: str, u=Depends(current_user)):
        with pool.connection() as c:
            rows = qa(c, """SELECT tenure_type, evidence_level, status, count(*) n FROM ladm.st_claim WHERE parcel_feature_id=%s AND status NOT IN ('withdrawn', 'test')
                            GROUP BY 1,2,3 ORDER BY 1""", [fid])
        return dict(feature_id=fid, claims=rows, note='Counts of non-formal claims overlapping the parcel. Party references are shown only to surveyors and registrars.')

    # ======================= 10 Sketch maps =======================
    class SketchIn(BaseModel):
        polygon: list[list[float]] = Field(min_length=3, max_length=200)
        anchors: list[dict] = Field(min_length=2, max_length=20)     # {sx, sy, lon, lat}
        town: str = Field(pattern='^(Nyeri|Kisii|Kitale)$')

    @app.post('/api/sketch/align', status_code=201)
    def sketch_align(b: SketchIn, u=Depends(need('citizen'))):
        try: A = [(float(a['sx']), float(a['sy']), float(a['lon']), float(a['lat'])) for a in b.anchors]
        except (KeyError, ValueError, TypeError): raise HTTPException(422, 'each anchor needs sx, sy, lon and lat')
        epsg = UTM[b.town]
        with Tx(u) as c:
            utm = to_wgs84(c, 4326, [(a[2], a[3]) for a in A], epsg)
            src = [(a[0], -a[1]) for a in A]           # sketch y grows downwards
            try:
                if len(A) >= 3: t, res = fit_affine(src, utm); kind = 'affine'
                else: t, res = fit_similarity(src, utm); kind = 'similarity'
            except ValueError as e: raise HTTPException(422, str(e))
            if len(A) >= 3:
                ts, rs = fit_similarity(src, utm)
                # a hand sketch rarely keeps its shear honest: prefer the similarity fit when the affine one is not clearly better
                if math.sqrt(sum(r * r for r in rs) / len(rs)) < 1.5 * math.sqrt(sum(r * r for r in res) / len(res)) + 2: t, res, kind = ts, rs, 'similarity'
            ring = [apply(t, x, -y) for x, y in b.polygon]; ring.append(ring[0])
            wkt = 'POLYGON((' + ', '.join(f'{x} {y}' for x, y in ring) + '))'
            dof = len(A) * 2 - (6 if kind == 'affine' else 4)
            rms = math.sqrt(sum(r * r for r in res) / max(1, dof)) if dof > 0 else None
            row = q1(c, 'SELECT ST_AsGeoJSON(ST_Transform(ST_MakeValid(ST_GeomFromText(%s, %s)), 4326), 7)::json gj, ST_Area(ST_MakeValid(ST_GeomFromText(%s, %s))) area', [wkt, epsg, wkt, epsg])
            cand = qa(c, """WITH s AS (SELECT ST_Transform(ST_MakeValid(ST_GeomFromText(%(w)s, %(e)s)), 4326) g)
                            SELECT 'P-' || CASE v.town WHEN 'Nyeri' THEN 'NY' WHEN 'Kisii' THEN 'KS' ELSE 'KT' END || '-' || v.block || '-' || v.parcel_no feature_id,
                                   round((ST_Area(ST_Intersection(v.g, s.g)::geography) / NULLIF(ST_Area(ST_Union(v.g, s.g)::geography), 0))::numeric, 3) iou,
                                   round(ST_Area(v.g::geography)::numeric) area_m2
                            FROM cadastre.la_spatialunit_version v, s WHERE v.town = %(t)s AND v.kind <> 'proposed' AND upper_inf(v.valid_time) AND upper_inf(v.recorded_time)
                              AND ST_Intersects(v.g, s.g) ORDER BY 2 DESC LIMIT 5""", dict(w=wkt, e=epsg, t=b.town))
            sid = q1(c, 'INSERT INTO app.sketch(user_id, sketch, transform, rms_m, g, candidates) VALUES (%s,%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s) RETURNING sketch_id',
                     [u.user_id, json.dumps(dict(polygon=b.polygon, anchors=b.anchors, town=b.town)), json.dumps(dict(kind=kind, params=t, epsg=epsg)), rms,
                      json.dumps(row['gj']), json.dumps(_json(cand))])['sketch_id']
            audit(c, u, 'sketch.align', 'sketch', str(sid), dict(kind=kind, anchors=len(A), rms_m=round(rms, 2) if rms is not None else None))
        warn = None
        if rms is None: warn = 'Only two matched points: the fit is exact, so its accuracy cannot be estimated. Add a third point to check it.'
        elif rms > 10: warn = f'The matched points disagree by about {rms:.0f} m; check that each point was matched to the right place.'
        return dict(sketch_id=sid, transform=kind, rms_m=round(rms, 2) if rms is not None else None, area_m2=round(row['area']), geometry=row['gj'], candidates=_json(cand), warning=warn,
                    note='A sketch is a description, not a survey. It can support feedback or a tenure claim but never changes a boundary.')

    # ======================= 11 National addresses =======================
    @app.post('/api/addresses/import', status_code=201)
    def address_import(fc_: dict, u=Depends(need('admin'))):
        feats = fc_.get('features') or []
        if not feats or len(feats) > 20000: raise HTTPException(422, 'send a GeoJSON FeatureCollection of 1 to 20000 address points')
        n = 0
        with Tx(u) as c:
            for f in feats:
                p = f.get('properties') or {}; aid = str(p.get('address_id', '')).strip(); full = str(p.get('full_address', '')).strip()
                st = p.get('status', 'official')
                if not re.match(r'^[A-Za-z0-9/_.-]{3,40}$', aid) or not full or st not in ('official', 'provisional', 'test'): raise HTTPException(422, f'feature {n}: address_id, full_address and status are required')
                if (f.get('geometry') or {}).get('type') != 'Point': raise HTTPException(422, f'feature {n}: geometry must be a point')
                fid = 'ADR-' + aid.replace('/', '-')
                gj = json.dumps(f['geometry'])
                par = q1(c, """SELECT 'P-' || CASE v.town WHEN 'Nyeri' THEN 'NY' WHEN 'Kisii' THEN 'KS' ELSE 'KT' END || '-' || v.block || '-' || v.parcel_no fid, v.town
                               FROM cadastre.la_spatialunit_version v WHERE v.kind <> 'proposed' AND upper_inf(v.valid_time) AND upper_inf(v.recorded_time)
                               AND ST_Intersects(v.g, ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)) LIMIT 1""", [gj])
                c.execute("""INSERT INTO gaz.feature(feature_id, class, preferred_name, town, pt, geom, source_id, status, attrs) VALUES (%s,'address',%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),
                             ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),'NAS','current',%s) ON CONFLICT (feature_id) DO NOTHING""",
                          [fid, full, par['town'] if par else None, gj, gj, json.dumps(dict(address_id=aid, status=st))])
                if not c.execute("SELECT 1 FROM gaz.name WHERE feature_id=%s AND name_type='official'", [fid]).fetchone():
                    c.execute("INSERT INTO gaz.name(feature_id, name, name_norm, name_type, source_id, fclass) VALUES (%s,%s,gaz.norm(%s),'official','NAS','address')", [fid, full, full])
                c.execute("""INSERT INTO gaz.address(address_id, feature_id, full_address, components, parcel_feature_id, status) VALUES (%s,%s,%s,%s,%s,%s)
                             ON CONFLICT (address_id) DO UPDATE SET full_address=EXCLUDED.full_address, components=EXCLUDED.components, parcel_feature_id=EXCLUDED.parcel_feature_id, status=EXCLUDED.status""",
                          [aid, fid, full, json.dumps(p.get('components') or {}), par['fid'] if par else None, st])
                n += 1
            audit(c, u, 'address.import', 'address', None, dict(n=n))
        return dict(imported=n)

    @app.get('/api/parcels/{fid}/addresses')
    def parcel_addresses(fid: str):
        with pool.connection() as c:
            rows = qa(c, "SELECT address_id, full_address, components, status FROM gaz.address WHERE parcel_feature_id=%s AND status <> 'test' ORDER BY 1", [fid])
            n = q1(c, "SELECT count(*) n FROM gaz.address WHERE status <> 'test'")['n']
        return dict(feature_id=fid, addresses=rows, loaded=n,
                    note=None if n else 'No national addresses are loaded: the National Addressing System Bill, 2025 is still before Parliament.')

    @app.delete('/api/addresses/test')
    def address_drop_test(u=Depends(need('admin'))):
        with Tx(u) as c:
            ids = [r['feature_id'] for r in qa(c, "SELECT feature_id FROM gaz.address WHERE status='test'")]
            c.execute("DELETE FROM gaz.address WHERE status='test'")
            audit(c, u, 'address.drop_test', 'address', None, dict(n=len(ids)))
        return dict(removed=len(ids), note='The address features stay in the gazetteer history as retired records.' if ids else None)

    # ======================= status of the additions =======================
    @app.get('/api/additions')
    def additions():
        with pool.connection() as c:
            n = lambda sql: c.execute(sql).fetchone()[0]
            return dict(
                eo_flags=dict(total=n('SELECT count(*) FROM cadastre.eo_flag'), open=n("SELECT count(*) FROM cadastre.eo_flag WHERE status='open'")),
                rim_scans=n('SELECT count(*) FROM gaz.rim_image'), stac_items=len(stac_items('')), processes=len(PROCESSES),
                records=None, extracts=n('SELECT count(*) FROM app.extract'), terms=n('SELECT count(*) FROM app.term'),
                terms_with_landvoc=n('SELECT count(*) FROM app.term WHERE landvoc_uri IS NOT NULL'),
                approved_plans=n("SELECT count(*) FROM ladm.sp_spatialplan WHERE status='approved' AND upper_inf(recorded_time)"),
                tenure_claims=n("SELECT count(*) FROM ladm.st_claim WHERE status <> 'test'"), sketches=n('SELECT count(*) FROM app.sketch'),
                addresses=n("SELECT count(*) FROM gaz.address WHERE status <> 'test'"))
