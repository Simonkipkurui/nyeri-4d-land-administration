"""Extensions drawn from international practice:
- registration-process (transaction) queries over a period, after the TR_RegistrationProcess class of the Turkish 4D model
- change summaries between two dates (journey-through-time style comparison)
- OGC API - Features endpoint with the standard `datetime` parameter for valid time and a `recorded` parameter for
  transaction time, serving INSPIRE Cadastral Parcels and Geographical Names property names
- Linked Places Format (World Historical Gazetteer / Pelagios) export of gazetteer records
- parcel watch list and notifications
"""
import json, re, datetime as dt
from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

ISO = re.compile(r'^\d{4}-\d{2}-\d{2}$')
TOWN = {'Nyeri', 'Kisii', 'Kitale'}
LPF_CONTEXT = 'https://raw.githubusercontent.com/LinkedPasts/linked-places/master/linkedplaces-context-v1.1.jsonld'
FCLASS = {'country': 'A', 'province': 'A', 'county': 'A', 'constituency': 'A', 'ward': 'A', 'municipality': 'A', 'registration_section': 'A',
          'registration_block': 'A', 'rim_sheet': 'L', 'parcel': 'L', 'populated_place': 'P'}

def _date(v, name):
    if v is None or v == '..': return None
    if not ISO.match(v): raise HTTPException(422, f'{name} must be YYYY-MM-DD')
    return v

def _datetime(v):
    """OGC API datetime: instant, closed interval a/b, or half-bounded ../b, a/.. (date part used)."""
    if not v: return None, None, False
    v = v.replace('T00:00:00Z', '')
    if '/' in v:
        a, b = v.split('/', 1)
        return _date(a[:10] if a != '..' else a, 'datetime'), _date(b[:10] if b != '..' else b, 'datetime'), True
    return _date(v[:10], 'datetime'), None, False

def _bbox(v):
    if not v: return None
    try:
        b = [float(x) for x in v.split(',')]
        assert len(b) == 4 and b[0] <= b[2] and b[1] <= b[3]
        return b
    except Exception: raise HTTPException(422, 'bbox must be minx,miny,maxx,maxy')

