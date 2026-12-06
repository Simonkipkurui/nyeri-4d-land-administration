"""Objective 3 addition 12: survey plan lodgement with automatic checks (December 2026).

Learned from Victoria's ePlan/SPEAR (LandXML plans instead of PDFs, checked on lodgement) and Singapore's SG LandXML
pre-validation. A licensed surveyor checks a plan before lodging it; the platform compares it with the 4D cadastre valid on a
date and stores the report with the lodgement. The tolerances are platform screening defaults, not the Survey Regulations,
and no decision here changes a registered parcel.
"""
import json, math, re, hashlib, datetime as dt
import xml.etree.ElementTree as ET
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field

RANK = {'public': 0, 'citizen': 1, 'surveyor': 2, 'registrar': 3, 'admin': 4}
TCODE = {'Nyeri': 'NY', 'Kisii': 'KS', 'Kitale': 'KT'}
UTM = {'Nyeri': 32737, 'Kisii': 32736, 'Kitale': 32636}
PARCEL_RE = re.compile(r'^P-(NY|KS|KT)-(\w+)-(\d+)$')
NEEDS_PARENTS = {'subdivision', 'amalgamation', 'resurvey', 'boundary_correction'}
TOL = dict(misclosure_m=0.05, area_rel=0.01, area_abs_m2=5.0, internal_overlap_m2=0.5, overlap_warn_m2=1.0, overlap_fail_m2=10.0,
           overlap_fail_share=0.05, cover_abs_m2=1.0, cover_rel=0.005, outside_m2=1.0)
TOL_NOTE = ('Screening tolerances set by the platform for automatic checks. They are not the tolerances of the Survey Regulations; '
            'the examiner decides. Overlaps with the existing cadastre are measured against boundaries digitised from RIM sheets, '
            'which have known sheet-join gaps and overlaps.')
NOTE = 'Automatic checks of a survey plan against the 4D cadastre. A pass is not an approval, and no check or decision changes a registered parcel.'
MAX_PARCELS = 200

# ---------------- reading plans ----------------
def _tag(e): return e.tag.rsplit('}', 1)[-1]

def _dist(a, b, geographic):
    if not geographic: return math.hypot(a[0] - b[0], a[1] - b[1])
    lat = math.radians((a[1] + b[1]) / 2)
    return math.hypot((a[0] - b[0]) * 111320 * math.cos(lat), (a[1] - b[1]) * 110574)

def _ring_closure(ring, geographic):
    """Closes an open ring and returns (closed ring, misclosure, perimeter) in metres (approximate for lon/lat)."""
    per = sum(_dist(ring[i], ring[i + 1], geographic) for i in range(len(ring) - 1))
    mis = _dist(ring[0], ring[-1], geographic)
    if mis > 0: ring = ring + [ring[0]]; per += mis
    return ring, mis, per

def parse_geojson(text, epsg):
    try: d = json.loads(text)
    except ValueError as e: raise HTTPException(422, f'the file is not valid JSON: {e}')
    if not isinstance(d, dict): raise HTTPException(422, 'GeoJSON must be an object')
    crs = (((d.get('crs') or {}).get('properties') or {}).get('name') or '')
    m = re.search(r'EPSG:+(\d+)', crs)
    if m: epsg = int(m.group(1))
    t = d.get('type')
    feats = d.get('features') if t == 'FeatureCollection' else [d] if t == 'Feature' else [dict(type='Feature', geometry=d, properties={})]
    if not feats: raise HTTPException(422, 'the plan has no parcels')
    out = []
    for i, f in enumerate(feats):
        g = (f or {}).get('geometry') or {}; p = (f or {}).get('properties') or {}
        if g.get('type') not in ('Polygon', 'MultiPolygon'): raise HTTPException(422, f'parcel {i + 1}: geometry must be a Polygon or MultiPolygon')
        polys = [g['coordinates']] if g['type'] == 'Polygon' else g['coordinates']
        try: first = polys[0][0][0]; float(first[0]); float(first[1])
        except (IndexError, TypeError, ValueError): raise HTTPException(422, f'parcel {i + 1}: coordinates are missing or not numbers')
        if epsg is None: epsg = 4326 if abs(first[0]) <= 180 and abs(first[1]) <= 90 else None
        if epsg is None: raise HTTPException(422, 'the coordinates are projected: give the EPSG code of the plan, e.g. 21037 for Arc 1960 / UTM zone 37S')
        geo = epsg == 4326; mis = per = 0.0; fixed = []
        for poly in polys:
            rings = []
            for ring in poly:
                ring = [[float(c[0]), float(c[1])] for c in ring]
                if len(ring) < 3: raise HTTPException(422, f'parcel {i + 1}: a ring needs at least three points')
                ring, m_, p_ = _ring_closure(ring, geo); rings.append(ring)
                if not per: per = p_          # the misclosure ratio is given against the outer boundary of the first part
                mis = max(mis, m_)
            fixed.append(rings)
        label = str(next((p[k] for k in ('label', 'name', 'parcel_no', 'plot_no', 'id') if p.get(k) not in (None, '')), i + 1))
        stated = next((p[k] for k in ('stated_area_m2', 'area_m2', 'area') if p.get(k) not in (None, '')), None)
        try: stated = float(stated) if stated is not None else None
        except ValueError: stated = None
        out.append(dict(label=label[:60], stated=stated, geometry=dict(type='MultiPolygon', coordinates=fixed), misclosure_m=mis, perimeter_m=per, gaps_m=0.0))
    return out, epsg

