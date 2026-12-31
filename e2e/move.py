"""Moving the cards of the board: with the mouse, from the menu, from the keyboard, and what is refused."""
from playwright.sync_api import sync_playwright, expect
from board import OUT, check, done, sound, start

with sync_playwright() as pw:
    expect.set_options(timeout=10000)
    p, noise, call, project = start(pw)
    address = f'projects/{project}/backlog/'
    board = p.locator('.backlog')
    menu = p.get_by_role('menu')
    lane = lambda name: board.get_by_role('region', name=f'Colonna {name}', exact=True)
    card = lambda text: board.locator('.lane .card', has_text=text)
    titles = lambda name: lane(name).locator('.card').all_inner_texts()
    calls = []
    p.on('request', lambda r: r.method == 'PATCH' and '/backlog/' in r.url and calls.append(r.post_data_json))

    def settled():
        p.wait_for_timeout(60)
        expect(board.locator('.lanes')).to_have_attribute('aria-busy', 'false')

    def show():
        p.reload()
        p.locator('.welcome >> text=Backlog').click()
        expect(card('Terza')).to_be_visible()

    def lift(text, to, above=None):
        """Take a card and hold it over a column, above another card or at the end."""
        a = card(text).bounding_box()
        b = (card(above) if above else lane(to)).bounding_box()
        p.mouse.move(a['x'] + 40, a['y'] + 15)
        p.mouse.down()
        p.mouse.move(a['x'] + 60, a['y'] + 30, steps=3)
        p.mouse.move(b['x'] + 60, b['y'] + (4 if above else b['height'] - 20), steps=6)

    def drop():
        p.mouse.up()
        settled()

    def press(key):
        p.keyboard.press(key)
        settled()

    for title in ('Terza', 'Seconda', 'Prima'): call(address, 'POST', {'title': title, 'state': 'todo'})
    show()
    check('the order is the one of the board', titles('Da fare') == ['Prima', 'Seconda', 'Terza'], titles('Da fare'))

    # With the mouse: another column, another place, and a click is still a click.
    lift('Seconda', 'In corso')
    check('one sees where it would fall', board.locator('.held').count() == 1 and lane('In corso').locator('ul.last').count() == 1)
    p.screenshot(path=OUT / 'move-held.png')
    drop()
    check('it goes in the other column, with one call', titles('In corso') == ['Seconda'] and calls == [{'after': None, 'state': 'doing'}] and p.locator('dialog').count() == 0, calls)
    lift('Terza', 'Da fare', 'Prima')
    drop()
    show()
    check('it goes above another one, and stays there', titles('Da fare') == ['Terza', 'Prima'], titles('Da fare'))
    first = lane('Da fare').locator('.card').first
    lift('Prima', 'Da fare', 'Terza')
    over = first.evaluate("(e) => e.getBoundingClientRect().top + parseFloat(getComputedStyle(e.closest('li'), '::before').top) - e.closest('.cards').getBoundingClientRect().top")
    check('the line above the first card is not cut', over >= 0, over)

    # What moves nothing.
    calls.clear()
    p.keyboard.press('Escape')
    p.mouse.move(700, 500, steps=3)
    check('Esc puts it back', board.locator('.held').count() == 0)
    p.mouse.up()
    lift('Prima', 'In corso')
    p.evaluate("window.dispatchEvent(new PointerEvent('pointercancel'))")
    p.mouse.up()
    place = card('Prima').bounding_box()
    lift('Prima', 'In corso')
    p.mouse.move(place['x'] + 40, place['y'] + 15)
    p.mouse.up()
    p.mouse.move(place['x'] + 40, place['y'] + 15)
    p.mouse.down(button='middle')
    p.mouse.move(700, 500, steps=5)
    check('only the first button takes a card', board.locator('.held').count() == 0)
    p.mouse.up(button='middle')
    p.wait_for_timeout(300)
    check('nothing is asked and nothing is opened', not calls and p.locator('dialog').count() == 0 and titles('Da fare') == ['Terza', 'Prima'], calls)
    p.mouse.move(place['x'] + 40, place['y'] + 15)
    p.mouse.down()
    p.mouse.move(place['x'] + 42, place['y'] + 17, steps=2)
    p.mouse.up()
    expect(p.locator('dialog.work-sheet h2')).to_have_text('Prima')
    check('a hand that trembles still opens the card', not calls, calls)
    p.keyboard.press('Escape')

    # Read again while the card is in the hand: it falls on the board of now.
    lift('Prima', 'In corso', 'Seconda')
    call(address, 'POST', {'title': 'Arrivata', 'state': 'doing'})
    expect(card('Arrivata')).to_be_visible()
    box = card('Seconda').bounding_box()
    p.mouse.move(box['x'] + 60, box['y'] + 4, steps=3)
    drop()
    check('a board that changed under the card', titles('In corso') == ['Arrivata', 'Prima', 'Seconda'], titles('In corso'))

    # Refused, the card goes back and the reason is read.
    p.route(f'**/api/{address}*/', lambda r: r.fulfill(status=409, json={'detail': 'Non adesso.'}))
    lift('Prima', 'Fatte')
    drop()
    expect(p.locator('.notice.bad')).to_contain_text('Non adesso')
    check('refused, it goes back', titles('Fatte') == [] and 'Prima' in titles('In corso'))
    p.unroute(f'**/api/{address}*/')

    # From the menu and from the keyboard.
    card('Prima').click(button='right')
    names = menu.get_by_role('menuitem').all_inner_texts()
    check('the menu has the other columns', [n for n in names if '«' in n] == [f'Sposta in «{n}»' for n in ('Backlog', 'Da fare', 'Bloccate', 'Da rivedere', 'Fatte')], names)
    menu.get_by_role('menuitem', name='Bloccate').click()
    settled()
    check('and moves it there', titles('Bloccate') == ['Prima'])
    card('Prima').focus()
    press('Alt+ArrowLeft')
    expect(card('Prima')).to_be_focused()
    check('Alt and an arrow move it, and it keeps the keyboard', titles('In corso')[0] == 'Prima', titles('In corso'))
    said = board.locator('.lanes .said').inner_text()
    check('a screen reader hears where it is', said == 'Prima: In corso, 1 di 3', said)
    press('Alt+ArrowDown')
    check('down in its column', titles('In corso') == ['Arrivata', 'Prima', 'Seconda'], titles('In corso'))
    press('Alt+ArrowUp')
    check('and up', titles('In corso') == ['Prima', 'Arrivata', 'Seconda'], titles('In corso'))
    calls.clear()
    press('Alt+ArrowUp')
    p.keyboard.press('Shift+F10')
    expect(menu.get_by_role('menuitem', name='Sposta su')).to_be_disabled()
    menu.get_by_role('menuitem', name='Sposta su').click(force=True)
    p.keyboard.press('Escape')
    p.wait_for_timeout(200)
    shut = menu.count() == 0
    check('a click on what cannot be chosen leaves the keyboard to the menu', shut)
    if not shut:
        p.mouse.click(5, 5)
        card('Prima').focus()
    expect(card('Prima')).to_be_focused()
    check('nothing goes over the first', not calls, calls)
    p.keyboard.press('Shift+F10')
    there = menu.get_by_role('menuitem', name='Bloccate')
    for _ in range(10):
        if there.evaluate('(e) => e === document.activeElement'): break
        p.keyboard.press('ArrowDown')
    p.keyboard.press('Enter')
    p.wait_for_timeout(500)
    moved = titles('Bloccate') == ['Prima']
    check('in the menu, arrows and Enter are enough', moved, titles('Bloccate'))
    if moved:
        settled()
        press('Alt+ArrowLeft')
    else: p.keyboard.press('Escape')

    # One at a time: until the server has answered, the card stays where it was put.
    waiting = []
    p.route(f'**/api/{address}*/', lambda r: waiting.append(r))
    p.keyboard.press('Alt+ArrowRight')
    expect(lane('Bloccate')).to_contain_text('Prima')
    p.keyboard.press('Alt+ArrowRight')
    p.wait_for_timeout(300)
    check('a second move waits for the first', len(waiting) == 1 and titles('Bloccate') == ['Prima'], len(waiting))
    waiting[0].continue_()
    p.unroute(f'**/api/{address}*/')
    settled()

    # A reading that left before the move knows nothing of it: the board waits for the next one.
    late, second = [], next(i['id'] for i in call(address)['items'] if i['title'] == 'Seconda')
    def hold(route):
        if route.request.method != 'GET' or late: return route.continue_()
        late.append((route, route.fetch()))
    p.route(f'**/api/{address}', hold)
    call(f'{address}{second}/', 'PATCH', {'priority': 'P1'})
    for _ in range(50):
        if late: break
        p.wait_for_timeout(100)
    assert late, 'the reading was never held'
    card('Prima').focus()
    with p.expect_response(lambda r: r.request.method == 'PATCH' and '/backlog/' in r.url): p.keyboard.press('Alt+ArrowLeft')
    p.wait_for_timeout(300)
    check('a card does not go back while the board is read again', len(late) == 1 and titles('Bloccate') == [] and board.locator('.lanes').get_attribute('aria-busy') == 'true', titles('Bloccate'))
    late[0][0].fulfill(response=late[0][1])
    settled()
    p.unroute(f'**/api/{address}')
    check('and it is where it was put', titles('Bloccate') == [])
    p.keyboard.press('Alt+ArrowRight')
    settled()

    # Where one column at a time fits, the keyboard is not lost with the card.
    p.set_viewport_size({'width': 375, 'height': 800})
    board.locator('.pick').select_option('doing')
    card('Arrivata').focus()
    press('Alt+ArrowLeft')
    expect(card('Seconda')).to_be_focused()
    check('the card is in the other column', 'Arrivata' in [i['title'] for i in call(address)['items'] if i['state'] == 'todo'])
    lane('In corso').get_by_label('Sposta «Seconda» in…').click()
    expect(menu).to_be_visible()
    sound(p, 'the menu at 375')
    p.screenshot(path=OUT / 'move-menu-375.png')
    p.keyboard.press('Escape')
    noise = [line for line in noise if '409' not in line]
    check('no errors in the console', not noise, noise or '')
done()
