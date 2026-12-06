import asyncio, os
from playwright.async_api import async_playwright
BASE=os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8000'); S='/home/claude/shots/'
ARGS = ['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']
async def main():
    ok=[]; bad=[]
    def check(n, c): (ok if c else bad).append(n); print(('PASS ' if c else 'FAIL ')+n)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=ARGS)
        ctx = await b.new_context(viewport={'width':1400,'height':900}); pg = await ctx.new_page(); errs=[]; pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.goto(BASE+'/signin'); await pg.fill('#in-id','ui_citizen'); await pg.fill('#in-pw',os.environ['O3_UI_PW']); await pg.press('#in-pw','Enter'); await pg.wait_for_url('**/app/**'); await pg.wait_for_timeout(2000)
        await pg.goto(BASE+'/app/?feature=P-KS-III-213'); await pg.wait_for_selector('#landbox', timeout=20000); await pg.wait_for_timeout(5000)
        txt = await pg.inner_text('#landbox'); check('Kisii parcel lists Google/Microsoft/OSM buildings', 'Buildings' in txt and ('Google Open Buildings' in txt or 'OpenStreetMap' in txt))
        await pg.screenshot(path=S+'80_kisii_map_buildings.png')
        n = await pg.evaluate("() => document.querySelectorAll('#layers input').length"); 
        await pg.click('#map3d'); await pg.wait_for_selector('#v3dc canvas', timeout=60000); await pg.wait_for_timeout(9000)
        check('Kisii 3D drawn', await pg.evaluate("() => document.querySelector('#v3dc canvas').width > 100"))
        check('ground from Copernicus DEM', 'Copernicus DEM' in await pg.inner_text('#v3dnote'))
        await pg.screenshot(path=S+'81_kisii_3d_terrain.png'); await pg.click('#v3dclose')
        await pg.goto(BASE+'/app/?feature=P-NY-II-233'); await pg.wait_for_selector('#landbox', timeout=20000); await pg.wait_for_timeout(3000)
        await pg.click('#bld3d'); await pg.wait_for_selector('#v3dc canvas', timeout=60000); await pg.wait_for_timeout(7000)
        check('Nyeri parcel 3D on terrain', 'Copernicus DEM' in await pg.inner_text('#v3dnote'))
        await pg.screenshot(path=S+'82_nyeri_parcel_terrain.png')
        await pg.click('#v3dclose')
        await pg.select_option('#v3dyear', '2016') if await pg.locator('#v3dyear').count() else None
        await pg.click('#reviewtab'); await pg.wait_for_selector('#plansbox', timeout=20000); await pg.wait_for_timeout(2500)
        txt = await pg.inner_text('#plansbox'); check('Objective 2 list of buildings that rose', 'rose by a storey or more' in txt and 'new since 2016' in txt)
        await pg.locator('#plansbox h2', has_text='rose by a storey').scroll_into_view_if_needed(); await pg.screenshot(path=S+'83_vertical_change.png')
        await pg.goto(BASE+'/app/?feature=P-NY-II-233'); await pg.wait_for_selector('#bld3d', timeout=20000); await pg.click('#bld3d'); await pg.wait_for_selector('#v3dyear', timeout=60000); await pg.wait_for_timeout(5000)
        await pg.select_option('#v3dyear', '2016'); await pg.wait_for_timeout(3000); await pg.screenshot(path=S+'84_year_2016.png')
        await pg.select_option('#v3dyear', '2023'); await pg.wait_for_timeout(3000); await pg.screenshot(path=S+'85_year_2023.png')
        check('year selector 2016-2023 in 3D', await pg.locator('#v3dyear option').count() == 9)
        check('no page errors', not errs); print(errs[:3])
        await b.close()
    print(len(ok), 'passed', len(bad), 'failed', bad)
asyncio.run(main())
