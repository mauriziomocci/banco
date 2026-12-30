import re
from playwright.sync_api import sync_playwright, expect
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_context(viewport={'width':1440,'height':900},color_scheme='dark',locale='it-IT').new_page(); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(20000); expect.set_options(timeout=60000)
    errs=[]; p.on('pageerror',lambda e:errs.append('PAGE '+str(e)))
    try:
        p.goto('http://localhost:8799/'); p.fill('#username','dev');p.fill('#password','correct-horse-9');p.click('text=Entra')
        p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path','/tmp/banco-e2e/ticketing-api'); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi')
        p.locator('.status .branch').wait_for(); p.click('#new-task'); p.click('text=Apri senza agente'); expect(p.locator('.status .branch')).to_contain_text('task/')
        p.click('.gear summary'); p.click('text=Impostazioni del progetto'); expect(p.locator('#p-interpreter option',has_text='servizio web')).to_have_count(1); p.select_option('#p-interpreter','compose:web'); p.wait_for_timeout(300); p.screenshot(path='c-settings.png'); p.locator('dialog form .primary').click(); expect(p.locator('.status')).to_contain_text('Compose: web')
        # endpoints read inside the container
        (p.click('[aria-label="Altre finestre"]'), p.click('.menu [role=menuitem]:has-text("Endpoint")')); expect(p.locator('.endpoints')).to_contain_text('/tickets/<str:code>/validations/'); p.click('.endpoints .route'); expect(p.locator('.crumbs > .grow')).to_contain_text('views.py'); print('endpoints from container')
        l=p.locator('.cm-line:visible',has_text='return JsonResponse').first; bx=l.bounding_box(); g=p.locator('.points:visible').bounding_box(); p.mouse.click(g['x']+6,bx['y']+8); expect(p.locator('.points:visible .dot:visible')).to_have_count(1)
        expect(p.locator('#run-config')).to_have_value('Server Django'); p.keyboard.press('Shift+F9'); expect(p.locator('.debug .console')).to_contain_text(re.compile('Starting|Quit the server'),timeout=150000)
        p.click('.menubar >> text=Strumenti'); p.locator('.menubar .menu button',has_text='Client HTTP').click(); p.fill('#http-url','http://localhost:8010/tickets/T-4812/validations/'); p.click('.split .primary')
        expect(p.locator('.cm-line.stopped')).to_contain_text('return JsonResponse'); p.wait_for_timeout(500); p.screenshot(path='c-debug.png'); print('request stopped in container')
        p.keyboard.press('F9'); p.wait_for_timeout(2500); p.keyboard.press('ControlOrMeta+F2'); expect(p.locator('.cm-line.stopped')).to_have_count(0); p.wait_for_timeout(2500)
        (p.click('[aria-label="Altre finestre"]'), p.click('.menu [role=menuitem]:has-text("Docker")')); p.click('text=Avvia tutto'); expect(p.locator('.under li',has_text='web').first).to_contain_text('Attivo',timeout=90000); expect(p.locator('.under li',has_text='worker')).to_contain_text('Attivo')
        p.locator('.under li',has_text='worker').locator('text=Log').click(); expect(p.locator('.under .log')).to_contain_text('worker pronto'); p.screenshot(path='c-docker.png')
        p.locator('.under li',has_text='web').first.locator('text=Terminale').click(); p.wait_for_timeout(2500); p.locator('.shell').click(); p.keyboard.type('pwd; ls\n'); expect(p.locator('.xterm-rows')).to_contain_text('manage.py'); p.screenshot(path='c-shell.png'); print('shell in container')
        p.keyboard.type('exit\n')
        (p.click('[aria-label="Altre finestre"]'), p.click('.menu [role=menuitem]:has-text("Docker")')); p.click('text=Ferma tutto'); expect(p.locator('.under li',has_text='worker')).to_contain_text('Non creato')
        p.click('.stripe [aria-label^=Verifiche]'); p.click('text=Esegui tutte'); p.wait_for_timeout(1000); expect(p.locator('.status')).not_to_contain_text('in corso',timeout=90000); p.screenshot(path='c-checks.png'); print(p.locator('.under').inner_text()[:600])
        # The checks start again the services they need: the walkthrough leaves none on.
        (p.click('[aria-label="Altre finestre"]'), p.click('.menu [role=menuitem]:has-text("Docker")')); expect(p.locator('.under li',has_text='worker')).not_to_contain_text('Non creato'); p.click('text=Ferma tutto'); expect(p.locator('.under li',has_text='worker')).to_contain_text('Non creato'); print('nothing left on')
    except Exception as e: p.screenshot(path='c-ERR.png'); print('FAIL',str(e)[:900])
    print(errs)
