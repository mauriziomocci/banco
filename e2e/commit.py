"""The Commit window: private files stay out, choices and message survive, a merge takes only what is its own."""
import os, re, shutil, subprocess, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
R=Path('/tmp/gitdemo'); OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); S=R/'shop'
def g(*a,cwd=S): return subprocess.run(['git',*a],cwd=cwd,text=True,capture_output=True,check=True).stdout.strip()
def put(name, text): (S/name).write_text(text)
shutil.rmtree(R,ignore_errors=True); R.mkdir(); g('clone','-q','/tmp/banco-e2e/ticketing-api',str(S),cwd=R); g('checkout','-qB','main'); g('remote','remove','origin'); g('config','user.name','Dev'); g('config','user.email','dev@example.com')
g('init','-q','--bare','-b','main',str(R/'r.git'),cwd=R); g('remote','add','origin',str(R/'r.git'))
put('gone.txt','old\n'); put('local.txt','one\n'); put('both.txt','base\n'); g('add','-A'); g('commit','-qm','test: start'); g('push','-qu','origin','main')
g('switch','-qc','other'); g('rm','-q','gone.txt'); put('theirs.txt','theirs\n'); put('both.txt','other\n'); g('add','-A'); g('commit','-qm','test: other'); g('switch','-q','main'); put('both.txt','mine\n'); g('commit','-qam','test: mine'); g('push','-q','origin','main')
put('local.txt','two\n'); put('scratch.py','X = 1\n'); put('feature.py','VALUE = 1\n'); put('notes.txt','private\n')
failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=12000)
    box=lambda name: p.locator(f'[aria-label="Includi {name}"]'); filled=lambda: [x for x in p.locator('.commit .primary').all_inner_texts()]; window=lambda name: p.locator(f'.stripe [title^="{name}"]').click()
    look=lambda name: [(p.emulate_media(color_scheme=t), p.wait_for_timeout(150), p.screenshot(path=OUT/f'commit-{name}-{t}.png')) for t in ('light','dark')]
    # A phone shows one window at a time: the conversation makes room, then comes back.
    narrow=lambda name: (p.locator('[aria-label="Nascondi Conversazione"]').click(), p.set_viewport_size({'width':375,'height':800}), p.wait_for_timeout(300), look(name+'-375'), p.set_viewport_size({'width':1440,'height':900}), p.locator('.bar [aria-label^="Conversazione"]').click(), p.wait_for_timeout(300))
    detail=lambda u: __import__('re').search(r'/api/tasks/\d+/$',u) is not None
    def fresh():  # until the page has read the task again, however long it takes
        with p.expect_request(lambda r: r.method=='GET' and detail(r.url)) as sent: p.evaluate("window.dispatchEvent(new Event('focus'))")
        sent.value.response().finished(); p.wait_for_timeout(400)
    # What the icon says, and why there is no commit yet: the reason is read with the button.
    icon=lambda: [(p.locator('.stripe [title^="Commit"]').get_attribute(name) or '').partition('), ')[2] for name in ('title','aria-label')]
    button=lambda: p.get_by_role('button',name='Commit',exact=True)
    def why():
        said=button().get_attribute('aria-describedby'); shown=p.locator('#commit-why').all_inner_texts()
        return shown[0] if said=='commit-why' and len(shown)==1 else (said,shown)
    NONE=(None,[])
    def pretend(**change):  # the page as the server would describe it
        gate=change.pop('gate',{}); now=lambda route: (lambda response: route.fulfill(response=response,json=(lambda task: {**task,**change,'gate':{**task['gate'],**gate}})(response.json())))(route.fetch()) if route.request.method=='GET' else route.continue_()
        p.route(detail,now); fresh(); said=why(); p.unroute(detail,now); fresh(); return said
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(S)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.status .branch').wait_for()
    p.keyboard.press('ControlOrMeta+k'); expect(p.locator('.changes')).to_contain_text('notes.txt')
    check('a changed file is ticked, a new one is not', [box(n).is_checked() for n in ('local.txt','feature.py','notes.txt')]==[True,False,False])
    every=p.get_by_role('checkbox',name='Tutti i file nuovi (3)',exact=True); check('the new files are apart, and one tick takes them all', every.count()==1)
    if every.count():
        every.check(); on=[box(n).is_checked() for n in ('feature.py','notes.txt','scratch.py')]; every.uncheck(); check('it ticks them all and unticks them', on==[True,True,True] and not any(box(n).is_checked() for n in ('feature.py','notes.txt','scratch.py')), on)
    heading=p.evaluate("() => { const e = document.querySelector('.changes .new span'), s = getComputedStyle(e), body = getComputedStyle(document.body); return [s.color === body.color, s.fontSize === body.fontSize]; }"); check('it reads as a box, not as a heading', heading==[True,True], heading)
    check('only one button is filled', filled()==['Commit'], filled()); look('new'); narrow('new')
    size=p.evaluate("() => { const e = document.querySelector('.changes label'); const r = e?.getBoundingClientRect(); return r ? [r.width, r.height] : []; }"); check('a tick is easy to hit', len(size)==2 and min(size)>=24, size)
    check('the icon says what its number counts', icon()==['4 file cambiati']*2, icon())
    deep=S/'backend/orders/services'; deep.mkdir(parents=True); (deep/'cart.py').write_text('X = 1\n'); fresh(); expect(p.locator('.changes')).to_contain_text('cart.py')
    room=p.locator('.changes li',has_text='cart.py').evaluate("(li) => { const [name, where] = ['.name', '.where'].map((c) => li.querySelector(c)); return [name.scrollWidth - name.clientWidth, where.clientWidth, li.closest('.commit').clientWidth]; }"); check('the folder gives way before the name of the file', room[0]<=0 and room[1]>0, room); look('names'); shutil.rmtree(S/'backend'); fresh()
    check('without a message, it says so', why()=='Scrivi il messaggio', why()); box('local.txt').uncheck(); check('without a file, it says so', why()=='Spunta almeno un file', why()); box('local.txt').check()
    p.fill('#commit','x'); check('nothing is missing, nothing is said', why()==NONE and button().is_enabled(), why())
    said=pretend(gate={'checks':{'state':'failed','failed':1},'open_comments':2}); check('in the folder of the project checks and comments stop nothing', said==NONE, said)
    said=pretend(gate={'ready':False,'checks':{'state':'failed','failed':1},'open_comments':2}); check('there only an agent at work does, and it says so', said=="L'agente è al lavoro", said); p.fill('#commit','')
    box('scratch.py').check(); (S/'scratch.py').unlink(); fresh(); box('feature.py').check(); p.fill('#commit','feat: add a value'); window('Progetto'); window('Commit'); check('ticks and message survive another window', box('feature.py').is_checked() and p.input_value('#commit')=='feat: add a value', p.input_value('#commit'))
    p.reload(); p.locator('#commit').wait_for(); expect(p.locator('.changes')).to_contain_text('notes.txt'); check('and a reload', box('feature.py').is_checked() and p.input_value('#commit')=='feat: add a value')
    # While Banco is still reading them, it does not say that there are none.
    diffs=re.compile(r'/diff/$'); reading=p.locator('.commit .changes [role=status]'); listed=lambda: p.locator('.commit .changes').inner_text()
    waiting=[]; p.route(diffs,lambda route: waiting.append(route)); p.reload(); p.locator('#commit').wait_for()
    check('while the changes are read for the first time, it says so', reading.all_inner_texts()==['Leggo le modifiche…'] and 'Nessuna modifica' not in listed(), listed()); check('once: the commit has nothing to tick yet', why()=='Spunta almeno un file', why()); look('reading')
    [route.continue_() for route in waiting]; p.unroute(diffs); expect(p.locator('.changes')).to_contain_text('notes.txt'); check('once read, the words go', reading.count()==0, reading.count())
    # Where the keyboard is: in the list of the files, or on a command.
    on=lambda: p.evaluate("(() => { const e = document.activeElement; return e.closest('.changes') ? '.changes' : e.id === 'project' ? '#project' : e.innerText.slice(0, 40); })()")
    # Git or the agent propose a message while one is being written.
    def comes(what):  # a busy machine is slow, not wrong
        for _ in range(60):
            if what(): return True
            p.wait_for_timeout(100)
        return False
    offered='feat: proposed'
    def propose(route): response=route.fetch(); route.fulfill(response=response,json={**response.json(),'commit_message':offered}) if route.request.method=='GET' else route.continue_()
    p.route(detail,propose); fresh(); take=p.get_by_role('button',name='Usa il messaggio proposto',exact=True); check('a proposal does not take the place of what was written', p.input_value('#commit')=='feat: add a value' and take.count()==1, p.input_value('#commit'))
    if take.count():
        look('proposal'); p.locator('#commit').press('End'); p.keyboard.type('s'); check('it waits while one writes', p.input_value('#commit')=='feat: add a values' and take.count()==1); take.click(); check('the proposal comes when asked', p.input_value('#commit')==offered and take.count()==0, p.input_value('#commit'))
    offered='feat: proposed again'; fresh(); check('a proposal nobody touched gives way to the next', comes(lambda: p.input_value('#commit')==offered), p.input_value('#commit')); p.unroute(detail); fresh()
    asked=[]; p.on('request', lambda r: r.url.endswith('/commit/') and asked.append(r.url)); enter=lambda: (p.locator('#commit').press('ControlOrMeta+Enter'), p.wait_for_timeout(700))
    p.fill('#commit',''); enter(); check('the shortcut waits for a message, like the button', not asked and p.input_value('#commit')=='', len(asked)); p.fill('#commit','feat: add a value')
    hint=p.get_by_role('button',name='Commit',exact=True).get_attribute('title') or ''; check('the button says its shortcut', hint.startswith('Commit (') and ('Enter' in hint or '↩' in hint), hint)
    p.clock.install(); news=p.locator('.notice[role=status]'); wait=lambda seconds: (p.clock.run_for(seconds*1000), p.wait_for_timeout(100))
    enter(); check('the shortcut commits', comes(lambda: asked) and len(asked)==1, len(asked)); said=p.locator('.notice').first; expect(said).to_be_visible(); check('the private file stays out, and Banco says it', 'Fuori: notes.txt.' in said.inner_text() and g('show','--name-only','--format=','HEAD').split()==['feature.py','local.txt'], said.inner_text().replace('\n',' ')); expect(box('local.txt')).to_have_count(0)
    wait(5); early=news.count(); wait(6); check('a good news stays ten seconds, then leaves', (early,news.count())==(1,0), (early,news.count()))
    check('the message is empty for the next one', p.input_value('#commit')==''); check('one file is one', icon()==['1 file cambiato']*2, icon()); expect(p.locator('.commit >> text="Push"')).to_be_visible(); check('with nothing ticked the filled button is Push', filled()==['Push'], filled()); look('pushed')
    put('scratch.py','X = 2\n'); fresh(); expect(box('scratch.py')).to_be_visible(); check('a file that comes back is new again', not box('scratch.py').is_checked()); (S/'scratch.py').unlink(); fresh()
    p.click('.commit >> text=Annulla commit'); expect(box('feature.py')).to_be_visible(); check('undoing the commit finds the same ticks', box('feature.py').is_checked() and not box('notes.txt').is_checked()); check('and the keyboard goes to the list', comes(lambda: on()=='.changes'), on())
    # The keyboard leaves "Commit" by itself: one more Enter, or one held down, must not press what undoes it.
    def late(how):
        done=g('rev-parse','HEAD',cwd=where); expect(button()).to_be_enabled(); button().focus(); p.keyboard.down('Enter'); how=='again' and p.keyboard.up('Enter')
        for _ in range(200):  # held down, a key comes again some thirty times in a second
            if g('rev-parse','HEAD',cwd=where)!=done and on()!='Commit' and undo.count(): break
            p.wait_for_timeout(40); how=='held' and p.keyboard.down('Enter')
        made=g('rev-parse','HEAD',cwd=where); p.wait_for_timeout(200)
        for _ in range(20 if how=='held' else 1): p.keyboard.down('Enter'); p.wait_for_timeout(40)
        p.keyboard.up('Enter'); p.wait_for_timeout(1500); return made!=done and g('rev-parse','HEAD',cwd=where)==made
    undo=p.locator('.commit >> text=Annulla commit'); place=lambda: p.evaluate('document.activeElement.id')
    for how in ('again','held'):
        where=S; p.fill('#commit','feat: late key'); kept=late(how); check(f'Enter {how}: with files left out the commit stays', kept and place()=='commit', (g('log','--format=%s','-2'),place()))
        if undo.count(): undo.click(); expect(news).to_contain_text('Commit annullato')  # its notice comes last
    p.fill('#commit','')
    news.hover(); wait(25); held=news.count(); p.mouse.move(700,700); wait(11); check('it stays under the pointer, and leaves after it', (held,news.count())==(1,0), (held,news.count()))
    # A merge in conflict, with one's own work around.
    p.fill('#commit','feat: add a value'); p.get_by_role('button',name='Commit',exact=True).click(); expect(box('feature.py')).to_have_count(0); put('local.txt','three\n')
    close=news.get_by_role('button',name='Chiudi avviso'); close.focus(); wait(25); held=news.count()
    if held: close.press('Enter')
    check('it stays with the keyboard on it, and its button closes it', (held,news.count())==(1,0), (held,news.count()))
    subprocess.run(['git','merge','-q','other'],cwd=S,capture_output=True); put('both.txt','both\n'); put('theirs.txt','theirs, corrected\n'); fresh(); expect(p.locator('.changes')).to_contain_text('theirs.txt'); box('local.txt').uncheck()
    check('in a merge the new files say what goes in anyway', 'Quelli del merge entrano comunque' in p.locator('.changes').inner_text()); look('merge')
    p.fill('#commit','merge: other'); p.get_by_role('button',name='Commit',exact=True).click(); expect(p.locator('.unfinished')).to_have_count(0)
    check('the merge takes its files and nothing else', g('show','HEAD:theirs.txt')=='theirs, corrected' and len(g('log','-1','--format=%P').split())==2 and sorted(g('status','--porcelain').split('\n'))==['?? notes.txt','M local.txt'], g('status','--porcelain').replace('\n',' '))
    fresh(); p.locator('.commit >> text="Push"').click(); sent=p.locator('.notice',has_text='Branch inviato'); expect(sent).to_be_visible(); check('a push says what it does not take', 'Non committati: local.txt, notes.txt.' in sent.inner_text(), sent.inner_text().replace('\n',' '))
    # A file is read while others are read, seen in another way, or closed: how it was asked for is not lost, nor kept.
    def held(kind):  # the reads of local.txt wait here until they are let go
        waiting=[]; p.route(re.compile(rf'/{kind}/\?path=local\.txt'),lambda route: waiting.append(route)); return waiting
    def release(waiting):  # the last asked for is the first to come
        while waiting: waiting.pop().continue_(); p.wait_for_timeout(300)
    row=p.locator('.changes button',has_text='local.txt'); view=p.get_by_role('button',name='Differenze',exact=True); shut=p.locator('[aria-label="Chiudi local.txt"]')
    marked=lambda: comes(lambda: p.locator('.cm-changedLine').count()==1) and view.get_attribute('aria-pressed')=='true'; says=lambda word: comes(lambda: word in p.locator('.cm-content').inner_text())
    # Every news has it read again: those that come meanwhile wait, after the last one asked for has been answered.
    reread=re.compile(r'/api/tasks/\d+/(diff/)?$'); coming=set(); p.on('request',lambda r: coming.add(r) if reread.search(r.url) else None); p.on('requestfinished',coming.discard); p.on('requestfailed',coming.discard)
    kept_back=[]; put_off=lambda route: kept_back.append(route); fresh(); p.route(reread,put_off); earlier=set(coming); comes(lambda: not earlier & coming); p.wait_for_timeout(100)
    originals=held('original'); row.click(); p.wait_for_timeout(700); times=len(originals); release(originals)
    check('a file of the list opens with its differences', marked()); check('and is read once', times==1, times); p.unroute(reread,put_off); [route.continue_() for route in kept_back]; look('differenze')
    files=held('file'); put('local.txt','four\n'); fresh(); comes(lambda: files); view.click(); release(files)
    check('a view chosen while the file is read again stays', says('four') and view.get_attribute('aria-pressed')=='false'); p.unroute(re.compile(r'/file/\?path=local\.txt'))
    shut.click(); row.click(); comes(lambda: originals); put('local.txt','five\n'); fresh(); comes(lambda: len(originals)>1); times=len(originals); release(originals)
    check('read more than once, it opens with its differences', times>1 and marked() and says('five'), times)
    shut.click(); row.click(); comes(lambda: originals); shut.click(); release(originals); window('Progetto'); p.locator('.tree [role=treeitem]',has_text='local.txt').first.dblclick(); comes(lambda: originals); release(originals)
    check('closed before it was read, it opens from the tree as it is', says('five') and view.get_attribute('aria-pressed')=='false'); p.unroute(re.compile(r'/original/\?path=local\.txt')); window('Commit')
    # In a copy everything is committed before the push: nothing stays out.
    p.evaluate("async () => { const { csrf } = await (await fetch('/api/auth/')).json(); await fetch('/api/projects/1/', { method: 'PATCH', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: JSON.stringify({ checks: [] }) }); }")
    p.click('#new-task'); p.fill('#prompt','Aggiungi un file'); p.click('text=Apri senza agente'); expect(p.locator('.composer .place')).to_contain_text('copia del progetto'); copy=Path(g('worktree','list','--porcelain').split('worktree ')[-1].split('\n')[0]); 
    window('Commit') if not p.locator('.commit').count() else None; expect(p.locator('.commit .changes')).to_have_text('Nessuna modifica'); waiting=[]; p.route(diffs,lambda route: waiting.append(route))
    (copy/'copy.txt').write_text('new\n'); (copy/'second.txt').write_text('new\n'); fresh()
    check('read again after an empty list, it says that it is reading', reading.all_inner_texts()==['Leggo le modifiche…'] and 'Nessuna modifica' not in listed(), listed()); look('reading-again')
    [route.continue_() for route in waiting]; p.unroute(diffs)
    fresh(); window('Commit') if not p.locator('#commit').count() else None; expect(p.locator('.changes')).to_contain_text('copy.txt'); p.fill('#commit','feat: add a file')
    check('in a task the number counts the whole task', icon()==['2 file cambiati nel task']*2, icon()); (copy/'second.txt').unlink(); fresh(); check('and one file is one there too', comes(lambda: icon()==['1 file cambiato nel task']*2), icon())
    for gate,text in (({'open_comments':2},'Chiudi i 2 commenti aperti'),({'open_comments':1},'Chiudi il commento aperto'),({'checks':{'state':'failed','failed':1}},'Prima devono passare le verifiche'),({},"L'agente è al lavoro")): said=pretend(gate={'ready':False,**gate}); check(f'in a task it says: {text}', said==text, said)
    said=pretend(status='working',gate={'ready':False,'checks':{'state':'stale','failed':0}}); check('while the agent works, its checks wait', said=="L'agente è al lavoro", said)
    button().click(); push=p.locator('.commit >> text="Push"'); expect(push).to_be_visible(); check('once committed there is nothing left to count', icon()==['',''], icon()); push.click(); sent=p.locator('.notice',has_text='Branch inviato'); expect(sent).to_be_visible()
    check('a push from a copy calls nothing uncommitted', 'Non committati' not in sent.inner_text() and g('ls-tree','--name-only',g('branch','--show-current',cwd=copy),'copy.txt',cwd=R/'r.git')=='copy.txt', sent.inner_text().replace('\n',' '))
    # What is said before a task is deleted is true for a copy on no branch too, where the page knows only the last one it was on.
    p.click('.menubar >> text=File'); p.locator('.menubar .menu button',has_text='Elimina il task').click(); ask=p.locator('dialog'); expect(ask.locator('h2')).to_have_text('Eliminare il task?'); check('deleting a task promises the commits, and no branch', ask.locator('p').first.inner_text()=='Si perdono la conversazione e le modifiche non committate. I commit restano nel repository.', ask.inner_text()); p.keyboard.press('Escape'); expect(ask).to_have_count(0)
    # Where the work is, and the way to the window that merges it: the branch chosen, and the click left to the person.
    commit=p.locator('.commit'); bridge=commit.get_by_role('button',name='Unisci…',exact=True); own=g('branch','--show-current',cwd=copy); empty=lambda: commit.locator('.empty').inner_text()
    fold=commit.locator('details'); check('after the commit the files of the task are folded away', fold.count()==1 and fold.locator('summary').inner_text()=='File del task' and not fold.locator('.changes').is_visible())
    if fold.count(): fold.locator('summary').click(); check('and one click shows them', 'copy.txt' in fold.locator('.changes').inner_text()); fold.locator('summary').click()
    fresh(); SURE='Il commit è nella copia del task. Da qui si annulla solo un commit fatto da Banco, che sta su un branch e non è ancora altrove.'; check('once sent it says why there is no way back, and not that main lacks it', empty()==SURE, empty()); look('sent')
    (copy/'more.txt').write_text('new\n'); fresh(); more=p.locator('.changes button',has_text='more.txt'); more.wait_for(state='attached'); check('with something to commit the list is open and there is no merge', more.is_visible() and p.locator('#commit').is_visible() and bridge.count()==0)
    p.fill('#commit','feat: add more'); where=copy; kept=late('held'); check('Enter held: the commit stays', kept, g('log','--format=%s','-2',cwd=copy)); check('the keyboard goes to the words that say how it ended', place()=='committed' and on()==empty()[:40], (place(),on()))
    check('not sent, it says that main lacks it', empty()=='Il commit è nella copia del task. In main non c\'è ancora.', empty()); check('with a remote the filled button is Push', bridge.count()==1 and filled()==['Push'], filled()); look('where'); narrow('where')
    g('remote','remove','origin'); fresh(); check('without one it is the merge', filled()==['Unisci…'], filled()); look('where-local'); g('remote','add','origin',str(R/'r.git'))
    def gate(**values):  # the answer of the server, but for these values of the gate
        def change(route): response=route.fetch(); body=response.json(); route.fulfill(response=response,json={**body,'request_url':values.get('url',body['request_url']),'gate':{**body['gate'],**{k:v for k,v in values.items() if k!='url'}}}) if route.request.method=='GET' else route.continue_()
        p.unroute(detail); p.route(detail,change); fresh()
    lines=lambda: commit.locator('.gates li').all_inner_texts()
    gate(checks={'state':'missing','failed':0}); check('with checks to run there is no merge, and their line says why', bridge.count()==0 and lines()==['Verifiche da eseguire'], lines()); look('where-blocked')
    if commit.locator('.gates button').count(): commit.locator('.gates button').click(); check('the line opens the checks', p.locator('.under header').first.inner_text().startswith('Verifiche')); p.locator('[aria-label="Nascondi Verifiche"]').click()
    gate(open_comments=2); check('nor with comments open', bridge.count()==0 and lines()==['2 commenti aperti'], lines())
    gate(url='https://example.com/new'); check('with a merge request to open, that is the way', bridge.count()==0 and commit.locator('a').inner_text()=='Apri la merge request')
    p.unroute(detail); fresh(); before=g('rev-parse','HEAD'); g('switch','-qc','sviluppo'); origin=p.input_value('#task')
    if bridge.count():
        bridge.click(); box2=p.locator('dialog'); expect(box2.locator('h2')).to_have_text('Unisci in sviluppo'); picked=box2.locator('.branches li.open'); check('the window that merges has the branch of the task chosen', picked.locator('.name span').inner_text()==own and box2.locator('.primary').all_inner_texts()==['Unisci in sviluppo'] and box2.locator('#new-branch').count()==0, box2.locator('.primary').all_inner_texts()); look('bridge')
        p.keyboard.press('Escape'); expect(box2).to_have_count(0); check('closing it merges nothing', g('rev-parse','HEAD')==before); p.reload(); expect(p.locator('.status .branch')).to_contain_text('sviluppo'); p.wait_for_timeout(500); check('and it does not come back by itself', box2.count()==0)
        p.select_option('#task',value=origin); expect(p.locator('.composer .place')).to_contain_text('copia del progetto'); bridge.click(); box2.locator('.primary').click(); expect(box2).to_have_count(0); expect(news).to_contain_text('Unito in sviluppo.'); check('one more click merges it', (S/'more.txt').exists()); p.select_option('#task',value=origin); expect(bridge).to_be_visible()
    else: check('there is a way to the window that merges', False)
    # Merged into the branch of the folder, whatever its name: Banco says so, and offers no way back that is not one.
    # The agent may have changed branch in the copy: merging the one of the task then leaves the last commit out, and git says yes.
    g('switch','-qc','altro',cwd=copy); (copy/'later.txt').write_text('new\n'); fresh(); expect(p.locator('.changes')).to_contain_text('later.txt'); p.fill('#commit','feat: add another'); held=[]; p.route('**/commit/',held.append); p.get_by_role('button',name='Commit',exact=True).click(); comes(lambda: held); p.focus('#project'); [route.continue_() for route in held]; p.unroute('**/commit/'); undo=p.locator('.commit >> text=Annulla commit'); expect(undo).to_be_visible(); p.wait_for_timeout(500); check('who has gone elsewhere meanwhile stays there', on()=='#project', on()); task=p.input_value('#task')
    p.select_option('#task',label='Cartella del progetto'); expect(p.locator('.status .branch')).to_contain_text('sviluppo')
    menu=lambda name: (p.click('.menubar >> text=Git'), p.locator('.menubar .menu button',has_text=name).click()); ask=lambda: (menu('Merge…'), p.locator('.branches .name',has_text=own).first.dblclick())
    def merge():
        ask(); expect(p.locator('dialog')).to_have_count(0); return news.inner_text().replace('\n',' ') if comes(news.count) else ''
    said=merge(); check('a merge that leaves the last commit out says so, and where it is', 'Unito' not in said and "L'ultimo commit del task non è in sviluppo. Si trova qui: altro." in said and not (S/'later.txt').exists(), said); look('left-out')
    # What was said of the merge before goes away with the next one, not when the search of the work answers.
    g('branch','-qf',own,'altro'); held=[]; p.route(re.compile(r'/log/'),lambda route: held.append(route)); ask(); expect(p.locator('dialog')).to_have_count(0); free=comes(lambda: held); check('the old answer does not stay while the new one is looked for', free and news.count()==0, news.all_inner_texts())
    [route.continue_() for route in held]; p.unroute(re.compile(r'/log/')); said=news.inner_text().replace('\n',' ') if comes(lambda: 'Unito' in ' '.join(news.all_inner_texts())) else ' '.join(news.all_inner_texts()); check('a merge says it is done, and where', 'Unito in sviluppo.' in said and (S/'later.txt').exists(), said); look('merged')
    said=merge(); check('with nothing to merge it does not say so', 'Unito' not in said and 'sviluppo ha già questi commit' in said, said)
    # The search holds nobody: the window closes and another command starts. What comes late does not cover how that one ended.
    g('fetch','-q','origin'); g('branch','-qu','origin/main'); g('remote','set-url','origin',str(R/'nowhere')); fresh(); held=[]; p.route(re.compile(r'/log/'),lambda route: held.append(route)); ask()
    free=comes(lambda: held) and comes(lambda: p.locator('dialog').count()==0); check('the window does not wait for the search of the work', free, len(held)); bad=p.locator('.notice.bad')
    if free: menu('Pull'); check('another command starts, and says how it failed', comes(bad.count) and 'Il remoto non risponde' in bad.inner_text(), p.locator('.notice').all_inner_texts())
    [route.continue_() for route in held]; p.unroute(re.compile(r'/log/')); p.wait_for_timeout(1500); check('what comes late does not cover it', bad.count()==1, p.locator('.notice').all_inner_texts()); check('and what is old by then is not told', news.count()==0, news.all_inner_texts()); expect(p.locator('dialog')).to_have_count(0)
    # An error waits for who reads: a command that goes well elsewhere does not close it.
    g('branch','-f',own,'altro'); said=merge(); check('a merge that goes well leaves the error of before', bad.count()==1 and 'Il remoto non risponde' in bad.inner_text(), p.locator('.notice').all_inner_texts()); bad.locator('button').click(); expect(bad).to_have_count(0)
    g('branch','--unset-upstream'); g('remote','set-url','origin',str(R/'r.git')); fresh()
    p.route(re.compile(r'/log/'),lambda route: route.abort()); said=merge(); check('a merge whose work cannot be looked for is not a failed merge', f'Il branch {own} è in sviluppo.' in said, said); p.unroute(re.compile(r'/log/'))
    p.select_option('#task',value=task); expect(p.locator('.composer .place')).to_contain_text('copia del progetto'); window('Commit') if not p.locator('.commit').count() else None; expect(p.locator('.commit >> text="Push"')).to_be_visible(); check('once merged the commit is not offered to undo', undo.count()==0); reason=commit.locator('p.empty').inner_text(); check('and the page says why', reason==SURE, reason); look('no-undo')
    # Two files with one name are told apart by the folder, that is read whole at every width.
    twin='calculate_delivery_total_for_customer.py'; homes=['shop/orders/services','shop/returns/services']
    for home in homes: (S/home).mkdir(parents=True,exist_ok=True); (S/home/twin).write_text('X = 1\n')
    (S/'shop/urls.py').write_text('X = 1\n'); p.select_option('#task',label='Cartella del progetto'); fresh(); READ="""(all) => all.map((row) => ['.name', '.where'].map((part) => { const e = row.querySelector(part), r = e.getBoundingClientRect(); return e.checkVisibility() && r.width > 0 && e.scrollWidth <= e.clientWidth + 1 ? e.textContent : ''; }))"""
    for width in (1440,1024,375,320):
        p.set_viewport_size({'width':width,'height':800}); p.wait_for_timeout(300); p.locator('.changes').is_visible() or window('Commit'); files=p.locator('.changes button',has_text=twin); files.first.wait_for(); read=files.evaluate_all(READ); check(f'{width}: two files with one name are told apart', sorted(read)==[[twin,home] for home in homes], read); broken=files.first.locator('.name, .where').evaluate_all("(all) => all.flatMap((e) => [...e.childNodes]).filter((n) => n.nodeType === 3).filter((n) => { const r = document.createRange(); r.selectNode(n); return r.getClientRects().length > 1; }).map((n) => n.data)"); check(f'{width}: and no word of them is broken', not broken, broken); near=files.nth(1).locator('.name').bounding_box()['y']-(lambda r: r['y']+r['height'])(files.first.locator('.where').bounding_box() or files.first.bounding_box()); check(f'{width}: there is room between one file and the next', near>=8, near)
        short=p.locator('.changes button',has_text='urls.py'); name,where=(short.locator(part).bounding_box() for part in ('.name','.where')); check(f'{width}: a short one stays on one line', bool(name and where) and where['x']>=name['x']+name['width'] and abs(where['y']-name['y'])<=4, (name,where)); files.first.scroll_into_view_if_needed(); look(f'twins-{width}')
    # A branch before its first commit has no last one to add to, and its first one can be undone like any other.
    p.set_viewport_size({'width':1440,'height':800}); p.wait_for_timeout(300); p.locator('.commit').count() or window('Commit'); g('add','-A'); g('commit','-qm','test: all of it'); put('again.txt','one\n'); fresh(); last=p.get_by_role('checkbox',name="Aggiungi all'ultimo commit"); check('after a commit there is one to add to', comes(lambda: last.count()==1)); last.check()
    (S/'again.txt').unlink(); g('switch','-q','--orphan','nuovo'); put('first.txt','one\n'); fresh(); expect(p.locator('.changes')).to_contain_text('first.txt'); check('before the first there is none', button().count()==1 and last.count()==0, last.count()); look('first')
    box('first.txt').check(); p.fill('#commit','feat: start again'); bodies=[]; p.on('request',lambda r: bodies.append(r.post_data_json) if r.method=='POST' and r.url.endswith('/commit/') else None); button().click(); check('a tick from the branch before asks for nothing here', comes(lambda: bodies) and bodies[0]['amend'] is False, [x['amend'] for x in bodies]); undo=p.locator('.commit >> text=Annulla commit'); expect(undo).to_be_visible(); check('the first commit is made', g('log','--format=%s')=='feat: start again'); failures=p.locator('.notice.bad').count(); undo.click()
    check('and undone', comes(lambda: not g('branch','--list','nuovo')) and g('branch','--show-current')=='nuovo', p.locator('.notice').all_inner_texts()); check('with its file still there, and no error', (S/'first.txt').read_text()=='one\n' and p.locator('.notice.bad').count()==failures and comes(lambda: box('first.txt').count()==1 and last.count()==0), p.locator('.notice').all_inner_texts())
    # A copy on no branch, whose first commit is nowhere else: none of the reasons told may be false.
    p.locator('#task').count() or p.locator('[aria-label^="Conversazione"][aria-pressed]').click(); p.select_option('#task',value=task); expect(p.locator('.composer .place')).to_contain_text('copia del progetto'); p.locator('.commit').count() or window('Commit'); g('switch','-q','--orphan','prima',cwd=copy); (copy/'first.txt').write_text('one\n'); fresh(); expect(p.locator('.changes')).to_contain_text('first.txt')
    p.fill('#commit','feat: first of the copy'); button().click(); expect(undo).to_be_visible(); g('checkout','-q','--detach',cwd=copy); g('branch','-qD','prima',cwd=copy); fresh(); check('on no branch it says nothing false', comes(lambda: undo.count()==0) and g('branch','--contains',g('rev-parse','HEAD',cwd=copy),'--format=%(refname)') in ('','(HEAD detached at '+g('rev-parse','--short','HEAD',cwd=copy)+')') and empty()==SURE, empty()); look('nowhere')
    b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
