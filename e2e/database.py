"""The Database window never loses a value or a change: long cells, a window closed too early, the CSV."""
import os, pathlib, shutil, sqlite3, subprocess
from playwright.sync_api import sync_playwright, expect
URL=os.environ.get('E2E_URL','http://localhost:8799/'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); R=OUT/'databasedemo'; failed=[]
shutil.rmtree(R,ignore_errors=True); R.mkdir(parents=True); (R/'notes.md').write_text('# Notes\n')
for command in (['init','-q','-b','main'],['config','user.name','Dev'],['config','user.email','dev@example.com'],['add','-A'],['commit','-qm','chore: start']): subprocess.run(['git',*command],cwd=R,check=True)
LONG='a'*6000
with sqlite3.connect(R/'app.db') as db: db.execute('create table note (id integer primary key, body text, other text)'); db.executemany('insert into note values (?,?,?)',[(1,LONG,'one'),(2,'short','two')])
sqlite3.connect(R/'empty.db').execute('create table blank (id integer)')
def bodies():
    with sqlite3.connect(R/'app.db') as db: return dict(db.execute('select id, body from note'))
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({str(seen)[:120]})' if seen!='' else ''))
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.set_default_timeout(15000); expect.set_options(timeout=15000); p.on('pageerror',lambda e: check('PAGE '+str(e),False))
    p.context.add_cookies([{'name':'banco_language','value':'it','url':URL}]); p.goto(URL); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    def there(locator, seconds=4):
        try: expect(locator).to_be_visible(timeout=seconds*1000); return True
        except AssertionError: return False
    def show(): p.click('.menubar >> text=Vista'); p.locator('.menu [role=menuitem]',has_text='Database').click(); p.locator('.database').wait_for()
    def hide(): p.click('[aria-label="Nascondi Database"]'); expect(p.locator('.database')).to_have_count(0)
    def write(text): p.locator('.sql .cm-content').click(); p.keyboard.press('ControlOrMeta+a'); p.keyboard.insert_text(text)
    def run(text): write(text); p.click('.db-tools >> text=Esegui')
    query=lambda: p.locator('.sql .cm-content').inner_text(); pending=p.locator('.pending'); bad=p.locator('.notice.bad'); cell=lambda text: p.locator('.grid td',has_text=text).first
    show(); p.click('[aria-label="Aggiungi connessione"]'); p.fill('#db-name','Note'); p.select_option('#db-engine','sqlite'); p.fill('#db-database','app.db'); p.click('dialog >> text=Salva'); p.locator('.db-table').wait_for()
    # A cell longer than what is shown.
    p.locator('.db-table').hover(); p.locator('.db-table > .link').click(); cell('short').dblclick(); expect(p.locator('.sql')).to_contain_text("SET body = 'short'"); check('a short text becomes a query',True)
    cell('aaaa').dblclick(); p.wait_for_timeout(400); check('a text shown in part does not','aaaa' not in query(),query()); check('and the reason is said',there(bad.filter(has_text='più lungo'),1)); p.screenshot(path=OUT/'database-long.png')
    cell('one').dblclick(); p.wait_for_timeout(200); check('the other cells of its row do',"SET other = 'one'" in query(),query())
    # The rows on screen, and not what is being written now.
    def csv():
        with p.expect_download() as d: p.click('.db-tools >> text=CSV')
        return pathlib.Path(d.value.path()).read_text(encoding='utf-8-sig')
    pad='b'*400; run(f"select id, '{pad}' as pad from note"); expect(p.locator('.grid td',has_text='bbbb')).to_have_count(2); write("select 'x' as another"); got=csv(); check('the CSV has the rows on screen',got==f'id,pad\n1,{pad}\n2,{pad}\n',got)
    run("select 1 as a; select 2 as b"); expect(p.locator('.db-results section')).to_have_count(2); got=csv(); check('with several queries it has those of the last',got=='b\n2\n',got)
    p.click('[aria-label="Aggiungi connessione"]'); p.fill('#db-name','Vuoto'); p.select_option('#db-engine','sqlite'); p.fill('#db-database','empty.db'); p.click('dialog >> text=Salva'); expect(p.locator('dialog')).to_have_count(0)
    run("select body from note where id=2"); cell('short').wait_for(); p.select_option('#db-connection',label='Vuoto'); p.wait_for_timeout(500); got=csv(); check('and of the database they came from',got=='body\nshort\n',got); p.select_option('#db-connection',label='Note'); p.locator('.db-table').wait_for()
    # A change that waits outlives the window.
    p.click('#db-write'); expect(p.locator('#db-write')).to_be_checked(); run("update note set body='kept' where id=2"); expect(pending).to_be_visible(); hide(); show(); check('a change that waits is there again',there(pending)); p.screenshot(path=OUT/'database-waits.png')
    if pending.count(): p.click('text=Salva nel database'); expect(pending).to_have_count(0)
    check('and can be saved',bodies()[2]=='kept',bodies()[2]); hide(); show(); p.wait_for_timeout(500); check('once saved it is not asked again',not pending.count())
    run("update note set body='lost' where id=2"); there(pending); p.reload(); p.locator('.menubar').wait_for(); (p.locator('.database').count() or show()); check('it is there also after the page is read again',there(pending))
    if pending.count(): p.click('.pending button:has-text("Annulla")'); expect(pending).to_have_count(0)
    run("update note set body='later' where id=2"); check('once discarded another one can start',there(pending)); hide()
    # The server is slow to answer: the change is still there to be saved.
    p.route('**/databases/',lambda route: route.abort() if (route.request.post_data_json or {}).get('action')=='commit' else route.continue_()) ; show()
    if there(pending): p.click('text=Salva nel database'); bad.wait_for()
    check('a server that does not answer does not take the buttons away',there(pending,1)); p.unroute('**/databases/')
    if pending.count(): p.click('text=Salva nel database'); expect(pending).to_have_count(0)
    check('and the change can still be saved',bodies()[2]=='later',bodies()[2])
    b.close()
print('failed:',failed)
