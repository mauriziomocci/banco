"""What a turn leaves to read: operations counted in one line, a picture of the page, code to copy, files that open. The turn is made up here, so that every case is in it."""
import os, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); AXE=os.environ.get('AXE'); failed=[]
if not AXE: print('skip axe: AXE is not set')
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''),flush=True)
    if not ok: failed.append(name)
CODE='class TicketAlreadyValidated(Exception):\n    """Raised once."""'
LONG='\n'.join(f'Punto {n}: rispondi 409.' for n in range(1,31))
Path(SAMPLE,'validations/errors.py').write_text(f'"""What can go wrong while a ticket is validated."""\n\n\n{CODE}\n')  # The files told below are in the project.
def turn():
    rows=[('user','','Impedisci la doppia validazione.'),
      ('tool','','Read: validations/services.py'),('tool','','Edit: validations/services.py'),('tool','','Write: validations/errors.py'),('tool','','MultiEdit: validations/views.py'),
      ('tool','','Bash: grep -n "a && b" "$HOME/notes.txt" | head -5 …'),('tool','','mcp__banco__record_command: pytest -q'),('tool','','mcp__banco__browser_open: http://localhost:8000/'),('tool','','Grep: validate_ticket'),
      ('assistant','','Prima parte. Controllo `validations/views.py`.'),
      ('tool','','Bash: git status --short'),
      ('assistant','',f'Fatto in `validations/errors.py:4`, e non in `validations/none.py`, con `pytest`.\n\n```python\n{CODE}\n```'),
      ('system','','Interrotto.'),
      ('user','',LONG),('tool','','Read: README.md'),('tool','','Glob: *.md'),('assistant','','Prego.')]
    return [{'id':9000+n,'role':role,'author':author,'text':text,'checkpoint':'a'*40 if n==0 else '','created_at':f'2026-12-27T10:{n:02}:00Z'} for n,(role,author,text) in enumerate(rows)]
