"""The window of the HTTP client: what leaves and what does not, the keyboard in its rows, and what is kept as evidence."""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from playwright.sync_api import sync_playwright, expect
from board import OUT, check, done, sound, start


class Tickets(BaseHTTPRequestHandler):
    """The server that the window talks to: what it has is at /tickets/."""

    def do_GET(self):
        self.rfile.read(int(self.headers.get('Content-Length', 0)))
        found = self.path.startswith('/tickets/')
        body = b'{"count": 3}' if found else b'{"detail": "Not found."}'
        self.send_response(200 if found else 404)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET

    def log_message(self, *args): pass


server = ThreadingHTTPServer(('127.0.0.1', 0), Tickets)
threading.Thread(target=server.serve_forever, daemon=True).start()
HERE = f'http://localhost:{server.server_port}'
# Made in the page: the clipboard of the machine is of the person who uses it. True when the window took it.
PASTE = """(field, text) => {
  const data = new DataTransfer();
  data.setData('text', text);
  return !field.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
}"""
COLOUR = "(e) => getComputedStyle(e).color"

with sync_playwright() as pw:
    expect.set_options(timeout=10000)
    p, noise, call, project = start(pw)
    window = p.locator('.split')
    address = p.locator('#http-url')
    answer = window.locator('> .stack').last
    status = answer.locator('b')
    sent, kept = [], []
    p.on('request', lambda r: r.method == 'POST' and r.url.endswith('/http/') and sent.append(r.post_data_json))
    p.on('request', lambda r: r.method == 'POST' and r.url.endswith('/evidence/') and kept.append(r.url))

    def seen(locator, text):
        """Whether it says so before long: a check that fails has to have a name."""
        try:
            expect(locator).to_contain_text(text, timeout=4000)
            return True
        except AssertionError:
            return False

    def part(title):
        return window.locator('details.part', has=p.locator('summary', has_text=title))

    def rows(title):
        """The names and the values, the empty row included."""
        fields = part(title).locator('.pair')
        return [tuple(i.input_value() for i in row.locator('input.mono').all()) for row in fields.all()]

    def field(title, row, name):
        return part(title).locator('.pair').nth(row).get_by_label(name, exact=True)

    def focused():
        """The field with the keyboard: its name, and what is in it."""
        return p.evaluate("[document.activeElement.getAttribute('aria-label'), document.activeElement.value]")

    def go(url, method='GET'):
        p.locator('#http-method').select_option(method)
        address.fill(url)
        address.press('Enter')

    def stays(reason):
        """A request that cannot leave: the reason is read, and nothing left."""
        before = len(sent)
        window.get_by_role('button', name='Invia', exact=True).click()
        said = seen(p.locator('body'), reason)
        p.wait_for_timeout(300)
        return said and len(sent) == before

    p.locator('.welcome >> text=Apri la cartella').click()
    p.locator('.menubar >> text=Strumenti').click()
    p.get_by_role('menuitem', name='Client HTTP').click()
    address.wait_for()

    # What went well has no colour of its own, what went wrong has one. The words are the same for who sees none.
    go(f'{HERE}/tickets/')
    check('Enter in the address sends', seen(status, '200 OK') and len(sent) == 1, answer.inner_text())
    plain = answer.evaluate(COLOUR)
    check('an answer that went well is not green', status.evaluate(COLOUR) == plain, status.evaluate(COLOUR))
    go(f'{HERE}/nowhere/')
    check('one that went wrong stands out', seen(status, '404 Not Found') and status.evaluate(COLOUR) != plain, status.evaluate(COLOUR))

    # The evidence is of the request that had the answer, whatever is in the form by now.
    go(f'{HERE}/tickets/?state=open', 'POST')
    seen(status, '200 OK')
    p.locator('#http-method').select_option('GET')
    address.fill(f'{HERE}/tickets/changed/')
    answer.get_by_role('button', name='Salva come prova').click()
    seen(p.locator('body'), 'Salvata tra le prove.')
    item = call(kept[0].split('/api/')[1])[0]
    check('the evidence is of the request that was sent', item['title'] == f'POST {HERE}/tickets/?state=open' and 'changed' not in item['text'], item['title'])
    check('with its answer', '200 OK' in item['text'] and '"count": 3' in item['text'], item['text'])

    # What cannot leave stays, and says why.
    address.fill('')
    check('without an address it stays', stays("Scrivi l'indirizzo della richiesta."), len(sent))
    address.fill(f'{HERE}/tickets/')

    # A list of headers pasted in the empty row, one header alone, and where one is only a text.
    part('Intestazioni').locator('summary').click()
    took = field('Intestazioni', 0, 'Nome').evaluate(PASTE, 'Accept: text/html\nX-One: 1\nX-Two: a:b')
    pasted = [('Accept', 'text/html'), ('X-One', '1'), ('X-Two', 'a:b'), ('', '')]
    check('several headers pasted have a row each', took and rows('Intestazioni') == pasted, rows('Intestazioni'))
    took = field('Intestazioni', 3, 'Nome').evaluate(PASTE, 'X-Three: 3')
    pasted.insert(3, ('X-Three', '3'))
    check('one header fills the empty row', took and rows('Intestazioni') == pasted, rows('Intestazioni'))
    took = field('Intestazioni', 0, 'Nome').evaluate(PASTE, 'X-Four: 4')
    check('in a row already written it is a text', not took and rows('Intestazioni') == pasted, rows('Intestazioni'))
    part('Parametri').locator('summary').click()
    took = field('Parametri', 0, 'Nome').evaluate(PASTE, 'when: now')
    check('and in a parameter too', not took and rows('Parametri') == [('', '')], rows('Parametri'))

    # Enter goes on from field to field, and sends nothing.
    before = len(sent)
    field('Intestazioni', 0, 'Nome').press('Enter')
    first = focused()
    p.keyboard.press('Enter')
    second = focused()
    p.wait_for_timeout(300)
    check('Enter in a row goes to the next field', [first, second] == [['Valore', 'text/html'], ['Nome', 'X-One']], [first, second])
    check('and nothing leaves', len(sent) == before, len(sent) - before)

    # Whoever takes a row away is still in the list.
    part('Intestazioni').get_by_label('Togli Accept', exact=True).click()
    p.wait_for_timeout(100)
    check('after a removal the keyboard is on the row that took its place', focused() == ['Nome', 'X-One'], focused())
    part('Intestazioni').get_by_label('Togli X-Three', exact=True).click()
    p.wait_for_timeout(100)
    check('after the last one, on the empty row', focused() == ['Nome', ''] and rows('Intestazioni') == [('X-One', '1'), ('X-Two', 'a:b'), ('', '')], focused())

    field('Intestazioni', 2, 'Nome').fill('x-one')
    check('with the same header twice it stays', stays('Non inviata: due intestazioni hanno lo stesso nome.'), len(sent))
    part('Intestazioni').get_by_label('Togli x-one', exact=True).click()

    # From an endpoint the request is there, already written, and asks for what the path needs.
    p.locator('[aria-label="Altre finestre"]').click()
    p.get_by_role('menuitem', name='Endpoint').click()
    p.locator('.endpoints .POST').click()
    check('an endpoint writes the request', p.locator('#http-method').input_value() == 'POST' and address.input_value() == f'{HERE}/tickets/:code/validations/', address.input_value())
    check('and its path asks for a value', rows('Parametri')[:1] == [('code', '')], rows('Parametri'))
    check('without it the request stays', stays('Non inviata. Senza valore: :code.'), len(sent))
    took = field('Parametri', 0, 'Nome').evaluate(PASTE, 'one: 1\ntwo: 2')
    check('nothing is pasted over a name that the path gives', not took and rows('Parametri')[:1] == [('code', '')], rows('Parametri'))
    if rows('Parametri')[0] == ('code', ''): field('Parametri', 0, 'Valore').fill('T-4812')
    window.get_by_role('button', name='Invia', exact=True).click()
    seen(status, '200 OK')
    left = {key: sent[-1][key] for key in ('method', 'url', 'headers')}
    check('with it, it leaves with its headers', left == {'method': 'POST', 'url': f'{HERE}/tickets/T-4812/validations/', 'headers': {'X-One': '1', 'X-Two': 'a:b'}}, left)

    # From a phone to a desk, in both themes.
    for close in ('Nascondi Endpoint', 'Nascondi Conversazione'):
        p.get_by_label(close, exact=True).click()
    for theme in ('light', 'dark'):
        p.emulate_media(color_scheme=theme)
        for width in (320, 1440):
            p.set_viewport_size({'width': width, 'height': 900})
            p.wait_for_timeout(200)
            sound(p, f'{width} {theme}', '.split')
            check(f'{width} {theme}: what went well is not green', status.evaluate(COLOUR) == answer.evaluate(COLOUR), status.evaluate(COLOUR))
            p.screenshot(path=OUT / f'httpclient-{theme}-{width}.png')
    check('no errors in the console', not noise, noise or '')
done()
