"""The tree of the conversations: projects, tasks and what came from them, who waits, the ones put away."""
import json, os, shutil, subprocess, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; R=Path('/tmp/banco-e2e-tree'); OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''),flush=True)
    if not ok: failed.append(name)
shutil.rmtree(R,ignore_errors=True); R.mkdir(); subprocess.run(['git','clone','-q',SAMPLE,str(R/'billing-api')],check=True)
CALL="""async ([path, method, body]) => { const { csrf } = await (await fetch('/api/auth/')).json(); const r = await fetch('/api/' + path, { method, headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: body ? JSON.stringify(body) : undefined }); return r.status === 204 ? null : await r.json(); }"""
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=12000)
    call=lambda path, method='GET', body=None: p.evaluate(CALL,[path,method,body])
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra'); p.locator('.welcome button').wait_for()
    one=call('projects/','POST',{'path':SAMPLE})['id']; two=call('projects/','POST',{'path':str(R/'billing-api')})['id']; call(f'projects/{one}/open/','POST')
    model=call('providers/','POST',{'name':'Claude Code locale','kind':'anthropic_compatible','base_url':'http://localhost:1298','model':'qwen3-coder-30b'})['id']
    def new(title, project=one, parent=None):
        pk=call('tasks/','POST',{'project':project,'provider':model,'prompt':'','parent':parent})['id']; call(f'tasks/{pk}/','PATCH',{'title':title}); return pk
    top=new('Impedisci la doppia validazione'); child=new('Prova di carico con cento richieste insieme sulla stessa validazione, in parallelo',parent=top); low=new('Verifica il vincolo su PostgreSQL',parent=child); other=new('Fatture elettroniche',project=two)
    p.goto(f'http://localhost:8799/#task-{top}'); p.reload(); p.locator('#message').wait_for(); p.keyboard.press('ControlOrMeta+2')
    tree=p.get_by_role('tree',name='Task'); row=lambda name: tree.get_by_role('treeitem',name=name); check('there is a tree', tree.count()==1)
    if not tree.count(): print('failed:',failed); sys.exit(1)
    level=lambda name: row(name).get_attribute('aria-level'); left=lambda name: round(row(name).locator('b').bounding_box()['x'])
    check('projects, tasks and what came from them', [level(n) for n in ('ticketing-api','Cartella del progetto','Impedisci','Prova di carico','Verifica il vincolo')]==['1','2','2','3','4'], [level(n) for n in ('ticketing-api','Impedisci','Prova di carico','Verifica il vincolo')])
    check('each level goes in by 20 px', left('Prova di carico')-left('Impedisci')==20 and left('Verifica il vincolo')-left('Prova di carico')==20, (left('Impedisci'),left('Prova di carico')))
    check('a quiet row is 34 px high, with no word', round(row('Impedisci').bounding_box()['height'])==34 and row('Impedisci').inner_text().strip()=='Impedisci la doppia validazione', (row('Impedisci').bounding_box()['height'],row('Impedisci').inner_text()))
    check('a long title takes two lines and is whole in its name', row('Prova di carico').bounding_box()['height']<=62 and 'in parallelo' in row('Prova di carico').get_attribute('title'))
    check('the open one is marked', row('Impedisci').get_attribute('aria-selected')=='true'); check('another project is closed', row('billing-api').get_attribute('aria-expanded')=='false' and row('Fatture').count()==0)
    row('billing-api').click(); check('a click opens it', row('Fatture').count()==1); row('Fatture').click(); expect(p.locator('.bar #project')).to_have_value(str(two)); check('a task of another project opens with its project', True); row('Impedisci').click(); expect(p.locator('.bar #project')).to_have_value(str(one))
    # The keys.
    row('Impedisci').focus(); p.keyboard.press('ArrowDown'); now=lambda: p.evaluate("document.activeElement.querySelector('b')?.textContent ?? ''"); check('the arrows move', now().startswith('Prova'), now()); p.keyboard.press('ArrowLeft'); check('left closes', row('Verifica il vincolo').count()==0); p.keyboard.press('ArrowLeft'); check('and goes to the one above', now().startswith('Impedisci'), now())
    p.keyboard.press('ArrowDown'); p.keyboard.press('ArrowRight'); check('right opens', row('Verifica il vincolo').count()==1); p.keyboard.press('Enter'); expect(p.locator('.right #task')).to_have_value(str(child)); check('Enter opens the task', True); p.wait_for_timeout(400); check('and the keys stay in the tree', now().startswith('Prova'), now()); check('one stop for Tab', tree.locator('[role=treeitem][tabindex="0"]').count()==1)
    # The menu of a row.
    menu=lambda name: (row(name).hover(), row(name).locator('.more').click()); entry=lambda text: p.locator('.menu [role=menuitem]',has_text=text)
    menu('Verifica il vincolo'); check('the menu says what can be done', p.locator('.menu [role=menuitem]').all_inner_texts()==['Apri','Nuovo task da qui…','Rinomina…','Archivia'], p.locator('.menu [role=menuitem]').all_inner_texts()); entry('Rinomina').click(); p.fill('#title','Vincolo su PostgreSQL 16'); p.keyboard.press('Enter'); expect(row('Vincolo su PostgreSQL 16')).to_have_count(1); check('a task gets another name', True)
    menu('Vincolo su PostgreSQL 16'); entry('Rinomina').click(); p.fill('#title','Un nome a metà'); talking=p.locator('.right').count(); p.set_viewport_size({'width':800,'height':900}); p.wait_for_timeout(300); check('the name being written survives a narrower window', p.locator('#title').count()==1 and p.input_value('#title')=='Un nome a metà'); p.keyboard.press('Escape'); p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300)
    if not tree.count(): p.locator('.stripe [title^="Task"]').click()
    if talking and not p.locator('.right').count(): p.locator('.bar [aria-label="Conversazione"]').click()
    if not p.locator('.right').count(): p.locator('.bar [aria-label="Conversazione"]').click()
    p.click('#task-model'); entry('Altro modello').click(); p.fill('#other-model','un-modello-a-metà'); p.set_viewport_size({'width':720,'height':450}); p.wait_for_timeout(300); check('what is written in a window of the conversation survives a narrower one', p.locator('#other-model').count()==1 and p.input_value('#other-model')=='un-modello-a-metà'); p.keyboard.press('Escape'); p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300)
    if not p.locator('.right').count(): p.locator('.bar [aria-label="Conversazione"]').click()
    if not tree.count(): p.locator('.stripe [title^="Task"]').click()
    menu('Prova di carico'); entry('Archivia').click(); expect(row('Prova di carico')).to_have_count(0); check('put away, what came from it goes up', level('Vincolo')=='3', level('Vincolo')); check('and the archive counts it', 'Archiviati (1)' in row('Archiviati').inner_text() and row('Archiviati').get_attribute('aria-expanded')=='false')
    row('Archiviati').click(); check('the archive opens', row('Prova di carico').count()==1); menu('Prova di carico'); entry('Riporta').click(); expect(row('Archiviati')).to_have_count(0); check('brought back, it is where it was', (level('Prova di carico'),level('Vincolo'))==('3','4'))
    menu('Impedisci'); entry('Nuovo task da qui').click(); p.locator('dialog #prompt').wait_for(); p.keyboard.press('Escape'); p.wait_for_timeout(300); opened=p.locator('.right #task').input_value(); check('who gives up stays in the task that was open', opened==str(child), opened); menu('Impedisci'); entry('Nuovo task da qui').click(); check('a new task says where it comes from', 'Impedisci la doppia validazione' in p.locator('dialog').inner_text()); p.click('text=Apri senza agente'); expect(row('Lavoro manuale')).to_have_count(1); check('and stays under it', level('Lavoro manuale')=='3')
    if not row('Fatture').count(): row('billing-api').click()
    menu('Fatture'); entry('Nuovo task da qui').click(); named=p.locator('dialog h2').inner_text(); check('from a task of another project it is made in that one', named=='Nuovo task in billing-api', named); p.keyboard.press('Escape'); expect(p.locator('dialog')).to_have_count(0)
    # Who waits.
    asks=call('tasks/','POST',{'project':two,'provider':model,'prompt':'Deploy di prova'})['id']; band=p.locator('.waiting'); expect(band).to_contain_text('1 task aspetta te'); check('who waits is said above the tree', True)
    row('billing-api').click() if row('billing-api').get_attribute('aria-expanded')=='true' else None; check('a closed project says who waits inside', 'Aspetta te' in row('billing-api').inner_text(), row('billing-api').inner_text())
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'tree-{theme}.png')
    band.get_by_role('button',name='Rispondi').click(); expect(p.locator('.waiting .request')).to_contain_text('make deploy-staging'); check('the request is there, with its project and its task', 'billing-api' in band.inner_text() and 'Deploy di prova' in band.inner_text(), band.inner_text()[:90])
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'tree-answer-{theme}.png')
    p.locator('.waiting button',has_text='Nega').click(); expect(band).to_have_count(0); check('answered from here, the open task is still the same', p.locator('.right #task option:checked').inner_text()=='Lavoro manuale')
    for width in (320,375,768,1024): p.set_viewport_size({'width':width,'height':812}); p.wait_for_timeout(200); over=p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"); check(f'nothing sticks out at {width}', over<=0, over)
    p.set_viewport_size({'width':375,'height':812}); p.wait_for_timeout(200)
    p.locator('.stripe [title^="Task"]').click()
    p.screenshot(path=OUT/'tree-375.png'); more=row('Impedisci').locator('.more'); check('on a narrow screen the menu is in sight and easy to hit', more.evaluate("e => { const r = e.getBoundingClientRect(); return e.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); }") and more.bounding_box()['height']>=44, more.bounding_box()); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
