"""GeoNames adapter: live API when a username and network access are available, otherwise the gazetteer's offline cache."""
import os, json, urllib.request, urllib.error
def lookup(conn, geonameid, timeout=4):
    user = os.environ.get('GEONAMES_USERNAME')
    if user:
        try:
            with urllib.request.urlopen(f'http://api.geonames.org/getJSON?geonameId={int(geonameid)}&username={user}', timeout=timeout) as r:
                d = json.load(r); d['_source'] = 'geonames live API'; return d
        except Exception as e:
            err = str(e)
    else:
        err = 'GEONAMES_USERNAME not set'
    row = conn.execute("""SELECT feature_id, preferred_name, class, ST_X(pt), ST_Y(pt), parent_id FROM gaz.feature WHERE (external_ids->>'geonames')::bigint = %s LIMIT 1""", [int(geonameid)]).fetchone()
    if not row: return dict(geonameId=int(geonameid), _source='offline cache', found=False, live_error=err)
    return dict(geonameId=int(geonameid), name=row[1], feature_id=row[0], fcl=row[2], lng=row[3], lat=row[4], parent=row[5], _source='offline cache (gazetteer)', live_error=err)