def parse_landxml(text, epsg):
    try: root = ET.fromstring(text)
    except ET.ParseError as e: raise HTTPException(422, f'the file is not valid XML: {e}')
    if _tag(root) != 'LandXML': raise HTTPException(422, 'the root element must be LandXML')
    pts = {}
    for e in root.iter():
        t = _tag(e)
        if t == 'CoordinateSystem' and e.get('epsgCode'):
            try: epsg = int(e.get('epsgCode'))
            except ValueError: pass
        if t == 'CgPoint' and (e.text or '').strip():
            v = e.text.split()
            if len(v) >= 2: pts[e.get('name') or e.get('oID') or str(len(pts))] = (float(v[1]), float(v[0]))   # LandXML order is northing easting
    if epsg is None: raise HTTPException(422, 'the LandXML file has no CoordinateSystem epsgCode: give the EPSG code of the plan')
    geo = epsg == 4326

    def pt(e):
        if e is None: return None
        ref = e.get('pntRef')
        if ref:
            if ref not in pts: raise HTTPException(422, f'point {ref} is referenced but not defined in CgPoints')
            return pts[ref]
        v = (e.text or '').split()
        return (float(v[1]), float(v[0])) if len(v) >= 2 else None
    def child(e, name): return next((x for x in e if _tag(x) == name), None)

    out = []
    for p in root.iter():
        if _tag(p) != 'Parcel': continue
        cg = child(p, 'CoordGeom')
        if cg is None: continue
        ring, gaps, per = [], 0.0, 0.0
        for seg in cg:
            k = _tag(seg); s, e = pt(child(seg, 'Start')), pt(child(seg, 'End'))
            if s is None or e is None: continue
            if ring and _dist(ring[-1], s, geo) > 1e-4: gaps += _dist(ring[-1], s, geo)
            if not ring: ring.append(list(s))
            if k == 'Curve':
                c = pt(child(seg, 'Center'))
                if c is None: raise HTTPException(422, f'parcel {p.get("name")}: a curve has no centre')
                r = math.hypot(s[0] - c[0], s[1] - c[1]); a0 = math.atan2(s[1] - c[1], s[0] - c[0]); a1 = math.atan2(e[1] - c[1], e[0] - c[0])
                if (seg.get('rot') or 'cw') == 'ccw':
                    if a1 <= a0: a1 += 2 * math.pi
                elif a1 >= a0: a1 -= 2 * math.pi
                n = max(4, math.ceil(abs(a1 - a0) / (math.pi / 36)))
                ring += [[c[0] + r * math.cos(a0 + (a1 - a0) * j / n), c[1] + r * math.sin(a0 + (a1 - a0) * j / n)] for j in range(1, n)]
                per += r * abs(a1 - a0)
            else: per += _dist(s, e, geo)
            ring.append(list(e))
        if len(ring) < 4: continue
        mis = _dist(ring[0], ring[-1], geo)
        if mis > 0: ring.append(ring[0])
        try: stated = float(p.get('area')) if p.get('area') else None
        except ValueError: stated = None
        out.append(dict(label=(p.get('name') or str(len(out) + 1))[:60], stated=stated, geometry=dict(type='MultiPolygon', coordinates=[[ring]]),
                        misclosure_m=mis + gaps, perimeter_m=per, gaps_m=gaps))
    if not out: raise HTTPException(422, 'no Parcel with CoordGeom was found in the LandXML file')
    return out, epsg

