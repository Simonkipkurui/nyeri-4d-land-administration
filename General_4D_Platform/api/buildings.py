"""Objective 3 addition 15 (December 2026): real building footprints for the 3D view and for sectional plans.

Footprints come from OpenStreetMap (ODbL 1.0, (c) OpenStreetMap contributors): fetched from the Overpass API for a municipality,
or uploaded as Overpass JSON or GeoJSON. Levels and heights are kept exactly as tagged; where a building has neither, the 3D view
draws it at an assumed 3 m and says so. A draft sectional plan made from a building is a starting point for a licensed surveyor,
not a survey.
"""
import json, re, os, time, threading, logging, datetime as dt
import requests
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from psycopg.rows import tuple_row

RANK = {'public': 0, 'citizen': 1, 'surveyor': 2, 'registrar': 3, 'admin': 4}
TCODE = {'Nyeri': 'NY', 'Kisii': 'KS', 'Kitale': 'KT'}
UTM = {'Nyeri': 32737, 'Kisii': 32736, 'Kitale': 32636}
PARCEL_RE = re.compile(r'^P-(NY|KS|KT)-(\w+)-(\d+)$')
OVERPASS = [u for u in os.environ.get('O3_OVERPASS', 'https://overpass-api.de/api/interpreter,https://maps.mail.ru/osm/tools/overpass/api/interpreter,https://overpass.kumi.systems/api/interpreter').split(',') if u]
ATTRIBUTION = 'Building footprints © OpenStreetMap contributors (ODbL 1.0)'
STOREY_M = 3.0          # assumed storey height where a building has levels but no height tag, and for draft sectional plans
CEILING_M = 2.8         # assumed floor-to-ceiling height in a draft sectional plan
VERTICAL_RISE_M = 3.0   # a rise of a storey or more in the Google 2.5D heights is reported as a vertical change (Objective 2)
HCOLS = '''b.source, b.dataset, b.overture_id, b.overture_height_m, b.overture_floors,
           (SELECT jsonb_object_agg(h.year, h.height_m) FROM cadastre.building_height h WHERE h.building_id = b.building_id) heights'''
NOTE = (ATTRIBUTION + '. Levels and heights are shown as tagged in OpenStreetMap; most buildings have neither, and the 3D view then draws '
        f'them {STOREY_M:.0f} m high and marks them as assumed. Footprints are mapped from imagery and are not surveyed.')


def _num(v):
    if v in (None, ''): return None
    m = re.match(r'\s*(-?\d+(?:[.,]\d+)?)', str(v))
    return float(m.group(1).replace(',', '.')) if m else None


def parse_overpass(d):
    """Overpass JSON with `out geom` -> [(source_id, tags, GeoJSON MultiPolygon)]. Ways and simple multipolygon relations."""
    out, skipped = [], 0
    for e in d.get('elements', []):
        tags = e.get('tags') or {}
        if 'building' not in tags and 'building:part' not in tags: continue
        if e.get('type') == 'way':
            pts = [[p['lon'], p['lat']] for p in e.get('geometry') or []]
            if len(pts) < 4 or pts[0] != pts[-1]: skipped += 1; continue
            out.append((f"way/{e['id']}", tags, dict(type='MultiPolygon', coordinates=[[pts]]), e.get('version')))
        elif e.get('type') == 'relation':
            outer = [[[p['lon'], p['lat']] for p in m.get('geometry') or []] for m in e.get('members', []) if m.get('role') == 'outer']
            inner = [[[p['lon'], p['lat']] for p in m.get('geometry') or []] for m in e.get('members', []) if m.get('role') == 'inner']
            rings = [r for r in outer if len(r) >= 4 and r[0] == r[-1]]
            if not rings or len(rings) != len(outer): skipped += 1; continue
            holes = [r for r in inner if len(r) >= 4 and r[0] == r[-1]]
            polys = [[r] for r in rings]
            if len(polys) == 1 and holes: polys[0] += holes
            out.append((f"relation/{e['id']}", tags, dict(type='MultiPolygon', coordinates=polys), e.get('version')))
    return out, skipped


