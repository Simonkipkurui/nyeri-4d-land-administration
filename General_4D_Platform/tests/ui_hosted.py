"""Browser check of the hosted sign-in flow: protected page -> sign-in -> map -> admin accounts -> sign out."""
import os, asyncio
from playwright.async_api import async_playwright
B = os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8100'); PW = os.environ['O3_TEST_ADMIN_PW']; OUT = os.environ.get('O3_SHOT_DIR', '.')
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await b.new_page(viewport=dict(width=1400, height=860)); errs = []
        pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.goto(B + '/app/'); assert '/signin' in pg.url, pg.url
        await pg.screenshot(path=f'{OUT}/ui23_signin.png'); print('1 redirected to', pg.url)
        await pg.fill('#in-id', 'admin'); await pg.fill('#in-pw', PW); await pg.click('#f-in button[type=submit]')
        await pg.wait_for_url('**/app/**', timeout=20000); await pg.wait_for_timeout(4000)
        print('2 signed in ->', pg.url, '| test-accounts text visible:', await pg.locator('text=Test accounts').count())
        await pg.screenshot(path=f'{OUT}/ui24_hosted_map.png')
        tabs = pg.locator('#admintab')
        if await tabs.count(): await tabs.first.click(); await pg.wait_for_timeout(2500)
        await pg.screenshot(path=f'{OUT}/ui25_accounts.png', full_page=False)
        print('3 accounts rows:', await pg.locator('#admin table tr').count())
        out = pg.locator('#loginbtn')
        print('  button text:', await out.first.text_content(), '| cookies before:', [c['name'] for c in await pg.context.cookies()])
        if await out.count(): await out.first.click(); await pg.wait_for_timeout(2500)
        print('  after click url:', pg.url, '| cookies:', [c['name'] for c in await pg.context.cookies()])
        await pg.goto(B + '/app/'); print('4 after sign-out ->', pg.url); print('page errors:', errs)
        await b.close()
asyncio.run(main())
