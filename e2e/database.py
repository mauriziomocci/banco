"""The Database window never loses a value or a change: long cells, a window closed too early, the CSV."""
import json, os, pathlib, shutil, sqlite3, subprocess
from playwright.sync_api import sync_playwright, expect
from measure import LEFT, RING_CONTRAST
URL=os.environ.get('E2E_URL','http://localhost:8799/'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); R=OUT/'databasedemo'; failed=[]; AXE=pathlib.Path(os.environ['AXE']).read_text() if 'AXE' in os.environ else ''
shutil.rmtree(R,ignore_errors=True); R.mkdir(parents=True); (R/'notes.md').write_text('# Notes\n')
for command in (['init','-q','-b','main'],['config','user.name','Dev'],['config','user.email','dev@example.com'],['add','-A'],['commit','-qm','chore: start']): subprocess.run(['git',*command],cwd=R,check=True)
LONG='a'*6000
with sqlite3.connect(R/'app.db') as db: db.execute('create table note (id integer primary key, body text, other text)'); db.executemany('insert into note values (?,?,?)',[(1,LONG,'one'),(2,'short','two')]); db.execute('create table many (id integer primary key)'); db.executemany('insert into many values (?)',[(n,) for n in range(450)])
sqlite3.connect(R/'empty.db').execute('create table blank (id integer)')
if not AXE: print('axe is not measured: AXE is not set')
def blanks():
    with sqlite3.connect(R/'empty.db') as db: return db.execute('select count(*) from blank').fetchone()[0]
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
    def write(text): p.locator('.sql .cm-content').click(position={'x':5,'y':5}); p.keyboard.press('ControlOrMeta+a'); p.keyboard.insert_text(text)  # The middle of a long query is out of sight.
    def run(text): write(text); p.click('.db-tools >> text=Esegui')
    def rows(table): p.locator('.db-table',has=p.locator('summary',has_text=table)).hover(); p.locator('.db-table',has=p.locator('summary',has_text=table)).locator('> .link').click()
    def add(name, file): p.click('[aria-label="Aggiungi connessione"]'); p.fill('#db-name',name); p.select_option('#db-engine','sqlite'); p.fill('#db-database',file); p.click('dialog >> text=Salva'); expect(p.locator('dialog')).to_have_count(0)
    query=lambda: p.locator('.sql .cm-content').inner_text(); pending=p.locator('.pending'); bad=p.locator('.notice.bad'); cell=lambda text: p.locator('.grid td',has_text=text).first
    def look(name):  # A narrow page keeps one window: the conversation gives way.
        p.locator('[aria-label="Nascondi Conversazione"]').click()
        for theme in ('light','dark'):
            p.emulate_media(color_scheme=theme)
            for width in (320,375,768,1024,1280,1440):
                p.set_viewport_size({'width':width,'height':900}); p.wait_for_timeout(200); expect(p.locator('.database')).to_be_visible(); p.screenshot(path=OUT/f'database-{name}-{theme}-{width}.png')
                wide=p.evaluate("() => { const box = document.querySelector('.database'); return Math.max(box.scrollWidth - box.clientWidth, box.getBoundingClientRect().right - innerWidth); }"); cut=p.evaluate("() => [...document.querySelectorAll('.notice button')].filter((item) => { const box = item.getBoundingClientRect(); return box.width && (box.right > innerWidth + 1 || box.left < 0); }).length")
                if wide>0 or cut: check(f'{name}, {theme}, {width}: everything is in the window',False,(wide,cut))
                if AXE: p.evaluate(AXE); bad_rules=p.evaluate("() => axe.run('.database, .notice', { runOnly: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa'] }).then((found) => found.violations.map((item) => `${item.id}: ${item.nodes.map((node) => node.target).join(' ')}`))"); bad_rules and check(f'{name}, {theme}, {width}: axe',False,bad_rules)
        p.emulate_media(color_scheme='light'); p.set_viewport_size({'width':1440,'height':900}); p.locator('.bar [aria-label^="Conversazione"]').click(); p.wait_for_timeout(300); check(f'{name}: looked at in light and dark, from 320 to 1440',True)
    show(); add('Note','app.db'); p.locator('.db-table').first.wait_for()
    # A cell longer than what is shown.
    rows('note'); cell('short').dblclick(); expect(p.locator('.sql')).to_contain_text("SET body = 'short'"); check('a short text becomes a query',True)
    cell('aaaa').dblclick(); p.wait_for_timeout(400); check('a text shown in part does not','aaaa' not in query(),query()); check('and the reason is said',there(bad.filter(has_text='troppo lungo'),1)); look('long')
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
    # Another tab turned writing on: this one does not know it, and the server has its change all the same.
    q=c.new_page(); q.goto(p.url); q.locator('.menubar').wait_for(); q.wait_for_timeout(800)
    if not q.locator('.database').count(): q.click('.menubar >> text=Vista'); q.locator('.menu [role=menuitem]',has_text='Database').click()
    q.locator('.db-table',has_text='note').wait_for(); p.click('#db-write'); expect(p.locator('#db-write')).to_be_checked()
    q.locator('.sql .cm-content').click(); q.keyboard.press('ControlOrMeta+a'); q.keyboard.insert_text("update note set body='unseen' where id=2"); q.click('.db-tools >> text=Esegui'); check('a tab that believes it only reads asks for its change too',there(q.locator('.pending')) and not q.locator('#db-write').is_checked())
    if q.locator('.pending').count(): q.click('.pending button:has-text("Annulla")'); expect(q.locator('.pending')).to_have_count(0)
    check('and can discard it',bodies()[2]=='short',bodies()[2]); q.close()
    # A change that waits outlives the window.
    run("update note set body='kept' where id=2 returning *"); expect(pending).to_be_visible(); cell('kept').wait_for(); check('its rows have no CSV: it would have those of before',p.locator('.db-tools >> text=CSV').is_disabled()); hide(); show(); check('a change that waits is there again',there(pending))
    if pending.count(): p.click('.pending .primary'); expect(pending).to_have_count(0)
    check('and can be saved',bodies()[2]=='kept',bodies()[2]); hide(); show(); p.wait_for_timeout(500); check('once saved it is not asked again',not pending.count())
    run("update note set body='lost' where id=2"); there(pending); p.reload(); p.locator('.menubar').wait_for(); (p.locator('.database').count() or show()); check('it is there also after the page is read again',there(pending))
    if pending.count(): p.click('.pending button:has-text("Annulla")'); expect(pending).to_have_count(0)
    # The server may give the query another name, when the one sent is taken: that is the one to answer with.
    real,said=[],[]
    def renamed(route):
        body=route.request.post_data_json or {}
        if body.get('action')=='run': answer=route.fetch(); real.append(answer.json()['pending']); return route.fulfill(response=answer,json=answer.json()|{'pending':'another'})
        if 'token' in body and real: said.append(body['token']); return route.continue_(post_data=json.dumps(body|{'token':real[0]}))
        route.continue_()
    p.route('**/databases/',renamed); run("update note set body='named' where id=2"); expect(pending).to_be_visible(); p.click('.pending button:has-text("Annulla")'); expect(pending).to_have_count(0); p.unroute('**/databases/')
    check('a change is answered with the name the server gave it',said==['another'],said)
    run("update note set body='later' where id=2"); check('once discarded another one can start',there(pending)); hide()
    # The server is slow to answer: the change is still there to be saved.
    p.route('**/databases/',lambda route: route.abort() if (route.request.post_data_json or {}).get('action')=='commit' else route.continue_()); show()
    if there(pending): p.click('.pending .primary'); bad.wait_for()
    check('a server that does not answer does not take the buttons away',there(pending,1)); p.unroute('**/databases/')
    if pending.count(): p.click('.pending .primary'); expect(pending).to_have_count(0)
    check('and the change can still be saved',bodies()[2]=='later',bodies()[2])
    # The window is closed while the query runs, and another one is open when it ends.
    held=[]
    def hold(name, value):  # The server does it, the answer waits.
        held.clear()
        def keep(route):
            if value in str((route.request.post_data_json or {}).get(name,'')) and not held: held.append((route,route.fetch()))
            else: route.fallback()
        p.route('**/databases/',keep)
    def held_one():
        for _ in range(100): held or p.wait_for_timeout(100)
        return held[0]
    hold('sql','slow'); run("update note set body='slow' where id=2"); held_one()
    hide(); show(); p.locator('.db-table').first.wait_for(); check('nothing waits before the answer',not pending.count()); route,answer=held_one(); route.fulfill(response=answer); check('a change that ends after the window was closed is there',there(pending)); p.unroute('**/databases/')
    q=c.new_page(); q.goto(p.url); q.locator('.menubar').wait_for(); q.wait_for_timeout(800)
    if not q.locator('.database').count(): q.click('.menubar >> text=Vista'); q.locator('.menu [role=menuitem]',has_text='Database').click()
    check('another tab asks for it too',there(q.locator('.pending'))); p.click('.pending .primary'); expect(pending).to_have_count(0); check('until the first one has saved it',bodies()[2]=='slow' and not there(q.locator('.pending'),1)); q.close()
    # Whoever saves without an answer is not told that it was undone.
    lost=lambda route: (route.fetch(),route.abort()) if (route.request.post_data_json or {}).get('action')=='commit' else route.continue_()
    run("update note set body='saved' where id=2"); expect(pending).to_be_visible(); p.route('**/databases/',lost); p.click('.pending .primary'); p.wait_for_timeout(1000); p.unroute('**/databases/'); check('it is in the database',bodies()[2]=='saved'); check('and the notice does not say that it is not',there(pending.filter(has_text='può essere già stata salvata'),1) and not pending.filter(has_text='si annullano da sole').count(),pending.all_inner_texts()); p.click('.pending .primary')
    check('a change that may be saved is said so',there(bad.filter(has_text='può essere stata salvata'))); check('and another one can start',not pending.count())
    run("update note set body='gone' where id=2"); expect(pending).to_be_visible(); hold('action','commit'); p.click('.pending .primary'); held_one(); check('a change is saved while the page goes away',bodies()[2]=='gone')
    p.reload(); p.unroute('**/databases/'); p.locator('.menubar').wait_for(); (p.locator('.database').count() or show()); expect(pending).to_be_visible(); p.click('.pending .primary'); check('and the page that comes back says that it may be saved',there(bad.filter(has_text='può essere stata salvata')) and not pending.count())
    # The storage of the browser is full: the change waits all the same, also after the window is closed.
    p.evaluate("() => { Storage.prototype.setItem = () => { throw new DOMException('full', 'QuotaExceededError'); }; }"); run("update note set body='full' where id=2"); check('without room the change can be saved',there(pending) and 'full' in pending.inner_text()); hide(); show(); check('also after the window is closed',there(pending))
    if pending.count(): p.click('.pending .primary'); expect(pending).to_have_count(0)
    check('and it is',bodies()[2]=='full',bodies()[2]); run("update note set body='undone' where id=2"); there(pending) and p.click('.pending button:has-text("Annulla")'); expect(pending).to_have_count(0); check('or it is discarded',bodies()[2]=='full',bodies()[2])
    p.reload(); p.locator('.menubar').wait_for(); (p.locator('.database').count() or show()); p.locator('.db-table').first.wait_for(); run("update note set body='gone' where id in (2"+',2'*3000+')'); expect(pending).to_be_visible(); size=p.evaluate("() => Math.max(...Object.keys(localStorage).filter((key) => key.startsWith('banco-db-changes')).map((key) => localStorage.getItem(key).length))"); check('of the query only what is shown is kept',size<5400,size); p.click('.pending .primary'); expect(pending).to_have_count(0)
    # The page is read again while the query runs: its change is in the hands of the server, and must not stay there.
    def again(): p.reload(); p.locator('.menubar').wait_for(); (p.locator('.database').count() or show()); p.locator('.db-table').first.wait_for()
    slow=lambda name: f"update note set body='{name}' where id=2; with recursive c(n) as (select 1 union all select n+1 from c where n<12000000) select max(n) from c; update note set other='{name}' where id=2"
    run(slow('cut')); p.wait_for_timeout(500); again(); check('a query whose page went away is there',there(pending) and 'cut' in pending.inner_text(),pending.all_inner_texts()); check('and it is said that no answer came',there(pending.filter(has_text='Nessuna risposta'),1)); look('cut')
    if pending.count(): p.click('.pending .primary'); expect(pending).to_have_count(0)
    check('it can be saved, also while it runs',bodies()[2]=='cut',bodies()[2])
    run(slow('stop')); p.wait_for_timeout(500); again()
    if there(pending): p.click('.pending button:has-text("Annulla")'); expect(pending).to_have_count(0)
    run("update note set body='free' where id=2"); check('or discarded, and the database is free',there(pending),bad.all_inner_texts()); pending.count() and p.click('.pending button:has-text("Annulla")'); expect(pending).to_have_count(0); check('with nothing changed',bodies()[2]=='cut',bodies()[2])
    p.route('**/databases/',lambda route: (route.fetch(),route.abort()) if (route.request.post_data_json or {}).get('action')=='run' else route.continue_()); run("update note set body='gone' where id=2"); check('so it is when the answer is lost on the way',there(pending)); p.unroute('**/databases/')
    if pending.count(): p.click('.pending .primary'); expect(pending).to_have_count(0)
    check('a change that is saved is said',there(p.locator('.notice',has_text='Modifiche salvate'),1)); check('and does not take the place of what went wrong elsewhere',there(bad.filter(has_text='non risponde'),1)); look('both')
    run('select * from missing'); bad.filter(has_text='missing').wait_for(); check('a query that fails leaves nothing that waits',not pending.count()); hide(); show(); p.wait_for_timeout(300); check('neither later',not pending.count())
    # After its 5 minutes the notice goes away by itself, and says so.
    soon=lambda left: p.evaluate("(left) => { const key = Object.keys(localStorage).find((name) => name.startsWith('banco-db-changes-')); localStorage.setItem(key, JSON.stringify(JSON.parse(localStorage.getItem(key)).map((change) => ({ ...change, until: Date.now() + left })))); }",left)
    run("update note set body='late' where id=2"); expect(pending).to_be_visible(); hide(); soon(3000); show(); check('before its time it is asked',there(pending,1)); p.wait_for_timeout(4000); check('after its time it is not',not pending.count(),pending.all_inner_texts()); check('and that is said',there(p.locator('.notice',has_text='Modifiche annullate'),1)); check('and true',bodies()[2]=='gone',bodies()[2])
    pending.count() and p.click('.pending button:has-text("Annulla")'); expect(pending).to_have_count(0)
    # With the conversation closed nothing sticks out of the page.
    for width in (1024,1280,1440): p.set_viewport_size({'width':width,'height':900}); p.locator('[aria-label="Nascondi Conversazione"]').click(); p.wait_for_timeout(200); wide=p.evaluate("() => { const page = document.scrollingElement; return [page.scrollWidth - page.clientWidth, page.scrollHeight - page.clientHeight]; }"); check(f'{width}: the page does not scroll',wide==[0,0],wide); p.locator('.bar [aria-label^="Conversazione"]').click()
    p.set_viewport_size({'width':1440,'height':900}); bad.count() and bad.locator('button').click()
    # Two changes at once, on two databases: each has its own buttons.
    hold('sql','first'); run("update note set body='first' where id=2"); held_one(); hide(); show(); p.select_option('#db-connection',label='Vuoto'); p.locator('.db-table',has_text='blank').wait_for(); p.click('#db-write'); expect(p.locator('#db-write')).to_be_checked()
    run('insert into blank values (1)'); expect(pending).to_have_count(1); route,answer=held_one(); route.fulfill(response=answer); expect(pending).to_have_count(2); p.unroute('**/databases/'); check('two changes wait, each with its query','blank' in pending.nth(0).inner_text() and 'first' in pending.nth(1).inner_text(),pending.all_inner_texts()); look('two')
    pending.filter(has_text='blank').locator('.primary').click(); expect(pending).to_have_count(1); check('saving one leaves the other',(blanks(),bodies()[2])==(1,'gone') and 'first' in pending.inner_text(),(blanks(),bodies()[2]))
    pending.locator('button:not(.primary)').click(); expect(pending).to_have_count(0); check('which can be discarded',bodies()[2]=='gone'); p.select_option('#db-connection',label='Note'); p.locator('.db-table',has_text='note').wait_for()
    # Reading the tables has nothing to say: it does not take away what went wrong.
    run("update note set body='x' where id=2"); expect(pending).to_be_visible(); hold('action','schema'); p.click('[aria-label="Aggiorna lo schema"]'); held_one()
    p.route('**/databases/',lambda route: route.fulfill(status=409,json={'detail':'Refused.'}) if (route.request.post_data_json or {}).get('action')=='commit' else route.fallback()); p.click('.pending .primary'); bad.filter(has_text='Refused.').wait_for(); route,answer=held_one(); route.fulfill(response=answer); expect(p.locator('#db-connection')).to_be_enabled(); p.wait_for_timeout(300); check('a failed save is still said when the tables are read',there(bad.filter(has_text='Refused.'),1)); p.unroute('**/databases/')
    run('select * from missing'); expect(bad.filter(has_text='missing')).to_be_visible(); run('select 1 as fine'); cell('1').wait_for(); expect(bad).to_have_count(0); check('a query that works takes away the failure of the one before',True)
    # What is written in the condition while the rows arrive stays.
    rows('many'); cell('199').wait_for(); where=p.locator('#db-where'); hold('where','id > 9'); where.fill('id > 9'); where.press('Enter'); held_one(); where.fill('id > 99'); route,answer=held_one(); route.fulfill(response=answer); expect(p.locator('.grid td').first).to_have_text('10'); check('the condition being written stays',where.input_value()=='id > 99',where.input_value()); p.unroute('**/databases/')
    p.click('.db-tools >> text=Successive'); expect(p.locator('.grid td').first).to_have_text('210'); check('the next page is that of the rows on screen',where.input_value()=='id > 99'); where.press('Enter'); expect(p.locator('.grid td').first).to_have_text('100'); rows('many'); expect(p.locator('.grid td').first).to_have_text('0'); check('a table opened again has no condition',where.input_value()=='',where.input_value())
    # What the server has already given up is not asked.
    stale=lambda left: p.evaluate("(left) => { const key = Object.keys(localStorage).find((name) => name.startsWith('banco-db-changes-')); localStorage.setItem(key, JSON.stringify([{ token: 'gone', query: 'select 1', until: Date.now() + left }])); }",left)
    stale(-1); hide(); show(); p.wait_for_timeout(500); check('a change that is over is not asked',not pending.count())
    stale(60000); hide(); show(); expect(pending).to_be_visible(); p.click('.pending .primary'); check('one that the server does not know goes away with its reason',there(bad.filter(has_text='non è più aperta')) and not pending.count())
    # What waits to be saved is in sight whatever the window is, and stays there while the rest scrolls.
    WHOLE="""(e) => { const r = e.getBoundingClientRect(), at = (x, y) => document.elementFromPoint(x, y), out = [];
        if (r.top < 0 || r.left < 0 || r.bottom > innerHeight || r.right > innerWidth) out.push(`from ${Math.round(r.top)} to ${Math.round(r.bottom)} of ${innerHeight}`);
        for (const [x, y] of [[r.left + 3, r.top + 3], [r.right - 3, r.top + 3], [r.left + 3, r.bottom - 3], [r.right - 3, r.bottom - 3]]) if (!e.contains(at(x, y))) out.push(`covered at ${Math.round(x)}, ${Math.round(y)}`);
        for (const b of e.querySelectorAll('button')) { const s = b.getBoundingClientRect(); if (![s.top + 2, s.top + s.height / 2, s.bottom - 2].every((y) => b.contains(at(s.left + s.width / 2, y)))) out.push('cannot be pressed: ' + b.textContent); }
        if (new Set([...e.querySelectorAll('button')].map((b) => Math.round(b.getBoundingClientRect().top))).size > 1) out.push('one button is under the other');
        return out; }"""
    def whole(page, index=0): return page.locator('.pending').nth(index).evaluate(WHOLE)
    def scrolled(page, to): page.evaluate("(to) => { const box = document.querySelector('.database'); box.scrollTop = to ? box.scrollHeight : 0; }",to); page.wait_for_timeout(100)
    def alone(page):  # As in look: a narrow page keeps one window.
        page.locator('[aria-label="Nascondi Conversazione"]').count() and page.locator('[aria-label="Nascondi Conversazione"]').click()
    hand=b.new_context(viewport={'width':375,'height':667},has_touch=True,is_mobile=True,storage_state=c.storage_state()).new_page(); hand.set_default_timeout(15000)
    def everywhere(name, most=1.0):
        """`most` is the part of the page that what waits may take."""
        for page,sizes in ((p,((720,450),(640,400),(1280,800))),(hand,((375,667),(320,700),(320,568)))):
            if page is hand:
                kept=p.evaluate("() => Object.entries(localStorage)"); hand.goto(URL); hand.evaluate("(all) => { localStorage.clear(); all.forEach(([key, value]) => localStorage.setItem(key, value)); }",kept); hand.goto(p.url); hand.reload(); hand.locator('.menubar, .bar').first.wait_for(); hand.locator('.pending, .database, .talk').first.wait_for()
                if not hand.locator('.database').count(): hand.click('[aria-label="Altre finestre"]'); hand.locator('.menu').get_by_role('menuitem',name='Database',exact=True).click()
                hand.locator('.pending').first.wait_for()
            else: alone(p)
            for width,height in sizes:
                page.set_viewport_size({'width':width,'height':height}); page.wait_for_timeout(250); seen=[]
                for to in (0,1): scrolled(page,to); seen+=whole(page)
                check(f'{name}, {width}x{height}: it is all in sight, with its buttons',not seen,seen)
                part=page.locator('.pending').first.evaluate('(e) => e.getBoundingClientRect().height / innerHeight'); check(f'{name}, {width}x{height}: and leaves room for the rest',part<=most,round(part,2))
                if AXE: page.evaluate(AXE); rules=page.evaluate("() => axe.run('.window[aria-label=Database]', { runOnly: ['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa'] }).then((found) => found.violations.map((item) => `${item.id}: ${item.nodes[0].html.slice(0, 120)}`))"); check(f'{name}, {width}x{height}: axe',not rules,rules)
                for theme in ('light','dark'): page.emulate_media(color_scheme=theme); page.wait_for_timeout(100); page.screenshot(path=OUT/f'waiting-{name.replace(" ","-")}-{width}x{height}-{theme}.png')
                page.emulate_media(color_scheme='light')
        p.set_viewport_size({'width':1440,'height':900}); p.locator('.bar [aria-label^="Conversazione"]').click(); p.wait_for_timeout(300)
    discard=pending.get_by_role('button',name='Annulla'); on=lambda where: where.evaluate('(e) => e === document.activeElement')
    # A database of its own: the refusal invented above has left the other one locked.
    with sqlite3.connect(R/'third.db') as db: db.execute('create table note (id integer primary key, body text)'); db.execute("insert into note values (2,'short')")
    add('Terzo','third.db'); p.select_option('#db-connection',label='Terzo'); p.locator('.db-table',has_text='note').wait_for(); p.click('#db-write'); expect(p.locator('#db-write')).to_be_checked(); bad.count() and bad.locator('button').click()
    run("update note set body='seen' where id=2"); expect(pending).to_be_visible(); everywhere('a change',.4)
    check('who does not see it is told',pending.get_attribute('role')=='alert',pending.get_attribute('role'))
    # From the keyboard: the button that is pressed keeps it until the change is closed, then nothing that can be pressed twice by mistake has it.
    hold('action','rollback'); discard.focus(); p.keyboard.press('Enter'); route,answer=held_one(); p.wait_for_timeout(200); check('while it is discarded the keyboard is still there',on(discard),p.evaluate('document.activeElement.outerHTML.slice(0, 80)')); p.keyboard.press('Enter'); p.wait_for_timeout(200)
    for theme in ('dark','light'):
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(150); p.screenshot(path=OUT/f'closing-{theme}.png')
        for button in (pending.locator('.primary'),discard): button.focus(); ring=button.evaluate(RING_CONTRAST); check(f'{theme}, {button.inner_text()}: while it waits the ring of the keyboard does not fade',ring>=3,ring)
        faded=[discard.evaluate(LEFT),pending.locator('.primary').evaluate(LEFT,'backgroundColor')]; check(f'{theme}: and the two buttons do',faded==[.45,.45],faded)
    route.fulfill(response=answer); expect(pending).to_have_count(0); p.unroute('**/databases/'); p.wait_for_timeout(200); data=p.locator('.db-results'); check('discarded: the keyboard is on the data',on(data),p.evaluate('document.activeElement.outerHTML.slice(0, 80)')); check('and pressing twice is not a second command',not p.locator('.notice',has_text='non è partito').count(),p.locator('.notice').all_inner_texts())
    stale(2500); hide(); show(); expect(pending).to_be_visible(); discard.focus(); expect(pending).to_have_count(0); p.wait_for_timeout(200); check('its time ends under the keyboard: the same',on(data),p.evaluate('document.activeElement.outerHTML.slice(0, 80)')); bad.count() and bad.locator('button').click()
    stale(2500); hide(); show(); expect(pending).to_be_visible(); field=p.locator('#db-filter'); field.focus(); expect(pending).to_have_count(0); p.wait_for_timeout(200); check('whoever is writing elsewhere goes on',on(field)); bad.count() and bad.locator('button').click()
    stale(2500); hide(); show(); expect(pending).to_be_visible(); p.evaluate('document.activeElement.blur()'); expect(pending).to_have_count(0); p.wait_for_timeout(200); check('nor is the keyboard taken from who does not use it',on(p.locator('body')),p.evaluate('document.activeElement.outerHTML.slice(0, 80)')); bad.count() and bad.locator('button').click()
    # The query is there to be read before it is saved: all of it, or it is said how much is missing.
    ids=','.join(str(1000+n) for n in range(600)); run(f"update note set body='long' where id in (2,{ids},7777)"); expect(pending).to_be_visible(); check('a long query is all there',f'{ids},7777)' in pending.inner_text(),pending.inner_text()[-60:]); everywhere('a long query',.5)
    text=pending.locator('code'); check('its end can be reached from the keyboard',text.evaluate('(e) => e.tabIndex === 0 && e.scrollHeight > e.clientHeight')); discard.click(); expect(pending).to_have_count(0)
    ids=','.join(str(1000+n) for n in range(1500)); whole_query=f"update note set body='longer' where id in (2,{ids},7777)"; run(whole_query); expect(pending).to_be_visible(); check('of an endless one it is said how much is missing',f'altri {len(whole_query)-5000} caratteri' in pending.inner_text().replace('.',''),pending.inner_text()[-60:]); discard.click(); expect(pending).to_have_count(0)
    wait=lambda *all: p.evaluate("(all) => { const key = Object.keys(localStorage).find((name) => name.startsWith('banco-db-changes-')); localStorage.setItem(key, JSON.stringify(all.map((change) => ({ until: Date.now() + 120000, ...change })))); }",all); ids=','.join(str(1000+n) for n in range(600)); long=f'update note set body = 1 where id in ({ids})'
    # The longest words, with a long query under them.
    wait({'token':'one','query':long,'lost':True}); hide(); show(); expect(pending).to_contain_text('Nessuna risposta'); everywhere('no answer',.5)
    # Two of them, in a low window: the first is in sight, the other is reached.
    wait(*({'token':name,'query':f'{long} -- {name}'} for name in ('one','other'))); hide(); show(); expect(pending).to_have_count(2); alone(p)
    for width,height in ((720,450),(640,400)):
        p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(200); p.locator('.pending').first.scroll_into_view_if_needed(); first=whole(p); pending.nth(1).locator('.primary').scroll_into_view_if_needed(); p.wait_for_timeout(100); other=[line for line in whole(p,1) if 'pressed' in line]; left=p.locator('.database').evaluate('(e) => e.clientHeight'); check(f'two changes, {width}x{height}: each can be closed, and the window is still there',not first and not other and left>=80,(first,other,left))
    p.set_viewport_size({'width':1440,'height':900}); p.locator('.bar [aria-label^="Conversazione"]').click(); stale(-1); hide(); show(); expect(pending).to_have_count(0); p.select_option('#db-connection',label='Note'); p.locator('.db-table',has_text='many').wait_for()
    # The connection is changed under its rows.
    run('select body from note where id=2'); cell('gone').wait_for(); p.click('.db-state >> text=Modifica'); p.fill('#db-database','empty.db'); p.click('dialog >> text=Salva'); p.locator('.db-table',has_text='blank').wait_for(); check('a connection that leads elsewhere does not keep its rows',not p.locator('.grid').count()); check('and reads only',not p.locator('#db-write').is_checked())
    b.close()
print('failed:',failed)
