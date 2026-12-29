"""A comment goes to the line it was written on, whatever happens to the file in the meantime."""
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
failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.on('pageerror',lambda e: check('no error in the page',False,str(e))); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=12000)
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','notes'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    row=p.locator('.tree [role=treeitem]',has_text='orders.py'); row.wait_for(); row.dblclick()
    page=p.locator('.cm-content:visible'); box=p.locator('.note textarea'); look=p.locator('.crumbs button',has_text='Differenze'); look.click(); p.locator('.cm-changedLine').first.wait_for()
    line=lambda text: p.locator('.cm-line').get_by_text(text,exact=True)
    def plus(text):
        line(text).scroll_into_view_if_needed(); at=line(text).bounding_box(); gutter=p.locator('.note-gutter:visible').bounding_box(); p.mouse.click(gutter['x']+8,at['y']+8); box.wait_for()
    def saved(done):  # the file, when what was typed is in it
        for _ in range(100):
            if done(F.read_text()): break
            p.wait_for_timeout(100)
        return F.read_text()
    def after(text, keys):  # the cursor at the end of that line, then the keys
        line(text).click(); p.keyboard.press('End')
        for key in keys: p.keyboard.press(key) if key in ('Enter','ArrowUp','Home') else p.keyboard.type(key)
    above=lambda: p.evaluate("document.querySelector('.note textarea')?.closest('.note-host').previousElementSibling?.textContent")
    def sent():  # what the server is told: the number and the text of the line, which must agree with the file, and how many times the comment is on the page
        with p.expect_request(lambda r: r.method=='POST' and r.url.endswith('/comments/')) as asked: p.get_by_role('button',name='Aggiungi commento').click()
        expect(box).to_have_count(0); told=asked.value.post_data_json; written=p.locator('.note').filter(has_text='Da inviare'); written.first.wait_for(); p.wait_for_timeout(500); times=written.count(); written.first.get_by_role('button',name='Elimina').click(); expect(written).to_have_count(0); return [told['line'],told['line_text'],times]
    def goes(name, text):
        if not box.is_visible(): check(name,False,'the comment is not in sight'); return
        shown=above(); told=sent(); now=saved(lambda now: text in now.split('\n')).split('\n'); check(name, shown==text and text in now and told==[now.index(text)+1,text,1], [shown,told])
    # The differences are asked for while the file is being read again: they stay.
    held=[]; slow=lambda url: '/file/?path=' in url
    look.click(); expect(look).to_have_attribute('aria-pressed','false'); p.route(slow,lambda r: held.append(r)); put(['first = 0',*rows]); p.evaluate("window.dispatchEvent(new Event('focus'))")
    for _ in range(100):
        if held: break
        p.wait_for_timeout(100)
    look.click(); expect(look).to_have_attribute('aria-pressed','true'); [r.continue_() for r in held]; p.unroute(slow); line('first = 0').wait_for(); p.wait_for_timeout(500)
    check('the differences asked for while the file is read stay',look.get_attribute('aria-pressed')=='true',look.get_attribute('aria-pressed'))
    if look.get_attribute('aria-pressed')!='true': look.click()
    # Another hand puts the file back just after a save, before the page hears of it: it is read again.
    was=F.read_text(); task=re.compile(r'/api/tasks/[^/]+/$'); held=[]; p.route(task,lambda r: held.append(r)); after('step_12 = 12',['0']); saved(lambda text: 'step_12 = 120' in text.split('\n')); F.write_text(was); p.evaluate("window.dispatchEvent(new Event('focus'))")
    for _ in range(50):
        if held: break
        p.wait_for_timeout(100)
    [r.continue_() for r in held]; p.unroute(task); p.wait_for_timeout(3000); seen=[x for x in p.locator('.cm-line').all_inner_texts() if x.startswith('step_12')]; check('a file put back just after a save is read again',seen==['step_12 = 12'],seen)
    # Typing beside a comment changes what is typed and nothing else: no line is joined to the next one.
    def beside(name, text, add, keys, want, end='\n'):
        F.write_text('\n'.join([*rows[:-1],'step_60 = 6'])+end); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.wait_for_timeout(800); plus(text); box.fill('Why?')
        if add: p.get_by_role('button',name='Aggiungi commento').click(); expect(box).to_have_count(0); p.locator('.cm-content .note').wait_for()
        for key in keys: line(key[1:]).click() if key[0]=='@' else p.keyboard.press(key) if key in ('Enter','Home','End','Delete') else p.keyboard.type(key)
        hoped='\n'.join([*rows[:-1],'step_60 = 6']).replace(*want)+end; now=saved(lambda text: text==hoped); check(f"beside {'a comment' if add else 'half a comment'}: {name}", now==hoped, [x for x in now.split('\n') if x not in rows]); p.locator('.note').get_by_role('button',name='Elimina' if add else 'Annulla',exact=True).first.click(); expect(p.locator('.note')).to_have_count(0)
    for add in (True,False):
        beside('at the end of its line','step_12 = 12',add,['@step_12 = 12','End','0','0'],('step_12 = 12','step_12 = 1200'))
        beside('a new line after it','step_12 = 12',add,['@step_12 = 12','End','Enter','x'],('step_12 = 12','step_12 = 12\nx'))
        beside('at the start of the next line','step_12 = 12',add,['@step_13 = 13','Home','x'],('step_13','xstep_13'))
        beside('the next line is joined on purpose','step_12 = 12',add,['@step_12 = 12','End','Delete'],('12\nstep_13','12step_13'))
        beside('at the end of the file','step_60 = 6',add,['@step_60 = 6','End','0'],('step_60 = 6','step_60 = 60'),'')
    put(rows); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.wait_for_timeout(1000)
    after('step_10 = 100',['Enter','fresh = 1']); plus('fresh = 1'); box.fill('Why?'); goes('a line that was just written','fresh = 1')
    after('step_8 = 8',['Enter','one = 1','Enter','two = 2']); plus('step_12 = 12'); box.fill('Why?'); goes('a line below others that were just written','step_12 = 12')
    plus('step_12 = 12'); box.fill('Why?'); after('step_9 = 9',['Enter','three = 3']); goes('others are written above while the comment is open','step_12 = 12')
    plus('step_12 = 12'); box.fill('Why?'); after('step_12 = 12',['0']); goes('the line itself is changed while the comment is open','step_12 = 120')
    plus('step_12 = 120'); box.fill('Why?'); after('step_12 = 120',['Enter','four = 4']); goes('a line is written right below','step_12 = 120')
    plus('step_12 = 120'); box.fill('Why?'); after('step_9 = 9',['Enter','five = 5']); after('step_12 = 120',['0']); p.wait_for_timeout(1500); put(['above = 0',*F.read_text().rstrip('\n').split('\n')]); p.evaluate("window.dispatchEvent(new Event('focus'))"); line('above = 0').wait_for(); goes('and then another hand writes in the file','step_12 = 1200')
    # The button beside a line takes the keyboard to the comment, also when it has words already.
    plus('step_11 = 11'); check('the keyboard goes to a new comment', box.evaluate('e => e === document.activeElement')); box.fill('Half'); plus('step_13 = 13'); expect(box).to_have_value('Half'); check('and to one that moves', box.evaluate('e => e === document.activeElement') and above()=='step_13 = 13', above()); p.keyboard.press('End'); p.keyboard.type(' done'); check('what is typed goes there', box.input_value()=='Half done', box.input_value())
    # Back among the lines that did not change, which the differences fold away.
    kept=F.read_text(); look.click(); expect(box).to_have_count(0); F.write_text(kept.replace('step_60 = 60','step_60 = 6').replace('step_40 = 40','step_40 = 4')); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.wait_for_timeout(1000); page.click(); p.keyboard.press('ControlOrMeta+Home'); look.click(); p.locator('.cm-changedLine').first.wait_for()
    plus('step_13 = 13'); p.get_by_role('button',name='Annulla',exact=True).last.click(); expect(box).to_have_count(0)
    p.evaluate("""() => { const key = Object.keys(localStorage).find((k) => k.startsWith('banco-note-')); localStorage.setItem(key, JSON.stringify({side: 'new', line: 40, line_text: 'step_33 = 33', body: 'Far away'})); }"""); p.reload(); p.locator('.crumbs').wait_for()
    if not p.locator('.cm-changedLine').count(): row.wait_for(); row.dblclick(); look.click()
    p.locator('.cm-changedLine').first.wait_for(); p.wait_for_timeout(500); check('a comment that comes back is not folded away, and the rest is', box.count()==1 and box.is_visible() and above()=='step_33 = 33' and p.locator('.cm-collapsedLines').count()==1, [box.count(), p.locator('.cm-collapsedLines').count()]); box.scroll_into_view_if_needed(); p.screenshot(path=OUT/'notes-back.png')
    b.close()
print('failed:', failed); raise SystemExit(bool(failed))
