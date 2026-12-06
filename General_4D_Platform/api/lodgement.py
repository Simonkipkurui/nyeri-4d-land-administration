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
NEEDS_PARENTS = {'subdivision', 'amalgamation', 'resurvey', 'boundary_correction', 'sectional'}
TOL = dict(misclosure_m=0.05, area_rel=0.01, area_abs_m2=5.0, internal_overlap_m2=0.5, overlap_warn_m2=1.0, overlap_fail_m2=10.0,
           overlap_fail_share=0.05, cover_abs_m2=1.0, cover_rel=0.005, outside_m2=1.0, z_overlap_m=0.05, storey_min_m=2.1, storey_max_m=8.0)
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
        rec = dict(label=label[:60], stated=stated, geometry=dict(type='MultiPolygon', coordinates=fixed), misclosure_m=mis, perimeter_m=per, gaps_m=0.0)
        # sectional units: level, floor and ceiling heights (m), from properties or from the Z of the outline
        def num(*keys):
            for k in keys:
                if p.get(k) not in (None, ''):
                    try: return float(p[k])
                    except (TypeError, ValueError): return None
            return None
        zf, zc, h = num('z_floor', 'floor_height', 'z_min'), num('z_ceiling', 'ceiling_height', 'z_max'), num('height', 'storey_height')
        if zf is None and len(first) > 2:
            try: zf = float(first[2])
            except (TypeError, ValueError): pass
        if zc is None and zf is not None and h is not None: zc = zf + h
        lv = num('level', 'floor', 'storey')
        stated_floor = num('floor_area_m2', 'unit_area_m2')
        if stated_floor is not None: rec['stated'] = stated_floor
        kind = str(p.get('kind') or p.get('type') or '').lower().replace(' ', '_')
        un, uf = num('unit_no', 'unit_number', 'unit'), num('unit_factor', 'uf')
        use = next((str(p[k]).strip()[:80] for k in ('use', 'unit_use') if p.get(k) not in (None, '')), None)
        rec.update(z_floor=zf, z_ceiling=zc, level=int(lv) if lv is not None else None,
                   unit_kind='common' if kind in ('common', 'common_property') else 'exclusive_use' if kind in ('exclusive_use', 'exclusive_use_area', 'limited_common') else 'unit',
                   unit_no=int(un) if un is not None and un == int(un) else None, unit_factor=uf, use=use)
        out.append(rec)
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
    if plan_type == 'sectional':
        # units are prisms: two units clash only if their outlines overlap AND their floor-to-ceiling ranges overlap
        z = {p['label']: (p.get('z_floor'), p.get('z_ceiling')) for p in parcels}
        clash = []
        for r in bad:
            (fa, ca), (fb, cb) = z.get(r['la'], (None, None)), z.get(r['lb'], (None, None))
            if None in (fa, ca, fb, cb): continue
            dz = min(ca, cb) - max(fa, fb)
            if dz > TOL['z_overlap_m']: clash.append((r, dz))
        for r, dz in clash: add('3D overlap', 'fail', f"shares {r['m2'] * dz:,.1f} m³ with unit {r['lb']} ({r['m2']:,.1f} m² of floor over {dz:.2f} m of height)", r['la'], round(r['m2'] * dz, 1))
        if not clash: add('3D overlap', 'pass', f'no two of the {len(parcels)} units share space in 3D')
    else:
        for r in bad: add('internal overlap', 'fail', f"overlaps parcel {r['lb']} of the same plan by {r['m2']:,.1f} m²", r['la'], round(r['m2'], 1))
        if not bad and len(parcels) > 1: add('internal overlap', 'pass', 'the new parcels do not overlap each other')
    if plan_type == 'sectional':
        sectional_checks(c, parcels, add, P, PP)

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
        if plan_type == 'sectional':
            out_m2 = c.execute(f"""WITH {PP}, par AS (SELECT ST_Union(g) g FROM cadastre.la_spatialunit_version WHERE version_id = ANY(%(vids)s))
                                 SELECT ST_Area(ST_Transform(ST_Difference(ST_Union(pp.g), par.g), %(utm)s)) m2, ST_Area(ST_Transform(ST_Union(pp.g), %(utm)s)) fp, ST_Area(ST_Transform(par.g, %(utm)s)) pa
                                 FROM pp, par GROUP BY par.g""", dict(P, vids=found)).fetchone()
            if out_m2['m2'] > TOL['outside_m2']: add('containment', 'fail', f"{out_m2['m2']:,.1f} m² of the unit outlines lie outside the parcel {parents[0]}", value=round(out_m2['m2'], 1))
            else: add('containment', 'pass', f"all units lie within the parcel {parents[0]} (building footprint {out_m2['fp']:,.1f} m² of {out_m2['pa']:,.1f} m²)")
            P['_coverage_ratio'] = out_m2['fp'] / out_m2['pa'] if out_m2['pa'] else None
        elif plan_type in ('subdivision', 'amalgamation'):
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
    pu = c.execute(f"""WITH {PP} SELECT pp.label, ST_Area(ST_Transform(pp.g, %(utm)s)) ca, u.label ul, u.restriction_type, u.restriction_text, u.min_plot_m2, u.max_floors, u.max_coverage, u.plan_title,
                           ST_Area(ST_Transform(ST_Intersection(u.geometry, pp.g), %(utm)s)) m2
                         FROM pp JOIN ladm.sp_planunit_v u ON u.plan_status = 'approved' AND ST_Intersects(u.geometry, pp.g)
                           AND (u."validFrom" IS NULL OR u."validFrom" <= %(on)s::date) AND (u."validTo" IS NULL OR u."validTo" > %(on)s::date)""", P).fetchall()
    for r in pu:
        if r['m2'] <= 1: continue
        if r['restriction_type']: add('planning', 'warn', f"{r['m2']:,.1f} m² fall in {r['ul']} ({r['restriction_type']}: {r['restriction_text'] or ''}, {r['plan_title']})", r['label'])
        if plan_type != 'sectional' and r['min_plot_m2'] and r['ca'] < float(r['min_plot_m2']):
            add('planning', 'warn', f"{r['ca']:,.1f} m² is below the minimum plot size of {float(r['min_plot_m2']):,.0f} m² in {r['ul']} ({r['plan_title']})", r['label'])
    if plan_type == 'sectional' and pu:
        floors = len({p['level'] for p in parcels if p.get('level') is not None and p['level'] >= 0})
        for u in {r['ul']: r for r in pu}.values():
            if u.get('max_floors') and floors > int(u['max_floors']):
                add('planning', 'warn', f"{floors} floors above ground; {u['ul']} allows {u['max_floors']} ({u['plan_title']})")
            cov = P.get('_coverage_ratio')
            if u.get('max_coverage') and cov is not None:
                limit = float(u['max_coverage']); limit = limit / 100 if limit > 1 else limit
                if cov > limit: add('planning', 'warn', f"building footprint covers {cov:.0%} of the parcel; {u['ul']} allows {limit:.0%} ({u['plan_title']})")
    if not pu: add('planning', 'pass', 'no approved plan unit with restrictions overlaps the plan')
    return items, [r['area'] for r in rows], [r['gj4326'] for r in rows]

