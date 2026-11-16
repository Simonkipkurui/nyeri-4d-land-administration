"""Evidence-gated horizontal residuals. Never matches nearest boundaries or edits GIS inputs."""
import argparse
import csv
import hashlib
import json
import math
from datetime import date, datetime, timezone
from pathlib import Path

FIELDS = ['observation_uid', 'observed_easting_m', 'observed_northing_m', 'code_original',
          'confirmed_role', 'reference_id', 'reference_easting_m', 'reference_northing_m',
          'reference_crs', 'observation_crs_confirmed', 'observation_date',
          'match_confirmed', 'independent_reference_confirmed', 'rtk_quality_confirmed',
          'datum_confirmed', 'reference_quality_confirmed', 'role_evidence_ref',
          'match_evidence_ref', 'datum_evidence_ref', 'rtk_quality_evidence_ref',
          'reference_source_ref', 'reference_quality_evidence_ref', 'reviewer', 'reviewed_on']
CONFIRMATIONS = ['match_confirmed', 'independent_reference_confirmed', 'rtk_quality_confirmed',
                 'datum_confirmed', 'reference_quality_confirmed']
EVIDENCE = ['role_evidence_ref', 'match_evidence_ref', 'datum_evidence_ref',
            'rtk_quality_evidence_ref', 'reference_source_ref', 'reference_quality_evidence_ref', 'reviewer']


def hashfile(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_observations(path):
    features = json.loads(Path(path).read_text(encoding='utf-8'))['features']
    result = {f['properties']['uid']: f['properties'] for f in features}
    if len(result) != len(features):
        raise ValueError('Duplicate observation UIDs in source')
    return result


def csv_write(path, fields, rows):
    with Path(path).open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def template(observations, output):
    rows = []
    for uid, p in observations.items():
        row = {key: '' for key in FIELDS}
        row.update(observation_uid=uid, observed_easting_m=p['easting_m'],
                   observed_northing_m=p['northing_m'], code_original=p['code_original'])
        rows.append(row)
    csv_write(output, FIELDS, rows)


def iso_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError('Use YYYY-MM-DD')
    return parsed


def validate(observations, rows):
    accepted, excluded, seen, references = [], [], set(), set()
    for row in rows:
        uid = row.get('observation_uid', '').strip()
        if uid not in observations:
            raise ValueError(f'Unknown observation UID: {uid}')
        if uid in seen:
            raise ValueError(f'Duplicate observation UID: {uid}')
        seen.add(uid)
        p, reasons = observations[uid], []
        if row.get('confirmed_role') not in {'boundary_corner', 'independent_checkpoint'}:
            reasons.append('A supported independently reviewed feature role is required')
        for key in CONFIRMATIONS:
            if row.get(key, '').strip().lower() != 'true':
                reasons.append(f'{key} is not true')
        for key in EVIDENCE + ['reference_id']:
            if not row.get(key, '').strip():
                reasons.append(f'{key} is missing')
        for key in ['reference_crs', 'observation_crs_confirmed']:
            if row.get(key, '').strip().upper() != 'EPSG:32737':
                reasons.append(f'{key} must explicitly confirm EPSG:32737; no implicit transform')
        dates = {}
        for key in ['observation_date', 'reviewed_on']:
            try:
                dates[key] = iso_date(row.get(key, ''))
                if dates[key] > datetime.now(timezone.utc).date():
                    reasons.append(f'{key} cannot be in the future')
            except ValueError:
                reasons.append(f'{key} must be an evidenced YYYY-MM-DD date')
        if len(dates) == 2 and dates['reviewed_on'] < dates['observation_date']:
            reasons.append('Review date precedes the observation date')
        values = {}
        for key in ['reference_easting_m', 'reference_northing_m']:
            try:
                values[key] = float(row.get(key, ''))
                if not math.isfinite(values[key]):
                    raise ValueError('nonfinite')
            except (ValueError, TypeError):
                reasons.append(f'{key} must be finite')
        # Coordinates in the template are an integrity aid, not editable observations.
        for field, source_key in [('observed_easting_m', 'easting_m'), ('observed_northing_m', 'northing_m')]:
            try:
                v = float(row.get(field, ''))
                if not math.isfinite(v) or abs(v - p[source_key]) > 1e-7:
                    raise ValueError('changed')
            except (ValueError, TypeError):
                reasons.append(f'{field} differs from the immutable observation snapshot')
        if reasons:
            excluded.append({'observation_uid': uid, 'reasons': reasons})
            continue
        refkey = (row['reference_source_ref'].strip(), row['reference_id'].strip())
        if refkey in references:
            raise ValueError('Duplicate reference point in eligible rows; resolve repeated measurements explicitly')
        references.add(refkey)
        dx = p['easting_m'] - values['reference_easting_m']
        dy = p['northing_m'] - values['reference_northing_m']
        accepted.append({'observation_uid': uid, 'reference_id': row['reference_id'],
                         'delta_easting_m': dx, 'delta_northing_m': dy,
                         'radial_residual_m': math.hypot(dx, dy)})
    for uid in observations.keys() - seen:
        excluded.append({'observation_uid': uid, 'reasons': ['No review row supplied']})
    metrics = None
    if accepted:
        n = len(accepted)
        mean = lambda key: sum(x[key] for x in accepted) / n
        rms = lambda key: math.sqrt(sum(x[key] ** 2 for x in accepted) / n)
        metrics = {'n': n, 'bias_easting_m': mean('delta_easting_m'),
                   'bias_northing_m': mean('delta_northing_m'),
                   'rmse_easting_m': rms('delta_easting_m'), 'rmse_northing_m': rms('delta_northing_m'),
                   'rmse_horizontal_m': rms('radial_residual_m'),
                   'max_horizontal_m': max(x['radial_residual_m'] for x in accepted)}
    return {'state': 'computed_from_user_evidence' if accepted else 'blocked',
            'eligible_count': len(accepted), 'excluded_count': len(excluded), 'metrics': metrics,
            'residuals': accepted, 'exclusions': excluded, 'tolerance_m': None, 'pass_fail': None,
            'limitations': ['Review declarations and evidence references are user-supplied, not authenticated by this program.',
                           'Residuals are observation minus independently matched reference; never nearest-boundary distances.',
                           'No certification, 95% confidence accuracy, automatic outlier removal or legal boundary adjustment.',
                           'Statistics apply only to accepted correspondences. Sample representativeness requires independent review.',
                           'No vertical accuracy calculation: observation height reference remains unconfirmed.']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--observations', required=True, type=Path)
    parser.add_argument('--review-csv', type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=False)
    obs = read_observations(args.observations)
    if not args.review_csv:
        template(obs, args.output_dir / 'reference_review_template.csv')
        rows = []
    else:
        with args.review_csv.open(encoding='utf-8-sig', newline='') as handle:
            reader = csv.DictReader(handle)
            if not set(FIELDS) <= set(reader.fieldnames or []):
                raise ValueError('Review file is missing required template columns')
            rows = list(reader)
    result = validate(obs, rows)
    result['input_observations_sha256'] = hashfile(args.observations)
    result['review_csv_sha256'] = hashfile(args.review_csv) if args.review_csv else None
    result['generated_at'] = datetime.now(timezone.utc).isoformat()
    (args.output_dir / 'validation_result.json').write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')
    print(json.dumps({k: result[k] for k in ['state', 'eligible_count', 'excluded_count', 'metrics']}))


if __name__ == '__main__':
    main()
