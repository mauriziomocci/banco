from playwright.sync_api import sync_playwright, expect
errors=[]
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1600,'height':1000},color_scheme='dark')
    p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}])
    p.on('console',lambda m:m.type in('error','warning') and errors.append(m.text)); p.on('pageerror',lambda e:errors.append('PAGE '+str(e)))
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','maurizio');p.fill('#password','correct-horse-9');p.fill('#password-again','nope'); p.click('.primary')
    expect(p.locator('[role=alert]')).to_contain_text('diverse'); p.screenshot(path='/tmp/signup.png'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path','/tmp/banco-e2e/ticketing-api'); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi')
    p.locator('.talk .start').wait_for(); p.wait_for_timeout(500)
    p.click('.menubar >> text=Vista'); p.click('.menubar .menu >> text=Terminale'); expect(p.locator('.window[aria-label=Terminale]')).to_be_visible()
    p.locator('.tree [role=treeitem]',has_text='manage.py').dblclick(); p.locator('.cm-line').first.click(); p.keyboard.type('# x\n')
    p.click('.menubar >> text=Modifica'); p.hover('.menubar >> text=Codice'); expect(p.locator('.menubar .menu')).to_contain_text('Riformatta'); p.keyboard.press('Escape'); expect(p.locator('.menubar .menu')).to_have_count(0)
    p.click('.menubar >> text=Modifica'); p.click('.menubar .menu >> text=Annulla'); p.click('.menubar >> text=Modifica'); p.click('.menubar .menu >> text=Annulla'); p.wait_for_timeout(300); print(repr(p.locator('.cm-content').inner_text()[:80])); assert '# x' not in p.locator('.cm-content').inner_text()
    p.click('.menubar >> text=Aiuto'); p.click('.menubar .menu >> text=Scorciatoie'); p.wait_for_timeout(300); p.screenshot(path='/tmp/keys.png'); p.locator('dialog header button').click()
    # Without pauses: a key must never act on the menu that the previous one has already left.
    for _ in range(10):
        p.focus('.menubar [data-menu="0"]'); p.keyboard.press('ArrowRight'); p.keyboard.press('ArrowDown'); p.keyboard.press('ArrowRight'); expect(p.locator('[data-menu="2"]')).to_have_attribute('aria-expanded','true'); p.keyboard.press('Escape'); expect(p.locator('[data-menu="2"]')).to_be_focused()
    # The menu of a file has the keyboard, like every other one.
    p.locator('.tree [role=treeitem]',has_text='manage.py').click(button='right'); expect(p.locator('.menu [role=menuitem]').first).to_be_focused(); p.keyboard.press('Shift+F10'); p.keyboard.press('Escape'); expect(p.locator('.menu[role=menu]')).to_have_count(0); expect(p.locator('.tree')).to_be_focused()
    p.click('.menubar >> text=Vista') ; p.click('.menubar >> text=Refactor') ; p.click('.menubar >> text=Refactor'); p.click('.menubar >> text=Esegui >> nth=0'); p.wait_for_timeout(200); p.screenshot(path='/tmp/menu.png'); print(errors,'ok')