def sectional_checks(c, parcels, add, P, PP):
    """Sectional Properties Act 2020 / LADM Part 2: every unit needs a level and a floor and ceiling height."""
    bad_h = bad_l = False
    for p in parcels:
        zf, zc = p.get('z_floor'), p.get('z_ceiling')
        if zf is None or zc is None:
            add('heights', 'fail', 'no floor and ceiling height (give z_floor and z_ceiling, or z_floor and height, in metres)', p['label']); bad_h = True; continue
        h = zc - zf
        if h <= 0: add('heights', 'fail', f'the ceiling ({zc} m) is not above the floor ({zf} m)', p['label']); bad_h = True
        elif not TOL['storey_min_m'] <= h <= TOL['storey_max_m']: add('heights', 'warn', f'floor-to-ceiling height {h:.2f} m is unusual', p['label'], round(h, 2)); bad_h = True
        if p.get('level') is None: add('levels', 'warn', 'no level (floor number) given', p['label']); bad_l = True
    if not bad_h: add('heights', 'pass', f'{len(parcels)} part(s) with floor and ceiling heights')
    # levels must stack: a higher level should not start below the floor of a lower level
    by = {}
    for p in parcels:
        if p.get('level') is not None and p.get('z_floor') is not None: by.setdefault(p['level'], []).append(p['z_floor'])
    lv = sorted(by)
    for lo, hi in zip(lv, lv[1:]):
        if min(by[hi]) < max(by[lo]): add('levels', 'warn', f'a unit on level {hi} starts lower ({min(by[hi]):.2f} m) than a unit on level {lo} ({max(by[lo]):.2f} m)'); bad_l = True
    if lv and not bad_l: add('levels', 'pass', f"{len(lv)} level(s): {', '.join(str(x) for x in lv)}")
    units = [p for p in parcels if p.get('unit_kind', 'unit') == 'unit']
    common = [p for p in parcels if p.get('unit_kind') == 'common']; excl = [p for p in parcels if p.get('unit_kind') == 'exclusive_use']
    add('units', 'pass' if units else 'fail', f'{len(units)} unit part(s), {len(common)} common property part(s) and {len(excl)} exclusive use area(s)' if units else 'the plan has no units, only common property')
    regulation_checks(parcels, add)
    add('geo-reference', 'pass', f"geo-referenced in EPSG:{P['ep'][0]}, as the Sectional Properties Act 2020 and the Regulations 2021 require")

