"""The card of an item of a specification: its line in tasks.md, its column, its evidence, the agent, and the card whose line is gone."""
from playwright.sync_api import sync_playwright, expect
from board import EPIC, OUT, SAMPLE, check, done, epics, git, sound, start
FILE=SAMPLE/EPIC/'tasks.md'
with sync_playwright() as pw:
    expect.set_options(timeout=10000); p,noise,call,pk=start(pw); board=p.locator('.backlog'); sheet=p.locator('dialog.sheet'); lane=lambda name: board.get_by_role('region',name=name,exact=True); card=lambda text: board.locator('.card',has_text=text)
    button=lambda name, where=sheet: where.get_by_role('button',name=name,exact=True); column=lambda: sheet.get_by_label('Colonna'); state=lambda number: next(i for e in call(f'projects/{pk}/backlog/')['epics'] if e['path']==EPIC for g in e['groups'] for i in g['items'] if i['number']==number)
    menu=lambda name: (button('Altre azioni').click(), p.get_by_role('menuitem',name=name).click()); shut=lambda: (p.keyboard.press('Escape'), expect(sheet).to_have_count(0)); show=lambda: (p.goto(p.url.split('#')[0]), p.evaluate("localStorage.removeItem('banco-task')"), p.reload(), p.locator('.welcome >> text=Backlog').click())
    epics(); FILE.write_text(FILE.read_text().replace('validations/services.py\n','validations/services.py\n  - `refund()` refuses a ticket with `used = True`\n').replace('## Phase 1: Setup','## Phase 3: User Story 1 - Rimborsare un biglietto (Priority: P1)').replace('T002 ','T002 [US1] ')); git('add','-A'); git('commit','-qm','docs: details')
    call(f'projects/{pk}/backlog/','POST',{'epic':EPIC,'keys':[state(n)['title'] for n in ('T002','T003','T004','T005')],'task':None})
    # What it is, before anybody opened the folder: there is no conversation yet, and no model.
    p.route(f'**/api/projects/{pk}/open/',lambda r: r.fulfill(status=409,json={'detail':'Aggiungi prima un modello.'})); show(); card('Refuse the refund').click(); expect(sheet.locator('h2')).to_contain_text('Refuse the refund'); head=sheet.locator('header').inner_text(); aside=sheet.locator('aside').inner_text()
    check('it says its epic and its number', 'Rimborsi dei biglietti' in head and 'T002' in head, head); check('its story and its priority', 'Rimborsare un biglietto' in aside and 'Alta' in aside, aside); check('the details are under it', sheet.locator('.rich code',has_text='refund()').count()==1); check('without evidence it says when there will be', 'Ancora nessuna' in sheet.inner_text())
    column().select_option('doing'); expect(lane('In corso')).to_contain_text('Refuse the refund'); check('it changes column without a model', True); button('Modifica').click(); sheet.get_by_label('Testo della voce').fill('Refuse the refund of a ticket already used'); button('Salva').click(); expect(p.locator('dialog .notice.bad')).to_contain_text('Aggiungi prima un modello'); check('what writes in the file asks for a model, and keeps the text', sheet.get_by_label('Testo della voce').input_value().endswith('already used'))
    call('providers/','POST',{'name':'Nobody','kind':'openai','base_url':'http://localhost:1297/v1','model':'m','is_default':True}); p.unroute(f'**/api/projects/{pk}/open/'); button('Salva').click(); expect(sheet.locator('h2')).to_have_text('Refuse the refund of a ticket already used'); text=FILE.read_text(); check('with one, the line is the new one and keeps its number', '- [ ] T002 [US1] Refuse the refund of a ticket already used\n' in text and '`refund()`' in text)
    folder=call(f'projects/{pk}/open/','POST')['id']
    # The columns: the box in the file goes with them.
    column().select_option('done'); expect(lane('Fatte')).to_contain_text('already used'); check('done ticks the box', '[X] T002' in FILE.read_text()); column().select_option('todo'); expect(lane('Da fare')).to_contain_text('already used'); check('back to do unticks it', '[ ] T002' in FILE.read_text())
    off=lambda: column().locator('option:disabled').evaluate_all('(all) => all.map((o) => o.value)'); check('it goes only where a person can put it', off()==['backlog','blocked','review'], off()); shut()
    card('Add POST').click(); check('what waits says for what, and can only be done', 'T002' in sheet.get_by_role('status').inner_text() and off()==['backlog','todo','doing','review'] and button('Fai fare all’agente').count()==0, (sheet.get_by_role('status').inner_text(), off())); shut()
    # Somebody changes the line while one writes.
    card('Remove the old').click(); button('Modifica').click(); sheet.get_by_label('Testo della voce').fill('Remove the old module and its tests'); FILE.write_text(FILE.read_text().replace('Remove the old module','Remove the legacy module')); button('Salva').click()
    expect(sheet.get_by_role('alert').first).to_contain_text('è cambiata mentre scrivevi'); check('it shows the new line and keeps the text', 'Remove the legacy module' in sheet.locator('blockquote').inner_text() and sheet.get_by_label('Testo della voce').input_value()=='Remove the old module and its tests'); check('in one message, not two', sheet.locator('.notice.bad').count()==1, sheet.locator('.notice.bad').all_inner_texts()); square=sheet.locator('header .label i').bounding_box(); check('the colour of the epic is beside its name', bool(square) and square['width']>=8, square); sound(p,'outdated','dialog.sheet'); p.screenshot(path=OUT/'line-outdated.png')
    button('Salva').click(); expect(sheet.locator('h2')).to_have_text('Remove the old module and its tests'); check('and saves over it when asked again', 'T004 Remove the old module and its tests' in FILE.read_text()); shut()
    # The card whose line changed elsewhere is not lost.
    call(f'projects/{pk}/backlog/'); expect(card('Non è più in tasks.md')).to_have_count(1); card('Non è più in tasks.md').click(); expect(sheet.get_by_role('status')).to_contain_text('T004'); sheet.get_by_label('Nuovo commento').fill('Tolto anche il test?'); button('Commenta').click(); expect(sheet.locator('.talked li')).to_have_count(1); sound(p,'detached','dialog.sheet'); p.screenshot(path=OUT/'line-detached.png')
    pick=sheet.get_by_label('Voce di «Rimborsi dei biglietti»'); check('only the free items are offered', pick.locator('option').all_inner_texts()[0].startswith('T001') and len(pick.locator('option').all())==2, pick.locator('option').all_inner_texts()); pick.select_option(index=1); button('Riagganciala a T004').click(); p.get_by_role('dialog',name='Riagganciare').get_by_role('button',name='Riaggancia').click(); expect(card('Non è più in tasks.md')).to_have_count(0); card('and its tests').click(); expect(sheet.locator('.talked li')).to_have_count(1); check('tied again, it has its comments', 'Tolto anche' in sheet.locator('.talked').inner_text())
    # Its place in the file, and out of it.
    menu('Sposta su in tasks.md'); p.wait_for_timeout(1200); text=FILE.read_text(); check('it goes up in the file', text.index('Remove the old')<text.index('Add POST'), text)
    check('and stays open on the same item', 'Remove the old' in sheet.locator('h2').inner_text()); menu('Togli dalla bacheca…'); p.get_by_role('dialog',name='Togliere').get_by_role('button',name='Togli').click(); expect(card('Remove the old')).to_have_count(0); check('off the board it is still in the epic', 'Remove the old' in FILE.read_text() and sheet.count()==0)
    # The agent. Nobody answers at this address: the turn starts and fails.
    card('Warn when').click(); button('Fai fare all’agente').click(); expect(lane('In corso')).to_contain_text('Warn when'); p.wait_for_timeout(500); said=str(call(f'tasks/{folder}/')); check('the agent receives this item', 'T005' in said and 'Warn when a refund' in said); shut()
    def staged(route):
        said=route.fetch().json(); epic=next(e for e in said['epics'] if e['path']==EPIC); epic['busy']=True; next(i for g in epic['groups'] for i in g['items'] if i['number']=='T005')['state']='doing'; route.fulfill(json=said)
    address=f'**/api/projects/{pk}/backlog/'; p.route(address,staged); show(); card('Warn when').click(); expect(sheet.get_by_role('status')).to_contain_text('L’agente ci lavora adesso'); check('while it works the item is only to read, the comments are not', column().is_disabled() and button('Modifica').count()==0 and button('Commenta').count()==1 and 'la prossima volta che prende questa voce' in sheet.inner_text()); sound(p,'working','dialog.sheet'); p.screenshot(path=OUT/'line-working.png'); shut()
    card('already used').click(); check('the others of the epic wait too', column().is_disabled() and button('Fai fare all’agente').count()==0); shut(); p.unroute(address)
    # To review: the evidence, the changes, the end.
    call(f'tasks/{folder}/evidence/','POST',{'kind':'http','title':'Il rimborso è rifiutato','text':'409'}); mine=call(f'tasks/{folder}/evidence/')[0]['id']; call(f'tasks/{folder}/evidence/','POST',{'kind':'http','title':'Di un’altra voce','text':'200'})
    FILE.write_text(FILE.read_text().replace('[ ] T002','[x] T002'))
    def proved(route):
        said=route.fetch().json(); [i.update(evidence=[mine],proven=True) for e in said['epics'] for g in e['groups'] for i in g['items'] if i['number']=='T002' and e['path']==EPIC]; route.fulfill(json=said)
    p.route(address,proved); show(); card('already used').click(); expect(sheet.locator('.evidence li')).to_have_count(1); check('it has its evidence and not the others’', 'Il rimborso è rifiutato' in sheet.locator('.evidence').inner_text()); check('it says what to do now', 'Rileggi' in sheet.get_by_role('status').inner_text() and button('Segna come fatta').count()==1); p.screenshot(path=OUT/'line-review.png')
    for theme in ('light','dark'):
        p.evaluate(f"localStorage.setItem('banco-theme','{theme}')")
        for width in (320,375,768,1024,1280,1440):
            p.set_viewport_size({'width':width,'height':800}); show()
            if width<=600: board.get_by_label('Colonna').select_option('review')
            card('already used').click(); expect(sheet.locator('.evidence li')).to_have_count(1); sound(p,f'{width} {theme}, review','dialog.sheet'); p.screenshot(path=OUT/f'line-{width}-{theme}.png')
            button('Modifica').click(); sound(p,f'{width} {theme}, write','dialog.sheet'); button('Annulla').click()
    for language in ('en','fr','es','de'):
        p.context.add_cookies([{'name':'banco_language','value':language,'url':p.url.split('#')[0]}])
        for width in (320,1280):
            p.set_viewport_size({'width':width,'height':800}); show()
            if width<=600: board.locator('.pick').select_option('review')
            card('already used').click(); expect(sheet.locator('.evidence li')).to_have_count(1); sound(p,f'{width} {language}','dialog.sheet'); p.screenshot(path=OUT/f'line-{width}-{language}.png')
    p.context.add_cookies([{'name':'banco_language','value':'it','url':p.url.split('#')[0]}]); p.set_viewport_size({'width':1440,'height':900}); p.unroute(address)
    # From the card to the place of the work, also from the first page.
    show(); card('already used').click(); button('Apri tasks.md').click(); expect(p.locator('.editors')).to_contain_text('T002'); check('it opens its file', p.url.endswith(f'#task-{folder}') and board.count()==0); p.keyboard.press('ControlOrMeta+7'); card('already used').click(); button('Guarda le modifiche').click(); expect(sheet).to_have_count(0); check('it shows the changes', p.locator('.left, .ide').first.is_visible() and 'tasks.md' in p.locator('.ide').inner_text() and p.evaluate("localStorage.getItem('banco-left')")=='"commit"')
    p.keyboard.press('ControlOrMeta+7'); card('already used').click(); button('Segna come fatta').click(); expect(lane('Fatte')).to_contain_text('already used'); check('it is closed with one click', button('Segna come fatta').count()==0); sheet.locator('aside button').first.click(); expect(p.locator('#message')).to_be_visible(); check('and it leads to the conversation', board.count()==0)
    # The last one of an epic closes it, with the card still open.
    p.keyboard.press('ControlOrMeta+7')
    for text in ('Warn when','Add POST'): card(text).click(); column().select_option('done'); expect(column()).to_have_value('done'); shut()
    call(f'tasks/{folder}/backlog/','POST',{'action':'tick','path':EPIC,'line':state('T004')['line'],'expected':state('T004')['raw'],'state':'done'}) ; expect(card('Epica').filter(has_text='5 di 5')).to_have_count(1); check('all done, the epic is one card again', True)
    # The comments are asked again before the board knows that the item is gone.
    noise=[n for n in noise if '409' not in n and not ('404' in n and n.endswith('/comments/'))]; check('no errors in the console', not noise, noise or '')
done()
