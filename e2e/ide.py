import re,sys
from playwright.sync_api import sync_playwright, expect
errors=[]
with sync_playwright() as pw:
    b=pw.chromium.launch(); c=b.new_context(viewport={'width':1440,'height':900},color_scheme='dark',locale='it-IT'); p=c.new_page()
    p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}])
    p.set_default_timeout(15000); expect.set_options(timeout=25000)
    p.on('console',lambda m:m.type in('error','warning') and errors.append(m.text)); p.on('pageerror',lambda e:errors.append('PAGE '+str(e)))
    shot=lambda n:p.screenshot(path=f'i-{n}.png')
    def until(js):
        for _ in range(60):
            if p.evaluate(js): return
            p.wait_for_timeout(250)
        raise AssertionError(js)
    p.on('response',lambda r:r.status==409 and print('409',r.request.method,r.url,(r.request.post_data or '')[:150],r.text()[:200]) if False else None)
    p.on('requestfinished',lambda r:(x:=r.response()) and x.status==409 and print('409',r.method,r.url,(r.post_data or '')[:80].replace('\n',' ')))
    def step(n): print('·',n,flush=True)
    try:
        p.goto('http://localhost:8799/'); p.fill('#username','dev');p.fill('#password','correct-horse-9');p.click('text=Entra')
        p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path','/tmp/banco-e2e/ticketing-api'); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()  # the menu of the first page closes with it
        p.click('.gear summary'); p.click('.gear >> text=Modelli'); p.click('text=Aggiungi modello'); p.fill('#provider-name','Claude Code locale'); p.select_option('#provider-kind','anthropic_compatible'); p.fill('#provider-url','http://localhost:1298'); p.fill('#provider-model','qwen3-coder-30b'); p.locator('form .primary').click()
        expect(p.locator('dialog >> text=Claude Code locale')).to_be_visible(); p.locator('dialog header button').click(); step('setup')
        p.locator('.status .branch').wait_for(); p.click('#new-task'); p.fill('#prompt','Impedisci la doppia validazione di un biglietto\nRispondi 409.'); p.select_option('#provider',label='Claude Code locale'); p.click('summary:has-text("Team")'); p.check('.team label:has-text("tester") input'); p.click("text=Avvia l'agente")
        expect(p.locator('.request')).to_contain_text('make deploy-staging'); p.click('.request >> text=Nega'); expect(p.locator('.talk')).to_contain_text('TicketAlreadyValidated',timeout=60000); step('agent')
        # tree + double click + typing directly
        tree=p.locator('.tree'); row=lambda n:tree.locator('[role=treeitem]',has_text=re.compile('^[a-z<>{}#·¶]*'+re.escape(n)+'([MAR].*)?$'))
        row('validations').dblclick(); row('services.py').dblclick(); line=p.locator('.cm-line',has_text='return len(ticket.validations)'); expect(line).to_be_visible()
        expect(p.locator('.status')).to_contain_text('Tutte le verifiche superate',timeout=60000)
        line.click(); p.keyboard.press('End'); p.keyboard.type('  # quante'); expect(p.locator('.unsaved')).to_have_count(0); p.wait_for_timeout(1500)
        import subprocess,glob
        f=glob.glob('/tmp/bh/worktrees/*/*/validations/services.py')[0]; assert '# quante' in open(f).read(); step('typed and autosaved')
        for _ in range(10): p.keyboard.press('Backspace')
        p.wait_for_timeout(1600); assert '# quante' not in open(f).read()
        p.keyboard.press('Enter'); p.keyboard.type('ticket.va'); expect(p.locator('.cm-tooltip-autocomplete')).to_contain_text('validations'); shot('01-editor')
        p.keyboard.press('Escape'); 
        for _ in range(11): p.keyboard.press('Backspace')
        p.wait_for_timeout(1500); step('completion')
        # commit window, diff editable
        p.keyboard.press('ControlOrMeta+k'); p.locator('.changes button',has_text='services.py').click(); expect(p.locator('.cm-changedLine').first).to_be_visible(); 
        d=p.locator('.cm-line',has_text='raise TicketAlreadyValidated'); d.click(); p.keyboard.press('End'); p.keyboard.type('  # x'); p.wait_for_timeout(1500); assert 'validated.code)' not in '' and '# x' in open(f).read(); assert p.locator('.note').count()==0
        for _ in range(5): p.keyboard.press('Backspace')
        p.wait_for_timeout(1500); step('diff editable, no box')
        bx=d.bounding_box(); g=p.locator('.note-gutter').bounding_box(); plus=lambda: p.mouse.click(g['x']+8,bx['y']+8); plus(); p.locator('.note textarea').press('Escape'); expect(p.locator('.note')).to_have_count(0); plus(); p.fill('.note textarea','Aggiungi il codice'); p.locator('.note textarea').press('Escape'); expect(p.locator('.note textarea')).to_have_value('Aggiungi il codice'); step('Esc keeps a comment that is written')
        # Half a comment is kept like the message of a commit: whatever is closed, it comes back on its line.
        half=lambda where: (expect(p.locator('.note textarea'),where).to_have_value('Aggiungi il codice'),step(f'half a comment is kept: {where}')); again=lambda: p.locator('.changes button',has_text='services.py').click()
        look=p.locator('.crumbs button',has_text='Differenze'); look.click(); expect(p.locator('.note')).to_have_count(0); look.click(); half('the differences are hidden and shown')
        p.locator('.file-tabs .tab',has_text='services.py').locator('.icon').click(); expect(p.locator('.note')).to_have_count(0); again(); half('the tab is closed and opened')
        p.reload(); p.locator('.changes button',has_text='services.py').wait_for(); again(); half('the page is loaded again')
        tasks=p.locator('.tasks [role=treeitem]'); p.locator('.tasks').count() or p.keyboard.press('ControlOrMeta+2'); tasks.filter(has_text='Cartella del progetto').click(); expect(p.locator('.note')).to_have_count(0); tasks.filter(has_text='Impedisci').click(); p.locator('.status .branch').wait_for(); p.locator('.changes').count() or p.keyboard.press('ControlOrMeta+k'); again(); half('another task, and back')
        look_back=lambda: p.evaluate("window.dispatchEvent(new Event('focus'))"); was=open(f).read(); open(f,'w').write('\n'+was); look_back(); above=lambda: p.evaluate("document.querySelector('.note textarea')?.closest('.note-host').previousElementSibling?.textContent ?? ''"); expect(p.locator('.cm-line').first).to_have_text(''); half('its line moves'); assert 'raise TicketAlreadyValidated' in above(), above(); open(f,'w').write(was); look_back(); expect(p.locator('.cm-line').first).not_to_have_text(''); half('and goes back')
        p.click('text=Aggiungi commento'); expect(p.locator('.note')).to_contain_text('Da inviare'); expect(p.locator('.cm-content')).to_be_focused(); step('and the keyboard goes back to the code'); p.click('.note >> text=Elimina'); expect(p.locator('.note')).to_have_count(0); step('comment only from +')
        p.select_option('#reviewer',label='Claude Code locale'); p.click('text=Fai rivedere'); expect(p.locator('.note')).to_contain_text('atomici',timeout=40000); shot('02-diff'); p.click('.note >> text=Elimina'); step('review')
        # checks then single test from gutter
        p.click('.stripe [aria-label^=Verifiche]'); 
        if 'rieseguire' in p.locator('.status').inner_text(): p.click('text=Esegui tutte')
        expect(p.locator('.status')).to_contain_text('Tutte le verifiche superate',timeout=60000); shot('03-verifiche')
        p.keyboard.press('Shift');p.keyboard.press('Shift'); p.fill('#quick','test_serv'); p.keyboard.press('Enter'); expect(p.locator('.run-test:visible')).to_have_count(2+0) if False else None
        t=p.locator('.cm-line',has_text='def test_second'); expect(t).to_be_visible(); bx=t.bounding_box(); g=p.locator('.tests:visible').bounding_box(); p.mouse.click(g['x']+6,bx['y']+8); expect(p.locator('.xterm-rows')).to_contain_text('1 passed',timeout=30000); shot('04-test'); step('test from gutter')
        # debug
        p.locator('.file-tabs .tab > .name',has_text=re.compile(r'^[a-z]*services\.py')).first.click(); l=p.locator('.cm-line:visible',has_text='if ticket.validations'); expect(l).to_be_visible(); bx=l.bounding_box(); g=p.locator('.points:visible').bounding_box(); p.mouse.click(g['x']+6,bx['y']+8); expect(p.locator('.points:visible .dot:visible')).to_have_count(1)
        p.select_option('#run-config','Test')
        p.keyboard.press('Shift+F9'); expect(p.locator('.cm-line.stopped')).to_contain_text('if ticket.validations',timeout=40000); p.fill('#expression','ticket.code'); p.press('#expression','Enter'); expect(p.locator('.result')).to_contain_text('T-1'); p.keyboard.press('F8'); expect(p.locator('.cm-line.stopped')).to_contain_text('append'); shot('05-debug'); p.click('.debug [aria-label^=Ferma]'); step('debug')
        # the same, in a container
        p.select_option('#run-config',label='Modifica configurazioni…'); expect(p.locator('#c-name')).to_have_value('Test'); p.click('dialog >> text=Duplica'); p.fill('#c-name','Test in Docker'); p.select_option('#c-where','image:'); p.fill('#c-where-image','banco-e2e-sample'); shot('13-configurazioni'); p.click('dialog >> text=Salva'); expect(p.locator('dialog')).to_have_count(0); expect(p.locator('#run-config')).to_have_value('Test in Docker')
        expect(p.locator('button.go').first).to_have_attribute('aria-disabled','false')  # the debugger is still stopping, and one command goes at a time
        p.keyboard.press('Shift+F10'); expect(p.locator('.xterm-rows')).to_contain_text('2 passed',timeout=40000)
        p.keyboard.press('Shift+F9'); expect(p.locator('.cm-line.stopped')).to_contain_text('if ticket.validations',timeout=60000); p.fill('#expression',"__import__('os').getcwd()"); p.press('#expression','Enter'); expect(p.locator('.result').last).to_contain_text('/app'); shot('14-debug-docker'); p.click('.debug [aria-label^=Ferma]'); expect(p.locator('.cm-line.stopped')).to_have_count(0); p.select_option('#run-config','Test'); step('run and debug in a container')
        # ctrl-b definition, related modules
        p.keyboard.press('Shift');p.keyboard.press('Shift'); p.fill('#quick','views'); p.keyboard.press('Enter'); w=p.locator('.cm-line:visible',has_text='count = validate_ticket'); expect(w).to_be_visible(); w.click(); p.keyboard.press('Home')
        for _ in range(12): p.keyboard.press('ArrowRight')
        p.keyboard.press('ControlOrMeta+b'); expect(p.locator('.crumbs > .grow')).to_contain_text('services.py'); step('definition')
        # ask agent about selection
        p.keyboard.press('Shift+End'); p.keyboard.press('Alt+Enter'); expect(p.locator('#message')).to_have_value(re.compile('In validations/services.py')); p.fill('#message','')
        # endpoints + http
        (p.click('[aria-label="Altre finestre"]'), p.click('.menu [role=menuitem]:has-text("Endpoint")')); expect(p.locator('.endpoints')).to_contain_text('/tickets/<str:code>/validations/',timeout=30000)
        p.click('.endpoints .POST'); p.keyboard.press('Alt+F12'); p.wait_for_timeout(700); p.locator('.shell').click(); p.keyboard.type('python manage.py runserver --noreload 8001\n'); expect(p.locator('.xterm-rows')).to_contain_text('Quit the server',timeout=60000)
        p.click('.endpoints .GET'); p.fill('#http-url','http://localhost:8001/tickets/T-4812/validations/'); p.click('.split .primary'); expect(p.locator('.split')).to_contain_text('200 OK'); shot('06-http'); step('endpoints + http')
        p.keyboard.press('ControlOrMeta+Alt+r'); p.fill('#manage','check'); expect(p.locator('.quick button').first).to_contain_text('check'); p.locator('dialog header button').click()
        # search
        p.keyboard.press('ControlOrMeta+Shift+f'); p.fill('#search','ticketalready'); p.press('#search','Enter'); expect(p.locator('.hits')).not_to_have_count(0); p.locator('.hits button').first.click(); step('search')
        # file ops
        p.keyboard.press('ControlOrMeta+1'); 
        if not p.locator('.tree').is_visible(): p.keyboard.press('ControlOrMeta+1')
        row('models.py').click(button='right'); p.click('.menu >> text=Nuovo file'); p.fill('#file-path','validations/notes.py'); p.click('dialog >> text=Crea'); expect(p.locator('.file-tabs .tab > .name',has_text='notes.py')).to_be_visible(); expect(p.locator('.crumbs > .grow')).to_contain_text('notes.py'); expect(p.locator('.editor:visible')).to_have_count(1); p.wait_for_timeout(300); p.keyboard.type('X = 1'); p.wait_for_timeout(1500)
        row('notes.py').click(button='right'); p.click('.menu >> text=Rinomina'); p.fill('#file-path','validations/memo.py'); p.locator('dialog .primary').click(); expect(p.locator('.file-tabs .tab > .name',has_text='memo.py')).to_be_visible(); expect(p.locator('.cm-line:visible',has_text='X = 1')).to_be_visible(); shot('07-files')
        row('memo.py').click(button='right'); p.click('.menu[role=menu] >> text=Elimina'); p.click('dialog .danger'); expect(p.locator('.file-tabs .tab > .name',has_text='memo.py')).to_have_count(0); step('file operations')
        # documents
        def show(name):
            p.keyboard.press('Shift');p.keyboard.press('Shift'); p.fill('#quick',name); p.keyboard.press('Enter')
        show('architettura.md'); expect(p.locator('.page figure svg')).to_be_visible(timeout=30000); expect(p.locator('.page figure svg')).to_have_attribute('aria-label','Diagramma'); expect(p.locator('.page table')).to_contain_text('409'); assert p.evaluate('window.HACKED')is None; p.locator('.cm-line:visible').first.click(); p.keyboard.press('End'); p.keyboard.type(' viva'); expect(p.locator('.page h1')).to_have_text('Architettura viva'); shot('10-markdown')
        p.evaluate("window.print=()=>{window.PRINTED=document.querySelector('#print').innerText};0"); p.click('text=Esporta PDF'); until('window.PRINTED'); p.emulate_media(media='print'); p.pdf(path='stampa.pdf',format='A4'); p.emulate_media(media='screen'); p.evaluate("window.dispatchEvent(new Event('afterprint'))")
        for _ in range(5): p.keyboard.press('Backspace') if False else None
        p.locator('.page a').click(); expect(p.locator('.crumbs > .grow')).to_contain_text('models.py'); step('markdown, diagram, print')
        show('flusso.mmd'); expect(p.locator('.page figure svg')).to_contain_text('Validatrice'); show('dati.csv'); p.click('.crumbs >> text=Anteprima'); expect(p.locator('.page td').nth(1)).to_have_text('usato; due volte')
        show('manuale.pdf'); expect(p.locator('.info')).to_contain_text('pagine'); until("(()=>{const c=document.querySelector('.pdf canvas');const d=c.getContext('2d').getImageData(0,0,c.width,Math.min(c.height,400)).data;for(let i=0;i<d.length;i+=4)if(d[i]<100&&d[i+3]>200)return true})()"); shot('11-pdf')
        show('verbale.docx'); expect(p.locator('.page')).to_contain_text('Verbale della riunione'); step('mmd, csv, pdf, docx')
        # kubernetes
        (p.click('[aria-label="Altre finestre"]'), p.click('.menu [role=menuitem]:has-text("Kubernetes")')); p.select_option('#k8s-context','prod-eks'); expect(p.locator('.production')).to_be_visible(); expect(p.locator('.under .rows').first).to_contain_text('CrashLoopBackOff'); p.locator('.under li',has_text='web-1').locator('text=Log').click(); expect(p.locator('.under .log')).to_contain_text('done')
        p.click('text=Confronta e applica'); expect(p.locator('.diff-text')).to_contain_text('web:1.3'); expect(p.locator('dialog .danger')).to_be_disabled(); shot('12-kubernetes'); p.fill('#k8s-confirm','prod-eks'); p.click('dialog .danger'); expect(p.locator('.under .log')).to_contain_text('apply'); step('kubernetes')
        # commit
        p.keyboard.press('ControlOrMeta+k'); p.click('.stripe [aria-label^=Verifiche]'); p.wait_for_timeout(1500)
        if p.locator('text=Esegui tutte').is_visible(): p.click('text=Esegui tutte')
        expect(p.locator('.status')).to_contain_text('Tutte le verifiche superate',timeout=60000); p.locator('.commit > .primary').click(); expect(p.locator('.commit')).to_contain_text('Il commit è nella copia del task.'); step('commit')
        # restore
        p.locator('.talk .user').first.hover(); p.locator('.talk >> text=Torna a prima').first.click(); p.click('dialog .danger'); expect(p.locator('.talk')).to_contain_text('riportati'); assert 'TicketAlreadyValidated' not in open(f).read(); expect(p.locator('.notice[role=status]')).to_contain_text('File ripristinati.'); step('restore')
        p.locator('.talk .system').last.hover(); p.locator('.talk >> text=Torna a prima').last.click(); p.click('dialog .danger'); expect(p.locator('.talk .system',has_text='riportati')).to_have_count(2); assert 'TicketAlreadyValidated' in open(f).read()
        p.click('.gear summary'); p.click('.gear >> text=Tema chiaro'); p.locator('.file-tabs .tab > .name',has_text=re.compile(r'^[a-z]*services\.py')).first.click(); p.wait_for_timeout(500); shot('08-chiara')
        p.set_viewport_size({'width':390,'height':844}); p.wait_for_timeout(400); print('overflow',p.evaluate('document.documentElement.scrollWidth')); shot('09-telefono')
    except Exception as e:
        shot('ERR'); print('FAIL',str(e)[:1500])
    print('errors',errors[:8])