UNIT_FACTOR_TOTAL = 10000
def regulation_checks(parcels, add):
    """Sectional Properties Regulations 2021 (L.N. 236 of 2021): unit numbers (reg 6), unit schedule and unit factors (reg 7, Forms SP 4
    and SP 5), common property and exclusive use areas on the site plan (reg 8). The regulations set no rule on heights."""
    units = [p for p in parcels if p.get('unit_kind', 'unit') == 'unit']
    if not units: return
    missing = [p for p in units if p.get('unit_no') is None]
    for p in missing[:20]: add('unit numbers', 'fail', 'no unit number (unit_no): regulation 6 numbers the units 1, 2, 3 … to the total number of units', p['label'])
    nos = sorted({p['unit_no'] for p in units if p.get('unit_no') is not None})
    if nos and nos != list(range(1, len(nos) + 1)):
        gaps = sorted(set(range(1, max(nos) + 1)) - set(nos))[:10]
        add('unit numbers', 'fail', f"units must be numbered consecutively from 1 (regulation 6): found {', '.join(map(str, nos[:15]))}{' …' if len(nos) > 15 else ''}"
            + (f"; missing {', '.join(map(str, gaps))}" if gaps else ''))
    elif nos and not missing:
        extra = len(units) - len(nos)
        add('unit numbers', 'pass', f"{len(nos)} unit(s) numbered 1–{len(nos)}" + (f"; {extra} further part(s) belong to numbered units" if extra else ''))
    fac, clash = {}, set()
    for p in units:
        n, f = p.get('unit_no'), p.get('unit_factor')
        if n is None or f is None: continue
        if n in fac and fac[n] != f: clash.add(n)
        fac[n] = f
    for n in sorted(clash): add('unit factors', 'fail', f'the parts of unit {n} give different unit factors')
    nof = [n for n in nos if n not in fac]
    bad = [n for n, f in fac.items() if f <= 0 or f != int(f)]
    if nof: add('unit factors', 'fail', f"no unit factor for unit(s) {', '.join(map(str, nof[:15]))} (Form SP 5)")
    if bad: add('unit factors', 'fail', f"unit factors must be whole numbers above 0: unit(s) {', '.join(map(str, bad[:15]))}")
    if nos and not nof and not bad and not clash:
        tot = int(sum(fac[n] for n in nos))
        if tot != UNIT_FACTOR_TOTAL: add('unit factors', 'fail', f'the unit factors add up to {tot:,}; they must add up to {UNIT_FACTOR_TOTAL:,} (regulation 7)', value=tot)
        else: add('unit factors', 'pass', f'the unit factors of {len(nos)} unit(s) add up to {UNIT_FACTOR_TOTAL:,} (regulation 7, Form SP 5)')
    nouse = [n for n in nos if not any(p.get('use') for p in units if p.get('unit_no') == n)]
    noarea = [n for n in nos if not any(p.get('stated') is not None for p in units if p.get('unit_no') == n)]
    if nouse or noarea:
        add('unit schedule', 'warn', 'Form SP 4 needs the use and the approximate floor area of every unit: '
            + '; '.join(x for x in (f"no use for unit(s) {', '.join(map(str, nouse[:15]))}" if nouse else '', f"no floor area for unit(s) {', '.join(map(str, noarea[:15]))}" if noarea else '') if x))
    elif nos: add('unit schedule', 'pass', 'unit number, unit factor, floor area and use given for every unit (Form SP 4)')
    if not any(p.get('unit_kind') == 'common' for p in parcels):
        add('common property', 'warn', 'no common property part: the site plan shows the extent of the common property (regulation 8)')
    else: add('common property', 'pass', 'common property shown')
    for p in parcels:
        if p.get('unit_kind') != 'exclusive_use': continue
        if p.get('unit_no') is None: add('exclusive use', 'warn', 'exclusive use area not allocated to a unit (give unit_no)', p['label'])
        elif p['unit_no'] not in nos: add('exclusive use', 'fail', f"allocated to unit {p['unit_no']}, which is not in the plan", p['label'])

