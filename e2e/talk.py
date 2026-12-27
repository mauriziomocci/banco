"""What a turn leaves to read: operations counted in one line, a picture of the page, code to copy, files that open. The turn is made up here, so that every case is in it."""
import os, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''),flush=True)
    if not ok: failed.append(name)
CODE='class TicketAlreadyValidated(Exception):\n    """Raised once."""'
def turn():
    rows=[('user','','Impedisci la doppia validazione.'),
      ('tool','','Read: validations/services.py'),('tool','','Edit: validations/services.py'),('tool','','Write: validations/errors.py'),('tool','','MultiEdit: validations/views.py'),
      ('tool','','Bash: grep -n "a && b" "$HOME/notes.txt" | head -5 …'),('tool','','mcp__banco__record_command: pytest -q'),('tool','','mcp__banco__browser_open: http://localhost:8000/'),('tool','','Grep: validate_ticket'),
      ('assistant','','Prima parte. Controllo `validations/views.py`.'),
      ('tool','','Bash: git status --short'),
      ('assistant','',f'Fatto in `validations/services.py:5` e in `validations/none.py`, con `pytest`.\n\n```python\n{CODE}\n```'),
      ('system','','Verifica passata.'),
      ('user','','Grazie.'),('tool','','Read: README.md'),('tool','','Glob: *.md'),('assistant','','Prego.')]
    return [{'id':9000+n,'role':role,'author':author,'text':text,'checkpoint':'','created_at':f'2026-12-27T10:{n:02}:00Z'} for n,(role,author,text) in enumerate(rows)]
ALIEN={'id':1,'kind':'page','title':'Di un subagente','text':'','passed':None,'author':'agent','moment':'now','image':True,'created_at':'2026-12-27T10:10:30Z'}
SHOTS=[ALIEN|{'id':2,'title':'Pagina iniziale','created_at':'2026-12-27T10:07:20Z'},ALIEN]
PICTURE=b'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="800"><rect width="1280" height="800" fill="#eef"/><rect width="1280" height="120" fill="#247"/></svg>'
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
    check('a closed line counts what the agent did, by kind', lines[0].strip()=='3 modifiche, 2 comandi, altre 3 operazioni', lines[0])
    check('one operation is written in full', lines[1].strip()=='Comando git status --short', lines[1]); check('without changes and commands it is a plain number', lines[2].strip()=='2 operazioni', lines[2])
    words=lambda s: p.locator(s).first.evaluate('e => [getComputedStyle(e).fontFamily, getComputedStyle(e).fontSize]'); check('it is written like the answers', words('.talk .tools summary')==words('.talk .assistant .rich p'), (words('.talk .tools summary'),words('.talk .assistant .rich p')))
    groups.first.locator('summary').click(); rows=groups.first.locator('li'); check('open, there is one box with every operation', groups.first.locator('.sheet').count()==1 and rows.count()==8 and rows.first.is_visible(), rows.count())
    shell=groups.first.locator('.cmd').first; check('a command is read as in a terminal', shell.locator('i').inner_text()=='$' and shell.inner_text().replace('\n',' ').strip()=='$ grep -n "a && b" "$HOME/notes.txt" | head -5 …', shell.inner_text())
    tone=lambda kind: shell.locator(f'.sh-{kind}').all_inner_texts(); check('its names, texts and variables have a colour', (tone('name'),tone('text'))==(['grep','head'],['"a && b"','"$HOME/notes.txt"']), (tone('name'),tone('text')))
    check('nothing offers to copy a command that may be cut', groups.first.locator('button').count()==0)
    # The picture of the page.
    shot=p.locator('.talk .thumb'); check('the page has its small picture, once', shot.count()==1 and shot.get_attribute('href').endswith('/evidence/2/') and shot.locator('img').get_attribute('alt')=='Pagina iniziale', shot.count()); check('it opens apart', shot.count()==1 and shot.get_attribute('target')=='_blank'); check('a picture nobody here took is not shown', p.locator('.talk img[alt="Di un subagente"]').count()==0)
    for theme in ('dark','light'): p.emulate_media(color_scheme=theme); p.locator('.talk').evaluate('e => { e.parentElement.scrollTop = 0; }'); p.wait_for_timeout(250); p.screenshot(path=OUT/f'talk-top-{theme}.png')
    # Code, files, the answer.
    code=p.locator('.talk .code'); code.locator('button').click(); check('the code of an answer is copied whole', p.evaluate('navigator.clipboard.readText()')==CODE); expect(code.locator('button')).to_have_attribute('aria-label','Copiato')
    links=p.locator('.talk .rich button.file').all_inner_texts(); check('only the files of the project are links', links==['validations/views.py','validations/services.py:5'], links)
    after=p.locator('.talk .after'); check('a turn has its actions once, under its last answer', after.count()==2, after.count()); check('with the time it was written', '27/12/26' in after.first.inner_text(), after.first.inner_text())
    after.first.locator('button').click(); check('the answer is copied as it was written', p.evaluate('navigator.clipboard.readText()')==said[11]['text'])
    if len(links)==2: p.locator('.talk .rich button.file').last.click(); expect(p.locator('.file-tabs')).to_contain_text('services.py'); expect(p.locator('.foot, .status, footer').first).to_contain_text('5:1')
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(250); p.screenshot(path=OUT/f'talk-{theme}.png')
    # At work: the last answer may not be the last.
    state='working'; p.reload(); expect(p.locator('.pulse')).to_contain_text('Al lavoro'); check('while it works the last turn has no actions yet', p.locator('.talk .after').count()==1, p.locator('.talk .after').count())
    grey=lambda s: p.locator(s).evaluate('e => getComputedStyle(e).color'); check('at work is said quietly', grey('.pulse')==p.locator('.talk .tools').first.evaluate('e => getComputedStyle(e).color'), grey('.pulse')); p.emulate_media(reduced_motion='reduce'); check('and stands still for who asked it', p.locator('.pulse *').evaluate_all("l => l.every(e => getComputedStyle(e).animationName === 'none')"))
    # Without a page among the operations the list of the evidence is not read.
    state='idle'; said=[m for m in said if 'browser_open' not in m['text']]; asked.clear(); p.reload(); expect(p.locator('.talk')).to_contain_text('Prego.'); p.wait_for_timeout(600); check('without a page nobody reads the evidence', not asked, len(asked))
    # Served without https the browser gives no clipboard: a button that does nothing is not offered.
    p.add_init_script("Object.defineProperty(navigator, 'clipboard', { value: undefined })"); p.reload(); expect(p.locator('.talk')).to_contain_text('Prego.'); check('without a clipboard nothing offers to copy, and the time stays', p.locator('.talk .copy').count()==0 and p.locator('.talk .after').count()==2, (p.locator('.talk .copy').count(),p.locator('.talk .after').count()))
    check('no error in the page', not broken, broken[:2]); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
