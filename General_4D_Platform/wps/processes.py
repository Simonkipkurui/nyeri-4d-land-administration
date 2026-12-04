"""OGC WPS 1.0.0 processes for the 4D cadastral test platform (served with PyWPS)."""
import json, sys, os, psycopg
# PyWPS reads os.environ case-insensitively; drop duplicate upper-case copies (e.g. HTTPS_PROXY and https_proxy)
for _k in list(os.environ):
    if _k != _k.lower() and _k.lower() in os.environ: del os.environ[_k]
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'api'))
from pywps import Process, LiteralInput, LiteralOutput, ComplexOutput, Format
from geocoder import reverse as rev
DSN = os.environ.get('PLATFORM_DSN', 'host=localhost dbname=cadastre user=web_app password=web_app_pw')
GJ = Format('application/geo+json', extension='.geojson')

class AsOfSnapshot(Process):
    def __init__(self):
        super().__init__(self._h, identifier='asof_snapshot', title='Cadastre valid on a date, as recorded on a date',
            abstract='Returns the parcels of a town that were in force on the valid date according to the records as they stood on the known date (bitemporal query).',
            inputs=[LiteralInput('town', 'Town', data_type='string', allowed_values=['Nyeri', 'Kisii', 'Kitale']),
                    LiteralInput('valid_date', 'Valid date (legal effect)', data_type='date'), LiteralInput('known_date', 'Known date (recorded time)', data_type='date')],
            outputs=[LiteralOutput('count', 'Number of parcels', data_type='integer'), LiteralOutput('area_ha', 'Total area (ha)', data_type='float'),
                     ComplexOutput('parcels', 'Parcels', supported_formats=[GJ])], store_supported=True, status_supported=True)
    def _h(self, request, response):
        t = request.inputs['town'][0].data; v = request.inputs['valid_date'][0].data; k = request.inputs['known_date'][0].data
        with psycopg.connect(DSN) as c:
            n, a, fc = c.execute("""SELECT count(*), round(sum(ST_Area(g::geography))::numeric / 1e4, 2),
                json_build_object('type','FeatureCollection','features', coalesce(json_agg(json_build_object('type','Feature','properties', json_build_object('block', block, 'parcel_no', parcel_no, 'kind', kind),
                'geometry', ST_AsGeoJSON(ST_SimplifyPreserveTopology(g, 0.000005), 7)::json)), '[]'::json))
                FROM cadastre.parcels_asof(%s, %s, %s::date + 1)""", [t, v, k]).fetchone()
        response.outputs['count'].data = n; response.outputs['area_ha'].data = float(a or 0); response.outputs['parcels'].data = json.dumps(fc)
        return response

class ReverseGeocode(Process):
    def __init__(self):
        super().__init__(self._h, identifier='reverse_geocode', title='Reverse geocode a point',
            abstract='Returns the parcel valid on a date at a point and its administrative and registration hierarchy from the gazetteer.',
            inputs=[LiteralInput('lon', 'Longitude', data_type='float'), LiteralInput('lat', 'Latitude', data_type='float'), LiteralInput('date', 'Date', data_type='date', min_occurs=0)],
            outputs=[ComplexOutput('result', 'Hierarchy', supported_formats=[Format('application/json')])])
    def _h(self, request, response):
        d = request.inputs['date'][0].data if 'date' in request.inputs else None
        with psycopg.connect(DSN) as c: r = rev(c, request.inputs['lon'][0].data, request.inputs['lat'][0].data, d)
        response.outputs['result'].data = json.dumps(r, default=str); return response

class ParcelLineage(Process):
    def __init__(self):
        super().__init__(self._h, identifier='parcel_lineage', title='Lineage of a parcel',
            abstract='Ancestors and descendants of a parcel through the registered subdivisions and amalgamations (gazetteer successor_of relations).',
            inputs=[LiteralInput('feature_id', 'Parcel feature identifier, e.g. P-KT-Gatua-463', data_type='string')],
            outputs=[LiteralOutput('ancestors', 'Number of ancestors', data_type='integer'), LiteralOutput('descendants', 'Number of descendants', data_type='integer'),
                     ComplexOutput('lineage', 'Lineage', supported_formats=[Format('application/json')])])
    def _h(self, request, response):
        fid = request.inputs['feature_id'][0].data
        with psycopg.connect(DSN) as c:
            anc = c.execute("""WITH RECURSIVE a AS (SELECT b AS id, 1 AS gen, ARRAY[a] AS path FROM gaz.relation WHERE rel = 'successor_of' AND a = %s
                UNION ALL SELECT r.b, a.gen + 1, path || r.a FROM gaz.relation r JOIN a ON r.a = a.id WHERE r.rel = 'successor_of' AND NOT r.b = ANY(path) AND a.gen < 30)
                SELECT id, min(gen) FROM a GROUP BY id ORDER BY 2, 1""", [fid]).fetchall()
            des = c.execute("""WITH RECURSIVE d AS (SELECT a AS id, 1 AS gen, ARRAY[b] AS path FROM gaz.relation WHERE rel = 'successor_of' AND b = %s
                UNION ALL SELECT r.a, d.gen + 1, path || r.b FROM gaz.relation r JOIN d ON r.b = d.id WHERE r.rel = 'successor_of' AND NOT r.a = ANY(path) AND d.gen < 30)
                SELECT id, min(gen) FROM d GROUP BY id ORDER BY 2, 1""", [fid]).fetchall()
        response.outputs['ancestors'].data = len(anc); response.outputs['descendants'].data = len(des)
        response.outputs['lineage'].data = json.dumps(dict(feature_id=fid, ancestors=[dict(id=i, generation=g) for i, g in anc], descendants=[dict(id=i, generation=g) for i, g in des]))
        return response

