"""Record actual saved EO execution provenance and integrity hashes, without signed access URLs."""
from pathlib import Path
from datetime import datetime,timezone
from importlib.metadata import version
import argparse,hashlib,json,sys


def record(data):
    out=data/'eo';status=json.loads((out/'status.json').read_text());selection=json.loads((out/'selection.json').read_text())
    model=json.loads((out/'model_metrics.json').read_text());grid=json.loads((out/'grid.json').read_text())
    if status['state']!='completed' or model['state']!='completed':raise ValueError('Only completed saved EO execution can be recorded')
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    files={p.name:sha(p) for p in sorted(out.iterdir()) if p.is_file() and p.name!='run_provenance.json' and not p.name.endswith('.tmp')}
    scene_count=len(list(out.glob('scene_*.npz')))
    if scene_count!=6:raise ValueError('Six acquisition checkpoints are required for this recorded two-epoch run')
    report={'recorded_at':datetime.now(timezone.utc).isoformat(),'case_study':json.loads((data/'manifest.json').read_text())['case_study'],
            'run_state':status['state'],'source_code_sha256':{name:sha(Path(__file__).parent/name) for name in ['eo_pipeline.py','model_rf.py']},
            'parent_input_sha256':grid['input_sha256'],'python':sys.version.split()[0],
            'package_versions':{name:version(name) for name in ['numpy','rasterio','scipy','scikit-learn','pyproj','pystac-client','planetary-computer']},
            'catalogue_retrieved_at':selection['retrieved_at'],'model_fitted_at':model['fitted_at'],
            'executed_cli_stages':['catalogue','acquire_six_scene_checkpoints','composite','signals','overlays','model'],
            'checkpoint_files':sorted(p.name for p in out.glob('scene_*.npz')),'output_sha256':files,
            'independent_cadastral_validation':False,'rtk_labels_used_for_model':False,
            'limitations':['This records actual EO/proxy-model execution, not a legal change history or independent survey accuracy.',
                           'WorldCover labels are proxy references and are not independent 2025 cadastral truth.',
                           'RTK reference, correspondence, dates and quality remain unconfirmed. Source discrepancy tolerances are unset.']}
    (out/'run_provenance.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'case_study':report['case_study'],'run_state':report['run_state'],'acquisition_checkpoints':scene_count,'hashed_outputs':len(files)}))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--data-dir',type=Path,required=True)
    record(parser.parse_args().data_dir)