ALIEN={'id':1,'kind':'page','title':'Di un subagente','text':'','passed':None,'author':'agent','moment':'now','image':True,'created_at':'2026-12-27T10:10:30Z'}
SHOTS=[ALIEN|{'id':2,'title':'Pagina iniziale','created_at':'2026-12-27T10:07:20Z'},ALIEN]
PICTURE=b'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="800"><rect width="1280" height="800" fill="#eef"/><rect width="1280" height="120" fill="#247"/><g font-family="sans-serif"><text x="48" y="80" font-size="52" fill="#fff">Biglietti</text><g font-size="44" fill="#223"><text x="48" y="230">Corsa 12, validato alle 9:05</text><text x="48" y="330">Corsa 14, da validare</text><text x="48" y="430">Corsa 15, da validare</text></g><rect x="48" y="520" width="320" height="96" rx="12" fill="#247"/><text x="112" y="584" font-size="44" fill="#fff">Valida</text></g></svg>'
with sync_playwright() as pw:
    b=pw.chromium.launch(); c=b.new_context(viewport={'width':1440,'height':900},permissions=['clipboard-read','clipboard-write']); p=c.new_page(); broken=[]; p.on('pageerror',lambda e: broken.append(str(e))); c.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(15000); expect.set_options(timeout=15000)
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',SAMPLE); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('#message').wait_for()
    said=turn(); asked=[]
    def task(route):
        if route.request.method!='GET': return route.continue_()
        answer=route.fetch(); body=answer.json(); body['messages']=said; body['status']=state; route.fulfill(response=answer,json=body)
    def evidence(route): asked.append(1); route.fulfill(json=SHOTS)
    state='idle'
    p.route('**/api/tasks/*/',task); p.route('**/api/tasks/*/evidence/',evidence); p.route('**/api/tasks/*/evidence/*/',lambda r: r.fulfill(body=PICTURE,content_type='image/svg+xml'))
    p.reload(); expect(p.locator('.talk')).to_contain_text('Prego.')
    groups=p.locator('.talk .tools'); lines=groups.locator('summary').all_inner_texts()
    check('a closed line counts what the agent did, by kind', lines[0].strip()=='Ha chiesto 3 modifiche, 2 comandi, altre 3 operazioni', lines[0])
    check('one operation is written in full', lines[1].strip()=='Comando git status --short', lines[1]); check('without changes and commands it is a plain number', lines[2].strip()=='Ha chiesto 2 operazioni', lines[2])
    words=lambda s: p.locator(s).first.evaluate('e => [getComputedStyle(e).fontFamily, getComputedStyle(e).fontSize]'); check('it is written like the answers', words('.talk .tools summary span')==words('.talk .assistant .rich p'), (words('.talk .tools summary span'),words('.talk .assistant .rich p')))
    tint=lambda: groups.first.locator('summary span').evaluate('e => getComputedStyle(e).color'); still=tint(); groups.first.locator('summary').hover(); check('and darkens under the mouse', tint()!=still, tint())
    groups.first.locator('summary').click(); rows=groups.first.locator('li'); check('open, there is one box with every operation', groups.first.locator('.sheet').count()==1 and rows.count()==8 and rows.first.is_visible(), rows.count())
    shell=groups.first.locator('.cmd').first; check('a command is read as in a terminal', shell.locator('i').inner_text()=='$' and shell.inner_text().replace('\n',' ').strip()=='$ grep -n "a && b" "$HOME/notes.txt" | head -5 …', shell.inner_text())
    tone=lambda kind: shell.locator(f'.sh-{kind}').all_inner_texts(); check('its names, texts and variables have a colour', (tone('name'),tone('text'))==(['grep','head'],['"a && b"','"$HOME/notes.txt"']), (tone('name'),tone('text')))
    check('nothing offers to copy a command that may be cut', groups.first.locator('button').count()==0)
    # The picture of the page.
    shot=p.locator('.talk .thumb'); check('the page has its small picture, once', shot.count()==1 and shot.get_attribute('href').endswith('/evidence/2/') and shot.locator('img').get_attribute('alt')=='Pagina iniziale', shot.count()); check('it opens apart', shot.count()==1 and shot.get_attribute('target')=='_blank'); check('a picture nobody here took is not shown', p.locator('.talk img[alt="Di un subagente"]').count()==0)
    for theme in ('dark','light'): p.emulate_media(color_scheme=theme); p.locator('.talk').evaluate('e => { e.parentElement.scrollTop = 0; }'); p.wait_for_timeout(250); p.screenshot(path=OUT/f'talk-top-{theme}.png')
    # Code, files, the answer.
    code=p.locator('.talk .code'); code.locator('button').click(); check('the code of an answer is copied whole', p.evaluate('navigator.clipboard.readText()')==CODE); expect(code.locator('[role=status]')).to_have_text('Copiato'); check('the button keeps its name', code.locator('button').get_attribute('aria-label')=='Copia il codice')
    links=p.locator('.talk .rich .file').all_inner_texts(); check('only the files of the project are links', links==['validations/views.py','validations/errors.py:4'], links)
    after=p.locator('.talk .after'); check('a turn has its actions once, under its last answer', after.count()==2, after.count()); check('with the time it was written', '27/12/26' in after.first.inner_text(), after.first.inner_text())
    after.first.locator('button').click(); check('the answer is copied as it was written', p.evaluate('navigator.clipboard.readText()')==said[11]['text'])
    if len(links)==2: p.locator('.talk .rich .file').last.click(); expect(p.locator('.file-tabs')).to_contain_text('errors.py'); expect(p.locator('.foot, .status, footer').first).to_contain_text('4:1')
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(250); p.screenshot(path=OUT/f'talk-{theme}.png')
    # What I wrote is read whole, and it moves with the conversation.
    mine=p.locator('.talk .user .plain').last; check('a long message of mine is all there', mine.evaluate('e => e.scrollHeight <= e.clientHeight + 1') and 'Punto 30' in mine.inner_text(), mine.evaluate('e => [e.scrollHeight, e.clientHeight]'))
    # Every width, with a finger too: nothing sticks out, and the box of the operations is as wide as the one of the code.
    for width, height, touch in ((1440,900,False),(1280,900,False),(1024,900,False),(768,1024,False),(720,450,False),(375,812,True),(320,640,True)):
        q=b.new_context(viewport={'width':width,'height':height},has_touch=touch,is_mobile=touch,storage_state=c.storage_state()).new_page(); q.set_default_timeout(15000)
        q.route('**/api/tasks/*/',task); q.route('**/api/tasks/*/evidence/',evidence); q.route('**/api/tasks/*/evidence/*/',lambda r: r.fulfill(body=PICTURE,content_type='image/svg+xml')); q.goto('http://localhost:8799/')
        q.locator('.status .branch').wait_for(state='attached'); q.wait_for_timeout(300)  # on a page still to come, the click would close it
        if not q.locator('.talk').is_visible(): q.locator('[aria-label^="Conversazione"], [aria-label^="Agente"]').first.click()
        expect(q.locator('.talk')).to_contain_text('Prego.'); q.locator('.talk .tools summary').first.click(); q.wait_for_timeout(200)
        wide=lambda s: round(q.locator(s).first.bounding_box()['width']); check(f'{width}: the box of the operations is as wide as the code', abs(wide('.talk .sheet')-wide('.talk .code pre'))<=1, (wide('.talk .sheet'),wide('.talk .code pre')))
        check(f'{width}: nothing to scroll sideways', q.evaluate("[document.documentElement, ...document.querySelectorAll('.talk, .talk *')].every(e => e.scrollWidth <= e.clientWidth + 1 || getComputedStyle(e).display === 'inline' || e.closest('.said, svg, summary'))"))
        q.locator('.talk .user').first.hover(); q.wait_for_timeout(100)
        gaps=q.evaluate("(() => { const r = (s) => document.querySelector(s).getBoundingClientRect(), a = r('.talk .user > .link'), z = r('.talk .thumb'), b = r('.talk .sheet'); return [z.top - a.bottom, b.top - z.bottom]; })()"); check(f'{width}: the picture leaves room to what is above and below', min(gaps)>=8, gaps)
        inside=q.evaluate("(() => { const a = document.querySelector('.talk .code').getBoundingClientRect(), z = document.querySelector('.talk .code .copy').getBoundingClientRect(); return [a.bottom - z.bottom, a.right - z.right]; })()"); check(f'{width}: the copy button stays in its box', min(inside)>=0, inside)
        check(f'{width}: the count is read whole', q.locator('.talk .tools summary span').first.evaluate('e => e.scrollWidth <= e.clientWidth + 1'))
        if touch: low=q.locator('.talk .file').first.bounding_box()['height']; check(f'{width}: the name of a file stays in its line', low<=46, low); size=q.locator('.talk .thumb').bounding_box(); check(f'{width}: the small picture is big enough for a finger', min(size['width'],size['height'])>=44, size)
        if AXE:
            for theme in ('light','dark'): q.emulate_media(color_scheme=theme); q.wait_for_timeout(150); q.evaluate(Path(AXE).read_text()); bad=q.evaluate("axe.run('.talk').then(r => r.violations.map(v => v.id + ': ' + v.nodes[0].target))"); check(f'{width} {theme}: axe finds nothing in the conversation', not bad, bad)
        if width in (720,375,320): q.locator('.talk').evaluate('e => { e.parentElement.scrollTop = 0; }'); q.screenshot(path=OUT/f'talk-{width}.png')
        q.context.close()
    # At work: the last answer may not be the last.
    state='working'; p.reload(); expect(p.locator('.pulse')).to_contain_text('Al lavoro'); check('while it works the last turn has no actions yet', p.locator('.talk .after').count()==1, p.locator('.talk .after').count())
    grey=lambda s: p.locator(s).evaluate('e => getComputedStyle(e).color'); check('at work is said quietly', grey('.pulse')==p.locator('.talk .tools').first.evaluate('e => getComputedStyle(e).color'), grey('.pulse')); p.emulate_media(reduced_motion='reduce'); check('and stands still for who asked it', p.locator('.pulse *').evaluate_all("l => l.every(e => getComputedStyle(e).animationName === 'none')"))
    # Without a page among the operations the list of the evidence is not read.
    state='idle'; said=[m for m in said if 'browser_open' not in m['text']]; asked.clear(); p.reload(); expect(p.locator('.talk')).to_contain_text('Prego.'); p.wait_for_timeout(600); check('without a page nobody reads the evidence', not asked, len(asked))
    # The browser may refuse: then it is said, and the button does not claim it.
    p.evaluate("() => { navigator.clipboard.writeText = () => Promise.reject(new Error('no')); }"); code.locator('button').click(); refused=p.locator('.notice.bad'); expect(refused).to_contain_text('non ha permesso a Banco di copiare'); check('a refused copy is not called done', code.locator('[role=status]').inner_text()=='')
    p.evaluate("() => { delete navigator.clipboard.writeText; }"); after.first.locator('button').click(); expect(after.first.locator('[role=status]')).to_have_text('Copiato'); check('a copy that works leaves the notice where it is', refused.count()==1)
    # Served without https the browser gives no clipboard: a button that does nothing is not offered.
    p.add_init_script("Object.defineProperty(navigator, 'clipboard', { value: undefined })"); p.reload(); expect(p.locator('.talk')).to_contain_text('Prego.'); check('without a clipboard nothing offers to copy, and the time stays', p.locator('.talk .copy').count()==0 and p.locator('.talk .after').count()==2, (p.locator('.talk .copy').count(),p.locator('.talk .after').count()))
    check('no error in the page', not broken, broken[:2]); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
