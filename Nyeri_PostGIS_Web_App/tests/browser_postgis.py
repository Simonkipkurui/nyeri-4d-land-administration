"""Real-browser tests of the private PostGIS-backed application. Disposable fixture accounts only."""
from pathlib import Path
import os,sys,json,secrets,socket,subprocess,time,tempfile
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import httpx
from playwright.sync_api import sync_playwright,expect
from app.pg_store import make_pool,dataset_identity
from app.data import DataStore
from app.pg_runtime import PgRuntime
OUT=ROOT/'docs/fullstack_tests/browser';OUT.mkdir(parents=True,exist_ok=True)
options=json.loads(Path(os.environ['BROWSER_OPTIONS_FILE']).read_text());pool=make_pool(os.environ['PG_FULLSTACK_TEST_DSN']);pool.open()
identity=dataset_identity(DataStore(ROOT/'data'));db=PgRuntime(pool,identity)
username='browser_'+secrets.token_hex(5);secret=secrets.token_urlsafe(24);db.create_user(username,secret,'reviewer');pool.close()
with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
env=os.environ.copy();env.update(DATA_BACKEND='postgis',DATABASE_URL=os.environ['PG_APP_TEST_DSN'],APP_MODE='local',REQUIRE_LOGIN='true',NYERI_SECURE_COOKIE='false')
if options.get('ld'):os.environ['LD_LIBRARY_PATH']=options['ld']
log=(OUT/'server.log').open('w');server=subprocess.Popen([sys.executable,'-I',str(ROOT/'app/manage.py'),'serve','--port',str(port)],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
url=f'http://127.0.0.1:{port}';checks=[];errors=[]
def mark(s):checks.append(s);print('PASS',s,flush=True)
try:
    for _ in range(120):
        try:
            if httpx.get(url+'/api/health',timeout=1).status_code==200:break
        except httpx.HTTPError:pass
        if server.poll() is not None:raise RuntimeError('API stopped; inspect server.log')
        time.sleep(.25)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(headless=True,executable_path=options['executable_path'],args=options['args'])
        page=browser.new_page(viewport={'width':1440,'height':1000});page.on('pageerror',lambda e:errors.append(str(e)))
        page.goto(url,wait_until='networkidle');expect(page.locator('#mapEmptyTitle')).to_have_text('Private research workspace')
        assert page.request.get(url+'/api/map').status==401
        assert page.locator('#featureResults button').count()==0;mark('Anonymous browser receives no cadastral or RTK data')
        page.locator('#authButton').click();page.locator('#loginUsername').fill(username);page.locator('#loginPassword').fill(secret);page.locator('#loginSubmit').click()
        expect(page.locator('#mapEmpty')).to_be_hidden(timeout=15000);expect(page.locator('#caseTitle')).to_contain_text('Nyeri')
        assert page.locator('#featureResults button').count()>0;mark('Real cookie login unlocks the PostGIS parcel/RTK map')
        page.screenshot(path=str(OUT/'private_map.png'))
        uid=page.request.get(url+'/api/map').json()['parcels']['features'][0]['id'];page.locator('#featureSearch').fill(uid)
        expect(page.locator('#featureResults button')).to_have_count(1);page.locator('#featureResults button').click();expect(page.locator('#inspector')).to_contain_text(uid);mark('Source UID search and database parcel detail')
        page.locator('#tab-evidence').click();expect(page.locator('#evidenceMessage')).to_contain_text('Saved evidence loaded',timeout=10000)
        expect(page.locator('#sourceAdequacy tbody tr')).to_have_count(16);expect(page.locator('#accuracyEvidence')).to_contain_text('Unavailable: no eligible reference evidence')
        assert page.locator('#evidenceDownloads a').count()==4;mark('Time/height gaps, 16 source strata and no fabricated RMSE')
        page.screenshot(path=str(OUT/'time_validation.png'))
        page.locator('#sourceAdequacy button').first.click();expect(page.locator('#spatialWorkspace')).to_be_visible();mark('Source-stratified evidence navigates to the actual parcel map')
        page.locator('#tab-eo').click();expect(page.locator('#eoStatus')).to_contain_text('Completed',ignore_case=True)
        expect(page.locator('#eoLayers input')).to_have_count(11);page.locator('#eoLayers input').first.check()
        expect(page.locator('#mapCaption')).not_to_contain_text('/ loading',timeout=15000)
        assert 'could not be loaded' not in page.locator('#eoLegend').inner_text();mark('Authenticated EO asset and geographic raster overlay')
        page.screenshot(path=str(OUT/'private_eo.png'))
        page.locator('#tab-gazetteer').click();expect(page.locator('#gazResults button').first).to_be_visible();page.locator('#gazResults button').first.click();expect(page.locator('#inspector')).to_contain_text('Source-derived');mark('PostGIS source gazetteer linkage')
        page.locator('#tab-review').click();page.locator('#requestUid').fill(uid);page.locator('#requestSummary').fill('Temporary real-browser fixture; not cadastral evidence');page.locator('#createRequestButton').click()
        expect(page.locator('#requestDetail .timeline li')).to_have_count(1)
        page.locator('#eventAction').select_option('start_review');page.locator('#eventNotes').fill('Synthetic workflow test');page.locator('#requestDetail').get_by_role('button',name='Append event',exact=True).click()
        expect(page.locator('#requestDetail .timeline li')).to_have_count(2);mark('Authenticated browser writes persist in the PostgreSQL ledger')
        page.locator('#tab-map').click();page.set_viewport_size({'width':390,'height':844});page.wait_for_timeout(300)
        assert page.evaluate('document.documentElement.scrollWidth<=window.innerWidth+2');page.screenshot(path=str(OUT/'private_mobile.png'));mark('390px layout without horizontal overflow')
        page.locator('#authButton').click();expect(page.locator('#mapEmptyTitle')).to_have_text('Private research workspace',timeout=10000)
        assert page.request.get(url+'/api/map').status==401 and page.locator('#featureResults button').count()==0;mark('Logout clears browser data and denies private API access')
        assert not errors,errors;mark('No uncaught browser JavaScript errors');browser.close()
    (OUT/'results.json').write_text(json.dumps({'state':'passed','checks':checks,'check_count':len(checks),'javascript_errors':errors,'browser':'Chromium153 / Playwright1.65.2','real_postgis':True,'cloud_https_tested':False,'temporary_fixtures_only':True},indent=2))
finally:
    server.terminate()
    try:server.wait(timeout=10)
    except subprocess.TimeoutExpired:server.kill();server.wait()
    log.close()
