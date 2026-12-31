"""A comment goes to the line it was written on, whatever happens to the file in the meantime."""
import itertools
import os
import pathlib
import re
import shutil
import subprocess

from playwright.sync_api import expect, sync_playwright

R=pathlib.Path('/tmp/notesdemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); shutil.rmtree(R,ignore_errors=True); R.mkdir()
def g(*a): return subprocess.run(['git',*a],cwd=R,text=True,capture_output=True,check=True).stdout.strip()
F=R/'orders.py'; rows=[f'step_{n} = {n}' for n in range(1,61)]
def put(lines): F.write_text('\n'.join(lines)+'\n')
g('init','-q','-b','main'); g('config','user.name','Dev'); g('config','user.email','dev@example.com'); put(rows); g('add','-A'); g('commit','-qm','chore: start'); rows[9]='step_10 = 100'; put(rows)
failed=[]; turn=itertools.count(1001)
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.on('pageerror',lambda e: check('no error in the page',False,str(e))); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=12000)
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','notes'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    p.evaluate("""async () => { const { csrf } = await (await fetch('/api/auth/')).json(), post = async (path, method, body) => (await fetch('/api/' + path, { method, headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: JSON.stringify(body) })).json(); const [project] = await (await fetch('/api/projects/')).json(), provider = await post('providers/', 'POST', { name: 'Script', kind: 'anthropic_compatible', base_url: 'http://localhost:1298', model: 'script' }); const { id } = await post('tasks/', 'POST', { project: project.id, provider: provider.id, prompt: '' }); await post(`tasks/${id}/`, 'PATCH', { title: 'Un altro task' }); }"""); p.reload(); p.locator('.talk .start').wait_for()
    row=p.locator('.tree [role=treeitem]',has_text='orders.py'); row.wait_for(); row.dblclick(); p.locator('.cm-line').first.wait_for()
    page=p.locator('.cm-content:visible'); box=p.locator('.note textarea'); look=p.locator('.crumbs button',has_text='Differenze'); look.click(); p.locator('.cm-changedLine').first.wait_for(); check('a file without comments leaves none in the browser', not p.evaluate("Object.keys(localStorage).filter((k) => k.startsWith('banco-note-'))"), p.evaluate("Object.keys(localStorage).filter((k) => k.startsWith('banco-note-'))"))
    line=lambda text: p.locator('.cm-line').get_by_text(text,exact=True)
    def pick(row):  # the button beside that line
        row.scroll_into_view_if_needed(); at=row.bounding_box(); gutter=p.locator('.note-gutter:visible').bounding_box(); p.mouse.click(gutter['x']+8,at['y']+8); box.wait_for()
    plus=lambda text: pick(line(text))
    def saved(done):  # the file, when what was typed is in it
        for _ in range(100):
            if done(F.read_text()): break
            p.wait_for_timeout(100)
        return F.read_text()
    calm=lambda: expect(p.locator('.file-tabs .unsaved')).to_have_count(0)  # what was typed is on the disk, and the page knows it
    def settles(want, seen=None):  # what is seen, or where the comment is
        for _ in range(40):
            if (seen or where)()==want: break
            p.wait_for_timeout(100)
        return (seen or where)()==want
    def after(text, keys):  # the cursor at the end of that line, then the keys
        line(text).click(); p.keyboard.press('End')
        for key in keys: p.keyboard.press(key) if key in ('Enter','ArrowUp','Home') else p.keyboard.type(key)
    above=lambda: p.evaluate("document.querySelector('.note textarea')?.closest('.note-host').previousElementSibling?.textContent")
    def sent():  # what the server is told: the number and the text of the line, which must agree with the file, and how many times the comment is on the page
        with p.expect_request(lambda r: r.method=='POST' and r.url.endswith('/comments/')) as asked: p.get_by_role('button',name='Aggiungi commento').click()
        expect(box).to_have_count(0); told=asked.value.post_data_json; written=p.locator('.note').filter(has_text='Da inviare'); written.first.wait_for(); p.wait_for_timeout(500); times=written.count(); written.first.get_by_role('button',name='Elimina').click(); expect(written).to_have_count(0); return [told['line'],told['line_text'],times]
    def goes(name, text):
        if not box.is_visible(): check(name,False,'the comment is not in sight'); return
        for _ in range(20):  # the page draws the comment again after the text
            if above()==text: break
            p.wait_for_timeout(100)
        shown=above(); told=sent(); now=saved(lambda now: text in now.split('\n')).split('\n'); check(name, shown==text and text in now and told==[now.index(text)+1,text,1], [shown,told])
    # The differences are asked for while the file is being read again: they stay.
    held=[]; slow=lambda url: '/file/?path=' in url
    look.click(); expect(look).to_have_attribute('aria-pressed','false'); p.route(slow,lambda r: held.append(r)); put(['first = 0',*rows]); p.evaluate("window.dispatchEvent(new Event('focus'))")
    for _ in range(100):
        if held: break
        p.wait_for_timeout(100)
    look.click(); expect(look).to_have_attribute('aria-pressed','true'); [r.continue_() for r in held]; p.unroute(slow); line('first = 0').wait_for()
    check('the differences asked for while the file is read stay',look.get_attribute('aria-pressed')=='true',look.get_attribute('aria-pressed'))
    if look.get_attribute('aria-pressed')!='true': look.click()
    # Another hand puts the file back just after a save, before the page hears of it: it is read again.
    was=F.read_text(); task=re.compile(r'/api/tasks/[^/]+/$'); held=[]; p.route(task,lambda r: held.append(r)); after('step_12 = 12',['0']); saved(lambda text: 'step_12 = 120' in text.split('\n')); F.write_text(was); p.evaluate("window.dispatchEvent(new Event('focus'))")
    for _ in range(50):
        if held: break
        p.wait_for_timeout(100)
    [r.continue_() for r in held]; p.unroute(task); seen=lambda: [x for x in p.locator('.cm-line').all_inner_texts() if x.startswith('step_12')]; check('a file put back just after a save is read again',settles(['step_12 = 12'],seen),seen())
    def back(lines, end='\n'):  # the file is written by another hand, with a first line never seen before, and the page has read it
        first=f'step_1 = {next(turn)}'; F.write_text('\n'.join([first,*lines[1:]])+end); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.evaluate("document.querySelector('.cm-scroller').scrollTop = 0"); line(first).wait_for(); return F.read_text()
    # Typing beside a comment changes what is typed and nothing else: no line is joined to the next one.
    def beside(name, text, add, keys, want, end='\n'):
        text_before=back([*rows[:-1],'step_60 = 6'],end); plus(text); box.fill('Why?')
        if add: p.get_by_role('button',name='Aggiungi commento').click(); expect(box).to_have_count(0); p.locator('.cm-content .note').wait_for()
        for key in keys: line(key[1:]).click() if key[0]=='@' else p.keyboard.press(key) if key in ('Enter','Home','End','Delete') else p.keyboard.type(key)
        under=p.evaluate("document.querySelector('.cm-content .note')?.closest('.note-host').previousElementSibling?.textContent"); hoped=text_before.replace(*want); now=saved(lambda text: text==hoped); check(f"beside {'a comment' if add else 'half a comment'}: {name}", now==hoped, [x for x in now.split('\n') if x not in rows])
        if name=='a new line after it': check(f"and {'a comment' if add else 'half a comment'} stays under its own line", under==text, under)
        p.locator('.note').get_by_role('button',name='Elimina' if add else 'Annulla',exact=True).first.click(); expect(p.locator('.note')).to_have_count(0)
    for add in (True,False):
        beside('at the end of its line','step_12 = 12',add,['@step_12 = 12','End','0','0'],('step_12 = 12','step_12 = 1200'))
        beside('a new line after it','step_12 = 12',add,['@step_12 = 12','End','Enter','x'],('step_12 = 12','step_12 = 12\nx'))
        beside('at the start of the next line','step_12 = 12',add,['@step_13 = 13','Home','x'],('step_13','xstep_13'))
        beside('the next line is joined on purpose','step_12 = 12',add,['@step_12 = 12','End','Delete'],('12\nstep_13','12step_13'))
        beside('at the end of the file','step_60 = 6',add,['@step_60 = 6','End','0'],('step_60 = 6','step_60 = 60'),'')
    back(rows)
    after('step_10 = 100',['Enter','fresh = 1']); plus('fresh = 1'); box.fill('Why?'); goes('a line that was just written','fresh = 1')
    after('step_8 = 8',['Enter','one = 1','Enter','two = 2']); plus('step_12 = 12'); box.fill('Why?'); goes('a line below others that were just written','step_12 = 12')
    plus('step_12 = 12'); box.fill('Why?'); after('step_9 = 9',['Enter','three = 3']); goes('others are written above while the comment is open','step_12 = 12')
    plus('step_12 = 12'); box.fill('Why?'); after('step_12 = 12',['0']); goes('the line itself is changed while the comment is open','step_12 = 120')
    plus('step_12 = 120'); box.fill('Why?'); after('step_12 = 120',['Enter','four = 4']); goes('a line is written right below','step_12 = 120')
    plus('step_12 = 120'); box.fill('Why?'); after('step_9 = 9',['Enter','five = 5']); after('step_12 = 120',['0']); saved(lambda text: 'step_12 = 1200' in text.split('\n')); calm(); put(['above = 0',*F.read_text().rstrip('\n').split('\n')]); p.evaluate("window.dispatchEvent(new Event('focus'))"); line('above = 0').wait_for(); goes('and then another hand writes in the file','step_12 = 1200')
    # A comment that was added follows its line too, and does not go with the ones that lost it.
    plus('step_14 = 14'); box.fill('Why?'); p.get_by_role('button',name='Aggiungi commento').click(); expect(box).to_have_count(0); added=p.locator('.cm-content .note'); added.wait_for(); after('step_14 = 14',['0']); after('step_9 = 9',['Enter','six = 6']); line('step_14 = 140').wait_for(); saved(lambda text: {'six = 6','step_14 = 140'} <= {*text.split('\n')}); calm()
    under=p.evaluate("document.querySelector('.cm-content .note')?.closest('.note-host').previousElementSibling?.textContent"); check('a comment that was added follows its line', under=='step_14 = 140' and not p.locator('.orphans').count(), [under, p.locator('.orphans').count()])
    put([x for x in F.read_text().rstrip('\n').split('\n') if not x.startswith('step_14')]); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.locator('.orphans .note').wait_for(); check('without its line on the disk it is said', p.locator('.cm-content .note').count()==0); p.locator('.orphans .note').get_by_role('button',name='Elimina').click(); expect(p.locator('.note')).to_have_count(0)
    # Its line goes away with others, as when they are formatted, and comes back: the comment knows it again.
    def three(): line('step_15 = 15').click(); p.keyboard.press('Home'); p.keyboard.press('Shift+ArrowDown'); p.keyboard.press('Shift+ArrowDown'); p.keyboard.press('Shift+End')
    for name,text in (('first','step_15 = 15'),('second','step_16 = 16'),('last','step_17 = 17')):
        plus(text); box.fill('Why?'); three(); p.keyboard.type('gone = 0'); line(text).wait_for(state='detached'); check(f'without its line the comment stays above the code, the {name} of three', box.is_visible() and above() is None and p.locator('.cm-content .note').count()==0, above()); box.fill('Why not?'); calm(); page.press('ControlOrMeta+z'); line(text).wait_for(); goes(f'its line is replaced with others, and comes back, the {name} of three',text)
    plus('step_16 = 16'); box.fill('Why?'); line('step_15 = 15').click(); p.keyboard.press('Home'); p.keyboard.press('Shift+ArrowDown'); p.keyboard.press('Shift+ArrowDown'); p.keyboard.press('Shift+End'); p.evaluate("(text) => document.execCommand('insertText', false, text)",'two = 2\nthree = 3\nstep_16 = 16\nstep_17 = 17'); line('three = 3').first.wait_for(); goes('its line is written again among others','step_16 = 16')
    # Another hand changes the line while the comment is being written: it goes with the line it was written for, and the keyboard stays in it.
    plus('step_20 = 20'); box.fill('Why'); put([x.replace('step_20 = 20','step_20 = 21') for x in F.read_text().rstrip('\n').split('\n')]); p.evaluate("window.dispatchEvent(new Event('focus'))"); line('step_20 = 21').wait_for(); p.wait_for_timeout(300); p.keyboard.type('?'); check('the keyboard stays in the comment', box.input_value()=='Why?', box.input_value())
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'notes-lost-{theme}.png')
    p.emulate_media(color_scheme='light'); shown=above(); told=sent(); check('a comment without its line goes with the line it was written for', shown is None and told[1:]==['step_20 = 20',1], [shown,told])
    # The same for one that was added: it is said that its line is gone, and it goes back under it.
    plus('step_18 = 18'); box.fill('Why?'); p.get_by_role('button',name='Aggiungi commento').click(); expect(box).to_have_count(0); added.wait_for(); under=lambda: p.evaluate("document.querySelector('.cm-content .note')?.closest('.note-host').previousElementSibling?.textContent"); where=lambda: [under(), p.locator('.orphans .note').count()]
    line('step_18 = 18').click(); p.keyboard.press('ControlOrMeta+y'); check('the line of a comment that was added is cut away: it is said', settles([None,1]), where()); page.press('ControlOrMeta+z'); check('and its line comes back', settles(['step_18 = 18',0]), where())
    with p.expect_response(lambda r: r.request.method=='PUT' and '/file/' in r.url): after('step_18 = 18',['0'])
    check('it follows its line', settles(['step_18 = 180',0]), where()); p.wait_for_timeout(300)  # a text still to save would wait here, differences and all
    tasks=p.locator('.tasks [role=treeitem]'); p.keyboard.press('ControlOrMeta+2'); tasks.filter(has_text='Un altro task').click(); expect(p.locator('.note')).to_have_count(0); tasks.filter(has_text='Cartella del progetto').click(); expect(look).to_have_attribute('aria-pressed','false'); look.click(); check('after another task the file is read again: its line has other words now, and it is said', settles([None,1]), where()); p.keyboard.press('ControlOrMeta+1'); row.wait_for(); p.locator('.orphans .note').get_by_role('button',name='Elimina').click(); expect(p.locator('.note')).to_have_count(0)
    # Reformatted, the lines between two that change keep their comments, and the ones that change too.
    plus('step_18 = 180'); box.fill('Why?'); p.get_by_role('button',name='Aggiungi commento').click(); expect(box).to_have_count(0); added.wait_for()
    after('step_18 = 180',['Enter','a=1','Enter','step_19b=19','Enter','b=2']); settles(['step_18 = 180',0]); line('step_18 = 180').click(); p.keyboard.press('Home'); p.keyboard.press('ArrowRight'); [p.keyboard.press('ArrowRight') for _ in range(6)]; p.keyboard.type(' '); settles(['step_18  = 180',0]); page.press('ControlOrMeta+Alt+l'); line('b = 2').wait_for(); check('a comment follows its line when the file is reformatted', settles(['step_18 = 180',0]), where()); added.get_by_role('button',name='Elimina').click(); expect(p.locator('.note')).to_have_count(0)
    # --- equal lines: the comment is on the second of three, four lines from each of the others
    TWINS=[*rows[:12],*[x for name,one in (('a','one = 1'),('b','two = 2'),('c','three = 3')) for x in (f'def {name}():',f'    {one}','    return None','')],*rows[24:]]; twin=lambda n: line('return None').nth(n); LOST=[None,None,1]; OWN=['    two = 2','    return None',0]
    spot=lambda: p.evaluate("() => { const box = document.querySelector('.cm-content .note')?.closest('.note-host'), own = box?.previousElementSibling; return [own?.previousElementSibling?.textContent ?? null, own?.textContent ?? null, [...document.querySelectorAll('.note')].filter((e) => !e.closest('.cm-content')).length]; }"); stands=lambda want: settles(want,spot); told_above=lambda: p.evaluate("document.querySelector('.orphans')?.innerText ?? ''")
    look_back=lambda: p.evaluate("window.dispatchEvent(new Event('focus'))"); cut=lambda at: (at.click(), p.keyboard.press('ControlOrMeta+y'), p.wait_for_timeout(600))  # apart, so that they are undone apart
    calm(); before_twins=F.read_text().rstrip('\n').split('\n')
    def fresh(lines): calm(); return back(lines).rstrip('\n').split('\n')
    def write(at, add):
        pick(at); box.fill('Why?')
        if add: p.get_by_role('button',name='Aggiungi commento').click(); expect(box).to_have_count(0); added.wait_for()
    def drop(add): p.locator('.note').get_by_role('button',name='Elimina' if add else 'Annulla',exact=True).first.click(); expect(p.locator('.note')).to_have_count(0)
    for who,add in (('being written',False),('that was added',True)):
        fresh(TWINS); write(twin(1),add); check(f'a comment {who} is on the line that was chosen among three equal ones', stands(OWN), spot())
        cut(twin(1)); check(f'its line is cut away: a comment {who} goes to no equal one', stands(LOST), spot()); check(f'and it says which line is gone, {who}', "La riga 19 non c'è più: return None" in told_above(), told_above()[:80])
        cut(twin(0)); page.press('ControlOrMeta+z'); p.wait_for_timeout(600); check(f'undo gives back another equal line: it is not the one of a comment {who}', stands(LOST), spot()); page.press('ControlOrMeta+z'); check(f'undo gives back its own, {who}', stands(OWN), spot())
        if add: drop(True)
        else: told=sent(); check('and it is sent with that line', told==[19,'    return None',1], told)
        now=fresh(TWINS); write(twin(1),add); now[18]='    return 1'; put(now); look_back(); line('return 1').wait_for(); check(f'another program changes its line: a comment {who} goes to no equal one', stands(LOST), spot())
        drop(add)
        now=fresh(TWINS); write(twin(1),add); put([now[0],'new_1 = 1','new_2 = 2','new_3 = 3','new_4 = 4',*now[1:]]); look_back(); line('new_4 = 4').wait_for(); check(f'another program adds four lines above: a comment {who} goes down with its line', stands(OWN), spot())
        if add: drop(True)
        else: told=sent(); check('and it is sent with the new number', told==[23,'    return None',1], told)
    # Typed in while it has no line. An accent half typed is lost when the box is taken away and put back.
    now=fresh(TWINS); write(line('two = 2'),False); now[17]='    two = 20'; put(now); look_back(); line('two = 20').wait_for(); stands(LOST)
    p.evaluate("() => { window.again = 0; new MutationObserver((found) => { window.again += found.length; }).observe(document.querySelector('.note textarea').closest('.note-host').parentElement, { childList: true }); }"); p.keyboard.type(' Because'); p.wait_for_timeout(300)
    check('typed in without its line, the comment keeps the keyboard and stays where it is', spot()==LOST and box.input_value()=='Why? Because' and box.evaluate('e => e === document.activeElement') and p.evaluate('window.again')==0, [spot(), box.input_value(), p.evaluate('window.again')]); drop(False)
    # An empty line is a line too.
    fresh(TWINS); blank=twin(1).locator('xpath=ancestor-or-self::*[contains(@class,"cm-line")][1]/following-sibling::*[contains(@class,"cm-line")][1]'); write(blank,False); check('a comment on an empty line', stands(['    return None','',0]), spot())
    blank.click(); p.keyboard.press('Backspace'); check('the empty line is joined to the one above: the comment does not go with it', stands(LOST), spot()); check('and it says that it was empty', "La riga 20 non c'è più: era vuota" in told_above(), told_above()[:80])
    page.press('ControlOrMeta+z'); check('the empty line comes back, and the comment with it', stands(['    return None','',0]), spot()); told=sent(); check('and it is sent as empty', told==[20,'',1], told)
    # The file is closed and opened again, with nobody that writes in it in the meantime: only the text tells where the comment is.
    for name,want in (('and is on its line',OWN),('and, without its line, goes to no equal one',LOST)):
        fresh(TWINS); write(twin(1),False)
        if want==LOST: cut(twin(1))
        calm(); p.locator('.file-tabs .tab',has_text='orders.py').locator('.icon').click(); expect(box).to_have_count(0); row.dblclick(); look.wait_for()
        if look.get_attribute('aria-pressed')!='true': look.click()
        box.wait_for(); check(f'closed and opened again, the comment is still there {name}', stands(want) and box.input_value()=='Why?', [spot(), box.input_value()]); drop(False)
    # The comment was sent and has not come yet: what is typed in the meantime moves its line.
    def hold(url, then):
        held=[]; p.route(url,lambda r: held.append(r)); then()
        for _ in range(100):
            if held: break
            p.wait_for_timeout(100)
        return held, lambda: ([r.continue_() for r in held], p.unroute(url))
    fresh(TWINS); pick(twin(1)); box.fill('Why?'); held,release=hold(task,lambda: p.get_by_role('button',name='Aggiungi commento').click()); expect(box).to_have_count(0); after('step_2 = 2',['Enter','n = 1','Enter','n = 2','Enter','n = 3','Enter','n = 4']); release(); added.wait_for(); check('lines written above before the comment comes: it is on its line', bool(held) and stands(OWN), [len(held), spot()]); drop(True)
    # It comes with the news that the file has changed: until the file is read, its number is about another text.
    now=fresh(TWINS)
    with p.expect_request(lambda r: r.method=='GET' and bool(task.search(r.url))) as asked: look_back()
    asked.value.response().finished(); url=asked.value.url; put([now[0],'new_1 = 1','new_2 = 2','new_3 = 3','new_4 = 4',*now[1:]])
    held,release=hold(slow,lambda: p.evaluate("async (url) => { const { csrf } = await (await fetch('/api/auth/')).json(); await fetch(url + 'comments/', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: JSON.stringify({ path: 'orders.py', side: 'new', line: 23, line_text: '    return None', body: 'Why?' }) }); window.dispatchEvent(new Event('focus')); }",url))
    p.wait_for_timeout(500); early=spot(); release(); line('new_4 = 4').wait_for(); check('a comment that comes before its text waits for it', bool(held) and early==[None,None,0], [len(held), early]); check('and is on its line', stands(OWN), spot()); drop(True)
    # The formatter changes the lines above and below it, and its own blanks.
    fresh([*rows[:20],'if step_2 :','  b=1','  c = 1','  d=1',*rows[24:]]); write(line('c = 1'),True); line('c = 1').click(); page.press('ControlOrMeta+Alt+l'); line('d = 1').wait_for(); check('reformatted, a comment between two lines that change keeps its line', stands(['    b = 1','    c = 1',0]), spot()); drop(True)
    # Without the other windows, on its line and then without it, at the widths of a computer and of a phone.
    def pictures(name):
        for width,height in ((1280,800),(375,800),(320,800),(320,256)):
            p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300); box.scroll_into_view_if_needed(); wide=p.evaluate('document.documentElement.scrollWidth'); check(f'{width} x {height}: a comment {name} is not wider than the page', wide<=width, wide)
            for theme in ('dark','light'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f"notes-{name.replace(' ','-')}-{width}x{height}-{theme}.png")
    fresh(TWINS); write(line('two = 2'),False); p.keyboard.press('ControlOrMeta+Shift+F12'); pictures('on its line'); p.set_viewport_size({'width':1440,'height':900}); cut(line('two = 2')); stands(LOST); pictures('without a line')
    # The last is a low window, as with 400% zoom: the code stays in sight, and the box above it scrolls.
    room=p.evaluate("() => { const holder = document.querySelector('.note textarea').closest('.note-host').parentElement, own = holder.getBoundingClientRect(), code = document.querySelector('.cm-editor').getBoundingClientRect(); return [Math.round(Math.min(code.bottom, innerHeight) - Math.max(code.top, 0)), holder.scrollHeight > holder.clientHeight, getComputedStyle(holder).overflowY, Math.round(own.height)]; }"); check('320 x 256: two lines of code under a comment without its line, which scrolls', room[0]>=40 and room[1:3]==[True,'auto'], room)
    last=p.locator('.note').get_by_role('button',name='Annulla',exact=True); last.scroll_into_view_if_needed(); part=last.evaluate("(e) => { const r = e.getBoundingClientRect(), o = e.closest('.note-host').parentElement.getBoundingClientRect(); return Math.round(Math.min(r.bottom, o.bottom, innerHeight) - Math.max(r.top, o.top, 0)); }"); check('320 x 256: its buttons come in sight', part>=20, part)
    drop(False); p.set_viewport_size({'width':1440,'height':900}); p.locator('.bar [aria-label^="Conversazione"]').click(); p.keyboard.press('ControlOrMeta+1'); row.wait_for(); fresh(before_twins)
    # The button beside a line takes the keyboard to the comment, also when it has words already.
    plus('step_11 = 11'); check('the keyboard goes to a new comment', box.evaluate('e => e === document.activeElement')); box.fill('Half'); plus('step_13 = 13'); expect(box).to_have_value('Half'); check('and to one that moves', box.evaluate('e => e === document.activeElement') and above()=='step_13 = 13', above()); p.keyboard.press('End'); p.keyboard.type(' done'); check('what is typed goes there', box.input_value()=='Half done', box.input_value())
    # Back among the lines that did not change, which the differences fold away.
    kept=F.read_text(); look.click(); expect(box).to_have_count(0); F.write_text(kept.replace('step_60 = 60','step_60 = 6').replace('step_40 = 40','step_40 = 4')); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.wait_for_timeout(1000); page.click(); p.keyboard.press('ControlOrMeta+Home'); look.click(); p.locator('.cm-changedLine').first.wait_for()
    plus('step_13 = 13'); p.get_by_role('button',name='Annulla',exact=True).last.click(); expect(box).to_have_count(0)
    p.evaluate("""() => { const key = Object.keys(localStorage).find((k) => k.startsWith('banco-note-')); localStorage.setItem(key, JSON.stringify({side: 'new', line: 40, line_text: 'step_33 = 33', body: 'Far away'})); }"""); p.reload(); p.locator('.crumbs').wait_for()
    if not p.locator('.cm-changedLine').count(): row.wait_for(); row.dblclick(); look.click()
    p.locator('.cm-changedLine').first.wait_for(); settles('step_33 = 33',above); check('a comment that comes back is not folded away, and the rest is', box.count()==1 and box.is_visible() and above()=='step_33 = 33' and p.locator('.cm-collapsedLines').count()==1, [box.count(), p.locator('.cm-collapsedLines').count()]); box.scroll_into_view_if_needed(); p.screenshot(path=OUT/'notes-back.png')
    # A finger needs 44 pixels.
    hand=b.new_context(viewport={'width':1280,'height':800},has_touch=True,is_mobile=True,storage_state=p.context.storage_state()).new_page(); hand.set_default_timeout(12000); hand.goto('http://localhost:8799/'); hand.locator('.crumbs button',has_text='Differenze').click(); hand.locator('.note textarea').wait_for(); small=hand.evaluate("[...document.querySelectorAll('.note button')].map((e) => [e.textContent, e.getBoundingClientRect()]).filter(([, r]) => r.width < 44 || r.height < 44).map(([name, r]) => [name, r.width, r.height])"); check('a finger finds the buttons of a comment', hand.locator('.note button').count()>1 and not small, small)
    b.close()
print('failed:', failed); raise SystemExit(bool(failed))
