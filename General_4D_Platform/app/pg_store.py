"""PostGIS is the live spatial source. Source files remain immutable import evidence."""
import hashlib
import json
from pathlib import Path
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from app.data import ASSET_NAME, CORE_FILES, DataError, DataStore, checked_path


def artifact_hashes(source):
    paths={'eo/status.json','eo/layers.json','eo/parcel_signals.json','eo/run_provenance.json','evidence/summary.json','evidence/source_eo_adequacy.csv','reference_validation/validation_result.json','reference_validation/reference_review_template.csv'}
    for entry in source.eo()['status']['files']:
        name=entry if isinstance(entry,str) else next((entry[k] for k in ['filename','path','name'] if isinstance(entry.get(k),str)),None)
        if not name or not ASSET_NAME.fullmatch(name) or '..' in name:raise DataError('Unsafe EO artifact name in import manifest')
        checked_path(source.root/'eo',name)
        paths.add('eo/'+name)
    return {name:hashlib.sha256((source.root/name).read_bytes()).hexdigest() for name in sorted(paths)}


def dataset_identity(source):
    value = {'case': source.manifest['case_study'], 'hashes': source.hashes, 'artifact_hashes':artifact_hashes(source)}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def make_pool(dsn):
    # Small bounded pool for free-tier services. No connection strings in logs.
    return ConnectionPool(dsn, min_size=0, max_size=4, timeout=20, max_idle=60,
        kwargs={'row_factory': dict_row, 'prepare_threshold': None, 'connect_timeout': 15,
                'options': '-c statement_timeout=20000 -c lock_timeout=10000 -c idle_in_transaction_session_timeout=120000'},
        check=ConnectionPool.check_connection, open=False)


