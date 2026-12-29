"""The board of a project: what is in each column, the search, the copies, from the menu and from the first page."""
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from board import EPIC, OUT, SAMPLE, URL, check, done, epics, git, sound, start
with sync_playwright() as pw:
    expect.set_options(timeout=10000); p,noise,call,pk=start(pw); board=p.locator('.backlog'); lane=lambda name: board.get_by_role('region',name=name,exact=True); card=lambda text: board.locator('.card',has_text=text)
    titles=lambda name: lane(name).locator('.card-text').all_inner_texts()
    # Empty, from the page of a project that has no conversation yet.
    p.locator('.welcome >> text=Backlog').click(); expect(board).to_contain_text('Il backlog è vuoto'); check('an empty board says what to do', board.get_by_role('button',name='Apri la cartella').count()==1)
    p.get_by_label('Nascondi Backlog').click(); expect(p.locator('.welcome h1')).to_be_visible(); check('it can be put away', board.count()==0)
    folder=call(f'projects/{pk}/open/','POST')['id']; p.goto(f'{URL}#task-{folder}'); p.reload(); p.locator('#message').wait_for(); p.keyboard.press('ControlOrMeta+7')
    board.get_by_role('button',name='Scrivi una specifica').click(); p.wait_for_timeout(300); check('in a conversation it leads to Spec Kit, in sight', p.locator('.right').is_visible() and 'Spec Kit' in p.locator('.right').inner_text())
    epics()
    path=EPIC
    line=lambda number: next(i for e in call(f'projects/{pk}/backlog/')['epics'] if e['path']==path for g in e['groups'] for i in g['items'] if i['number']==number)
    call(f'projects/{pk}/backlog/','POST',{'epic':path,'keys':[line(n)['title'] for n in ('T002','T003','T004')],'task':folder})
    model=call('providers/','POST',{'name':'Claude Code locale','kind':'anthropic_compatible','base_url':'http://localhost:1298','model':'m'})['id']
    file=SAMPLE/path/'tasks.md'; file.write_text(file.read_text().replace('[ ] T004','[x] T004'))
    for title,state,text in (('Esportare le vendite in CSV','backlog','Con le fatture del mese'),('Il pulsante Salva resta spento dopo un errore','todo','')): call(f'projects/{pk}/backlog/','POST',{'title':title,'state':state,'description':text})
    # Full, from the menu and from the keyboard.
    p.keyboard.press('ControlOrMeta+7'); expect(board).to_have_count(0); p.reload(); p.locator('.menubar').wait_for()
    p.click('.menubar >> text=Vista'); p.locator('.menubar .menu [role^=menuitem]',has_text='Backlog').click(); expect(card('Esportare')).to_be_visible()
    heads=[' '.join(h.split()) for h in board.locator('.lane h3').all_inner_texts()]; check('six columns, in the order of the work', heads==['Backlog 2','Da fare 2','In corso 0','Bloccate 1','Da rivedere 1','Fatte 1'], heads)
    check('an epic nobody started is one card', titles('Backlog')==['Esportare le vendite in CSV','Validare un biglietto senza rete'] and 'Epica' in card('senza rete').inner_text() and '0 di 2' in card('senza rete').inner_text() and 'Copia' not in board.inner_text(), titles('Backlog'))
    check('the others show their items', [titles(n)[-1][:12] for n in ('Da fare','Bloccate','Da rivedere','Fatte')]==['Refuse the r','Add POST /re','Remove the o','Write the mi'])
    check('an item says its epic, its number and what it waits for', all(w in card('Add POST').inner_text() for w in ('Rimborsi dei biglietti','T003','Aspetta T002')), card('Add POST').inner_text())
    check('what is not on the board stays in its epic', card('Warn when').count()==0)
    p.keyboard.press('ControlOrMeta+7'); expect(board).to_have_count(0); p.keyboard.press('ControlOrMeta+7'); expect(card('Esportare')).to_be_visible(); check('the shortcut opens and closes it', True)
    # It follows what happens elsewhere.
    call(f'projects/{pk}/backlog/','POST',{'title':'Scritta altrove','state':'doing'}); expect(lane('In corso')).to_contain_text('Scritta altrove'); check('it is read again by itself', True)
    # What only a turn of the agent makes: the answer of the server is changed on its way.
    def staged(route):
        said=route.fetch().json(); epic=next(e for e in said['epics'] if e['path']==path); epic['busy']=True
        for i in (i for g in epic['groups'] for i in g['items']):
            if i['number']=='T001': i['proven']=True
            if i['number']=='T002': i['state']='doing'
            if i['number']=='T005': i.update(state='blocked',waits=[])
        said['items'].append({**said['items'][0],'id':999,'epic':path,'number':'T009','title':'A line that is gone','state':'todo','attached':False}); route.fulfill(json=said)
    address=f'**/api/projects/{pk}/backlog/'; p.route(address,staged); p.reload(); expect(card('Write the migration')).to_contain_text('Provata')
    check('it says who is at work, what is lost and what is written twice', all(w in card(c).inner_text() for c,w in (('Refuse the refund','Agente al lavoro'),('A line that is gone','Non è più in tasks.md'),('Warn when','Testo doppio')))); p.screenshot(path=OUT/'backlog-turn.png')
    p.unroute(address); held=[]; p.route(address,held.append); p.reload(); expect(board.get_by_role('status')).to_have_text('Leggo il backlog…'); check('while it reads, it says so', True); [r.continue_() for r in held]; p.unroute(address); expect(card('Esportare')).to_be_visible()
    # Search and filter.
    search=board.get_by_label('Cerca nel backlog'); search.fill('t003'); expect(board.locator('.card')).to_have_count(1); check('it looks in the numbers', card('Add POST').count()==1)
    search.fill(' FATTURE DEL MESE '); expect(board.locator('.card')).to_have_count(1); check('and in the descriptions', card('Esportare').count()==1)
    search.fill('niente di simile'); expect(board).to_contain_text('Nessuna voce con «niente di simile»'); board.get_by_role('button',name='Togli la ricerca').click(); expect(search).to_have_value(''); expect(search).to_be_focused(); check('nothing found says so, and the search goes away', True)
    only=board.get_by_label('Epica'); only.select_option(label='Rimborsi dei biglietti'); expect(card('Esportare')).to_have_count(0); check('one epic at a time', board.locator('.card').count()==4, board.locator('.card').count()); only.select_option(label='Validare un biglietto senza rete'); expect(card('Esportare')).to_have_count(0); aside=SAMPLE.parent/'aside'; (SAMPLE/'specs/002-offline').rename(aside); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(card('Esportare')).to_have_count(1); check('an epic that goes away does not leave the board empty', only.input_value()=='' and board.locator('.card').count()>1); aside.rename(SAMPLE/'specs/002-offline'); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(card('senza rete')).to_have_count(1); only.select_option(label='Tutte le epiche')
    # The same epic in two copies.
    copy=call('tasks/','POST',{'project':pk,'provider':model,'prompt':''})['id']; call(f'tasks/{copy}/','PATCH',{'title':'Rimborsi in cassa'}); tree=Path(call(f'tasks/{copy}/')['worktree']) if 'worktree' in call(f'tasks/{copy}/') else None
    if tree:
        there=tree/path/'tasks.md'; there.write_text(there.read_text().replace('[ ] T002','[x] T002')); p.reload(); expect(card('Refuse the refund')).to_have_count(2)
        check('two copies of an item say where they are', 'Copia: Rimborsi in cassa' in lane('Da rivedere').inner_text() and 'Copia: cartella del progetto' in lane('Da fare').inner_text())
    # Somebody edits the file elsewhere: the board is right when the user comes back to it.
    p.reload(); expect(card('senza rete').first).to_contain_text('0 di 2'); p.wait_for_timeout(800); late=SAMPLE/'specs/002-offline/tasks.md'; late.write_text(late.read_text().replace('[ ] T001','[x] T001')); p.wait_for_timeout(800); before=card('1 di 2').count()
    p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(card('1 di 2')).to_have_count(1); check('coming back to the window makes it read again', before==0); git('checkout','specs/002-offline/tasks.md')
    # A turn may change the files with no word to the board: it is read again when the turn starts or ends. Nobody answers at this address.
    nobody=call('providers/','POST',{'name':'Nobody','kind':'openai','base_url':'http://localhost:1297/v1','model':'m'})['id']; other=call('tasks/','POST',{'project':pk,'provider':nobody,'prompt':''})['id']; p.reload(); expect(card('senza rete').first).to_contain_text('0 di 2'); p.wait_for_timeout(500)
    late.write_text(late.read_text().replace('[ ] T001','[x] T001')); p.wait_for_timeout(500); before=card('1 di 2').count(); call(f'tasks/{other}/messages/','POST',{'text':'ciao'}); expect(card('1 di 2')).to_have_count(1); check('a turn makes it read again', before==0); git('checkout','specs/002-offline/tasks.md')
    # An epic that cannot be read does not hide the others.
    kept=file.read_text(); (SAMPLE/'specs/002-offline/tasks.md').write_text('x'*2_000_000); p.reload(); expect(lane('Bloccate')).to_contain_text('Validare un biglietto senza rete'); check('an epic that cannot be read says why', len(card('senza rete').locator('.warn').inner_text())>10, card('senza rete').inner_text()); git('checkout','specs/002-offline/tasks.md')
    # The folder that is gone.
    away=SAMPLE.with_name('away'); SAMPLE.rename(away)
    try: p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(board.get_by_role('alert')).to_contain_text('La cartella non esiste'); check('a failure is said, and what was read stays', card('Esportare').count()==1)
    finally: away.rename(SAMPLE)
    board.get_by_role('button',name='Riprova').click(); expect(board.get_by_role('alert')).to_have_count(0); check('and it can be tried again', True)
    # Every width, both themes. Where one window at a time fits, the conversation wins: the board is opened again from the strip.
    def resize(width):
        p.set_viewport_size({'width':width,'height':800}); p.wait_for_timeout(250)
        if not board.count(): p.get_by_label('Altre finestre').click(); p.locator('.menu [role^=menuitem]',has_text='Backlog').click()
        expect(card('Esportare')).to_have_count(1); p.wait_for_timeout(150)
    for theme in ('light','dark'):
        p.evaluate(f"document.documentElement.dataset.theme='{theme}'")
        for width in (320,375,768,1024,1280,1440):
            resize(width); sound(p,f'{width} {theme}')
            p.screenshot(path=OUT/f'backlog-{width}-{theme}.png')
    resize(375); check('narrow, one column at a time', board.locator('.lane:visible').count()==1); board.get_by_label('Colonna').select_option('blocked'); expect(lane('Bloccate').locator('.card')).to_be_visible(); expect(card('Esportare')).to_be_hidden(); check('and its name is chosen above', True)
    # The other languages, where the words are longer, and the first page.
    p.evaluate("localStorage.setItem('banco-theme','dark')")
    for language in ('en','fr','es','de'):
        p.context.add_cookies([{'name':'banco_language','value':language,'url':URL}])
        for width in (320,1280):
            p.set_viewport_size({'width':width,'height':800}); p.reload(); p.locator('.ide .bar').wait_for(); expect(board).to_have_count(1)
            expect(card('Esportare')).to_have_count(1); sound(p,f'{width} {language}'); p.screenshot(path=OUT/f'backlog-{width}-{language}.png')
    p.context.add_cookies([{'name':'banco_language','value':'it','url':URL}]); p.evaluate("localStorage.removeItem('banco-task')"); p.set_viewport_size({'width':375,'height':800}); p.goto('about:blank'); p.goto(URL); p.locator('.welcome >> text=Backlog').click(); expect(card('Esportare')).to_have_count(1)
    sound(p,'the first page, narrow'); p.screenshot(path=OUT/'backlog-first-375.png'); p.set_viewport_size({'width':1280,'height':800}); p.wait_for_timeout(300); p.screenshot(path=OUT/'backlog-first-1280.png')
    noise=[n for n in noise if '409' not in n]; check('no errors in the console', not noise, noise or '')
done()
