"""Preference API regressions against the actual middleware with disposable auth fixtures."""
from pathlib import Path
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
import sys, unittest
import certifi
from fastapi.testclient import TestClient
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from app.portal import create_app
from app.portal_registry import PortalSettings
from app.security import csrf_for

class AuthFixture:
    def __init__(self):self.preferences={}
    def session_user(self,token):
        if token not in {'fixture-alpha','fixture-beta'}:return None
        return {'username':token[8:],'role':'viewer'}
    @contextmanager
    def connection(self,write=False):yield self
    def execute(self,sql,params):
        if sql.startswith('SELECT theme,map_palette'):row=self.preferences.get(params[0])
        elif sql.startswith('INSERT INTO research_auth.portal_preferences'):
            row={'theme':params[1],'map_palette':params[2]};self.preferences[params[0]]=row
        else:raise AssertionError('Unexpected fixture query')
        return SimpleNamespace(fetchone=lambda:row)

class RegistryFixture:
    def __init__(self,settings):self.auth=AuthFixture();self.studies={}
    def initialize(self):pass
    def close(self):pass

class PreferencesTests(unittest.TestCase):
    def setUp(self):
        ca=certifi.where();urls={'DATABASE_URL':f'postgresql://unit@one.invalid/nyeri?sslmode=verify-full&sslrootcert={ca}','KISII_DATABASE_URL':f'postgresql://unit@two.invalid/kisii?sslmode=verify-full&sslrootcert={ca}'}
        self.settings=PortalSettings('https://portal.test',urls,root=ROOT);self.patch=patch('app.portal.PortalRegistry',RegistryFixture);self.patch.start()
        self.client=TestClient(create_app(self.settings),base_url='https://portal.test');self.client.__enter__()
    def tearDown(self):self.client.__exit__(None,None,None);self.patch.stop()
    def sign_in(self,name='alpha'):
        token='fixture-'+name;self.client.cookies.set('research_session',token);return {'Origin':'https://portal.test','X-CSRF-Token':csrf_for(token)}
    def test_anonymous_preferences_are_private(self):
        self.assertEqual(self.client.get('/api/preferences').status_code,401)
        self.assertEqual(self.client.put('/api/preferences',json={'theme':'dark','map_palette':'colour_safe'},headers={'Origin':'https://portal.test'}).status_code,401)
    def test_preferences_belong_only_to_signed_in_account(self):
        h=self.sign_in();r=self.client.put('/api/preferences',json={'theme':'dark','map_palette':'colour_safe'},headers=h);self.assertEqual(r.status_code,200)
        self.sign_in('beta');self.assertEqual(self.client.get('/api/preferences').json(),{'theme':'system','map_palette':'standard'})
        self.sign_in();self.assertEqual(self.client.get('/api/preferences').json(),{'theme':'dark','map_palette':'colour_safe'})
    def test_cannot_supply_another_username(self):
        h=self.sign_in();r=self.client.put('/api/preferences',json={'theme':'dark','map_palette':'standard','username':'beta'},headers=h);self.assertEqual(r.status_code,422)
        self.assertEqual(self.client.app.state.registry.auth.preferences,{})
    def test_theme_and_palette_are_strict_allowlists(self):
        h=self.sign_in()
        for body in [{'theme':'<script>','map_palette':'standard'},{'theme':'light','map_palette':'red;url(example)'},{'theme':True,'map_palette':'standard'}]:
            with self.subTest(body=body):self.assertEqual(self.client.put('/api/preferences',json=body,headers=h).status_code,422)
    def test_write_requires_csrf_and_exact_origin(self):
        h=self.sign_in();body={'theme':'contrast','map_palette':'monochrome'}
        self.assertEqual(self.client.put('/api/preferences',json=body,headers={'Origin':'https://portal.test'}).status_code,403)
        self.assertEqual(self.client.put('/api/preferences',json=body,headers={**h,'Origin':'https://other.invalid'}).status_code,403)
        self.assertEqual(self.client.put('/api/preferences',json=body,headers=h).status_code,200)
    def test_signup_is_truthfully_unavailable_without_configuration(self):
        r=self.client.get('/api/auth/options');self.assertEqual(r.status_code,200);self.assertFalse(r.json()['signup']);self.assertFalse(r.json()['managed_login']);self.assertNotIn('secret',r.text.lower())
    def test_canonical_host_and_body_limit_still_apply(self):
        self.assertEqual(self.client.get('/api/auth/options',headers={'Host':'other.invalid'}).status_code,400)
        h=self.sign_in();self.assertEqual(self.client.put('/api/preferences',content='x'*40000,headers={**h,'Content-Type':'application/json'}).status_code,413)
    def test_public_account_page_is_compressed_not_a_public_dataset(self):
        r=self.client.get('/workspace',headers={'Accept-Encoding':'gzip'});self.assertEqual(r.status_code,200);self.assertEqual(r.headers.get('content-encoding'),'gzip');self.assertIn('No parcel data is shown before you sign in.',r.text)

if __name__=='__main__':unittest.main()
