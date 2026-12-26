"""The conversation: who reads is left where they are, and the edges move with the mouse and with the keys."""
import os, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''),flush=True)
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(15000); expect.set_options(timeout=15000)
    width=lambda s: p.locator(s).last.bounding_box()['width']
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',SAMPLE); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi')
    p.click('.gear summary'); p.click('.gear >> text=Modelli'); p.click('text=Aggiungi modello'); p.fill('#provider-name','Claude Code locale'); p.select_option('#provider-kind','anthropic_compatible'); p.fill('#provider-url','http://localhost:1298'); p.fill('#provider-model','qwen3-coder-30b'); p.locator('form .primary').click(); p.locator('dialog header button').click()
    p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); p.locator('.cm-content').first.wait_for()
    # The edges.
    for name, target, key, back in (('Larghezza di Agente','.side','ArrowLeft','ArrowRight'),('Larghezza di ticketing-api','.side >> nth=0','ArrowRight','ArrowLeft')):
        edge=p.get_by_role('separator',name=name); found=edge.count()==1; check(f'{name}: the edge has a name', found)
        if not found: continue
        size=lambda: round(p.locator(target).last.bounding_box()['width']); first=size(); edge.focus(); p.keyboard.press(key); p.keyboard.press(key); wider=size(); check(f'{name}: the arrows move it', wider==first+48, (first,wider)); check(f'{name}: it says its size', edge.get_attribute('aria-valuenow')==str(wider), edge.get_attribute('aria-valuenow'))
        p.keyboard.press(back); check(f'{name}: and back', size()==first+24, size()); at=edge.bounding_box(); p.mouse.move(at['x']+at['width']/2,400); p.mouse.down(); p.mouse.move(at['x']+at['width']/2+(-60 if key=='ArrowLeft' else 60),400,steps=4); p.mouse.up(); check(f'{name}: the mouse drags it', size()==first+84, size())
        edge.dblclick(); check(f'{name}: a double click brings back the first size', size()==first, size())
    # Who reads is not moved.
    p.click('[aria-label="Nuovo task"]'); p.fill('#prompt','Impedisci la doppia validazione di un biglietto\n'+'\n'.join(f'Punto {n}: rispondi 409.' for n in range(30))); p.select_option('#provider',label='Claude Code locale'); p.click("text=Avvia l'agente"); expect(p.locator('.request')).to_contain_text('make deploy-staging')
    p.set_viewport_size({'width':1440,'height':520}); body=p.locator('.right .window-body'); place=lambda: body.evaluate('e => [Math.round(e.scrollTop), Math.round(e.scrollHeight - e.scrollTop - e.clientHeight)]')
    body.evaluate('e => { e.scrollTop = 0; }'); p.wait_for_timeout(200); p.locator('.request button',has_text='Nega').evaluate('e => e.click()'); expect(p.locator('.talk')).to_contain_text('TicketAlreadyValidated',timeout=60000); p.wait_for_timeout(300)
    check('who reads above stays there', place()[0]==0, place()); fresh=p.locator('.talk button',has_text='Nuovi messaggi'); there=fresh.count()==1 and fresh.is_visible(); check('and sees that something came', there)
    if there: p.screenshot(path=OUT/'chat-fresh.png'); fresh.click(); p.wait_for_timeout(500); check('one click goes down', place()[1]<4, place()); check('and the button goes away', fresh.count()==0)
    body.evaluate('e => { e.scrollTop = 0; }'); p.wait_for_timeout(200); p.fill('#message','Grazie.'); p.click('.composer .primary'); expect(p.locator('.talk')).to_contain_text('Grazie.'); p.wait_for_timeout(1500); check('who sends goes down', place()[1]<4, place()); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