class PgStore:
    def __init__(self, pool, identity, data_dir, verified_source=None):
        self.pool, self.identity, self.root = pool, identity, Path(data_dir).resolve()
        if verified_source is not None and verified_source.root.resolve() != self.root:
            raise DataError('Verified source must use the same private artifact root')
        with pool.connection() as conn:
            privileges=conn.execute('''SELECT
                (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls) AS elevated,
                (has_schema_privilege(current_user,'research_data','CREATE') OR has_schema_privilege(current_user,'research_auth','CREATE')) AS schema_write,
                EXISTS(SELECT 1 FROM unnest(ARRAY['research_data.datasets','research_data.parcels','research_data.observations',
                    'research_data.reference_representations','research_data.gazetteer','research_data.processing_lineage','research_auth.users']) AS t(name)
                    WHERE has_table_privilege(current_user,t.name,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')) AS prohibited_write
                FROM pg_roles WHERE rolname=current_user''').fetchone()
            if not privileges or any(privileges.values()):raise DataError('Web database login is elevated or has prohibited permissions; use the restricted research_app role')
            # Do not retransmit multi-megabyte analytical/source JSON when an
            # independently hash-verified private artifact copy is already present.
            # Geometry, search, identities and review ledgers always remain in PostGIS.
            columns = "dataset_id,manifest,source_hashes,documents-'lineage.json'-'eo' AS documents" if verified_source is not None else '*'
            row = conn.execute(f'SELECT {columns} FROM research_data.datasets WHERE dataset_id=%s', (identity,)).fetchone()
            if not row: raise DataError('Dataset not imported; use the trusted PostgreSQL setup command')
            self.manifest, self.hashes = row['manifest'], row['source_hashes']
            # Comparison must not infer measurement units from a DB label alone.
            # The portal registry independently pins the private source to this identity.
            self.comparison_manifest_verified = (verified_source is not None
                                                and verified_source.manifest == self.manifest)
            self.documents = row['documents']
            expected_artifacts=self.documents.get('artifact_hashes',{})
            if not expected_artifacts:raise DataError('Imported artifact provenance is missing')
            for name,digest in expected_artifacts.items():
                candidate=self.root/name
                if candidate.is_symlink() or not candidate.resolve().is_relative_to(self.root) or hashlib.sha256(candidate.read_bytes()).hexdigest()!=digest:
                    raise DataError('An analytical artifact differs from its immutable database snapshot')
            if verified_source is not None:
                if verified_source.hashes != self.hashes:
                    raise DataError('Local source hashes differ from the imported snapshot')
                if artifact_hashes(verified_source) != expected_artifacts:
                    raise DataError('Local analytical artifact inventory differs from the imported snapshot')
                self.documents['lineage.json'] = verified_source.lineage
                self.documents['eo'] = verified_source.eo()
            self.methodology = self.documents['methodology.json']
            self.lineage = self.documents['lineage.json']
            self.gazetteer = self.documents['gazetteer.json']
            self.eo_documents = self.documents['eo']
            self.evidence = self.documents['evidence']
            version = conn.execute('SELECT PostGIS_Version() AS version').fetchone()['version']
            self.postgis_version = version
            actual = {}
            for table, label in [('parcels', 'active_parcels'), ('observations', 'observations'), ('reference_representations', 'references')]:
                actual[label] = conn.execute(f'SELECT count(*) AS n FROM research_data.{table} WHERE dataset_id=%s', (identity,)).fetchone()['n']
            for label in actual:
                if actual[label] != self.manifest['counts'][label]: raise DataError('PostGIS counts differ from imported manifest')
        # Check packaged assets correspond to the same immutable snapshot.
        for name, expected in self.hashes.items():
            if name not in CORE_FILES: raise DataError('Unknown imported source hash')
            if hashlib.sha256((self.root/name).read_bytes()).hexdigest() != expected:
                raise DataError('Packaged evidence and PostGIS snapshot differ; import a new snapshot')

    def map_data(self):
        with self.pool.connection() as conn:
            result = {}
            for table, key in [('parcels', 'parcels'), ('observations', 'observations')]:
                rows = conn.execute(f'SELECT uid,properties,ST_AsGeoJSON(geom,15)::jsonb AS geometry FROM research_data.{table} WHERE dataset_id=%s ORDER BY source_order', (self.identity,)).fetchall()
                result[key] = {'type': 'FeatureCollection', 'features': [{'type':'Feature', 'id':r['uid'], 'properties':r['properties'], 'geometry':r['geometry']} for r in rows]}
            return result

    def has_uid(self, uid):
        with self.pool.connection() as conn:
            return conn.execute('SELECT 1 FROM research_data.parcels WHERE dataset_id=%s AND uid=%s', (self.identity,uid)).fetchone() is not None

    def detail(self, uid):
        with self.pool.connection() as conn:
            row = conn.execute('SELECT uid,properties,ST_AsGeoJSON(geom,15)::jsonb AS geometry FROM research_data.parcels WHERE dataset_id=%s AND uid=%s', (self.identity,uid)).fetchone()
            if not row: return None
            observations = conn.execute("SELECT properties FROM research_data.observations WHERE dataset_id=%s AND properties->>'nearest_parcel_uid'=%s ORDER BY source_order", (self.identity,uid)).fetchall()
            history = conn.execute('SELECT source_event FROM research_data.processing_lineage WHERE dataset_id=%s AND uid=%s ORDER BY source_order', (self.identity,uid)).fetchall()
        return {'feature':{'type':'Feature','id':uid,'properties':row['properties'],'geometry':row['geometry']},
            'observations':[r['properties'] for r in observations],
            'eo_signal':self.eo_documents['parcel_signals']['by_uid'].get(uid), 'history':[r['source_event'] for r in history]}

    def search(self,q,status,sheet,bbox,limit,offset):
        conditions=['dataset_id=%s']; params=[self.identity]
        if q.strip():
            conditions.append('strpos(search_text,lower(%s))>0'); params.append(q.strip())
        if status:
            conditions.append("properties->>'record_status'=%s"); params.append(status)
        if sheet:
            conditions.append("lower(properties->>'map_sheet')=lower(%s)"); params.append(sheet.strip())
        if bbox:
            conditions.append('ST_Intersects(geom,ST_MakeEnvelope(%s,%s,%s,%s,4326))'); params.extend(bbox)
        where=' AND '.join(conditions)
        with self.pool.connection() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            n=conn.execute('SELECT count(*) AS n FROM research_data.parcels WHERE '+where,params).fetchone()['n']
            rows=conn.execute('SELECT properties FROM research_data.parcels WHERE '+where+' ORDER BY source_order LIMIT %s OFFSET %s',[*params,limit,offset]).fetchall()
        return {'total':n,'items':[r['properties'] for r in rows],'limit':limit,'offset':offset}

    def search_gazetteer(self,q):
        with self.pool.connection() as conn:
            rows=conn.execute('SELECT source_entity FROM research_data.gazetteer WHERE dataset_id=%s AND (%s=\'\' OR strpos(lower(source_entity::text),lower(%s))>0) ORDER BY source_order', (self.identity,q.strip(),q.strip())).fetchall()
        return {**self.gazetteer,'entities':[r['source_entity'] for r in rows]}

    def eo(self): return self.eo_documents
    # Assets are baked into the private image and served only by authenticated routes.
    # White-list/path checks reuse the file implementation, metadata comes from DB.
    eo_asset = DataStore.eo_asset
