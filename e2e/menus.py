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
    # Its key opens it too, on the chosen file.
    p.locator('.tree [role=treeitem]',has_text='manage.py').click(); p.keyboard.press('ContextMenu'); expect(p.locator('.menu [role=menuitem]').first).to_be_focused(); p.keyboard.press('Escape'); expect(p.locator('.tree')).to_be_focused()
    # The menus at the top as well: with one open a shortcut starts nothing, and Esc closes it also after a click on an item that is off.
    started=[]; p.on('request',lambda r:'/run-line/' in r.url and started.append(r.url)); p.focus('.menubar [data-menu="0"]'); p.keyboard.press('ArrowDown'); p.keyboard.press('Shift+F10'); p.wait_for_timeout(300); assert not started, 'with a menu open Shift+F10 starts the program'; p.keyboard.press('Escape'); expect(p.locator('[data-menu="0"]')).to_be_focused()
    p.click('.menubar >> text=Esegui >> nth=0'); off=p.locator('.menubar .menu button:disabled').first.bounding_box(); p.mouse.click(off['x']+9,off['y']+9); p.keyboard.press('Escape'); expect(p.locator('.menubar .menu')).to_have_count(0)
    # From no item, as after a press on one that is off, the arrow up goes to the last.
    p.click('.menubar >> text=Esegui >> nth=0'); p.mouse.click(off['x']+9,off['y']+9); p.keyboard.press('ArrowUp'); expect(p.locator('.menubar .menu button:not(:disabled)').last).to_be_focused(); p.keyboard.press('Escape')
    # The keyboard never stays behind an open menu, nor at the top of the page after what was opened from one.
    has=lambda index: expect(p.locator(f'.menubar [data-menu="{index}"]')).to_be_focused()
    p.focus('.menubar [data-menu="0"]'); p.keyboard.press('ArrowDown'); p.keyboard.press('Tab'); expect(p.locator('.menubar .menu')).to_have_count(0); has(0)
    guide=p.locator('.menubar [data-menu]').count()-1
    for key in ('Enter','Space'):
        p.click(f'.menubar [data-menu="{guide}"]'); p.locator('.menubar .menu button',has_text='Scorciatoie').focus(); p.keyboard.press(key); expect(p.locator('dialog[open]')).to_have_count(1); p.keyboard.press('Escape'); expect(p.locator('dialog[open]')).to_have_count(0); has(guide)
    p.evaluate("window.left=[]; addEventListener('keydown',e=>setTimeout(()=>{if(!e.defaultPrevented)left.push(e.key)}),true)"); p.focus('.menubar [data-menu="0"]'); p.keyboard.press('ArrowDown'); p.keyboard.press('ControlOrMeta+p'); p.wait_for_timeout(100); found=p.evaluate("left.filter(key=>key==='p')"); assert not found, 'with a menu open a shortcut goes to the browser'; p.keyboard.press('Escape')
    p.click('.menubar >> text=Vista') ; p.click('.menubar >> text=Refactor') ; p.click('.menubar >> text=Refactor'); p.click('.menubar >> text=Esegui >> nth=0'); p.wait_for_timeout(200); p.screenshot(path='/tmp/menu.png'); print(errors,'ok')
