import asyncio, os
from playwright.async_api import async_playwright
BASE=os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8000'); S='/home/claude/shots/'
ARGS = ['--no-sandbox', '--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist']
async def main():
    ok=[]; bad=[]
    def check(n, c): (ok if c else bad).append(n); print(('PASS ' if c else 'FAIL ')+n)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path='/usr/bin/google-chrome', args=ARGS)
        for vp, tag in (({'width':1400,'height':900}, 'desktop'), ({'width':390,'height':844}, 'phone')):
            ctx = await b.new_context(viewport=vp); pg = await ctx.new_page(); errs=[]; pg.on('pageerror', lambda e: errs.append(str(e)))
            await pg.goto(BASE+'/signin'); await pg.fill('#in-id','ui_citizen'); await pg.fill('#in-pw',os.environ['O3_UI_PW']); await pg.press('#in-pw','Enter'); await pg.wait_for_url('**/app/**'); await pg.wait_for_timeout(2000)
            check(f'{tag}: citizen sees the Check a plan tab', await pg.locator('#reviewtab').is_visible() and 'Check a plan' in await pg.inner_text('#reviewtab'))
            await pg.goto(BASE+'/app/?feature=P-NY-II-69'); await pg.wait_for_selector('[data-draft]', state='attached', timeout=20000); await pg.wait_for_timeout(1000)
            check(f'{tag}: 3D button and draft button for a citizen', await pg.locator('#bld3d').count() == 1 and await pg.locator('[data-draft]').count() >= 1)
            await pg.locator('[data-draft] >> nth=0').click(); await pg.wait_for_selector('#pl_check', timeout=15000)
            check(f'{tag}: no Lodge button for a citizen', await pg.locator('#pl_lodge').count() == 0)
            check(f'{tag}: explains who can lodge', 'Only a licensed surveyor can lodge' in await pg.inner_text('#plansbox'))
            await pg.click('#pl_check'); await pg.wait_for_selector('table.report', timeout=30000)
            check(f'{tag}: citizen gets the check report with Form SP 4', 'Unit schedule (Form SP 4)' in await pg.inner_text('#pl_out'))
            await pg.locator('#pl_3d').scroll_into_view_if_needed(); await pg.click('#pl_3d'); await pg.wait_for_selector('#v3dc canvas', timeout=60000); await pg.wait_for_timeout(5000)
            check(f'{tag}: 3D drawn', await pg.evaluate("() => document.querySelector('#v3dc canvas').width > 100"))
            await pg.screenshot(path=S+f'60_citizen_{tag}.png')
            check(f'{tag}: no page errors', not errs); await ctx.close()
        await b.close()
    print(len(ok), 'passed', len(bad), 'failed', bad)
asyncio.run(main())
