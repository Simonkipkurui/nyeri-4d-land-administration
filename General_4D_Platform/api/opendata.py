"""Objective 3 addition 16 (December 2026): loads the free open data fetched by tools/open_data/fetch.py.

data/open/ holds, per study area, Overture Maps buildings with Google Open Buildings 2.5D Temporal heights (2016-2023) and a
Copernicus DEM GLO-30 grid. They are loaded once per new manifest when the service starts (one worker, advisory lock). The terrain
endpoint gives the 3D view the ground; the buildings endpoints (api/buildings.py) give heights and their history.
"""
import os, json, gzip, re, time, threading, logging, math
from fastapi import Depends, HTTPException
from psycopg.rows import tuple_row

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, 'data', 'open')
YEARS = range(2016, 2024)
GOOGLE = 'google-2.5d-temporal-v1'
log = logging.getLogger('o3.opendata')
ATTR = ('Buildings: Overture Maps Foundation (ODbL; includes © OpenStreetMap contributors, Google Open Buildings, Microsoft, Esri). '
        'Heights: Google Open Buildings 2.5D Temporal (CC BY 4.0). Ground: Copernicus DEM GLO-30 (© DLR e.V. 2010-2014 and © Airbus 2014-2018, '
        'provided under COPERNICUS by the European Union and ESA).')


