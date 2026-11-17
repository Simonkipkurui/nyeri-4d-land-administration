"""Kisii data/EO/API verification. Synthetic reviews exist only in disposable local runtimes."""
from pathlib import Path
import sys,json,hashlib,csv,tempfile,unittest,sqlite3,secrets,math
import numpy as np
import shapefile
from shapely.geometry import shape
from shapely import from_wkb,force_2d
ROOT=Path(__file__).resolve().parents[1];DATA=ROOT/'data';sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'pipeline'))
from app.data import DataStore
from app.config import Settings
from app.main import create_app
from validate_references import read_observations,validate


def read(name):return json.loads((DATA/name).read_text(encoding='utf-8'))


class KisiiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store=DataStore(DATA);cls.features=cls.store.features;cls.observations=cls.store.observations['features']

    def test_counts_and_projected_crs(self):
        self.assertEqual(self.store.manifest['case_study'],'Kisii');self.assertEqual(self.store.manifest['analysis_crs'],'EPSG:32736')
        self.assertEqual(len(self.features),1460);self.assertEqual(len(self.observations),333)
        self.assertEqual(len(self.store.gazetteer['entities']),8)

    def test_original_source_hashes(self):
        original=Path('/sessions/happy-elegant-planck/mnt/kisii shapefile-final edited')
        for record in self.store.manifest['provenance']:
            copied=ROOT/'gis/source_copies'/record['relative_path']
            self.assertEqual(hashlib.sha256(copied.read_bytes()).hexdigest(),record['sha256'])
            if original.is_dir():self.assertEqual(hashlib.sha256((original/record['relative_path']).read_bytes()).hexdigest(),record['sha256'])

    def test_original_attributes_and_source_geometry(self):
        readers={}
        with sqlite3.connect(ROOT/'gis/Kisii_Research.gpkg') as db:
            native={uid:(json.loads(p),from_wkb(blob[8:])) for uid,p,blob in db.execute('SELECT uid,properties,geom FROM source_parcels_z')}
        for feature in self.features:
            p=feature['properties'];path=ROOT/'gis/source_copies'/p['source']
            if p['source'] not in readers:readers[p['source']]=shapefile.Reader(str(path))
            reader=readers[p['source']]
            raw=reader.shapeRecord(int(p['source_fid']))
            self.assertEqual(p['source_attributes'],raw.record.as_dict())
            self.assertTrue(force_2d(native[p['uid']][1]).equals(shape(raw.shape.__geo_interface__)))
            self.assertTrue(native[p['uid']][1].has_z)
            self.assertIsNone(p['legal_parcel_id']);self.assertFalse(p['legal_boundary_type_verified'])

    def test_rtk_raw_values_and_unconfirmed_flags(self):
        path=ROOT/'gis/source_copies/objective2_outputs/data_processed/rtk_source_copy/KISII RAW DATA WGS 84.csv'
        with path.open(encoding='utf-8-sig',newline='') as handle:rows=list(csv.reader(handle))
        for feature,row in zip(self.observations,rows):
            p=feature['properties'];self.assertEqual(p['original_csv_values'],row)
            self.assertEqual(p['northing_m'],float(row[1]));self.assertEqual(p['easting_m'],float(row[2]));self.assertEqual(p['elevation_original'],float(row[3]))
            self.assertFalse(p['match_confirmed']);self.assertFalse(p['coordinate_reference_confirmed']);self.assertFalse(p['rtk_quality_confirmed'])
            self.assertIsNone(p['observation_date']);self.assertIsNone(p['vertical_datum'])

    def test_source_ids_and_topology_are_not_certified(self):
        self.assertEqual(sum(f['properties']['parcel_id'] is None for f in self.features),318)
        t=json.loads((ROOT/'gis/TOPOLOGY_SUMMARY.json').read_text())
        self.assertEqual(t['measurement_crs'],'EPSG:21036');self.assertEqual(t['overlap_pairs'],158);self.assertEqual(t['cross_sheet_overlap_pairs'],80)
        self.assertEqual(t['cross_sheet_shared_boundary_pairs'],0);self.assertEqual(t['geometry_repairs_applied'],0);self.assertIsNone(t['discrepancy_tolerance_m'])
        self.assertTrue(all(f['properties']['boundary_type']=='general' for f in self.features))

    def test_geopackage_integrity_and_layer_sizes(self):
        with sqlite3.connect(ROOT/'gis/Kisii_Research.gpkg') as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            for name,count in [('source_parcels_z',1460),('parcels_analysis',1460),('rtk_source_coordinates_z',333),('topology_overlap_candidates',158),('topology_void_candidates',29)]:
                self.assertEqual(db.execute('SELECT count(*) FROM '+name).fetchone()[0],count)

    def test_eo_checkpoint_and_signal_identity(self):
        status=read('eo/status.json');self.assertEqual(status['state'],'completed')
        self.assertEqual(len(read('eo/layers.json')['layers']),11)
        grid=read('eo/grid.json')
        for name,expected in grid['input_sha256'].items():self.assertEqual(hashlib.sha256((DATA/name).read_bytes()).hexdigest(),expected)
        signals=read('eo/parcel_signals.json')['by_uid'];self.assertEqual(set(signals),set(self.store.by_uid))
        counts={}
        for row in signals.values():counts[row['flag']]=counts.get(row['flag'],0)+1
        self.assertEqual(counts,{'no_threshold_exceedance':267,'eo_change_candidate':80,'insufficient_data':1113})

    def test_proxy_confusion_metrics_are_reproducible(self):
        m=read('eo/model_metrics.json');matrix=np.asarray(m['confusion_matrix'])
        self.assertEqual(int(matrix.sum()),3000)
        self.assertAlmostEqual(float(np.trace(matrix)/matrix.sum()),m['accuracy'])
        supported=[row['f1'] for row in m['per_class'].values() if row['support']>0]
        self.assertAlmostEqual(float(np.mean(supported)),m['macro_f1_supported_classes'])
        self.assertEqual(m['per_class']['40']['recall'],0);self.assertEqual(m['per_class']['60']['recall'],0)
        self.assertEqual(m['train_n'],9000);self.assertGreaterEqual(m['actual_sample_minimum_separation_m'],100)

    def test_evidence_summary_is_current(self):
        evidence=read('evidence/summary.json')
        for name,expected in evidence['source_hashes'].items():self.assertEqual(hashlib.sha256((DATA/name).read_bytes()).hexdigest(),expected)
        self.assertEqual(len(evidence['source_strata']),8)
        self.assertEqual(evidence['time_and_height']['with_legal_start_date'],0)
        self.assertEqual(evidence['time_and_height']['with_vertical_datum'],0)

    def test_reference_statistics_remain_blocked(self):
        result=validate(read_observations(DATA/'observations.geojson'),[])
        self.assertEqual(result['eligible_count'],0);self.assertEqual(result['excluded_count'],333);self.assertIsNone(result['metrics'])
        self.assertIsNone(result['pass_fail']);self.assertIsNone(self.store.manifest['discrepancy_tolerance_m'])

    def test_private_api_and_disposable_review(self):
        from fastapi.testclient import TestClient
        from app.runtime import RuntimeDB
        with tempfile.TemporaryDirectory() as td:
            settings=Settings(data_dir=DATA,runtime_dir=Path(td)/'runtime',web_dir=ROOT/'web',require_login=True)
            password=secrets.token_urlsafe(24);runtime=RuntimeDB(settings.runtime_for(self.store.identity),self.store.identity);runtime.initialize();runtime.create_user('testreviewer',password,'reviewer')
            with TestClient(create_app(settings),base_url='http://127.0.0.1') as client:
                self.assertEqual(client.get('/api/map').status_code,401)
                response=client.post('/api/login',json={'username':'testreviewer','password':password});self.assertEqual(response.status_code,200)
                csrf=response.json()['csrf_token'];headers={'X-CSRF-Token':csrf}
                mapping=client.get('/api/map').json();self.assertEqual(len(mapping['parcels']['features']),1460);self.assertEqual(len(mapping['observations']['features']),333)
                uid=self.features[0]['id'];self.assertEqual(client.get('/api/parcels',params={'q':uid}).json()['total'],1)
                self.assertEqual(len(client.get('/api/gazetteer').json()['entities']),8)
                self.assertEqual(client.get('/api/eo/assets/rgb_2020.png').status_code,200)
                self.assertIsNone(client.get('/api/evidence').json()['validation']['metrics'])
                body={'parcel_uid':uid,'request_type':'boundary_discrepancy','summary':'Synthetic local test only'}
                self.assertEqual(client.post('/api/requests',json=body).status_code,403)
                request=client.post('/api/requests',json=body,headers=headers);self.assertEqual(request.status_code,201)
                rid=request.json()['id'];self.assertEqual(client.get('/api/requests/'+rid).json()['request']['status'],'submitted')
                self.assertEqual(client.post('/api/logout',headers=headers).status_code,200)
                self.assertEqual(client.get('/api/map').status_code,401)


if __name__=='__main__':unittest.main(verbosity=2)
