"""The board of a project: an item is written, looked for, opened, corrected, moved to another column and deleted."""
from playwright.sync_api import sync_playwright, expect
from board import OUT, URL, check, done, sound, start

with sync_playwright() as pw:
    expect.set_options(timeout=10000)
    p, noise, call, project = start(pw)
    address = f'projects/{project}/backlog/'
    board = p.locator('.backlog')
    sheet = p.locator('dialog.work-sheet')
    lane = lambda name: board.get_by_role('region', name=f'Colonna {name}', exact=True)
    card = lambda text: board.locator('.card', has_text=text)
    titles = lambda name: lane(name).locator('.card').all_inner_texts()
    button = lambda name, where=sheet: where.get_by_role('button', name=name, exact=True)
    search = board.get_by_label('Cerca nel backlog')
    items = lambda: call(address)['items']

    # Empty, from the page of a project that has no conversation yet.
    p.locator('.welcome >> text=Backlog').click()
    expect(board).to_contain_text('Il backlog è vuoto')
    sound(p, 'empty')
    p.get_by_label('Nascondi Backlog').click()
    expect(p.locator('.welcome h1')).to_be_visible()
    check('it can be put away', board.count() == 0)

    # An answer that does not arrive is said: a window that reads for ever says nothing.
    p.route(f'**/api/{address}', lambda r: r.fulfill(status=200, content_type='application/json', body='{"items": [{"id"'))
    p.locator('.welcome >> text=Backlog').click()
    expect(board.get_by_role('alert')).to_contain_text('non risponde')
    p.unroute(f'**/api/{address}')
    button('Riprova', board).click()
    expect(board).to_contain_text('Il backlog è vuoto')

    # A new item.
    button('Nuova voce', board).click()
    expect(p.get_by_label('Titolo', exact=True)).to_be_focused()
    p.keyboard.type('Il pulsante Salva resta spento')
    p.keyboard.press('Enter')
    expect(card('Il pulsante Salva')).to_be_visible()
    check('one line and Enter are enough', titles('Da fare') == ['Il pulsante Salva resta spento'] and p.locator('dialog').count() == 0, titles('Da fare'))
    search.fill('spento')
    button('Nuova voce', board).click()
    p.get_by_label('Titolo', exact=True).fill('Esportare le vendite')
    p.get_by_label('Descrizione', exact=True).fill('In **CSV**')
    button('Crea', p.locator('dialog')).click()
    expect(card('Esportare')).to_be_visible()
    check('the last one is the first, and no search hides it', titles('Da fare') == ['Esportare le vendite', 'Il pulsante Salva resta spento'] and search.input_value() == '', titles('Da fare'))
    button('Nuova voce', board).click()
    p.get_by_label('Titolo', exact=True).fill('A metà')
    p.keyboard.press('Escape')
    button('Nuova voce', board).click()
    check('what was not saved is still there', p.get_by_label('Titolo', exact=True).input_value() == 'A metà')
    p.get_by_label('Titolo', exact=True).fill('')
    button('Crea', p.locator('dialog')).click()
    check('without a title nothing is made', p.locator('dialog').count() == 1 and len(items()) == 2)
    p.keyboard.press('Escape')

    # The search.
    search.fill('csv')
    expect(board.locator('.card')).to_have_count(1)
    check('it looks in the descriptions too', titles('Da fare') == ['Esportare le vendite'], titles('Da fare'))
    search.fill('niente di simile')
    expect(board).to_contain_text('Nessuna voce con «niente di simile»')
    button('Togli la ricerca', board).click()
    expect(board.locator('.card')).to_have_count(2)
    check('taken off, the keyboard is in the search', search.evaluate('(e) => e === document.activeElement'))

    # The card, from the keyboard.
    card('Il pulsante Salva').focus()
    p.keyboard.press('Enter')
    expect(sheet.locator('h2')).to_be_focused()
    aside = sheet.locator('aside').inner_text()
    check('it says its column, its priority and who wrote it', sheet.get_by_label('Colonna').input_value() == 'todo' and sheet.get_by_label('Priorità').input_value() == '' and 'dev' in aside, aside)
    p.keyboard.press('Escape')
    expect(sheet).to_have_count(0)
    expect(card('Il pulsante Salva')).to_be_focused()

    # Its text.
    p.keyboard.press('Enter')
    button('Modifica').click()
    expect(sheet.get_by_label('Titolo', exact=True)).to_be_focused()
    sheet.locator('textarea').fill('Succede dopo un <b>errore</b>\n- sempre')
    p.keyboard.press('Escape')
    card('Il pulsante Salva').click()
    check('an unsaved text survives Esc', 'sempre' in sheet.locator('textarea').input_value())
    p.route(f'**/api/{address}*/', lambda r: r.fulfill(status=409, json={'detail': 'Non adesso.'}))
    button('Salva').click()
    expect(p.locator('dialog .notice.bad')).to_contain_text('Non adesso')
    check('refused, the text is still there', 'sempre' in sheet.locator('textarea').input_value())
    p.unroute(f'**/api/{address}*/')
    button('Salva').click()
    expect(sheet.locator('.rich li')).to_have_text('sempre')
    check('saved, it is read with its marks, and its tags are text', '<b>errore</b>' in sheet.locator('.rich').inner_text())
    expect(sheet.locator('h2')).to_be_focused()
    button('Modifica').click()
    sheet.get_by_label('Titolo', exact=True).fill('Altro')
    button('Annulla').click()
    button('Modifica').click()
    check('Cancel forgets it', sheet.get_by_label('Titolo', exact=True).input_value() == 'Il pulsante Salva resta spento')
    button('Annulla').click()

    # Its column and its priority: one does not wait for the other.
    held = []
    p.route(f'**/api/{address}*/', held.append)
    sheet.get_by_label('Priorità').select_option(label='Alta')
    sheet.get_by_label('Colonna').select_option('review')
    p.wait_for_timeout(300)
    sent = [r.request.post_data_json for r in held]
    check('both are sent at once', sent == [{'priority': 'P1'}, {'state': 'review'}], sent)
    for route in held: route.continue_()
    p.unroute(f'**/api/{address}*/')
    expect(lane('Da rivedere').locator('.card')).to_have_count(1)
    expect(sheet.get_by_label('Priorità')).to_have_value('P1')

    # Somebody else deletes it while it is open.
    key = next(i['id'] for i in items() if 'pulsante' in i['title'])
    call(f'{address}{key}/', 'DELETE')
    expect(sheet.get_by_role('status')).to_contain_text('qualcuno l’ha eliminata')
    check('what is gone can be read, not changed', button('Modifica').count() == 0 and button('Elimina…').count() == 0 and sheet.locator('select:enabled').count() == 0)
    sound(p, 'gone', 'dialog.work-sheet')
    p.keyboard.press('Escape')
    expect(search).to_be_focused()

    # Deleting asks first, and Esc on the question leaves the card open.
    card('Esportare').click()
    button('Elimina…').click()
    p.keyboard.press('Escape')
    expect(p.locator('dialog')).to_have_count(1)
    check('Esc on the question closes only the question', sheet.count() == 1 and len(items()) == 1)
    button('Elimina…').click()
    button('Elimina', p.get_by_role('dialog', name='Eliminare questa voce?')).click()
    expect(board).to_contain_text('Il backlog è vuoto')
    check('and it is gone', items() == [] and p.locator('dialog').count() == 0)

    # In a conversation: the shortcut, the menu, and the whole page for the board.
    call(address, 'POST', {'title': 'Avvisare quando un rimborso è pagato, anche se il cliente non ha lasciato un indirizzo', 'state': 'todo', 'priority': 'P2'})
    call(address, 'POST', {'title': 'Unaparolalunghissimachenessunoscriverebbemaichepuòcapitaredavvero', 'state': 'blocked'})
    folder = call(f'projects/{project}/open/', 'POST')['id']
    p.goto(f'{URL}#task-{folder}')
    p.reload()
    p.locator('#message').wait_for()
    p.keyboard.press('ControlOrMeta+7')
    expect(board.locator('.card')).to_have_count(2)
    check('it takes the whole page', not p.locator('.upper').is_visible())
    p.get_by_label('Allarga il backlog').click()
    check('and goes back below', p.locator('.upper').is_visible())
    p.keyboard.press('ControlOrMeta+7')
    expect(board).to_have_count(0)
    p.locator('.menubar [data-menu]', has_text='Vista').click()
    p.locator('.menubar .menu button', has_text='Backlog').click()
    expect(board).to_be_visible()

    # Only what warns has a colour: a card is as neutral as the page.
    colours = board.evaluate("(root) => [...root.querySelectorAll('.lane, .card, .card *')].flatMap((e) => [getComputedStyle(e).color, getComputedStyle(e).backgroundColor, getComputedStyle(e).borderColor]).map((c) => c.match(/[\\d.]+/g).slice(0, 3).map(Number)).filter((c) => Math.max(...c) - Math.min(...c) > 12)")
    check('the cards have no colour', colours == [], colours[:3])

    # Every width, both themes, every language.
    def look(width, name):
        p.set_viewport_size({'width': width, 'height': 800})
        p.reload()
        if width <= 600: board.locator('.pick').select_option('todo')
        expect(card('Avvisare')).to_be_visible()
        sound(p, f'{width} {name}, board')
        p.screenshot(path=OUT / f'backlog-{width}-{name}.png')
        card('Avvisare').click()
        expect(sheet.locator('.do select')).to_have_value('todo')
        sound(p, f'{width} {name}, card', 'dialog.work-sheet')
        p.screenshot(path=OUT / f'backlog-card-{width}-{name}.png')
        sheet.locator('.headline button').click()
        sound(p, f'{width} {name}, writing', 'dialog.work-sheet')
        sheet.locator('form [type=button]').click()
        p.keyboard.press('Escape')
    for theme in ('light', 'dark'):
        p.evaluate(f"localStorage.setItem('banco-theme', '{theme}')")
        for width in (320, 375, 768, 1024, 1280, 1440): look(width, theme)
    for language in ('en', 'fr', 'es', 'de'):
        p.context.add_cookies([{'name': 'banco_language', 'value': language, 'url': URL}])
        for width in (320, 1280): look(width, language)
    noise = [line for line in noise if '409' not in line]
    check('no errors in the console', not noise, noise or '')
done()
