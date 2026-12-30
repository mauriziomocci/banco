import pathlib
from playwright.sync_api import sync_playwright, expect
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_context(viewport={'width':1100,'height':760},color_scheme='dark').new_page(); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(8000); e=[]; p.on('pageerror',lambda x:e.append('PAGE '+str(x)))
    p.goto('http://localhost:8799/'); p.fill('#username','dev');p.fill('#password','correct-horse-9');p.click('text=Entra'); p.locator('.welcome button').wait_for()
    # The list of a slow disk arrives while somebody writes the path: the letters stay in their field and the button under the pointer.
    held=[]; p.route('**/api/projects/folders/**',held.append); p.locator('.welcome button').click(); expect(p.locator('#folder-filter')).to_be_focused(); p.keyboard.type('zz'); p.click('dialog summary'); top=lambda: round(p.locator('dialog form button').bounding_box()['y'])
    p.click('#path'); p.keyboard.type('/tmp/one'); before=top(); expect(p.locator('.folders')).to_have_text('Leggo le cartelle…'); held[0].continue_(); p.unroute('**/api/projects/folders/**')
    p.locator('nav.path [aria-current]').wait_for(); p.keyboard.type('/two'); expect(p.locator('#path')).to_have_value('/tmp/one/two'); expect(p.locator('#folder-filter')).to_have_value('zz'); assert abs(top()-before)<2,(before,top())
    p.click('[aria-label=Disco]'); [p.click(f'.folders >> text="{name}"') for name in pathlib.Path('/tmp/banco-e2e').resolve().parts[1:]]
    expect(p.locator('.folders li').first).to_contain_text('git'); p.screenshot(path='f.png')
    # A folder that does not open leaves the list as it was, with its filter.
    p.fill('#folder-filter','tick'); p.route('**/api/projects/folders/**',lambda route: route.fulfill(status=409,json={'detail':'Cartella illeggibile.'})); p.click('[aria-label=Disco]'); p.locator('dialog >> text=Cartella illeggibile.').wait_for(); expect(p.locator('#folder-filter')).to_have_value('tick'); p.unroute('**/api/projects/folders/**')
    # The question names everything that may start by itself.
    p.click('[aria-label="Aggiungi ticketing-api"]'); expect(p.locator('dialog').last).to_contain_text('il suo Python, le verifiche, i comandi di avvio'); p.click('text=Mi fido, aggiungi'); expect(p.locator('dialog')).to_have_count(0); expect(p.locator('body')).to_contain_text('ticketing-api')
    p.reload(); p.select_option('select',label='Aggiungi progetto…'); expect(p.locator('.folders')).to_contain_text('Già presente'); print('ok',e)
