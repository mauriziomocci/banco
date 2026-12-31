"""The model of a conversation: one button, the list of its connection, the others, another name.

Then what the page remembers and says: the connection and the model proposed again, the one that
cannot answer, the reviewer chosen last, and a plan that waits, counted and opened from the list.
"""
import os, re, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''),flush=True)
    if not ok: failed.append(name)
CALL="""async ([path, method, body]) => { const { csrf } = await (await fetch('/api/auth/')).json(); const r = await fetch('/api/' + path, { method, headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: body ? JSON.stringify(body) : undefined }); return r.status === 204 ? null : await r.json(); }"""
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(10000); expect.set_options(timeout=10000)
    call=lambda path, method='GET', body=None: p.evaluate(CALL,[path,method,body])
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra'); p.locator('.welcome button').wait_for()
    one=call('projects/','POST',{'path':SAMPLE})['id']; call(f'projects/{one}/open/','POST')
    script=call('providers/','POST',{'name':'Claude Code locale','kind':'anthropic_compatible','base_url':'http://localhost:1298','model':'qwen3-coder-30b'})['id']; claude=next(x for x in call('providers/') if x['kind']=='subscription')['id']
    task=call('tasks/','POST',{'project':one,'provider':claude,'prompt':''})['id']; many=[{'id':f'model-{n:02}','name':f'model-{n:02}','efforts':[]} for n in range(40)]; p.route(f'**/api/providers/{script}/models/',lambda r: r.fulfill(json=many))
    p.goto(f'http://localhost:8799/#task-{task}'); p.reload(); p.locator('#message').wait_for(); button=p.locator('#task-model'); check('one button says the model', button.count()==1 and button.evaluate("e => e.tagName")=='BUTTON' and p.locator('#task-provider').count()==0)
    if failed: print('failed:',failed); sys.exit(1)
    entry=lambda text: p.locator('.menu [role=menuitem]',has_text=text); saved=lambda: (lambda t: (t['provider'],t['model']))(call(f'tasks/{task}/'))
    box=lambda e: e.bounding_box(); check('the choices are on one row', abs(box(p.locator('#task-mode'))['y']-box(button)['y'])<6)
    p.wait_for_timeout(2500); check('nobody chose: no name that may be false', button.inner_text().strip()=='Modello predefinito', button.inner_text()); asked=[]; p.on('request',lambda r: asked.append(r.url) if r.url.endswith('/models/') else None); button.click(); entry('Sonnet').wait_for(); check('the menu has its models and the other connection', re.search(r'Sonnet \d',entry('Sonnet').inner_text()) is not None and entry('Claude Code locale').count()==1, p.locator('.menu[role=menu]').inner_text().replace('\n',' | '))
    check('it says what a change takes along', 'riceve un riepilogo' in p.locator('.menu[role=menu]').inner_text())
    cut=p.locator('.menu[role=menu] button').evaluate_all('all => all.filter(e => e.scrollWidth > e.clientWidth).map(e => e.innerText)'); check('every line of the menu is read whole', not cut, cut)
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'model-{theme}.png')
    entry('Sonnet').click(); expect(button).to_contain_text('Sonnet'); check('a model in one click', saved()==(claude,'sonnet'), saved()); button.click(); check('the chosen one has a tick', '✓' in entry('Sonnet').inner_text())
    level=lambda: call(f'tasks/{task}/')['effort']; check('its levels are there', [t.strip('✓ \n') for t in p.locator('.menu[role=menu] [role=menuitem]').all_inner_texts()].count('Extra')==1); entry('Extra').click(); expect(button).to_have_text(re.compile(r'Sonnet .* · Extra')); check('a level in one click, read on the button', level()=='xhigh', level())
    button.click(); entry('Haiku').click(); expect(button).to_have_text(re.compile(r'Haiku .* · Extra')); check('the level goes along with a model that has it', level()=='xhigh'); button.click(); p.keyboard.press('Escape'); p.wait_for_timeout(300); check('the list is asked at every opening, never on closing', len(asked)==4, len(asked)); check('Esc goes back to the button', p.evaluate("document.activeElement.id")=='task-model')
    button.click(); entry('Claude Code locale').click(); expect(button).to_have_text('qwen3-coder-30b'); check('another connection starts from its own model, without level', saved()==(script,'') and level()=='', saved()); button.click(); entry('model-39').wait_for(); check('no level where nobody says which', entry('Extra').count()==0); p.keyboard.press('Escape')
    button.click(); entry('model-39').wait_for(); menu=p.locator('.menu[role=menu]'); m=box(menu); check('forty models stay inside the window', m['y']>=0 and m['y']+m['height']<=900, m); entry('Altro modello').click(); p.fill('#other-model','mio-modello:latest'); p.keyboard.press('Enter'); expect(button).to_have_text('mio-modello:latest'); check('a name of one\'s own', saved()==(script,'mio-modello:latest'), saved())
    p.unroute(f'**/api/providers/{script}/models/'); p.route(f'**/api/providers/{script}/models/',lambda r: r.fulfill(status=409,json={'detail':'Il server non risponde.'})); p.reload(); button.wait_for(); check('no complaint until one asks', p.get_by_text('Il server non risponde.').count()==0); button.click(); entry('Il server non risponde.').wait_for(); check('then it says why the list is empty', True); p.keyboard.press('Escape')
    p.fill('#message','Deploy di prova'); p.click('.composer .primary'); expect(p.locator('.request').first).to_be_visible(); button.click(); check('at work the model does not change, and it says so', entry('Claude').first.is_disabled() and 'lavor' in menu.inner_text(), menu.inner_text().replace('\n',' | ')); p.keyboard.press('Escape')
    def until(seen):
        for _ in range(150):
            if seen(): return True
            p.wait_for_timeout(200)
        return False
    def window(name, inside):
        if not p.locator(inside).count(): p.locator(f'.stripe [title^="{name}"]').click()
        p.locator(inside).first.wait_for()
    def shut(): p.locator('dialog header button').click(); expect(p.locator('dialog[open]')).to_have_count(0)
    def proposed():
        p.click('#new-task'); p.locator('#prompt').wait_for(); seen=(int(p.input_value('#provider')),p.input_value('#model')); shut(); return seen
    def go(number): p.goto(f'http://localhost:8799/#task-{number}'); p.reload(); button.wait_for()
    add=lambda name, **more: call('providers/','POST',{'name':name,'kind':'anthropic_compatible','base_url':'http://localhost:1298','model':'m',**more})['id']
    call(f'tasks/{task}/stop/','POST'); until(lambda: call(f'tasks/{task}/')['status']=='idle')
    usual=add('Predefinito',is_default=True); second=add('Seconda'); plans=add('Piani',base_url='http://localhost:1299'); bare=call('providers/','POST',{'name':'Senza chiave','kind':'anthropic'})['id']
    go(task); seen=proposed(); check('with another default set since, that one is proposed', seen==(usual,''), seen)
    button.click(); entry('Altro modello').click(); p.fill('#other-model','scelto-nel-menu'); p.keyboard.press('Enter'); until(lambda: saved()==(script,'scelto-nel-menu'))
    seen=proposed(); check('the model chosen in the conversation is proposed', seen==(script,'scelto-nel-menu'), seen)
    button.click(); entry('Seconda').click(); until(lambda: saved()==(second,''))
    seen=proposed(); check('the connection chosen in the conversation is proposed', seen==(second,''), seen)
    before={t['id'] for t in call('tasks/')}
    p.click('#new-task'); p.select_option('#provider',str(plans)); p.fill('#model','scelto-alla-nascita'); p.check('#planning'); p.fill('#prompt','Aggiungi i rimborsi'); p.locator('dialog .primary').click()
    until(lambda: {t['id'] for t in call('tasks/')}-before); planned=max(t['id'] for t in call('tasks/')); expect(p.locator('dialog[open]')).to_have_count(0)
    seen=proposed(); check('the choice of a new task is proposed at the next', seen==(plans,'scelto-alla-nascita'), seen)
    state=lambda: next(t for t in call('tasks/') if t['id']==planned)['state']; check('the new task comes to its plan', until(lambda: state()=='plan'), state())
    # The plan opens by itself in the task that has one: the next task starts from its conversation, not from an empty plan.
    p.goto(f'http://localhost:8799/#task-{planned}'); p.reload(); expect(p.locator('.right header').first).to_contain_text('Piano'); p.goto(f'http://localhost:8799/#task-{task}'); p.reload()
    check('a task without a plan shows its conversation', until(button.is_visible), p.locator('.right').inner_text()[:120])
    go(task); window('Task','.window-body.tasks'); strip=p.locator('.tasks .waiting'); badge=p.locator('.stripe [title^="Task"] .badge')
    check('a plan waits in the strip, to open', until(lambda: strip.locator('button').all_inner_texts()==['Apri']), strip.all_inner_texts())
    check('the icon counts it', badge.all_inner_texts()==['1'], badge.all_inner_texts()); check('and so does the title of the tab', p.title()=='(1) Banco', p.title())
    row=p.locator('.forest [role=treeitem].group').first; row.click(); check('a closed list says that somebody waits', 'Aspetta te' in row.inner_text(), row.inner_text()); row.click()
    strip.locator('button').click(); check('«Apri» goes to its plan', until(lambda: p.locator('.plan .page').count()==1), p.url); window('Task','.window-body.tasks')
    check('open, it leaves the strip and the icon', until(lambda: strip.count()==0 and badge.count()==0), badge.all_inner_texts()); check('not the title of the tab', p.title()=='(1) Banco', p.title())
    said='Senza chiave (non collegato)'
    p.click('#new-task'); offered=p.locator(f'#provider option[value="{bare}"]').text_content(); shut(); check('who cannot answer says so in a new task', offered==said, offered)
    go(task); button.click(); told=entry('Senza chiave').inner_text(); p.keyboard.press('Escape'); check('and in the menu of the conversation', said in told, told)
    folder=call(f'projects/{one}/open/','POST')['id']; call(f'tasks/{folder}/files/','POST',{'action':'create','path':'nota.txt'}); reviewer=p.locator('#reviewer')
    def review(number): go(number); window('Commit','.window-body.commit'); reviewer.wait_for()
    review(folder); offered=reviewer.locator(f'option[value="{bare}"]').text_content(); check('and at the review', offered==said, offered)
    chosen=next(x for x in (second,script) if str(x)!=reviewer.input_value()); reviewer.select_option(str(chosen)); review(folder)
    check('the reviewer chosen last is proposed again', reviewer.input_value()==str(chosen), reviewer.input_value())
    mine=call('tasks/','POST',{'project':one,'provider':chosen,'prompt':''})['id']; call(f'tasks/{mine}/files/','POST',{'action':'create','path':'nota.txt'})
    review(mine); check('who wrote the task is not proposed from memory', reviewer.input_value()!=str(chosen), reviewer.input_value())
    reviewer.select_option(str(chosen)); check('but can be picked', reviewer.input_value()==str(chosen), reviewer.input_value())
    b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
