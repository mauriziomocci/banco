"""The menu on the left margin of the code: who wrote each line and when, the breakpoint, long lines, the problems. Run after reset.sh."""
import os, subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE=Path('/tmp/banco-e2e/ticketing-api'); OUT=Path(os.environ.get('E2E_OUT','.')); failed=[]
def check(name, ok): print('ok  ' if ok else 'FAIL',name); ok or failed.append(name)
g=lambda *a: subprocess.run(['git','-C',str(SAMPLE),*a],check=True,capture_output=True,text=True).stdout.strip()
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_context(viewport={'width':1440,'height':900},color_scheme='dark',locale='it-IT').new_page(); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(10000); expect.set_options(timeout=10000)
    p.on('pageerror',lambda e:check(f'no error in the page: {e}',False))
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(SAMPLE)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi')
    p.locator('.tree [role=treeitem]',has_text='manage.py').dblclick(); p.locator('.cm-line').first.wait_for()
    number=lambda n: p.locator('.cm-lineNumbers .cm-gutterElement').get_by_text(str(n),exact=True)
    menu=p.locator('.menu[role=menu]')
    number(3).click(button='right'); menu.wait_for()
    check('a right click sets no breakpoint', p.locator('.dot:visible').count()==0)
    items=menu.get_by_role('menuitem'); check('Git Blame comes first', 'Git Blame' in items.first.inner_text())
    check('the keyboard is in the menu', items.first.evaluate('(e) => e === document.activeElement'))
    p.screenshot(path=OUT/'margin-menu.png'); p.keyboard.press('Escape'); expect(menu).to_have_count(0)
    check('Esc gives the keyboard back to the code', 'cm-content' in p.evaluate('document.activeElement.className'))
    number(3).click(button='right'); p.keyboard.press('Enter'); author=p.locator('.author').nth(2); author.wait_for()
    who,when,sha=g('log','-1','--format=%an|%ad|%H','--date=format:%d/%m/%y, %H:%M','--','manage.py').split('|')
    check('a choice gives the keyboard back to the code', 'cm-content' in p.evaluate('document.activeElement.className')); check('author, day and time on the line', when in author.inner_text() and who.split()[-1] in author.inner_text())
    title=author.get_attribute('title'); check('the commit in the hint', sha[:10] in title and who in title)
    p.screenshot(path=OUT/'margin-blame-dark.png')
    number(3).click(button='right'); p.click(f'text=Apri il commit {sha[:7]}'); expect(p.locator('.log-detail')).to_contain_text(sha[:10]); check('the commit of the line opens', True)
    p.click('[aria-label^="Git ("]'); expect(p.locator('.log-detail')).to_have_count(0); p.click('[aria-label^="Git ("]'); p.locator('.log-rows button').first.wait_for(); check('the Git window opens again without the old commit', 'Scegli un commit' in p.locator('.log-detail').inner_text())
    p.click('[aria-label^="Git ("]'); expect(p.locator('.under')).to_have_count(0)
    number(4).click(button='right'); p.click('text=Metti il breakpoint'); expect(p.locator('.dot:visible')).to_have_count(1)
    number(4).click(button='right'); p.click('text=Togli il breakpoint'); expect(p.locator('.dot:visible')).to_have_count(0); check('the breakpoint goes on and off', True)
    wide=lambda: p.locator('.cm-lineWrapping').count()>0
    number(4).click(button='right'); p.click('text=Manda a capo le righe lunghe'); p.wait_for_timeout(200); check('long lines wrap', wide()); p.reload(); p.locator('.cm-line').first.wait_for(); check('also after a reload', wide())
    p.emulate_media(color_scheme='light'); number(4).click(button='right'); p.locator('text=Mostra gli autori').click(); p.locator('.author').first.wait_for(); number(4).click(button='right'); p.screenshot(path=OUT/'margin-light.png')
    p.click('text=Nascondi gli autori'); expect(p.locator('.author')).to_have_count(0); check('the authors go away', True)
    # Saving looks at the file again: what the reader is reading stays open.
    p.locator('.cm-line').first.click(); p.keyboard.press('ControlOrMeta+Home'); p.keyboard.insert_text('import re\n'); wrong=p.locator('.cm-lintRange-warning',has_text='re').first; wrong.wait_for(); wrong.hover(); p.locator('.cm-tooltip-hover').wait_for()
    p.wait_for_timeout(400); (SAMPLE/'note.txt').write_text('x'); p.evaluate("window.dispatchEvent(new Event('focus'))"); p.wait_for_timeout(3500); check('a problem stays open while it is read', p.locator('.cm-tooltip-hover').count()==1)
    # The position is the one of the open file, and its tab is in sight whole.
    at=p.locator('.status .cursor'); here=p.locator('.file-tabs .on'); p.locator('.cm-content:visible').click(); p.keyboard.press('ControlOrMeta+End'); far=at.inner_text(); check(f'the caret is away from the start ({far})', far!='1:1')
    for name in ('Dockerfile','compose.yaml','pyproject.toml'): p.locator('.tree [role=treeitem]',has_text=name).first.dblclick(); expect(here).to_contain_text(name); p.wait_for_timeout(500); check(f'{name}: the position is its own ({at.inner_text()})', at.inner_text()=='1:1')
    p.locator('.file-tabs button.name',has_text='manage.py').click(); p.wait_for_timeout(300); check(f'and the first file has kept its own ({at.inner_text()})', at.inner_text()==far)
    whole="""e => { const r = e.getBoundingClientRect(), s = e.parentElement.getBoundingClientRect(); return Math.round(Math.max(s.left - r.left, r.right - Math.min(s.right, innerWidth))); }"""
    p.locator('.file-tabs button.name',has_text='pyproject.toml').click()
    for width in (1440,375,320):
        p.set_viewport_size({'width':width,'height':800}); p.wait_for_timeout(400); cut=here.evaluate(whole); check(f'{width}: the tab of the open file is whole ({cut} px out)', cut<=0)
    for name in ('manage.py','pyproject.toml'): p.evaluate("name => [...document.querySelectorAll('.file-tabs button.name')].find(e => e.textContent.includes(name)).click()",name); p.wait_for_timeout(300); cut=here.evaluate(whole); check(f'320: so is the one just chosen, {name} ({cut} px out)', cut<=0)
    p.screenshot(path=OUT/'margin-tabs-320.png')
    # A breakpoint goes with its line: with Enter at its start, and when the file changes on disk.
    p.set_viewport_size({'width':1440,'height':900}); p.locator('.file-tabs button.name',has_text='manage.py').click(); p.wait_for_timeout(300)
    dotted=lambda: p.evaluate("""() => { const dot = [...document.querySelectorAll('.dot')].find((e) => e.offsetParent && getComputedStyle(e).visibility !== 'hidden'); if (!dot) return null; const y = dot.getBoundingClientRect().top; return [...document.querySelectorAll('.cm-lineNumbers .cm-gutterElement')].find((e) => e.offsetParent && e.style.visibility !== 'hidden' && Math.abs(e.getBoundingClientRect().top - y) < 8)?.textContent ?? null; }""")
    def stands(want, name):
        for _ in range(50):
            if dotted()==want: break
            p.wait_for_timeout(100)
        seen=dotted(); check(f'{name} (line {seen})', seen==want)
    F=SAMPLE/'manage.py'; line=lambda n: F.read_text().split('\n')[n-1]; row=F.read_text().split('\n').index('import os')+1  # the scenes above have added lines
    p.locator('.cm-editor:visible .cm-lineNumbers .cm-gutterElement').get_by_text(str(row),exact=True).click(button='right'); p.click('text=Metti il breakpoint'); stands(str(row),'a breakpoint on the line of import os')
    # The reading of the task is held back: what was moved reaches the server without waiting for it.
    task='http://localhost:8799/api/tasks/1/'; held=[]; p.route(task,held.append)
    kept=lambda: p.request.get(task).json()['breakpoints'].get('manage.py')
    p.locator('.cm-line:visible',has_text='import os').click(); p.keyboard.press('Home'); p.keyboard.press('Enter'); p.keyboard.press('Enter'); stands(str(row+2),'Enter at the start of its line takes it down with the line')
    for _ in range(30):
        if kept()==[row+2]: break
        p.wait_for_timeout(100)
    check(f'and each move is sent at once ({kept()})', kept()==[row+2])
    for route in held: route.continue_()
    p.unroute(task)
    p.locator('.file-tabs button.name',has_text='manage.py').click()
    for _ in range(50):
        if line(row+2)=='import os': break
        p.wait_for_timeout(100)
    check('the two new lines are saved', line(row+2)=='import os')
    p.wait_for_timeout(500); p.reload(); p.locator('.cm-line:visible').first.wait_for(); stands(str(row+2),'and it is kept there')
    F.write_text('# added from outside\n'+F.read_text()); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(p.locator('.cm-line:visible').first).to_contain_text('added from outside'); stands(str(row+3),'a change on disk takes it down too')
    p.wait_for_timeout(500); p.reload(); p.locator('.cm-line:visible').first.wait_for(); stands(str(row+3),'and that is kept too')
    b.close()
print('failed:',failed)