# ---------------- checks ----------------
def run_checks(c, town, plan_type, parents, on, parcels, epsg):
    """parcels: [{label, stated, geometry (GeoJSON, in epsg), misclosure_m, perimeter_m}] -> (items, areas, geometries in EPSG:4326)."""
    items = []
    def add(check, level, msg, label=None, value=None): items.append(dict(check=check, level=level, label=label, message=msg, value=value))
    utm, code = UTM[town], TCODE[town]
    P = dict(seq=list(range(1, len(parcels) + 1)), lab=[p['label'] for p in parcels], gj=[json.dumps(p['geometry']) for p in parcels],
             ep=[epsg] * len(parcels), utm=utm, town=town, on=on, parents=parents, code=code)
    PP = ("pp AS (SELECT seq, label, ST_Multi(ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(gj), ep), 4326)) g "
          "FROM unnest(%(seq)s::int[], %(lab)s::text[], %(gj)s::text[], %(ep)s::int[]) t(seq, label, gj, ep))")
    if not c.execute('SELECT 1 FROM spatial_ref_sys WHERE srid=%s', [epsg]).fetchone(): raise HTTPException(422, f'unknown EPSG code {epsg}')
    try:
        rows = c.execute(f"""WITH {PP} SELECT seq, label, ST_IsValid(g) ok, ST_IsValidReason(g) why, ST_Area(ST_Transform(g, %(utm)s)) area,
                               ST_AsGeoJSON(g, 8) gj4326, ST_X(ST_Centroid(g)) lon, ST_Y(ST_Centroid(g)) lat FROM pp ORDER BY seq""", P).fetchall()
    except Exception as e:
        raise HTTPException(422, f'the plan geometry could not be read: {str(e).splitlines()[0]}')
    by = {r['seq']: r for r in rows}

    # 1 closure and validity
    for i, p in enumerate(parcels, 1):
        m = p['misclosure_m']
        if m > TOL['misclosure_m']:
            ratio = f"1:{p['perimeter_m'] / m:,.0f}" if m else ''
            add('closure', 'fail', f"the boundary does not close: misclosure {m:.3f} m ({ratio} of the perimeter)", p['label'], round(m, 3))
        elif m > 0: add('closure', 'warn', f'the boundary was closed automatically (gap {m:.3f} m)', p['label'], round(m, 3))
        if not by[i]['ok']: add('geometry', 'fail', f"invalid shape: {by[i]['why']}", p['label'])
    labels = [p['label'] for p in parcels]
    for d in sorted({x for x in labels if labels.count(x) > 1}): add('labels', 'warn', f'the label {d} is used more than once', d)
    if any(not r['ok'] for r in rows):
        return items, [r['area'] for r in rows], [r['gj4326'] for r in rows]
    if not any(i['check'] == 'closure' for i in items): add('closure', 'pass', f'all {len(parcels)} boundaries close')

    # 2 area against the stated area
    for i, p in enumerate(parcels, 1):
        a = by[i]['area']
        if p['stated'] is None: add('area', 'warn', f'no stated area; computed {a:,.1f} m²', p['label'], round(a, 1)); continue
        diff = a - p['stated']
        if abs(diff) > max(TOL['area_abs_m2'], TOL['area_rel'] * p['stated']):
            add('area', 'warn', f"computed {a:,.1f} m² differs from the stated {p['stated']:,.1f} m² by {diff:+,.1f} m² ({diff / p['stated']:+.1%})", p['label'], round(diff, 1))
    if not any(x['check'] == 'area' for x in items): add('area', 'pass', 'computed areas agree with the stated areas')

    # 3 parcels of the plan must not overlap each other
    ov = c.execute(f"""WITH {PP} SELECT a.label la, b.label lb, ST_Area(ST_Transform(ST_Intersection(a.g, b.g), %(utm)s)) m2
                       FROM pp a JOIN pp b ON a.seq < b.seq AND ST_Intersects(a.g, b.g)""", P).fetchall()
    bad = [r for r in ov if r['m2'] > TOL['internal_overlap_m2']]
    for r in bad: add('internal overlap', 'fail', f"overlaps parcel {r['lb']} of the same plan by {r['m2']:,.1f} m²", r['la'], round(r['m2'], 1))
    if not bad and len(parcels) > 1: add('internal overlap', 'pass', 'the new parcels do not overlap each other')

    # 4 municipality and registration block
    out = c.execute(f"""WITH {PP} SELECT pp.label, ST_Area(ST_Transform(ST_Difference(pp.g, m.geom), %(utm)s)) m2,
                          (SELECT string_agg(b.preferred_name, ', ' ORDER BY b.preferred_name) FROM gaz.feature b WHERE b.class = 'registration_block' AND b.town = %(town)s
                             AND ST_Intersects(b.geom, pp.g) AND ST_Area(ST_Transform(ST_Intersection(b.geom, pp.g), %(utm)s)) > 1) blocks
                        FROM pp, gaz.feature m WHERE m.feature_id = 'MUN-' || %(code)s ORDER BY seq""", P).fetchall()
    for r in out:
        if r['m2'] > TOL['outside_m2']: add('location', 'warn', f"{r['m2']:,.1f} m² lie outside {town} Municipality", r['label'], round(r['m2'], 1))
    blocks = sorted({b for r in out for b in (r['blocks'] or '').split(', ') if b})
    if len(blocks) > 1: add('location', 'warn', f"the plan spans {len(blocks)} registration blocks: {', '.join(blocks)}")
    elif blocks: add('location', 'pass', f'inside {blocks[0]}')
    else: add('location', 'warn', 'not inside a registration block known to the platform')

    # 5 parent parcels: in force on the date, and covered exactly by a subdivision or an amalgamation
    if plan_type in NEEDS_PARENTS and not parents: add('parents', 'fail', f'a {plan_type.replace("_", " ")} must name the parcel(s) it replaces')
    if plan_type == 'subdivision' and (len(parents) != 1 or len(parcels) < 2): add('parents', 'warn', 'a subdivision normally replaces one parcel with two or more')
    if plan_type == 'amalgamation' and (len(parents) < 2 or len(parcels) != 1): add('parents', 'warn', 'an amalgamation normally joins two or more parcels into one')
    found = []
    for fid in parents:
        m = PARCEL_RE.match(fid)
        if not m or m.group(1) != code: add('parents', 'fail', f'{fid} is not a {town} parcel id (e.g. P-{code}-M11-12)', fid); continue
        v = c.execute("""SELECT version_id FROM cadastre.la_spatialunit_version WHERE town=%s AND block=%s AND parcel_no=%s AND kind <> 'proposed'
                         AND valid_time @> %s::date AND upper_inf(recorded_time) LIMIT 1""", [town, m.group(2), int(m.group(3)), on]).fetchone()
        if not v: add('parents', 'fail', f'{fid} is not in force on {on}', fid)
        else: found.append(v['version_id'])
    if parents and len(found) == len(parents):
        add('parents', 'pass', f"{len(found)} parent parcel(s) in force on {on}")
        cov = c.execute(f"""WITH {PP}, par AS (SELECT ST_Union(g) g FROM cadastre.la_spatialunit_version WHERE version_id = ANY(%(vids)s)), ch AS (SELECT ST_Union(g) g FROM pp)
                            SELECT ST_Area(ST_Transform(par.g, %(utm)s)) pa, ST_Area(ST_Transform(ST_Difference(par.g, ch.g), %(utm)s)) left_out,
                                   ST_Area(ST_Transform(ST_Difference(ch.g, par.g), %(utm)s)) added FROM par, ch""", dict(P, vids=found)).fetchone()
        lim = max(TOL['cover_abs_m2'], TOL['cover_rel'] * cov['pa'])
        if plan_type in ('subdivision', 'amalgamation'):
            if cov['left_out'] > lim or cov['added'] > lim:
                add('coverage', 'fail', f"the new parcels do not match the parent area of {cov['pa']:,.1f} m²: {cov['left_out']:,.1f} m² left out, {cov['added']:,.1f} m² added",
                    value=dict(left_out=round(cov['left_out'], 1), added=round(cov['added'], 1)))
            else: add('coverage', 'pass', f"the new parcels cover the parent area of {cov['pa']:,.1f} m² (differences {cov['left_out']:,.1f} / {cov['added']:,.1f} m²)")
        else:
            add('coverage', 'warn' if max(cov['left_out'], cov['added']) > lim else 'pass',
                f"compared with the recorded boundary: {cov['left_out']:,.1f} m² no longer included, {cov['added']:,.1f} m² newly included")

    # 6 overlaps with other parcels in force on the date
    hits = c.execute(f"""WITH {PP} SELECT pp.label, 'P-' || %(code)s || '-' || v.block || '-' || v.parcel_no fid,
                           ST_Area(ST_Transform(ST_Intersection(v.g, pp.g), %(utm)s)) m2, ST_Area(ST_Transform(pp.g, %(utm)s)) ca
                         FROM pp JOIN cadastre.la_spatialunit_version v ON v.town = %(town)s AND v.kind <> 'proposed' AND v.valid_time @> %(on)s::date
                           AND upper_inf(v.recorded_time) AND ST_Intersects(v.g, pp.g)
                         WHERE NOT ('P-' || %(code)s || '-' || v.block || '-' || v.parcel_no = ANY(%(parents)s::text[])) ORDER BY 3 DESC""", P).fetchall()
    hits = [h for h in hits if h['m2'] > TOL['overlap_warn_m2']]
    for h in hits[:40]:
        lvl = 'fail' if h['m2'] > TOL['overlap_fail_m2'] and h['m2'] > TOL['overlap_fail_share'] * h['ca'] else 'warn'
        add('overlap', lvl, f"overlaps {h['fid']} by {h['m2']:,.1f} m² ({h['m2'] / h['ca']:.1%} of the new parcel)", h['label'], dict(parcel=h['fid'], m2=round(h['m2'], 1)))
    if len(hits) > 40: add('overlap', 'warn', f'{len(hits) - 40} further overlaps are not listed')
    if not hits: add('overlap', 'pass', f'no overlap with other parcels in force on {on}')

    # 7 evidence the examiner should see: open EO change flags, non-formal claims, plan restrictions
    near = sorted(set(parents) | {h['fid'] for h in hits})
    for f in c.execute("SELECT feature_id, route, count(*) n FROM cadastre.eo_flag WHERE status = 'open' AND feature_id = ANY(%s) GROUP BY 1, 2", [near]).fetchall():
        add('EO flags', 'warn', f"{f['feature_id']} has {f['n']} open image-change flag(s) (route: {f['route'].replace('_', ' ')})", f['feature_id'])
    cl = c.execute(f"""WITH {PP} SELECT pp.label, count(*) n FROM pp JOIN ladm.st_claim s ON ST_Intersects(s.g, pp.g) AND s.status NOT IN ('withdrawn', 'test') GROUP BY 1""", P).fetchall()
    for r in cl: add('tenure claims', 'warn', f"{r['n']} non-formal tenure claim(s) overlap this parcel", r['label'], r['n'])
    pu = c.execute(f"""WITH {PP} SELECT pp.label, ST_Area(ST_Transform(pp.g, %(utm)s)) ca, u.label ul, u.restriction_type, u.restriction_text, u.min_plot_m2, u.plan_title,
                           ST_Area(ST_Transform(ST_Intersection(u.geometry, pp.g), %(utm)s)) m2
                         FROM pp JOIN ladm.sp_planunit_v u ON u.plan_status = 'approved' AND ST_Intersects(u.geometry, pp.g)
                           AND (u."validFrom" IS NULL OR u."validFrom" <= %(on)s::date) AND (u."validTo" IS NULL OR u."validTo" > %(on)s::date)""", P).fetchall()
    for r in pu:
        if r['m2'] <= 1: continue
        if r['restriction_type']: add('planning', 'warn', f"{r['m2']:,.1f} m² fall in {r['ul']} ({r['restriction_type']}: {r['restriction_text'] or ''}, {r['plan_title']})", r['label'])
        if r['min_plot_m2'] and r['ca'] < float(r['min_plot_m2']):
            add('planning', 'warn', f"{r['ca']:,.1f} m² is below the minimum plot size of {float(r['min_plot_m2']):,.0f} m² in {r['ul']} ({r['plan_title']})", r['label'])
    if not pu: add('planning', 'pass', 'no approved plan unit with restrictions overlaps the plan')
    return items, [r['area'] for r in rows], [r['gj4326'] for r in rows]

