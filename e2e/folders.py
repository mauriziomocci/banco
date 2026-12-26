import pathlib
from playwright.sync_api import sync_playwright, expect
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_context(viewport={'width':1100,'height':760},color_scheme='dark').new_page(); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(8000); e=[]; p.on('pageerror',lambda x:e.append(str(x)))
    p.goto('http://localhost:8799/'); p.fill('#username','dev');p.fill('#password','correct-horse-9');p.click('text=Entra'); p.locator('.welcome button').click()
    p.click('[aria-label=Disco]'); [p.click(f'.folders >> text="{name}"') for name in pathlib.Path('/tmp/banco-e2e').resolve().parts[1:]]
    expect(p.locator('.folders li').first).to_contain_text('git'); p.screenshot(path='f.png')
    p.click('[aria-label="Aggiungi ticketing-api"]'); p.click('text=Mi fido, aggiungi'); expect(p.locator('dialog')).to_have_count(0); expect(p.locator('body')).to_contain_text('ticketing-api')
    p.reload(); p.select_option('select',label='Aggiungi progetto…'); expect(p.locator('.folders')).to_contain_text('Già presente'); print('ok',e)
