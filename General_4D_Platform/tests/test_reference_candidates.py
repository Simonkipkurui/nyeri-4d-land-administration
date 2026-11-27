"""Run with python -I -B; NODE_PATH may point to local PGlite + PostGIS modules.
Optional real-source check: set REFERENCE_NYERI_DATA and REFERENCE_SOURCE_HASHES.
Exercises actual route functions/SQL, not HTTP transport or a hosted registry.
"""
import ast
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
from types import SimpleNamespace as NS
import unittest

HERE = Path(__file__).resolve().parent
APP = HERE.parent / 'app'
REF = NS(**runpy.run_path(str(APP / 'reference_candidates.py')))
KEYS = ('parcel_id', 'registration_area', 'map_sheet')
FIELDS = ('uid', 'parcel_id', 'map_sheet', 'source', 'dataset_version')
GEOM = {'type': 'Polygon', 'coordinates': [[[1, 0], [2, 1], [2, 0], [1, 1], [1, 0]]]}  # unrepaired bow-tie
BASE = dict(parcel_id='7', registration_area="Context 'A'", map_sheet=' Sheet ', source='fixture',
            dataset_version='v1', internal_field='must not be returned')


class HTTPError(Exception):
    def __init__(self, status, detail):
        self.status = status
        super().__init__(detail)


def handlers():
    # Capture the real handlers and their FastAPI dependency declarations without starting a server.
    routes, scope = {}, object()
    def get(path):
        def register(fn):
            routes[path] = fn
            return fn
        return register
    factory = next(n for n in ast.parse((APP / 'portal.py').read_bytes()).body if getattr(n, 'name', '') == 'create_app')
    body = [n for n in factory.body if getattr(n, 'name', '') in {'reference_options', 'archived_reference'}]
    env = dict(api=NS(get=get), Request=object, Response=object, HTTPException=HTTPError, Depends=lambda x: x,
               scope=scope, Query=lambda value, **kw: (value, kw), reference_candidates=REF)
    exec(compile(ast.Module(body=body, type_ignores=[]), 'scoped_reference_handlers', 'exec'), env)
    return routes, scope


class MemoryDB:
    def __init__(self, records):
        self.p = subprocess.Popen(['node', str(HERE / 'reference_query_fixture.cjs')], text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding='utf-8')
        if self.exchange(records) is not True:
            raise RuntimeError('Failed to start the local fixture')

    def exchange(self, data):
        self.p.stdin.write(json.dumps(data) + '\n')
        self.p.stdin.flush()
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError('Local PostGIS fixture stopped; no source details logged')
        return json.loads(line)

    @contextmanager
    def connection(self):
        self.execute('BEGIN')
        try:
            yield self
        finally:
            self.execute('ROLLBACK')

    def execute(self, sql, params=None):
        rows = self.exchange([sql, params])
        return NS(fetchone=lambda: next(iter(rows), None), fetchall=lambda: rows)

    def close(self):
        self.p.stdin.close()
        self.p.stdout.close()
        if self.p.wait(timeout=15):
            raise RuntimeError('Local PostGIS fixture failed')


def real_rows():
    """Identify the documented pre-correction archive by independent source provenance, not by candidate output."""
    root = Path(os.environ['REFERENCE_NYERI_DATA'])
    hashes = json.loads(Path(os.environ['REFERENCE_SOURCE_HASHES']).read_bytes())['nyeri']
    tables = {}
    for table, name in [('parcels', 'parcels.geojson'), ('reference_representations', 'references.geojson')]:
        blob = (root / name).read_bytes()
        if hashlib.sha256(blob).hexdigest() != hashes[name]:
            raise AssertionError('Local source does not match release inventory')
        tables[table] = [('snapshot', f['properties']['uid'], f['properties'], f['geometry'])
                         for f in json.loads(blob)['features']]
    def provenance(row):
        return tuple(row[2][k] for k in ('source', 'source_fid', 'original_id'))
    pairs = [(a, r) for r in tables['reference_representations']
             if 'before' in str(r[2]['flags']).lower() and 'correct' in str(r[2]['flags']).lower()
             for a in tables['parcels'] if all(provenance(r)) and provenance(a) == provenance(r)]
    if len(pairs) != 1:
        raise AssertionError('Expected one independently documented local source pair')
    return tables, pairs[0]


class ReferenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def row(uid, dataset='selected', **props):
            return [dataset, uid, {**BASE, **props}, GEOM]
        active = [row(" Active' "), row('other-active', 'other'), row('at-limit', parcel_id='20'),
                  row('over-limit', parcel_id='21'), row('no-options', parcel_id='none')]
        refs = [row('archived'), row('archived', 'other', source='other'), row('foreign', 'other'),
                row('wrong-context', registration_area='Different'), row('wrong-sheet', map_sheet='Sheet'),
                row('wrong-case', map_sheet=' sheet '), row('array', parcel_id=['7']), row('number', parcel_id=7)]
        for k in KEYS:
            for i, val in enumerate((None, '', ' \t ', 7, ['7'])):
                active.append(row(f'{k}-{i}', **{k: val}))
                refs.append(row(f'bad-{k}-{i}', **{k: val}))
            missing = row(k + '-absent'); del missing[2][k]; active.append(missing)
        for n in (20, 21):
            refs.extend(row(f'{n}-{i:02}', parcel_id=str(n)) for i in reversed(range(n)))
        records = {'parcels': active, 'reference_representations': refs}
        cls.real_pair = None
        if os.environ.get('REFERENCE_NYERI_DATA'):
            real, cls.real_pair = real_rows()
            for table, rows in real.items():
                records[table].extend(rows)
        cls.db = MemoryDB(records)
        cls.addClassCleanup(cls.db.close)
        cls.routes, cls.scope = handlers()

    def setUp(self):
        self.study = NS(key='example', store=NS(identity='selected'), runtime=self.db)
        self.access = (self.study, {'role': 'viewer'})
        self.response = NS(headers={})

    def options(self, uid, count=1):
        request = NS(query_params=NS(getlist=lambda key: [uid] * count if key == 'active' else []))
        return self.routes['/api/studies/{key}/reference-options'](request, self.response, uid, self.access)

    def feature(self, uid):
        return self.routes['/api/studies/{key}/references/{uid}'](uid, self.access)

    def test_scoped_routes_and_candidate_label(self):
        self.assertEqual(len(self.routes), 2)
        for route in self.routes.values():
            self.assertIs(route.__defaults__[-1], self.scope)
        item = {'uid': 'archived', **{k: BASE[k] for k in FIELDS[1:]}}
        self.assertEqual(self.options(" Active' "), {'study': 'example', 'items': [item], 'truncated': False})
        label = self.response.headers['X-Candidate-Criterion']
        for field in (*KEYS, 'not parcel identity'):
            self.assertIn(field, label)
        self.assertEqual(self.feature('archived'), {'study': 'example', 'feature': {
            'type': 'Feature', 'id': 'archived', 'geometry': GEOM, 'properties': item}})

    def test_empty_context_is_not_an_unknown_active_uid(self):
        for uid in ['no-options', *(f'{k}-{i}' for k in KEYS for i in (*range(5), 'absent'))]:
            with self.subTest(uid=uid):
                self.assertEqual(self.options(uid), {'study': 'example', 'items': [], 'truncated': False})

    def test_exact_uids_snapshot_and_table_boundaries(self):
        for method, ids in [(self.options, ['archived', 'other-active', "Active'", " active' ", 'unknown']),
                            (self.feature, [" Active' ", 'foreign', 'ARCHIVED', 'unknown'])]:
            for uid in ids:
                with self.assertRaises(HTTPError) as err:
                    method(uid)
                self.assertEqual(err.exception.status, 404)
        self.study.store.identity = 'other'
        self.assertEqual(self.feature('archived')['feature']['properties']['source'], 'other')
        self.assertEqual({r['uid'] for r in self.options('other-active')['items']}, {'archived', 'foreign'})

    def test_cap_truncates_only_when_needed_in_stable_order(self):
        for uid, n in [('at-limit', 20), ('over-limit', 21)]:
            result = self.options(uid)
            self.assertEqual([r['uid'] for r in result['items']], [f'{n}-{i:02}' for i in range(20)])
            self.assertEqual(result['truncated'], n > 20)

    def test_reject_ambiguous_or_unbindable_input(self):
        for fn in (lambda: self.options('one', 2), lambda: self.options('\x00'), lambda: self.feature('\x00')):
            with self.assertRaises(HTTPError) as err:
                fn()
            self.assertEqual(err.exception.status, 422)

    def test_known_local_nyeri_active_archive_pair(self):
        if not self.real_pair:
            self.skipTest('Local release-matched source files not supplied')
        self.study.key, self.study.store.identity = 'nyeri', 'snapshot'
        active, ref = self.real_pair
        # Boolean assertions deliberately avoid including private source values in failures.
        candidates = self.options(active[1])['items']
        self.assertTrue(any(item['uid'] == ref[1] for item in candidates))
        feature = self.feature(ref[1])['feature']
        self.assertTrue(feature['geometry'] == ref[3])
        self.assertTrue(feature['properties'] == {k: ref[2][k] for k in FIELDS})


if __name__ == '__main__':
    unittest.main()
