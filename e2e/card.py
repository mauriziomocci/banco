"""The cards of the board: a new one, its text, its column, its comments, and what is written there and not yet saved."""
from playwright.sync_api import sync_playwright, expect
from board import OUT, check, done, sound, start
with sync_playwright() as pw:
    expect.set_options(timeout=10000); p,noise,call,pk=start(pw); board=p.locator('.backlog'); sheet=p.locator('dialog.sheet'); lane=lambda name: board.get_by_role('region',name=name,exact=True); card=lambda text: board.locator('.card',has_text=text)
    titles=lambda name: lane(name).locator('.card-text').all_inner_texts(); button=lambda name, where=sheet: where.get_by_role('button',name=name,exact=True); cards=lambda: call(f'projects/{pk}/backlog/')['items']
    # A new item, from the empty board and from the full one.
    p.locator('.welcome >> text=Backlog').click(); button('Nuova voce',board).click(); expect(p.get_by_label('Titolo',exact=True)).to_be_focused(); p.keyboard.type('Il pulsante Salva resta spento'); p.keyboard.press('Enter')
    expect(card('Il pulsante Salva')).to_be_visible(); check('a new item is written with one line and Enter', titles('Da fare')==['Il pulsante Salva resta spento'] and p.locator('dialog').count()==0, titles('Da fare'))
    board.get_by_label('Cerca nel backlog').fill('spento'); button('Nuova voce',board).click(); p.get_by_label('Titolo',exact=True).fill('Esportare le vendite'); p.get_by_label('Descrizione',exact=True).fill('In CSV'); button('Crea',p.locator('dialog')).click()
    expect(card('Esportare')).to_be_visible(); check('the last one is the first, and no search hides it', titles('Da fare')==['Esportare le vendite','Il pulsante Salva resta spento'] and board.get_by_label('Cerca nel backlog').input_value()=='', titles('Da fare'))
    button('Nuova voce',board).click(); p.get_by_label('Titolo',exact=True).fill('A metà'); p.keyboard.press('Escape'); button('Nuova voce',board).click(); check('what was not saved is still there', p.get_by_label('Titolo',exact=True).input_value()=='A metà'); p.get_by_label('Titolo',exact=True).fill(''); button('Crea',p.locator('dialog')).click(); check('without a title nothing is made', p.locator('dialog').count()==1 and len(cards())==2); p.keyboard.press('Escape')
    # The card, from the keyboard.
    card('Il pulsante Salva').focus(); p.keyboard.press('Enter'); expect(sheet).to_be_visible(); check('Enter opens a card, on its title', sheet.locator('h2').inner_text()=='Il pulsante Salva resta spento' and p.evaluate("document.activeElement.tagName")=='H2')
    check('it says its column, its priority and who wrote it', sheet.get_by_label('Colonna').input_value()=='todo' and sheet.get_by_label('Priorità').input_value()=='' and 'dev' in sheet.locator('aside').inner_text(), sheet.locator('aside').inner_text())
    p.keyboard.press('Escape'); expect(sheet).to_have_count(0); check('Esc goes back to the card', 'Il pulsante' in p.evaluate("document.activeElement.textContent"))
    # The keyboard is never left on a button that is gone.
    where=lambda: p.evaluate("document.activeElement.tagName"); p.keyboard.press('Enter'); button('Modifica').focus(); p.keyboard.press('Enter'); expect(sheet.get_by_label('Titolo',exact=True)).to_be_focused(); button('Annulla').focus(); p.keyboard.press('Enter'); expect(sheet.locator('h2')).to_be_focused(); column=sheet.get_by_label('Colonna'); column.focus(); column.select_option('review'); expect(button('Segna come fatta')).to_be_visible(); check('a column chosen from the keyboard keeps it', where()=='SELECT', where()); button('Segna come fatta').focus(); p.keyboard.press('Enter'); expect(button('Segna come fatta')).to_have_count(0); check('and a button that goes away gives it to the title', where()=='H2', where()); column.select_option('todo'); expect(lane('Da fare')).to_contain_text('Il pulsante Salva'); p.keyboard.press('Escape')
    # Its text.
    card('Il pulsante Salva').click(); button('Modifica').click(); sheet.get_by_label('Titolo',exact=True).fill('Il pulsante Salva resta spento dopo un errore'); text=sheet.get_by_label('Descrizione',exact=True); text.fill('Che cosa'); text.press('ControlOrMeta+a'); button('Grassetto').click(); check('the bar writes the marks around what is selected', text.input_value()=='**Che cosa**', text.input_value())
    text.evaluate('(e) => e.setSelectionRange(e.value.length, e.value.length)'); p.keyboard.press('Enter'); p.keyboard.type('una voce'); button('Elenco').click(); check('and in front of the line', text.input_value()=='**Che cosa**\n- una voce', text.input_value())
    button('Anteprima').click(); check('the preview shows it as it will be', sheet.locator('.rich strong').inner_text()=='Che cosa' and sheet.locator('.rich li').inner_text()=='una voce'); button('Anteprima').click()
    p.keyboard.press('Escape'); expect(sheet).to_have_count(0); card('Il pulsante Salva').click(); check('an unsaved text survives Esc', sheet.get_by_label('Descrizione',exact=True).input_value()=='**Che cosa**\n- una voce')
    button('Salva').click(); expect(sheet.locator('h2')).to_have_text('Il pulsante Salva resta spento dopo un errore'); check('saved, it is read with its marks', sheet.locator('.rich strong').inner_text()=='Che cosa' and card('dopo un errore').count()==1)
    button('Modifica').click(); sheet.get_by_label('Titolo',exact=True).fill('Altro'); button('Annulla').click(); button('Modifica').click(); check('Cancel forgets it', sheet.get_by_label('Titolo',exact=True).input_value()=='Il pulsante Salva resta spento dopo un errore'); button('Annulla').click()
    # Its column and its priority.
    sheet.get_by_label('Priorità').select_option(label='Alta'); sheet.get_by_label('Colonna').select_option('review'); expect(lane('Da rivedere')).to_contain_text('Il pulsante Salva'); one=next(i for i in cards() if 'pulsante' in i['title']); check('the column and the priority are saved at once', (one['state'],one['priority'])==('review','P1'), (one['state'],one['priority']))
    button('Segna come fatta').click(); expect(lane('Fatte')).to_contain_text('Il pulsante Salva'); check('what is to be reviewed is closed with one click, once', button('Segna come fatta').count()==0)
    # Its comments.
    say=sheet.get_by_label('Nuovo commento'); say.fill('Succede anche <img src=x onerror=alert(1)> qui'); button('Commenta').click(); said=sheet.locator('.talked li'); expect(said).to_have_count(1); check('a comment has its author and stays text', 'dev' in said.inner_text() and '<img src=x' in said.inner_text() and say.input_value()=='', said.inner_text())
    say.fill('A metà'); p.keyboard.press('Escape'); card('Il pulsante Salva').click(); check('an unsent comment survives Esc', say.input_value()=='A metà'); say.fill('Secondo'); say.press('ControlOrMeta+Enter'); expect(said).to_have_count(2); check('the last one is at the end', 'Secondo' in said.last.inner_text())
    button('Elimina',said.first).click(); p.get_by_role('dialog',name='Eliminare questo commento?').get_by_role('button',name='Elimina').click(); expect(said).to_have_count(1); check('one deletes a comment after a question', 'Secondo' in said.inner_text())
    address=f'**/api/projects/{pk}/backlog/*/comments/'; p.route(address,lambda r: r.fulfill(json=[{**r.fetch().json()[0],'author':'anna','mine':False}])); p.keyboard.press('Escape'); card('Il pulsante Salva').click(); expect(said).to_contain_text('anna'); check('and not the ones of the others', button('Elimina',said).count()==0); p.unroute(address)
    # Somebody else changes or deletes it while it is open.
    p.keyboard.press('Escape'); card('Il pulsante Salva').click(); call(f'projects/{pk}/backlog/{one["id"]}/','PATCH',{'title':'Cambiata altrove'}); expect(sheet.locator('h2')).to_have_text('Cambiata altrove'); check('it follows what happens elsewhere', True)
    call(f'projects/{pk}/backlog/{one["id"]}/','DELETE'); expect(sheet.get_by_role('status')).to_contain_text('non è più in bacheca'); check('deleted elsewhere, it says so', button('Modifica').count()==0); p.keyboard.press('Escape')
    # Deleting it here.
    card('Esportare').click(); button('Altre azioni').click(); p.get_by_role('menuitem',name='Elimina…').click(); ask=p.get_by_role('dialog',name='Eliminare questa voce?'); p.keyboard.press('Escape'); expect(ask).to_have_count(0); check('Esc on the question leaves the card open', sheet.count()==1)
    button('Altre azioni').click(); p.keyboard.press('Escape'); check('Esc on the menu too', sheet.count()==1 and p.locator('[role=menu]').count()==0); button('Altre azioni').click(); p.get_by_role('menuitem',name='Elimina…').click(); button('Elimina',ask).click(); expect(card('Esportare')).to_have_count(0); check('deleted, it is gone and the card closes', p.locator('dialog').count()==0 and cards()==[])
    # Every width, both themes, every language: reading and writing.
    long='Impedire che '+'una-parola-molto-lunga_'*5+' esca dalla scheda'; made=call(f'projects/{pk}/backlog/','POST',{'title':long,'state':'review','description':'### Titolo\nUna riga con `codice/molto/lungo/'+'x'*90+'`\n- uno\n- due'})['items'][0]; call(f'projects/{pk}/backlog/{made["id"]}/comments/','POST',{'body':'Un commento con '+'y'*120})
    for theme in ('light','dark'):
        p.evaluate(f"localStorage.setItem('banco-theme','{theme}')")
        for width in (320,375,768,1024,1280,1440):
            p.set_viewport_size({'width':width,'height':800}); p.reload(); p.locator('.welcome >> text=Backlog').click()
            if width<=600: board.get_by_label('Colonna').select_option('review')
            card('Impedire').click(); expect(sheet.locator('.talked li')).to_have_count(1); sound(p,f'{width} {theme}, read','dialog.sheet'); p.screenshot(path=OUT/f'card-{width}-{theme}.png')
            button('Modifica').click(); sound(p,f'{width} {theme}, write','dialog.sheet'); p.screenshot(path=OUT/f'card-write-{width}-{theme}.png'); button('Annulla').click(); p.keyboard.press('Escape'); button('Nuova voce',board).click(); sound(p,f'{width} {theme}, new','dialog'); p.keyboard.press('Escape')
    names={'en':('Backlog','More actions'),'fr':('Backlog','Plus d’actions'),'es':('Backlog','Más acciones'),'de':('Backlog','Weitere Aktionen')}
    for language in names:
        p.context.add_cookies([{'name':'banco_language','value':language,'url':p.url.split('#')[0]}])
        for width in (320,1280):
            p.set_viewport_size({'width':width,'height':800}); p.reload(); p.locator('.welcome >> text=Backlog').click()
            if width<=600: board.locator('.pick').select_option('review')
            card('Impedire').click(); expect(sheet.locator('.talked li')).to_have_count(1); sound(p,f'{width} {language}','dialog.sheet'); p.screenshot(path=OUT/f'card-{width}-{language}.png')
    # The comments are asked again before the board knows that the item is gone.
    noise=[n for n in noise if not ('404' in n and n.endswith('/comments/'))]; check('no errors in the console', not noise, noise or '')
done()