def unit_schedule(parcels):
    """Form SP 4 as the plan states it, with the computed floor areas: one row per numbered unit."""
    rows = {}
    for p in parcels:
        if p.get('unit_kind', 'unit') != 'unit' or p.get('unit_no') is None: continue
        r = rows.setdefault(p['unit_no'], dict(unit_no=p['unit_no'], unit_factor=None, use=None, parts=0, levels=set(), stated_area_m2=0.0, computed_area_m2=0.0, stated_all=True))
        r['parts'] += 1; r['unit_factor'] = r['unit_factor'] or p.get('unit_factor'); r['use'] = r['use'] or p.get('use')
        if p.get('level') is not None: r['levels'].add(p['level'])
        r['computed_area_m2'] += p.get('computed') or 0.0
        if p.get('stated') is None: r['stated_all'] = False
        else: r['stated_area_m2'] += p['stated']
    out = []
    for n in sorted(rows):
        r = rows[n]
        out.append(dict(unit_no=n, unit_factor=int(r['unit_factor']) if r['unit_factor'] is not None else None, use=r['use'], parts=r['parts'], levels=sorted(r['levels']),
                        stated_area_m2=round(r['stated_area_m2'], 1) if r['stated_all'] else None, computed_area_m2=round(r['computed_area_m2'], 1)))
    return out

def summarise(items):
    lv = {i['level'] for i in items}
    return 'fail' if 'fail' in lv else 'warn' if 'warn' in lv else 'pass'

# ---------------- API ----------------
class LodgeIn(BaseModel):
    town: str = Field(pattern='^(Nyeri|Kisii|Kitale)$')
    plan_type: str = Field(pattern='^(subdivision|amalgamation|resurvey|new_grant|boundary_correction|sectional)$')
    height_datum: str | None = Field(default=None, pattern='^(ground|msl|ellipsoid)$')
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

class RegisterIn(BaseModel):
    tenure: str = Field(default='leasehold', pattern='^(freehold|leasehold)$')
    note: str | None = Field(default=None, max_length=500)

class WithdrawIn(BaseModel):
    note: str = Field(default='withdrawn by the surveyor', max_length=500)