def summarise(items):
    lv = {i['level'] for i in items}
    return 'fail' if 'fail' in lv else 'warn' if 'warn' in lv else 'pass'

# ---------------- API ----------------
class LodgeIn(BaseModel):
    town: str = Field(pattern='^(Nyeri|Kisii|Kitale)$')
    plan_type: str = Field(pattern='^(subdivision|amalgamation|resurvey|new_grant|boundary_correction)$')
    format: str = Field(pattern='^(geojson|landxml)$')
    content: str = Field(min_length=20, max_length=2_000_000)
    epsg: int | None = Field(default=None, ge=1024, le=999999)
    parents: list[str] = Field(default_factory=list, max_length=50)
    plan_no: str | None = Field(default=None, max_length=60)
    surveyor_licence: str | None = Field(default=None, max_length=60)
    check_on: str | None = None
    test: bool = False

class DecideIn(BaseModel):
    decision: str = Field(pattern='^(under_examination|approved|returned)$')
    note: str = Field(min_length=3, max_length=1000)

class WithdrawIn(BaseModel):
    note: str = Field(default='withdrawn by the surveyor', max_length=500)

def install(app, pool, Tx, current_user, need, audit, User):
    def check_date(s):
        if not s: return dt.date.today().isoformat()
        try: return dt.date.fromisoformat(s[:10]).isoformat()
        except ValueError: raise HTTPException(422, 'check_on must be YYYY-MM-DD')

    def evaluate(c, b):
        parcels, epsg = (parse_geojson if b.format == 'geojson' else parse_landxml)(b.content, b.epsg)
        if len(parcels) > MAX_PARCELS: raise HTTPException(422, f'a plan may hold at most {MAX_PARCELS} parcels')
        on = check_date(b.check_on); parents = sorted({p.strip() for p in b.parents if p.strip()})
        items, areas, g4326 = run_checks(c, b.town, b.plan_type, parents, on, parcels, epsg)
        for p, a in zip(parcels, areas): p['computed'] = a
        report = dict(result=summarise(items), checked_on=on, cadastre_as_recorded=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                      source_epsg=epsg, parcels=[dict(label=p['label'], stated_area_m2=p['stated'], computed_area_m2=round(p['computed'], 2),
                                                     misclosure_m=round(p['misclosure_m'], 3)) for p in parcels],
                      items=items, tolerances=TOL, tolerance_note=TOL_NOTE, note=NOTE)
        return report, parcels, g4326, epsg, parents, on

    @app.post('/api/lodgements/check')
    def lodgement_check(b: LodgeIn, u=Depends(need('surveyor'))):
        """Pre-validation: run every check without lodging anything."""
        with Tx(u) as c:
            report, _, g4326, *_ = evaluate(c, b)
        report['geometry'] = dict(type='FeatureCollection', features=[dict(type='Feature', geometry=json.loads(g), properties=dict(label=p['label']))
                                                                      for g, p in zip(g4326, report['parcels'])])
        return report

    @app.post('/api/lodgements', status_code=201)
    def lodgement_create(b: LodgeIn, u=Depends(need('surveyor'))):
        with Tx(u) as c:
            report, parcels, g4326, epsg, parents, on = evaluate(c, b)
            if report['result'] == 'fail':
                raise HTTPException(422, dict(message='the plan has failed checks; correct them and check again before lodging', report=report))
            n = c.execute("SELECT nextval('cadastre.plan_lodgement_ref_seq')").fetchone()['nextval']
            ref = f"PL-{TCODE[b.town]}-{n:06d}"
            lid = c.execute("""INSERT INTO cadastre.plan_lodgement(ref, town, plan_type, plan_no, surveyor_licence, format, source_epsg, parents, checked_on, result, report,
                                 status, submitted_by, file_sha256) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING lodgement_id""",
                            [ref, b.town, b.plan_type, b.plan_no, b.surveyor_licence, b.format, epsg, parents, on, report['result'], json.dumps(report),
                             'test' if b.test else 'lodged', u.user_id, hashlib.sha256(b.content.encode()).hexdigest()]).fetchone()['lodgement_id']
            for i, (p, g) in enumerate(zip(parcels, g4326), 1):
                c.execute('INSERT INTO cadastre.plan_parcel(lodgement_id, seq, label, stated_area_m2, computed_area_m2, g) VALUES (%s,%s,%s,%s,%s,ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)))',
                          [lid, i, p['label'], p['stated'], round(p['computed'], 2), g])
            c.execute('INSERT INTO cadastre.plan_lodgement_event(lodgement_id, actor, action, to_value, note) VALUES (%s,%s,%s,%s,%s)', [lid, u.user_id, 'lodge', report['result'], b.plan_no])
            audit(c, u, 'plan.lodge', 'plan_lodgement', ref, dict(plan_type=b.plan_type, result=report['result'], parcels=len(parcels), parents=parents))
        return dict(lodgement_id=lid, ref=ref, result=report['result'], status='test' if b.test else 'lodged', report=report)

    SEL = """SELECT l.*, a.username AS surveyor, e.username AS examiner_name, (SELECT count(*) FROM cadastre.plan_parcel p WHERE p.lodgement_id = l.lodgement_id) n_parcels
             FROM cadastre.plan_lodgement l LEFT JOIN app.account a ON a.user_id = l.submitted_by LEFT JOIN app.account e ON e.user_id = l.examiner"""
    def doc(r):
        return dict(lodgement_id=r['lodgement_id'], ref=r['ref'], town=r['town'], plan_type=r['plan_type'], plan_no=r['plan_no'], surveyor=r['surveyor'],
                    surveyor_licence=r['surveyor_licence'], format=r['format'], parents=r['parents'], checked_on=r['checked_on'], result=r['result'],
                    status=r['status'], examiner=r['examiner_name'], decided_at=r['decided_at'], decision_note=r['decision_note'], created=r['created'], parcels=r['n_parcels'])

    @app.get('/api/lodgements')
    def lodgement_list(town: str | None = None, status: str | None = None, u=Depends(need('surveyor'))):
        with Tx(u) as c:
            rows = c.execute(SEL + """ WHERE (%(t)s::text IS NULL OR l.town = %(t)s) AND (%(s)s::text IS NULL OR l.status = %(s)s)
                                         AND (l.submitted_by = %(u)s OR %(reg)s) ORDER BY l.created DESC LIMIT 300""",
                             dict(t=town, s=status, u=u.user_id, reg=RANK[u.role] >= RANK['registrar'])).fetchall()
        return [doc(r) for r in rows]

    def load(c, lid, u, lock=False):
        r = c.execute(SEL + ' WHERE l.lodgement_id = %s' + (' FOR UPDATE OF l' if lock else ''), [lid]).fetchone()
        if not r or (r['submitted_by'] != u.user_id and RANK[u.role] < RANK['registrar']): raise HTTPException(404, 'lodgement not found')
        return r

    @app.get('/api/lodgements/{lid}')
    def lodgement_get(lid: int, u=Depends(need('surveyor'))):
        with Tx(u) as c:
            r = load(c, lid, u); d = doc(r); d['report'] = r['report']
            d['geometry'] = dict(type='FeatureCollection', features=[dict(type='Feature', geometry=x['gj'], properties=dict(label=x['label'], stated_area_m2=x['stated_area_m2'], computed_area_m2=x['computed_area_m2']))
                for x in c.execute('SELECT label, stated_area_m2, computed_area_m2, ST_AsGeoJSON(g, 8)::json gj FROM cadastre.plan_parcel WHERE lodgement_id = %s ORDER BY seq', [lid]).fetchall()])
            d['events'] = c.execute('SELECT e.at, a.username AS actor, e.action, e.from_value, e.to_value, e.note FROM cadastre.plan_lodgement_event e LEFT JOIN app.account a ON a.user_id = e.actor WHERE lodgement_id = %s ORDER BY event_id', [lid]).fetchall()
        return d

    @app.post('/api/lodgements/{lid}/decide')
    def lodgement_decide(lid: int, b: DecideIn, u=Depends(need('registrar'))):
        with Tx(u) as c:
            r = load(c, lid, u, lock=True)
            if r['status'] not in ('lodged', 'under_examination'): raise HTTPException(409, f"a lodgement that is {r['status']} cannot be decided")
            recheck = None
            if b.decision == 'approved':
                # the cadastre may have changed since lodgement: approval re-runs the spatial checks on today's cadastre
                ps = c.execute('SELECT label, stated_area_m2, ST_AsGeoJSON(g, 9) gj FROM cadastre.plan_parcel WHERE lodgement_id = %s ORDER BY seq', [lid]).fetchall()
                parcels = [dict(label=p['label'], stated=float(p['stated_area_m2']) if p['stated_area_m2'] is not None else None, geometry=json.loads(p['gj']), misclosure_m=0.0, perimeter_m=0.0) for p in ps]
                items, *_ = run_checks(c, r['town'], r['plan_type'], r['parents'], dt.date.today().isoformat(), parcels, 4326)
                recheck = summarise(items)
                if recheck == 'fail':
                    raise HTTPException(409, dict(message="the plan now fails a check against today's cadastre; return it to the surveyor", items=[i for i in items if i['level'] == 'fail']))
            c.execute('UPDATE cadastre.plan_lodgement SET status=%s, examiner=%s, decided_at=now(), decision_note=%s WHERE lodgement_id=%s', [b.decision, u.user_id, b.note, lid])
            c.execute('INSERT INTO cadastre.plan_lodgement_event(lodgement_id, actor, action, from_value, to_value, note) VALUES (%s,%s,%s,%s,%s,%s)', [lid, u.user_id, 'decide', r['status'], b.decision, b.note])
            audit(c, u, 'plan.decide', 'plan_lodgement', r['ref'], dict(decision=b.decision, recheck=recheck))
        return dict(lodgement_id=lid, ref=r['ref'], status=b.decision, recheck=recheck, registered_parcels_changed=False)

    @app.post('/api/lodgements/{lid}/withdraw')
    def lodgement_withdraw(lid: int, b: WithdrawIn, u=Depends(need('surveyor'))):
        with Tx(u) as c:
            r = load(c, lid, u, lock=True)
            if r['status'] not in ('lodged', 'under_examination', 'test'): raise HTTPException(409, f"a lodgement that is {r['status']} cannot be withdrawn")
            to = 'test' if r['status'] == 'test' else 'withdrawn'      # a test lodgement stays marked as a test
            c.execute('UPDATE cadastre.plan_lodgement SET status=%s WHERE lodgement_id=%s', [to, lid])
            c.execute('INSERT INTO cadastre.plan_lodgement_event(lodgement_id, actor, action, from_value, to_value, note) VALUES (%s,%s,%s,%s,%s,%s)', [lid, u.user_id, 'withdraw', r['status'], 'withdrawn', b.note])
            audit(c, u, 'plan.withdraw', 'plan_lodgement', r['ref'])
        return dict(lodgement_id=lid, status=to)

    @app.get('/api/parcels/{fid}/lodgements')
    def parcel_lodgements(fid: str, u=Depends(need('citizen'))):
        m = PARCEL_RE.match(fid)
        if not m: raise HTTPException(404, 'not a parcel id')
        town = {v: k for k, v in TCODE.items()}[m.group(1)]
        with Tx(u) as c:
            rows = c.execute("""SELECT l.ref, l.plan_type, l.status, l.result, l.created::date AS lodged, CASE WHEN %(f)s = ANY(l.parents) THEN 'parent' ELSE 'overlaps' END AS relation
                                FROM cadastre.plan_lodgement l WHERE l.status <> 'test' AND (%(f)s = ANY(l.parents) OR EXISTS (
                                  SELECT 1 FROM cadastre.plan_parcel p JOIN cadastre.la_spatialunit_version v ON v.town = %(t)s AND v.block = %(b)s AND v.parcel_no = %(n)s
                                    AND upper_inf(v.valid_time) AND upper_inf(v.recorded_time) AND v.kind <> 'proposed' AND ST_Intersects(p.g, v.g)
                                  WHERE p.lodgement_id = l.lodgement_id AND ST_Area(ST_Transform(ST_Intersection(p.g, v.g), %(utm)s)) > 1))
                                ORDER BY l.created DESC LIMIT 50""", dict(f=fid, t=town, b=m.group(2), n=int(m.group(3)), utm=UTM[town])).fetchall()
        return dict(feature_id=fid, lodgements=rows, note=NOTE)
