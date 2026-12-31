"""Leaving Banco in one window closes the others too, and what was typed there is on the disk.
A text that cannot be saved keeps one in: the file comes in sight, one is told, and there is a way
out."""
import re, shutil
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE=Path('/tmp/banco-e2e/ticketing-api'); SECOND=Path('/tmp/banco-e2e/second-project'); URL='http://localhost:8799/'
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
    # A text that cannot be saved keeps one in. Each case starts on a page just opened.
    p.on('dialog',lambda d: d.accept()); home=p.url
    p.add_init_script("for (const key of ['banco-bottom','banco-git-large','banco-left','banco-right']) try { localStorage.removeItem(key) } catch {}")  # no case inherits the windows of the one before
    refuse=('**/api/tasks/*/file/',lambda route: route.fulfill(status=409,json={'detail':'Permission denied'}) if route.request.method=='PUT' else route.continue_())
    def fresh(address,*routes):
        p.unroute_all(behavior='ignoreErrors'); p.set_viewport_size({'width':1440,'height':900}); [p.route(*each) for each in routes]
        p.goto('about:blank'); p.goto(address); p.locator('.menubar, #username').first.wait_for()
        if p.locator('#username').count(): p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('.primary'); p.locator('.menubar').wait_for(); p.goto('about:blank'); p.goto(address); p.locator('.menubar').wait_for()
    def entry(name): p.locator('.tree [role=treeitem]',has_text=name).first.dblclick(); p.locator('.file-tabs .on',has_text=name).wait_for()
    def write(text): entry('Dockerfile'); p.locator('.cm-line:visible').first.click(); p.keyboard.type(text)
    def view(window): p.click('.menubar [data-menu] >> text=Vista'); p.click(f'.menubar .menu >> text={window}')
    def leave(): p.click('.gear summary'); p.click('.gear >> text=Esci'); p.wait_for_timeout(3000)
    def shows(locator):
        try: expect(locator.first).to_be_visible(timeout=5000); return True
        except AssertionError: return False
    def in_sight():  # not only on the page: no window lies over it
        editor=p.locator('.editors .cm-content:visible')
        return editor.count()>0 and editor.first.evaluate('(e) => { const r = e.getBoundingClientRect(); return e.contains(document.elementFromPoint(r.x + r.width / 2, r.y + 8)); }')
    def held(): return p.locator('#username').count()==0 and shows(p.locator('.notice:visible',has_text='Non sei uscito: Dockerfile')) and in_sight() and p.locator('.file-tabs .on',has_text='Dockerfile').count()==1
    def left(): return shows(p.locator('#username'))
    def on_disk(folder,text): return text in (folder/'Dockerfile').read_text()

    fresh(home,refuse); write('# refused\n'); entry('manage.py'); view('Git'); p.locator('.editors').wait_for(state='hidden'); leave()
    check('from under the window of git, the file comes in front and one is told why', held())
    again=p.get_by_role('button',name='Riprova'); check('there is a way to try again',shows(again))
    fresh(home,refuse); write('# narrow\n'); p.wait_for_timeout(2500); p.set_viewport_size({'width':800,'height':900}); view('Progetto'); p.locator('.tree').wait_for(); leave()
    check('on a narrow screen too, whatever window is open', held())
    p.unroute_all(behavior='ignoreErrors'); again.click(); p.wait_for_timeout(3000); leave()
    check('saved, one leaves', left() and on_disk(SAMPLE,'# narrow'))

    broken=('**/api/tasks/*/file/',lambda route: route.fulfill(status=500,body='') if route.request.method=='PUT' else route.continue_())
    fresh(home,broken); write('# passing\n'); again.wait_for(); check('a passing failure of the server offers to try again, not to delete the text', p.get_by_role('button',name='Elimina il mio testo…').count()==0)
    p.unroute_all(behavior='ignoreErrors'); again.click(); p.wait_for_timeout(3000); leave(); check('once the server is well, the text is saved', left() and on_disk(SAMPLE,'# passing'))

    fresh(home,refuse); write('# for good\n'); p.wait_for_timeout(2500); drop=p.get_by_role('button',name='Elimina il mio testo…')
    check('a text refused for good can be deleted',shows(drop))
    if drop.count(): drop.click(); p.get_by_role('button',name='Elimina il mio testo',exact=True).click(); leave(); check('and then one leaves', left() and not on_disk(SAMPLE,'# for good'))

    shutil.copytree(SAMPLE,SECOND,symlinks=True)
    fresh(home,refuse); write('# elsewhere\n'); p.wait_for_timeout(2500); p.select_option('#project','add'); p.click('dialog summary'); p.fill('#path',str(SECOND)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); expect(p).not_to_have_url(home); p.locator('.tree [role=treeitem]').first.wait_for(); other=p.url; leave()
    check('a text that waits in another task takes one back there', held() and p.url==home)

    fresh(other,refuse); write('# gone\n'); entry('manage.py'); p.locator('.cm-line:visible').first.click(); p.keyboard.type('# gone too\n'); p.wait_for_timeout(2500); p.select_option('#project',label='ticketing-api'); expect(p).to_have_url(home)
    deleted=p.evaluate("(id) => fetch('/api/auth/').then((r) => r.json()).then((s) => fetch(`/api/tasks/${id}/`, { method: 'DELETE', headers: { 'X-CSRFToken': s.csrf } })).then((r) => r.status)", int(other.split('-')[-1]))
    check('another window deletes the task of a waiting text',deleted==204)
    check('the loss of every text is said at once', shows(p.locator('.notice:visible',has_text='Il testo che non avevi salvato in Dockerfile, manage.py è perso: il suo task è stato eliminato'))); leave()
    check('a text of a task that is no more does not keep one in', left())

    def checking(route): answer=route.fetch(); body=answer.json(); body['gate']['checks']['state']='running'; route.fulfill(response=answer,json=body)
    fresh(home,(re.compile(r'/api/tasks/\d+/$'),checking)); write('# during the checks\n'); leave()
    check('a text that waits for the checks keeps one in, and names its file', held())
    b.close()
print('failed:',failed)