def install(app, pool, Tx, current_user, need, audit, User):
    SYSTEM = User(user_id=None, username='system', role='admin')
    dem_cache = {}

    def manifest():
        p = os.path.join(DIR, 'manifest.json')
        return json.load(open(p)) if os.path.exists(p) else None

    def load_buildings(c, town, path):
        """Bulk load: COPY into a temporary table, then one set-based upsert of the buildings and one insert of their yearly heights."""
        d = json.load(gzip.open(path, 'rt'))
        c.execute("""CREATE TEMP TABLE IF NOT EXISTS od_stage (src text, sid text, name text, cls text, lv int, h numeric, g text, ds text, oid text, oh numeric, fl int, hs jsonb)
                     ON COMMIT DROP""")
        c.execute('TRUNCATE od_stage')
        n = 0
        with c.cursor().copy('COPY od_stage (src, sid, name, cls, lv, h, g, ds, oid, oh, fl, hs) FROM STDIN') as cp:
            for f in d.get('features', []):
                p = f.get('properties') or {}; geom = f.get('geometry') or {}
                if geom.get('type') not in ('Polygon', 'MultiPolygon'): continue
                m = re.match(r'^([wr])(\d+)', str(p.get('record_id') or '')) if p.get('dataset') == 'OpenStreetMap' else None
                src, sid = ('osm', ('way/' if m.group(1) == 'w' else 'relation/') + m.group(2)) if m else ('overture', str(p.get('id')))
                fl, hgt = p.get('num_floors'), p.get('height')
                hs = {str(y): p[f'h{y}'] for y in YEARS if p.get(f'h{y}') is not None}
                cp.write_row([src, sid, p.get('name'), (p.get('cls') or 'yes')[:40], int(fl) if src == 'osm' and fl else None, float(hgt) if src == 'osm' and hgt else None,
                              json.dumps(geom), p.get('dataset'), p.get('id'), float(hgt) if hgt else None, int(fl) if fl else None, json.dumps(hs) if hs else None])
                n += 1
        c.execute("""INSERT INTO cadastre.building(town, source, source_id, name, building, levels, height_m, g, dataset, overture_id, overture_height_m, overture_floors, retrieved_at)
                     SELECT DISTINCT ON (src, sid) %s, src, sid, name, cls, lv, h, x.g, ds, oid, oh, fl, now()
                     FROM od_stage, LATERAL (SELECT ST_Multi(ST_CollectionExtract(ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(od_stage.g), 4326)), 3)) g) x
                     WHERE NOT ST_IsEmpty(x.g)
                     ON CONFLICT (source, source_id) DO UPDATE SET dataset = EXCLUDED.dataset, overture_id = EXCLUDED.overture_id,
                       overture_height_m = EXCLUDED.overture_height_m, overture_floors = EXCLUDED.overture_floors,
                       g = CASE WHEN cadastre.building.source = 'overture' THEN EXCLUDED.g ELSE cadastre.building.g END""", [town])
        c.execute("""DELETE FROM cadastre.building_height h USING cadastre.building b, od_stage s
                     WHERE h.building_id = b.building_id AND h.source = %s AND b.source = s.src AND b.source_id = s.sid""", [GOOGLE])
        hn = c.execute("""INSERT INTO cadastre.building_height(building_id, year, height_m, source)
                          SELECT DISTINCT ON (b.building_id, e.key::int) b.building_id, e.key::int, e.value::text::numeric, %s
                          FROM od_stage s JOIN cadastre.building b ON b.source = s.src AND b.source_id = s.sid, jsonb_each(s.hs) e
                          WHERE s.hs IS NOT NULL""", [GOOGLE]).rowcount
        return n, hn

    def load_dem(c, town, path):
        d = json.load(gzip.open(path, 'rt'))
        flat = [v for row in d['values'] for v in row]
        w, s, e, n = d['bbox']
        c.execute("""INSERT INTO cadastre.dem_grid(town, west, south, east, north, nx, ny, heights, source) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                     ON CONFLICT (town) DO UPDATE SET west=EXCLUDED.west, south=EXCLUDED.south, east=EXCLUDED.east, north=EXCLUDED.north, nx=EXCLUDED.nx,
                       ny=EXCLUDED.ny, heights=EXCLUDED.heights, source=EXCLUDED.source, loaded_at=now()""",
                  [town, w, s, e, n, d['nx'], d['ny'], flat, 'Copernicus DEM GLO-30 Public'])
        dem_cache.pop(town, None)
        return d['nx'] * d['ny']

    def load_all():
        m = manifest()
        if not m: return
        try:
            with pool.connection() as lc:
                lc.row_factory = tuple_row
                if not lc.execute("SELECT pg_try_advisory_lock(hashtext('o3-open-data'))").fetchone()[0]: return
                try:
                    with Tx(SYSTEM) as c:
                        if c.execute("SELECT 1 FROM cadastre.building_import WHERE source = 'open-data' AND note LIKE %s", [f"{m['generated']}%"]).fetchone(): return
                    summary = {}
                    for town in ('Nyeri', 'Kisii', 'Kitale'):
                        b, dm = os.path.join(DIR, f'buildings_{town}.geojson.gz'), os.path.join(DIR, f'dem_{town}.json.gz')
                        with Tx(SYSTEM) as c:
                            if os.path.exists(b): summary[f'{town}_buildings'], summary[f'{town}_with_heights'] = load_buildings(c, town, b)
                            if os.path.exists(dm): summary[f'{town}_dem_cells'] = load_dem(c, town, dm)
                        log.warning('open data: %s loaded %s', town, {k: v for k, v in summary.items() if k.startswith(town)})
                    with Tx(SYSTEM) as c:
                        c.execute("INSERT INTO cadastre.building_import(town, source, buildings, note) VALUES ('Nyeri', 'open-data', %s, %s)",
                                  [sum(v for k, v in summary.items() if k.endswith('_buildings')), f"{m['generated']} {json.dumps(summary)} {ATTR}"])
                        audit(c, SYSTEM, 'opendata.load', 'building', m['generated'], summary)
                finally:
                    lc.execute("SELECT pg_advisory_unlock(hashtext('o3-open-data'))"); lc.commit()
        except Exception as ex:
            log.warning('open data: load stopped: %s', str(ex)[:300])

    if os.environ.get('O3_OPEN_DATA', '1') == '1':
        def later():
            time.sleep(float(os.environ.get('O3_OPEN_DATA_DELAY_S', '20'))); load_all()
        threading.Thread(target=later, daemon=True, name='open-data').start()

    def grid(c, town):
        if town not in dem_cache:
            r = c.execute('SELECT west, south, east, north, nx, ny, heights FROM cadastre.dem_grid WHERE town = %s', [town]).fetchone()
            dem_cache[town] = r and dict(r, heights=[float(h) for h in r['heights']])
        return dem_cache[town]

    def sample(gd, lon, lat):
        """Bilinear height at lon/lat; outside the grid the nearest edge value, so that the ground does not drop away at the edges."""
        fx = (lon - gd['west']) / (gd['east'] - gd['west']) * gd['nx'] - 0.5
        fy = (gd['north'] - lat) / (gd['north'] - gd['south']) * gd['ny'] - 0.5
        fx = min(max(fx, 0), gd['nx'] - 1.0); fy = min(max(fy, 0), gd['ny'] - 1.0)
        x0, y0 = int(fx), int(fy); x1, y1 = min(x0 + 1, gd['nx'] - 1), min(y0 + 1, gd['ny'] - 1); dx, dy = fx - x0, fy - y0
        H = gd['heights']; at = lambda x, y: H[y * gd['nx'] + x]
        return (at(x0, y0) * (1 - dx) + at(x1, y0) * dx) * (1 - dy) + (at(x0, y1) * (1 - dx) + at(x1, y1) * dx) * dy

    @app.get('/api/terrain')
    def terrain(bbox: str, n: int = 96, u=Depends(need('citizen'))):
        """Ground heights on an n x n grid over bbox (west,south,east,north), rows from the north, from the Copernicus DEM of the study area."""
        try: w, s, e, nn = [float(x) for x in bbox.split(',')]
        except ValueError: raise HTTPException(422, 'bbox must be west,south,east,north')
        n = max(8, min(n, 160))
        with Tx(u) as c:
            town = c.execute("""SELECT town FROM cadastre.dem_grid WHERE ST_Intersects(ST_MakeEnvelope(west, south, east, north, 4326), ST_MakeEnvelope(%s,%s,%s,%s,4326))
                                ORDER BY ST_Area(ST_Intersection(ST_MakeEnvelope(west, south, east, north, 4326), ST_MakeEnvelope(%s,%s,%s,%s,4326))) DESC LIMIT 1""",
                             [w, s, e, nn, w, s, e, nn]).fetchone()
            if not town: return dict(available=False, note='No elevation data has been loaded for this area yet.')
            gd = grid(c, town['town'])
        hs = [round(sample(gd, w + (e - w) * (i + 0.5) / n, nn - (nn - s) * (j + 0.5) / n), 1) for j in range(n) for i in range(n)]
        return dict(available=True, town=town['town'], bbox=[w, s, e, nn], nx=n, ny=n, heights=hs, min=min(hs), max=max(hs),
                    note='Copernicus DEM GLO-30, a surface model (it includes buildings and trees); metres above EGM2008. ' + ATTR.split('Ground: ')[1])

    @app.get('/api/opendata/status')
    def opendata_status(u=Depends(need('citizen'))):
        m = manifest()
        with Tx(u) as c:
            last = c.execute("SELECT at, note FROM cadastre.building_import WHERE source = 'open-data' ORDER BY at DESC LIMIT 1").fetchone()
            counts = c.execute("""SELECT town, count(*) buildings, count(*) FILTER (WHERE source = 'overture') from_overture,
                                         count(*) FILTER (WHERE EXISTS (SELECT 1 FROM cadastre.building_height h WHERE h.building_id = b.building_id)) with_height_history
                                  FROM cadastre.building b GROUP BY town ORDER BY town""").fetchall()
            dem = c.execute('SELECT town, nx, ny, loaded_at FROM cadastre.dem_grid ORDER BY town').fetchall()
        return dict(manifest=m and dict(generated=m['generated'], areas=m.get('areas'), steps={k: v.get('ok') for k, v in m.get('steps', {}).items()}),
                    loaded=last and dict(at=last['at'], note=last['note'][:300]), buildings=counts, dem=dem, attribution=ATTR)