class BoundaryDistance(Process):
    def __init__(self):
        super().__init__(self._h, identifier='boundary_distance', title='Distance from a surveyed point to the nearest RIM boundary',
            abstract='Field-checking tool: distance in metres from a point (e.g. an RTK observation) to the nearest current parcel boundary on the digitised RIM.',
            inputs=[LiteralInput('lon', 'Longitude', data_type='float'), LiteralInput('lat', 'Latitude', data_type='float')],
            outputs=[LiteralOutput('distance_m', 'Distance (m)', data_type='float'), LiteralOutput('parcel', 'Nearest parcel', data_type='string')])
    def _h(self, request, response):
        x, y = request.inputs['lon'][0].data, request.inputs['lat'][0].data
        with psycopg.connect(DSN) as c:
            r = c.execute("""SELECT town || '/' || block || '/' || parcel_no, ST_Distance(ST_Boundary(g)::geography, ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography)
                FROM cadastre.la_spatialunit_version WHERE kind = 'mapped' AND upper_inf(valid_time) AND upper_inf(recorded_time)
                ORDER BY g <-> ST_SetSRID(ST_MakePoint(%s,%s),4326) LIMIT 1""", [x, y, x, y]).fetchone()
        response.outputs['distance_m'].data = round(float(r[1]), 3); response.outputs['parcel'].data = r[0]; return response

class ChangeSummary(Process):
    def __init__(self):
        super().__init__(self._h, identifier='change_summary', title='Registration processes and parcel changes between two dates',
            abstract='Counts the registration processes (subdivision, amalgamation, creation, replacement, resurvey) registered in a town between two dates, '
                     'and the parcels that came into or went out of legal existence in the period (current belief).',
            inputs=[LiteralInput('town', 'Town', data_type='string', allowed_values=['Nyeri', 'Kisii', 'Kitale']),
                    LiteralInput('date_from', 'From (exclusive)', data_type='date'), LiteralInput('date_to', 'To (inclusive)', data_type='date')],
            outputs=[LiteralOutput('created', 'Parcels created', data_type='integer'), LiteralOutput('retired', 'Parcels retired', data_type='integer'),
                     ComplexOutput('summary', 'Summary by process type and year', supported_formats=[Format('application/json')])])
    def _h(self, request, response):
        t = request.inputs['town'][0].data; a = request.inputs['date_from'][0].data; b = request.inputs['date_to'][0].data
        with psycopg.connect(DSN) as c:
            created, retired = c.execute("""SELECT count(*) FILTER (WHERE lower(valid_time) > %(a)s AND lower(valid_time) <= %(b)s),
                                                   count(*) FILTER (WHERE upper(valid_time) > %(a)s AND upper(valid_time) <= %(b)s)
                FROM cadastre.la_spatialunit_version WHERE town=%(t)s AND kind <> 'proposed' AND upper_inf(recorded_time) AND NOT isempty(valid_time)""", dict(t=t, a=a, b=b)).fetchone()
            rows = c.execute("""SELECT "geometryProcessType", extract(year FROM "registerDate")::int, count(*) FROM ladm.ke_registrationprocess
                WHERE town=%(t)s AND "registerDate" > %(a)s AND "registerDate" <= %(b)s GROUP BY 1, 2 ORDER BY 2, 1""", dict(t=t, a=a, b=b)).fetchall()
        response.outputs['created'].data = created; response.outputs['retired'].data = retired
        response.outputs['summary'].data = json.dumps(dict(town=t, date_from=str(a), date_to=str(b), created=created, retired=retired,
                                                           processes=[dict(type=k, year=y, count=n) for k, y, n in rows]))
        return response

PROCESSES = [AsOfSnapshot(), ReverseGeocode(), ParcelLineage(), BoundaryDistance(), ChangeSummary()]
