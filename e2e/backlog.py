"""The board of a project: an item is written, looked for, opened, corrected, moved to another column and deleted."""
import re
import shutil
import subprocess
from playwright.sync_api import sync_playwright, expect
from board import OUT, SAMPLE, URL, check, done, sound, start

with sync_playwright() as pw:
    expect.set_options(timeout=10000)
    p, noise, call, project = start(pw)
    p.context.grant_permissions(['clipboard-read', 'clipboard-write'])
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
    # Pasted, not filled: only what a person does meets the limits of the browser.
    field, refused, long = p.get_by_label('Titolo', exact=True), p.locator('dialog .notice.bad'), 'La banca non risponde. ' * 11
    field.focus()
    p.keyboard.insert_text(long)
    button('Crea', p.locator('dialog')).click()
    p.wait_for_timeout(500)
    kept, told = field.input_value() if field.count() else titles('Da fare')[0], ''.join(refused.all_inner_texts())
    check('a title too long stays whole, and one is told', kept == long and '200' in told and 'titolo' in told, (len(kept), told))
    if not field.count():
        call(f"{address}{items()[0]['id']}/", 'DELETE')
        button('Nuova voce', board).click()
    field.fill('   ')
    button('Crea', p.locator('dialog')).click()
    p.wait_for_timeout(500)
    check('and so is one of spaces only', refused.count() == 1 and '200' not in refused.inner_text() and 'titolo' in refused.inner_text(), refused.all_inner_texts())
    field.fill('Una voce')
    area = p.locator('dialog textarea')
    area.focus()
    p.keyboard.insert_text('riga ' * 4001)
    button('Crea', p.locator('dialog')).click()
    p.wait_for_timeout(500)
    kept, told = len(area.input_value()) if area.count() else 0, ''.join(refused.all_inner_texts())
    check('a description too long stays whole, and one is told', kept == 20005 and '20000' in told and 'descrizione' in told, (kept, told))
    area.fill('')
    field.fill('')
    p.keyboard.press('Escape')
    refusals = [line for line in noise if '400 (Bad Request)' in line]
    check('nothing else was refused', len(refusals) == 3, len(refusals))
    noise[:] = [line for line in noise if line not in refusals]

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

    # Somebody else deletes it while it is open, and written in.
    button('Modifica').click()
    sheet.locator('textarea').fill('Un testo **mai** salvato')
    named = sheet.get_by_label('Titolo', exact=True).input_value()
    key = next(i['id'] for i in items() if 'pulsante' in i['title'])
    call(f'{address}{key}/', 'DELETE')
    expect(sheet.locator('.notice[role=status]')).to_contain_text('qualcuno l’ha eliminata')
    check('what is gone can be read, not changed', button('Modifica').count() == 0 and button('Elimina…').count() == 0 and sheet.locator('select:enabled').count() == 0)
    check('what was being written is still there, and one is told', 'Un testo mai salvato' in sheet.locator('.sheet-main').inner_text() and 'il tuo testo' in sheet.locator('.notice[role=status]').inner_text(), sheet.locator('.notice[role=status]').inner_text())
    copy = button('Copia il tuo testo')
    copy.click() if copy.count() else None
    copied = p.evaluate('navigator.clipboard.readText()') if copy.count() else ''
    check('it is copied as it was written', copied == f'{named}\n\nUn testo **mai** salvato', copied)
    sound(p, 'gone', 'dialog.work-sheet')
    p.keyboard.press('Escape')
    expect(lane('Da rivedere').get_by_role('group')).to_be_focused()
    left = p.evaluate("Object.entries(localStorage).filter(([name, text]) => name.startsWith('banco-item-') && text !== 'null')")
    check('once closed, the page forgets it', left == [], left)

    # Deleted, an item leaves the keyboard on the one beside it, whichever comes first: the list read again or the answer.
    def slow_list(route):
        if route.request.method == 'GET':
            p.wait_for_timeout(400)
        route.continue_()

    def slow_answer(route):
        if route.request.method != 'DELETE':
            return route.continue_()
        answer = route.fetch()
        p.wait_for_timeout(800)
        route.fulfill(response=answer)

    def by_mouse(control):
        control.click()

    def by_key(control):
        control.focus()
        p.keyboard.press('Enter')

    def delete(title, press):
        press(card(title))
        press(button('Elimina…'))
        press(button('Elimina', p.get_by_role('dialog', name='Eliminare questa voce?')))
        expect(p.locator('dialog')).to_have_count(0)
        expect(card(title)).to_have_count(0)
        p.wait_for_timeout(300)

    def keyboard(name, where):
        check(name, where.count() == 1 and where.evaluate('(e) => e === document.activeElement'), p.evaluate('document.activeElement.outerHTML.slice(0, 80)'))

    def left_alone(name, title):
        """The board changes by itself: who has put the keyboard nowhere does not find it on a card."""
        p.evaluate('document.activeElement.blur()')
        call(address, 'POST', {'title': title, 'state': 'done'})
        expect(card(title)).to_be_visible()
        p.wait_for_timeout(300)
        check(name, p.evaluate('document.activeElement === document.body'), p.evaluate('document.activeElement.outerHTML.slice(0, 80)'))
        call(f"{address}{next(i['id'] for i in items() if i['title'] == title)}/", 'DELETE')
        expect(card(title)).to_have_count(0)

    for order, wait, press in (('the answer first, by key', slow_list, by_key), ('the answer first, by mouse', slow_list, by_mouse), ('the list first, by key', slow_answer, by_key), ('the list first, by mouse', slow_answer, by_mouse)):
        for title in ('Terza', 'Seconda', 'Prima'):
            call(address, 'POST', {'title': title, 'state': 'blocked'})
        expect(card('Prima')).to_be_visible()
        p.route(f'**/api/{address}**', wait)
        delete('Seconda', press)
        keyboard(f'{order}: the keyboard is on the next item', card('Terza'))
        delete('Terza', press)
        keyboard(f'{order}: after the last one, on the one before', card('Prima'))
        delete('Prima', press)
        keyboard(f'{order}: with none left, on the column', lane('Bloccate').get_by_role('group'))
        p.unroute(f'**/api/{address}**')
    left_alone('after a deletion, a change of the board does not take the keyboard', 'Di un altro')
    card('Esportare').click()
    expect(sheet.locator('h2')).to_be_focused()
    p.keyboard.press('Escape')
    expect(p.locator('dialog')).to_have_count(0)  # the browser gives the keyboard back before the page has closed it
    expect(card('Esportare')).to_be_focused()
    left_alone('nor does it after a card is only read', 'Di un altro ancora')

    # Somebody else deletes or moves a card: the keyboard goes with the card only if it was there.
    def by_another(title, method, change=None):
        call(f"{address}{next(i['id'] for i in items() if i['title'] == title)}/", method, change)

    for title in ('Quarta', 'Terza', 'Seconda', 'Prima'):
        call(address, 'POST', {'title': title, 'state': 'blocked'})
    card('Seconda').click()
    expect(sheet.locator('h2')).to_be_focused()
    p.keyboard.press('Escape')
    expect(p.locator('dialog')).to_have_count(0)
    p.evaluate('document.activeElement.blur()')
    by_another('Seconda', 'DELETE')
    expect(card('Seconda')).to_have_count(0)
    p.wait_for_timeout(300)
    check('read, closed and deleted by another: the keyboard is given to nobody', p.evaluate('document.activeElement === document.body'), p.evaluate('document.activeElement.outerHTML.slice(0, 80)'))
    # The board is read before the rest of the page, that draws it again too: nothing in between may be needed.
    rest = []
    others = re.compile(r'/api/(?!auth/|projects/[^/]+/backlog/)')
    p.route(others, rest.append)
    p.wait_for_timeout(500)
    card('Terza').focus()
    by_another('Terza', 'DELETE')
    expect(card('Terza')).to_have_count(0)
    p.wait_for_timeout(300)
    keyboard('deleted by another as soon as it has the keyboard, it leaves it to the card beside', card('Quarta'))
    for route in rest:
        route.continue_()
    p.unroute(others)
    card('Prima').focus()
    by_another('Prima', 'PATCH', {'state': 'review'})
    expect(lane('Da rivedere').locator('.card')).to_have_count(1)
    p.wait_for_timeout(300)
    keyboard('moved by another, it takes the keyboard with it', lane('Da rivedere').locator('.card'))
    by_another('Prima', 'PATCH', {'state': 'blocked'})
    expect(lane('Bloccate').locator('.card')).to_have_count(2)
    p.wait_for_timeout(300)
    keyboard('and back', card('Prima'))
    by_another('Prima', 'DELETE')
    expect(card('Prima')).to_have_count(0)
    p.wait_for_timeout(300)
    keyboard('moved, then deleted by another, it leaves it to the card beside', card('Quarta'))
    search.focus()
    by_another('Quarta', 'DELETE')
    expect(card('Quarta')).to_have_count(0)
    p.wait_for_timeout(300)
    keyboard('and whoever is searching goes on', search)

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
    p.wait_for_timeout(300)
    keyboard('with nothing on the board, on «Nuova voce»', button('Nuova voce', board))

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

    # An open menu has the whole keyboard: Shift + F10 is also the key that starts the program of the project.
    menu, ran = p.get_by_role('menu'), []
    p.route('**/run-line/', lambda r: (ran.append(r.request.url), r.fulfill(status=409, json={'detail': 'No.'})))
    card('Avvisare').focus()
    p.keyboard.press('Shift+F10')
    expect(menu).to_be_visible()
    p.keyboard.press('Shift+F10')
    p.wait_for_timeout(300)
    check('from the menu of a card nothing starts the program', not ran and menu.count() == 1, ran)
    p.reload()
    card('Avvisare').focus()
    for key in ('Shift+F10', 'Escape', 'Shift+F10'): p.keyboard.press(key)
    p.wait_for_timeout(300)
    check('opened twice in a hurry, it is still the menu', menu.count() == 1 and p.locator('dialog').count() == 0, p.locator('dialog').count())
    p.unroute('**/run-line/')
    p.reload()

    # Many items, and a long one: what one needs stays in sight.
    for number in range(8): call(address, 'POST', {'title': f'Voce {number}', 'state': 'todo'})
    call(address, 'POST', {'title': 'Lunga', 'state': 'todo', 'description': '\n\n'.join(['Il cliente chiede il rimborso e la banca risponde dopo qualche giorno. ' * 6] * 14) + '\n\n```\nprint(1)\n```'})
    p.evaluate("localStorage.setItem('banco-theme', 'dark')")
    p.reload()
    expect(card('Lunga')).to_be_visible()
    ground = lambda: card('Lunga').evaluate('(e) => getComputedStyle(e).backgroundColor')
    p.mouse.move(0, 0)
    still = ground()
    card('Lunga').hover()
    check('dark: a card answers to the mouse', ground() != still, still)
    p.set_viewport_size({'width': 320, 'height': 256})
    board.locator('.pick').select_option('todo')
    for _ in range(100):  # Until the page has taken its new shape.
        if board.evaluate('(e) => e.clientHeight') > 100: break
        p.wait_for_timeout(50)
    lane('Da fare').locator('.card').first.focus()
    cut = []
    for _ in range(9):
        p.keyboard.press('Tab')
        cut.append(p.evaluate('''() => {
          const e = document.activeElement, { outlineOffset, outlineWidth } = getComputedStyle(e), out = parseFloat(outlineOffset) + parseFloat(outlineWidth);
          const ring = e.getBoundingClientRect(), box = document.querySelector('.backlog').getBoundingClientRect();
          return [Math.round(Math.max(ring.bottom + out - box.bottom, box.top - ring.top + out)), e.getAttribute('aria-label') ?? e.textContent.slice(0, 20)];
        }'''))
    check('at 400% the ring of the keyboard is whole', max(cut)[0] <= 0, cut)
    for width in (375, 1440):
        p.set_viewport_size({'width': width, 'height': 800})
        if width == 375: board.locator('.pick').select_option('todo')
        card('Lunga').click()
        sheet.locator('.rich p').last.scroll_into_view_if_needed()
        p.screenshot(path=OUT / f'backlog-long-{width}.png')
        for name in ('Elimina…', 'Chiudi'):
            down = button(name).bounding_box()['y'] - sheet.bounding_box()['y']
            check(f'{width}: at the end of a long card «{name}» is still there', 0 <= down <= 20, round(down))
        shape = sheet.evaluate('''(e) => {
          const p = e.querySelector('.rich p'), one = document.createRange(), lines = {};
          for (let at = 0; at < p.firstChild.length; at++) { one.setStart(p.firstChild, at); one.setEnd(p.firstChild, at + 1); const top = Math.round(one.getBoundingClientRect().top); lines[top] = (lines[top] ?? 0) + 1; }
          const wide = (name) => e.querySelector(name).getBoundingClientRect().width;
          const facts = e.querySelector('.facts').getBoundingClientRect(), born = e.querySelector('aside > p').getBoundingClientRect();
          return { line: Math.max(...Object.values(lines)), code: Math.round(wide('.rich') - wide('.rich .code')), gap: Math.round(born.top - facts.bottom), weight: getComputedStyle(e.querySelector('h3')).fontWeight };
        }''')
        check(f'{width}: short lines, the code as wide as it can be, room between the facts, one weight for the titles', shape['line'] <= 80 and shape['code'] == 0 and shape['gap'] == 16 and shape['weight'] == '600', shape)
        p.keyboard.press('Escape')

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
    noise[:] = [line for line in noise if '409' not in line]
    check('no errors in the console', not noise, noise or '')
    noise.clear()

    # The project is removed in another window while this one has no connection. When it comes back the projects are read before
    # the conversations: for a moment the conversation is still there, and under it there is another project.
    second = SAMPLE.parent / 'billing-of-the-board'
    shutil.rmtree(second, ignore_errors=True)
    subprocess.run(['git', 'clone', '-q', str(SAMPLE), str(second)], check=True)
    other = call('projects/', 'POST', {'path': str(second)})['id']
    call(f'projects/{other}/backlog/', 'POST', {'title': 'Di un altro progetto', 'state': 'todo'})
    lines = []
    p.route_web_socket('**/ws/', lambda line: (line.connect_to_server(), lines.append(line)))
    p.set_viewport_size({'width': 1440, 'height': 900})
    p.reload()
    board.locator('[type=search]').fill('Avvisare')
    card('Avvisare').focus()
    held = []
    p.route('**/api/tasks/', held.append)
    call(f'projects/{project}/', 'DELETE')
    lines[-1].close(code=1012)
    try: expect(card('Di un altro progetto')).to_be_visible()
    except AssertionError: pass
    check('with another project under it the board starts again: its work, and no search of the one before', card('Di un altro progetto').count() == 1, (p.evaluate('document.body.innerText.length'), board.all_inner_texts()))
    for route in held: route.continue_()
    p.unroute('**/api/tasks/')
    shutil.rmtree(second)
    # What was removed is no longer found: that is an answer, not a page that breaks.
    broken = [line for line in noise if 'Failed to load resource' not in line]
    check('and nothing breaks', not broken, broken or '')
done()
