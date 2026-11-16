"""Trusted PostgreSQL operator CLI. No credentials in command arguments or output."""
from pathlib import Path
import argparse, getpass, hashlib, json, os, sys, warnings
if __package__ in {None, ''}: sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from app.data import DataStore
from app.pg_store import artifact_hashes, dataset_identity, make_pool
from app.pg_runtime import PgRuntime
ROOT=Path(__file__).resolve().parents[1]


def prompt(label):
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        return getpass.getpass(label)


def import_snapshot(conn, data_dir):
    source=DataStore(data_dir); identity=dataset_identity(source)
    docs={name:json.loads((data_dir/name).read_text(encoding='utf-8')) for name in ['methodology.json','lineage.json','gazetteer.json']}
    docs['artifact_hashes']=artifact_hashes(source)
    docs['eo']=source.eo()
    summary=json.loads((data_dir/'evidence/summary.json').read_text(encoding='utf-8'))
    validation=json.loads((data_dir/'reference_validation/validation_result.json').read_text(encoding='utf-8'))
    needed={'manifest.json','parcels.geojson','observations.geojson','lineage.json','eo/parcel_signals.json','eo/status.json'}
    if set(summary.get('source_hashes',{}))!=needed: raise ValueError('Evidence provenance is incomplete')
    for name,expected in summary['source_hashes'].items():
        if hashlib.sha256((data_dir/name).read_bytes()).hexdigest()!=expected: raise ValueError('Stale evidence summary')
    if validation.get('input_observations_sha256')!=source.hashes['observations.geojson']: raise ValueError('Stale validation')
    docs['evidence']={'summary':summary,'validation':validation,'stale_inputs':[],
        'files':['summary.json','source_eo_adequacy.csv','reference_review_template.csv','validation_result.json']}
    with conn.transaction():
        conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('nyeri-import:'+identity,))
        existing=conn.execute('SELECT source_hashes FROM research_data.datasets WHERE dataset_id=%s',(identity,)).fetchone()
        if existing:
            if existing['source_hashes']!=source.hashes: raise ValueError('Existing snapshot identity conflict')
            return identity,False
        conn.execute('INSERT INTO research_data.datasets(dataset_id,case_study,manifest,source_hashes,documents) VALUES (%s,%s,%s,%s,%s)',
            (identity,source.manifest['case_study'],Jsonb(source.manifest),Jsonb(source.hashes),Jsonb(docs)))
        for table,collection in [('parcels',source.parcels),('observations',source.observations),('reference_representations',source.references)]:
            rows=[]
            for order,f in enumerate(collection['features']):
                base=(identity,f['id'],Jsonb(f['properties']),json.dumps(f['geometry']),order)
                if table=='parcels':base+=(' '.join(str(f['properties'].get(k) or '') for k in ['uid','parcel_id','registration_area','map_sheet','source','original_name','parent_id']).lower(),)
                rows.append(base)
            query=f'INSERT INTO research_data.{table}(dataset_id,uid,properties,geom,source_order'+(',search_text' if table=='parcels' else '')+') VALUES (%s,%s,%s,ST_SetSRID(ST_GeomFromGeoJSON(%s),4326),%s'+(',%s' if table=='parcels' else '')+')'
            with conn.cursor() as c:c.executemany(query,rows)
        with conn.cursor() as c:
            c.executemany('INSERT INTO research_data.gazetteer(dataset_id,entity_id,source_entity,source_order) VALUES (%s,%s,%s,%s)',[(identity,e['id'],Jsonb(e),i) for i,e in enumerate(source.gazetteer['entities'])])
            c.executemany('INSERT INTO research_data.processing_lineage(dataset_id,event_id,uid,source_event,source_order) VALUES (%s,%s,%s,%s,%s)',[(identity,e['event_id'],e['uid'],Jsonb(e),i) for i,e in enumerate(source.lineage['events'])])
    return identity,True


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['migrate','import','create-user','create-app-role','check'])
    p.add_argument('--data-dir',type=Path,default=ROOT/'data');p.add_argument('--username');p.add_argument('--role',choices=['viewer','reviewer','admin'],default='reviewer')
    args=p.parse_args();dsn=os.getenv('DATABASE_ADMIN_URL')
    if not dsn:raise ValueError('Set DATABASE_ADMIN_URL privately in this terminal; never paste it in chat or commit it')
    if args.command=='migrate':
        with psycopg.connect(dsn,autocommit=True,prepare_threshold=None) as conn:
            for name in ['postgis_schema.sql','pg_spatial.sql','pg_auth.sql']:
                conn.execute((ROOT/'deploy'/name).read_text(encoding='utf-8'))
        print('PostGIS spatial and PostgreSQL authentication/review schemas migrated. No accounts were created.');return
    if args.command=='create-app-role':
        password=prompt('New research_app DATABASE password (hidden, at least 20 characters): ')
        if len(password)<20:raise ValueError('Database password must be at least 20 characters')
        with psycopg.connect(dsn,autocommit=True,prepare_threshold=None) as conn:
            # psycopg.sql.Literal escapes the operator-provided password; not printed.
            from psycopg import sql
            if conn.execute("SELECT 1 FROM pg_roles WHERE rolname='research_app'").fetchone():raise ValueError('research_app already exists; rotate its password with your database administration tools')
            conn.execute(sql.SQL('CREATE ROLE research_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD {}').format(sql.Literal(password)))
            conn.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO research_app').format(sql.Identifier(conn.info.dbname)))
            for name in ['pg_spatial.sql','pg_auth.sql']:conn.execute((ROOT/'deploy'/name).read_text(encoding='utf-8'))
        del password;print('Created least-privilege research_app database login. Use that role only in the web service DATABASE_URL.');return
    with psycopg.connect(dsn,row_factory=dict_row,autocommit=True,prepare_threshold=None) as conn:
        if args.command=='import':
            identity,created=import_snapshot(conn,args.data_dir.resolve());print(json.dumps({'dataset_id':identity,'imported':created,'source_files_modified':False}));return
    source=DataStore(args.data_dir.resolve());identity=dataset_identity(source);pool=make_pool(dsn);pool.open()
    try:
        db=PgRuntime(pool,identity);db.initialize()
        if args.command=='create-user':
            if not args.username:raise ValueError('--username is required')
            password=prompt('Application passphrase (12–256 characters, hidden): ');confirmation=prompt('Confirm passphrase (hidden): ')
            if password!=confirmation:raise ValueError('Passphrases do not match')
            db.create_user(args.username,password,args.role);del password,confirmation;print('Created application user; no credential was printed.')
        else:print(json.dumps({'dataset_id':identity,'checks':db.check()},indent=2))
    finally:pool.close()


if __name__=='__main__':
    try:main()
    except KeyboardInterrupt:raise SystemExit(1)
    except Exception as exc:
        # Driver exceptions may contain DB hostnames; print the class, not secret-bearing details.
        print(f'Operator command failed ({type(exc).__name__}). Check secure environment settings, database permissions and setup order.',file=sys.stderr);raise SystemExit(1)
