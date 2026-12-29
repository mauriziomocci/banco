"""What is typed goes where the eyes are, and stays there: dialogs, tabs, unsent messages. Problems follow the disk."""
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'
failed=[]
def check(name, ok):
    print(('ok   ' if ok else 'FAIL ')+name)
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1600,'height':1000})
    p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}])
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','tester'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',SAMPLE); p.locator('dialog form button').click()
    # The folder may hold anything: nothing is added before a yes.
    projects=lambda: p.evaluate("async () => (await (await fetch('/api/projects/')).json()).length")
    yes=p.locator('text=Mi fido, aggiungi'); yes.wait_for(timeout=5000); check('the question of trust names the folder', SAMPLE in p.locator('dialog').inner_text()); check('nothing is added before the answer', projects()==0)
    p.locator('dialog header button').click(); p.wait_for_timeout(500); check('closing the question adds nothing', projects()==0)
    # A refusal is read where the folder is chosen, not behind the question.
    p.click('dialog summary'); p.fill('#path','/tmp/banco-e2e'); p.locator('dialog form button').click(); yes.click(); p.locator('.notice.bad').wait_for(); check('a refused folder goes back to the choice', yes.count()==0 and p.locator('#path').count()==1 and projects()==0)
    p.click('dialog summary'); p.fill('#path',SAMPLE); p.locator('dialog form button').click(); yes.click(); p.locator('.talk .start').wait_for(); check('a yes adds the project', projects()==1)
    names=['manage.py','Dockerfile']; before={n:Path(SAMPLE,n).read_text() for n in names}
    for n in names: p.locator('.tree [role=treeitem]',has_text=n).first.dblclick(); p.locator('.cm-content').last.wait_for(); p.wait_for_timeout(300)
    active=lambda: p.evaluate("document.activeElement.id || document.activeElement.getAttribute('aria-label') || document.activeElement.className")
    def quick():
        p.keyboard.press('Shift'); p.keyboard.press('Shift'); p.locator('#quick').wait_for(); p.wait_for_timeout(150)
    # Both files are open: the key that chooses one must not type into it.
    for n in ['manage.py','Dockerfile']:
        quick(); check('the search field has the keyboard', active()=='quick')
        p.locator('#quick').focus(); p.keyboard.type(n); p.keyboard.press('Enter'); expect(p.locator('dialog')).to_have_count(0); p.wait_for_timeout(1500)
    quick(); p.locator('#quick').fill('manage.py'); p.locator('.quick button').first.focus(); p.keyboard.press('Enter'); p.wait_for_timeout(1500)
    # The problems of an open file follow the others: an agent may fix them elsewhere.
    Path(SAMPLE,'desk.py').write_text('def sell() -> int:\n    return 1\n'); Path(SAMPLE,'caller.py').write_text('import desk\n\ndesk.refund()\n')
    back=lambda: p.evaluate("window.dispatchEvent(new Event('focus'))"); back(); p.locator('.tree [role=treeitem]',has_text='caller.py').wait_for(timeout=8000)
    quick(); p.locator('#quick').fill('caller.py'); p.locator('.quick button',has_text='caller.py').wait_for(); p.keyboard.press('Enter'); wrong=p.locator('.cm-content:visible .cm-lintRange-error')
    expect(wrong).to_have_count(1,timeout=15000); Path(SAMPLE,'desk.py').write_text('def refund() -> int:\n    return 2\n'); back()
    try: expect(wrong).to_have_count(0,timeout=12000); check('a problem fixed elsewhere goes away', True)
    except AssertionError: check('a problem fixed elsewhere goes away', False)
    # A file behind another one does not ask again at every change: it does when it comes back.
    asked=[]; p.on('request',lambda r: asked.append(r.post_data_json.get('path')) if '/inspect/' in r.url else None)
    quick(); p.locator('#quick').fill('desk.py'); p.locator('.quick button',has_text='desk.py').wait_for(); p.keyboard.press('Enter'); p.wait_for_timeout(2500); asked.clear()
    Path(SAMPLE,'desk.py').write_text('def sell() -> int:\n    return 1\n'); back(); p.wait_for_timeout(2500)
    check('only the file on screen asks for its problems', set(asked)=={'desk.py'})
    p.locator('.file-tabs .tab > .name',has_text='caller.py').click()
    try: expect(p.locator('.cm-content:visible .cm-lintRange-error')).to_have_count(1,timeout=12000); check('a file that comes back looks again', True)
    except AssertionError: check('a file that comes back looks again', False)
    # The same key on the tab of a file and on the one of a terminal.
    tabs=p.locator('.file-tabs .tab:not(.on) .name'); tabs.first.focus(); p.keyboard.press('Enter'); p.wait_for_timeout(1500)
    for n in names: check(f'{n} is as it was', Path(SAMPLE,n).read_text()==before[n])
    p.locator('.cm-content:visible').click(); quick(); p.keyboard.press('Escape'); p.wait_for_timeout(200)
    check('closing a dialog gives the keyboard back', 'cm-content' in p.evaluate("document.activeElement.className"))
    quick(); p.locator('dialog header button').click(); p.wait_for_timeout(200)
    check('its button too', 'cm-content' in p.evaluate("document.activeElement.className"))
    p.click('.menubar >> text=Vista'); p.click('.menubar .menu >> text=Terminale'); shells=p.locator('.shell-tabs .tab > .name'); shells.first.wait_for(); p.wait_for_timeout(1000)
    p.click('[aria-label="Nuovo terminale"]'); expect(shells).to_have_count(2); p.wait_for_timeout(1500); shells.nth(0).click(); p.wait_for_timeout(1000)
    screen=lambda: p.locator('.xterm-rows').first.inner_text().strip()
    start=screen(); shells.nth(1).click(); p.wait_for_timeout(1000); shells.nth(0).focus(); p.keyboard.press('Enter'); p.wait_for_timeout(1000)
    check('the tab of a terminal does not write in the shell', start!='' and screen()==start)
    # Closing the app, or the Mac, must not lose what was not sent yet.
    p.fill('#message','da non perdere'); p.click('#new-task'); p.fill('#prompt','anche questo'); p.wait_for_timeout(200); p.reload(); p.locator('#message').wait_for()
    check('an unsent message survives', p.input_value('#message')=='da non perdere')
    p.click('#new-task'); check('an unsent task too', p.input_value('#prompt')=='anche questo')
    # A search typed by hand is still there after a look at the files.
    p.locator('dialog header button').first.click(); p.keyboard.press('ControlOrMeta+Shift+f'); p.fill('#search','sell'); p.keyboard.press('Enter'); p.locator('.hits').first.wait_for(); p.keyboard.press('ControlOrMeta+1'); p.locator('.tree').wait_for(); p.keyboard.press('ControlOrMeta+Shift+f'); check('the search window keeps the last search', p.input_value('#search')=='sell'); p.keyboard.press('ControlOrMeta+1')
    # Enter comes before the list on a slow computer: it opens the file when the list is there.
    held=[]; hold=lambda route: held.append(route) if route.request.method=='GET' else route.continue_()
    def let_go(pattern):
        p.route(pattern,lambda route: route.continue_()); [route.continue_() for route in held]; held.clear(); p.unroute(pattern)  # one that comes now is not held
    def comes(name, locator, **wanted):
        try: expect(locator).to_have_count(1,timeout=8000,**wanted); check(name, True)
        except AssertionError: check(name, False)
    on=p.locator('.file-tabs .tab.on'); FILES='**/api/tasks/*/files/'
    p.route(FILES,hold); p.reload(); p.locator('#message').click(); quick(); p.keyboard.type('settings.py')
    comes('a list still to come is not an empty one', p.locator('dialog [role=status]',has_text='Leggo i file')); check('and no file is said to be missing', p.locator('dialog',has_text='Nessun file').count()==0)
    p.keyboard.press('ArrowDown'); p.keyboard.press('Enter'); let_go(FILES); comes('Enter before the list opens the file', on.filter(has_text='settings.py')); check('and closes the window', p.locator('dialog').count()==0)
    if p.locator('dialog').count(): p.keyboard.press('Escape')
    # Whoever goes on writing has changed idea: only the last Enter counts.
    p.route(FILES,hold); p.reload(); p.locator('#message').click(); quick(); p.keyboard.type('views'); p.keyboard.press('Enter'); p.keyboard.type('.py'); let_go(FILES); comes('a letter after Enter takes it back', p.locator('.quick button',has_text='views.py'))
    if p.locator('dialog').count(): p.keyboard.press('Escape')
    # The same for a search: the second one waits for the first, and its results are the ones to read.
    SEARCH='**/api/tasks/*/search/*'; found=p.locator('.hits summary'); p.keyboard.press('ControlOrMeta+Shift+f'); p.route(SEARCH,hold); p.fill('#search','INSTALLED_APPS'); p.keyboard.press('Enter')
    for _ in range(50): held or p.wait_for_timeout(100)
    p.fill('#search','FROM python'); p.keyboard.press('Enter'); p.wait_for_timeout(300); let_go(SEARCH)
    comes('a search asked during another one is made', found.filter(has_text='Dockerfile')); check('and the results of the first are gone', found.filter(has_text='settings.py').count()==0); p.keyboard.press('ControlOrMeta+1')
    # A list that cannot be read says why.
    no=lambda route: route.fulfill(status=400,json={'detail':'Il disco non risponde.'}) if route.request.method=='GET' else route.continue_()
    p.route(FILES,no); p.route(SEARCH,no); p.reload(); p.locator('#message').click(); quick(); comes('files that cannot be read are said', p.locator('dialog [role=alert]',has_text='Il disco non risponde.')); check('and none is said to be missing', p.locator('dialog',has_text='Nessun file').count()==0); p.keyboard.press('Escape')
    # An Enter kept for a list that fails is forgotten: no file opens under who reads why.
    p.unroute(FILES); p.route(FILES,hold); p.reload(); p.locator('#message').click(); quick(); p.keyboard.type('late.py'); p.keyboard.press('Enter'); p.route(FILES,no); [no(route) for route in held]; held.clear(); p.locator('dialog [role=alert]',has_text='Il disco non risponde.').wait_for()
    p.unroute(FILES); Path(SAMPLE,'late.py').write_text('late = True\n'); back(); comes('an Enter kept for a list that fails is forgotten', p.locator('.quick button',has_text='late.py')); check('and no file opens by itself', on.filter(has_text='late.py').count()==0); p.keyboard.press('Escape')
    p.keyboard.press('ControlOrMeta+Shift+f'); p.fill('#search','sell'); p.keyboard.press('Enter'); comes('a search that fails says why', p.locator('.window-body [role=alert]',has_text='Il disco non risponde.')); p.unroute(SEARCH)
    # The same text asked again: the window says that it looks, and what it had found stays.
    looks=p.locator('.window-body [role=status]',has_text='Cerco…'); p.route(SEARCH,hold); p.keyboard.press('Enter'); comes('a search tried again says that it looks', looks); check('and not why it failed before', p.locator('.window-body [role=alert]').count()==0); let_go(SEARCH); comes('and Enter tries again', found.filter(has_text='desk.py'))
    p.route(SEARCH,hold); p.keyboard.press('Enter'); comes('the same text looked for again says it too', looks); check('and what it had found stays', found.filter(has_text='desk.py').count()==1); let_go(SEARCH); expect(looks).to_have_count(0); p.keyboard.press('ControlOrMeta+1'); p.reload(); p.locator('.cm-content:visible').wait_for()
    # Running something leaves the keyboard to who is writing.
    p.locator('.cm-content:visible').click(); p.locator('button.go').first.click(); p.locator('.xterm').first.wait_for(); p.wait_for_timeout(1500); check('running does not take the keyboard', not p.evaluate("() => !!document.activeElement.closest('.xterm')"))
    p.click('#new-task')
    # Once the task exists, its request is not a draft any more.
    p.click('dialog .primary'); expect(p.locator('dialog')).to_have_count(0,timeout=20000); p.click('#new-task'); check('a created task leaves no draft', p.input_value('#prompt')=='')
    b.close()
print('failed:',failed)
