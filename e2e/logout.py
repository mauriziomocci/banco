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
    # A save that is refused: leaving would leave the text behind, so one stays and reads why.
    p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('.primary'); p.locator('.menubar').wait_for()
    refuse=lambda route: route.fulfill(status=409,json={'detail':'Permission denied'}) if route.request.method=='PUT' else route.continue_()
    p.route('**/api/tasks/*/file/',refuse); p.locator('.tree [role=treeitem]',has_text='Dockerfile').first.dblclick(); p.locator('.cm-line:visible').first.click(); p.keyboard.type('# refused\\n')
    p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); p.locator('.file-tabs .on',has_text='manage.py').wait_for()
    p.click('.gear summary'); p.click('.gear >> text=Esci'); p.wait_for_timeout(4000)
    check('a text that is not saved keeps one in', p.locator('#username').count()==0)
    front=p.locator('.file-tabs .on').all_inner_texts(); why=p.locator('.notice:visible').all_inner_texts(); again=p.get_by_role('button',name='Riprova')
    check('the file comes in front, with why and a way to try again', any('Dockerfile' in x for x in front) and any('non è salvato' in x for x in why) and again.count()==1)
    if not p.locator('#username').count():
        p.unroute('**/api/tasks/*/file/',refuse); again.click(); p.wait_for_timeout(2500); p.click('.gear summary'); p.click('.gear >> text=Esci'); expect(p.locator('#username')).to_be_visible()
        check('saved, one leaves', '# refused' in (SAMPLE/'Dockerfile').read_text())
    b.close()
print('failed:',failed)
