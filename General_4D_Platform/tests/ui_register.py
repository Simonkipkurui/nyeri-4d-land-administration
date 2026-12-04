"""Browser test of self-service accounts: sign-in page, 4-step registration with phone code, errors, Kiswahili, mobile,
sign-in by ID / phone / e-mail, forgotten password. Screenshots to O3_SHOT_DIR."""
import asyncio, os, random, json, httpx
from playwright.async_api import async_playwright
B = os.environ.get('O3_TEST_URL', 'http://127.0.0.1:8200'); OUT = os.environ.get('O3_SHOT_DIR', '/tmp'); R = []
def ok(name, cond, d=''): R.append((name, bool(cond))); print('PASS' if cond else 'FAIL', name, d)
idn = str(random.randint(20000000, 39999999)); ph = '07' + str(random.randint(10000000, 99999999)); em = f'wanjiru{idn[-4:]}@example.org'; pw = 'Shamba2026kazi'
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(); pg = await b.new_page(viewport=dict(width=1360, height=900)); errs = []
        pg.on('pageerror', lambda e: errs.append(str(e)))
        await pg.goto(B + '/app/'); ok('protected page goes to sign-in', '/signin' in pg.url, pg.url)
        await pg.wait_for_timeout(400); await pg.screenshot(path=f'{OUT}/ui26_signin_desktop.png')
        await pg.click('#t-in'); await pg.click('#f-in button[type=submit]')
        ok('empty sign-in shows error summary', await pg.locator('#v-in .summary').is_visible())
        await pg.click('#t-up'); await pg.screenshot(path=f'{OUT}/ui27_create_step1.png')
        await pg.click('#f1 button[type=submit]')
        await pg.fill('#id_number', '12ab'); await pg.fill('#first_name', 'W'); await pg.fill('#phone', '12345'); await pg.click('#f2 button[type=submit]')
        await pg.wait_for_selector('#v-up .summary:not([hidden])'); n = await pg.locator('#v-up .summary li').count()
        ok('invalid details list every problem', n >= 5, n); await pg.screenshot(path=f'{OUT}/ui28_create_errors.png')
        await pg.fill('#id_number', idn); await pg.fill('#first_name', 'Wanjiru'); await pg.fill('#last_name', 'Kamau'); await pg.fill('#birth_year', '1990')
        await pg.fill('#phone', ph); await pg.fill('#email', em); await pg.click('#f2 button[type=submit]')
        await pg.wait_for_selector('#f3:not([hidden])'); code = (await pg.text_content('#tc')).strip()
        ok('code step shows masked number and test-mode code', len(code) == 6 and '•••' in await pg.text_content('#masked'), await pg.text_content('#masked'))
        await pg.screenshot(path=f'{OUT}/ui29_create_code.png')
        await pg.fill('#code', '000000' if code != '000000' else '111111'); await pg.click('#f3 button[type=submit]')
        await pg.wait_for_selector('#v-up .summary:not([hidden])'); ok('wrong code is refused with tries left', 'tries left' in (await pg.text_content('#v-up .summary')))
        await pg.fill('#code', code); await pg.click('#f3 button[type=submit]'); await pg.wait_for_selector('#f4:not([hidden])')
        await pg.fill('#password', 'short'); await pg.wait_for_timeout(100)
        ok('password rules react while typing', await pg.locator('[data-rule=len].ok').count() == 0)
        await pg.fill('#password', pw); await pg.fill('#password2', pw); await pg.click('.prof summary'); await pg.select_option('#profession', 'surveyor'); await pg.fill('#profession_reg_no', 'LS/1234')
        await pg.click('#f4 button[type=submit]'); await pg.wait_for_selector('#v-up .summary:not([hidden])')
        ok('consent is required', 'privacy' in (await pg.text_content('#v-up .summary')).lower())
        await pg.check('#consent'); await pg.screenshot(path=f'{OUT}/ui30_create_password.png'); await pg.click('#f4 button[type=submit]')
        await pg.wait_for_selector('#done:not([hidden])'); ok('account created, professional note shown', await pg.locator('#profnote').is_visible())
        await pg.screenshot(path=f'{OUT}/ui31_create_done.png')
        await pg.click('#enter'); await pg.wait_for_url('**/app/**', timeout=20000); await pg.wait_for_timeout(1500)
        ok('new user lands in the platform signed in', 'Wanjiru Kamau' in await pg.text_content('#whoami'), await pg.text_content('#whoami'))
        await pg.click('#loginbtn'); await pg.wait_for_timeout(1200)
        for label, ident in (('ID number', idn), ('mobile number', '+254 ' + ph[1:4] + ' ' + ph[4:]), ('e-mail', em.upper())):
            await pg.goto(B + '/signin'); await pg.fill('#in-id', ident); await pg.fill('#in-pw', pw); await pg.click('#f-in button[type=submit]')
            try: await pg.wait_for_url('**/app/**', timeout=15000); ok(f'sign in with {label}', True)
            except Exception: ok(f'sign in with {label}', False, await pg.text_content('#v-in .summary'))
            await pg.click('#loginbtn'); await pg.wait_for_timeout(1000)
        # forgotten password
        await pg.goto(B + '/signin#forgot'); await pg.fill('#fg-id', idn); await pg.click('#g1 button[type=submit]'); await pg.wait_for_selector('#g2:not([hidden])')
        c2 = (await pg.text_content('#fg-tc')).strip(); await pg.fill('#fg-code', c2); await pg.fill('#fg-pw', 'Mpya2026nenosiri'); await pg.click('#g2 button[type=submit]')
        await pg.wait_for_selector('#fg-done:not([hidden])'); ok('password reset with SMS code', True)
        await pg.goto(B + '/signin'); await pg.fill('#in-id', em); await pg.fill('#in-pw', pw); await pg.click('#f-in button[type=submit]'); await pg.wait_for_timeout(1500)
        ok('old password no longer works', '/signin' in pg.url)
        # duplicate registration
        await pg.goto(B + '/signin#create'); await pg.click('#f1 button[type=submit]'); await pg.fill('#id_number', idn); await pg.fill('#first_name', 'Jane'); await pg.fill('#last_name', 'Doe')
        await pg.fill('#birth_year', '1985'); await pg.fill('#phone', '0700' + idn[-6:]); await pg.fill('#email', 'other' + idn + '@example.org'); await pg.click('#f2 button[type=submit]')
        await pg.wait_for_selector('#v-up .summary:not([hidden])'); ok('the same ID number cannot open a second account', 'already exists' in await pg.text_content('#v-up .summary'))
        # Kiswahili and organisation labels
        await pg.goto(B + '/signin'); await pg.click('[data-lang=sw]'); await pg.wait_for_timeout(200); ok('Kiswahili', await pg.text_content('#t-up') == 'Fungua akaunti')
        await pg.screenshot(path=f'{OUT}/ui32_signin_sw.png'); await pg.click('[data-lang=en]')
        # mobile
        m = await b.new_page(viewport=dict(width=390, height=844), is_mobile=True, has_touch=True); await m.goto(B + '/signin'); await m.wait_for_timeout(300)
        await m.screenshot(path=f'{OUT}/ui33_signin_mobile.png', full_page=False)
        await m.click('#t-up'); await m.click('#f1 button[type=submit]'); await m.wait_for_timeout(200); await m.screenshot(path=f'{OUT}/ui34_create_mobile.png')
        ok('no page errors', not errs, errs)
        await b.close()
asyncio.run(main())
print(sum(x[1] for x in R), '/', len(R)); json.dump(dict(cases=[dict(test=a, passed=b) for a, b in R]), open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'results_register_ui.json'), 'w'), indent=1)
