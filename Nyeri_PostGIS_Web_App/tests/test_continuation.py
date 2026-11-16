"""New continuation tests. Synthetic confirmations are tests only, never production data."""
from pathlib import Path
import csv, importlib.util, json, math, sys, tempfile
import pytest
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT/'pipeline'/f'{name}.py')
    obj = importlib.util.module_from_spec(spec); spec.loader.exec_module(obj); return obj
V = module('validate_references'); S = module('summarize_evidence')
OBS = V.read_observations(ROOT/'data/observations.geojson')


def complete_row():
    uid, p = next(iter(OBS.items()))
    row = {key: 'Synthetic test evidence only' for key in V.FIELDS}
    row.update(observation_uid=uid, observed_easting_m=str(p['easting_m']), observed_northing_m=str(p['northing_m']),
        reference_easting_m=str(p['easting_m']-3), reference_northing_m=str(p['northing_m']-4),
        confirmed_role='boundary_corner', reference_crs='EPSG:32737', observation_crs_confirmed='EPSG:32737',
        observation_date='2025-01-01', reviewed_on='2025-02-01')
    row.update({key: 'true' for key in V.CONFIRMATIONS}); return row


def test_baseline_blocks_without_evidence():
    result = V.validate(OBS, [])
    assert result['state'] == 'blocked' and result['metrics'] is None
    assert result['excluded_count'] == 598 and result['tolerance_m'] is None


def test_residual_arithmetic_synthetic_only():
    result = V.validate(OBS, [complete_row()])
    assert result['metrics']['rmse_horizontal_m'] == pytest.approx(5)
    assert result['metrics']['bias_easting_m'] == pytest.approx(3)
    assert result['eligible_count'] == 1 and result['excluded_count'] == 597


@pytest.mark.parametrize('field', V.CONFIRMATIONS + V.EVIDENCE + ['reference_id', 'reference_crs', 'observation_crs_confirmed', 'observation_date', 'reviewed_on'])
def test_each_required_evidence_gate(field):
    row = complete_row(); row[field] = ''
    assert V.validate(OBS, [row])['metrics'] is None


@pytest.mark.parametrize('value', ['NaN', 'Infinity', '-Infinity', '', 'not a number'])
def test_nonfinite_reference_rejected(value):
    row = complete_row(); row['reference_easting_m'] = value
    assert V.validate(OBS, [row])['metrics'] is None


def test_changed_original_rejected():
    row = complete_row(); row['observed_easting_m'] = '0'
    assert V.validate(OBS, [row])['metrics'] is None


def test_unknown_and_duplicate_uid_rejected():
    row = complete_row()
    with pytest.raises(ValueError): V.validate(OBS, [row, row])
    row['observation_uid'] = 'not-an-observation'
    with pytest.raises(ValueError): V.validate(OBS, [row])


def test_template_remains_unconfirmed(tmp_path):
    p = tmp_path/'template.csv'; V.template(OBS, p)
    with p.open(encoding='utf-8-sig') as f: rows = list(csv.DictReader(f))
    assert len(rows) == 598 and all(not row['match_confirmed'] for row in rows)
    assert V.validate(OBS, rows)['metrics'] is None


def test_stratified_counts_and_time():
    summary, rows = S.build(ROOT/'data')
    assert len(rows) == 16 and sum(x['representations'] for x in rows) == 3088
    assert sum(x['insufficient_data'] for x in rows) == 1927
    assert all(x['representations'] == x['eo_change_candidate']+x['no_threshold_exceedance']+x['insufficient_data'] for x in rows)
    assert summary['time_and_height']['with_legal_start_date'] == 0
    assert summary['time_and_height']['with_vertical_datum'] == 0


def test_artifact_changes_create_a_new_snapshot(tmp_path):
    from types import SimpleNamespace
    from app.pg_store import dataset_identity,artifact_hashes
    paths=['eo/status.json','eo/layers.json','eo/parcel_signals.json','eo/run_provenance.json','eo/ndvi_change.png','evidence/summary.json','evidence/source_eo_adequacy.csv','reference_validation/validation_result.json','reference_validation/reference_review_template.csv']
    for name in paths:
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('Synthetic fixture')
    source=SimpleNamespace(root=tmp_path,manifest={'case_study':'Synthetic fixture'},hashes={},eo=lambda:{'status':{'files':['ndvi_change.png']}})
    baseline=dataset_identity(source)
    for name in paths:
        path=tmp_path/name;path.write_text('Changed synthetic artifact')
        assert dataset_identity(source)!=baseline
        path.write_text('Synthetic fixture')


def test_evidence_api_and_downloads(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.config import Settings
    settings = Settings(data_dir=ROOT/'data', runtime_dir=tmp_path/'runtime', web_dir=ROOT/'web')
    with TestClient(create_app(settings), base_url='http://127.0.0.1') as client:
        result = client.get('/api/evidence'); assert result.status_code == 200
        assert result.json()['stale_inputs'] == []
        assert result.json()['validation']['metrics'] is None
        for filename in result.json()['files']:
            r = client.get('/api/evidence/files/'+filename)
            assert r.status_code == 200 and 'attachment' in r.headers['content-disposition']
        assert client.get('/api/evidence/files/not-allowed.json').status_code == 404
        assert client.get('/api/evidence/files/main.py').status_code == 404
