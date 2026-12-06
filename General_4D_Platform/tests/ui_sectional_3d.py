import os
import asyncio, json, requests
from playwright.async_api import async_playwright
BASE=os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8000'); S='/home/claude/shots/'; FID='P-NY-II-183'
admin = {'Authorization': 'Bearer ' + requests.post(BASE+'/api/auth/login', json=dict(username='admin', password=os.environ['O3_TEST_ADMIN_PW'])).json()['access_token']}
r = requests.post(BASE+'/api/admin/users', headers=admin, json=dict(username='ui_citizen', display_name='UI citizen', email='ui_citizen@example.invalid', role='citizen', password=os.environ['O3_UI_PW']))
print('citizen account', r.status_code)
import sys
PHONE_ONLY = 'phone' in sys.argv
ARGS = ['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']
async def login(b, user, pw, vp=None):
    ctx = await b.new_context(viewport=vp or {'width':1400,'height':900}); pg = await ctx.new_page()
    pg.on('dialog', lambda d: asyncio.ensure_future(d.accept('Sectional plan examined in the browser check')))
    errs=[]; pg.on('pageerror', lambda e: errs.append(str(e)))
    await pg.goto(BASE+'/signin'); await pg.fill('#in-id',user); await pg.fill('#in-pw',pw); await pg.press('#in-pw','Enter')
    await pg.wait_for_url('**/app/**'); await pg.wait_for_timeout(2000); return pg, errs
async def entities(pg): return await pg.evaluate("() => { const c = document.querySelector('#v3dc canvas'); return !!c && c.width > 100; }")
async def main():
    ok=[]; bad=[]
    def check(n, c): (ok if c else bad).append(n); print(('PASS ' if c else 'FAIL ')+n)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=ARGS)
        sv, e1 = await login(b, 'ui_surveyor', os.environ['O3_UI_PW'])
        await sv.goto(BASE+f'/app/?feature={FID}'); await sv.wait_for_timeout(3500); await sv.wait_for_selector('#lodgefor', timeout=10000)
        await sv.click('#lodgefor'); await sv.wait_for_selector('#pl_file', timeout=10000)
        check('datum hidden for subdivisions', await sv.is_hidden('#pl_sect'))
        await sv.select_option('#pl_type', 'sectional'); check('datum shown for sectional', await sv.is_visible('#pl_datum'))
        await sv.set_input_files('#pl_file', os.path.join(os.path.dirname(__file__), 'fixtures', 'sectional_demo_P-NY-II-183.geojson')); await sv.fill('#pl_no', 'DEMO SP 1')
        await sv.click('#pl_check'); await sv.wait_for_selector('table.report', timeout=20000)
        out = await sv.inner_text('#pl_out'); check('3D overlap check in report', '3D overlap' in out); check('3D button offered', await sv.is_visible('#pl_3d'))
        await sv.click('#pl_out details summary'); await sv.wait_for_timeout(300)
        check('report lists levels and heights', 'Floor–ceiling' in await sv.inner_text('#pl_out'))
        await sv.screenshot(path=S+'40_sectional_check.png')
        await sv.click('#pl_3d'); await sv.wait_for_selector('#v3dc canvas', timeout=60000); await sv.wait_for_timeout(6000)
        check('Cesium canvas drawn', await entities(sv))
        n = await sv.evaluate("() => document.querySelectorAll('#v3dlevel option').length"); check('level filter has 3 levels', n == 4)
        await sv.screenshot(path=S+'41_3d_check.png')
        await sv.check('#v3dspread'); await sv.wait_for_timeout(2500); await sv.screenshot(path=S+'42_3d_spread.png')
        await sv.uncheck('#v3dspread'); await sv.select_option('#v3dlevel', '2'); await sv.wait_for_timeout(2500); await sv.screenshot(path=S+'43_3d_level2.png')
        await sv.click('#v3dclose'); check('3D view closes', await sv.locator('#v3d').count() == 0)
        await sv.click('#pl_lodge'); await sv.wait_for_timeout(4000)
        out = await sv.inner_text('#pl_out'); check('sectional plan lodged', 'PL-NY-' in out and 'lodged' in out)
        # registrar approves
        rg, e2 = await login(b, 'ui_registrar', os.environ['O3_UI_PW'])
        await rg.click('#reviewtab'); await rg.wait_for_selector('[data-pd]', timeout=15000)
        await rg.click('[data-pd][data-d="approved"] >> nth=0'); await rg.wait_for_timeout(4000)
        check('registrar approved', 'approved' in await rg.inner_text('#status'))
        # a citizen sees the approved units on the parcel and opens 3D
        ct, e3 = await login(b, 'ui_citizen', os.environ['O3_UI_PW'])
        await ct.goto(BASE+f'/app/?feature={FID}'); await ct.wait_for_timeout(4000); await ct.wait_for_selector('[data-u3]', timeout=15000)
        txt = await ct.inner_text('#landbox'); check('citizen sees sectional units', 'Sectional units (3D)' in txt and '4 unit(s) on 3 level(s)' in txt)
        await ct.screenshot(path=S+'44_parcel_units.png')
        await ct.click('[data-u3] >> nth=0'); await ct.wait_for_selector('#v3dc canvas', timeout=60000); await ct.wait_for_timeout(6000)
        check('citizen 3D view drawn', await entities(ct)); check('parcel outline + honest note', 'not a registered sectional title' in await ct.inner_text('#v3dnote'))
        await ct.screenshot(path=S+'45_3d_citizen.png')
        await ct.click('#v3dclose'); await ct.click('#langbtn'); await ct.wait_for_timeout(2500)
        check('Kiswahili 3D labels', 'Sehemu za jengo (3D)' in await ct.inner_text('#info') and 'Tazama kwa 3D' in await ct.inner_text('#info'))
        await ct.click('[data-u3] >> nth=0'); await ct.wait_for_selector('#v3dc canvas', timeout=60000); await ct.wait_for_timeout(4000)
        check('Kiswahili 3D bar', 'Funga' in await ct.inner_text('#v3d')); await ct.screenshot(path=S+'46_3d_sw.png')
        # phone
        ph, e4 = await login(b, 'ui_citizen', os.environ['O3_UI_PW'], {'width':390,'height':844}); e3 += e4
        await ph.goto(BASE+f'/app/?feature={FID}'); await ph.wait_for_timeout(4000); await ph.wait_for_selector('[data-u3]', state='attached', timeout=15000)
        await ph.locator('[data-u3] >> nth=0').scroll_into_view_if_needed()
        await ph.click('[data-u3] >> nth=0'); await ph.wait_for_selector('#v3dc canvas', timeout=60000); await ph.wait_for_timeout(4000)
        await ph.screenshot(path=S+'47_3d_phone.png'); check('phone 3D drawn', await entities(ph))
        errs = e1 + e2 + e3; check('no page errors', not errs); print(errs[:5])
        await b.close()
    print(len(ok), 'passed', len(bad), 'failed', bad)
asyncio.run(main())
