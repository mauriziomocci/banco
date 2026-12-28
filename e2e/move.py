"""Moving the cards of the board: with the mouse, from the menu, from the keyboard, and what is refused."""
from playwright.sync_api import sync_playwright, expect
from board import EPIC, OUT, SAMPLE, check, done, epics, sound, start
FILE=SAMPLE/EPIC/'tasks.md'
with sync_playwright() as pw:
    expect.set_options(timeout=10000); p,noise,call,pk=start(pw); board=p.locator('.backlog'); lane=lambda name: board.get_by_role('region',name=name,exact=True); card=lambda text: board.locator('.card',has_text=text)
    titles=lambda name: [t[:8] for t in lane(name).locator('.card-text').all_inner_texts()]; state=lambda number: next(i for e in call(f'projects/{pk}/backlog/')['epics'] if e['path']==EPIC for g in e['groups'] for i in g['items'] if i['number']==number)
    epics(); call('providers/','POST',{'name':'Nobody','kind':'openai','base_url':'http://localhost:1297/v1','model':'m','is_default':True}); call(f'projects/{pk}/backlog/','POST',{'epic':EPIC,'keys':[state(n)['title'] for n in ('T002','T003','T004','T005')],'task':None})
    for title in ('Terza','Seconda','Prima'): call(f'projects/{pk}/backlog/','POST',{'title':title,'state':'todo'})
    show=lambda: (p.reload(), p.locator('.welcome >> text=Backlog').click(), expect(card('Prima')).to_be_visible()); show(); start_order=['Prima','Seconda','Terza','Refuse t','Remove t','Warn whe']; check('the order is the one of the board', titles('Da fare')==start_order, titles('Da fare'))
    def lift(text, to, above=None):
        """Take a card and hold it over a column, above another card or at the end."""
        a=card(text).bounding_box(); b=card(above).bounding_box() if above else lane(to).bounding_box(); p.mouse.move(a['x']+40,a['y']+15); p.mouse.down(); p.mouse.move(a['x']+60,a['y']+30,steps=3); p.mouse.move(b['x']+60,b['y']+4 if above else b['y']+b['height']-20,steps=6)
    settled=lambda: (p.wait_for_timeout(60), expect(board.locator('.lanes')).to_have_attribute('aria-busy','false'))
    def drag(text, to, above=None): lift(text,to,above); p.mouse.up(); settled()
    press=lambda key: (p.keyboard.press(key), settled())
    calls=[]; p.on('request',lambda r: r.method in ('POST','PATCH') and '/backlog/' in r.url and calls.append((r.method,r.url.split('/api/')[1],r.post_data_json)))
    # An item by hand: another column, another place, and a click is still a click.
    lift('Seconda','In corso'); check('while it is held one sees where it can go', board.locator('.lane.takes').count()==5 and board.locator('.held').count()==1, board.locator('.lane.takes').count()); edge=board.locator('.lane.takes').first.evaluate('(e) => getComputedStyle(e).outline'); check('with an edge that is seen', 'dashed' in edge, edge); p.screenshot(path=OUT/'move-held.png'); p.mouse.up(); settled(); expect(lane('In corso')).to_contain_text('Seconda'); check('it goes in the other column, with one call', len(calls)==1 and calls[0][2]['state']=='doing' and p.locator('dialog').count()==0, calls)
    drag('Terza','Da fare','Prima'); expect(board.locator('.lane').nth(1).locator('.card').first).to_contain_text('Terza'); show(); check('it goes above another one, and stays there', titles('Da fare')[:2]==['Terza','Prima'], titles('Da fare'))
    drag('Warn when','Da fare','Prima'); show(); check('an item of a specification too', titles('Da fare')[:3]==['Terza','Warn whe','Prima'], titles('Da fare'))
    calls.clear(); lift('Prima','In corso'); p.keyboard.press('Escape'); check('Esc puts it back', board.locator('.held').count()==0); p.mouse.up(); p.wait_for_timeout(300); check('and nothing is asked, nothing is opened', not calls and p.locator('dialog').count()==0 and 'Prima' in titles('Da fare'), calls)
    a=card('Prima').bounding_box(); lift('Prima','In corso'); p.mouse.move(a['x']+40,a['y']+15); p.mouse.up(); p.wait_for_timeout(300); check('put back where it was, it does not open', p.locator('dialog').count()==0 and not calls, calls)
    # An item of a specification.
    drag('Refuse the','In corso'); expect(lane('In corso')).to_contain_text('Refuse the'); drag('Refuse the','Fatte'); expect(lane('Fatte')).to_contain_text('Refuse the'); check('in the finished ones its box is ticked', '[X] T002' in FILE.read_text()); expect(lane('Da fare')).to_contain_text('Add POST'); check('and who waited for it is free', titles('Bloccate')==[]); drag('Refuse the','Da fare','Prima'); expect(lane('Bloccate')).to_contain_text('Add POST'); check('back to do, it is not', '[ ] T002' in FILE.read_text())
    p.wait_for_timeout(300); check('it stays where it was put', titles('Da fare')[titles('Da fare').index('Prima')-1]=='Refuse t', titles('Da fare'))
    calls.clear(); drag('Add POST','In corso'); expect(p.locator('.notice.bad')).to_contain_text('T003 aspetta T002'); p.wait_for_timeout(300); check('what waits goes back to its place, and says why', titles('Bloccate')==['Add POST'] and not calls, calls); lift('Add POST','Fatte'); check('it can only be done', board.locator('.lane.takes h3').all_inner_texts()[0].startswith('Fatte') and board.locator('.lane.takes').count()==1); p.keyboard.press('Escape'); p.mouse.up()
    drag('Remove the','Da rivedere'); expect(p.locator('.notice.bad')).to_contain_text('da sola'); check('a column that nobody chooses says so', 'Remove t' in titles('Da fare'))
    # The server refuses: the card goes back.
    p.route(f'**/api/projects/{pk}/backlog/*/',lambda r: r.fulfill(status=409,json={'detail':'Non adesso.'}) if r.request.method=='PATCH' else r.continue_()); drag('Prima','In corso'); expect(p.locator('.notice.bad')).to_contain_text('Non adesso'); expect(lane('Da fare')).to_contain_text('Prima'); check('refused, it goes back', 'Prima' not in titles('In corso')); p.unroute(f'**/api/projects/{pk}/backlog/*/')
    # From the menu and from the keyboard.
    card('Prima').click(button='right'); menu=p.get_by_role('menu'); names=menu.get_by_role('menuitem').all_inner_texts(); check('the menu has the columns where it can go', 'Sposta in «In corso»' in names[2] or any('In corso' in n for n in names) and not any('«Da fare»' in n for n in names), names); menu.get_by_role('menuitem',name='In corso').click(); settled(); expect(lane('In corso')).to_contain_text('Prima')
    check('and the keys that do the same', any('↑' in n for n in names), names[-2:]); where=lambda: p.evaluate("document.activeElement.textContent"); card('Prima').focus(); press('Alt+ArrowRight'); expect(lane('Bloccate')).to_contain_text('Prima'); expect(card('Prima')).to_be_focused(); check('Alt and an arrow move it, and it keeps the keyboard', 'Prima' in where()); expect(board.locator('.said')).to_contain_text('Bloccate'); check('a screen reader hears where it is', '1 di 2' in board.locator('.said').inner_text(), board.locator('.said').inner_text())
    press('Alt+ArrowLeft'); expect(lane('In corso')).to_contain_text('Prima'); expect(card('Prima')).to_be_focused(); order=titles('In corso'); press('Alt+ArrowDown'); p.wait_for_timeout(500); check('down and up in its column', titles('In corso')==order[::-1] and len(order)==2, (order,titles('In corso'))); press('Alt+ArrowUp'); p.wait_for_timeout(500); check('and back', titles('In corso')==order, titles('In corso')); p.keyboard.press('Shift+F10'); expect(menu).to_be_visible(); p.keyboard.press('Escape'); expect(card('Prima')).to_be_focused(); check('the menu opens from the keyboard too', True)
    card('Remove the').focus(); press('Alt+ArrowLeft'); p.wait_for_timeout(300); check('an arrow skips the columns where it cannot go', 'Remove t' in titles('Da fare')); press('Alt+ArrowRight'); expect(lane('In corso')).to_contain_text('Remove the'); press('Alt+ArrowRight'); expect(lane('Fatte')).to_contain_text('Remove the'); check('to the next one where it can', True)
    # To be reviewed, and not on the board: another copy had closed it. One gesture brings it and closes it.
    def staged(route):
        said=route.fetch().json(); [i.update(state='review') for e in said['epics'] for g in e['groups'] for i in g['items'] if i['number']=='T001' and e['path']==EPIC and not i['card']]; route.fulfill(json=said)
    p.route(f'**/api/projects/{pk}/backlog/',lambda r: staged(r) if r.request.method=='GET' else r.continue_()); show(); expect(lane('Da rivedere')).to_contain_text('Write the mig'); drag('Write the mig','Fatte'); expect(lane('Fatte')).to_contain_text('Write the mig'); one=state('T001'); check('it has its card, and is done', one['card'] is not None and one['state']=='done', one); p.unroute(f'**/api/projects/{pk}/backlog/')
    # While the agent works, its epic stays still.
    def busy(route):
        said=route.fetch().json(); [e.update(busy=True) for e in said['epics']]; route.fulfill(json=said)
    p.route(f'**/api/projects/{pk}/backlog/',busy); show(); drag('Refuse the','In corso'); expect(p.locator('.notice.bad')).to_contain_text('L’agente sta lavorando'); check('while the agent works, its items stay still', 'Refuse t' in titles('Da fare')); p.unroute(f'**/api/projects/{pk}/backlog/')
    for theme in ('light','dark'):
        p.evaluate(f"localStorage.setItem('banco-theme','{theme}')")
        for width in (768,1280): p.set_viewport_size({'width':width,'height':800}); show(); lift('Prima' if 'Prima' in titles('In corso') else 'Terza','Da fare'); sound(p,f'{width} {theme}, held'); p.screenshot(path=OUT/f'move-{width}-{theme}.png'); p.keyboard.press('Escape'); p.mouse.up()
        p.set_viewport_size({'width':375,'height':800}); p.reload(); p.locator('.welcome >> text=Backlog').click(); card('Terza').click(button='right'); sound(p,f'375 {theme}, menu'); p.screenshot(path=OUT/f'move-375-{theme}.png'); p.keyboard.press('Escape')
    noise=[n for n in noise if '409' not in n]; check('no errors in the console', not noise, noise or '')
done()
