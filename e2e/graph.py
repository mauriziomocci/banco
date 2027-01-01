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
for n in range(14): g('switch','-qc',f'work/{n}','main'); commit(f'feat: work {n}')
LONG='feat(orders): ask again for the address when the parcel has come back'; BARE='fix(orders): say which parcel came back, and when, to whom sent it out'
for n in range(14): g('switch','-q',f'work/{n}'); commit(f'feat: more work {n}')
g('switch','-q','work/3'); (R/'long.txt').write_text('\n'.join(f'line {n}' for n in range(60))+'\n'); g('add','-A'); commit(BARE); (R/'long.txt').write_text('one line\n'*60); g('add','-A'); commit(LONG); g('switch','-q','main'); commit('docs: notes','notes.md')
for name in ('v1.0','v1.0.1','stable','release-candidate'): g('tag',name,'work/3')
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
    rows=p.locator('.log-rows button[data-row]'); lines=p.locator('.log-rows .lines'); line=lambda text: rows.filter(has_text=text).first; mine=lambda text: 'mine' in (line(text).locator('.lines circle').get_attribute('class') or ''); column=lambda text: float(line(text).locator('.lines circle').evaluate('(e) => parseFloat(getComputedStyle(e).cx)'))
    expect(rows).to_have_count(100); check('every commit has its lines', lines.count()==100, lines.count())
    # Each row draws its own piece: together they are lines without breaks.
    GAPS="() => { const all = [...document.querySelectorAll('.log-rows .lines')].map((e) => e.getBoundingClientRect()); return all.slice(1).map((e, n) => Math.abs(e.top - all[n].bottom)).filter((gap) => gap > .5); }"; gaps=p.evaluate(GAPS); check('without breaks between the rows', not gaps, gaps[:5])
    check('what is in the branch is told from the rest', [mine(x) for x in ('docs: notes','feat: coupons on the total','fix: round the total','feat: more work 3','feat: work 3')]==[True,True,True,False,False]); check('also without colours: a full dot, and an empty one', line('docs: notes').locator('circle').evaluate('e => getComputedStyle(e).fill')!=line('feat: work 3').locator('circle').evaluate('e => getComputedStyle(e).fill'))
    check('the branch goes down straight, first of all', {column(x) for x in ('docs: notes','Merge branch','fix: round the total','chore: step 89')}=={7.0} and column('feat: coupons on the total')>7, [column(x) for x in ('docs: notes','Merge branch','fix: round the total','feat: coupons on the total')])
    check('who does not see the lines hears of a merge', 'Commit di merge' in line('Merge branch').text_content() and lines.first.get_attribute('aria-hidden')=='true' and 'Commit di merge' not in line('docs: notes').text_content(), line('Merge branch').text_content())
    # What is read aloud, as the browser gives it: the words do not run into each other.
    heard=line('Merge branch').aria_snapshot(); check('its words are read apart', "Commit di merge Merge branch" in heard, heard); heard=line('docs: notes').aria_snapshot(); check('also after the name of a branch', 'main docs: notes' in heard, heard)
    # More branches than places: where the places end a commit is a dot alone, because a line would join commits that have nothing to do with each other.
    wide=lines.first.bounding_box()['width']; check('fourteen branches do not push the titles away', wide<=158, wide)
    alone=p.evaluate("""() => { const dots = [...document.querySelectorAll('.log-rows .lines circle')], at = (dot) => dot.style.getPropertyValue('--at'), last = String(Math.max(...dots.map((dot) => +at(dot))));
      return { last, dots: dots.filter((dot) => at(dot) === last).length, touched: [...document.querySelectorAll('.log-rows .lines path')].filter((path) => path.getAttribute('d').match(/-?[0-9.]+/g).includes(last)).length }; }""")
    check('where the places end there is a dot, and no line', alone['dots']>0 and not alone['touched'], alone); check('no line is dashed', p.locator('.lines path[stroke-dasharray]').count()==0)
    # A date is as wide as another: what is before it is in a column.
    whos={round(x,1) for x in p.locator('.log-rows .who').evaluate_all('all => all.map((e) => e.getBoundingClientRect().x)')}; check('the authors are in a column', len(whos)==1, sorted(whos)[:4])
    # Of a commit with four tags the row says two: open, it says them all. A long file does not scroll in a box that scrolls already.
    line(LONG).click(); about=p.locator('.log-detail'); about.locator('.one-file').wait_for(); check('the open commit says all its names', all(name in about.inner_text() for name in ('work/3','v1.0.1','stable','release-candidate')), about.inner_text()[:200])
    inner=about.locator('.history-diff').evaluate('e => [e.scrollHeight, e.clientHeight]'); check('the text of a file has no bar of its own', inner[0]<=inner[1], inner); p.screenshot(path=OUT/'graph-names.png')
    # The line that left at the first commit goes on when the older ones come.
    p.get_by_role('button',name='Altri commit').click(); within(lambda: rows.count()>100); total=int(g('rev-list','--count','--all')); check('older commits go on with the same lines', rows.count()==total==lines.count() and not mine('feat: left behind') and mine('feat: basket') and column('feat: basket')==7, (rows.count(),total,column('feat: basket')))
    check('no line is left after the first commit', line('feat: basket').locator('path').evaluate_all("all => all.every((e) => !/V(26|99)$/.test(e.getAttribute('d')))"))
    for theme in ('light','dark'):
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); one=line('Merge branch'); one.scroll_into_view_if_needed(); p.mouse.move(5,5); found={'rest':one.evaluate(CONTRAST)}; one.hover(); found['hover']=one.evaluate(CONTRAST); one.click(); p.mouse.move(5,5); found['open']=one.evaluate(CONTRAST); check(f'{theme}: the lines are seen in every state', min(found.values())>=3, found)
        p.locator('.log-rows').evaluate('e => e.scrollTo(0, 0)'); p.screenshot(path=OUT/f'graph-{theme}.png')
        for width,height in ((1440,900),(1280,800),(1024,768)):
            p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300); cut=p.evaluate("() => [...document.querySelectorAll('.log-rows .subject > span:last-child')].filter((e) => e.scrollWidth > e.clientWidth).map((e) => e.innerText)"); check(f'{theme} {width}: the titles are read whole', lines.count()==rows.count()==total and not [one for one in cut if one not in (LONG,BARE)], cut[:3]); p.screenshot(path=OUT/f'graph-{theme}-{width}.png')
        p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300)
    # A window opened again: narrow, it takes the page.
    def again(width, height): p.set_viewport_size({'width':width,'height':height}); p.reload(); p.locator('.stripe [aria-label^="Git"]').wait_for(); within(lambda: rows.count()>0,2) or p.locator('.stripe [aria-label^="Git"]').click(); rows.first.wait_for()
    def shown(width, name=''):
        rows.first.wait_for(); p.wait_for_timeout(300); room=p.locator('.log-rows').bounding_box()['width']; drawn=lines.first.is_visible(); who=p.locator('.log-rows .who').first.is_visible(); left=[one.locator('.subject').bounding_box()['x']-one.bounding_box()['x'] for one in (rows.first,line(LONG))]; p.screenshot(path=OUT/f'graph-{width}{name}.png')
        check(f'{width}{name}: the lines and the author by the width of the list', (drawn,who)==(room>=600,room>=900), (room,drawn,who)); check(f'{width}{name}: without lines the title takes their place', drawn or max(left)<=13, left); return line(BARE).locator('.subject > span').last.bounding_box()['width'], drawn
    for width,height in ((1440,900),(1280,800),(1024,768),(1023,768),(768,1024),(375,800),(320,800)):
        again(width,height); found=shown(width)
        if width==1024: check('1024: a title of seventy letters has 420 pixels at least', found[0]>=420, found)
    # Under the code the list is half as wide, on the same page.
    again(1440,900); size=p.get_by_role('button',name='Allarga la finestra Git'); size.click()
    for width in (1440,1280,1024): p.set_viewport_size({'width':width,'height':800}); found=shown(width,'-under')
    rows.first.click(); check('1024, under the code: with a commit open the titles take the place of the lines', within(lambda: not lines.first.is_visible()), found); p.keyboard.press('Escape'); p.set_viewport_size({'width':1440,'height':900}); size.click()
    # With a finger the rows are higher, and so is their drawing.
    touch=b.new_context(viewport={'width':1180,'height':820},has_touch=True,storage_state=p.context.storage_state()); t=touch.new_page(); t.goto(p.url); t.locator('.stripe [aria-label^="Git"]').wait_for(); t.wait_for_timeout(1500); t.locator('.log-rows .lines').count() or t.locator('.stripe [aria-label^="Git"]').click(); t.locator('.log-rows .lines').first.wait_for()
    high=t.locator('.log-rows button[data-row]').first.bounding_box()['height']; gaps=t.evaluate(GAPS); check('with a finger too, without breaks between the rows', high>=44 and not gaps, (high,gaps[:5])); t.screenshot(path=OUT/'graph-touch.png'); touch.close()
    p.emulate_media(color_scheme='light'); again(1440,900); lines.first.wait_for()
    # Where some parents are missing a line would say what is not true.
    field=p.locator('#log-text'); field.fill('work'); field.press('Enter'); within(lambda: rows.count()==28); check('a search has no lines', rows.count()==28 and lines.count()==0, (rows.count(),lines.count())); field.fill(''); check('without it they are back', within(lambda: lines.count()>=100), lines.count())
    # The branch one is on is the first of the column, also when it is the oldest.
    g('switch','-q','left'); p.reload(); named=p.locator('.branch-column li .name'); expect(named.filter(has_text='attuale')).to_have_count(1); check('the branch one is on comes first', 'left' in named.nth(1).inner_text() and 'attuale' in named.nth(1).inner_text(), named.all_inner_texts()[:3])
    g('switch','-q','--detach','work/3'); p.reload(); lines.first.wait_for(); check('on no branch, it starts from the commit one is on', mine(LONG) and column(LONG)==7 and not mine('docs: notes')); g('switch','-q','main')
    p.reload(); lines.first.wait_for(); (R/'notes.md').write_text('changed\n'); p.reload(); own=p.locator('.log-rows li.mine'); own.wait_for(); lines.first.wait_for(); left=lambda place: place.locator('.subject').bounding_box()['x']; check('what is not committed yet is in line with the titles', abs(left(own)-left(rows.first))<=1, (left(own),left(rows.first))); p.screenshot(path=OUT/'graph-changes.png')
    p.locator('.branch-column li',has_text='work/3').locator('.name').click(); within(lambda: 'orders' in rows.first.inner_text()); full=p.locator('.lines circle.mine'); check('one branch alone: all that is shown is in it', full.count()==lines.count()==rows.count(), (full.count(),lines.count(),rows.count())); p.screenshot(path=OUT/'graph-one.png')
    # A merge has two histories behind it: which one to bring would be a guess.
    p.locator('.branch-column .name',has_text='Tutti i branch').click(); expect(rows).to_have_count(100); line('Merge branch').click(button='right'); menu=p.locator('.menu[role=menu]'); menu.wait_for(); check('a merge is not brought here, nor undone', menu.get_by_role('menuitem').all_inner_texts()==['Copia hash','Nuovo branch da qui'], menu.get_by_role('menuitem').all_inner_texts()); p.keyboard.press('Escape')
    # Where lines share a place, the one of the branch is over the others.
    check('the line of the branch is drawn over the others', p.evaluate("[...document.querySelectorAll('.log-rows .lines')].every((e) => { const mine = [...e.querySelectorAll('path')].map((path) => path.classList.contains('mine')); return !mine.slice(mine.indexOf(true)).includes(false) || !mine.includes(true); })"))
    # Without a remote there is no push to warn about.
    p.locator('.branch-column li',has_text='work/3').locator('.icon').click(); menu.get_by_text('Rebase di main su questo').click(); asked=p.locator('dialog'); asked.wait_for(); check('without a remote, a rebase does not speak of it', 'hash' in asked.inner_text() and 'push' not in asked.inner_text(), asked.inner_text()); p.keyboard.press('Escape'); expect(asked).to_have_count(0)
    # On a narrow page the description of a stash has a row of its own.
    p.locator('.branch-column').get_by_role('button',name='Stash…').click(); note=p.locator('#stash-note'); note.wait_for(); p.set_viewport_size({'width':320,'height':800}); p.wait_for_timeout(300); field,button=note.bounding_box(),p.locator('dialog form button').bounding_box(); check('320: the description of a stash is read whole', field['width']>=200 and button['y']>=field['y']+field['height'], (field,button)); p.screenshot(path=OUT/'graph-stash-320.png')
    # Under the code nothing is empty: until a commit is open the list has all the room, for the lines and for the titles, also with more branches than places.
    p.keyboard.press('Escape'); expect(p.locator('dialog')).to_have_count(0)
    for n in range(40): g('switch','-qc',f'team/{n}','main'); commit(f'feat(checkout): keep the basket of the customer when the payment is refused {n}')
    g('switch','-q','main'); (R/'notes.md').write_text('docs: notes\n'); again(1280,900); tall=lambda: p.locator('.history.tall').count()==1; tall() and size.click(); within(lambda: not tall()); ask=p.get_by_text('Scegli un commit per vedere cosa cambia'); wide=lambda: p.locator('.log-rows').bounding_box()['width']; now=p.locator('.log-rows [aria-current]')
    cut=lambda: p.evaluate("() => [...document.querySelectorAll('.log-rows .subject > span:last-child')].filter((e) => e.scrollWidth > e.clientWidth).map((e) => e.innerText)")
    step=lambda: p.evaluate("() => { const at = [...new Set([...document.querySelectorAll('.lines circle')].map((e) => Math.round(parseFloat(getComputedStyle(e).cx))))].sort((a, b) => a - b); return at[1] - at[0]; }")
    # The straight lines go through the places of the dots, whatever the step.
    astray=lambda: p.evaluate("() => { const mid = (e) => { const r = e.getBoundingClientRect(); return Math.round(r.left + r.width / 2); }, dots = new Set([...document.querySelectorAll('.lines circle')].map(mid)); return [...document.querySelectorAll('.lines path')].filter((e) => !e.getAttribute('d').includes('C') && !dots.has(mid(e))).length; }")
    for width in (1440,1280):
        p.set_viewport_size({'width':width,'height':900}); p.wait_for_timeout(300); check(f'{width}, under the code, 40 branches more: the lines are there and the titles are whole', lines.first.is_visible() and not cut(), (lines.first.is_visible(),len(cut()))); check(f'{width}, under the code: no empty place asks for a commit', ask.count()==0 and wide()>=width-60, wide())
        for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(150); p.screenshot(path=OUT/f'graph-many-{width}-{theme}.png')
    check('with room the lines are 12 pixels apart', step()==12 and astray()==0, (step(),astray()))
    # The list gets narrower under the mouse: the row that was clicked stays where it was.
    p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300); it=rows.nth(60); it.scroll_into_view_if_needed(); high=it.bounding_box()['y']; it.click(); check('the row that is clicked stays under the mouse', within(lambda: wide()<900) and abs(it.bounding_box()['y']-high)<=1 and it.get_attribute('aria-current')=='true', (high,it.bounding_box()['y'],wide())); check('in a narrow list they are 8 pixels apart, and still join the dots', lines.first.is_visible() and step()==8 and astray()==0, (step(),astray()))
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(150); p.screenshot(path=OUT/f'graph-many-open-{theme}.png')
    p.keyboard.press('Escape'); check('Esc closes the commit and gives the room back', within(lambda: now.count()==0 and wide()>=1380), (now.count(),wide())); check('the keyboard is on the same row, in sight', it.evaluate('(e) => e === document.activeElement') and abs(it.bounding_box()['y']-high)<=1); p.keyboard.press('ArrowDown'); check('and the arrows go on from there', rows.nth(61).evaluate('(e) => e === document.activeElement')); p.keyboard.press('Escape'); check('Esc with nothing open closes nothing', rows.first.is_visible())
    # The keyboard may be on the text of the changes, or on a page where the commit takes the place of the list: Esc works there too.
    line(LONG).scroll_into_view_if_needed(); line(LONG).click(); text=p.locator('.one-file .history-diff'); text.click(); p.keyboard.press('Escape'); check('Esc closes the commit also after a click on the changes', within(lambda: now.count()==0), p.evaluate('document.activeElement.className')); now.count() and (line(LONG).focus(),p.keyboard.press('Escape')); it.scroll_into_view_if_needed()
    for width in (900,375): p.set_viewport_size({'width':width,'height':900}); p.wait_for_timeout(300); it.focus(); p.keyboard.press('Enter'); p.locator('.log-detail .about').wait_for(); p.keyboard.press('Escape'); check(f'{width}: Esc closes a commit that was just opened, and the keyboard is on its row', within(lambda: now.count()==0) and it.evaluate('(e) => e === document.activeElement'), p.evaluate('document.activeElement.tagName')); now.count() and p.locator('.back-to').click()
    # Who has no Esc has a command to see.
    p.set_viewport_size({'width':1280,'height':900}); p.wait_for_timeout(300); it.click(); leave=p.locator('.log-detail').get_by_role('button',name='Torna alla storia'); seen=leave.is_visible(); check('under the code an open commit has a command that closes it', seen); leave.click() if seen else p.keyboard.press('Escape'); check('and the list has its room back', within(lambda: now.count()==0 and wide()>=1220), wide())
    tablet=b.new_context(viewport={'width':1024,'height':768},has_touch=True,is_mobile=True,storage_state=p.context.storage_state()); t=tablet.new_page(); t.goto(p.url); t.locator('.stripe [aria-label^="Git"]').wait_for(); t.wait_for_timeout(1500); t.locator('.log-rows').count() or t.locator('.stripe [aria-label^="Git"]').tap(); t.locator('.log-rows [data-row]').nth(3).tap(); t.locator('.log-detail .about').wait_for(); leave=t.locator('.back-to'); size_of=leave.bounding_box() or {'height':0}; check('with a finger it is 44 pixels high', size_of['height']>=44, size_of); t.screenshot(path=OUT/'graph-tablet-open.png'); size_of['height'] and leave.tap(); t.wait_for_timeout(300); check('and one tap gives the lines back', t.locator('.log-detail').count()==0 and t.locator('.lines').first.is_visible()); tablet.close()
    p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300)
    # A commit that is open stays open when the page or the window changes.
    it.click(); within(lambda: now.count()==1)
    for width in (1024,375,1440): p.set_viewport_size({'width':width,'height':900}); p.wait_for_timeout(300); check(f'{width}: the commit is still open', p.locator('.log-detail .about').is_visible())
    size.click(); check('and in the whole window', within(tall) and p.locator('.log-detail .about').is_visible() and now.count()==1); p.locator('.branch-column').get_by_role('button',name='Stash…').click(); asked.wait_for(); p.keyboard.press('Escape'); expect(asked).to_have_count(0); check('Esc in a question closes the question, not the commit', now.count()==1, now.count())
    p.locator('.branch-column li .icon').first.click(); menu.wait_for(); p.keyboard.press('Escape'); expect(menu).to_have_count(0); check('and Esc in a menu closes the menu', now.count()==1, now.count()); p.locator('#column-filter').click(); p.keyboard.press('Escape'); p.wait_for_timeout(200); check('Esc while one looks for a branch leaves the commit open, and the keyboard there', now.count()==1 and p.evaluate('document.activeElement.id')=='column-filter', (now.count(),p.evaluate('document.activeElement.outerHTML.slice(0,60)')))
    it.focus(); p.keyboard.press('Escape'); check('in the whole window its place says what to do', within(lambda: ask.count()==1 and now.count()==0), (ask.count(),now.count())); p.set_viewport_size({'width':1024,'height':800}); p.wait_for_timeout(300); check('1024, in the whole window: 8 pixels', step()==8 and astray()==0, (step(),astray())); p.set_viewport_size({'width':1440,'height':900}); size.click(); within(lambda: not tall())
    # Nothing found, and a repository of one branch. One without commits does not come in: Banco asks for the first one.
    p.set_viewport_size({'width':1280,'height':900}); words=p.locator('#log-text'); words.fill('nowhere'); words.press('Enter'); check('with nothing found it says so, in all the room', within(lambda: 'Nessun commit' in p.locator('.log-rows').inner_text()) and ask.count()==0 and wide()>=1220, (p.locator('.log-rows').inner_text(),wide())); p.screenshot(path=OUT/'graph-none.png')
    g('checkout','-q','--','.'); g('switch','-q','left'); g('tag','-d',*g('tag').split()); g('branch','-qD',*[name for name in g('branch','--format=%(refname:short)').split() if name!='left']); again(1280,900); check('with one branch the line is straight and next to the titles', within(lambda: lines.count()==rows.count()==2) and {column('feat: left behind'),column('feat: basket')}=={7.0} and astray()==0 and rows.first.locator('.subject').bounding_box()['x']-rows.first.bounding_box()['x']<=40, (lines.count(),rows.count())); p.screenshot(path=OUT/'graph-single.png')
    # A branch that waits for its first commit: the project opens, the history is the one of the others, and the first commit is made here.
    g('switch','-q','--orphan','empty'); (R/'new.txt').write_text('new\n'); p.reload(); p.locator('.stripe [aria-label^="Git"]').wait_for(); check('a branch without commits opens', within(lambda: rows.count()==2,8) and 'fatal' not in p.locator('body').inner_text() and 'empty' in p.locator('.status .branch').inner_text(), p.locator('body').inner_text()[:80]); p.screenshot(path=OUT/'graph-orphan.png')
    if p.locator('.stripe [title^="Commit"]').count(): p.locator('.stripe [title^="Commit"]').click(); p.locator('[aria-label="Includi new.txt"]').check(); p.fill('#commit','feat: start again'); p.get_by_role('button',name='Commit',exact=True).click(); check('and its first commit is made here', within(lambda: g('for-each-ref','--format=%(subject)','refs/heads/empty')=='feat: start again',8))
    b.close()
check('no error in the page', not broken, broken)
print('failed:',failed)
