"""What the walkthroughs of the board share: a project with two epics, the calls, and the measures of a page."""
import json, os, subprocess, sys
from pathlib import Path
URL=os.environ.get('E2E_URL','http://localhost:8799/'); SAMPLE=Path(os.environ.get('E2E_SAMPLE','/tmp/banco-e2e/ticketing-api')); OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); AXE=os.environ.get('AXE',''); failed=[]; EPIC='specs/001-refunds'
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''),flush=True)
    if not ok: failed.append(name)
def done():
    if not AXE: print('axe was not run: set AXE to axe.min.js')
    print('failed:',failed); sys.exit(bool(failed))
def git(*args, where=SAMPLE): subprocess.run(['git',*args],cwd=where,check=True,capture_output=True)
def epic(name, title, text):
    folder=SAMPLE/'specs'/name; folder.mkdir(parents=True); (folder/'spec.md').write_text(f'# Feature Specification: {title}\n'); (folder/'tasks.md').write_text(text)
TASKS="""# Tasks

## Phase 1: Setup

- [x] T001 Write the migration of the refunds
- [ ] T002 Refuse the refund of a used ticket in validations/services.py
- [ ] T003 Add POST /refunds/ in validations/views.py, after T002
- [ ] T004 Remove the old module
- [ ] T005 Warn when a refund is paid
"""
def epics():
    epic('001-refunds','Rimborsi dei biglietti',TASKS); epic('002-offline','Validare un biglietto senza rete','# Tasks\n\n## Phase 1: Setup\n\n- [ ] T001 Keep the tickets\n- [ ] T002 Send them later\n'); git('add','-A'); git('commit','-qm','docs: the epics')
CALL="""async ([path, method, body]) => { const { csrf } = await (await fetch('/api/auth/')).json(); const r = await fetch('/api/' + path, { method, headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: body ? JSON.stringify(body) : undefined }); const text = await r.text(); if (!r.ok) throw new Error(path + ' ' + r.status + ' ' + text); return text ? JSON.parse(text) : null }"""
# Texts out of their box, targets too small (the target of a box to tick is its label), and a page that moves sideways. The words for a screen reader are out of sight on purpose.
MEASURE="""(at) => { const bad = [], root = document.querySelector(at);
  if (document.documentElement.scrollWidth > innerWidth) bad.push('the page scrolls sideways');
  for (const e of root.querySelectorAll('h2, h3, .card-text, .label span, .foot span, button, select, dd, p')) if (e.checkVisibility() && e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).textOverflow !== 'ellipsis' && getComputedStyle(e).display !== 'inline') bad.push('cut: ' + e.textContent.slice(0, 40));
  for (const e of root.querySelectorAll('button, input, select')) { const { width, height } = (e.type === 'checkbox' && e.closest('label') || e).getBoundingClientRect(); if (e.checkVisibility() && Math.min(width, height) < (matchMedia('(pointer: coarse)').matches ? 44 : 24)) bad.push('small: ' + (e.textContent || e.placeholder)); }
  return bad; }"""
def sound(page, name, root='.backlog'):
    """Nothing cut, small or sideways, and nothing that axe finds, as the page is now."""
    bad=page.evaluate(MEASURE,root); check(f'{name}: nothing cut, small or sideways', not bad, bad or '')
    if AXE:
        page.evaluate(Path(AXE).read_text()); found=page.evaluate("async (at) => (await axe.run(at, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa', 'best-practice'] })).violations.map((v) => v.id + ': ' + v.nodes[0].html.slice(0, 160))",root); check(f'{name}: axe', not found, found or '')
def start(pw):
    """A page signed in, in Italian, on the project; what goes wrong in its console; its calls; the key of the project."""
    page=pw.chromium.launch().new_page(viewport={'width':1440,'height':900}); page.context.add_cookies([{'name':'banco_language','value':'it','url':URL}]); page.set_default_timeout(10000)
    noise=[]; page.on('console',lambda m: m.type=='error' and noise.append(f"{m.text} {m.location.get('url','')}")); page.on('pageerror',lambda e: noise.append(str(e)))
    call=lambda path, method='GET', body=None: page.evaluate(CALL,[path,method,body])
    page.goto(URL); page.fill('#username','dev'); page.fill('#password','correct-horse-9'); page.click('text=Entra'); page.locator('.welcome button').first.wait_for(); noise.clear()
    pk=call('projects/','POST',{'path':str(SAMPLE)})['id']; page.reload(); return page, noise, call, pk
