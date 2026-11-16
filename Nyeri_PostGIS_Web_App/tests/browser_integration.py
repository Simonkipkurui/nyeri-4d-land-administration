"""Real Chromium + loopback API integration. All review records are temporary test fixtures."""
from pathlib import Path
import argparse,sys,os,tempfile,secrets,socket,subprocess,time,json,hashlib
parser=argparse.ArgumentParser();parser.add_argument('--data-dir',required=True);parser.add_argument('--output-dir',required=True);parser.add_argument('--browser');a=parser.parse_args()
ROOT=Path(__file__).resolve().parents[1];DATA=Path(a.data_dir).resolve();OUT=Path(a.output_dir).resolve();OUT.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(ROOT))
from app.config import Settings
from app.data import DataStore
from app.runtime import RuntimeDB
import httpx
from playwright.sync_api import sync_playwright,expect
manifest=json.loads((DATA/'manifest.json').read_text());case=manifest['case_study'];uid=json.loads((DATA/'parcels.geojson').read_text())['features'][0]['id']
checks=[];errors=[];screenshots=[]
def mark(text):checks.append(text);print('PASS',text,flush=True)
original={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in DATA.iterdir() if p.is_file()}
with tempfile.TemporaryDirectory(prefix='research-browser-test-') as td:
    runtime=Path(td)/'runtime';store=DataStore(DATA);db=RuntimeDB(runtime,store.identity);db.initialize()
    secret=secrets.token_urlsafe(24);viewer_secret=secrets.token_urlsafe(24)
    db.create_user('browserreviewer',secret,'reviewer');db.create_user('browserviewer',viewer_secret,'viewer')
    with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    url=f'http://127.0.0.1:{port}';env=os.environ.copy();env.update(NYERI_DATA_DIR=str(DATA),NYERI_RUNTIME_DIR=str(runtime))
    log=(OUT/'browser_server.log').open('w')
    server=subprocess.Popen([sys.executable,'-I',str(ROOT/'app/manage.py'),'serve','--port',str(port)],env=env,stdout=log,stderr=subprocess.STDOUT,cwd=ROOT)
    try:
        for _ in range(120):
            try:
                r=httpx.get(url+'/api/health',timeout=1)
                if r.status_code==200:break
            except httpx.HTTPError:pass
            if server.poll() is not None:raise RuntimeError('Test server exited early')
            time.sleep(.25)
        else:raise RuntimeError('Test server did not start')
        with sync_playwright() as pw:
            options={'headless':True,'args':['--no-sandbox','--disable-dev-shm-usage']}
            if a.browser:options['executable_path']=a.browser
            browser=pw.chromium.launch(**options);page=browser.new_page(viewport={'width':1440,'height':1000},device_scale_factor=1)
            page.on('pageerror',lambda err:errors.append(str(err)))
            page.goto(url,wait_until='networkidle');expect(page.locator('#caseTitle')).to_contain_text(case)
            expect(page.locator('#mapEmpty')).to_be_hidden();assert page.locator('#featureResults button').count()>0
            assert page.evaluate("document.querySelector('#mapCanvas').width>0 && document.querySelector('#mapCanvas').height>0")
            mark('Real HTTP API boot and native Canvas map')
            page.screenshot(path=str(OUT/f'{case.lower()}_desktop.png'),full_page=False);screenshots.append(f'{case.lower()}_desktop.png')
            page.locator('#featureSearch').fill(uid);expect(page.locator('#featureResults button')).to_have_count(1)
            page.locator('#featureResults button').first.click();expect(page.locator('#inspector')).to_contain_text(uid)
            mark('UID search and actual parcel-detail endpoint')
            page.locator('#resetFilters').click();page.locator('#fitCase').click();page.wait_for_timeout(150);before=page.locator('#scaleLabel').inner_text()
            for _ in range(3):page.locator('#zoomIn').click()
            page.wait_for_timeout(150);assert page.locator('#scaleLabel').inner_text()!=before;page.locator('#fitCase').click()
            mark('Native zoom and fit controls')
            page.locator('#tab-eo').click();expect(page.locator('#eoStatus')).to_contain_text('Completed',ignore_case=True,timeout=15000)
            layers=page.locator('#eoLayers input');assert layers.count()>0
            layers.first.check();page.wait_for_function("!document.querySelector('#mapCaption').textContent.includes('/ loading')")
            assert 'could not be loaded' not in page.locator('#eoLegend').inner_text()
            page.screenshot(path=str(OUT/f'{case.lower()}_eo.png'),full_page=False);screenshots.append(f'{case.lower()}_eo.png')
            mark('Real EO status, asset download and geographic overlay rendering')
            page.locator('#tab-gazetteer').click();expect(page.locator('#gazResults button').first).to_be_visible();page.locator('#gazResults button').first.click();expect(page.locator('#inspector')).to_contain_text('Source-derived')
            mark('Gazetteer endpoint and linked source-unit selection')
            page.locator('#authButton').click();page.locator('#loginUsername').fill('browserreviewer');page.locator('#loginPassword').fill(secret);page.locator('#loginSubmit').click();expect(page.locator('#loginDialog')).not_to_be_visible();expect(page.locator('#userIdentity')).to_contain_text('reviewer')
            mark('Browser cookie login and CSRF-token handling')
            page.locator('#tab-review').click();page.locator('#requestUid').fill(uid);page.locator('#requestType').select_option('boundary_discrepancy');page.locator('#requestSummary').fill('Temporary browser fixture <literal source question>');page.locator('#requestEvidence').fill('Test fixture only; no real cadastral finding');page.locator('#createRequestButton').click();expect(page.locator('#requestDetail .timeline li')).to_have_count(1)
            expect(page.locator('#requestDetail')).to_contain_text('<literal source question>');mark('Authenticated request creation with safe literal text rendering')
            page.locator('#eventAction').select_option('start_review');page.locator('#eventNotes').fill('Temporary workflow test');page.locator('#requestDetail').get_by_role('button',name='Append event',exact=True).click();expect(page.locator('#requestDetail .timeline li')).to_have_count(2)
            page.locator('#eventAction').select_option('close_review');page.locator('#eventNotes').fill('Test workflow closed; not legal approval');page.locator('#eventEvidence').fill('Temporary browser fixture evidence');page.locator('#requestDetail').get_by_role('button',name='Append event',exact=True).click();expect(page.locator('#requestDetail .timeline li')).to_have_count(3);expect(page.locator('#requestDetail')).to_contain_text('closure is not legal approval')
            mark('Actual state transitions, evidence-required closure and retained event history')
            page.locator('#authButton').click();expect(page.locator('#authButton')).to_have_text('Sign in');assert page.request.get(url+'/api/requests').status==401
            mark('Logout invalidates the browser session')
            page.locator('#authButton').click();page.locator('#loginUsername').fill('browserviewer');page.locator('#loginPassword').fill(viewer_secret);page.locator('#loginSubmit').click();expect(page.locator('#loginDialog')).not_to_be_visible();expect(page.locator('#createRequestButton')).to_be_disabled()
            me=page.request.get(url+'/api/me').json();blocked=page.request.post(url+'/api/requests',data={'parcel_uid':uid,'request_type':'information_request','summary':'Viewer must not write'},headers={'X-CSRF-Token':me['csrf_token']});assert blocked.status==403
            mark('Native viewer UI restrictions and server-side mutation rejection')
            page.locator('#authButton').click();page.locator('#tab-methodology').click();expect(page.locator('#methodStages tbody tr')).to_have_count(len(json.loads((DATA/'methodology.json').read_text())['stages']));expect(page.locator('#integrationList')).to_contain_text('not configured',ignore_case=True)
            mark('Methodology stages and truthful unconfigured-service indicators')
            page.locator('#tab-map').click();page.locator('#resetFilters').click();page.locator('#fitCase').click();page.set_viewport_size({'width':390,'height':844});page.wait_for_timeout(350)
            assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth+2'), 'Horizontal overflow on mobile'
            expect(page.locator('#mapCanvas')).to_be_visible();page.screenshot(path=str(OUT/f'{case.lower()}_mobile.png'),full_page=False);screenshots.append(f'{case.lower()}_mobile.png')
            mark('390px responsive layout without horizontal overflow')
            assert not errors,errors;mark('No uncaught browser JavaScript errors');browser.close()
        for name,h in original.items():assert hashlib.sha256((DATA/name).read_bytes()).hexdigest()==h
        mark('Source snapshot files unchanged after real browser review workflow')
        result={'case_study':case,'state':'passed','checks':checks,'check_count':len(checks),'browser':'Chrome Headless Shell159 / Playwright1.65.2','screenshots':screenshots,'temporary_review_fixtures_only':True,'private_credentials_distributed':False,'javascript_errors':errors}
        (OUT/'browser_test_results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
    finally:
        server.terminate()
        try:server.wait(timeout=10)
        except subprocess.TimeoutExpired:server.kill();server.wait()
        log.close()
