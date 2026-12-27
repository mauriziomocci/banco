"""The window of git: branches, history and one commit, large and small, from the lines of code, in both themes and at every width."""
import os, pathlib, shutil, subprocess
from playwright.sync_api import sync_playwright, expect
R=pathlib.Path('/tmp/gitwindowdemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); failed=[]; broken=[]
for old in (R,pathlib.Path(f'{R}.git')): shutil.rmtree(old,ignore_errors=True)
R.mkdir()
def g(*a): return subprocess.run(['git',*a],cwd=R,text=True,capture_output=True,check=True).stdout.strip()
def commit(message, **files):
    for name,text in files.items(): (R/name.replace('_','.')).write_text(text)
    g('add','-A'); g('commit','-qm',message); return g('rev-parse','HEAD')
g('init','-q','-b','main'); g('config','user.name','Dev One'); g('config','user.email','dev@example.com')
first=commit('feat: basket',basket_py='def total(lines):\n    return sum(lines)\n',notes_md='# Notes\n',plain_txt='Plain.\n')
g('switch','-qc','feature/coupons'); coupon=commit('feat: coupons\n\nA coupon lowers the price once.',coupons_py='RATE = 10\n',basket_py='def total(lines, coupon=0):\n    return sum(lines) - coupon\n')
g('switch','-q','main'); last=commit('docs: notes',notes_md='# Notes\n\nOne more line.\n')
g('init','-q','--bare',f'{R}.git'); g('remote','add','origin',f'{R}.git'); g('push','-q','-u','origin','main'); g('push','-q','origin','main:release/2.0'); g('fetch','-q')
for n in range(120): g('commit','-q','--allow-empty','-m',f'chore: step {n}')
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
def within(ok, seconds=3):
    for _ in range(seconds*10):
        if ok(): return True
        p.wait_for_timeout(100)
    return False
CONTRAST="""(sel) => [...document.querySelectorAll(sel)].filter((e) => e.checkVisibility() && e.textContent.trim() && !e.disabled).map((e) => {
  const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), px = (...all) => { c.clearRect(0, 0, 1, 1); for (const x of all) { c.fillStyle = x; c.fillRect(0, 0, 1, 1); } return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const under = []; for (let n = e; n; n = n.parentElement) under.unshift(getComputedStyle(n).backgroundColor); const back = px(...under), fore = px(...under, getComputedStyle(e).color);
  const l = (v) => { const [r, g, b] = v.map((x) => { x /= 255; return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; }; const [a, b] = [l(back), l(fore)];
  return [Math.round((Math.max(a, b) + .05) / (Math.min(a, b) + .05) * 100) / 100, e.textContent.trim().slice(0, 30)]; }).sort((a, b) => a[0] - b[0])[0]"""
BAR=r"""() => [...document.querySelectorAll('.history .name[aria-current], .log-rows button[aria-current]')].map((e) => {
  const c = document.createElement('canvas').getContext('2d'), l = (color) => { c.fillStyle = color; c.fillRect(0, 0, 1, 1); const [r, g, b] = [...c.getImageData(0, 0, 1, 1).data].map((x) => { x /= 255; return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const { boxShadow, backgroundColor } = getComputedStyle(e), [a, b] = [l(boxShadow.match(/^\w+\([^)]*\)/)?.[0] ?? backgroundColor), l(backgroundColor)]; return Math.round((Math.max(a, b) + .05) / (Math.min(a, b) + .05) * 100) / 100; })"""
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(10000); expect.set_options(timeout=10000); p.on('pageerror',lambda e:broken.append(str(e))); asked=[]; p.on('request',lambda r:asked.append(r.url))
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','gitwindow'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.tree [role=treeitem]',has_text='plain.txt').dblclick(); code=p.locator('.cm-content:visible'); code.wait_for()
    strip=p.locator('.stripe [aria-label^="Git"]'); under=p.locator('.under'); rows=p.locator('.log-rows li:not(.mine) button'); column=p.locator('.branch-column'); detail=p.locator('.log-detail'); menu=p.locator('.menu[role=menu]'); branch=lambda name: column.locator('li',has_text=name)
    # Large: the window takes the page, the branches are next to the history.
    code.click(); p.keyboard.press('ControlOrMeta+End'); p.keyboard.insert_text('# mine'); strip.click(); rows.first.wait_for(); branch('main').first.wait_for()
    check('the window takes the page', under.bounding_box()['height']>700 and not code.is_visible(), under.bounding_box())
    names=column.locator('li .name span').all_inner_texts(); check('branches, once each, and the remote ones that are not here', names==['Tutti i branch','main','feature/coupons','origin/release/2.0'], names)
    for button,heading,field in (('Nuovo branch…','Branch: main','new-branch'),('Stash…','Stash: modifiche messe da parte','stash-note')):
        column.get_by_role('button',name=button,exact=True).click(); box=p.locator('dialog'); box.wait_for(); seen=(box.locator('h2').inner_text(),box.locator('input').first.get_attribute('id')); check(f'{button} opens on what it names', seen==(heading,field), seen); p.keyboard.press('Escape'); box.wait_for(state='detached')
    check('the current branch is told in words', 'attuale' in branch('main').first.inner_text() and '↑' not in branch('main').first.inner_text(), branch('main').first.inner_text())
    branch('feature/coupons').locator('.name').click(); expect(rows).to_have_count(2); check('a click shows the commits of that branch', 'feat: coupons' in rows.first.inner_text()); check('the branch is chosen in one place only', p.locator('#log-ref').count()==0); check('nothing was switched', g('branch','--show-current')=='main')
    rows.first.click(); files=detail.locator('.folders .name'); expect(files).to_have_count(2); expect(detail).to_contain_text('A coupon lowers the price once.')
    check('one file at a time', detail.locator('.history-diff').count()==1 and 'basket.py' in detail.locator('.one-file b').inner_text(), detail.locator('.one-file').inner_text()[:90])
    check('new and changed are told by a letter too', [x.inner_text() for x in files.locator('.letter').all()]==['M','A'], files.all_inner_texts())
    files.nth(1).click(); expect(detail.locator('.one-file b')).to_have_text('coupons.py'); check('the lines of the chosen file', 'RATE = 10' in detail.locator('.one-file').inner_text() and 'def total' not in detail.locator('.one-file').inner_text())
    for theme in ('light','dark'):
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(250); p.screenshot(path=OUT/f'gitwindow-{theme}.png')
        for what in ('.branch-column :is(span, small, em, button, li.head)','.log-rows :is(.subject, .who, time, em)','.about :is(h3, p, span, small, button, code)','.one-file :is(b, button, .history-diff *)'): worst=p.evaluate(CONTRAST,what); check(f'{theme}: {what.split(" ")[0]} is read', worst[0]>=4.5, worst)
        bars=p.evaluate(BAR); check(f'{theme}: the bar of what is chosen is seen', len(bars)==3 and min(bars)>=3, bars)
    # What can be done with a branch: the same choices of the dialog.
    branch('feature/coupons').locator('.icon').click(); menu.wait_for(); items=menu.get_by_role('menuitem').all_inner_texts(); check('the dots say what can be done', items==['Passa a questo','Nuovo branch da qui','Unisci in main','Rebase di main su questo','Elimina'], items); p.keyboard.press('Escape'); expect(menu).to_have_count(0)
    branch('feature/coupons').click(button='right'); menu.get_by_text('Elimina').click(); ask=p.locator('dialog',has_text='Eliminare feature/coupons?'); ask.wait_for(); check('commits that would be lost are asked about', 'feature/coupons' in g('branch')); p.keyboard.press('Escape'); expect(ask).to_have_count(0); check('and stay without a yes', 'feature/coupons' in g('branch'))
    branch('feature/coupons').locator('.icon').click(); menu.get_by_text('Nuovo branch da qui').click(); start=p.locator('dialog'); start.wait_for(); check('a new branch starts from the one it was asked on', start.get_by_role('button',name='Crea da feature/coupons').count()==1, start.inner_text()[:120])
    if p.locator('#new-branch').count(): p.fill('#new-branch','from-coupons'); start.get_by_role('button',name='Crea da feature/coupons').click(); expect(start).to_have_count(0); check('and really does', g('rev-parse','from-coupons')==coupon); g('switch','-q','main'); g('branch','-D','from-coupons'); p.reload(); branch('feature/coupons').wait_for()
    else: p.keyboard.press('Escape')
    branch('main').first.locator('.icon').click(); check('the current branch offers only a new one', menu.get_by_role('menuitem').all_inner_texts()==['Nuovo branch da qui']); p.keyboard.press('Escape')
    kept=(R/'basket.py').read_text(); (R/'basket.py').write_text('mine\n'); branch('feature/coupons').locator('.icon').click(); menu.get_by_text('Passa a questo').click(); expect(under.locator('[role=alert]')).to_contain_text('basket.py'); told=under.locator('[role=alert]'); check('it says what to do, and what git said is under Details', 'fai commit' in told.inner_text() and 'Stash' in told.inner_text() and 'overwritten' not in told.inner_text() and 'overwritten' in told.text_content() and told.locator('summary').inner_text()=='Dettagli', told.inner_text()); check('a refusal is told in the window, and nothing is lost', (R/'basket.py').read_text()=='mine\n' and g('branch','--show-current')=='main'); p.screenshot(path=OUT/'gitwindow-refused.png'); (R/'basket.py').write_text(kept)
    branch('feature/coupons').locator('.icon').click(); menu.get_by_text('Passa a questo').click(); expect(branch('feature/coupons')).to_contain_text('attuale'); check('switching from the window', g('branch','--show-current')=='feature/coupons'); p.screenshot(path=OUT/'gitwindow-switched.png')
    branch('main').first.locator('.icon').click(); menu.get_by_text('Passa a questo').click(); expect(branch('main').first).to_contain_text('attuale')
    # Switching as in any git program: a double click, or the command for the branch that is chosen. What was not committed comes along, and is told.
    leave=lambda: under.get_by_role('button',name='Passa a questo',exact=True); notice=p.locator('.notice[role=status]')
    still=lambda: expect(column.locator('.pulse')).to_have_count(0); still()
    branch('main').first.locator('.name').click(); check('nothing to switch to on the current branch', leave().count()==1 and leave().is_disabled())
    mine=(R/'plain.txt').read_text(); branch('feature/coupons').locator('.name').dblclick(); expect(branch('feature/coupons')).to_contain_text('attuale'); still(); check('a double click switches', g('branch','--show-current')=='feature/coupons', g('branch','--show-current')); check('what was not committed came along', '# mine' in mine and (R/'plain.txt').read_text()==mine); check('and it is told', notice.count()==1 and 'feature/coupons' in notice.inner_text() and 'non committate' in notice.inner_text(), notice.all_inner_texts())
    branch('main').first.locator('.name').focus(); p.keyboard.press('Enter'); check('the command is ready for the chosen branch', leave().count()==1 and leave().is_enabled())
    if leave().count(): leave().focus(); p.keyboard.press('Enter')
    within(lambda: g('branch','--show-current')=='main'); check('from the keyboard', g('branch','--show-current')=='main', g('branch','--show-current')); g('switch','-q','main')
    still(); branch('origin/release/2.0').locator('.name').dblclick(); within(lambda: g('branch','--show-current')=='release/2.0' and column.locator('.name[aria-current]').count()); still(); within(lambda: 'segue' in ' '.join(notice.all_inner_texts())); check('it says what it made', 'release/2.0, che segue origin/release/2.0' in ' '.join(notice.all_inner_texts()), notice.all_inner_texts()); check('a remote branch gets its local copy', g('branch','--show-current')=='release/2.0' and g('rev-parse','--abbrev-ref','@{upstream}')=='origin/release/2.0', g('branch','--show-current')); shown=lambda: [text.split('\n')[0] for text in column.locator('.name[aria-current]').all_inner_texts()]; within(lambda: shown()==['release/2.0']); check('and the history is the one of the copy', shown()==['release/2.0'] and under.locator('[role=alert]').count()==0, (shown(), under.locator('[role=alert]').all_inner_texts()))
    # On no branch, the commits made there would be on none: it is asked first.
    g('switch','-q','main'); g('switch','-q','--detach'); g('commit','-q','--allow-empty','-m','chore: on no branch'); p.reload(); branch('main').first.wait_for(); alone=g('rev-parse','HEAD'); asks=p.locator('dialog'); branch('main').first.locator('.name').dblclick(); within(asks.count); check('leaving no branch is asked about', asks.count()==1 and g('rev-parse','HEAD')==alone, asks.all_inner_texts())
    check('it says how many', '1 commit' in asks.inner_text() if asks.count() else False, asks.all_inner_texts()); keep=asks.get_by_role('button',name='Nuovo branch da qui'); check('and offers to keep them', keep.count()==1)
    if asks.count(): at=asks.bounding_box(); check('in the middle of the page', abs(at['x']+at['width']/2-720)<20, at); p.screenshot(path=OUT/'gitwindow-detached.png'); p.keyboard.press('Escape'); check('and without a yes nothing moves', g('rev-parse','HEAD')==alone)
    if keep.count()==0: branch('main').first.locator('.name').dblclick(); within(asks.count)
    if keep.count(): keep.click(); p.fill('#new-branch','kept'); asks.get_by_role('button',name='Crea',exact=True).click(); expect(asks).to_have_count(0); within(lambda: 'kept' in g('branch')); check('on a new branch they stay', 'kept' in g('branch').split() and g('rev-parse','kept')==alone, g('branch'))
    g('switch','-q','--detach','feature/coupons'); p.reload(); branch('main').first.wait_for(); branch('main').first.locator('.name').dblclick(); within(lambda: g('branch','--show-current')=='main'); check('nothing is asked where nothing is lost', g('branch','--show-current')=='main' and not asks.count()); still()
    # A remote branch never takes a branch of the same name that is not its copy.
    g('switch','-q','main'); g('branch','-D','release/2.0') if 'release/2.0' in g('branch').split() else None; g('branch','--no-track','release/2.0','feature/coupons'); p.reload(); branch('origin/release/2.0').wait_for(); branch('origin/release/2.0').locator('.name').dblclick(); p.wait_for_timeout(1000); check('a branch of the same name that follows nothing stays where it is', g('branch','--show-current')=='main' and g('rev-parse','release/2.0')==coupon and 'non segue origin/release/2.0' in under.inner_text(), g('branch','--show-current'))
    g('switch','-q','main'); g('branch','-D','kept') if 'kept' in g('branch') else None
    g('switch','-q','main'); g('branch','-D','release/2.0') if 'release/2.0' in g('branch').split() else None; p.reload(); branch('main').first.wait_for()
    # A commit that cannot be read says so, and can be asked again.
    p.route('**/log/*/',lambda route: route.fulfill(status=409,json={'detail':'Il commit non si legge.'})); branch('Tutti i branch').locator('.name').click(); rows.nth(3).click(); expect(detail.locator('[role=alert]')).to_contain_text('Il commit non si legge.'); p.unroute('**/log/*/'); detail.get_by_role('button',name='Riprova').click(); expect(detail.locator('[role=alert]')).to_have_count(0); check('a failure is told and asked again', True)
    p.route('**/log/*/',lambda route: route.fulfill(status=409,json={'detail':'Il commit non si legge.'})); rows.nth(4).click(); detail.locator('[role=alert]').wait_for(); p.unroute('**/log/*/'); rows.nth(5).click(); expect(detail.locator('h3')).to_have_text(rows.nth(5).locator('.subject').inner_text()); expect(detail.locator('[role=alert]')).to_have_count(0); check('the failure of a commit is not told of the next', True)
    # Large, it gives the page back to whoever asks for something else, and never leaves it empty.
    side=p.locator('.side:visible'); large=lambda: strip.click() if not under.count() else None
    p.keyboard.press('ControlOrMeta+k'); expect(p.locator('#commit')).to_be_visible(); check('⌘K shows the commit at once', code.is_visible()); p.keyboard.press('ControlOrMeta+1'); expect(p.locator('.tree').first).to_be_visible()
    p.keyboard.press('ControlOrMeta+9'); expect(under).to_have_count(0); p.keyboard.press('ControlOrMeta+9'); expect(column).to_be_visible(); p.keyboard.press('ControlOrMeta+1'); expect(p.locator('.tree').first).to_be_visible(); check('⌘1 shows the project, it does not close it', side.count()>0)
    strip.click(); strip.click(); expect(column).to_be_visible(); p.keyboard.press('ControlOrMeta+Shift+F12'); expect(under).to_have_count(0); check('without windows there is the code', code.is_visible()); p.keyboard.press('ControlOrMeta+1')
    strip.click(); branch('feature/coupons').locator('.name').click(); expect(rows).to_have_count(2); rows.first.click(); detail.get_by_role('button',name='Apri il file').click(); expect(code).to_be_visible(); check('a file opened from a commit is seen', 'def total' in code.inner_text()); p.locator('.file-tabs .tab',has_text='plain.txt').first.click()
    strip.click(); strip.click(); expect(column).to_be_visible(); rows.nth(5).click(); detail.locator('h3').wait_for()
    # Small: under the code, that is as it was left.
    p.get_by_role('button',name='Allarga la finestra Git').click(); expect(code).to_be_visible(); check('small, the code is back with what was written', '# mine' in code.inner_text() and under.bounding_box()['height']<500 and column.count()==0, under.bounding_box()); check('the commit is still the same', detail.locator('h3').count()==1)
    p.click('.window-tools [aria-label="Aggiorna"] >> visible=true'); strip.click(); expect(under).to_have_count(0)
    # From a line of code to its commit.
    p.locator('.tree [role=treeitem]',has_text='basket.py').dblclick(); expect(code).to_contain_text('def total'); code.click(); p.keyboard.press('ControlOrMeta+Home'); p.click('.menubar >> text=Codice'); p.locator('.menubar .menu button',has_text='Commit di questa riga').click(); expect(detail).to_contain_text(first[:10]); check('from the menu to the commit of the line, small', code.is_visible() and detail.locator('h3').inner_text()=='feat: basket', detail.inner_text()[:80])
    strip.click(); expect(under).to_have_count(0); p.get_by_role('button',name='Autori',exact=True).click(); author=p.locator('.author:visible').first; author.wait_for(); author.click(); expect(detail).to_contain_text(first[:10]); check('a click on the author opens the commit', p.locator('.dot:visible').count()==0)
    strip.click(); expect(under).to_have_count(0); strip.click(); rows.nth(3).wait_for(); check('opened by itself it shows the whole history', rows.count()>=100 and not code.is_visible(), rows.count())
    # The terminal moves the history between one page and the next: nothing twice, nothing missing.
    order=lambda: g('log','--date-order','--branches','--remotes','HEAD','--format=%s').splitlines(); shown=lambda: [x.split('\n')[-1] for x in rows.locator('.subject').all_inner_texts()]
    again=lambda: (strip.click(),expect(under).to_have_count(0),strip.click(),rows.nth(99).wait_for(),p.wait_for_timeout(500))
    for what,move in (('made',('commit','-q','--allow-empty','-m','chore: meanwhile')),('taken away',('reset','-q','--soft','HEAD~1'))):
        again(); g(*move); p.get_by_role('button',name='Altri commit').click(); check(f'a commit {what} in the terminal between two pages', within(lambda: shown()==order()), (len(shown()),len(order()),[x for x in zip(shown(),order()) if x[0]!=x[1]][:3]))
    again()
    p.wait_for_timeout(500); p.evaluate('performance.clearResourceTimings()'); p.get_by_role('button',name='Altri commit').click(); expect(rows).to_have_count(123); asked=p.evaluate("performance.getEntriesByType('resource').map((e) => e.name).filter((name) => name.includes('/log/?'))"); check('the older commits, read alone', len(asked)==1 and 'skip=99' in asked[0], asked)
    column.get_by_role('button',name='Fetch',exact=True).click(); p.wait_for_timeout(1500); check('and they stay after an action', rows.count()==123, rows.count())
    # The merge request, with a GitLab that is not there: what is sent is what was read.
    p.get_by_role('button',name='Allarga la finestra Git').click(); expect(code).to_be_visible()
    sent=[]; answer={'title':'feat: coupons','description':'What changes.','target':'develop'}
    def request(route):
        if route.request.method=='GET': return route.fulfill(json=answer)
        sent.append(route.request.post_data_json); route.fulfill(status=409,json={'detail':'GitLab non risponde.'}) if len(sent)==1 else route.fulfill(json=detail_of(False))
    def detail_of(can): return {**p.request.get(f'http://localhost:8799/api/tasks/{task}/').json(),'gitlab':can,'request_url':'' if can else 'https://gitlab.example/1'}
    ask=lambda: (p.click('.menubar >> text=Git'), p.locator('.menubar .menu button',has_text='Apri merge request…'))[1]
    check('without GitLab nobody offers it', ask().count()==0); p.keyboard.press('Escape'); p.keyboard.press('Escape'); task=next(int(u.split('/tasks/')[1].split('/')[0]) for u in asked if '/log/' in u)
    p.route('**/merge-request/',request); p.route(f'**/api/tasks/{task}/',lambda route: route.fulfill(json=detail_of(True)) if route.request.method=='GET' else route.continue_()); p.reload(); code.wait_for(); check('nor on the branch it would go into', ask().count()==0); g('switch','-q','feature/coupons'); p.reload(); code.wait_for(); expect(p.locator('.branch')).to_contain_text('feature/coupons'); ask().click(); box=p.locator('dialog'); expect(box.locator('#request-title')).to_have_value('feat: coupons'); check('the branches are told', 'feature/coupons' in box.inner_text() and box.locator('#request-target').input_value()=='develop'); check('nothing left before the yes', not sent); p.screenshot(path=OUT/'gitwindow-request.png')
    box.locator('#request-title').fill('feat: coupons on the total'); box.get_by_role('button',name='Apri su GitLab').click(); expect(box.locator('[role=alert]')).to_contain_text('GitLab non risponde.'); check('a failure keeps what was written', box.locator('#request-title').input_value()=='feat: coupons on the total')
    box.get_by_role('button',name='Apri su GitLab').click(); expect(box).to_have_count(0); check('it sends what was read', sent[-1]=={'title':'feat: coupons on the total','description':'What changes.','target':'develop'}, sent); p.unroute('**/merge-request/'); p.unroute(f'**/api/tasks/{task}/'); g('switch','-q','main'); p.reload(); code.wait_for()
    # A slow answer never takes the place of the one asked for after it.
    if not column.count(): p.get_by_role('button',name='Allarga la finestra Git').click()
    p.reload(); expect(column).to_be_visible(); check('large also after a reload', not code.is_visible()); rows.nth(3).wait_for()
    slow=lambda route: (p.wait_for_timeout(700), route.continue_()); p.route('**/log/?*ref=feature*',slow); branch('feature/coupons').locator('.name').click(); branch('Tutti i branch').locator('.name').click(); p.wait_for_timeout(1500); check('the last branch chosen wins', rows.count()==101, rows.count()); p.unroute('**/log/?*ref=feature*')
    p.route('**/log/?*ref=feature*',lambda route: route.fulfill(status=409,json={'detail':'La storia non si legge.'})); branch('feature/coupons').locator('.name').click(); expect(under.locator('[role=alert]')).to_contain_text('La storia non si legge.'); p.unroute('**/log/?*ref=feature*'); under.get_by_role('button',name='Riprova').click(); expect(rows).to_have_count(2); check('a history that cannot be read says so, and is asked again', under.locator('[role=alert]').count()==0); branch('Tutti i branch').locator('.name').click(); rows.nth(3).wait_for()
    for width,height in ((1280,800),(1024,768),(901,768),(768,1024),(720,450),(375,800),(320,700)):
        p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300)
        if not under.count(): strip.click(); rows.nth(1).wait_for()
        if p.get_by_role('button',name='Torna alla storia').is_visible(): p.get_by_role('button',name='Torna alla storia').click()
        out=p.evaluate("(width) => [...document.querySelectorAll('.under button, .under input, .under select')].filter((e) => e.checkVisibility() && e.getBoundingClientRect().right > width + 1).map((e) => e.textContent.slice(0, 30))",width); check(f'{width}: nothing out of the page', not out and p.evaluate('document.documentElement.scrollWidth')<=width, out or p.evaluate("(width) => [...document.querySelectorAll('body *')].filter((e) => e.checkVisibility() && e.getBoundingClientRect().right > width + 1).map((e) => e.className || e.tagName).slice(0, 5)",width))
        titles=p.evaluate("() => [...document.querySelectorAll('.log-rows .subject')].slice(0, 12).flatMap((e) => { const words = document.createRange(), row = e.closest('button').getBoundingClientRect(); words.selectNodeContents(e.lastChild); const seen = Math.min(words.getBoundingClientRect().right, e.getBoundingClientRect().right) - words.getBoundingClientRect().left; return seen < Math.min(words.getBoundingClientRect().width - 1, e.clientWidth / 2) ? [`${e.innerText} ${Math.round(seen)}`] : []; })"); check(f'{width}: the title of a commit is read', not titles, titles)
        if width<=900: tools=under.locator('.window-tools'); check(f'{width}: the branch is chosen here', tools.locator('#log-ref').is_visible() and tools.locator('#log-ref option').count()==4, tools.locator('#log-ref option').all_inner_texts()); check(f'{width}: and Fetch, Pull and Push are here', all(tools.get_by_role('button',name=x).first.is_visible() for x in ('Fetch','Pull','Push')) if tools.get_by_role('button',name='Fetch').count() else False)
        if width<=900:
            tight=p.evaluate("() => { const all = [...document.querySelectorAll('.history .window-tools :is(button, select, input)')].filter((e) => e.checkVisibility()), box = (e) => e.getBoundingClientRect(); return all.filter((e, n) => e.scrollWidth > e.clientWidth + 1 || (e.matches('select, input') && box(e).width < 100) || all.slice(n + 1).some((o) => box(o).left < box(e).right - 1 && box(o).right > box(e).left + 1 && box(o).top < box(e).bottom - 1 && box(o).bottom > box(e).top + 1)).map((e) => e.textContent.slice(0, 20) || e.id); }"); check(f'{width}: every command is whole', not tight, tight)
            p.select_option('#log-ref','feature/coupons'); go=tools.get_by_role('button',name='Passa a questo',exact=True); check(f'{width}: and so is the switch', go.count()==1 and go.is_enabled())
            if go.count(): go.click(); expect(p.locator('.branch')).to_contain_text('feature/coupons'); check(f'{width}: that really switches', g('branch','--show-current')=='feature/coupons'); p.screenshot(path=OUT/f'gitwindow-{width}-switched.png'); g('switch','-q','main'); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(p.locator('.branch')).to_contain_text('main')
            p.select_option('#log-ref','*'); expect(rows).to_have_count(101); p.wait_for_load_state('networkidle')
        older=p.get_by_role('button',name='Altri commit'); rows.nth(1).wait_for(); older.click() if older.count() else None; expect(rows).to_have_count(123); rows.nth(122).click(); expect(detail.locator('.one-file b')).to_have_text('basket.py'); check(f'{width}: '+('one level at a time' if width<=900 else 'the history stays'), rows.nth(122).is_visible()==(width>900) and p.get_by_role('button',name='Torna alla storia').is_visible()==(width<=900)); p.screenshot(path=OUT/f'gitwindow-{width}.png')
    b.close()
check('no error in the page', not broken, broken)
print('failed:',failed)
