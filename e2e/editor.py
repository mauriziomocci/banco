"""What is written in the editor is never lost, and what it shows is what is on the disk."""
import os, pathlib, re, shutil, subprocess
from playwright.sync_api import sync_playwright, expect
from measure import COVERED
R=pathlib.Path('/tmp/editordemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); shutil.rmtree(R,ignore_errors=True); R.mkdir()
def g(*a): return subprocess.run(['git',*a],cwd=R,text=True,capture_output=True,check=True).stdout.strip()
F=R/'prices.txt'; g('init','-q','-b','main'); g('config','user.name','Dev'); g('config','user.email','dev@example.com'); F.write_text('start\n'); g('add','-A'); g('commit','-qm','chore: start'); g('switch','-qc','bare'); g('rm','-q','prices.txt'); g('commit','-qm','chore: no prices'); g('switch','-q','main')
# What of the bar at the bottom cannot be read: cut, out of the bar, or under another text. A text may not lean on its ellipsis: nowhere else is it said.
BAR="""() => {
  const bar = document.querySelector('footer.status'), edge = bar.getBoundingClientRect();
  const texts = [...bar.querySelectorAll('*')].filter((e) => e.checkVisibility() && [...e.childNodes].some((n) => n.nodeType === 3 && n.data.trim())).map((e) => { const text = document.createRange(); text.selectNodeContents(e); return [e, text.getBoundingClientRect()]; });
  const covers = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  return texts.filter(([e, box]) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== 'inline' || box.right > edge.right + 1 || box.bottom > edge.bottom + 1 || texts.some(([other, its]) => !e.contains(other) && !other.contains(e) && covers(box, its))).map(([e]) => e.textContent);
}"""
# What touches in that bar: two buttons, on one row or on two, and the counts of the commits.
TOUCH="""() => {
  const bar = document.querySelector('footer.status'), box = (e) => { const text = document.createRange(); text.selectNodeContents(e); return (e.matches('button') ? e : text).getBoundingClientRect(); }, apart = (a, b) => Math.max(b.left - a.right, a.left - b.right, b.top - a.bottom, a.top - b.bottom);
  const near = (what, room) => { const all = [...bar.querySelectorAll(what)].filter((e) => e.checkVisibility()); return all.flatMap((a, i) => all.slice(i + 1).filter((b) => apart(box(a), box(b)) < room - .5).map((b) => `${a.textContent} | ${b.textContent}`)); };
  return [...near('button', 8), ...near('small', 1)];
}"""
# How much of the ring of the focus the bar cuts away, and whether it is drawn over the words or the icon.
RING="""() => {
  const e = document.activeElement, s = getComputedStyle(e), out = parseFloat(s.outlineOffset) + parseFloat(s.outlineWidth), box = e.getBoundingClientRect(), bar = e.closest('footer.status')?.getBoundingClientRect();
  return !bar || s.outlineStyle === 'none' ? 'no ring' : Math.min(parseFloat(s.paddingLeft), parseFloat(s.paddingRight)) < -parseFloat(s.outlineOffset) ? 'over the words' : Math.max(0, bar.top + 1 - (box.top - out), box.bottom + out - bar.bottom);
}"""
# WCAG 1.4.12: whoever needs more space between the letters loses nothing.
SPACED="* { line-height: 1.5 !important; letter-spacing: .12em !important; word-spacing: .16em !important; }"
failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.on('pageerror',lambda e: check('no error in the page',False,str(e))); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=12000)
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','editor'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    row=p.locator('.tree [role=treeitem]',has_text='prices.txt'); page=p.locator('.cm-content:visible'); tab=p.locator('.file-tabs .on'); look=lambda: p.evaluate("window.dispatchEvent(new Event('focus'))")
    def comes(what):
        for _ in range(80):
            if what(): return True
            p.wait_for_timeout(100)
        return False
    def begin(text):  # the file open, with this text on the disk and in the page
        F.write_text(text+'\n'); look()
        if not tab.count(): row.dblclick()
        expect(page).to_have_text(text)
    close=lambda: tab.locator('.icon').first.click(); state=p.locator('footer.status'); alert=p.get_by_role('alert').filter(visible=True)
    def narrow(each):  # on a phone a window covers the editor: they close, and come back after
        p.keyboard.press('ControlOrMeta+Shift+F12')
        for width in (720,481,375,320): p.set_viewport_size({'width':width,'height':800}); p.wait_for_timeout(300); each(width)
        p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300); p.keyboard.press('ControlOrMeta+1'); p.locator('.tree').wait_for(); p.click('.menubar >> text=Vista'); p.locator('.menubar .menu button',has_text='Conversazione').first.click()
    def told(name):  # the warning over the code, for who listens and for who has a narrow window
        check(f'{name}: it is announced', alert.count()==1, alert.all_inner_texts())
        def each(width): shown=p.locator('.notice.bad > .grow').is_visible(); check(f'{name}: at {width} its text is not under the buttons', shown and p.evaluate(COVERED)==[], (shown,p.evaluate(COVERED))); p.screenshot(path=OUT/f'editor-{name}-{width}.png')
        narrow(each)
    def whole(name):  # when the text is saved, and on which branch: a phone has no other place that says it
        def each(width): lost=p.evaluate(BAR); check(f'{name}: at {width} the state is read whole', p.locator('.save-state').is_visible() and lost==[], lost); p.screenshot(path=OUT/f'editor-{name}-{width}.png')
        narrow(each)
    def alone(language):  # the longest bar: a text written before a turn waits for its end, and the server does not answer
        context=b.new_context(storage_state=p.context.storage_state()); context.add_cookies([{'name':'banco_language','value':language,'url':'http://localhost:8799'}]); q=context.new_page(); q.set_default_timeout(12000); q.set_viewport_size({'width':1440,'height':900}); sockets=[]; gone=[False]
        def socket(ws):
            if gone[0]: ws.close()
            else: ws.connect_to_server(); sockets.append(ws)
        q.route_web_socket('**/ws/',socket); q.route(detail,checking); q.goto(p.url); text=q.locator('.cm-content:visible'); text.wait_for(); text.click(); q.keyboard.press('ControlOrMeta+End'); q.keyboard.type('waiting'); before=q.locator('.save-state').inner_text(); q.unroute(detail,checking); q.route(detail,turning); q.evaluate("window.dispatchEvent(new Event('focus'))"); expect(q.locator('.save-state')).not_to_have_text(before); gone[0]=True; [ws.close() for ws in sockets]; q.wait_for_function("document.querySelector('footer.status').lastElementChild.textContent.endsWith('…')"); q.keyboard.press('ControlOrMeta+Shift+F12'); lost={}
        for spacing in ('','spaced'):
            if spacing: q.add_style_tag(content=SPACED)
            for width in (1440,1280,1024,960,899,768,720,640,512,481,480,375,320):
                q.set_viewport_size({'width':width,'height':800}); q.wait_for_timeout(120)
                if cut:=q.evaluate(BAR): lost[f'{width}{spacing}']=cut
                if width in (960,640,512,320): q.screenshot(path=OUT/f'editor-lost-{language}-{width}{spacing}.png')
        check(f'{language}: nothing of the bar is lost at any width', not lost, lost); context.close()
    reading=re.compile(r'/file/\?path=prices\.txt'); held=[]; down=[]; slow=[False]; p.route(reading, lambda route: (down.append(1), route.abort()) if slow[0]=='down' else hold(route) if slow[0] else route.continue_())
    def hold(route): held.append((route,route.fetch()))  # the server has read the file, and its answer is still on its way
    def late(pause=1500): p.wait_for_timeout(pause); [route.fulfill(response=answer) for route,answer in held]; held.clear(); p.wait_for_timeout(500)
    # What opens can be saved: the request has the text twice, and each quote with two bytes. A larger one is refused, with a reason, and the file stays.
    large='"a"\n'*370_000; F.write_text(large); look(); row.dblclick(); page.wait_for(); page.click(); p.keyboard.press('ControlOrMeta+Home'); p.keyboard.type('new '); p.keyboard.press('ControlOrMeta+s'); check('a text of 1.5 MB is saved', comes(lambda: F.read_text()=='new '+large), F.stat().st_size)
    p.keyboard.press('ControlOrMeta+End'); p.keyboard.insert_text('x'*30_000); p.keyboard.press('ControlOrMeta+s'); check('a larger one is refused, and it says why', comes(lambda: 'supera 1,5 MB' in p.inner_text('body')), alert.all_inner_texts()); check('the file on the disk is the last that was saved', F.read_text()=='new '+large, F.stat().st_size); p.screenshot(path=OUT/'editor-too-large.png')
    p.keyboard.press('ControlOrMeta+z'); p.keyboard.press('ControlOrMeta+s'); check('without the part too much it is saved again', comes(lambda: 'supera 1,5 MB' not in p.inner_text('body')) and F.read_text()=='new '+large, alert.all_inner_texts()); F.write_text('start\n'); look(); expect(page).to_have_text('start'); close(); expect(tab).to_have_count(0)
    # An answer that arrives after a newer one is old news.
    begin('one'); slow[0]=True; F.write_text('two\n'); look(); check('a reading is on its way', comes(lambda: held)); slow[0]=False; F.write_text('three\n'); look(); expect(page).to_have_text('three'); late(); check('an older reading does not cover a newer one', page.inner_text().strip()=='three', page.inner_text().strip())
    begin('four'); slow[0]=True; F.write_text('five\n'); look(); check('a second reading waits', comes(lambda: held)); slow[0]=False; close(); expect(tab).to_have_count(0); late(); F.write_text('six\n'); look(); p.wait_for_timeout(1500); row.dblclick(); expect(page).to_be_visible(); check('a file opened again is read again', comes(lambda: page.inner_text().strip()=='six'), page.inner_text().strip())
    begin('seven'); slow[0]=True; (R/'other.txt').write_text('x\n'); look(); check('a third reading waits', comes(lambda: held)); slow[0]=False; page.click(); p.keyboard.press('ControlOrMeta+End'); p.keyboard.type('mine'); comes(lambda: F.read_text()=='seven\nmine'); expect(p.locator('.status')).not_to_contain_text('Salvo'); late(); check('nor what was just saved', page.inner_text().split()==['seven','mine'], page.inner_text().split())
    # What is read while the file is different for a moment does not stay: the folder says that nothing has changed.
    begin('eight'); close(); expect(tab).to_have_count(0); F.write_text('for a moment\n'); row.dblclick(); expect(page).to_have_text('for a moment'); F.write_text('eight\n'); look(); check('a file that is put back is read again', comes(lambda: page.inner_text().strip()=='eight'), page.inner_text().strip())
    begin('eight'); close(); expect(tab).to_have_count(0); F.unlink(); row.dblclick(); expect(tab).to_have_count(1); expect(page).to_have_count(0); p.wait_for_timeout(500); F.write_text('eight\n'); look(); check('and so is one that was away', comes(lambda: page.count() and page.inner_text().strip()=='eight'), page.count())
    # At every news what is in sight is read again, and only that: the hash of the folder does not prove a file.
    detail=re.compile(r'/api/tasks/\d+/$'); under_way=set(); read=[]
    p.on('request',lambda r: (under_way.add(r), read.append(r.url.split('?path=')[1]) if '/file/?path=' in r.url else None) if '/api/tasks/' in r.url else None); p.on('requestfinished',under_way.discard); p.on('requestfailed',under_way.discard)
    def quiet():  # what the page asks after a news has come, and nothing else is asked
        for _ in range(3): p.wait_for_timeout(100); comes(lambda: not under_way)
    def hear(times=1):
        for _ in range(times):
            with p.expect_response(detail): look()
            quiet()
    end=lambda: (page.click(), p.keyboard.press('ControlOrMeta+End')); words=lambda: page.inner_text().split(); other=p.locator('.tree [role=treeitem]',has_text='other.txt'); tabs=p.locator('.file-tabs button.name'); compare=p.locator('.crumbs button',has_text='Differenze')
    drawn=lambda: p.evaluate('new Promise((done) => requestAnimationFrame(() => setTimeout(done)))')  # what has come is on the page
    (R/'other.txt').write_text('x\n'); begin('eight'); hear(); other.dblclick(); expect(page).to_have_text('x'); row.dblclick(); expect(page).to_have_text('eight'); quiet(); read.clear(); hear(3); check('at every news what is in sight is read, and only that', read==['prices.txt']*3, read)
    read.clear(); tabs.filter(has_text='other.txt').click(); check('and a tab when it comes in sight', comes(lambda: 'other.txt' in read), read); close(); expect(page).to_have_text('eight')
    # Nor does it count the files that git ignores.
    (R/'.git/info/exclude').write_text('secret.txt\n'); row.click(button='right'); p.click('.menu >> text=Nuovo file'); p.fill('#file-path','secret.txt'); p.click('dialog >> text=Crea'); expect(tab).to_contain_text('secret.txt'); hear(2); (R/'secret.txt').write_text('mine\n'); hear(); check('a file that git ignores is read again too', comes(lambda: words()==['mine']), words()); close(); (R/'secret.txt').unlink()
    # Another hand writes the same words while one types: nothing to choose, and nothing that stays when they are taken back.
    begin('eight'); hear(); end()
    with p.expect_response(lambda r: r.request.method=='PUT' and '/file/' in r.url) as refused: p.keyboard.type('mine'); F.write_text('eight\nmine')
    quiet(); check('a text that is already there is not written', refused.value.status==409, refused.value.status); F.write_text('eight\n'); hear(); check('the same words, taken back, are read again', comes(lambda: words()==['eight']), words())
    # Away only while the list of the changes was made.
    def away(route): F.unlink(); answer=route.fetch(); F.write_text('eight\n'); route.fulfill(response=answer)
    lists=re.compile(r'/api/tasks/\d+/diff/$'); begin('eight'); hear(); p.route(lists,away); (R/'other.txt').write_text('y\n'); hear(); p.unroute(lists,away); hear(); check('a file that was away for the list alone is shown', comes(lambda: page.count() and words()==['eight']), page.count())
    # Deleted for good, all there is to see of it are its differences: they are not to be hidden.
    begin('eight'); F.unlink(); hear(); p.click('.menubar >> text=Codice'); entry=p.locator('.menubar .menu button',has_text="Differenze con l'ultimo commit"); check('the differences of a deleted file are not hidden', comes(lambda: page.count()==1) and entry.count()==1 and entry.is_disabled(), (page.count(),entry.count())); p.keyboard.press('Escape'); F.write_text('eight\n'); hear()
    # Undone while the save is on its way: what comes before its answer is not the last word.
    writing=re.compile(r'/api/tasks/\d+/file/$'); saving=[]; saves=lambda route: saving.append((route,route.fetch()))
    begin('eight'); hear(); end(); p.route(writing,saves); p.keyboard.type('mine'); check('a save is on its way', comes(lambda: saving)); [p.keyboard.press('Backspace') for _ in 'mine']
    with p.expect_response(reading) as come: look()
    come.value.finished(); drawn(); p.unroute(writing,saves); [route.fulfill(response=answer) for route,answer in saving]; check('what is undone meanwhile stays undone', comes(lambda: F.read_text()=='eight\n') and words()==['eight'], (words(),F.read_text()))
    # A key pressed in the instant in which a new text comes from the disk: after the page has it, before the page is drawn.
    KEY="""() => { const ask = window.fetch; window.fetch = async (...what) => { const answer = await ask(...what); if (!String(what[0]).includes('/file/?path=')) return answer;
      const words = answer.json.bind(answer); answer.json = () => { window.fetch = ask; const data = words(); void data.then(async () => { for (let i = 0; i < 30; i++) await null; [...document.querySelectorAll('.cm-content')].find((e) => e.checkVisibility()).focus(); document.execCommand('insertText', false, 'k'); }); return data; }; return answer; }; }"""
    begin('eight'); hear(); end(); F.write_text('eight\ntheirs'); p.evaluate(KEY); look(); check('a key pressed then is written', comes(lambda: 'k' in F.read_text()), F.read_text()); quiet(); check('and covers nothing of another hand', 'theirs' in F.read_text() and words()==F.read_text().split(), (words(),F.read_text()))
    # Two versions, and then one again.
    begin('eight'); hear(); end(); p.keyboard.type('mine'); F.write_text('theirs\n'); look(); expect(alert).to_have_count(1); p.keyboard.press('ControlOrMeta+z'); expect(page).to_have_text('eight'); F.write_text('eight\n'); hear(); check('a notice that is no longer true goes away', comes(lambda: not alert.count()), alert.all_inner_texts())
    # A file with another name is still compared with what it was.
    def rename(name,to): p.locator('.tree [role=treeitem]',has_text=name).click(button='right'); p.locator('.menu').get_by_text('Rinomina',exact=False).first.click(); p.fill('#file-path',to); p.locator('dialog .primary').click(); expect(p.locator('dialog')).to_have_count(0)
    begin('start'); F.write_text('start\nx\n'); hear(); rename('prices.txt','costs.txt'); expect(tab).to_contain_text('costs.txt'); hear(2); changed=p.locator('.cm-changedLine'); compare.click(); changed.first.wait_for(); drawn(); check('of a renamed file only the new line is new', changed.all_inner_texts()==['x'], changed.all_inner_texts()); compare.click()
    # And what is typed before the new list of the files has come is not lost.
    names=re.compile(r'/api/tasks/\d+/files/$'); listing=[]; listed=lambda route: listing.append(route) if route.request.method=='GET' else route.continue_()
    p.route(names,listed); rename('costs.txt','prices.txt'); comes(lambda: listing); end(); p.keyboard.type('mine'); p.wait_for_timeout(300); p.unroute(names,listed); [route.continue_() for route in listing]; check('what is typed while a rename ends is kept', comes(lambda: F.exists() and 'mine' in F.read_text()), F.exists() and F.read_text()); quiet()
    # A tab does not close over what could not be saved.
    begin('eight')
    def checking(route): answer=route.fetch(); body=answer.json(); body['gate']['checks']['state']='running'; route.fulfill(response=answer,json=body)
    p.route(detail,checking)
    look()
    expect(p.locator('.status')).to_contain_text('Verifiche in corso'); page.click(); p.keyboard.press('ControlOrMeta+End'); p.keyboard.type('during the checks'); slow[0]='down'; (R/'more.txt').write_text('x\n'); look(); check('a reading fails', comes(lambda: down)); p.wait_for_timeout(300); slow[0]=False; check('a reading that fails leaves what was written', 'during the checks' in page.inner_text() if page.count() else False); close(); p.wait_for_timeout(700)
    check('a tab that cannot be saved stays open', tab.count()==1 and 'during the checks' in page.inner_text(), tab.count()); check('and Banco says why', p.locator('.notice').filter(has_text='prices.txt resta aperto: non è ancora salvato.').count()==1); check('and the state says when it is saved', 'Si salva alla fine delle verifiche' in state.inner_text() and 'Salvo' not in state.inner_text(), state.inner_text()); p.screenshot(path=OUT/'editor-unsaved.png')
    whole('checks')
    # The agent at work holds it too: the words are of the turn, here and in the Commit window.
    def turning(route): answer=route.fetch(); body=answer.json(); body['status']='working'; route.fulfill(response=answer,json=body)
    p.unroute(detail,checking); p.route(detail,turning); look(); check('during a turn it says so', comes(lambda: 'Si salva alla fine del turno' in state.inner_text()), state.inner_text()); whole('turn')
    p.click('.menubar >> text=Vista'); p.locator('.menubar .menu button',has_text='Commit').first.click(); check('and so does the Commit window', comes(lambda: 'Si salva alla fine del turno' in p.locator('#commit-why.warn').all_inner_texts()), p.locator('#commit-why.warn').all_inner_texts()); p.keyboard.press('ControlOrMeta+1')
    said=p.locator('.notice',has_text='prices.txt resta aperto'); check('the notice does not say when: it would grow old', all('alla fine' not in text for text in said.all_inner_texts()), said.all_inner_texts())
    for language in ('en','it','fr','es','de'): alone(language)
    # A task with a long name, with commits to take and to send: the bar needs two rows on a phone.
    def named(route): answer=route.fetch(); body=answer.json(); body.update(branch='task/conta-gli-ordini-spediti-e-quelli-resi-del-mese'); body['repository']={**(body['repository'] or {}),'behind':12,'ahead':7}; route.fulfill(response=answer,json=body)
    p.unroute(detail,turning); p.route(detail,named); look(); expect(p.locator('.status .branch')).to_contain_text('conta-gli-ordini'); near={}; rings={}
    buttons=p.locator('.status button').filter(visible=True)
    def each(width):
        shown=p.evaluate(TOUCH); near.setdefault(width,[]).extend(shown); p.screenshot(path=OUT/f'editor-named-{width}{spacing}.png'); p.locator('.status .branch').focus(); p.keyboard.press('Tab')  # from here on the ring is in sight
        for button in buttons.all(): button.focus(); ring=p.evaluate(RING); rings.update({f'{width} {button.inner_text()}':ring} if ring else {})
    spacing=''; narrow(each); spacing='spaced'; spaced=p.add_style_tag(content=SPACED); narrow(each); spaced.evaluate('e => e.remove()')
    check('nothing touches in the bar', not any(near.values()), near); check('the ring of the focus is whole in the bar', not rings, rings)
    p.unroute(detail,named); look(); check('it is saved when the checks end', comes(lambda: 'during the checks' in F.read_text()), F.read_text())
    if not tab.count(): row.dblclick()
    begin('nine'); page.click(); p.keyboard.press('ControlOrMeta+End'); p.keyboard.type('my line'); F.write_text('another hand\n'); band=p.locator('text=Il file è cambiato su disco'); band.wait_for(); close(); p.wait_for_timeout(700)
    check('a tab with two versions waits for a choice', tab.count()==1 and band.count()==1 and 'my line' in page.inner_text(), tab.count())
    told('changed'); check('nobody says it is being saved', 'Non salvato' in state.inner_text() and 'Salvo' not in state.inner_text(), state.inner_text()); check('nor does its tab', tab.locator('.unsaved').get_attribute('title')=='Non salvato', tab.locator('.unsaved').get_attribute('title'))
    if band.count(): p.get_by_role('button',name='Tieni la mia versione').click(); check('the version kept is on the disk', comes(lambda: 'my line' in F.read_text()), F.read_text()); expect(band).to_have_count(0)
    # A file that is gone is a conflict like the others: what was written waits for a choice.
    gone=p.locator('.notice.bad',has_text=re.compile('Il file non è più sul disco|Il file non esiste')); write=lambda text: (page.click(), p.keyboard.press('ControlOrMeta+End'), p.keyboard.type(text))
    def lose(name, text): row.dblclick() if not tab.count() else None; begin(name); write(text); F.unlink(); look(); return comes(lambda: gone.count()==1) and text in page.inner_text()
    check('a file deleted by somebody else keeps what was written', lose('ten','kept words')); p.screenshot(path=OUT/'editor-gone.png'); told('gone'); check('a file that is gone does not take the text with it', 'Quello che hai scritto è ancora qui' in gone.inner_text(), gone.inner_text()); check('and nobody says it is being saved', 'Non salvato' in state.inner_text() and 'Salvo' not in state.inner_text(), state.inner_text())
    if gone.count(): p.get_by_role('button',name='Tieni la mia versione').click(); check('and keeping it writes the file again', comes(lambda: F.exists() and 'kept words' in F.read_text())); expect(gone).to_have_count(0)
    lose('eleven','thrown away')
    if gone.count(): p.locator('.notice.bad').get_by_role('button',name='Elimina il mio testo').click(); check('deleting what was written is asked first', p.locator('dialog[open]').count()==1 and tab.count()==1); p.locator('dialog[open] .danger, dialog[open] .primary').first.click(); expect(tab).to_have_count(0); check('or it goes with its tab', not F.exists())
    F.write_text('twelve\n'); look(); row.wait_for(); row.dblclick(); expect(page).to_have_text('twelve')
    # What is there and cannot be read is not called gone.
    write('mine'); F.write_bytes(b'\0'*9); look(); check('a file that cannot be read is called so', comes(lambda: p.locator('.notice.bad',has_text='File binario').count()==1) and 'mine' in page.inner_text(), p.locator('.notice.bad').all_inner_texts())
    p.get_by_role('button',name='Tieni la mia versione').click(); check('what cannot be replaced says what to do', comes(lambda: p.get_by_text('Rinomina o sposta').count()>0) and F.read_bytes()==b'\0'*9)
    F.write_text('twelve\n'); look(); check('and the text is saved when it can be', comes(lambda: 'mine' in F.read_text()), F.read_text())
    # The same command twice, before the first is over: it says so, and it stays true once the first is done.
    begin('twice'); calls=[]; p.route('**/definition/**',lambda route: calls.append(route)); page.click(); p.keyboard.press('F12'); comes(lambda: calls); p.keyboard.press('F12'); said=p.locator('.notice'); again="L'ultimo comando non è partito: quello prima era ancora in corso. Se ti serve ancora, ripetilo."
    check('a command given too early says that it did not start', comes(lambda: said.count()==1) and said.locator('.grow').inner_text()==again and alert.count()==0 and len(calls)==1, (said.all_inner_texts(),alert.count(),len(calls)))
    p.wait_for_timeout(10500); [route.fulfill(json={'path':'prices.txt','line':1}) for route in calls]; p.wait_for_timeout(1000); check('and it is still said when the first is over, however long it takes', said.count()==1 and said.locator('.grow').inner_text()==again, said.all_inner_texts()); p.unroute('**/definition/**')
    begin('thirteen'); sent=[]; put=lambda route: sent.append((route,route.fetch())) if route.request.method=='PUT' and not sent else route.fallback(); p.route('**/file/',put); write('one'); comes(lambda: sent); p.keyboard.type(' two'); (R/'own.txt').write_text('x\n'); look(); p.wait_for_timeout(1500); [r.fulfill(response=a) for r,a in sent]
    check('its own saving is not a conflict', comes(lambda: 'one two' in F.read_text()) and band.count()==0, (F.read_text(),band.count())); p.unroute('**/file/',put); begin('twelve')
    # The choice is the last word, whatever is still on its way.
    write('mine'); F.write_text('theirs\n'); band.wait_for(); slow[0]=True; look(); (R/'last.txt').write_text('x\n'); look(); check('a reading waits', comes(lambda: held)); slow[0]=False; F.write_text('theirs again\n'); p.get_by_role('button',name='Ricarica dal disco').click(); expect(page).to_have_text('theirs again'); page.evaluate("(e) => { window.painted = []; new MutationObserver(() => window.painted.push(e.textContent)).observe(e, { childList: true, subtree: true, characterData: true }); }"); late(0); check('an older reading does not undo the choice, not even until the next one', page.inner_text().strip()=='theirs again' and 'theirs' not in p.evaluate('window.painted'), (page.inner_text().strip(),p.evaluate('window.painted')))
    # Nor does a key pressed in the instant in which the version of the disk comes cover it.
    begin('twelve'); quiet(); write('mine'); F.write_text('theirs\n'); band.wait_for(); quiet(); p.evaluate(KEY); p.get_by_role('button',name='Ricarica dal disco').click(); check('a key pressed while the other version comes covers nothing', comes(lambda: 'k' in F.read_text()) and 'theirs' in F.read_text(), F.read_text()); begin('twelve')
    # Neither a new name nor another branch takes it away.
    write('to keep'); F.write_text('start\n'); band.wait_for(); row.click(button='right'); p.locator('.menu').get_by_text('Rinomina',exact=False).first.click(); p.locator('dialog input').first.fill('costs.txt'); p.locator('dialog .primary').click(); p.wait_for_timeout(1500)
    check('the refusal of a new name says why', 'prices.txt resta aperto: non è ancora salvato.' in p.locator('dialog').inner_text(), p.locator('dialog').inner_text())
    check('a file with two versions is not renamed', F.exists() and 'to keep' in page.inner_text(), [x.name for x in R.glob('*.txt')])
    p.keyboard.press('Escape'); p.wait_for_timeout(300)
    if not band.count(): raise SystemExit('failed: the text is gone')
    p.locator('.status .branch').click(); p.locator('dialog[open]').get_by_text('bare',exact=True).first.click(); p.wait_for_timeout(300)
    if p.locator('dialog[open]').get_by_role('button',name=re.compile('^Passa a (questo|bare)$')).count(): p.locator('dialog[open]').get_by_role('button',name=re.compile('^Passa a (questo|bare)$')).click()
    check('the branch has changed', comes(lambda: g('branch','--show-current')=='bare'), g('branch','--show-current')); check('nor taken away by another branch', comes(lambda: gone.count()==1) and 'to keep' in page.inner_text(), tab.count())
    if gone.count(): p.get_by_role('button',name='Tieni la mia versione').click(); comes(lambda: F.exists() and gone.count()==0)
    page.click(); p.keyboard.type('last words'); close(); check('closing saves what was just written', comes(lambda: 'last words' in F.read_text()) , F.read_text()); expect(tab).to_have_count(0)
    # Another task, and back: what is not saved yet is still there.
    head={'X-CSRFToken':next(x['value'] for x in p.context.cookies() if x['name']=='banco_csrf')}; first=p.request.get('http://localhost:8799/api/tasks/').json()[0]
    made=p.request.post('http://localhost:8799/api/tasks/',data={'project':first['project'],'provider':p.request.get('http://localhost:8799/api/providers/').json()[0]['id'],'prompt':''},headers=head); check('a second conversation', made.ok, made.text()[:200]); picker=p.locator('.right #task')
    begin('fourteen'); write('only here'); F.write_text('by others\n'); look(); check('two versions', comes(lambda: p.locator('.notice.bad').count()==1)); expect(picker.locator('option')).to_have_count(2)
    picker.select_option(str(made.json()['id'])); p.wait_for_timeout(600); asks=lambda: p.evaluate("() => { const e = new Event('beforeunload', { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; }"); check('from there too, closing the page asks', asks()); picker.select_option(str(first['id'])); page.wait_for(); check('going to another task loses nothing', comes(lambda: 'only here' in page.inner_text()) and p.locator('.notice.bad').count()==1, page.inner_text())
    if p.locator('.notice.bad').count(): p.get_by_role('button',name='Tieni la mia versione').click()
    else: write('only here')
    check('and it can be saved', comes(lambda: 'only here' in F.read_text()), F.read_text())
    # Undone while it was being saved, and away before the answer: the last word is the one that was on the page.
    begin('fifteen'); quiet(); saving.clear(); p.route(writing,saves); write('mine'); check('a save is on its way when the task is left', comes(lambda: saving)); [p.keyboard.press('Backspace') for _ in 'mine']; picker.select_option(str(made.json()['id'])); page.wait_for(state='detached'); p.unroute(writing,saves); [route.fulfill(response=answer) for route,answer in saving]; check('what is undone on the way out is saved', comes(lambda: F.read_text()=='fifteen\n'), F.read_text()); picker.select_option(str(first['id'])); page.wait_for(); expect(page).to_have_text('fifteen')
    # A file that cannot be written: the reason is on the page, and nobody tries for ever.
    # Leaving the editor tries once more: what the page says is read when that attempt is over.
    puts=[]; p.on('request',lambda r: puts.append(r) if r.method=='PUT' else None); F.chmod(0o444); write('stuck'); why=p.locator('.notice.bad',has_text='non è salvato'); check('why it is not saved', comes(lambda: why.count()==1 and 'controlla i suoi permessi, poi riprova' in why.inner_text()), p.locator('.notice.bad').all_inner_texts()); p.wait_for_timeout(1500); before=len(puts); p.wait_for_timeout(2500); check('it does not try for ever', len(puts)==before, (before,len(puts))); told('refused'); check('a refused text is not being saved', comes(lambda: 'Non salvato' in state.inner_text() and 'Salvo' not in state.inner_text()), state.inner_text()); page.click()
    p.keyboard.press('ControlOrMeta+z'); check('with nothing left to save, nothing is said', comes(lambda: 'stuck' not in page.inner_text()) and comes(lambda: why.count()==0) and not asks(), page.inner_text()); write('stuck'); p.wait_for_timeout(200); check('an old refusal does not come back before a new one', why.count()==0); comes(lambda: why.count()==1)
    # Under a finger the buttons of the notice are as big as the others.
    comes(lambda: why.count()==1); finger=p.context.new_cdp_session(p); finger.send('Emulation.setTouchEmulationEnabled',{'enabled':True}); sizes=why.locator('button').evaluate_all('(all) => all.map((e) => Math.round(e.getBoundingClientRect().height))'); check('with a finger the buttons of the notice are 44 pixels high', p.evaluate("matchMedia('(pointer: coarse)').matches") and len(sizes)>1 and min(sizes)>=44, sizes); finger.send('Emulation.setTouchEmulationEnabled',{'enabled':False}); finger.detach()
    # Leaving the editor saves too: the button is tried from outside it.
    p.evaluate('document.activeElement.blur()'); p.wait_for_timeout(700); F.chmod(0o644); check('it waits for the button', 'stuck' not in F.read_text() and why.count()==1); (why.get_by_role('button',name='Riprova').click() if why.count() else None); check('trying again saves', comes(lambda: 'stuck' in F.read_text() and why.count()==0), F.read_text())
    # A server that breaks says nothing about the file.
    broken=lambda route: route.fulfill(status=500,json={'detail':'Guasto.'}); every=re.compile(r'/file/'); p.route(every,broken); write('more'); check('a save that breaks the server says why, and offers no deletion', comes(lambda: why.count()==1 and 'Guasto' in why.inner_text()) and p.get_by_role('button',name='Elimina il mio testo').count()==0, p.locator('.notice.bad').all_inner_texts())
    p.unroute(every,broken); (why.get_by_role('button',name='Riprova').click() if why.count() else None); check('and is tried again', comes(lambda: 'more' in F.read_text() and why.count()==0), F.read_text())
    # The file goes away, or the server breaks, between the notice and the choice.
    write('mine again'); F.write_text('by others\n'); look(); again=p.get_by_role('button',name='Ricarica dal disco'); comes(lambda: again.count()==1); p.wait_for_timeout(1500)
    def vanish(route): F.unlink(missing_ok=True); route.continue_()  # not before: the notice would change under the click
    p.route(reading,vanish); again.click(); check('a file that has gone is not a reason to close', comes(lambda: gone.count()==1) and 'mine again' in page.inner_text(), tab.count()); p.unroute(reading,vanish)
    p.route(reading,broken); look(); p.wait_for_timeout(500); p.get_by_role('button',name='Tieni la mia versione').click(); check('a server that breaks is not a file that has gone', comes(lambda: p.locator('.notice.bad',has_text='Guasto').count()==1) and not F.exists() and 'mine again' in page.inner_text(), p.locator('.notice.bad').all_inner_texts()); p.unroute(reading,broken)
    # A database that did not answer is not an empty one.
    one={'key':'django:default','name':'shop','engine':'postgresql','origin':'django','production':False,'writable':False}
    asked=[]; p.route('**/databases/',lambda route: route.fulfill(json={'connections':[one],'problem':''}) if route.request.method=='GET' else asked.append(route))
    p.locator('.menubar >> text=Vista').click(); p.locator('.menu [role=menuitem]',has_text='Database').click(); side=p.locator('.db-tables'); check('nobody changes database while one is being read', comes(lambda: asked) and p.locator('#db-connection').is_disabled()); [route.fulfill(status=409,json={'detail':'Il server non risponde.'}) for route in asked]; check('tables that were not read are not said to be none', comes(lambda: 'non sono state lette' in side.inner_text()) and 'ancora tabelle' not in side.inner_text(), side.inner_text()); p.screenshot(path=OUT/'editor-database.png')
    # Of a conversation that is no more nothing is to save.
    check('something is not saved', asks()); p.locator('.menubar >> text=File').first.click(); p.locator('.menu [role=menuitem]',has_text='Elimina la conversazione').click(); p.locator('dialog[open]').get_by_role('button',name='Elimina la conversazione').click(); expect(p.locator('dialog[open]')).to_have_count(0); p.wait_for_timeout(500); check('and then the page closes without asking', not asks())
    # Nor of a project that is no more. Only its folder is open: with a task it is not removed.
    for item in p.request.get('http://localhost:8799/api/tasks/').json(): p.request.delete(f"http://localhost:8799/api/tasks/{item['id']}/",headers=head)
    p.unroute('**/databases/'); here=p.request.post(f"http://localhost:8799/api/projects/{first['project']}/open/",headers=head).json(); F.write_text('last\n'); p.evaluate('localStorage.clear()'); p.goto('about:blank'); p.goto(f"http://localhost:8799/#task-{here['id']}"); p.locator('.stripe').first.wait_for()
    if not comes(lambda: row.count()): p.locator('.menubar >> text=Vista').click(); p.locator('.menu [role=menuitem]',has_text='Progetto').click()
    row.wait_for(); begin('last'); F.chmod(0o444); write('unreachable'); check('a text of the project is not saved', comes(lambda: why.count()==1) and asks())
    p.click('.gear summary'); p.click('text=Impostazioni del progetto'); p.get_by_role('button',name='Togli da Banco').click(); p.locator('dialog[open]').last.get_by_role('button',name='Togli',exact=True).click(); expect(p.locator('dialog[open]')).to_have_count(0); p.wait_for_timeout(500); check('the project is removed', not p.request.get('http://localhost:8799/api/projects/').json()); check('and nothing asks for its texts', not asks()); lost=p.locator('.notice.bad',has_text='perso'); check('one is told which text went with it', comes(lambda: lost.count()==1) and F.name in lost.inner_text(), p.locator('.notice').all_inner_texts()); F.chmod(0o644)
    b.close()
print('failed:', failed); raise SystemExit(bool(failed))
