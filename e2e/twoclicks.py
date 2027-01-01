"""Two clicks in a row on a branch: the first may move the list, and the second is then on something else. They belong to the branch of the first."""
import os, pathlib, shutil, subprocess
from playwright.sync_api import sync_playwright, expect
R=pathlib.Path('/tmp/twoclicksdemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); failed=[]; broken=[]
for old in (R,pathlib.Path(f'{R}.git')): shutil.rmtree(old,ignore_errors=True)
R.mkdir()
def g(*a): return subprocess.run(['git',*a],cwd=R,text=True,capture_output=True,check=True).stdout.strip()
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
def within(ok, seconds=5):
    for _ in range(seconds*10):
        if ok(): return True
        p.wait_for_timeout(100)
    return False
g('init','-q','-b','main'); g('config','user.name','Dev One'); g('config','user.email','dev@example.com'); (R/'a.txt').write_text('one\n'); g('add','-A'); g('commit','-qm','feat: one'); base=g('rev-parse','HEAD')
g('switch','-qc','theirs'); (R/'a.txt').write_text('two\n'); g('commit','-qam','feat: of the team'); ahead=g('rev-parse','HEAD'); g('switch','-q','main'); subprocess.run(['git','init','-q','--bare',f'{R}.git'],check=True)
g('remote','add','origin',f'{R}.git'); g('push','-q','-u','origin','main'); g('push','-q','origin',*(f'main:topic/{n:02}' for n in range(1,15)),'theirs:theirs'); g('branch','-D','theirs'); g('fetch','-q')
# Another remote that has only a "main" of its own: the local one follows that of "origin".
g('remote','add','team',f'{R}.git'); g('config','remote.team.fetch','+refs/heads/theirs:refs/remotes/team/main'); g('fetch','-q','team')
for n in range(1,9): g('branch','--no-track',f'mine/{n:02}')
TAKEN="C'è già un branch main, che segue origin/main: qui serve un altro nome."
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':700}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(10000); expect.set_options(timeout=10000); p.on('pageerror',lambda e:broken.append(str(e)))
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','twoclicks'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.tree [role=treeitem]',has_text='a.txt').wait_for()
    column=p.locator('.branch-column'); names=column.locator('li:has(.icon) .name'); listed=column.locator('.folders'); reason=column.locator('.why'); box=p.locator('dialog'); inside=box.locator('.branches'); rows=inside.locator('.name')
    sent=[]; p.on('request',lambda r: sent.append((r.post_data_json['action'],r.post_data_json.get('name'))) if r.method=='POST' and r.url.endswith('/git/') else None)
    # Git is not really asked: each try starts from the same place.
    refused=lambda route: route.fulfill(status=409,json={'detail':'Not now.'}) if route.request.method=='POST' else route.fallback()
    def twice(place, side=60):
        """As a hand does: the page has the time to move between the two. `mouse.click(click_count=2)` would make three of them."""
        x,y=place['x']+side,place['y']+place['height']/2; p.mouse.click(x,y); p.wait_for_timeout(120); p.mouse.down(click_count=2); p.mouse.up(click_count=2); p.wait_for_timeout(350)
    def seen(row, place): r,l=row.bounding_box(),place.bounding_box(); return r if r and r['y']>=l['y']-1 and r['y']+r['height']<=l['y']+l['height']+1 else None
    name=lambda row: row.locator('> span').inner_text()
    def fresh(): p.reload(); names.first.wait_for(); sent.clear()
    p.click('.stripe [aria-label^="Git"]'); names.first.wait_for(); p.route('**/git/',refused)

    # The column, at the end of the list, with the reason under it: the first click takes the reason away.
    keyboard=lambda: p.evaluate('document.activeElement.textContent'); wrong=[]; lost=[]; tried=0; all_names=names.locator('> span').all_inner_texts(); far=all_names.index('team/main')
    for at,text in enumerate(all_names):
        if text in ('main','origin/main','team/main'): continue
        fresh(); names.nth(far).click(); expect(reason).not_to_have_text(''); listed.evaluate('(e) => { e.scrollTop = e.scrollHeight; }'); p.wait_for_timeout(50)
        if not (place:=seen(names.nth(at),listed)): continue
        if not tried: p.screenshot(path=OUT/'twoclicks-column.png')
        tried+=1; twice(place); within(lambda: sent,3)
        if sent!=[('switch',text)]: wrong.append((text,sent[:]))
        if not within(lambda: text in keyboard(),3): lost.append((text,keyboard()[:40]))
    check('column: a double click goes to the branch of the first click', tried>5 and not wrong, (tried,wrong))
    check('and the keyboard stays on it', not lost, lost)
    # The reason leaves the list less room: one click is enough to hide the branch at its end.
    fresh(); listed.evaluate('(e) => { e.scrollTop = e.scrollHeight; }'); names.nth(far).click(); expect(reason).not_to_have_text(''); p.wait_for_timeout(300); check('one click keeps the chosen branch in sight', bool(seen(names.nth(far),listed)), (names.nth(far).bounding_box(),listed.bounding_box()))
    # Of a branch one cannot go to, the reason comes: nothing else is pressed, and the branch is still in sight.
    fresh(); listed.evaluate('(e) => { e.scrollTop = e.scrollHeight; }'); twice(names.nth(far).bounding_box()); check('where one cannot go nothing starts, and the reason is read', not sent and not box.count() and reason.inner_text()==TAKEN and column.locator('.name[aria-current] > span').all_inner_texts()==['team/main'], (sent,box.all_inner_texts(),reason.inner_text()))
    check('the chosen branch stays in sight', bool(seen(names.nth(far),listed)), (names.nth(far).bounding_box(),listed.bounding_box()))

    # The reason brings its command: it starts from the branch that is chosen, not from where one is.
    new=column.get_by_role('button',name='Nuovo branch da qui',exact=True); check('the way out is under the reason', new.count()==1 and new.bounding_box()['y']>=reason.bounding_box()['y']+reason.bounding_box()['height'], new.count()); p.screenshot(path=OUT/'twoclicks-why.png')
    if new.count(): new.click(); box.wait_for(); check('and starts from the chosen branch', box.locator('code').inner_text()=='team/main', box.inner_text()); p.unroute('**/git/',refused); p.fill('#new-branch','team-main'); box.get_by_role('button',name='Crea',exact=True).click(); expect(box).to_have_count(0); check('with its work', within(lambda: g('branch','--show-current')=='team-main') and g('rev-parse','HEAD')==ahead!=base, g('log','--oneline','-2')); g('switch','-q','main'); g('branch','-D','team-main'); p.route('**/git/',refused)
    fresh(); names.nth(all_names.index('origin/main')).click(); expect(reason).not_to_have_text(''); check('where one already is there is nothing to make', new.count()==0); names.nth(all_names.index('mine/03')).click(); check('nor where nothing is wrong', within(lambda: reason.inner_text()=='') and new.count()==0)

    # During a search the titles do not answer: the second click may fall on one.
    fresh(); p.fill('#column-filter','t'); wrong=[]
    for at,text in enumerate(names.locator('> span').all_inner_texts()):
        if text in ('origin/main','team/main','main'): continue
        fresh(); p.fill('#column-filter','t'); names.locator('> span',has_text='team/main').click(); listed.evaluate('(e) => { e.scrollTop = e.scrollHeight; }')
        if not (place:=seen(names.nth(at),listed)): continue
        twice(place); within(lambda: sent,3)
        if sent!=[('switch',text)]: wrong.append((text,sent[:]))
    check('column: also during a search', not wrong, wrong)

    # A command that is really pressed twice starts once, and is not taken for the branch chosen before.
    fresh(); names.nth(all_names.index('mine/03')).click(); p.wait_for_timeout(700); twice(column.get_by_role('button',name='Passa a mine/03').bounding_box()); within(lambda: sent); check('a command pressed twice starts once', sent==[('switch','mine/03')], sent)
    fresh(); names.nth(all_names.index('mine/03')).click(); p.wait_for_timeout(700); twice(column.get_by_role('button',name='Stash…').bounding_box()); check('and is not a double click on the branch', not sent and box.count()==1, (sent,box.count())); p.keyboard.press('Escape'); expect(box).to_have_count(0)
    fresh(); dots=column.locator('li',has_text='mine/03').locator('.icon'); twice(dots.bounding_box(),10); check('the menu of a branch stays open', p.locator('.menu[role=menu]').count()==1 and not sent, sent); p.keyboard.press('Escape')
    rebase=lambda: (names.nth(all_names.index('mine/03')).click(button='right'), p.locator('.menu[role=menu]').wait_for()); fresh(); rebase(); p.wait_for_timeout(700); twice(p.get_by_role('menuitem',name='Rebase di main su questo').bounding_box()); check('nor an answer to the question it opens', not sent and box.count()==1, (sent,box.count())); p.keyboard.press('Escape')

    # What git refuses is said above the list, which has then less room: the branch that was asked for stays in sight. Git itself refuses: another command holds its index.
    p.unroute('**/git/',refused); lock=R/'.git/index.lock'; lock.write_text(''); fresh(); low=[one for one in all_names if one not in ('main','origin/main','team/main')][-1]; listed.evaluate('(e) => { e.scrollTop = e.scrollHeight; }'); names.nth(all_names.index(low)).dblclick(); alert=p.locator('.notice.bad[role=alert]'); alert.wait_for(); p.wait_for_timeout(300); check('refused, the chosen branch stays in sight', 'index.lock' in alert.inner_text() and bool(seen(names.nth(all_names.index(low)),listed)), (low,names.nth(all_names.index(low)).bounding_box(),listed.bounding_box())); p.screenshot(path=OUT/'twoclicks-refused.png'); lock.unlink(); p.route('**/git/',refused)

    # "Stash…" opens a window ready to put everything aside: one more Enter, or one held down, must not do it.
    (R/'a.txt').write_text('changed\n'); aside=column.get_by_role('button',name='Stash…')
    for how in ('again','held'):
        fresh(); aside.focus(); p.keyboard.down('Enter'); how=='again' and p.keyboard.up('Enter'); box.wait_for(); p.wait_for_timeout(300)
        for _ in range(15 if how=='held' else 1): p.keyboard.down('Enter'); p.wait_for_timeout(40)
        p.keyboard.up('Enter'); p.wait_for_timeout(300); check(f'Stash, Enter {how}: nothing is put aside', not sent and box.count()==1 and box.get_by_role('button',name='Metti da parte le modifiche').is_enabled() and p.evaluate('document.activeElement.tagName')=='H2', (sent,box.count(),p.evaluate('document.activeElement.tagName'))); p.keyboard.press('Escape'); expect(box).to_have_count(0)
    # Taken back, its line goes: the keyboard does not pass to what would put it aside again.
    p.unroute('**/git/',refused); g('stash','push','-qm','for later'); fresh(); aside.click(); back=box.get_by_role('button',name='Riprendi',exact=True); back.focus(); p.keyboard.press('Enter'); expect(back).to_have_count(0); p.wait_for_timeout(500); p.keyboard.press('Enter'); p.wait_for_timeout(800)
    check('a stash taken back stays so', g('stash','list')=='' and (R/'a.txt').read_text()=='changed\n', (sent,g('stash','list'))); p.keyboard.press('Escape'); expect(box).to_have_count(0); g('checkout','-q','--','a.txt'); p.route('**/git/',refused)

    # The window of the branches: the first click opens a row and closes the one above.
    def window(): p.locator('.status .branch').click(); rows.first.wait_for()
    wrong=[]; tried=[]; fresh(); window(); inner=rows.locator('> span').all_inner_texts(); p.keyboard.press('Escape')
    for above in ('','mine/01','origin/main','team/main'):
        for at,text in enumerate(inner):
            if text in ('main','origin/main','team/main',above) or at%2 and not above: continue
            expect(box).to_have_count(0); sent.clear(); window()
            if above: rows.nth(inner.index(above)).click(); inside.locator('li.open').wait_for()
            if not (place:=seen(rows.nth(at),inside)): p.keyboard.press('Escape'); continue
            tried.append(above); twice(place); within(lambda: sent,3)
            if sent!=[('switch',text)]: wrong.append((above,text,sent[:],box.locator('h2').all_inner_texts()))
            while box.count(): p.keyboard.press('Escape'); p.wait_for_timeout(50)
    check('window: a double click goes to the branch of the first click', len(tried)>10 and set(tried)=={'','mine/01','origin/main','team/main'} and not wrong, (len(tried),sorted(set(tried)),len(wrong),wrong[:4]))
    sent.clear(); window(); last=rows.nth(inner.index('team/main')); last.scroll_into_view_if_needed(); twice(last.bounding_box()); opened=inside.locator('li.open'); check('window: where one cannot go the reason is in sight', not sent and opened.locator('.why').all_inner_texts()==[TAKEN] and bool(seen(opened,inside)), (sent,opened.all_inner_texts())); p.keyboard.press('Escape')

    # While git works, a double click does not start a second command.
    for where,open_it,place,row in (('column',lambda: None,column,lambda: names.nth(all_names.index('mine/03'))),('window',window,box,lambda: rows.nth(inner.index('mine/03')))):
        fresh(); open_it(); held=[]; hold=lambda route: held.append(route) if route.request.method=='POST' else route.fallback(); p.route('**/git/',hold); place.get_by_role('button',name='Fetch',exact=True).click(); within(lambda: held); twice(row().bounding_box()); p.wait_for_timeout(500); check(f'{where}: while git works a double click starts nothing', [action for action,_ in sent]==['fetch'], sent); p.unroute('**/git/',hold); [route.fulfill(status=409,json={'detail':'Not now.'}) for route in held]; p.keyboard.press('Escape') if where=='window' else None

    # Where there is no column the reason has its command too.
    for width in (768,375,320):
        p.set_viewport_size({'width':width,'height':800}); p.reload(); tools=p.locator('.window-tools').filter(has=p.locator('#log-ref')); tools.wait_for(); p.select_option('#log-ref','team/main'); new=tools.get_by_role('button',name='Nuovo branch da qui',exact=True); check(f'{width}: the reason and its command', within(lambda: tools.locator('.why').all_inner_texts()==[TAKEN]) and new.count()==1 and new.bounding_box()['x']+new.bounding_box()['width']<=width, tools.inner_text()); p.screenshot(path=OUT/f'twoclicks-why-{width}.png')
        if new.count(): new.click(); box.wait_for(); check(f'{width}: and it starts from there', box.locator('code').inner_text()=='team/main', box.inner_text()); p.keyboard.press('Escape')
    b.close()
check('no error in the page', not broken, broken)
print('failed:',failed)
