import asyncio, os
from playwright.async_api import async_playwright
BASE=os.environ.get('O3_TEST_URL','http://127.0.0.1:8000'); S='/home/claude/shots/'
ARGS = ['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']
async def main():
    ok=[]; bad=[]
    def check(n, c): (ok if c else bad).append(n); print(('PASS ' if c else 'FAIL ')+n)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=ARGS)
        for vp, tag in (({'width':1400,'height':900}, 'desktop'), ({'width':390,'height':844}, 'phone')):
            ctx = await b.new_context(viewport=vp); pg = await ctx.new_page(); errs=[]; pg.on('pageerror', lambda e: errs.append(str(e)))
            await pg.goto(BASE+'/signin'); await pg.fill('#in-id','ui_citizen'); await pg.fill('#in-pw',os.environ['O3_UI_PW']); await pg.press('#in-pw','Enter'); await pg.wait_for_url('**/app/**'); await pg.wait_for_timeout(2500)
            check(f'{tag}: 3D button on the map', await pg.locator('#map3d').is_visible())
            check(f'{tag}: buildings layer in the layer list', 'Buildings (OpenStreetMap' in await pg.inner_text('#layers'))
            await pg.goto(BASE+'/app/?feature=P-NY-II-233'); await pg.wait_for_selector('#landbox', timeout=20000); await pg.wait_for_timeout(4000)
            n = await pg.evaluate("() => { let n = 0; document.querySelectorAll('#layers input').forEach(()=>{}); return 0; }")
            await pg.screenshot(path=S+f'70_map_buildings_{tag}.png')
            await pg.click('#map3d'); await pg.wait_for_selector('#v3dc canvas', timeout=60000); await pg.wait_for_timeout(7000)
            check(f'{tag}: map-wide 3D drawn', await pg.evaluate("() => document.querySelector('#v3dc canvas').width > 100"))
            check(f'{tag}: 3D title', 'Buildings in 3D' in await pg.inner_text('#v3d'))
            await pg.screenshot(path=S+f'71_map3d_{tag}.png')
            check(f'{tag}: no page errors', not errs); print(errs[:3]); await ctx.close()
        await b.close()
    print(len(ok), 'passed', len(bad), 'failed', bad)
asyncio.run(main())
