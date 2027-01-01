"""A merge with conflicts, from the band to the commit: by hand, with the agent, giving up. Both themes, every width."""
import os, pathlib, shutil, subprocess, sys
from playwright.sync_api import sync_playwright, expect
from measure import COVERED
R=pathlib.Path('/tmp/conflictdemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); shutil.rmtree(R,ignore_errors=True); R.mkdir()
def g(*a, ok=True): return subprocess.run(['git',*a],cwd=R,text=True,capture_output=True,check=ok).stdout.strip()
BASE='"""Prices of a basket."""\n\n\ndef total(lines):\n    return sum(line.price for line in lines)\n\n\ndef count(lines):\n    """How many things, not how many rows."""\n    return sum(line.quantity for line in lines)\n\n\ndef shipping(country):\n    return 5\n\n\ndef label(lines):\n    return f"{len(lines)} items"\n'
OURS=BASE.replace('line.price for','line.price * line.quantity for').replace('return 5','return 5 if country == "IT" else 12')
THEIRS=BASE.replace('line.price for','line.price - line.discount for').replace('return 5','return 0')
def write(**files): [(R/name.replace('_','.')).write_text(text) for name,text in files.items()]
g('init','-q','-b','main'); g('config','user.name','Dev'); g('config','user.email','dev@example.com')
write(basket_py=BASE,legacy_txt='old rules\n',notes_md='# Notes\n'); (R/'prices.db').write_bytes(b'\0base'); g('add','-A'); g('commit','-qm','feat: basket')
g('switch','-qc','feature/coupons'); write(basket_py=THEIRS); (R/'legacy.txt').unlink(); (R/'prices.db').write_bytes(b'\0coupons'); g('commit','-qam','feat: coupons')
g('switch','-q','main'); write(basket_py=OURS,legacy_txt='old rules, revised\n',notes_md='# Notes\n\n<<<<<<< HEAD\nthis is how git marks a conflict\n=======\nand this is the other side\n>>>>>>> other\n'); (R/'prices.db').write_bytes(b'\0quantities'); g('commit','-qam','feat: quantities')
failed=[]; broken=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
CONTRAST="""(sel) => [...document.querySelectorAll(sel)].filter((e) => e.checkVisibility() && e.textContent.trim() && !e.disabled).map((e) => {
  const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), px = (...all) => { c.clearRect(0, 0, 1, 1); for (const x of all) { c.fillStyle = x; c.fillRect(0, 0, 1, 1); } return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const under = []; for (let n = e; n; n = n.parentElement) under.unshift(getComputedStyle(n).backgroundColor); const back = px(...under), fore = px(...under, getComputedStyle(e).color);
  const l = (v) => { const [r, g, b] = v.map((x) => { x /= 255; return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; }; const [a, b] = [l(back), l(fore)];
  return [Math.round((Math.max(a, b) + .05) / (Math.min(a, b) + .05) * 100) / 100, e.textContent.trim().slice(0, 30)]; }).sort((a, b) => a[0] - b[0])[0]"""
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=12000); p.on('pageerror',lambda e:broken.append(str(e)))
    p.route('**/api/providers/', lambda route: route.fulfill(json=[]) if route.request.method=='GET' else route.continue_())
    def ready(route): answer=route.fetch(); route.fulfill(response=answer,json=[{**project,'run_configs':[{'name':'Avvio','type':'shell','command':'true','interpreter':''}]} for project in answer.json()])
    p.route('**/api/projects/',lambda route: ready(route) if route.request.method=='GET' else route.fallback())  # something to start
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','conflicts'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    band=p.locator('.unfinished'); code=p.locator('.cm-content:visible'); bars=p.locator('.conflict-bar:visible'); row=lambda name: band.locator('li',has_text=name); text=lambda name='basket.py': (R/name).read_text()
    def merge():
        p.click('.menubar >> text=Git'); p.locator('.menubar .menu button',has_text='Merge…').click(); p.locator('.branches .name',has_text='feature/coupons').first.dblclick(); expect(band).to_contain_text('3 file da risolvere')
    merge()
    # The band: what is left to do, and nothing that can only be refused.
    check('the band lists both files', row('basket.py').inner_text().split()==['basket.py','da','risolvere'] and 'da risolvere' in row('legacy.txt').inner_text(), band.inner_text()); more=band.get_by_role('button',name='Continua merge'); check('Continue waits', more.is_disabled()); check('without a model nobody offers an agent', band.locator('text=Risolvi con').count()==0)
    row('basket.py').locator('button').click(); bars.first.wait_for(); check('the marks of git are not shown', '<<<<<<<' not in code.inner_text() and '=======' not in code.inner_text(), code.inner_text()[:80]); check('each conflict says whose the versions are', 'Conflitto 1 di 2' in bars.nth(0).inner_text() and 'main' in bars.nth(0).inner_text() and 'feature/coupons' in bars.nth(1).inner_text(), bars.all_inner_texts())
    p.wait_for_timeout(2500); check('no tool complains of the marks', p.locator('.cm-lintRange').count()==0); check('the keyboard is on the first command', p.evaluate("document.activeElement.textContent")=='Usa questa', p.evaluate("document.activeElement.textContent"))
    for theme in ('light','dark'):
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(250); p.screenshot(path=OUT/f'conflicts-{theme}.png')
        for what in ('.conflict-bar :is(small, b, button)','.unfinished :is(b, span, small, button)',':is(.conflict-ours, .conflict-theirs), :is(.conflict-ours, .conflict-theirs) span'): worst=p.evaluate(CONTRAST,what); check(f'{theme}: {what.split(" ")[0][:16]} is read', worst[0]>=4.5, worst)
    # A choice is one step, that undo takes back.
    use=lambda name: p.locator('.conflict-bar:visible').get_by_role('button',name=name,exact=True)
    use('Usa tutte e due le versioni, una dopo l\'altra').first.click(); check('both versions, one after the other', 'line.price * line.quantity for line in lines)\n    return sum(line.price - line.discount' in code.inner_text(), code.inner_text()[:260]); expect(bars.first).to_contain_text('Conflitto'); check('one conflict is left', 'di 2' not in bars.first.inner_text())
    p.keyboard.press('ControlOrMeta+z'); expect(bars.first).to_contain_text('Conflitto 1 di 2'); check('undo brings the conflict back', True); use('Usa la versione di main').first.click(); expect(bars.first).not_to_contain_text('di 2')
    p.click('.menubar >> text=Git'); p.locator('.menubar .menu button',has_text='Prossimo conflitto').click(); p.wait_for_timeout(200); check('the menu goes to the next one', p.evaluate("document.activeElement.closest('.conflict-bar')?.className.includes('ours')")); use('Usa la versione di feature/coupons').click(); expect(bars).to_have_count(0); expect(row('basket.py')).to_contain_text('risolto'); expect(row('basket.py')).not_to_contain_text('da risolvere')
    check('the file has what was chosen', text()==BASE.replace('line.price for','line.price * line.quantity for').replace('return 5','return 0'), text())
    # A file that is not text: one version or the other, and Banco says how to take the one it has no button for.
    one=p.locator('.notice.waits:not(.unfinished):visible'); row('prices.db').locator('button').click(); p.locator('.empty:visible',has_text='File binario').wait_for(); check('a file that is not text can be resolved', one.count()==1 and 'non si può risolvere qui' in one.inner_text(), one.all_inner_texts()); command=one.locator('code').inner_text(); check('the command for the other version', command=="git checkout --theirs -- 'prices.db' && git add -- 'prices.db'", command)
    subprocess.run(command,shell=True,cwd=R,check=True,capture_output=True); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(row('prices.db')).to_contain_text('risolto'); expect(row('prices.db')).not_to_contain_text('da risolvere'); check('that command does what it says', (R/'prices.db').read_bytes()==b'\0coupons')
    # Without marks: a file deleted on one side only.
    row('legacy.txt').locator('button').click(); expect(one).to_contain_text('git ha lasciato una sola delle due versioni'); p.screenshot(path=OUT/'conflicts-one.png'); size=p.viewport_size; p.keyboard.press('ControlOrMeta+Shift+F12')
    for width in (375,320): p.set_viewport_size({'width':width,'height':800}); p.wait_for_timeout(300); check(f'at {width} the choice of a version is not under its buttons', one.is_visible() and p.evaluate(COVERED)==[], (one.is_visible(),p.evaluate(COVERED))); p.screenshot(path=OUT/f'conflicts-one-{width}.png')
    p.set_viewport_size(size); p.wait_for_timeout(300); p.click('.menubar >> text=Vista'); p.locator('.menubar .menu button',has_text='Conversazione').first.click(); 
    # While git works nothing else starts, and a refusal leaves the file to be resolved. To delete it opens a question, that waits by itself: below.
    held=[]; p.route('**/git/',lambda route: held.append(route) if route.request.method=='POST' else route.continue_()); on=lambda: [x.inner_text() for x in [*one.locator('button').all(),*band.locator('button:not(.link)').all()] if x.is_enabled() and x.inner_text()!='Elimina il file']; was=on(); one.locator('text=Usa la versione di main').click(); p.wait_for_timeout(500); check('one version: while git works nothing else starts', len(held)==1 and not on(), (len(held),on()))
    [route.fulfill(status=409,json={'detail':'git ha detto di no'}) for route in held]; p.wait_for_timeout(1500); told=' '.join(p.locator('.notice').all_inner_texts()); check('one version: a refusal is told and the file is still to resolve', 'git ha detto di no' in told and on()==was and 'da risolvere' in row('legacy.txt').inner_text(), (told[-120:],on())); p.unroute('**/git/')
    one.locator('text=Usa la versione di main').click(); expect(band).to_contain_text('Tutto risolto.'); check('the file is still there', text('legacy.txt')=='old rules, revised\n'); expect(more).to_be_enabled(); check('now Continue is the thing to do', True)
    # What was done stays in reach, to be read again.
    p.reload(); expect(row('basket.py')).to_contain_text('risolto'); check('the list is still there after a reload', row('legacy.txt').count()==1)
    asked=[]; history=lambda route: (asked.append(1), route.fulfill(json=[])) if 'version=' in route.request.url else route.fulfill(json=[{'id':f'v{n}','date':'2026-12-27T10:00:00Z','label':'Prima'} for n in range(210)])
    p.route('**/history/?path=legacy.txt*',history); row('legacy.txt').locator('button').click(); p.locator('dialog .versions').wait_for(); check('a file without marks is not looked for in every version', 0<len(asked)<=41, len(asked)); p.locator('dialog header button').click(); p.unroute('**/history/?path=legacy.txt*',history)
    # An older conflict of the same file is not this one: the reading ends where git stopped this time.
    MARKS=[{'kind':'hunk','old':None,'new':None,'text':'@@ -1,5 +0,0 @@'}]+[{'kind':'del','old':n+1,'new':None,'text':x} for n,x in enumerate(['<<<<<<< HEAD','old','=======','older','>>>>>>> other'])]
    past=lambda route: route.fulfill(json=[{'path':'legacy.txt','status':'modified','truncated':False,'lines':[] if 'version=v1' not in route.request.url else MARKS}] if 'version=' in route.request.url else [{'id':i,'date':'2026-12-27T10:00:00Z','label':'Prima'} for i in ('v3','m2','v1')])
    p.route('**/history/?path=legacy.txt*',past); row('legacy.txt').locator('button').click(); p.locator('dialog .versions, dialog .chosen').first.wait_for(); check('an older conflict is not taken for this one', p.locator('dialog .chosen').count()==0, p.locator('dialog').inner_text()[:200]); p.locator('dialog header button').click(); p.unroute('**/history/?path=legacy.txt*',past)
    row('basket.py').locator('button').click(); again=p.locator('dialog'); chosen=again.locator('.chosen'); chosen.first.wait_for(); check('every conflict of before, one after the other', chosen.count()==2 and 'Conflitto 2 di 2' in chosen.nth(1).inner_text(), chosen.all_inner_texts()); check('the two versions, and between them what is in the file', chosen.first.locator('h4').all_inner_texts()==['main','Adesso nel file','feature/coupons'] and all(x in again.inner_text() for x in ('return 5 if country','line.price - line.discount')) and '<<<<' not in again.inner_text(), again.inner_text()[:400]); check('it says which one was taken', all('Nel file: ' in x for x in chosen.all_inner_texts()), chosen.all_inner_texts())
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'conflicts-again-{theme}.png')
    p.set_viewport_size({'width':375,'height':800}); p.wait_for_timeout(200); check('375: one version under the other, none cut', again.evaluate("e => e.scrollWidth <= e.clientWidth + 1 && [...e.querySelectorAll('.sides > div')].every((x) => x.getBoundingClientRect().width > 250)")); p.screenshot(path=OUT/'conflicts-again-375.png'); p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(200)
    again.get_by_role('button',name='Tutte le versioni del file').click(); expect(p.locator('dialog .history-diff')).to_contain_text('return 5 if country'); p.locator('dialog header button').click()
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'conflicts-done-{theme}.png')
    # A file that only talks about conflicts is text.
    p.keyboard.press('ControlOrMeta+1') if not p.locator('.tree').count() else None; p.locator('.tree [role=treeitem]',has_text='notes.md').first.dblclick(); p.wait_for_timeout(500); check('marks that are text stay text', bars.count()==0)
    # A second thought: the conflict opens again as git left it.
    row('basket.py').locator('button').click(); p.locator('dialog').get_by_role('button',name='Riapri il conflitto').click(); expect(p.locator('dialog')).to_have_count(0); expect(row('basket.py')).to_contain_text('da risolvere'); check('the conflict is open again', text().count('<<<<<<<')==2, text())
    # Giving up asks first, and what was corrected is not lost.
    band.locator('text=Annulla merge').click(); dialog=p.locator('dialog'); check('giving up asks first', 'storia locale' in dialog.inner_text() and g('rev-parse','-q','--verify','MERGE_HEAD')!='', dialog.inner_text()); dialog.locator('.danger').click(); expect(band).to_have_count(0); check('the branch is as before', text()==OURS)
    # With a model, the agent gets a request that can be read and changed.
    p.unroute('**/api/providers/'); p.reload(); p.locator('#message').wait_for()
    merge(); check('after giving up, the list starts again', row('basket.py').count()==1 and 'da risolvere' in row('basket.py').inner_text()); band.locator("text=Risolvi con l'agente").click(); p.locator('#message').wait_for(); asked=p.input_value('#message'); check('the agent is asked to keep both intents, and not to close', all(x in asked for x in ('basket.py, legacy.txt, prices.db','tutte e due le intenzioni','Non fare git add')), asked); check('nothing is sent by itself', p.locator('.talk article').count()==0); p.fill('#message','')
    # Whoever resolves outside, and adds too early, does not commit the marks.
    g('add','basket.py'); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.wait_for_timeout(800); check('marks added to git are still a conflict', 'da risolvere' in row('basket.py').inner_text() and more.is_disabled(), band.inner_text())
    row('basket.py').locator('button').click(); bars.first.wait_for()
    for width,height in ((1440,900),(1024,768),(768,1024),(720,450),(375,800),(320,800)):
        p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300)
        if width<900 and p.locator('.right').count(): p.locator('.bar [aria-label="Conversazione"]').click(); p.wait_for_timeout(200)
        out=p.evaluate("(width) => [...document.querySelectorAll('.conflict-bar button')].filter((e) => e.getBoundingClientRect().right > width).map((e) => e.textContent)",width); check(f'{width}: the choices are in sight', bars.first.is_visible() and not out, out); over=p.evaluate("[document.documentElement, ...document.querySelectorAll('.unfinished, .conflict-bar')].filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.className + ' ' + e.scrollWidth + '>' + e.clientWidth)"); check(f'{width}: nothing sticks out', not over, over); p.screenshot(path=OUT/f'conflicts-{width}.png')
    p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300)
    while bars.count(): use('Usa la versione di main').first.click(); p.wait_for_timeout(200)
    # The list changes before the first choice is over: what cannot be done yet is not offered.
    held=[]; p.route('**/api/tasks/*/files/',lambda route: held.append(route) if route.request.method=='GET' else route.continue_())
    taking=[]; p.route('**/git/',lambda route: taking.append(route) if route.request.method=='POST' else route.continue_())
    row('prices.db').locator('button').click(); one.locator('text=Usa la versione di main').click()
    row('legacy.txt').locator('button').click(); expect(one).to_contain_text('git ha lasciato una sola'); check('no version is taken under a command', one.get_by_role('button',name='Usa la versione').is_disabled()); [route.continue_() for route in taking]; p.unroute('**/git/'); expect(row('prices.db')).not_to_contain_text('da risolvere')
    one.locator('text=Elimina il file').click(); sure=p.locator('dialog .danger')
    check('the answer waits for what is not over', sure.is_disabled() and (R/'legacy.txt').exists());
    said=p.locator('dialog [role=status]:not(.notice)'); check('why it waits is said where it is announced', said.all_inner_texts()==["Aspetto che finisca l'azione in corso."], said.all_inner_texts())
    ask=p.locator('dialog[open]').last; why="Aspetto che finisca l'azione in corso."
    check('a button that waits says why', why in ask.inner_text() and sure.get_attribute('aria-describedby') is not None, ask.inner_text())
    for theme in ('light','dark'):  # waiting is not gone: its words are read, at rest and under the pointer
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(250)
        for state,reach in (('at rest',lambda: p.mouse.move(0,0)),('under the pointer',sure.hover)):
            reach(); p.wait_for_timeout(100); worst=p.evaluate(CONTRAST,'dialog .danger'); check(f'{theme}: its words are read {state}', worst[0]>=4.5, worst)
    # A command of the keyboard is refused in the meantime: the page behind the window is not read, so it is said in the window.
    p.keyboard.press('Shift+F10'); p.wait_for_timeout(400); told=p.locator('dialog [role=status] .grow'); check('with a window open a refusal is said in it', told.all_inner_texts()==["L'ultimo comando non è partito: quello prima era ancora in corso. Se ti serve ancora, ripetilo."], (told.all_inner_texts(), p.locator('.notice').all_inner_texts()))
    [route.continue_() for route in held]; held.clear(); p.unroute('**/api/tasks/*/files/'); expect(sure).to_be_enabled()
    check('and says no more once it can', why not in ask.inner_text(), ask.inner_text())
    # The refusal of another command does not take the place of how this one ended: both are said.
    both=p.locator('.notice[role=status]').all_inner_texts(); check('a version chosen is told, also after a refusal', any('Versione scelta.' in text for text in both) and any('non è partito' in text for text in both), both)
    # With the keyboard: the place is kept while the action runs, and a second Enter does nothing.
    acts=[]; hold=lambda route: acts.append(route) if route.request.method!='GET' else route.fallback(); p.route('**/api/tasks/**',hold); sure.focus(); p.keyboard.press('Enter'); p.wait_for_timeout(400); p.keyboard.press('Enter'); p.wait_for_timeout(200)
    check('its own action is not one to wait for', why not in ask.inner_text(), ask.inner_text())
    p.keyboard.press('Shift+F10'); p.wait_for_timeout(200); check('the ring of the keyboard does not fade with the answer', sure.evaluate('(e) => getComputedStyle(e).opacity')=='1', sure.evaluate('(e) => getComputedStyle(e).opacity'))
    check('the keyboard stays on the answer while it is done', sure.evaluate('(e) => document.activeElement === e') and sure.is_disabled() and len(acts)==1, (p.evaluate('document.activeElement.tagName'),len(acts))); [route.continue_() for route in acts]; p.unroute('**/api/tasks/**',hold); expect(band).to_contain_text('Tutto risolto.'); expect(p.locator('dialog')).to_have_count(0); left=p.locator('.notice[role=status]:visible > .grow').all_inner_texts(); check('what was refused is still said once the window is closed', any('non è partito' in text for text in left), left); taking.clear(); p.route('**/git/',lambda route: taking.append(route) if route.request.method=='POST' else route.continue_()); more.click(); p.wait_for_timeout(300); check('Continue is asked once', len(taking)==1 and more.is_disabled(), len(taking)); [route.continue_() for route in taking]; p.unroute('**/git/'); expect(band).to_have_count(0); check('the merge is made, with two parents and no marks', len(g('log','-1','--format=%P').split())==2 and '<<<<' not in g('show','HEAD:basket.py') and not (R/'legacy.txt').exists(), g('log','-1','--format=%P %s'))
    # In a rebase "ours" is the branch one goes to.
    g('switch','-q','feature/coupons'); g('switch','-qc','topic','HEAD~1'); (R/'basket.py').write_text(THEIRS.replace('discount','rebate')); g('commit','-qam','feat: rebates'); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(p.locator('.status .branch')).to_contain_text('topic'); g('rebase','feature/coupons',ok=False); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(band).to_contain_text('Rebase in corso'); row('basket.py').locator('button').click(); bars.first.wait_for(); check('in a rebase the names tell the truth', 'Già nel branch' in bars.nth(0).inner_text() and 'feat: rebates' in bars.nth(1).inner_text(), bars.all_inner_texts()); p.screenshot(path=OUT/'conflicts-rebase.png')
    # A command of the keyboard can start something while the confirmation is already open: the line comes then, and nothing moves.
    p.keyboard.press('ControlOrMeta+1') if not p.locator('.tree').count() else None; p.locator('.tree [role=treeitem]',has_text='basket.py').first.click(button='right'); p.locator('.menu [role=menuitem]',has_text='Elimina').click()
    spot=lambda: [sure.bounding_box()[side] for side in ('x','y')]; still=lambda before: all(abs(now-then)<1 for now,then in zip(spot(),before))
    for width in (1440,320):
        p.set_viewport_size({'width':width,'height':900}); p.wait_for_timeout(300); runs=[]; p.route('**/api/tasks/*/run-line/',lambda route: runs.append(route))
        check(f'{width}: nothing is said while nothing runs', said.all_inner_texts()==[''], said.all_inner_texts())
        before=spot(); p.keyboard.press('Shift+F10'); expect(sure).to_have_attribute('aria-disabled','true'); p.wait_for_timeout(200)
        check(f'{width}: a line that comes later is announced', said.all_inner_texts()==[why], (said.all_inner_texts(), ask.inner_text()))
        check(f'{width}: the button stays in its place when the line comes', still(before), (before, spot()))
        [route.fulfill(json={'text':'true'}) for route in runs]; expect(sure).to_have_attribute('aria-disabled','false'); p.wait_for_timeout(200)
        check(f'{width}: and when it goes', still(before), (before, spot()))
        p.unroute('**/api/tasks/*/run-line/')
    p.keyboard.press('Escape'); p.set_viewport_size({'width':1440,'height':900})
    check('no error in the page', not broken, broken[:2]); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
