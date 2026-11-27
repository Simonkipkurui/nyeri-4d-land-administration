"""Offline contract tests. No download, application startup, source dataset or network."""
import ast
import os
from contextlib import nullcontext
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

APP = Path(__file__).resolve().parents[1] / 'app'
spec = spec_from_file_location('comparison_under_test', APP / 'parcel_comparison.py')
cmp = module_from_spec(spec)
spec.loader.exec_module(cmp)


class HTTPError(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status


def portal_handlers():
    """Load just the reviewed scoped handlers, with routing metadata captured, not a mock web server."""
    tree = ast.parse((APP / 'portal.py').read_text(encoding='utf-8'))
    factory = next(f for f in tree.body if getattr(f, 'name', '') == 'create_app')
    funcs = [f for f in factory.body if getattr(f, 'name', '') in {'current_user', 'scope', 'compare'}]
    routes = {}

    def get(path):
        def register(func):
            routes[path] = func
            return func
        return register

    env = dict(api=NS(get=get), Depends=lambda dep: dep, Query=lambda required, **kw: (required, kw),
               HTTPException=HTTPError, Request=object, registry=object(), COOKIE_NAME='research_session',
               compare_representations=cmp.compare_representations)
    exec(compile(ast.Module(body=funcs, type_ignores=[]), 'comparison_handlers', 'exec'), env)
    return env, routes


class Fixture:
    def __init__(self, key='nyeri'):
        self.key = key
        label, srid = cmp.ANALYSIS[key]
        manifest = dict(case_study=label, analysis_crs=f'EPSG:{srid}', map_crs='EPSG:4326')
        if key == 'kisii':
            manifest['source_crs'] = 'EPSG:21036'
            manifest['coordinate_transformation'] = {k: manifest[k] for k in ('source_crs','analysis_crs','map_crs')}
        self.store = NS(identity='fixture-' + key, manifest=manifest, comparison_manifest_verified=True)
        self.runtime = NS(connection=lambda: nullcontext(self))
        self.identities = [dict(uid='second-id', representation='reference', map_sheet='sheet-b', parcel_id='same',
                                source='fixture', inset=None, dataset_version=None),
                           dict(uid='first-id', representation='active', map_sheet='sheet-a', parcel_id='same',
                                source='fixture', inset='synthetic', dataset_version='v1')]
        self.areas = dict(verified=True, area_a_m2=15.0, area_b_m2=10.0, a_only_m2=10.0, b_only_m2=5.0, overlap_m2=5.0)
        self.calls = []
        self.failure = None

    def transaction(self):
        return nullcontext()

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        if sql == cmp.IDENTITIES:
            return NS(fetchall=lambda: [r.copy() for r in self.identities if r['uid'] in (params['first'], params['second'])])
        if sql == cmp.MEASURE:
            if self.failure:
                raise self.failure
            return NS(fetchone=lambda: self.areas.copy())
        if sql != 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY':
            raise AssertionError('Unexpected SQL')

    def compare(self):
        return cmp.compare_representations(self, 'first-id', 'second-id')


class ComparisonTests(unittest.TestCase):
    def test_two_studies_order_units_and_read_only_bindings(self):
        for key, srid in [('nyeri', 32737), ('kisii', 32736)]:
            with self.subTest(study=key):
                f = Fixture(key)
                result = f.compare()
                self.assertEqual((result['study'],result['analysis_crs'],result['comparison_type'],result['reason']),
                                 (key,f'EPSG:{srid}','spatial_only',None))
                self.assertEqual(result['first'], f.identities[1]); self.assertEqual(result['second'], f.identities[0])
                self.assertEqual(result['metrics'], {**{k:v for k,v in f.areas.items() if k != 'verified'}, 'difference_m2':15.0})
                self.assertEqual([sql for sql,_ in f.calls], ['SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY',
                                                             cmp.IDENTITIES, cmp.MEASURE])
                bindings = dict(dataset=f.store.identity, first='first-id', second='second-id')
                self.assertEqual(f.calls[1][1],bindings)
                self.assertEqual(f.calls[2][1],dict(bindings,srid=srid,zone=f'+zone={srid%100}'))

    def test_unverified_manifests_never_measure(self):
        for key, changes in [('nyeri', {'analysis_crs':'EPSG:32736'}), ('nyeri',{'case_study':'Kisii'}),
                             ('nyeri', {'analysis_crs':None}), ('nyeri',{'map_crs':'EPSG:3857'}),
                             ('kisii', {'coordinate_transformation':{}}), ('kisii', {'source_crs':'EPSG:4326'})]:
            with self.subTest(study=key, fields=list(changes)):
                f=Fixture(key); f.store.manifest.update(changes)
                result=f.compare()
                self.assertEqual(result['reason'],'analysis_crs_unverified'); self.assertIsNone(result['metrics'])
                self.assertIsNone(result['analysis_crs']); self.assertEqual(len(f.calls),2)
        f=Fixture(); f.store.comparison_manifest_verified=False
        self.assertEqual(f.compare()['reason'],'analysis_crs_unverified'); self.assertEqual(len(f.calls),2)

    def test_unusable_results_are_all_or_nothing(self):
        for changes, reason in [({'verified':False},'analysis_crs_unverified'),({'overlap_m2':None},'geometry_unusable'),
                                ({'area_a_m2':0},'geometry_unusable'),({'b_only_m2':-1},'geometry_unusable'),
                                ({'area_b_m2':float('inf')},'geometry_unusable'),({'overlap_m2':float('nan')},'geometry_unusable')]:
            with self.subTest(changes=changes):
                f=Fixture(); f.areas.update(changes); result=f.compare()
                self.assertEqual(result['reason'],reason); self.assertIsNone(result['metrics']); self.assertEqual(result['first']['uid'],'first-id')

    def test_spatial_errors_do_not_mask_service_errors(self):
        f=Fixture(); f.failure=Exception('fixture diagnostic must stay private'); f.failure.sqlstate='XX000'
        result=f.compare(); self.assertIsNone(result['metrics']); self.assertEqual(result['reason'],'spatial_operation_failed')
        self.assertNotIn(str(f.failure), str(result))
        for status in ['42501','57014','08006']:
            f.failure.sqlstate=status
            with self.assertRaises(Exception) as caught: f.compare()
            self.assertIs(caught.exception,f.failure)

    def test_missing_and_colliding_uids_are_not_guessed(self):
        f=Fixture(); f.identities.append(f.identities[0].copy()); self.assertIsNone(f.compare()); self.assertEqual(len(f.calls),2)
        for other in ['other-study-only','unknown','first-id']:
            f=Fixture(); self.assertIsNone(cmp.compare_representations(f,'first-id',other)); self.assertEqual(len(f.calls),2)

    def test_deployed_authorizer_with_mock_grants(self):
        # Optional for the patch alone; present after overlay on the reviewed release.
        path = Path(os.environ.get('PORTAL_REGISTRY_SOURCE', APP / 'portal_registry.py'))
        if not path.is_file():
            self.skipTest('Provide the reviewed deployed portal_registry.py to exercise real grant logic')
        tree = ast.parse(path.read_text(encoding='utf-8'))
        cls = next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='PortalRegistry')
        method = next(n for n in cls.body if getattr(n,'name','')=='authorize')
        order = next(n for n in tree.body if isinstance(n,ast.Assign) and any(getattr(t,'id','')=='ROLE_ORDER' for t in n.targets))
        env = {'HTTPException':HTTPError, 'ROLE_ORDER':ast.literal_eval(order.value)}
        exec(compile(ast.Module(body=[method],type_ignores=[]),'reviewed_authorize','exec'),env)
        grants = {('fixture-viewer','nyeri'):{'actor_username':'fixture-mapped', 'role_limit':'viewer'}}
        actor = {'username':'fixture-mapped','role':'reviewer','enabled':True}
        central = Mock(); central.execute.side_effect=lambda _sql,params: NS(fetchone=lambda:grants.get(params))
        mapped = Mock(); mapped.execute.return_value=NS(fetchone=lambda:actor)
        allowed = NS(runtime=NS(connection=lambda:nullcontext(mapped)))
        denied = NS(runtime=Mock())
        reg = NS(studies={'nyeri':allowed,'kisii':denied},auth=NS(session_user=lambda _:None, connection=lambda:nullcontext(central)))
        user = {'username':'fixture-viewer','role':'admin'}
        authorize = lambda key,canonical: env['authorize'](reg,None,key,canonical)
        for key,canonical,status in [('unknown',user,404),('nyeri',None,401),('kisii',user,403)]:
            with self.assertRaises(HTTPError) as e: authorize(key,canonical)
            self.assertEqual(e.exception.status,status)
        denied.runtime.connection.assert_not_called(); mapped.execute.assert_not_called()
        study,effective = authorize('nyeri',user)
        self.assertIs(study,allowed); self.assertEqual(effective,{'username':'fixture-mapped','role':'viewer'})
        self.assertEqual(mapped.execute.call_args.args[1],('fixture-mapped',))
        actor['enabled']=False
        with self.assertRaises(HTTPError) as e: authorize('nyeri',user)
        self.assertEqual(e.exception.status,403)

    def test_route_scope_viewer_and_denial(self):
        env, routes=portal_handlers(); handler=routes['/api/studies/{key}/compare']
        self.assertIs(handler.__defaults__[-1], env['scope']); self.assertIs(env['scope'].__defaults__[-1], env['current_user'])
        self.assertEqual(handler.__defaults__[:2], ((...,dict(min_length=1,max_length=200)),)*2)
        f=Fixture(); viewer={'role':'viewer'}; reg=Mock(); reg.auth.session_user.return_value=None
        request=NS(cookies={},state=NS(),query_params=NS(getlist=lambda k: ['one']))
        with self.assertRaises(HTTPError) as e: env['current_user'](request,reg)
        self.assertEqual(e.exception.status,401); reg.authorize.assert_not_called()
        request.state.portal_user=viewer; request.cookies['research_session']='fixture-session'
        def grant(token,key,user):
            if key!='nyeri' or user is not viewer: raise HTTPError(403,'No mock grant')
            return f, viewer
        reg.authorize.side_effect=grant
        def get(key, first='first-id', second='second-id'):
            user=env['current_user'](request,reg); access=env['scope'](key,request,reg,user)
            return handler(request,first,second,access)
        with self.assertRaises(HTTPError) as e: get('kisii')
        self.assertEqual(e.exception.status,403); self.assertEqual(f.calls,[])
        self.assertEqual(get('nyeri')['study'],'nyeri'); reg.authorize.assert_called_with('fixture-session','nyeri',viewer)
        for a,b in [('same','same'),(' ','second-id'),('first-id',''),('first-id','nul\0')]:
            before=len(f.calls)
            with self.assertRaises(HTTPError) as e: get('nyeri',a,b)
            self.assertEqual(e.exception.status,422); self.assertEqual(len(f.calls),before)
        for bad in ['other-study-only','absent']:
            with self.assertRaises(HTTPError) as e: get('nyeri','first-id',bad)
            self.assertEqual(e.exception.status,404); self.assertNotIn(bad,str(e.exception))
        request.query_params.getlist=lambda k: ['one', 'two'] if k=='first' else ['one']
        with self.assertRaises(HTTPError) as e: get('nyeri')
        self.assertEqual(e.exception.status,422)


if __name__ == '__main__':
    unittest.main()