def parse_geojson(d):
    out, skipped = [], 0
    feats = d.get('features') if d.get('type') == 'FeatureCollection' else [d]
    for i, f in enumerate(feats or []):
        g, p = (f or {}).get('geometry') or {}, (f or {}).get('properties') or {}
        if g.get('type') not in ('Polygon', 'MultiPolygon'): skipped += 1; continue
        sid = str(p.get('@id') or p.get('id') or f.get('id') or f'feature/{i + 1}')
        sid = sid if '/' in sid else f'way/{sid}'
        out.append((sid, p, g if g['type'] == 'MultiPolygon' else dict(type='MultiPolygon', coordinates=[g['coordinates']]), None))
    return out, skipped


def overpass(bbox):
    """Buildings in a bbox (south, west, north, east) from the first Overpass server that answers with JSON."""
    q = f'[out:json][timeout:180];(way["building"]({bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]});relation["building"]["type"="multipolygon"]({bbox[0]},{bbox[1]},{bbox[2]},{bbox[3]}););out geom tags;'
    err = None
    for url in OVERPASS:
        try:
            r = requests.post(url, data={'data': q}, timeout=240, headers={'User-Agent': '4D-Land-Administration-research-platform'})
            if r.ok: return r.json()
            err = f'{url}: HTTP {r.status_code}'
        except (requests.RequestException, ValueError) as e: err = f'{url}: {e}'
    raise RuntimeError(err)

AUTO = os.environ.get('O3_AUTO_BUILDINGS', '1') == '1'      # load OpenStreetMap buildings without an administrator having to
TILE_DEG = float(os.environ.get('O3_OSM_TILE_DEG', '0.025'))                                             # about 2.8 km: one Overpass request per tile keeps memory low
log = logging.getLogger('o3.buildings')

class ImportIn(BaseModel):
    town: str = Field(pattern='^(Nyeri|Kisii|Kitale)$')
    source: str = Field(default='overpass', pattern='^(overpass|file)$')
    content: str | None = Field(default=None, max_length=60_000_000)
    bbox: list[float] | None = Field(default=None, min_length=4, max_length=4)   # south, west, north, east (Overpass order)


