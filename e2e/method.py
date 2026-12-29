from playwright.sync_api import sync_playwright, expect
errors=[]
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1600,'height':1000},color_scheme='dark'); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(20000); expect.set_options(timeout=40000)
    p.on('console',lambda m:m.type in('error','warning') and errors.append(m.text)); p.on('pageerror',lambda e:errors.append('PAGE '+str(e)))
    p.goto('http://localhost:8799/'); p.fill('#username','dev');p.fill('#password','correct-horse-9');p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path','/tmp/banco-e2e/ticketing-api'); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    p.click('.gear summary'); p.click('.gear >> text=Modelli'); p.click('text=Aggiungi modello'); p.fill('#provider-name','CLI'); p.select_option('#provider-kind','anthropic_compatible'); p.fill('#provider-url','http://localhost:1299'); p.fill('#provider-model','m'); p.locator('form .primary').click(); expect(p.locator('dialog >> text=CLI').first).to_be_visible(); p.locator('dialog header button').click()
    def new(text,plan):
        p.click('[aria-label="Nuovo task"]'); p.fill('#prompt',text); p.select_option('#provider',label='CLI')
        if plan: p.check('#planning')
        p.locator('dialog .primary').click()
    new('Aggiungi i rimborsi',True)
    expect(p.locator('.plan .page')).to_contain_text('Rimborsare'); p.locator('.plan svg').first.wait_for(); p.fill('#plan-note','Aggiungi i test'); p.click('.plan form button'); expect(p.locator('.plan >> text=Approva e inizia')).to_be_disabled(); p.wait_for_timeout(500); p.screenshot(path='/tmp/plan.png')
    p.click('.plan .note >> text=Togli'); p.click('.plan >> text=Modifica'); p.fill('#plan-text',p.input_value('#plan-text')+'\n3. Test\n'); p.click('.plan >> text=Approva e inizia')
    p.locator('.request').wait_for(); expect(p.locator('.request')).to_contain_text('echo prova'); p.screenshot(path='/tmp/ask.png'); p.click('.request >> text=Consenti >> nth=0')
    p.click('[aria-label="Altre finestre"]'); p.click('.menu [role=menuitem]:has-text("Prove")'); expect(p.locator('.evidence li')).to_have_count(2); p.locator('.evidence summary').last.click(); p.screenshot(path='/tmp/evidence.png')
    p.click('.menubar >> text=Vista'); p.click('.menubar .menu >> text=Spec Kit'); p.locator('.step',has_text='Specifica').first.click(); p.screenshot(path='/tmp/spec0.png'); p.fill('#spec-specify','Rimborso dei biglietti non usati'); p.click('.steps form .primary')
    expect(p.locator('.docs')).to_contain_text('spec.md'); expect(p.locator('.step',has_text='Piano tecnico')).to_be_enabled(); p.click('.docs >> text=spec.md'); p.wait_for_timeout(1500); p.screenshot(path='/tmp/spec1.png')
    print(errors,'ok')
