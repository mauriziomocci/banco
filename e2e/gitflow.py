import os,re,subprocess,pathlib,shutil
from playwright.sync_api import sync_playwright, expect
R=pathlib.Path('/tmp/gitdemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp/banco-e2e')); shutil.rmtree(R,ignore_errors=True); R.mkdir()
def g(*a,cwd=R/'shop'): return subprocess.check_output(['git',*a],cwd=cwd,text=True,stderr=subprocess.STDOUT).strip()
subprocess.check_call(['git','clone','-q','/tmp/banco-e2e/ticketing-api',str(R/'shop')]); g('checkout','-qB','main'); g('remote','remove','origin'); g('config','user.name','Ada Verdi'); g('config','user.email','m@e.it')
g('init','-q','--bare','-b','main',str(R/'r.git')); g('remote','add','origin',str(R/'r.git')); g('push','-qu','origin','main')
g('switch','-qc','feature/pagamenti'); f=R/'shop/validations/services.py'; base=f.read_text(); f.write_text(base.replace('return len(ticket.validations)','return len(ticket.validations) or 1')); g('commit','-qam','feat(validations): count payments'); g('push','-qu','origin','feature/pagamenti')
g('switch','-q','main'); f.write_text(base.replace('return len(ticket.validations)','return len(list(ticket.validations))')); g('commit','-qam','refactor(validations): list validations')
g('switch','-q','feature/pagamenti'); (R/'shop/appunti.txt').write_text('mio\n')
errs=[]
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_context(viewport={'width':1440,'height':900},color_scheme='dark',locale='it-IT').new_page(); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=15000)
    # The news of the terminals may come late: a machine under load does it too.
    p.add_init_script("window.WebSocket = class extends WebSocket { set onmessage(tell) { super.onmessage = (news) => news.data.includes('\"terminals\"') && sessionStorage.late ? setTimeout(tell, 1000, news) : tell(news); } send(news) { if (!(sessionStorage.deaf && news.includes('\"terminal.open\"'))) super.send(news); } }")
    broken=[]; p.on('pageerror',lambda e:broken.append(str(e))); p.on('console',lambda m:m.type=='error' and errs.append(m.text))
    shot=lambda n:p.screenshot(path=f'/tmp/banco-e2e/g-{n}.png'); step=lambda n:print('·',n,flush=True)
    try:
        p.goto('http://localhost:8799/'); p.fill('#username','dev');p.fill('#password','correct-horse-9');p.click('text=Entra')
        p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R/'shop')); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi')
        br=p.locator('.status .branch'); expect(br).to_contain_text('feature/pagamenti'); expect(p.locator('.tree')).to_contain_text('appunti.txt'); step('opens on the current branch')
        t=p.locator('.tree'); row=lambda n:t.locator('[role=treeitem]',has_text=re.compile('^[a-z<>{}#·¶]*'+re.escape(n)+'([MAR].*)?$'))
        row('validations').dblclick(); row('services.py').dblclick(); expect(p.locator('.cm-content')).to_contain_text('or 1')
        p.click('text=Autori'); expect(p.locator('.author',has_text='Verdi').first).to_be_visible(); shot('blame'); step('blame')
        l=p.locator('.cm-line',has_text='or 1'); l.click(); p.keyboard.press('End'); p.keyboard.type('  # nota'); p.wait_for_timeout(1800); assert '# nota' in f.read_text(); step('edits the real file')
        # a conflicting switch is refused, then stash
        br.click(); p.locator('.branches .name',has_text='main').first.click(); p.click('text=Passa a main'); expect(p.locator('dialog .bad')).to_contain_text('non committate'); shot('branches')
        p.locator('dialog .bad').get_by_role('button',name='Stash…').click(); p.fill('#stash-note','nota'); p.click('text=Metti da parte'); expect(p.locator('dialog .rows')).to_contain_text('nota'); assert '# nota' not in f.read_text()
        p.keyboard.press('Escape'); br.click(); p.locator('.branches .name',has_text='main').first.click()
        p.click('text=Passa a main'); expect(p.locator('dialog')).to_have_count(0); expect(br).to_contain_text('main'); expect(p.locator('.cm-content')).to_contain_text('len(list('); assert g('branch','--show-current')=='main'; step('stash and switch')
        # merge with conflict
        br.click(); expect(p.locator('dialog h2')).to_have_text('Branch: main'); p.locator('dialog header button').click()
        p.click('.menubar >> text=Git'); p.locator('.menubar .menu button',has_text='Merge…').click(); expect(p.locator('dialog h2')).to_have_text('Unisci in main')
        assert p.locator('dialog button.primary').count()==0; p.locator('.branches .name',has_text='feature/pagamenti').first.click(); assert p.locator('dialog button.primary').all_inner_texts()==['Unisci in main'], p.locator('dialog button.primary').all_inner_texts()
        for theme in ('light','dark'):
            for width,height in ((1440,900),(375,800)): p.set_viewport_size({'width':width,'height':height}); p.emulate_media(color_scheme=theme); p.evaluate("(t) => document.documentElement.dataset.theme = t",theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'gitflow-merge-{width}-{theme}.png')
        p.set_viewport_size({'width':1440,'height':900}); p.locator('.branches .name',has_text='feature/pagamenti').first.dblclick(); expect(p.locator('.unfinished')).to_contain_text('services.py'); p.locator('.conflict-bar').first.wait_for(); shot('conflict'); assert not p.locator('.notice',has_text='Unito in').count()
        p.keyboard.press('ControlOrMeta+k'); expect(p.locator('#commit')).to_have_value("Merge branch 'feature/pagamenti'"); p.screenshot(path=OUT/'gitflow-message.png'); p.keyboard.press('ControlOrMeta+1')
        expect(p.locator('.unfinished').get_by_role('button',name='Continua merge')).to_be_disabled()
        p.locator('.cm-content').click(); p.keyboard.press('ControlOrMeta+a'); p.keyboard.insert_text(base.replace('return len(ticket.validations)','return len(list(ticket.validations)) or 1')); p.wait_for_timeout(1800)
        expect(p.locator('.unfinished')).to_contain_text('Tutto risolto.'); assert 'risolto' in p.locator('.unfinished li').inner_text() and not p.locator('.unfinished >> text=Risolvi con').count()
        for theme in ('light','dark'):
            for width,height in ((1440,900),(375,800)): p.set_viewport_size({'width':width,'height':height}); p.evaluate("(t) => document.documentElement.dataset.theme = t",theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'gitflow-resolved-{width}-{theme}.png')
        p.set_viewport_size({'width':1440,'height':900})
        p.click('.unfinished >> text=Continua'); expect(p.locator('.unfinished')).to_have_count(0); expect(p.locator('.notice[role=status]')).to_contain_text('Unito in main.'); assert len(g('log','-1','--format=%P').split())==2; step('merge with conflict')
        # history
        p.click('[aria-label^="Git ("]'); expect(p.locator('.log-rows')).to_contain_text('count payments'); p.locator('.log-rows button',has_text='count payments').click(); expect(p.locator('.history-diff')).to_contain_text('or 1'); expect(p.locator('.notice')).to_have_count(0,timeout=12000); shot('history'); step('history')
        # partial commit + push
        (R/'shop/README.txt').write_text('ciao\n'); (R/'shop/appunti.txt').write_text('mio\n'); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.keyboard.press('ControlOrMeta+k'); expect(p.locator('.changes')).to_contain_text('README.txt'); assert not p.is_checked('[aria-label="Includi appunti.txt"]'); p.check('[aria-label="Includi README.txt"]'); p.fill('#commit','docs: add readme'); shot('commit'); p.click('text=Commit e push'); expect(p.locator('.changes li:not(.new)')).to_have_count(1); assert g('show','--format=','--name-only')=='README.txt'; assert g('rev-parse','origin/main')==g('rev-parse','HEAD'); step('partial commit and push')
        # new branch, outside switch
        br.click(); p.locator('dialog >> text="Nuovo branch"').click(); p.fill('#new-branch','feature/nuovo'); p.click('text="Crea"'); expect(br).to_contain_text('feature/nuovo'); g('switch','-q','main'); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(br).to_contain_text('main'); step('new branch, follows outside changes')
        # terminals
        p.evaluate('sessionStorage.late = 1'); p.keyboard.press('Alt+F12'); expect(p.locator('.shell-tabs .tab > .name')).to_have_count(1); p.click('[aria-label="Nuovo terminale"]'); expect(p.locator('.shell-tabs .tab > .name')).to_have_count(2); p.wait_for_timeout(1200); assert p.locator('.shell-tabs .on').inner_text().strip()=='Terminale 2', 'the terminal that was opened is not the one in sight'; p.evaluate('sessionStorage.clear()'); p.wait_for_timeout(1000); p.locator('.shell').click(); p.keyboard.type('echo secondo-$((40+2)); git branch --show-current\n'); expect(p.locator('.xterm-rows')).to_contain_text('secondo-42')
        p.locator('.shell-tabs .tab > .name').first.click(); p.wait_for_timeout(600); expect(p.locator('.xterm-rows')).not_to_contain_text('secondo-42'); p.locator('.shell-tabs .tab > .name').nth(1).click(); expect(p.locator('.xterm-rows')).to_contain_text('secondo-42')
        p.select_option('#run-config','Test'); p.keyboard.press('Shift+F10'); expect(p.locator('.shell-tabs .on')).to_contain_text('Test'); p.wait_for_timeout(2500); p.keyboard.press('Shift+F10'); p.wait_for_timeout(2500); expect(p.locator('.shell-tabs .tab > .name')).to_have_count(3); shot('terminals'); p.click('[aria-label="Chiudi Terminale 1"]'); expect(p.locator('.shell-tabs .tab > .name')).to_have_count(2); step('terminals')
        # One that the server never opened, because there were too many or the line was down: once closed, it does not come back with the next list.
        tabs=p.locator('.shell-tabs .tab > .name'); p.evaluate('sessionStorage.deaf = 1'); p.click('[aria-label="Nuovo terminale"]'); expect(tabs).to_have_count(3); p.click('[aria-label="Chiudi Terminale 1"]'); p.evaluate('sessionStorage.clear()'); p.click('[aria-label="Nuovo terminale"]'); expect(tabs).to_have_text(['Terminale 2','Test','Terminale 3']); p.click('[aria-label="Chiudi Terminale 3"]'); expect(tabs).to_have_count(2); step('a terminal that never was stays closed')
        p.reload(); expect(br).to_contain_text('main'); expect(p.locator('.shell-tabs .tab > .name')).to_have_count(2); step('survive a reload')
        p.click('.menubar >> text=File'); p.click('text=Elimina la conversazione'); p.locator('dialog .danger').click(); expect(p.locator('.welcome')).to_contain_text('Apri la cartella'); assert (R/'shop/appunti.txt').exists(); step('closing keeps the files')
    except Exception as e: shot('ERR'); print('FAIL',str(e)[:900])
    print(errs)
if broken: print('FAIL errors in the page',broken)
