"""Recompute evidence readiness and source-stratified EO adequacy from saved outputs only."""
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timezone
import argparse, csv, hashlib, json


def build(data):
    read = lambda f: json.loads((data / f).read_text(encoding='utf-8'))
    parcels = read('parcels.geojson')['features']; observations = read('observations.geojson')['features']
    signals = read('eo/parcel_signals.json')['by_uid']; status = read('eo/status.json')
    manifest = read('manifest.json'); lineage = read('lineage.json')['events']
    strata = defaultdict(Counter)
    for f in parcels:
        p = f['properties']; uid = p['uid']
        key = (p['registration_area'], p['map_sheet'], p['source'], p['dataset_version'])
        strata[key]['representations'] += 1
        strata[key][signals.get(uid, {}).get('flag', 'missing_signal')] += 1
    rows = []
    for key, counts in sorted(strata.items()):
        row = dict(zip(['registration_area', 'map_sheet', 'source', 'dataset_version'], key))
        row.update({k: counts[k] for k in ['representations', 'eo_change_candidate', 'no_threshold_exceedance', 'insufficient_data', 'missing_signal']})
        # Preserve unfamiliar future flags rather than silently dropping them.
        known = {'representations', 'eo_change_candidate', 'no_threshold_exceedance', 'insufficient_data', 'missing_signal'}
        row['other_flags'] = json.dumps({k: v for k, v in counts.items() if k not in known}, sort_keys=True)
        row['insufficient_fraction'] = counts['insufficient_data'] / counts['representations']
        rows.append(row)
    p = [f['properties'] for f in parcels]; o = [f['properties'] for f in observations]
    summary = {
        'schema_version': '1.0', 'case_study': manifest['case_study'],
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'source_strata': rows, 'signal_counts': dict(Counter(v['flag'] for v in signals.values())),
        'time_and_height': {
            'active_representations': len(p),
            'with_legal_start_date': sum(bool(x.get('valid_from')) for x in p),
            'with_legal_end_date': sum(bool(x.get('valid_to')) for x in p),
            'processing_events': len(lineage),
            'documented_legal_events': sum(x.get('not_legal_event') is False for x in lineage),
            'observations': len(o), 'with_original_height': sum(x.get('elevation_original') is not None for x in o),
            'with_observation_date': sum(bool(x.get('observation_date')) for x in o),
            'with_vertical_datum': sum(bool(x.get('vertical_datum')) for x in o),
            'with_height_type': sum(bool(x.get('height_type')) for x in o),
            'eo_epochs': status.get('epochs', []),
            'model_status': 'partial_research_infrastructure_not_validated_4d_cadastre'},
        'boundary_evidence': {
            'types': dict(Counter(x.get('boundary_type', 'unconfirmed') for x in p)),
            'map_notes': dict(Counter(x.get('boundary_note', 'UNCONFIRMED') for x in p)),
            'confirmed_rtk_matches': sum(x.get('match_confirmed') is True for x in o),
            'confirmed_rtk_quality': sum(x.get('rtk_quality_confirmed') is True for x in o),
            'source_transform_operations': dict(Counter(x.get('transform_operation') or x.get('source_attributes', {}).get('TRANSFORM') or 'not_recorded' for x in p)),
            'source_only_prepared_ids': sum(x.get('record_status') == 'PREPARED' and x.get('id_status') == 'SOURCE_ONLY' for x in p)},
        'interpretation': [
            'Dated EO layers are observation epochs, not dated changes to legal parcel rights or boundaries.',
            'The retained parcel geometries are 2D. Original RTK heights are not verified parcel elevations or a 3D rights model.',
            'Processing events and review events use recording time; legal validity must remain null without evidence.',
            'RTK coordinates are provisionally interpreted as WGS84/UTM 36S using the preserved source record; receiver/export datum and projection evidence remain unconfirmed.',
            'Arc1960 transformations retain source operation identifiers. Transformation metadata is not an observed residual or survey tolerance.',
            'Source-stratified counts are representations, not certified unique legal parcels. Alternatives and inset provenance remain distinct.',
            'Insufficient EO coverage is not no change. The retained screening thresholds are exploratory EO parameters, not cadastral discrepancy tolerances.',
            'WorldCover proxy agreement is not independent cadastral or 2025 accuracy. No new imagery or model training was run for this readiness summary.'],
        'source_hashes': {f: hashlib.sha256((data / f).read_bytes()).hexdigest() for f in [
            'manifest.json', 'parcels.geojson', 'observations.geojson', 'lineage.json', 'eo/parcel_signals.json', 'eo/status.json']}}
    return summary, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, required=True); parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args(); args.output_dir.mkdir(parents=True, exist_ok=False)
    summary, rows = build(args.data_dir)
    (args.output_dir / 'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False), encoding='utf-8')
    with (args.output_dir / 'source_eo_adequacy.csv').open('w', newline='', encoding='utf-8-sig') as h:
        writer = csv.DictWriter(h, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    print(json.dumps({'strata': len(rows), 'signals': summary['signal_counts'], 'time_and_height': summary['time_and_height']}, indent=2))


if __name__ == '__main__':
    main()
