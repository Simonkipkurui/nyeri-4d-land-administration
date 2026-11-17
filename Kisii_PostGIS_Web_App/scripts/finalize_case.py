"""Finalize case evidence only after actual EO execution; do not alter source geometries or raw observations."""
from pathlib import Path
from datetime import datetime,timezone
import json,sys,hashlib
ROOT=Path(__file__).resolve().parents[1];DATA=ROOT/'data'
sys.path.insert(0,str(ROOT/'pipeline'))
from summarize_evidence import build


def write(path,obj):path.write_text(json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')


def main():
    status=json.loads((DATA/'eo/status.json').read_text());model=json.loads((DATA/'eo/model_metrics.json').read_text())
    if status['state']!='completed' or model['state']!='completed':raise ValueError('EO/model has not completed')
    topology=json.loads((ROOT/'gis/TOPOLOGY_SUMMARY.json').read_text());topology['measurement_crs']='EPSG:21036'
    write(ROOT/'gis/TOPOLOGY_SUMMARY.json',topology)
    methods=json.loads((DATA/'methodology.json').read_text())
    for stage in methods['stages']:
        if stage['id']=='eo':
            stage.update(state='implemented',description='Six actual Sentinel-2 scenes support two harmonised, masked Kisii composites, NDVI screening and eleven geographic overlays.',
                         next_action='Review acquisition-date/seasonal limitations and the strong small-parcel spatial-support limitation.')
        elif stage['id']=='model':
            stage.update(state='partial',description='RF fitted with 9,000 training and 3,000 spatial holdout samples against WorldCover2020 proxy labels; independent/2025 cadastral validation unavailable.',
                         next_action='Seek independent and temporally appropriate labels; do not equate overall proxy agreement with survey accuracy.')
            stage['limitations']=['Tree cover dominates holdout support. Macro-F1 is low, with zero cropland/bare-class recall. RF probabilities are not calibrated.']
        elif stage['id']=='platform':stage.update(state='partial',description='Private map/API/review core adapted to the independent Kisii dataset; hosted verification still pending.')
    methods['notes'].append('EO/RF execution is genuine, but the source fabric, RTK reference, vertical and legal-temporal evidence remain unvalidated.')
    write(DATA/'methodology.json',methods)
    lineage=json.loads((DATA/'lineage.json').read_text())
    identifier='EO_KISII_2020_2025_EXECUTED'
    if not any(e['event_id']==identifier for e in lineage['events']):
        lineage['events'].append({'event_id':identifier,'uid':'KS_CASE','event_type':'eo_proxy_model_executed','recorded_at':datetime.now(timezone.utc).isoformat(),
            'valid_from':None,'valid_to':None,'description':'Actual dated EO processing and land-cover proxy model executed; not a legal boundary-change event.',
            'evidence_ref':'data/eo/run_provenance.json','not_legal_event':True})
    write(DATA/'lineage.json',lineage)
    summary,rows=build(DATA)
    summary['interpretation'].extend([
        'General boundary classification is explicit user confirmation, not independently authenticated registry evidence.',
        'Topology metrics are in native EPSG:21036; area/perimeter for EO analysis are in EPSG:32736. Both are retained.',
        'Of 1,460 representations, 1,113 have insufficient parcel-scale EO support; most are too small for nine valid 10m pixels. This is not simply cloud coverage.',
        'Overall RF proxy agreement is dominated by tree-cover samples; macro-F1 and minority-class recall must be considered.',
        'NDVI threshold-exceedance and probability-screened RF differences use different pixel populations and are not verified conversions.'])
    write(DATA/'evidence/summary.json',summary)
    import csv
    with (DATA/'evidence/source_eo_adequacy.csv').open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    checks=json.loads((DATA/'data_checks.json').read_text());checks['topology']=topology
    checks['outputs_sha256']={name:hashlib.sha256((DATA/name).read_bytes()).hexdigest() for name in checks['outputs_sha256']}
    checks['eo_completed']=True;checks['independent_accuracy_validated']=False
    write(DATA/'data_checks.json',checks)
    print(json.dumps({'case_study':'Kisii','eo_state':status['state'],'proxy_agreement':model['accuracy'],'proxy_macro_f1':model['macro_f1_supported_classes'],'topology_measurement_crs':topology['measurement_crs']},indent=2))


if __name__=='__main__':main()
