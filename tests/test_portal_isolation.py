"""No-network regressions for study role limits and hash-verified startup optimization."""
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
import sys, unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from fastapi import HTTPException
from app.portal_registry import PortalRegistry,ROLE_ORDER
from app.pg_store import PgStore,artifact_hashes
from app.data import DataStore,DataError

class RoleRuntime:
    def __init__(self,role,enabled=True):self.role,self.enabled=role,enabled
    @contextmanager
    def connection(self):yield self
    def execute(self,sql,params):
        row={'username':'source_actor','role':self.role,'enabled':self.enabled} if 'SELECT username,role,enabled' in sql else None
        return SimpleNamespace(fetchone=lambda:row)

class RoleTests(unittest.TestCase):
    def registry(self,role,enabled=True):
        r=PortalRegistry(None);r.studies={'nyeri':SimpleNamespace(runtime=RoleRuntime(role,enabled))};return r
    def test_all_27_role_combinations_take_the_least_permission(self):
        for canonical in ROLE_ORDER:
            for source in ROLE_ORDER:
                for limit in ROLE_ORDER:
                    with self.subTest(canonical=canonical,source=source,limit=limit):
                        _,actor=self.registry(source).authorize(None,'nyeri',{'username':'canonical','role':canonical},{'actor_username':'source_actor','role_limit':limit})
                        self.assertEqual(actor['role'],min((canonical,source,limit),key=ROLE_ORDER.get));self.assertEqual(actor['username'],'source_actor')
    def test_disabled_actor_is_denied(self):
        with self.assertRaises(HTTPException) as e:self.registry('admin',False).authorize(None,'nyeri',{'username':'canonical','role':'admin'},{'actor_username':'source_actor','role_limit':'admin'})
        self.assertEqual(e.exception.status_code,403)
    def test_missing_grant_is_denied(self):
        with self.assertRaises(HTTPException) as e:self.registry('admin').authorize(None,'nyeri',{'username':'canonical','role':'admin'})
        self.assertEqual(e.exception.status_code,403)
    def test_unknown_study_is_not_fallback(self):
        with self.assertRaises(HTTPException) as e:self.registry('admin').authorize(None,'kisii',{'username':'canonical','role':'admin'})
        self.assertEqual(e.exception.status_code,404)

class SnapshotPool:
    def __init__(self,source):
        self.source=source;self.hashes=dict(source.hashes);self.artifacts=artifact_hashes(source);self.sql=[];self.counts=dict(source.manifest['counts'])
    @contextmanager
    def connection(self):yield self
    def execute(self,sql,params=None):
        self.sql.append(sql)
        if 'FROM pg_roles' in sql:row={'elevated':False,'schema_write':False,'prohibited_write':False}
        elif 'FROM research_data.datasets' in sql:row={'manifest':self.source.manifest,'source_hashes':self.hashes,'documents':{'artifact_hashes':self.artifacts,'methodology.json':self.source.methodology,'gazetteer.json':self.source.gazetteer,'evidence':{}}}
        elif 'PostGIS_Version' in sql:row={'version':'synthetic-unit-test'}
        elif 'count(*)' in sql:row={'n':self.counts['active_parcels' if '.parcels ' in sql else 'observations' if '.observations ' in sql else 'references']}
        else:raise AssertionError('Unexpected SQL in unit fixture')
        return SimpleNamespace(fetchone=lambda:row)

class OptimizedStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.source=DataStore(ROOT/'data')
    def test_projection_omits_large_documents_but_preserves_verified_local_evidence(self):
        pool=SnapshotPool(self.source);store=PgStore(pool,'fixture',self.source.root,verified_source=self.source)
        self.assertTrue(any("documents-'lineage.json'-'eo'" in sql for sql in pool.sql));self.assertEqual(store.lineage,self.source.lineage);self.assertEqual(store.eo(),self.source.eo())
    def test_changed_core_hash_is_rejected(self):
        pool=SnapshotPool(self.source);pool.hashes['lineage.json']='0'*64
        with self.assertRaises(DataError):PgStore(pool,'fixture',self.source.root,verified_source=self.source)
    def test_changed_artifact_hash_is_rejected(self):
        pool=SnapshotPool(self.source);pool.artifacts['eo/status.json']='0'*64
        with self.assertRaises(DataError):PgStore(pool,'fixture',self.source.root,verified_source=self.source)
    def test_counts_still_must_match_database(self):
        pool=SnapshotPool(self.source);pool.counts['active_parcels']+=1
        with self.assertRaises(DataError):PgStore(pool,'fixture',self.source.root,verified_source=self.source)

if __name__=='__main__':unittest.main()
