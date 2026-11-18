"""Public landing / private workspace separation against the real routing/middleware."""
from unittest import TestCase
import test_preferences as fixtures

class PublicPagesTests(TestCase):
    setUp=fixtures.PreferencesTests.setUp
    tearDown=fixtures.PreferencesTests.tearDown
    def test_home_public_and_workspace_private_data_not_embedded(self):
        for path in ['/','/home']:
            r=self.client.get(path);self.assertEqual(r.status_code,200)
            self.assertIn('ArdhiLens',r.text);self.assertIn('See the land.',r.text)
            self.assertNotIn('source_attributes',r.text);self.assertNotIn('bbox_wgs84',r.text)
            self.assertEqual(r.headers['X-Robots-Tag'],'index, follow')
    def test_workspace_and_access_routes_preserve_real_login_form(self):
        for path in ['/workspace','/signin','/register']:
            r=self.client.get(path);self.assertEqual(r.status_code,200)
            self.assertIn('id="loginForm"',r.text);self.assertIn('autocomplete="current-password"',r.text)
            self.assertIn('ArdhiLens',r.text);self.assertEqual(r.headers['X-Robots-Tag'],'noindex, nofollow')
    def test_private_endpoints_remain_guarded(self):
        for path in ['/api/studies','/api/search','/api/studies/nyeri/map','/api/studies/kisii/manifest','/api/feedback','/api/preferences','/api/gazetteer/tree']:
            self.assertEqual(self.client.get(path).status_code,401,path)
    def test_only_approved_public_assets_are_served(self):
        for name in ['landing.js','landing.css','ardhilens-mark.svg','ardhilens-landscape.svg']:
            r=self.client.get('/static/'+name);self.assertEqual(r.status_code,200)
            self.assertIn('image/svg+xml' if name.endswith('.svg') else 'text/',r.headers['Content-Type'])
        for name in ['parcels.geojson','studies.json','.env.portal','unknown.svg']:
            self.assertEqual(self.client.get('/static/'+name).status_code,404)
    def test_public_robots_sitemap_do_not_list_private_records(self):
        robots=self.client.get('/robots.txt');self.assertIn('Disallow: /api/',robots.text)
        sitemap=self.client.get('/sitemap.xml');self.assertEqual(sitemap.status_code,200)
        self.assertIn('<loc>https://portal.test/</loc>',sitemap.text);self.assertNotIn('/workspace',sitemap.text)
    def test_registration_and_government_claims_stay_truthful(self):
        home=self.client.get('/').text
        self.assertIn('not a government registry',home)
        self.assertIn('registration is awaiting setup',home)
        self.assertFalse(self.client.get('/api/auth/options').json()['signup'])
    def test_public_script_never_loads_private_datasets_or_browser_storage(self):
        js=self.client.get('/static/landing.js').text
        self.assertNotIn('localStorage',js);self.assertNotIn('sessionStorage',js)
        self.assertNotIn('/api/search',js);self.assertNotIn('/api/me',js)
        self.assertIn("credentials:'omit'",js)