def install(app, pool, Tx, current_user, need, audit, User):
    def check_date(s):
        if not s: return dt.date.today().isoformat()
        try: return dt.date.fromisoformat(s[:10]).isoformat()
        except ValueError: raise HTTPException(422, 'check_on must be YYYY-MM-DD')

    def evaluate(c, b):
        if b.plan_type == 'sectional' and b.format != 'geojson': raise HTTPException(422, 'sectional plans are read from GeoJSON (unit outlines with level, z_floor and z_ceiling)')
        parcels, epsg = (parse_geojson if b.format == 'geojson' else parse_landxml)(b.content, b.epsg)
        if len(parcels) > MAX_PARCELS: raise HTTPException(422, f'a plan may hold at most {MAX_PARCELS} parcels')
        on = check_date(b.check_on); parents = sorted({p.strip() for p in b.parents if p.strip()})
        items, areas, g4326 = run_checks(c, b.town, b.plan_type, parents, on, parcels, epsg)
        for p, a in zip(parcels, areas): p['computed'] = a
        report = dict(result=summarise(items), checked_on=on, cadastre_as_recorded=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                      source_epsg=epsg, parcels=[dict(label=p['label'], stated_area_m2=p['stated'], computed_area_m2=round(p['computed'], 2),
                                                     misclosure_m=round(p['misclosure_m'], 3), level=p.get('level'), z_floor=p.get('z_floor'), z_ceiling=p.get('z_ceiling'),
                                                     unit_kind=p.get('unit_kind') if b.plan_type == 'sectional' else None,
                                                     unit_no=p.get('unit_no'), unit_factor=p.get('unit_factor'), use=p.get('use')) for p in parcels],
                      height_datum=(b.height_datum or 'ground') if b.plan_type == 'sectional' else None,
                      schedule=unit_schedule(parcels) if b.plan_type == 'sectional' else None,
                      items=items, tolerances=TOL, tolerance_note=TOL_NOTE, note=NOTE)
        return report, parcels, g4326, epsg, parents, on

    @app.post('/api/lodgements/check')
    def lodgement_check(b: LodgeIn, u=Depends(need('citizen'))):
        """Pre-validation: run every check without lodging anything. Open to every signed-in user; only a surveyor can lodge."""
        with Tx(u) as c:
            report, _, g4326, *_ = evaluate(c, b)
        report['geometry'] = dict(type='FeatureCollection', features=[dict(type='Feature', geometry=json.loads(g), properties=dict(
            label=p['label'], unit_kind=p['unit_kind'], level=p['level'], z_floor=p['z_floor'], z_ceiling=p['z_ceiling'], unit_no=p['unit_no'], unit_factor=p['unit_factor'],
            use=p['use'], computed_area_m2=p['computed_area_m2'], stated_area_m2=p['stated_area_m2'])) for g, p in zip(g4326, report['parcels'])])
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
                                 status, submitted_by, file_sha256, height_datum) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING lodgement_id""",
                            [ref, b.town, b.plan_type, b.plan_no, b.surveyor_licence, b.format, epsg, parents, on, report['result'], json.dumps(report),
                             'test' if b.test else 'lodged', u.user_id, hashlib.sha256(b.content.encode()).hexdigest(), report['height_datum']]).fetchone()['lodgement_id']
            for i, (p, g) in enumerate(zip(parcels, g4326), 1):
                sec = b.plan_type == 'sectional'
                c.execute('''INSERT INTO cadastre.plan_parcel(lodgement_id, seq, label, stated_area_m2, computed_area_m2, g, unit_kind, level, z_floor, z_ceiling, unit_no, unit_factor, unit_use)
                             VALUES (%s,%s,%s,%s,%s,ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(%s),4326)),%s,%s,%s,%s,%s,%s,%s)''',
                          [lid, i, p['label'], p['stated'], round(p['computed'], 2), g, p.get('unit_kind') if sec else None, p.get('level') if sec else None,
                           p.get('z_floor') if sec else None, p.get('z_ceiling') if sec else None, p.get('unit_no') if sec else None,
                           int(p['unit_factor']) if sec and p.get('unit_factor') is not None and p['unit_factor'] == int(p['unit_factor']) else None, p.get('use') if sec else None])
            c.execute('INSERT INTO cadastre.plan_lodgement_event(lodgement_id, actor, action, to_value, note) VALUES (%s,%s,%s,%s,%s)', [lid, u.user_id, 'lodge', report['result'], b.plan_no])
            audit(c, u, 'plan.lodge', 'plan_lodgement', ref, dict(plan_type=b.plan_type, result=report['result'], parcels=len(parcels), parents=parents))
        return dict(lodgement_id=lid, ref=ref, result=report['result'], status='test' if b.test else 'lodged', report=report)

    def unit_features(c, lid):
        return dict(type='FeatureCollection', features=[dict(type='Feature', geometry=x['gj'], properties=dict(
            label=x['label'], stated_area_m2=float(x['stated_area_m2']) if x['stated_area_m2'] is not None else None, computed_area_m2=float(x['computed_area_m2']) if x['computed_area_m2'] is not None else None,
            unit_kind=x['unit_kind'], level=x['level'], unit_no=x['unit_no'], unit_factor=x['unit_factor'], use=x['unit_use'],
            z_floor=float(x['z_floor']) if x['z_floor'] is not None else None, z_ceiling=float(x['z_ceiling']) if x['z_ceiling'] is not None else None))
            for x in c.execute('''SELECT label, stated_area_m2, computed_area_m2, unit_kind, level, z_floor, z_ceiling, unit_no, unit_factor, unit_use, ST_AsGeoJSON(g, 8)::json gj
                                  FROM cadastre.plan_parcel WHERE lodgement_id = %s ORDER BY seq''', [lid]).fetchall()])

    SEL = """SELECT l.*, a.username AS surveyor, e.username AS examiner_name, (SELECT count(*) FROM cadastre.plan_parcel p WHERE p.lodgement_id = l.lodgement_id) n_parcels,
                    (SELECT r.sp_no FROM cadastre.sectional_plan_register r WHERE r.lodgement_id = l.lodgement_id) sp_no
             FROM cadastre.plan_lodgement l LEFT JOIN app.account a ON a.user_id = l.submitted_by LEFT JOIN app.account e ON e.user_id = l.examiner"""
    def doc(r):
        return dict(lodgement_id=r['lodgement_id'], ref=r['ref'], town=r['town'], plan_type=r['plan_type'], plan_no=r['plan_no'], surveyor=r['surveyor'],
                    surveyor_licence=r['surveyor_licence'], format=r['format'], parents=r['parents'], checked_on=r['checked_on'], result=r['result'],
                    status=r['status'], examiner=r['examiner_name'], decided_at=r['decided_at'], decision_note=r['decision_note'], created=r['created'], parcels=r['n_parcels'], sp_no=r['sp_no'])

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
            d['height_datum'] = r['height_datum']
            d['geometry'] = unit_features(c, lid)
            d['events'] = c.execute('SELECT e.at, a.username AS actor, e.action, e.from_value, e.to_value, e.note FROM cadastre.plan_lodgement_event e LEFT JOIN app.account a ON a.user_id = e.actor WHERE lodgement_id = %s ORDER BY event_id', [lid]).fetchall()
        return d

    def stored_parcels(c, lid):
        ps = c.execute('''SELECT label, stated_area_m2, computed_area_m2, ST_AsGeoJSON(g, 9) gj, unit_kind, level, z_floor, z_ceiling, unit_no, unit_factor, unit_use
                          FROM cadastre.plan_parcel WHERE lodgement_id = %s ORDER BY seq''', [lid]).fetchall()
        fl = lambda v: float(v) if v is not None else None
        return [dict(label=p['label'], stated=fl(p['stated_area_m2']), computed=fl(p['computed_area_m2']), geometry=json.loads(p['gj']), misclosure_m=0.0, perimeter_m=0.0,
                     unit_kind=p['unit_kind'] or 'unit', level=p['level'], z_floor=fl(p['z_floor']), z_ceiling=fl(p['z_ceiling']),
                     unit_no=p['unit_no'], unit_factor=fl(p['unit_factor']), use=p['unit_use']) for p in ps]

    @app.post('/api/lodgements/{lid}/decide')
    def lodgement_decide(lid: int, b: DecideIn, u=Depends(need('registrar'))):
        with Tx(u) as c:
            r = load(c, lid, u, lock=True)
            if r['status'] not in ('lodged', 'under_examination'): raise HTTPException(409, f"a lodgement that is {r['status']} cannot be decided")
            recheck = None
            if b.decision == 'approved':
                # the cadastre may have changed since lodgement: approval re-runs the spatial checks on today's cadastre
                parcels = stored_parcels(c, lid)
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

    @app.get('/api/parcels/{fid}/units3d')
    def parcel_units3d(fid: str, u=Depends(need('citizen'))):
        """Sectional plans of a parcel as 3D units. Citizens see approved plans; surveyors and registrars also lodged ones."""
        if not PARCEL_RE.match(fid): raise HTTPException(404, 'not a parcel id')
        staff = RANK[u.role] >= RANK['surveyor']
        with Tx(u) as c:
            ls = c.execute("""SELECT lodgement_id, ref, status, plan_no, height_datum, created::date AS lodged, decided_at::date AS decided FROM cadastre.plan_lodgement
                              WHERE plan_type = 'sectional' AND %s = ANY(parents) AND status = ANY(%s) ORDER BY created DESC LIMIT 5""",
                           [fid, ['approved', 'lodged', 'under_examination'] if staff else ['approved']]).fetchall()
            for l in ls: l['units'] = unit_features(c, l['lodgement_id'])
        return dict(feature_id=fid, plans=ls, note='Units of sectional plans lodged on the platform. Heights are metres above the plan\'s height datum; '
                    'the 3D view does not model terrain. An approved plan here is not a registered sectional title.')

    # ---------------- registration of a sectional plan (Sectional Properties Regulations 2021, regs 9, 10 and 12) ----------------
    REG_NOTE = ('Research records that follow regulations 9, 10 and 12 of the Sectional Properties Regulations 2021. They are not entries in the '
                'Land Registry, no certificate of title is issued, and the registered parcel on the map is not changed.')

    @app.post('/api/lodgements/{lid}/register')
    def sectional_register(lid: int, b: RegisterIn, u=Depends(need('registrar'))):
        with Tx(u) as c:
            r = load(c, lid, u, lock=True)
            if r['plan_type'] != 'sectional': raise HTTPException(409, 'only a sectional plan is registered in the sectional plan register')
            if r['status'] not in ('approved', 'test'): raise HTTPException(409, f"only an approved sectional plan can be registered (this one is {r['status']})")
            if r['sp_no']: raise HTTPException(409, f"already registered as {r['sp_no']}")
            parcels = stored_parcels(c, lid); items = []
            regulation_checks(parcels, lambda check, level, msg, label=None, value=None: items.append(dict(check=check, level=level, label=label, message=msg)))
            blocking = [i for i in items if i['level'] == 'fail' or (i['level'] == 'warn' and i['check'] in ('unit schedule', 'common property', 'exclusive use'))]
            if blocking:
                raise HTTPException(409, dict(message='the plan does not yet meet regulations 6 to 8 (unit numbers, unit factors, unit schedule, common property); '
                                                      'it cannot be registered until the surveyor completes it', items=blocking))
            parent = r['parents'][0]
            if r['status'] != 'test':
                prior = c.execute("SELECT sp_no FROM cadastre.sectional_plan_register WHERE parent_fid = %s AND status = 'registered' LIMIT 1", [parent]).fetchone()
                if prior: raise HTTPException(409, f"the register of {parent} was closed when {prior['sp_no']} was registered; a new plan amends that plan instead")
            n = c.execute('SELECT count(*) + 1 n FROM cadastre.sectional_plan_register WHERE parent_fid = %s', [parent]).fetchone()['n']
            sp_no = f'{parent}/SP{n}'
            sched = unit_schedule(parcels)
            due = dt.date.today() + dt.timedelta(days=21)
            sp = c.execute("""INSERT INTO cadastre.sectional_plan_register(sp_no, lodgement_id, parent_fid, town, tenure, corporation_name, corporation_cert, units,
                                unit_factor_total, registered_by, county_notice_due, status, note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING sp_id""",
                           [sp_no, lid, parent, r['town'], b.tenure, f'The corporation of the owners of sectional plan {sp_no}', f'SP10/{sp_no}', len(sched),
                            sum(x['unit_factor'] for x in sched), u.user_id, due, 'test' if r['status'] == 'test' else 'registered', b.note]).fetchone()['sp_id']
            for x in sched:
                c.execute("""INSERT INTO cadastre.sectional_unit_register(sp_id, unit_no, title_no, unit_factor, floor_area_m2, unit_use, levels, parts, g)
                             SELECT %s, %s, %s, %s, %s, %s, %s, %s, ST_Multi(ST_Union(g)) FROM cadastre.plan_parcel WHERE lodgement_id = %s AND unit_no = %s AND unit_kind = 'unit'""",
                          [sp, x['unit_no'], f"{sp_no}/U{x['unit_no']}", x['unit_factor'], x['stated_area_m2'] if x['stated_area_m2'] is not None else x['computed_area_m2'],
                           x['use'], x['levels'], x['parts'], lid, x['unit_no']])
            c.execute('INSERT INTO cadastre.plan_lodgement_event(lodgement_id, actor, action, from_value, to_value, note) VALUES (%s,%s,%s,%s,%s,%s)',
                      [lid, u.user_id, 'register', r['status'], sp_no, b.note])
            audit(c, u, 'sectional.register', 'sectional_plan_register', sp_no, dict(lodgement=r['ref'], units=len(sched), tenure=b.tenure))
        return dict(sp_no=sp_no, lodgement=r['ref'], parent=parent, tenure=b.tenure, corporation=f'The corporation of the owners of sectional plan {sp_no}',
                    units=[dict(x, title_no=f"{sp_no}/U{x['unit_no']}") for x in sched], county_notice_due=due.isoformat(), note=REG_NOTE)

    @app.post('/api/sectional/{sp_no:path}/county-notified')
    def sectional_county_notified(sp_no: str, u=Depends(need('registrar'))):
        with Tx(u) as c:
            r = c.execute('UPDATE cadastre.sectional_plan_register SET county_notified_at = now() WHERE sp_no = %s AND county_notified_at IS NULL RETURNING sp_no', [sp_no]).fetchone()
            if not r: raise HTTPException(404, 'no such sectional plan, or the county was already notified')
            audit(c, u, 'sectional.county_notified', 'sectional_plan_register', sp_no)
        return dict(sp_no=sp_no, county_notified=True)

    @app.get('/api/parcels/{fid}/sectional')
    def parcel_sectional(fid: str, u=Depends(need('citizen'))):
        """The sectional plan register of a parcel: plans, corporation and unit registers (research records)."""
        if not PARCEL_RE.match(fid): raise HTTPException(404, 'not a parcel id')
        with Tx(u) as c:
            plans = c.execute("""SELECT r.sp_id, r.sp_no, r.tenure, r.corporation_name, r.corporation_cert, r.units, r.unit_factor_total, r.registered_at::date AS registered,
                                        r.county_notice_due, r.county_notified_at::date AS county_notified, r.parent_register_closed, r.status, l.ref AS lodgement, l.plan_no
                                 FROM cadastre.sectional_plan_register r JOIN cadastre.plan_lodgement l USING (lodgement_id)
                                 WHERE r.parent_fid = %s AND r.status <> 'cancelled' AND (r.status = 'registered' OR %s) ORDER BY r.sp_id""",
                              [fid, RANK[u.role] >= RANK['registrar']]).fetchall()
            for p in plans:
                p['unit_register'] = c.execute("""SELECT unit_no, title_no, unit_factor, floor_area_m2::float AS floor_area_m2, unit_use AS use, levels, parts
                                                  FROM cadastre.sectional_unit_register WHERE sp_id = %s ORDER BY unit_no""", [p.pop('sp_id')]).fetchall()
        return dict(feature_id=fid, plans=plans, note=REG_NOTE)

    @app.get('/api/units3d')
    def units3d_bbox(bbox: str, u=Depends(need('citizen'))):
        """Sectional units in a map view: approved plans for everyone, lodged ones too for surveyors and registrars."""
        try: w, s_, e, n = [float(x) for x in bbox.split(',')]
        except ValueError: raise HTTPException(422, 'bbox must be west,south,east,north')
        staff = RANK[u.role] >= RANK['surveyor']
        with Tx(u) as c:
            rows = c.execute("""SELECT l.lodgement_id, l.ref, l.status, l.height_datum, l.parents[1] parent FROM cadastre.plan_lodgement l
                                WHERE l.plan_type = 'sectional' AND l.status = ANY(%s) AND EXISTS (SELECT 1 FROM cadastre.plan_parcel p WHERE p.lodgement_id = l.lodgement_id
                                  AND p.g && ST_MakeEnvelope(%s, %s, %s, %s, 4326)) ORDER BY l.created DESC LIMIT 30""",
                             [['approved', 'lodged', 'under_examination'] if staff else ['approved'], w, s_, e, n]).fetchall()
            # the latest plan per parcel only, so that superseded plans do not stack on top of each other
            seen, plans = set(), []
            for r in rows:
                if r['parent'] in seen: continue
                seen.add(r['parent']); r['units'] = unit_features(c, r['lodgement_id']); plans.append(r)
        return dict(plans=plans, note='Heights are metres above each plan\'s height datum; terrain is not modelled. An approved plan is not a registered sectional title.')
