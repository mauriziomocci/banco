"""What has to be seen: the button that deletes, the ring of the keyboard, the room to write. Both themes."""
import os
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; OUT=os.environ.get('E2E_OUT','/tmp')
failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
# The contrast of two colours of an element, the second one looked for behind it.
CONTRAST="""([selector, property]) => {
  const e = document.querySelector(selector), context = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const rgb = (c) => { context.clearRect(0, 0, 1, 1); context.fillStyle = c; context.fillRect(0, 0, 1, 1); return [...context.getImageData(0, 0, 1, 1).data]; };
  let under = property === 'color' ? e : e.parentElement; while (under.parentElement && !rgb(getComputedStyle(under).backgroundColor)[3]) under = under.parentElement;
  const light = (c) => rgb(c).slice(0, 3).map((v) => v / 255).map((v) => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4).reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
  const [a, b] = [light(getComputedStyle(e)[property]), light(getComputedStyle(under).backgroundColor)].sort((x, y) => y - x);
  return Math.round((a + .05) / (b + .05) * 100) / 100;
}"""
# "You are here" is a line of the accent over the ground of the element, wherever it is.
HERE="""(selector) => {
  const e = document.querySelector(selector), context = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
  const light = (c) => { context.fillStyle = c; context.fillRect(0, 0, 1, 1); return [...context.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => v / 255).map((v) => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4).reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0); };
  const { boxShadow, backgroundColor } = getComputedStyle(e), line = boxShadow.match(/^(rgba?\\([^)]*\\)).*inset$/);
  if (!line) return 0;
  const [a, b] = [light(line[1]), light(backgroundColor)].sort((x, y) => y - x);
  return Math.round((a + .05) / (b + .05) * 100) / 100;
}"""
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(15000)
    contrast=lambda selector, what: p.evaluate(CONTRAST,[selector,what])
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','looks'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',SAMPLE); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); p.locator('.cm-content').wait_for()
    CODE="() => [...document.querySelectorAll('.cm-content .cm-line span')].map((e) => [e.textContent, getComputedStyle(e).color]).filter(([text]) => text.trim())"
    message=p.locator('#message'); grow=p.locator('[aria-label="Allarga la conversazione"]'); editors=p.locator('.editors')
    for theme in ['light','dark']:
        p.evaluate("(t) => localStorage.setItem('banco-theme', t)",theme); p.reload(); message.wait_for(); p.locator('.cm-content .cm-line span').first.wait_for(state='attached')  # The colours come after the text.
        kinds={colour for _,colour in p.evaluate(CODE)}; check(f'{theme}: the code has its colours', len(kinds)>=4, len(kinds)); check(f'{theme}: a word of the code is read', contrast('.cm-line:not(.cm-activeLine) span','color')>=4.5)
        p.locator('.tree [role=treeitem]',has_text='manage.py').first.click()
        for name,where in {'row of the tree':'.tree [aria-selected="true"]','tab':'.half.focused .file-tabs .on','window':'.stripe [aria-pressed="true"]'}.items():
            line=p.evaluate(HERE,where); check(f'{theme}: the line of the {name} in use is seen', line>=3, line)
        read=contrast('.tree [aria-selected="true"]','color'); check(f'{theme}: the row in use is read', read>=4.5, read)
        edge=contrast('.composer .box','borderTopColor'); check(f'{theme}: a field has an edge that is seen', edge>=3, edge)
        # The keyboard shows where it is, on the page and on a button of its own colour.
        p.keyboard.press('Shift'); p.locator('.right .icon[title="Nascondi"]').focus(); ring=contrast('.right .icon[title="Nascondi"]:focus-visible','outlineColor'); check(f'{theme}: the ring of the keyboard is seen', ring>=3, ring)
        p.click('.menubar >> text=File'); p.locator('.menubar .menu button',has_text='Elimina la conversazione').click(); red=p.locator('dialog .danger'); still=contrast('dialog .danger','color'); red.hover(); p.wait_for_timeout(200); over=contrast('dialog .danger','color')
        check(f'{theme}: the button that deletes is read', min(still,over)>=4.5, f'{still}, {over} under the mouse'); p.locator('dialog header button').click()
        # The choices of a turn come after its text, and leave the room to the conversation.
        field=message.bounding_box(); choices=p.locator('#task-mode').bounding_box(); check(f'{theme}: the choices are under the text', choices['y']>=field['y']+field['height']); room=p.locator('.composer .box').bounding_box()['height']; check(f'{theme}: the box to write in is roomy', room>=130, round(room))
        cut=[i for i in ['task-mode'] if p.evaluate("""(id) => { const e = document.getElementById(id), c = document.createElement('canvas').getContext('2d'); c.font = getComputedStyle(e).font; return c.measureText(e.selectedOptions[0].text).width > e.clientWidth - 24; }""",i)]; check(f'{theme}: the choices are read whole', not cut, cut)
        p.screenshot(path=f'{OUT}/looks-side-{theme}.png')
        message.fill('\n'.join(f'Riga {n} di una richiesta lunga' for n in range(18))); check(f'{theme}: the field grows with the text', message.bounding_box()['height']>field['height'])
        grow.click(); expect(editors).to_be_hidden(); p.wait_for_timeout(300); check(f'{theme}: a wide conversation has a readable column', 560<=message.bounding_box()['width']<=640, round(message.bounding_box()['width'])); p.screenshot(path=f'{OUT}/looks-wide-{theme}.png')
        p.reload(); message.wait_for(); expect(editors).to_be_hidden(); check(f'{theme}: the room chosen is kept, and the text too', 'Riga 17' in message.input_value())
        p.locator('.tree [role=treeitem]',has_text='Dockerfile').first.dblclick(); expect(editors).to_be_visible(); check(f'{theme}: a file takes its place back', 'Riga 17' in message.input_value()); message.fill('')
    p.click('.menubar >> text=Aiuto'); p.locator('.menubar .menu button',has_text='Scorciatoie').click(); check('how to leave the editor with the keyboard is written', 'Esc, poi Tab' in p.locator('dialog').inner_text()); p.locator('dialog header button').click()
    # What works on a file waits until the file is seen, and the file is still there afterwards.
    def off(menu, item):
        p.click(f'.menubar >> text={menu}'); found=p.locator('.menubar .menu button',has_text=item).first.is_disabled(); p.keyboard.press('Escape'); return found
    commands=[('Modifica','Trova e sostituisci'),('File','Chiudi la scheda'),('Git','Annulla le modifiche del file')]
    p.locator('.file-tabs .tab > .name',has_text='manage.py').click(); p.locator('.cm-content:visible').click(); p.keyboard.press('ControlOrMeta+End'); p.keyboard.type('# changed'); p.wait_for_timeout(2500); tabs=p.locator('.file-tabs .tab').count()
    for _ in range(20):  # The change reaches the menu when git has read the folder.
        if not off(*commands[-1]): break
        p.wait_for_timeout(500)
    seen=[off(*command) for command in commands]; grow.click(); expect(editors).to_be_hidden(); hidden=[off(*command) for command in commands]; p.keyboard.press('ControlOrMeta+w'); p.wait_for_timeout(300)
    check('what works on a file waits until it is seen', not any(seen) and all(hidden), f'{seen}, {hidden}'); check('the file is still open', p.locator('.file-tabs .tab').count()==tabs, tabs)
    # The debugger stops on a line: the editor comes back to show it.
    p.keyboard.press('Shift'); p.keyboard.press('Shift'); p.fill('#quick','validations/services'); p.keyboard.press('Enter'); expect(editors).to_be_visible(); line=p.locator('.cm-line:visible',has_text='ticket.validations.append'); expect(line).to_be_visible(); box=line.bounding_box(); points=p.locator('.points:visible').bounding_box(); p.mouse.click(points['x']+6,box['y']+8); expect(p.locator('.points:visible .dot:visible')).to_have_count(1)
    p.select_option('#run-config','Test'); grow.click(); expect(editors).to_be_hidden(); p.keyboard.press('Shift+F9'); stopped=p.locator('.cm-line.stopped').first; stopped.wait_for(state='attached',timeout=60000); p.wait_for_timeout(500)
    check('the line where the debugger stops is seen', stopped.is_visible()); p.click('.debug [aria-label^=Ferma]')
    # A field keeps the name written next to it.
    p.click('.gear summary'); p.click('.gear >> text=Modelli'); p.locator('dialog li',has_text='LM Studio').get_by_role('button',name='Modifica').click(); check('the default model has its own name', p.get_by_role('combobox',name='Modello predefinito').count()==1); p.locator('dialog header button').click()
    # Hidden, the conversation comes back on the side: an approval must not cover the file being written.
    grow.click(); p.locator('[aria-label="Nascondi Conversazione"]').click(); expect(editors).to_be_visible(); p.keyboard.press('ControlOrMeta+3'); message.wait_for(); check('it comes back on the side', editors.is_visible())
    p.keyboard.press('Alt+F12'); p.locator('.shell-tabs .tab').wait_for(); inside=p.evaluate("[...document.querySelectorAll('[role=tablist] > :not([role=tab]), [role=tab] button')].length"); check('no tab holds another control', inside==0, inside)
    p.set_viewport_size({'width':375,'height':800}); p.wait_for_timeout(400); check('on a phone there is nothing to widen', not grow.is_visible())
    # A new task starts wide, and the room of the phone is one window at a time.
    p.set_viewport_size({'width':1440,'height':900}); p.keyboard.press('Escape'); p.click('#new-task');
    p.click('dialog >> text=Apri senza agente'); p.locator('dialog').wait_for(state='detached',timeout=30000); message.wait_for(); p.wait_for_timeout(500); check('a new task starts from the conversation', not editors.is_visible())
    p.click('.menubar >> text=Vista'); check('without files there is nothing to widen', p.locator('.menubar .menu button',has_text='Allarga').is_disabled()); p.keyboard.press('Escape')
    p.set_viewport_size({'width':375,'height':800}); p.wait_for_timeout(400); check('on a phone the work is still there', message.is_visible(), 'the field' if message.is_visible() else 'nothing'); p.screenshot(path=f'{OUT}/looks-phone.png')
    # With the colours of the system, what is chosen and where the keyboard is must still be told apart.
    p.set_viewport_size({'width':1440,'height':900}); p.reload(); message.wait_for(); p.keyboard.press('Escape'); p.keyboard.press('ControlOrMeta+1'); row=p.locator('.tree [role=treeitem]',has_text='manage.py').first; row.dblclick(); p.locator('.tree [role=treeitem]',has_text='Dockerfile').first.dblclick(); p.locator('.file-tabs > .on',has_text='Dockerfile').wait_for(); p.mouse.move(700,500)
    look=lambda found: found.evaluate("e => { let under = e; while (under.parentElement && /, 0\\)$|transparent/.test(getComputedStyle(under).backgroundColor)) under = under.parentElement; return getComputedStyle(under).backgroundColor + ' ' + getComputedStyle(e).color; }")
    pairs={'window':('.stripe .icon[aria-pressed="true"]','.stripe .icon:not([aria-pressed="true"])'),'tab':('.file-tabs > .on','.file-tabs > .tab:not(.on)'),'row':('.tree [aria-selected="true"]','.tree [aria-selected="false"]')}
    for theme in ('light','dark'):
        p.evaluate("(t) => document.documentElement.dataset.theme = t",theme); p.emulate_media(forced_colors='active',color_scheme=theme); p.wait_for_timeout(300)
        files=p.locator('.stripe [aria-label^="Progetto"]').first
        if files.get_attribute('aria-pressed')!='true': files.click(); p.mouse.move(700,500)
        for name,(on,off) in pairs.items():
            seen=(look(p.locator(on).first),look(p.locator(off).first)); check(f'{theme}: with forced colours the chosen {name} is told apart', seen[0]!=seen[1], seen)
        p.keyboard.press('Shift'); edge=p.locator('.splitter.x').first; edge.focus(); ring=edge.evaluate("e => getComputedStyle(e).outlineStyle"); check(f'{theme}: with forced colours the focus on an edge is seen', ring!='none', ring)
        p.screenshot(path=f'{OUT}/looks-forced-{theme}.png'); p.set_viewport_size({'width':375,'height':800}); p.wait_for_timeout(300); p.screenshot(path=f'{OUT}/looks-forced-375-{theme}.png'); p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(300)
    p.emulate_media(forced_colors='none')
    # A finger needs room.
    SMALL="""() => [...document.querySelectorAll(':is(.bar, .menubar, .stripe, .file-tabs, .window, .crumbs, .status) :is(button, summary, select, input:not([type=checkbox]))')]
      .filter((e) => e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })).map((e) => [e, e.getBoundingClientRect()]).filter(([, r]) => r.width < 43.5 || r.height < 43.5)
      .map(([e, r]) => (e.getAttribute('aria-label') || e.title || e.textContent || e.id).trim().slice(0, 24) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height))"""
    WIDE="() => [document.documentElement, ...document.querySelectorAll('.bar, .stripe')].filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.className + ' ' + e.scrollWidth + '>' + e.clientWidth)"
    hand=b.new_context(viewport={'width':375,'height':800},has_touch=True,is_mobile=True,storage_state=p.context.storage_state()); t=hand.new_page(); t.set_default_timeout(15000); t.goto('http://localhost:8799/'); t.locator(':is(#message, .cm-content):visible').first.wait_for()
    for width in (375,320):
        t.set_viewport_size({'width':width,'height':800}); t.wait_for_timeout(400)
        for window in ('Progetto','Commit','Task','Conversazione'):
            found=t.locator(f':is(.stripe, .bar) [aria-label^="{window}"]').first
            if found.get_attribute('aria-pressed')!='true': found.click()
            t.wait_for_timeout(500); small=t.evaluate(SMALL); wide=t.evaluate(WIDE); check(f'{width}, {window}: every command has room for a finger', not small, small[:6]); check(f'{width}, {window}: nothing scrolls sideways', not wide, wide)
            for theme in ('light','dark'):
                t.evaluate("(x) => document.documentElement.dataset.theme = x",theme); t.screenshot(path=f'{OUT}/looks-touch-{width}-{window}-{theme}.png')
        t.locator('.stripe [aria-label^="Progetto"]').first.click(); t.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); t.locator('.cm-content:visible').first.wait_for()
        if t.locator('.stripe [aria-label^="Progetto"]').first.get_attribute('aria-pressed')=='true': t.locator('.stripe [aria-label^="Progetto"]').first.click()
        t.wait_for_timeout(400); small=t.evaluate(SMALL); wide=t.evaluate(WIDE); check(f'{width}, file: tabs have room for a finger', not small, small[:6]); check(f'{width}, file: nothing scrolls sideways', not wide, wide); t.screenshot(path=f'{OUT}/looks-touch-{width}-file.png')
    # A dialog too, and what goes wrong inside it is said in front of it, not behind.
    t.set_viewport_size({'width':375,'height':800}); t.click('.gear summary'); t.click('.gear >> text=Modelli'); t.locator('dialog li',has_text='LM Studio').get_by_role('button',name='Modifica').click(); t.wait_for_timeout(300)
    small=t.evaluate(SMALL.replace(':is(.bar, .menubar, .stripe, .file-tabs, .window, .crumbs, .status)','dialog')); check('375, dialog: every command has room for a finger', not small, small[:6]); t.screenshot(path=f'{OUT}/looks-touch-375-dialog.png')
    t.route('**/api/providers/**',lambda route: route.fulfill(status=409,json={'detail':'Il server non risponde.'}) if route.request.method!='GET' else route.continue_()); t.locator('dialog form .primary').click(); said=t.locator('.notice.bad'); said.wait_for()
    gaps=said.evaluate("(e) => { const s = getComputedStyle(e); return [parseFloat(s.paddingLeft), parseFloat(s.columnGap)]; }"); check('the distances of a notice are on the scale of 4 pixels', not any(x%4 for x in gaps), gaps)
    for theme in ('light','dark'):
        t.evaluate("(x) => document.documentElement.dataset.theme = x",theme); t.wait_for_timeout(150); front=said.evaluate("(e) => { const r = e.getBoundingClientRect(); return e.contains(document.elementFromPoint(r.x + 20, r.y + r.height / 2)); }"); check(f'{theme}: an error of a dialog is in front of it', front); t.screenshot(path=f'{OUT}/looks-touch-375-dialog-error-{theme}.png')
    t.keyboard.press('Escape'); expect(t.locator('dialog[open]')).to_have_count(0); t.click('.gear summary'); t.click('.gear >> text=Modelli'); expect(t.locator('dialog[open]')).to_have_count(1); t.wait_for_timeout(300); check('a closed dialog takes its error along', said.count()==0, said.count())
    # A refusal keeps its question open: closed, the reason would go with it.
    t.locator('dialog li',has_text='LM Studio').get_by_role('button',name='Modifica').click(); t.locator('dialog form').get_by_role('button',name='Elimina').click(); t.locator('dialog[open]').last.get_by_role('button',name='Elimina').click(); t.wait_for_timeout(600); check('a deletion that is refused says why', said.count()==1 and 'non risponde' in said.inner_text(), said.count())
    for _ in range(3): t.keyboard.press('Escape')
    t.route('**/api/projects/**',lambda route: route.fulfill(status=409,json={'detail':'Prima elimina i task.'}) if route.request.method=='DELETE' else route.continue_()); t.click('.gear summary'); t.click('text=Impostazioni del progetto'); t.get_by_role('button',name='Togli da Banco').click(); t.locator('dialog[open]').last.get_by_role('button',name='Togli',exact=True).click(); t.wait_for_timeout(600); check('a project that is not removed says why', said.count()==1 and 'elimina i task' in said.inner_text(), said.count())
    hand.close()
    def two(route): real=route.fetch(); route.fulfill(response=real,json={**real.json(),'features':['specs/001-a','specs/002-b'],'feature':''})
    p.route('**/api/tasks/*/spec/',two); p.reload(); p.locator('.menubar').wait_for(); p.click('.menubar >> text=Vista'); p.click('.menubar .menu >> text=Spec Kit'); p.locator('#spec-feature').wait_for(); marked=p.locator('.step .next').count(); check('with a specification to choose no step is the next one', marked==0, marked)
    b.close()
print('failed:', failed); raise SystemExit(bool(failed))
