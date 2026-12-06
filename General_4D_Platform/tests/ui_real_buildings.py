import os
import asyncio
from playwright.async_api import async_playwright
BASE=os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8000'); S='/home/claude/shots/'
ARGS = ['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']
def on_dialog(d):
    asyncio.ensure_future(d.accept('leasehold' if 'Tenure' in d.message else 'Examined in the browser check'))
async def login(b, user, pw, vp=None):
    ctx = await b.new_context(viewport=vp or {'width':1400,'height':900}); pg = await ctx.new_page()
    pg.on('dialog', on_dialog); errs=[]; pg.on('pageerror', lambda e: errs.append(str(e)))
    await pg.goto(BASE+'/signin'); await pg.fill('#in-id',user); await pg.fill('#in-pw',pw); await pg.press('#in-pw','Enter')
    await pg.wait_for_url('**/app/**'); await pg.wait_for_timeout(2000); return pg, errs
async def canvas(pg): return await pg.evaluate("() => { const c = document.querySelector('#v3dc canvas'); return !!c && c.width > 100; }")
async def main():
    ok=[]; bad=[]
    def check(n, c): (ok if c else bad).append(n); print(('PASS ' if c else 'FAIL ')+n)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=ARGS)
        ct, e1 = await login(b, 'ui_citizen', os.environ['O3_UI_PW'])
        await ct.goto(BASE+'/app/?feature=P-NY-II-233'); await ct.wait_for_selector('#landbox', timeout=20000); await ct.wait_for_timeout(1500)
        txt = await ct.inner_text('#landbox')
        check('Muitungu building listed with 5 storeys', 'Muitungu building' in txt and '5 storeys' in txt)
        check('building spans P-NY-II-234', 'also on P-NY-II-234' in txt)
        check('citizen can draft from a building', await ct.locator('[data-draft]').count() >= 1)
        await ct.locator('#landbox h2', has_text='Buildings').scroll_into_view_if_needed(); await ct.screenshot(path=S+'50_buildings_panel.png')
        await ct.click('#bld3d'); await ct.wait_for_selector('#v3dc canvas', timeout=60000); await ct.wait_for_timeout(7000)
        check('3D view of real buildings', await canvas(ct)); check('OSM attribution in 3D note', 'OpenStreetMap' in await ct.inner_text('#v3dnote'))
        await ct.screenshot(path=S+'51_3d_osm_buildings.png'); await ct.click('#v3dclose')
        # surveyor drafts a sectional plan from Pamki House, checks and lodges it
        sv, e2 = await login(b, 'ui_surveyor', os.environ['O3_UI_PW'])
        await sv.goto(BASE+'/app/?feature=P-NY-II-69'); await sv.wait_for_selector('[data-draft]', timeout=20000)
        check('Pamki House on P-NY-II-69', 'Pamki House' in await sv.inner_text('#landbox'))
        await sv.click('[data-draft] >> nth=0'); await sv.wait_for_selector('#pl_check', timeout=15000); await sv.wait_for_timeout(800)
        check('draft loaded into the lodgement form', 'Draft sectional plan from Pamki House' in await sv.inner_text('#pl_out') and await sv.input_value('#pl_type') == 'sectional')
        await sv.fill('#pl_no', 'DRAFT PAMKI 1'); await sv.click('#pl_check'); await sv.wait_for_selector('table.report', timeout=30000)
        out = await sv.inner_text('#pl_out')
        check('Form SP 4 schedule shown', 'Unit schedule (Form SP 4)' in out and '10,000' in out)
        check('regulation checks reported', 'unit factors' in out and 'common property' in out)
        await sv.screenshot(path=S+'52_draft_check.png')
        await sv.click('#pl_3d'); await sv.wait_for_selector('#v3dc canvas', timeout=60000); await sv.wait_for_timeout(6000)
        check('draft drawn in 3D', await canvas(sv)); await sv.screenshot(path=S+'53_draft_3d.png'); await sv.click('#v3dclose')
        await sv.click('#pl_lodge'); await sv.wait_for_timeout(4000)
        check('draft lodged', 'lodged' in await sv.inner_text('#pl_out'))
        # registrar approves, then registers it
        rg, e3 = await login(b, 'ui_registrar', os.environ['O3_UI_PW'])
        await rg.click('#reviewtab'); await rg.wait_for_selector('[data-pd]', timeout=15000)
        row = rg.locator('tr', has_text='DRAFT PAMKI 1').first
        await row.locator('[data-d="approved"]').click(); await rg.wait_for_timeout(4000)
        await rg.wait_for_selector('[data-reg]', timeout=15000)
        await rg.locator('tr', has_text='P-NY-II-69').first.locator('[data-reg]').click(); await rg.wait_for_timeout(4000)
        out = await rg.inner_text('#pl_out'); check('the incomplete draft cannot be registered (uses, common property)', 'cannot be registered' in out and 'Form SP 4' in out)
        await rg.screenshot(path=S+'54a_register_refused.png')
        # the complete demonstration plan (unit numbers, factors, uses, common property) is lodged, approved and registered
        await sv.goto(BASE+'/app/?feature=P-NY-II-183'); await sv.wait_for_selector('#lodgefor', timeout=20000); await sv.click('#lodgefor'); await sv.wait_for_selector('#pl_file')
        await sv.select_option('#pl_type', 'sectional'); await sv.set_input_files('#pl_file', os.path.join(os.path.dirname(__file__), 'fixtures', 'sectional_demo_P-NY-II-183.geojson')); await sv.fill('#pl_no', 'DEMO SP COMPLETE')
        await sv.click('#pl_lodge'); await sv.wait_for_timeout(5000); check('complete plan lodged', 'lodged' in await sv.inner_text('#pl_out'))
        await rg.click('#searchtab') if await rg.locator('#searchtab').count() else None
        await rg.goto(BASE+'/app/'); await rg.wait_for_timeout(2500); await rg.click('#reviewtab'); await rg.wait_for_selector('[data-pd]', timeout=15000)
        await rg.locator('tr', has_text='DEMO SP COMPLETE').first.locator('[data-d="approved"]').click(); await rg.wait_for_timeout(4000)
        await rg.locator('tr', has_text='DEMO SP COMPLETE').first.locator('[data-reg]').click(); await rg.wait_for_timeout(4000)
        st = await rg.inner_text('#status'); check('registered from the Review tab', 'registered as P-NY-II-183/SP' in st)
        await rg.goto(BASE+'/app/?feature=P-NY-II-183'); await rg.wait_for_selector('#landbox', timeout=20000); await rg.wait_for_timeout(2500)
        txt = await rg.inner_text('#landbox')
        check('parcel shows the sectional plan register', 'Sectional plan register' in txt and 'P-NY-II-183/SP' in txt and '/U4' in txt and 'residential' in txt)
        await rg.locator('#landbox h2', has_text='Sectional plan register').scroll_into_view_if_needed(); await rg.screenshot(path=S+'54_register.png')
        # admin sees the import tool
        ad, e4 = await login(b, 'admin', os.environ['O3_TEST_ADMIN_PW'])
        await ad.click('#reviewtab'); await ad.wait_for_selector('#bld_fetch', timeout=15000)
        check('admin import tool with counts', 'Nyeri:' in await ad.inner_text('#plansbox'))
        await ad.click('#langbtn'); await ad.wait_for_timeout(1500)
        check('Kiswahili import label', 'Leta kutoka OpenStreetMap' in await ad.inner_text('#plansbox'))
        errs = e1 + e2 + e3 + e4; check('no page errors', not errs); print(errs[:5])
        await b.close()
    print(len(ok), 'passed', len(bad), 'failed', bad)
asyncio.run(main())
