"""Leaving Banco in one window closes the others too, and what was typed there is on the disk."""
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE=Path('/tmp/banco-e2e/ticketing-api'); URL='http://localhost:8799/'
# A save that takes its time: leaving waits for it, or what was typed last is refused.
SLOW='''const real=window.fetch; window.fetch=async(url,options)=>{ if(options?.method==='PUT'&&String(url).includes('/file/')) await new Promise((done)=>setTimeout(done,1500)); return real(url,options); }'''
failed=[]
def check(name, ok):
    print(('ok   ' if ok else 'FAIL ')+name)
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); c=b.new_context(viewport={'width':1440,'height':900}); p=c.new_page(); p.add_init_script(SLOW); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.goto(URL)
    p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('.primary'); p.locator('.welcome button').first.click(); p.click('dialog summary'); p.fill('#path',str(SAMPLE)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    q=c.new_page(); q.goto(p.url); q.locator('.menubar').wait_for()
    q.click('.menubar >> text=Vista'); q.click('.menubar .menu >> text=Terminale'); q.locator('.xterm-rows').wait_for(); q.wait_for_timeout(1500)
    p.locator('.tree [role=treeitem]',has_text='Dockerfile').first.dblclick(); p.locator('.cm-line').first.click(); p.keyboard.type('# typed just before\n')
    p.click('.gear summary'); p.click('.gear >> text=Esci'); expect(p.locator('#username')).to_be_visible()
    try: expect(q.locator('#username')).to_be_visible(timeout=5000); check('the other window asks to sign in again', True)
    except AssertionError: check('the other window asks to sign in again', False); q.locator('.xterm-helper-textarea').focus(); q.keyboard.type('touch ran-after\n'); q.wait_for_timeout(1500)
    check('its shell takes no command', not (SAMPLE/'ran-after').exists())
    check('the last words are saved', '# typed just before' in (SAMPLE/'Dockerfile').read_text())
    b.close()
print('failed:',failed)
