"""The lines next to the history: branches that leave and come back, many of them, both themes, every width, and where there is nothing to draw."""
import os, pathlib, shutil, subprocess
from playwright.sync_api import sync_playwright, expect
R=pathlib.Path('/tmp/graphdemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); failed=[]; broken=[]
shutil.rmtree(R,ignore_errors=True); R.mkdir(); day=[0]
def g(*a):
    # A minute for each command: the order of the history is the one written here.
    day[0]+=1; when=f'2026-11-{1+day[0]//1440:02}T{day[0]//60%24:02}:{day[0]%60:02}:00+00:00'
    return subprocess.run(['git',*a],cwd=R,text=True,capture_output=True,check=True,env={**os.environ,'GIT_AUTHOR_DATE':when,'GIT_COMMITTER_DATE':when}).stdout.strip()
def commit(message, name=''):
    if name: (R/name).write_text(message+'\n'); g('add','-A')
    g('commit','-q','--allow-empty','-m',message)
g('init','-q','-b','main'); g('config','user.name','Dev One'); g('config','user.email','dev@example.com')
commit('feat: basket','basket.py'); g('switch','-qc','left'); commit('feat: left behind'); g('switch','-q','main')
for n in range(90): commit(f'chore: step {n}')
g('switch','-qc','feature/coupons'); commit('feat: coupons on the total','coupons.py'); g('switch','-q','main'); commit('fix: round the total','basket.py'); g('merge','-q','--no-edit','feature/coupons')
for n in range(10): g('switch','-qc',f'work/{n}','main'); commit(f'feat: work {n}')
for n in range(10): g('switch','-q',f'work/{n}'); commit(f'feat: more work {n}')
g('switch','-q','main'); commit('docs: notes','notes.md')
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
def within(ok, seconds=3):
    for _ in range(seconds*10):
        if ok(): return True
        p.wait_for_timeout(100)
    return False
# The colour of every line and dot against what is behind it, the lowest one.
CONTRAST="""(row) => { const c = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), px = (...all) => { c.clearRect(0, 0, 1, 1); for (const x of all) { c.fillStyle = x; c.fillRect(0, 0, 1, 1); } return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3); };
  const l = (v) => { const [r, g, b] = v.map((x) => { x /= 255; return x <= .04045 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
  const under = []; for (let n = row; n; n = n.parentElement) under.unshift(getComputedStyle(n).backgroundColor); const back = l(px(...under));
  return Math.min(...[...row.querySelectorAll('.lines > *')].map((e) => { const fore = l(px(...under, getComputedStyle(e).stroke)); return Math.round((Math.max(back, fore) + .05) / (Math.min(back, fore) + .05) * 100) / 100; })); }"""
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(10000); expect.set_options(timeout=10000); p.on('pageerror',lambda e:broken.append(str(e)))
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','graph'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.tree [role=treeitem]').first.wait_for(); p.locator('.stripe [aria-label^="Git"]').click()
    rows=p.locator('.log-rows button[data-row]'); lines=p.locator('.log-rows .lines'); line=lambda text: rows.filter(has_text=text).first; mine=lambda text: 'mine' in (line(text).locator('.lines circle').get_attribute('class') or ''); column=lambda text: float(line(text).locator('.lines circle').get_attribute('cx'))
    expect(rows).to_have_count(100); check('every commit has its lines', lines.count()==100, lines.count())
    # Each row draws its own piece: together they are lines without breaks.
    gaps=p.evaluate("() => { const all = [...document.querySelectorAll('.log-rows .lines')].map((e) => e.getBoundingClientRect()); return all.slice(1).map((e, n) => Math.abs(e.top - all[n].bottom)).filter((gap) => gap > .5); }"); check('without breaks between the rows', not gaps, gaps[:5])
    check('what is in the branch is told from the rest', [mine(x) for x in ('docs: notes','feat: coupons on the total','fix: round the total','feat: more work 3','feat: work 3')]==[True,True,True,False,False]); check('also without colours: a full dot, and an empty one', line('docs: notes').locator('circle').evaluate('e => getComputedStyle(e).fill')!=line('feat: work 3').locator('circle').evaluate('e => getComputedStyle(e).fill'))
    check('the branch goes down straight, first of all', {column(x) for x in ('docs: notes','Merge branch','fix: round the total','chore: step 89')}=={7.0} and column('feat: coupons on the total')>7, [column(x) for x in ('docs: notes','Merge branch','fix: round the total','feat: coupons on the total')])
    check('who does not see the lines hears of a merge', 'Commit di merge' in line('Merge branch').text_content() and lines.first.get_attribute('aria-hidden')=='true' and 'Commit di merge' not in line('docs: notes').text_content(), line('Merge branch').text_content())
    # What is read aloud, as the browser gives it: the words do not run into each other.
    heard=line('Merge branch').aria_snapshot(); check('its words are read apart', "Commit di merge Merge branch" in heard, heard); heard=line('docs: notes').aria_snapshot(); check('also after the name of a branch', 'main docs: notes' in heard, heard)
    # Many branches together: the title keeps its room.
    wide=lines.first.bounding_box()['width']; check('ten branches do not push the titles away', wide<=98, wide); check('the lines without a place of their own are dashed', p.locator('.lines path[stroke-dasharray]').count()>0)
    # The line that left at the first commit goes on when the older ones come.
    p.get_by_role('button',name='Altri commit').click(); within(lambda: rows.count()>100); total=int(g('rev-list','--count','--all')); check('older commits go on with the same lines', rows.count()==total==lines.count() and not mine('feat: left behind') and mine('feat: basket') and column('feat: basket')==7, (rows.count(),total,column('feat: basket')))
    check('no line is left after the first commit', line('feat: basket').locator('path').evaluate_all("all => all.every((e) => !e.getAttribute('d').includes('26'))"))
    for theme in ('light','dark'):
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); one=line('Merge branch'); one.scroll_into_view_if_needed(); p.mouse.move(5,5); found={'rest':one.evaluate(CONTRAST)}; one.hover(); found['hover']=one.evaluate(CONTRAST); one.click(); p.mouse.move(5,5); found['open']=one.evaluate(CONTRAST); check(f'{theme}: the lines are seen in every state', min(found.values())>=3, found)
        p.locator('.log-rows').evaluate('e => e.scrollTo(0, 0)'); p.screenshot(path=OUT/f'graph-{theme}.png')
        for width,height in ((1440,900),(1280,800),(1024,768)):
            p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300); cut=p.evaluate("() => [...document.querySelectorAll('.log-rows .subject > span:last-child')].filter((e) => e.scrollWidth > e.clientWidth).map((e) => e.innerText)"); check(f'{theme} {width}: the titles are read whole', lines.count()==rows.count()==total and not cut, cut[:3]); p.screenshot(path=OUT/f'graph-{theme}-{width}.png')
        p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300)
    # A window opened again: narrow, it takes the page.
    def again(width, height): p.set_viewport_size({'width':width,'height':height}); p.reload(); p.locator('.stripe [aria-label^="Git"]').wait_for(); within(lambda: rows.count()>0,2) or p.locator('.stripe [aria-label^="Git"]').click(); rows.first.wait_for()
    for width,height in ((1023,768),(768,1024)): again(width,height); check(f'{width}: no lines where the title needs the room', lines.count()==0 and rows.count()==100, (lines.count(),rows.count())); p.screenshot(path=OUT/f'graph-{width}.png')
    p.emulate_media(color_scheme='light'); again(1440,900); lines.first.wait_for()
    # Where some parents are missing a line would say what is not true.
    field=p.locator('#log-text'); field.fill('work'); field.press('Enter'); within(lambda: rows.count()==20); check('a search has no lines', rows.count()==20 and lines.count()==0, (rows.count(),lines.count())); field.fill(''); check('without it they are back', within(lambda: lines.count()>=100), lines.count())
    g('switch','-q','--detach','work/3'); p.reload(); lines.first.wait_for(); check('on no branch, it starts from the commit one is on', mine('feat: more work 3') and column('feat: more work 3')==7 and not mine('docs: notes')); g('switch','-q','main')
    p.reload(); lines.first.wait_for(); (R/'notes.md').write_text('changed\n'); p.reload(); own=p.locator('.log-rows li.mine'); own.wait_for(); lines.first.wait_for(); left=lambda place: place.locator('.subject').bounding_box()['x']; check('what is not committed yet is in line with the titles', abs(left(own)-left(rows.first))<=1, (left(own),left(rows.first))); p.screenshot(path=OUT/'graph-changes.png')
    p.locator('.branch-column li',has_text='work/3').locator('.name').click(); within(lambda: 'more work 3' in rows.first.inner_text()); full=p.locator('.lines circle.mine'); check('one branch alone: all that is shown is in it', full.count()==lines.count()==rows.count(), (full.count(),lines.count(),rows.count())); p.screenshot(path=OUT/'graph-one.png')
    # A merge has two histories behind it: which one to bring would be a guess.
    p.locator('.branch-column .name',has_text='Tutti i branch').click(); expect(rows).to_have_count(100); line('Merge branch').click(button='right'); menu=p.locator('.menu[role=menu]'); menu.wait_for(); check('a merge is not brought here, nor undone', menu.get_by_role('menuitem').all_inner_texts()==['Copia hash','Nuovo branch da qui'], menu.get_by_role('menuitem').all_inner_texts()); p.keyboard.press('Escape')
    # Where lines share a place, the one of the branch is over the others.
    check('the line of the branch is drawn over the others', p.evaluate("[...document.querySelectorAll('.log-rows .lines')].every((e) => { const mine = [...e.querySelectorAll('path')].map((path) => path.classList.contains('mine')); return !mine.slice(mine.indexOf(true)).includes(false) || !mine.includes(true); })"))
    # Without a remote there is no push to warn about.
    p.locator('.branch-column li',has_text='work/3').locator('.icon').click(); menu.get_by_text('Rebase di main su questo').click(); asked=p.locator('dialog'); asked.wait_for(); check('without a remote, a rebase does not speak of it', 'hash' in asked.inner_text() and 'push' not in asked.inner_text(), asked.inner_text()); p.keyboard.press('Escape'); expect(asked).to_have_count(0)
    b.close()
check('no error in the page', not broken, broken)
print('failed:',failed)