def install(app, pool, Tx, current_user, need, audit, User):

    def base(request: Request): return str(request.base_url).rstrip('/')

    # ---------------- registration processes ----------------
    @app.get('/api/transactions')
    def transactions(town: str | None = None, block: str | None = None, type: str | None = Query(None, alias='type'),
                     date_from: str | None = Query(None, alias='from'), date_to: str | None = Query(None, alias='to'),
                     parcel: int | None = None, limit: int = Query(200, le=2000)):
        """Registration processes (subdivision, amalgamation, creation, replacement, resurvey) in a period."""
        if town and town not in TOWN: raise HTTPException(422, 'unknown town')
        a, b = _date(date_from, 'from'), _date(date_to, 'to')
        sql = """SELECT "processID", town, block, "geometryProcessType", "registerWording", parents, children, "registerDate", "recordedDate", sheet, entry
                 FROM ladm.ke_registrationprocess WHERE (%(t)s::text IS NULL OR town = %(t)s) AND (%(b)s::text IS NULL OR block = %(b)s)
                 AND (%(ty)s::text IS NULL OR "geometryProcessType" = %(ty)s) AND (%(a)s::date IS NULL OR "registerDate" >= %(a)s::date)
                 AND (%(z)s::date IS NULL OR "registerDate" <= %(z)s::date) AND (%(p)s::int IS NULL OR %(p)s = ANY(parents) OR %(p)s = ANY(children))
                 ORDER BY "registerDate" NULLS LAST, "processID" """
        args = dict(t=town, b=block, ty=type, a=a, z=b, p=parcel)
        with pool.connection() as c:
            c.row_factory = __import__('psycopg').rows.dict_row
            rows = c.execute(sql, args).fetchall()
        by_type = {}
        for r in rows: by_type[r['geometryProcessType']] = by_type.get(r['geometryProcessType'], 0) + 1
        return dict(count=len(rows), by_type=by_type, parcels_created=sum(len(r['children'] or []) for r in rows),
                    parcels_retired=sum(len(r['parents'] or []) for r in rows if r['registerWording'] in ('subdivision', 'amalgamation', 'replacement')),
                    items=[{k: (str(v) if isinstance(v, dt.date) else v) for k, v in r.items()} for r in rows[:limit]])

    @app.get('/api/changes')
    def changes(town: str, date_from: str = Query(..., alias='from'), date_to: str = Query(..., alias='to')):
        """Parcels that came into or went out of legal existence between two valid dates (current belief)."""
        if town not in TOWN: raise HTTPException(422, 'unknown town')
        a, b = _date(date_from, 'from'), _date(date_to, 'to')
        if a >= b: raise HTTPException(422, 'from must be before to')
        with pool.connection() as c:
            r = c.execute("""WITH v AS (SELECT * FROM cadastre.la_spatialunit_version WHERE town=%(t)s AND kind <> 'proposed' AND upper_inf(recorded_time))
              SELECT (SELECT count(DISTINCT (block, parcel_no)) FROM v WHERE lower(valid_time) > %(a)s::date AND lower(valid_time) <= %(b)s::date
                        AND NOT EXISTS (SELECT 1 FROM v w WHERE w.block=v.block AND w.parcel_no=v.parcel_no AND w.valid_time @> %(a)s::date)),
                     (SELECT count(DISTINCT (block, parcel_no)) FROM v WHERE upper(valid_time) > %(a)s::date AND upper(valid_time) <= %(b)s::date
                        AND NOT EXISTS (SELECT 1 FROM v w WHERE w.block=v.block AND w.parcel_no=v.parcel_no AND w.valid_time @> %(b)s::date)),
                     (SELECT count(*) FROM v WHERE valid_time @> %(a)s::date), (SELECT count(*) FROM v WHERE valid_time @> %(b)s::date)""",
                          dict(t=town, a=a, b=b)).fetchone()
        return dict(town=town, date_from=a, date_to=b, created=r[0], retired=r[1], parcels_at_from=r[2], parcels_at_to=r[3])

    # ---------------- OGC API - Features (bitemporal) ----------------
    COLL = {
        'cadastralparcels': dict(title='Cadastral parcels, 4D (INSPIRE CP names; datetime = valid time, recorded = transaction time)',
                                 table='inspire.cp_cadastralparcel', id='version_id', vt=('"validFrom"', '"validTo"'), geom='geometry',
                                 props=['inspireId_localId', 'inspireId_versionId', 'inspireId_namespace', 'label', 'nationalCadastralReference', 'areaValue',
                                        'validFrom', 'validTo', 'beginLifespanVersion', 'endLifespanVersion', 'zoning', 'town', 'kind']),
        'cadastralzoning': dict(title='Cadastral zoning: registration sections and blocks', table='inspire.cp_cadastralzoning', id='"inspireId_localId"', vt=None,
                                geom='geometry', props=['inspireId_localId', 'label', 'level', 'levelName', 'upperLevelUnit']),
        'namedplaces': dict(title='Gazetteer named places (INSPIRE GN), excluding parcels', table='inspire.gn_namedplace', id='"inspireId_localId"',
                            vt=('"validFrom"', '"validTo"'), geom='geometry', props=['inspireId_localId', 'localType', 'name', 'validFrom', 'validTo', 'status']),
    }

    def coll_doc(cid, b):
        m = COLL[cid]
        with pool.connection() as c:
            ext = c.execute(f"SELECT ST_XMin(e), ST_YMin(e), ST_XMax(e), ST_YMax(e) FROM (SELECT ST_Extent({m['geom']}) e FROM {m['table']}) x").fetchone()
            tmin = c.execute(f"SELECT min({m['vt'][0]}) FROM {m['table']}").fetchone()[0] if m['vt'] else None
        d = dict(id=cid, title=m['title'], itemType='feature', crs=['http://www.opengis.net/def/crs/OGC/1.3/CRS84'],
                 extent=dict(spatial=dict(bbox=[[round(x, 6) for x in ext]], crs='http://www.opengis.net/def/crs/OGC/1.3/CRS84')),
                 links=[dict(href=f'{b}/oapi/collections/{cid}/items', rel='items', type='application/geo+json', title='Items'),
                        dict(href=f'{b}/oapi/collections/{cid}', rel='self', type='application/json')])
        if m['vt']: d['extent']['temporal'] = dict(interval=[[str(tmin) + 'T00:00:00Z' if tmin else None, None]], trs='http://www.opengis.net/def/uom/ISO-8601/0/Gregorian')
        return d

    @app.get('/oapi')
    def oapi_landing(request: Request):
        b = base(request)
        return dict(title='4D Cadastral Test Platform - OGC API Features', description='Bitemporal parcels, cadastral zoning and gazetteer named places',
                    links=[dict(href=f'{b}/oapi', rel='self', type='application/json', title='This document'),
                           dict(href=f'{b}/openapi.json', rel='service-desc', type='application/vnd.oai.openapi+json;version=3.0', title='API definition'),
                           dict(href=f'{b}/docs', rel='service-doc', type='text/html', title='API documentation'),
                           dict(href=f'{b}/oapi/conformance', rel='conformance', type='application/json', title='Conformance'),
                           dict(href=f'{b}/oapi/collections', rel='data', type='application/json', title='Collections')])

    @app.get('/oapi/conformance')
    def oapi_conf():
        return dict(conformsTo=['http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/core', 'http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/geojson',
                                'http://www.opengis.net/spec/ogcapi-features-1/1.0/conf/oas30'])

    @app.get('/oapi/collections')
    def oapi_colls(request: Request):
        b = base(request)
        return dict(links=[dict(href=f'{b}/oapi/collections', rel='self', type='application/json')], collections=[coll_doc(c, b) for c in COLL])

    @app.get('/oapi/collections/{cid}')
    def oapi_coll(cid: str, request: Request):
        if cid not in COLL: raise HTTPException(404, 'no such collection')
        return coll_doc(cid, base(request))

    def _where(m, bbox, datetime, recorded, town):
        w, args = ['TRUE'], {}
        if bbox: w.append(f"{m['geom']} && ST_MakeEnvelope(%(x0)s, %(y0)s, %(x1)s, %(y1)s, 4326)"); args.update(x0=bbox[0], y0=bbox[1], x1=bbox[2], y1=bbox[3])
        a, z, interval = _datetime(datetime)
        if m['vt'] and (a or z):
            vf, vt = m['vt']
            if interval:   # versions whose validity overlaps the interval
                w.append(f"daterange({vf}, {vt}, '[)') && daterange(%(a)s::date, (%(z)s::date + 1), '[)')"); args.update(a=a, z=z)
            else:          # versions valid at the instant
                w.append(f"daterange({vf}, {vt}, '[)') @> %(a)s::date"); args.update(a=a)
        if 'beginLifespanVersion' in m['props']:
            if recorded != 'all':
                r = _date(recorded, 'recorded') if recorded else None
                if r: w.append('tstzrange("beginLifespanVersion", "endLifespanVersion") @> (%(r)s::date + 1)::timestamptz'); args['r'] = r
                else: w.append('"endLifespanVersion" IS NULL')
            if town:
                if town not in TOWN: raise HTTPException(422, 'unknown town')
                w.append('town = %(town)s'); args['town'] = town
        return ' AND '.join(w), args

    def _feature(m, row, cid, b):
        props = {k: (v.isoformat() if isinstance(v, (dt.date, dt.datetime)) else (float(v) if hasattr(v, 'as_integer_ratio') and not isinstance(v, (int, float)) else v))
                 for k, v in zip(m['props'], row[2:])}
        return dict(type='Feature', id=row[0], geometry=json.loads(row[1]) if row[1] else None, properties=props,
                    links=[dict(href=f'{b}/oapi/collections/{cid}/items/{row[0]}', rel='self', type='application/geo+json')])

    @app.get('/oapi/collections/{cid}/items')
    def oapi_items(cid: str, request: Request, bbox: str | None = None, datetime: str | None = None, recorded: str | None = None,
                   town: str | None = None, limit: int = Query(100, ge=1, le=5000), offset: int = Query(0, ge=0)):
        if cid not in COLL: raise HTTPException(404, 'no such collection')
        m = COLL[cid]; b = base(request)
        where, args = _where(m, _bbox(bbox), datetime, recorded, town)
        cols = ', '.join(f'"{p}"' for p in m['props'])
        with pool.connection() as c:
            n = c.execute(f"SELECT count(*) FROM {m['table']} WHERE {where}", args).fetchone()[0]
            rows = c.execute(f"SELECT {m['id']}, ST_AsGeoJSON({m['geom']}, 7), {cols} FROM {m['table']} WHERE {where} ORDER BY 1 LIMIT %(lim)s OFFSET %(off)s",
                             dict(args, lim=limit, off=offset)).fetchall()
        q = {k: v for k, v in dict(bbox=bbox, datetime=datetime, recorded=recorded, town=town, limit=limit).items() if v is not None}
        qs = lambda o: '&'.join(f'{k}={v}' for k, v in dict(q, offset=o).items())
        links = [dict(href=f'{b}/oapi/collections/{cid}/items?{qs(offset)}', rel='self', type='application/geo+json')]
        if offset + len(rows) < n: links.append(dict(href=f'{b}/oapi/collections/{cid}/items?{qs(offset + limit)}', rel='next', type='application/geo+json'))
        if offset > 0: links.append(dict(href=f'{b}/oapi/collections/{cid}/items?{qs(max(0, offset - limit))}', rel='prev', type='application/geo+json'))
        body = dict(type='FeatureCollection', features=[_feature(m, r, cid, b) for r in rows], numberMatched=n, numberReturned=len(rows),
                    timeStamp=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), links=links)
        return JSONResponse(body, media_type='application/geo+json')

    @app.get('/oapi/collections/{cid}/items/{fid}')
    def oapi_item(cid: str, fid: str, request: Request):
        if cid not in COLL: raise HTTPException(404, 'no such collection')
        m = COLL[cid]; cols = ', '.join(f'"{p}"' for p in m['props'])
        with pool.connection() as c:
            r = c.execute(f"SELECT {m['id']}, ST_AsGeoJSON({m['geom']}, 7), {cols} FROM {m['table']} WHERE {m['id']}::text = %s", [fid]).fetchone()
        if not r: raise HTTPException(404, 'no such feature')
        return JSONResponse(_feature(m, r, cid, base(request)), media_type='application/geo+json')

    # ---------------- Linked Places Format ----------------
    def lpf_records(c, ids, b):
        uri = lambda fid: f'{b}/api/gazetteer/feature/{fid}'
        span = lambda lo, hi: ({'timespans': [{k: {'in': str(v)} for k, v in (('start', lo), ('end', hi)) if v}]} if (lo or hi) else None)
        F = c.execute("""SELECT f.feature_id, f.class, f.preferred_name, f.status, lower(f.valid_time), upper(f.valid_time), f.external_ids,
                                ST_AsGeoJSON(coalesce(f.pt, ST_PointOnSurface(f.geom)), 6), f.attrs, s.title, s.url
                         FROM gaz.feature f LEFT JOIN gaz.source s ON s.source_id = f.source_id WHERE f.feature_id = ANY(%s)""", [ids]).fetchall()
        N, R = {}, {}
        for fid, name, lang, nt, lo, hi, st, su in c.execute("""SELECT n.feature_id, n.name, n.lang, n.name_type, lower(n.valid_time), upper(n.valid_time), s.title, s.url
                                                              FROM gaz.name n LEFT JOIN gaz.source s ON s.source_id = n.source_id WHERE n.feature_id = ANY(%s)""", [ids]).fetchall():
            d = {'toponym': name, 'lang': (lang or 'en')[:2] if (lang or 'en') != 'eng' else 'en'}
            if st: d['citations'] = [dict({'label': st}, **({'@id': su} if su else {}))]
            if span(lo, hi): d['when'] = span(lo, hi)
            N.setdefault(fid, []).append(d)
        for a, bb, rel, lo, hi, lab in c.execute("""SELECT r.a, r.b, r.rel, lower(r.valid_time), upper(r.valid_time), t.preferred_name
                                                 FROM gaz.relation r JOIN gaz.feature t ON t.feature_id = r.b WHERE r.a = ANY(%s) AND r.rel IN ('part_of', 'successor_of', 'located_in')""", [ids]).fetchall():
            d = {'relationType': 'gvp:broaderPartitive' if rel == 'part_of' else 'gvp:tgn3000_related_to', 'relationTo': uri(bb),
                 'label': {'part_of': 'part of ', 'successor_of': 'successor of ', 'located_in': 'located in '}[rel] + lab}
            if span(lo, hi): d['when'] = span(lo, hi)
            R.setdefault(a, []).append(d)
        out = []
        for fid, cls, title, status, lo, hi, ext, gj, attrs, stitle, surl in F:
            links = []
            if ext and ext.get('geonames'): links.append({'type': 'closeMatch', 'identifier': f"http://www.geonames.org/{ext['geonames']}/"})
            if ext and ext.get('wikidata'): links.append({'type': 'closeMatch', 'identifier': f"http://www.wikidata.org/entity/{ext['wikidata']}"})
            rec = {'@id': uri(fid), 'type': 'Feature', 'properties': {'title': title, 'ccodes': ['KE'], 'fclasses': [FCLASS.get(cls, 'L')], 'status': status},
                   'types': [{'identifier': f'{b}/api/gazetteer/classes#{cls}', 'label': cls.replace('_', ' ')}],
                   'names': N.get(fid, []), 'relations': R.get(fid, []), 'links': links,
                   'geometry': ({'type': 'GeometryCollection', 'geometries': [dict(json.loads(gj), **({'when': span(lo, hi)} if span(lo, hi) else {}),
                                 **({'citations': [{'label': stitle}]} if stitle else {}))]} if gj else None)}
            if span(lo, hi): rec['when'] = span(lo, hi)
            if attrs and attrs.get('note'): rec['descriptions'] = [{'value': attrs['note'], 'lang': 'en'}]
            out.append(rec)
        return out

    @app.get('/api/gazetteer/feature/{fid}/lpf')
    def lpf_one(fid: str, request: Request):
        with pool.connection() as c:
            recs = lpf_records(c, [fid], base(request))
        if not recs: raise HTTPException(404, 'feature not found')
        return JSONResponse({'type': 'FeatureCollection', '@context': LPF_CONTEXT, 'features': recs}, media_type='application/ld+json')

    @app.get('/api/gazetteer/lpf')
    def lpf_many(request: Request, cls: str | None = None, town: str | None = None, limit: int = Query(500, le=10000), offset: int = 0):
        with pool.connection() as c:
            ids = [r[0] for r in c.execute("""SELECT feature_id FROM gaz.feature WHERE (%(c)s::text IS NULL OR class = %(c)s) AND (%(t)s::text IS NULL OR town = %(t)s)
                                            ORDER BY feature_id LIMIT %(l)s OFFSET %(o)s""", dict(c=cls, t=town, l=limit, o=offset)).fetchall()]
            recs = lpf_records(c, ids, base(request))
        return JSONResponse({'type': 'FeatureCollection', '@context': LPF_CONTEXT, 'features': recs}, media_type='application/ld+json')

    @app.get('/api/gazetteer/classes')
    def classes():
        with pool.connection() as c:
            return [dict(code=a, label=b, rank=r, branch=br) for a, b, r, br in c.execute('SELECT code, label, rank, branch FROM gaz.feature_class ORDER BY rank').fetchall()]

    # ---------------- watch and notifications ----------------
    @app.post('/api/watch/{fid}', status_code=201)
    def watch(fid: str, u=Depends(need('citizen'))):
        with Tx(u) as c:
            if not c.execute('SELECT 1 FROM gaz.feature WHERE feature_id=%s', [fid]).fetchone(): raise HTTPException(404, 'feature not found')
            c.execute('INSERT INTO app.watch(user_id, feature_id) VALUES (%s,%s) ON CONFLICT DO NOTHING', [u.user_id, fid])
            audit(c, u, 'watch.add', 'feature', fid)
        return dict(watching=fid)

    @app.delete('/api/watch/{fid}')
    def unwatch(fid: str, u=Depends(need('citizen'))):
        with Tx(u) as c:
            c.execute('DELETE FROM app.watch WHERE user_id=%s AND feature_id=%s', [u.user_id, fid]); audit(c, u, 'watch.remove', 'feature', fid)
        return dict(removed=fid)

    @app.get('/api/watch')
    def watch_list(u=Depends(need('citizen'))):
        with Tx(u) as c:
            return c.execute('SELECT w.feature_id, f.preferred_name, w.created FROM app.watch w JOIN gaz.feature f USING (feature_id) ORDER BY w.created DESC').fetchall()

    @app.get('/api/notifications')
    def notifications(unread: bool = False, u=Depends(need('citizen'))):
        with Tx(u) as c:
            rows = c.execute('SELECT notification_id, feature_id, kind, message, ref, created, read_at FROM app.notification WHERE (NOT %s OR read_at IS NULL) ORDER BY created DESC LIMIT 200', [unread]).fetchall()
            n = c.execute('SELECT count(*) n FROM app.notification WHERE read_at IS NULL').fetchone()['n']
        return dict(unread=n, items=rows)

    @app.post('/api/notifications/{nid}/read')
    def notif_read(nid: int, u=Depends(need('citizen'))):
        with Tx(u) as c:
            r = c.execute('UPDATE app.notification SET read_at=now() WHERE notification_id=%s AND read_at IS NULL RETURNING notification_id', [nid]).fetchone()
        if not r: raise HTTPException(404, 'notification not found')
        return dict(read=nid)