def install(app, pool, Tx, current_user, need, audit, User):

    def store(c, town, rows, u, source, bbox):
        code = TCODE[town]; n = lv = ht = 0
        mun = c.execute("SELECT geom FROM gaz.feature WHERE feature_id = %s", [f'MUN-{code}']).fetchone()
        if not mun: raise HTTPException(500, f'the municipality MUN-{code} is not in the gazetteer')
        with c.cursor() as cur:
            for sid, tags, g, ver in rows:
                levels, height = _num(tags.get('building:levels')), _num(tags.get('height'))
                r = cur.execute("""INSERT INTO cadastre.building(town, source, source_id, name, building, levels, height_m, min_level, roof_levels, addr, g, source_version, retrieved_at)
                                   SELECT %(town)s, 'osm', %(sid)s, %(name)s, %(b)s, %(lv)s, %(h)s, %(minl)s, %(roof)s, %(addr)s, x.g, %(ver)s, now()
                                   FROM (SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%(g)s), 4326)), 3)) g) x, gaz.feature m
                                   WHERE m.feature_id = %(mun)s AND ST_Intersects(m.geom, ST_PointOnSurface(x.g)) AND NOT ST_IsEmpty(x.g)
                                   ON CONFLICT (source, source_id) DO UPDATE SET name = EXCLUDED.name, building = EXCLUDED.building, levels = EXCLUDED.levels,
                                     height_m = EXCLUDED.height_m, min_level = EXCLUDED.min_level, roof_levels = EXCLUDED.roof_levels, addr = EXCLUDED.addr, g = EXCLUDED.g,
                                     source_version = EXCLUDED.source_version, retrieved_at = now(), town = EXCLUDED.town
                                   RETURNING building_id""",
                                dict(town=town, sid=sid, name=(tags.get('name') or None), b=(tags.get('building') or tags.get('building:part') or 'yes')[:40],
                                     lv=int(levels) if levels is not None and 0 < levels < 200 else None, h=height if height is not None and 0 < height < 900 else None,
                                     minl=int(_num(tags.get('building:min_level'))) if _num(tags.get('building:min_level')) is not None else None,
                                     roof=int(_num(tags.get('roof:levels'))) if _num(tags.get('roof:levels')) is not None else None,
                                     addr=' '.join(x for x in (tags.get('addr:housenumber'), tags.get('addr:street')) if x) or None,
                                     g=json.dumps(g), ver=ver, mun=f'MUN-{code}')).fetchone()
                if r:
                    n += 1; lv += levels is not None; ht += height is not None
        c.execute('INSERT INTO cadastre.building_import(town, source, bbox, buildings, with_levels, with_height, imported_by, note) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)',
                  [town, source, json.dumps(bbox) if bbox else None, n, lv, ht, u.user_id, ATTRIBUTION])
        audit(c, u, 'buildings.import', 'building', town, dict(source=source, buildings=n, with_levels=lv, with_height=ht))
        return n, lv, ht

    @app.post('/api/buildings/import')
    def buildings_import(b: ImportIn, u=Depends(need('admin'))):
        """Load OpenStreetMap building footprints for a municipality (from Overpass, or from an uploaded Overpass JSON / GeoJSON file)."""
        with Tx(u) as c:
            if b.source == 'file':
                if not b.content: raise HTTPException(422, 'give the file content')
                try: d = json.loads(b.content)
                except ValueError as e: raise HTTPException(422, f'not valid JSON: {e}')
                rows, skipped = parse_overpass(d) if 'elements' in d else parse_geojson(d)
                bbox = None
            else:
                bbox = b.bbox or list(c.execute("""SELECT ST_YMin(e) s, ST_XMin(e) w, ST_YMax(e) n, ST_XMax(e) e FROM (SELECT ST_Extent(geom)::geometry e FROM gaz.feature WHERE feature_id = %s) x""",
                                                [f'MUN-{TCODE[b.town]}']).fetchone().values())
                try: d = overpass(bbox)
                except RuntimeError as e: raise HTTPException(502, f'OpenStreetMap (Overpass) could not be reached: {e}')
                rows, skipped = parse_overpass(d)
            n, lv, ht = store(c, b.town, rows, u, b.source, bbox)
        return dict(town=b.town, source=b.source, read=len(rows), skipped=skipped, stored=n, with_levels=lv, with_height=ht, attribution=ATTRIBUTION)

    @app.get('/api/buildings/summary')
    def buildings_summary(u=Depends(need('citizen'))):
        with Tx(u) as c:
            towns = c.execute("""SELECT town, count(*) buildings, count(levels) with_levels, count(height_m) with_height, max(retrieved_at)::date retrieved
                                 FROM cadastre.building GROUP BY town ORDER BY town""").fetchall()
        return dict(towns=towns, attribution=ATTRIBUTION)

    def parcel_geom(c, fid, on=None):
        m = PARCEL_RE.match(fid)
        if not m: raise HTTPException(404, 'not a parcel id')
        town = {v: k for k, v in TCODE.items()}[m.group(1)]
        v = c.execute("""SELECT g, ST_Area(ST_Transform(g, %s)) area FROM cadastre.la_spatialunit_version WHERE town = %s AND block = %s AND parcel_no = %s AND kind <> 'proposed'
                         AND valid_time @> %s::date AND upper_inf(recorded_time) ORDER BY version_id DESC LIMIT 1""",
                      [UTM[town], town, m.group(2), int(m.group(3)), on or dt.date.today().isoformat()]).fetchone()
        if not v: raise HTTPException(404, f'{fid} is not in force on {on or "today"}')
        return town, v

    def feature(r, on_parcel=None):
        lv = r['levels'] or r.get('overture_floors')
        h = float(r['height_m']) if r['height_m'] is not None else None
        oh = float(r['overture_height_m']) if r.get('overture_height_m') is not None else None
        raw = {int(k): float(v) for k, v in (r.get('heights') or {}).items()}
        ys = sorted(raw)
        # the yearly estimates are noisy: a 3-year running median is used for display, the year view and change
        hist = {y: round(sorted([raw[x] for x in ys if abs(x - y) <= 1])[len([x for x in ys if abs(x - y) <= 1]) // 2], 1) for y in ys}
        latest = hist[ys[-1]] if ys else None
        if h is not None: shown, basis = h, 'tagged height'
        elif lv: shown, basis = lv * STOREY_M, 'storeys × 3 m (assumed)'
        elif oh is not None: shown, basis = oh, 'Overture height'
        elif latest is not None and latest >= 2: shown, basis = latest, f'Google 2.5D estimate ({ys[-1]}, 3-year median)'
        else: shown, basis = STOREY_M, 'not known: 3 m assumed'
        growth = None
        if len(ys) >= 4:
            h0 = round((raw[ys[0]] + raw[ys[1]]) / 2, 1); h1 = round((raw[ys[-2]] + raw[ys[-1]]) / 2, 1)   # first two and last two years, averaged
            first = next((y for y in ys if hist[y] >= 2), None)          # first year a building of at least 2 m is seen
            growth = dict(from_year=f'{ys[0]}–{str(ys[1])[2:]}', from_m=h0, to_year=f'{ys[-2]}–{str(ys[-1])[2:]}', to_m=h1, rise_m=round(h1 - h0, 1),
                          appeared=first if first and first > ys[0] and h0 < 2 else None)
        return dict(type='Feature', geometry=r['gj'], properties=dict(
            building_id=r['building_id'], osm=r['source_id'] if r.get('source') in (None, 'osm') else None, overture=r.get('overture_id'), dataset=r.get('dataset') or 'OpenStreetMap',
            name=r['name'], building=r['building'], levels=lv, height_m=h if h is not None else oh, height_shown_m=round(shown, 1), height_basis=basis,
            heights=hist or None, heights_raw=raw or None, growth=growth, vertical_change=bool(growth and growth['from_m'] >= 2 and growth['rise_m'] >= VERTICAL_RISE_M and growth['to_m'] >= 4),
            new_since=growth['from_year'] if growth and growth['from_m'] < 2 and growth['to_m'] >= 2.5 else None,
            footprint_m2=round(r['m2'], 1), share_in_parcel=round(r['share'], 3) if r.get('share') is not None else None, on_parcel=on_parcel,
            also_on=[dict(parcel=x.split(':')[0], m2=int(x.split(':')[1])) for x in (r.get('spans') or [])] if on_parcel else None))

    @app.get('/api/parcels/{fid}/buildings')
    def parcel_buildings(fid: str, on: str | None = None, around_m: int = 0, u=Depends(need('citizen'))):
        """OpenStreetMap buildings on a parcel (more than half of the footprint inside it), and optionally those within around_m metres for 3D context."""
        around_m = max(0, min(around_m, 300))
        if not PARCEL_RE.match(fid): raise HTTPException(404, 'not a parcel id')
        empty = dict(type='FeatureCollection', features=[])
        with Tx(u) as c:
            try: town, v = parcel_geom(c, fid, on)
            except HTTPException:    # the parcel is not in force on that date: no buildings to place on it
                return dict(feature_id=fid, parcel_area_m2=None, on_parcel=empty, nearby=empty, note=NOTE)
            has_any = bool(c.execute('SELECT 1 FROM cadastre.building WHERE town = %s LIMIT 1', [town]).fetchone())
            if AUTO and not has_any and town not in running: start(town)
            rows = c.execute("""SELECT b.building_id, b.source_id, b.name, b.building, b.levels, b.height_m, ST_AsGeoJSON(b.g, 7)::json gj, """ + HCOLS + """,
                                       ST_Area(ST_Transform(b.g, %(utm)s)) m2,
                                       ST_Area(ST_Transform(ST_Intersection(b.g, %(pg)s), %(utm)s)) / NULLIF(ST_Area(ST_Transform(b.g, %(utm)s)), 0) share,
                                       ST_Area(ST_Transform(ST_Intersection(b.g, %(pg)s), %(utm)s)) / NULLIF(%(pa)s, 0) cover,
                                       (SELECT array_agg('P-' || %(code)s || '-' || v.block || '-' || v.parcel_no || ':' || round(ST_Area(ST_Transform(ST_Intersection(v.g, b.g), %(utm)s)))::int ORDER BY v.block, v.parcel_no)
                                          FROM cadastre.la_spatialunit_version v WHERE v.town = %(town)s AND v.kind <> 'proposed' AND upper_inf(v.recorded_time) AND v.valid_time @> %(on)s::date
                                            AND ST_Intersects(v.g, b.g) AND NOT ST_Equals(v.g, %(pg)s) AND ST_Area(ST_Transform(ST_Intersection(v.g, b.g), %(utm)s)) > 5) spans
                                FROM cadastre.building b
                                WHERE b.town = %(town)s AND ST_DWithin(ST_Transform(b.g, %(utm)s), ST_Transform(%(pg)s, %(utm)s), %(r)s)
                                ORDER BY share DESC NULLS LAST, m2 DESC LIMIT 400""", dict(utm=UTM[town], pg=v['g'], town=town, r=around_m, pa=v['area'], code=TCODE[town],
                                                                                     on=on or dt.date.today().isoformat())).fetchall()
        is_on = lambda r: (r['share'] or 0) > 0.5 or (r['cover'] or 0) > 0.5     # most of the building, or a building covering most of the parcel
        on_p = [feature(r, True) for r in rows if is_on(r)]
        near = [feature(r, False) for r in rows if not is_on(r)]
        return dict(feature_id=fid, parcel_area_m2=round(v['area'], 1), loading=AUTO and (not has_any or town in running), on_parcel=dict(type='FeatureCollection', features=on_p),
                    nearby=dict(type='FeatureCollection', features=near), note=NOTE)

    @app.get('/api/buildings/{bid}/sectional-draft')
    def sectional_draft(bid: int, fid: str, u=Depends(need('citizen'))):
        """A draft sectional plan made from a mapped building: one unit per storey, clipped to the parcel, unit factors in proportion
        to floor area and adding up to 10,000. Uses, unit divisions, common property and measured heights are for the surveyor to complete."""
        with Tx(u) as c:
            town, v = parcel_geom(c, fid)
            b = c.execute("""SELECT building_id, source_id, name, levels, height_m, ST_Multi(ST_CollectionExtract(ST_Intersection(g, %(pg)s), 3)) cg,
                                    ST_Area(ST_Transform(ST_Difference(g, %(pg)s), %(utm)s)) outside_m2 FROM cadastre.building WHERE building_id = %(id)s""",
                          dict(pg=v['g'], id=bid, utm=UTM[town])).fetchone()
            if not b: raise HTTPException(404, 'building not found')
            fp = c.execute('SELECT ST_AsGeoJSON(%(g)s::geometry, 8)::json gj, ST_Area(ST_Transform(%(g)s::geometry, %(utm)s)) m2', dict(g=b['cg'], utm=UTM[town])).fetchone()
        if not fp['m2'] or fp['m2'] < 10: raise HTTPException(409, 'the building hardly overlaps this parcel')
        levels = b['levels'] or (max(1, round(float(b['height_m']) / STOREY_M)) if b['height_m'] else 1)
        levels = min(levels, 60)
        area = round(fp['m2'], 1)
        # largest-remainder rounding so that the unit factors add up to exactly 10,000
        raw = [10000 / levels] * levels; fac = [int(x) for x in raw]
        for i in sorted(range(levels), key=lambda i: raw[i] - fac[i], reverse=True)[:10000 - sum(fac)]: fac[i] += 1
        feats = [dict(type='Feature', geometry=fp['gj'], properties=dict(
            label=f'Unit {i + 1}', unit_no=i + 1, kind='unit', level=i, z_floor=round(i * STOREY_M, 2), z_ceiling=round(i * STOREY_M + CEILING_M, 2),
            unit_factor=fac[i], floor_area_m2=area)) for i in range(levels)]
        return dict(type='FeatureCollection', crs=dict(type='name', properties=dict(name='urn:ogc:def:crs:EPSG::4326')), features=feats,
                    draft=dict(parcel=fid, building=b['source_id'], name=b['name'], levels=levels, outside_parcel_m2=round(b['outside_m2'], 1),
                               warning=(f"The mapped building extends {b['outside_m2']:,.0f} m² beyond {fid}. A sectional plan is drawn on one parcel: the parcels "
                                        'may need to be amalgamated first, or the footprint may be mapped inaccurately.') if b['outside_m2'] > 5 else None, levels_basis='tagged building:levels' if b['levels'] else
                               'from the tagged height' if b['height_m'] else 'not tagged: one storey assumed',
                               note=f'Draft from an OpenStreetMap footprint ({ATTRIBUTION}). One unit per storey, storeys of {STOREY_M:.0f} m with {CEILING_M} m ceilings assumed. '
                                    'Divide the floors into units, add the common property and exclusive use areas, state the uses, and replace the heights '
                                    'and outlines with measured ones before lodging.'))

    # ---------------- automatic loading, so that every user sees buildings without an administrator importing them ----------------
    SYSTEM = User(user_id=None, username='system', role='admin')
    running = set(); guard = threading.Lock()

    def auto_town(town):
        """Fetch a municipality tile by tile (each tile stored in its own transaction) unless it was loaded in the last 30 days.
        A PostgreSQL advisory lock keeps two workers from loading the same town at once."""
        with guard:
            if town in running: return
            running.add(town)
        try:
            with pool.connection() as lc:
                lc.row_factory = tuple_row
                if not lc.execute("SELECT pg_try_advisory_lock(hashtext('o3-osm-' || %s))", [town]).fetchone()[0]: return
                try:
                    with Tx(SYSTEM) as c:
                        done = c.execute("""SELECT 1 FROM cadastre.building_import WHERE town = %s AND source = 'overpass-auto' AND note LIKE 'complete%%'
                                            AND at > now() - interval '30 days'""", [town]).fetchone()
                        if done: return
                        e = c.execute("SELECT ST_YMin(e) s, ST_XMin(e) w, ST_YMax(e) n, ST_XMax(e) e FROM (SELECT ST_Extent(geom)::geometry e FROM gaz.feature WHERE feature_id = %s) x",
                                      [f'MUN-{TCODE[town]}']).fetchone()
                    if not e or e['s'] is None: return
                    tiles, y = [], e['s']
                    while y < e['n']:
                        x = e['w']
                        while x < e['e']:
                            tiles.append([round(y, 5), round(x, 5), round(min(y + TILE_DEG, e['n']), 5), round(min(x + TILE_DEG, e['e']), 5)]); x += TILE_DEG
                        y += TILE_DEG
                    total = failed = 0
                    log.warning('buildings: loading %s from OpenStreetMap in %d tiles', town, len(tiles))
                    for t in tiles:
                        try:
                            rows, _ = parse_overpass(overpass(t))
                            if rows:
                                with Tx(SYSTEM) as c: total += store(c, town, rows, SYSTEM, 'overpass-auto-tile', t)[0]
                        except Exception as ex:      # one tile failing does not stop the others; the next start tries again
                            failed += 1; log.warning('buildings: %s tile %s failed: %s', town, t, str(ex)[:200])
                        time.sleep(2)                # be gentle with the public Overpass servers
                    with Tx(SYSTEM) as c:
                        c.execute('INSERT INTO cadastre.building_import(town, source, buildings, note) VALUES (%s, %s, %s, %s)',
                                  [town, 'overpass-auto', total, ('complete' if not failed else f'partial: {failed} of {len(tiles)} tiles failed') + '. ' + ATTRIBUTION])
                    log.warning('buildings: %s loaded, %d buildings, %d tiles failed', town, total, failed)
                finally:
                    lc.execute("SELECT pg_advisory_unlock(hashtext('o3-osm-' || %s))", [town]); lc.commit()
        except Exception as ex:
            log.warning('buildings: automatic load of %s stopped: %s', town, str(ex)[:300])
        finally:
            with guard: running.discard(town)

    def start(town): threading.Thread(target=auto_town, args=(town,), daemon=True, name=f'osm-{town}').start()

    if AUTO:
        def first_load():
            time.sleep(float(os.environ.get('O3_OSM_DELAY_S', '60')))   # let the service answer its health check first
            for town in TCODE: auto_town(town)
        threading.Thread(target=first_load, daemon=True, name='osm-first-load').start()

    @app.get('/api/buildings/status')
    def buildings_status(u=Depends(need('citizen'))):
        with Tx(u) as c:
            towns = c.execute("""SELECT t.town, coalesce(b.n, 0) buildings, i.at last_load, i.note FROM unnest(%s::text[]) t(town)
                                 LEFT JOIN (SELECT town, count(*) n FROM cadastre.building GROUP BY town) b USING (town)
                                 LEFT JOIN LATERAL (SELECT at, note FROM cadastre.building_import WHERE town = t.town ORDER BY at DESC LIMIT 1) i ON true""", [list(TCODE)]).fetchall()
        return dict(towns=[dict(t, loading=t['town'] in running) for t in towns], automatic=AUTO, attribution=ATTRIBUTION)

    @app.get('/api/buildings')
    def buildings_bbox(bbox: str, limit: int = 3000, u=Depends(need('citizen'))):
        """Buildings in a map view (bbox = west,south,east,north in degrees) for the buildings layer and the map-wide 3D view."""
        try:
            w, s_, e, n = [float(x) for x in bbox.split(',')]
        except ValueError: raise HTTPException(422, 'bbox must be west,south,east,north')
        if not (-180 <= w < e <= 180 and -90 <= s_ < n <= 90): raise HTTPException(422, 'bbox is not valid')
        if (e - w) * (n - s_) > 0.01: raise HTTPException(413, 'zoom in: the view is too large for buildings')   # about 11 x 11 km
        limit = max(1, min(limit, 5000))
        with Tx(u) as c:
            rows = c.execute("""SELECT b.building_id, b.source_id, b.name, b.building, b.levels, b.height_m, b.town, ST_AsGeoJSON(b.g, 7)::json gj, """ + HCOLS + """,
                                       ST_Area(b.g::geography) m2
                                FROM cadastre.building b WHERE b.g && ST_MakeEnvelope(%s, %s, %s, %s, 4326)
                                ORDER BY ST_Area(b.g) DESC LIMIT %s""", [w, s_, e, n, limit + 1]).fetchall()
            towns = {r['town'] for r in rows}
            loading = [t for t in TCODE if t in running]
        more = len(rows) > limit
        return dict(type='FeatureCollection', features=[feature(r) for r in rows[:limit]], truncated=more, loading=loading, note=NOTE)

    @app.get('/api/buildings/vertical-change')
    def vertical_change(town: str = 'Nyeri', kind: str = 'rose', limit: int = 200, u=Depends(need('citizen'))):
        """Objective 2: buildings whose Google 2.5D height rose by a storey or more between the first and last year, with the parcel they stand on.
        A screen for review, not a measurement: the heights are model estimates from 10 m Sentinel-2 imagery."""
        if town not in TCODE: raise HTTPException(422, 'unknown town')
        if kind not in ('rose', 'new'): raise HTTPException(422, 'kind is rose (existing buildings that grew) or new (built since 2016-17)')
        limit = max(1, min(limit, 1000))
        cond = 'd.h0 >= 2 AND d.h1 - d.h0 >= %(rise)s AND d.h1 >= 4' if kind == 'rose' else 'd.h0 < 2 AND d.h1 >= 2.5'
        with Tx(u) as c:
            rows = c.execute(f"""WITH d AS (SELECT building_id, avg(height_m) FILTER (WHERE year IN (2016, 2017)) h0, avg(height_m) FILTER (WHERE year IN (2022, 2023)) h1
                                          FROM cadastre.building_height GROUP BY building_id)
                                 SELECT b.building_id, b.name, b.building, b.dataset, '2016–17' y0, round(d.h0, 1)::float h0, '2022–23' y1, round(d.h1, 1)::float h1,
                                        round((d.h1 - d.h0)::numeric, 1)::float rise, ST_Y(ST_PointOnSurface(b.g)) lat, ST_X(ST_PointOnSurface(b.g)) lon,
                                        (SELECT 'P-' || %(code)s || '-' || v.block || '-' || v.parcel_no FROM cadastre.la_spatialunit_version v WHERE v.town = %(town)s AND v.kind <> 'proposed'
                                           AND upper_inf(v.valid_time) AND upper_inf(v.recorded_time) AND ST_Intersects(v.g, ST_PointOnSurface(b.g)) LIMIT 1) parcel
                                 FROM d JOIN cadastre.building b USING (building_id)
                                 WHERE b.town = %(town)s AND """ + cond + """ ORDER BY rise DESC LIMIT %(lim)s""",
                             dict(code=TCODE[town], town=town, rise=VERTICAL_RISE_M, lim=limit)).fetchall()
            total = c.execute("""WITH d AS (SELECT building_id, avg(height_m) FILTER (WHERE year IN (2016, 2017)) h0, avg(height_m) FILTER (WHERE year IN (2022, 2023)) h1
                                  FROM cadastre.building_height GROUP BY building_id) SELECT count(*) n FROM d JOIN cadastre.building b USING (building_id) WHERE b.town = %(town)s AND """ + cond,
                              dict(town=town, rise=VERTICAL_RISE_M)).fetchone()['n']
        return dict(town=town, kind=kind, total=total, rise_m=VERTICAL_RISE_M, items=rows,
                    note='Google Open Buildings 2.5D Temporal heights (model estimates from Sentinel-2, about 4 m effective resolution). A rise is a screening signal '
                         'for review (new storeys may need building approval or a sectional plan), not a measured height.')
