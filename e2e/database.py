"""The Database window never loses a value or a change: long cells, a window closed too early, the CSV."""
import os, pathlib, shutil, sqlite3, subprocess
from playwright.sync_api import sync_playwright, expect
URL=os.environ.get('E2E_URL','http://localhost:8799/'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); R=OUT/'databasedemo'; failed=[]
shutil.rmtree(R,ignore_errors=True); R.mkdir(parents=True); (R/'notes.md').write_text('# Notes\n')
for command in (['init','-q','-b','main'],['config','user.name','Dev'],['config','user.email','dev@example.com'],['add','-A'],['commit','-qm','chore: start']): subprocess.run(['git',*command],cwd=R,check=True)
LONG='a'*6000
with sqlite3.connect(R/'app.db') as db: db.execute('create table note (id integer primary key, body text, other text)'); db.executemany('insert into note values (?,?,?)',[(1,LONG,'one'),(2,'short','two')]); db.execute('create table many (id integer primary key)'); db.executemany('insert into many values (?)',[(n,) for n in range(450)])
sqlite3.connect(R/'empty.db').execute('create table blank (id integer)')
def bodies():
    with sqlite3.connect(R/'app.db') as db: return dict(db.execute('select id, body from note'))
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({str(seen)[:120]})' if seen!='' else ''))
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); c=b.new_context(viewport={'width':1440,'height':900}); p=c.new_page(); p.set_default_timeout(15000); expect.set_options(timeout=15000); p.on('pageerror',lambda e: check('PAGE '+str(e),False))
    p.context.add_cookies([{'name':'banco_language','value':'it','url':URL}]); p.goto(URL); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    def there(locator, seconds=4):
        try: expect(locator).to_be_visible(timeout=seconds*1000); return True
        except AssertionError: return False
    def show(): p.click('.menubar >> text=Vista'); p.locator('.menu [role=menuitem]',has_text='Database').click(); p.locator('.database').wait_for()
    def hide(): p.click('[aria-label="Nascondi Database"]'); expect(p.locator('.database')).to_have_count(0)
    def write(text): p.locator('.sql .cm-content').click(); p.keyboard.press('ControlOrMeta+a'); p.keyboard.insert_text(text)
    def run(text): write(text); p.click('.db-tools >> text=Esegui')
    def rows(table): p.locator('.db-table',has=p.locator('summary',has_text=table)).hover(); p.locator('.db-table',has=p.locator('summary',has_text=table)).locator('> .link').click()
    def add(name, file): p.click('[aria-label="Aggiungi connessione"]'); p.fill('#db-name',name); p.select_option('#db-engine','sqlite'); p.fill('#db-database',file); p.click('dialog >> text=Salva'); expect(p.locator('dialog')).to_have_count(0)
    query=lambda: p.locator('.sql .cm-content').inner_text(); pending=p.locator('.pending'); bad=p.locator('.notice.bad'); cell=lambda text: p.locator('.grid td',has_text=text).first
    show(); add('Note','app.db'); p.locator('.db-table').first.wait_for()
    # A cell longer than what is shown.
    rows('note'); cell('short').dblclick(); expect(p.locator('.sql')).to_contain_text("SET body = 'short'"); check('a short text becomes a query',True)
    cell('aaaa').dblclick(); p.wait_for_timeout(400); check('a text shown in part does not','aaaa' not in query(),query()); check('and the reason is said',there(bad.filter(has_text='troppo lungo'),1)); p.screenshot(path=OUT/'database-long.png')
    cell('one').dblclick(); p.wait_for_timeout(200); check('the other cells of its row do',"SET other = 'one'" in query(),query())
    # The rows on screen, and not what is being written now.
    def csv():
        with p.expect_download() as d: p.click('.db-tools >> text=CSV')
        return pathlib.Path(d.value.path()).read_text(encoding='utf-8-sig')
    pad='b'*400; run(f"select id, '{pad}' as pad from note"); expect(p.locator('.grid td',has_text='bbbb')).to_have_count(2); write("select 'x' as another"); got=csv(); check('the CSV has the rows on screen',got==f'id,pad\n1,{pad}\n2,{pad}\n',got)
    run("select 1 as a; select 2 as b"); expect(p.locator('.db-results section')).to_have_count(2); got=csv(); check('with several queries it has those of the last',got=='b\n2\n',got)
    rows('many'); cell('199').wait_for(); run('select * from missing'); bad.wait_for(); got=csv(); check('those of a table are all there, also after a query that fails',len(got.split())==451,len(got.split()))
    p.route('**/databases/',lambda route: route.fulfill(status=409,json={'detail':'No.'}) if (route.request.post_data_json or {}).get('action')=='table' else route.continue_())
    rows('note'); p.wait_for_timeout(500); cell('199').dblclick(); expect(p.locator('.sql')).to_contain_text('UPDATE many'); check('a table that cannot be read does not lend its name to these rows','UPDATE many' in query()); p.unroute('**/databases/')
    add('Vuoto','empty.db'); p.select_option('#db-connection',label='Vuoto'); p.locator('.db-table',has_text='blank').wait_for(); check('another connection does not keep these rows',not p.locator('.grid').count()); p.select_option('#db-connection',label='Note'); p.locator('.db-table',has_text='note').wait_for()
    # A change that waits outlives the window.
    p.click('#db-write'); expect(p.locator('#db-write')).to_be_checked(); run("update note set body='kept' where id=2"); expect(pending).to_be_visible(); check('and has no CSV: it would not have it',p.locator('.db-tools >> text=CSV').count()==0 or p.locator('.db-tools >> text=CSV').is_disabled()); hide(); show(); check('a change that waits is there again',there(pending)); p.screenshot(path=OUT/'database-waits.png')
    if pending.count(): p.click('text=Salva nel database'); expect(pending).to_have_count(0)
    check('and can be saved',bodies()[2]=='kept',bodies()[2]); hide(); show(); p.wait_for_timeout(500); check('once saved it is not asked again',not pending.count())
    run("update note set body='lost' where id=2"); there(pending); p.reload(); p.locator('.menubar').wait_for(); (p.locator('.database').count() or show()); check('it is there also after the page is read again',there(pending))
    if pending.count(): p.click('.pending button:has-text("Annulla")'); expect(pending).to_have_count(0)
    run("update note set body='later' where id=2"); check('once discarded another one can start',there(pending)); hide()
    # The server is slow to answer: the change is still there to be saved.
    p.route('**/databases/',lambda route: route.abort() if (route.request.post_data_json or {}).get('action')=='commit' else route.continue_()); show(); p.locator('.db-table').first.wait_for()  # the end of their reading clears the message on screen
    if there(pending): p.click('text=Salva nel database'); bad.wait_for()
    check('a server that does not answer does not take the buttons away',there(pending,1)); p.unroute('**/databases/')
    if pending.count(): p.click('text=Salva nel database'); expect(pending).to_have_count(0)
    check('and the change can still be saved',bodies()[2]=='later',bodies()[2])
    # The window is closed while the query runs, and another one is open when it ends.
    held=[]
    def hold(route):
        if 'slow' in str((route.request.post_data_json or {}).get('sql','')): held.append((route,route.fetch()))
        else: route.continue_()
    p.route('**/databases/',hold); run("update note set body='slow' where id=2")
    for _ in range(50): held or p.wait_for_timeout(100)
    hide(); show(); p.locator('.db-table').first.wait_for(); check('nothing waits before the answer',not pending.count()); route,answer=held[0]; route.fulfill(response=answer); check('a change that ends after the window was closed is there',there(pending)); p.unroute('**/databases/')
    q=c.new_page(); q.goto(p.url); q.locator('.menubar').wait_for(); q.wait_for_timeout(800)
    if not q.locator('.database').count(): q.click('.menubar >> text=Vista'); q.locator('.menu [role=menuitem]',has_text='Database').click()
    check('another tab asks for it too',there(q.locator('.pending'))); p.click('text=Salva nel database'); expect(pending).to_have_count(0); check('until the first one has saved it',bodies()[2]=='slow' and not there(q.locator('.pending'),1)); q.close()
    # Whoever saves without an answer is not told that it was undone.
    lost=lambda route: (route.fetch(),route.abort()) if (route.request.post_data_json or {}).get('action')=='commit' else route.continue_()
    run("update note set body='saved' where id=2"); expect(pending).to_be_visible(); p.route('**/databases/',lost); p.click('text=Salva nel database'); p.wait_for_timeout(1000); p.unroute('**/databases/'); check('it is in the database',bodies()[2]=='saved'); p.click('text=Salva nel database')
    check('a change that may be saved is said so',there(bad.filter(has_text='può essere stata salvata'))); check('and another one can start',not pending.count())
    # What the server has already given up is not asked.
    p.evaluate("() => { const key = Object.keys(localStorage).find((name) => name.startsWith('banco-db-pending-')); localStorage.setItem(key, `gone ${Date.now() - 1}`); }"); hide(); show(); p.wait_for_timeout(500); check('a change that is over is not asked',not pending.count())
    p.evaluate("() => { const key = Object.keys(localStorage).find((name) => name.startsWith('banco-db-pending-')); localStorage.setItem(key, `gone ${Date.now() + 60000}`); }"); hide(); show(); p.locator('.db-table').first.wait_for(); expect(pending).to_be_visible(); p.click('text=Salva nel database'); check('one that the server does not know goes away with its reason',there(bad.filter(has_text='non è più aperta')) and not pending.count())
    # The connection is changed under its rows.
    run('select body from note where id=2'); cell('saved').wait_for(); p.click('.db-state >> text=Modifica'); p.fill('#db-database','empty.db'); p.click('dialog >> text=Salva'); p.locator('.db-table',has_text='blank').wait_for(); check('a connection that leads elsewhere does not keep its rows',not p.locator('.grid').count()); check('and reads only',not p.locator('#db-write').is_checked())
    b.close()
print('failed:',failed)
