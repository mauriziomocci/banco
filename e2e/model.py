"""The model of a conversation: one button, the list of its connection, the others, another name."""
import os, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''),flush=True)
    if not ok: failed.append(name)
CALL="""async ([path, method, body]) => { const { csrf } = await (await fetch('/api/auth/')).json(); const r = await fetch('/api/' + path, { method, headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: body ? JSON.stringify(body) : undefined }); return r.status === 204 ? null : await r.json(); }"""
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(10000); expect.set_options(timeout=10000)
    call=lambda path, method='GET', body=None: p.evaluate(CALL,[path,method,body])
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra'); p.locator('.welcome button').wait_for()
    one=call('projects/','POST',{'path':SAMPLE})['id']; call(f'projects/{one}/open/','POST')
    script=call('providers/','POST',{'name':'Claude Code locale','kind':'anthropic_compatible','base_url':'http://localhost:1298','model':'qwen3-coder-30b'})['id']; claude=next(x for x in call('providers/') if x['kind']=='subscription')['id']
    task=call('tasks/','POST',{'project':one,'provider':claude,'prompt':''})['id']; many=[f'model-{n:02}' for n in range(40)]; p.route(f'**/api/providers/{script}/models/',lambda r: r.fulfill(json=many))
    p.goto(f'http://localhost:8799/#task-{task}'); p.reload(); p.locator('#message').wait_for(); button=p.locator('#task-model'); check('one button says the model', button.count()==1 and button.evaluate("e => e.tagName")=='BUTTON' and p.locator('#task-provider').count()==0)
    if failed: print('failed:',failed); sys.exit(1)
    entry=lambda text: p.locator('.menu [role=menuitem]',has_text=text); saved=lambda: (lambda t: (t['provider'],t['model']))(call(f'tasks/{task}/'))
    box=lambda e: e.bounding_box(); check('the choices are on one row', abs(box(p.locator('#task-mode'))['y']-box(button)['y'])<6)
    check('it starts from the default', button.inner_text().strip()=='Modello predefinito', button.inner_text()); button.click(); entry('sonnet').wait_for(); check('the menu has its models and the other connection', entry('sonnet').count()==1 and entry('Claude Code locale').count()==1, p.locator('.menu[role=menu]').inner_text().replace('\n',' | '))
    check('it says what a change loses', 'non ricorda' in p.locator('.menu[role=menu]').inner_text())
    cut=p.locator('.menu[role=menu] button').evaluate_all('all => all.filter(e => e.scrollWidth > e.clientWidth).map(e => e.innerText)'); check('every line of the menu is read whole', not cut, cut)
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'model-{theme}.png')
    entry('sonnet').click(); expect(button).to_have_text('sonnet'); check('a model in one click', saved()==(claude,'sonnet'), saved()); button.click(); check('the chosen one has a tick', '✓' in entry('sonnet').inner_text()); p.keyboard.press('Escape'); check('Esc goes back to the button', p.evaluate("document.activeElement.id")=='task-model')
    button.click(); entry('Claude Code locale').click(); expect(button).to_have_text('qwen3-coder-30b'); check('another connection starts from its own model', saved()==(script,''), saved())
    button.click(); entry('model-39').wait_for(); menu=p.locator('.menu[role=menu]'); m=box(menu); check('forty models stay inside the window', m['y']>=0 and m['y']+m['height']<=900, m); entry('Altro modello').click(); p.fill('#other-model','mio-modello:latest'); p.keyboard.press('Enter'); expect(button).to_have_text('mio-modello:latest'); check('a name of one\'s own', saved()==(script,'mio-modello:latest'), saved())
    p.unroute(f'**/api/providers/{script}/models/'); p.route(f'**/api/providers/{script}/models/',lambda r: r.fulfill(status=409,json={'detail':'Il server non risponde.'})); p.reload(); button.wait_for(); check('no complaint until one asks', p.get_by_text('Il server non risponde.').count()==0); button.click(); entry('Il server non risponde.').wait_for(); check('then it says why the list is empty', True); p.keyboard.press('Escape')
    p.fill('#message','Deploy di prova'); p.click('.composer .primary'); expect(p.locator('.request').first).to_be_visible(); button.click(); check('at work the model does not change, and it says so', entry('Claude').first.is_disabled() and 'lavor' in menu.inner_text(), menu.inner_text().replace('\n',' | ')); p.keyboard.press('Escape'); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
