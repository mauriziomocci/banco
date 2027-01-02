"""Every window and the most used dialogs at every width, and at 200%: no text cut in the middle, no command out of the screen, and what is chosen stands out."""
import os, pathlib, re, shutil, sqlite3, subprocess, sys
from playwright.sync_api import sync_playwright, expect
from measure import CUT, FAINT, TIGHT, UNDO
SAMPLE=pathlib.Path('/tmp/banco-e2e/ticketing-api-with-a-long-name'); shutil.copytree('/tmp/banco-e2e/ticketing-api',SAMPLE,symlinks=True); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); failed=[]
SIZES=((1440,900),(1280,800),(1024,768),(901,768),(768,1024),(720,450),(375,800),(320,800))
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
subprocess.run(['git','switch','-qc','feature/a-branch-with-quite-a-long-name-to-read'],cwd=SAMPLE,check=True); (SAMPLE/'manage.py').write_text((SAMPLE/'manage.py').read_text()+'# changed\n')
deep='validations/a_module_with_quite_a_long_name_that_somebody_chose_for_good_reasons.py'; long='reject_a_ticket_that_somebody_has_already_validated_somewhere_else'; (SAMPLE/deep).write_text(f'def {long}():\n    return {long}\n')
# A list with something in it: an empty one hides what the narrow sizes cut.
with sqlite3.connect(SAMPLE/'db.sqlite3') as tables: [tables.execute(f'create table ticketing_{name} (id integer primary key, a_column_with_quite_a_long_name text)') for name in ('customer','device','journey','order','order_line','payment','product','refund','stop','ticket','validation','vendor')]
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.on('pageerror',lambda e: check('no error in the page',False,str(e))); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=12000)
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','widths'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(SAMPLE)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    def menu(title, item): p.locator('.menubar [data-menu]',has_text=title).first.click(); p.locator('.menubar .menu button').filter(has=p.locator(f'text="{item}"')).first.click()
    def measure(name, sizes=SIZES):
        cut,faint={},{}
        for width,height in sizes:
            p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(120)
            if found:=p.evaluate(CUT): cut[f'{width}x{height}']=found[:6]
            if width<1024: p.screenshot(path=OUT/f'widths-{name}-{width}.png'.replace(' ','-'))
            if width in (1440,375) and (weak:=p.evaluate(FAINT)): faint[width]=weak[:6]
        p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(120)
        check(f'{name}: nothing is cut', not cut, cut or ''); check(f'{name}: what is chosen stands out', not faint, faint or '')
    # Below 900 pixels one window at a time is open: each measure starts with all of them closed.
    def show(name): p.keyboard.press('ControlOrMeta+Shift+F12'); p.wait_for_timeout(150); menu('Vista',name); p.wait_for_timeout(500)
    measure('conversation'); show('Progetto'); p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); p.locator('.cm-content').wait_for(); measure('project')
    p.keyboard.press('ControlOrMeta+Shift+F12'); p.locator('.crumbs >> text=Autori').click(); p.locator('.crumbs >> text=Differenze').click(); p.wait_for_timeout(300); measure('editor')
    for width in (320,375):
        p.set_viewport_size({'width':width,'height':800}); p.wait_for_timeout(300); undo=p.evaluate(UNDO); check(f'{width}: the undo of a change is read, and hides no code', undo==[], undo); p.screenshot(path=OUT/f'widths-undo-{width}.png')
    p.set_viewport_size({'width':1440,'height':900})
    p.click('.stripe [aria-label^=Cerca]'); p.fill('#search','import'); p.press('#search','Enter'); p.locator('.hits .kind').first.wait_for()
    marks=p.evaluate("[...document.querySelectorAll('.hits .kind')].map((e) => { const r = document.createRange(); r.selectNodeContents(e); return r.getClientRects().length; })"); check('search: the mark of a file stays on one line', marks and max(marks)==1, marks); p.screenshot(path=OUT/'widths-search.png'); p.click('.stripe [aria-label^=Cerca]')
    for name in ('Commit','Task','Endpoint','Conversazione','Terminale','Git','Debug','Verifiche','Prove','Database','Docker','Kubernetes'):
        show(name)
        if name=='Database': expect(p.locator('.db-table')).to_have_count(12)
        if name=='Git': p.locator('.log-rows [data-row]').first.click(); p.locator('.log-detail h3').wait_for()
        if name=='Kubernetes': p.select_option('#k8s-context','prod-eks'); p.locator('.rows .of-row').first.wait_for()
        measure(name)
        if name=='Kubernetes': sides=p.locator('.rows .link').evaluate_all('all => all.map(e => getComputedStyle(e).textAlign)'); check('a name on two lines starts on the left', sides and set(sides)=={'left'}, sides)
        if name=='Database' and p.locator('.sql').count(): tall=p.locator('.sql').bounding_box()['height']; check('the query leaves room to the results', tall<=110, tall)
        if name=='Database':
            for width,height in ((720,450),(844,390),(320,800)):
                p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(200); listed=p.locator('.db-tables').bounding_box()['height']; check(f'{width}x{height}: the tables can be read', listed>=96, listed); shown=p.locator('.db-table > .link').first.evaluate('e => getComputedStyle(e).opacity'); check(f'{width}x{height}: what opens a table is there without a mouse over it', shown=='1', shown)
            p.set_viewport_size({'width':1440,'height':900})
        if name=='Database':  # who zooms in while a form is open keeps the form, whatever else is open
            menu('Vista','Conversazione'); p.click('[aria-label="Aggiungi connessione"]'); p.fill('#db-name','Prova'); p.set_viewport_size({'width':720,'height':450}); p.wait_for_timeout(300)
            kept=p.locator('#db-name').input_value() if p.locator('#db-name').count() else None; check('a form survives a narrower page', kept=='Prova', kept); p.keyboard.press('Escape'); p.set_viewport_size({'width':1440,'height':900})
        if name=='Debug': p.set_viewport_size({'width':320,'height':800}); p.wait_for_timeout(200); box=p.locator('.debug .window-tools .muted').bounding_box(); check('320: the command of the debugger ends inside', box['x']+box['width']<=320, box); p.set_viewport_size({'width':1440,'height':900})
    p.keyboard.press('ControlOrMeta+Shift+F12')
    for title,item in (('Naviga','Vai al file…'),('Git','Branch…'),('Esegui','Modifica configurazioni…'),('Aiuto','Scorciatoie da tastiera'),('File','Aggiungi progetto…'),('File','Nuovo task…'),('File','Impostazioni del progetto…')):
        menu(title,item); p.locator('dialog').wait_for(); p.wait_for_timeout(400)
        if item=='Vai al file…': p.fill('#quick','man'); p.wait_for_timeout(200)
        if item=='Aggiungi progetto…': p.click('dialog summary'); field,add=(p.locator(x).bounding_box() for x in ('#path','dialog form button')); check('the button is next to its field', add['x']>field['x']+field['width'] and abs(add['y']-field['y'])<4, (field,add))
        if item.startswith('Impost'): check('the dialog has the name of its command', p.locator('dialog h2').inner_text().startswith('Impostazioni di '), p.locator('dialog h2').inner_text())
        tight=p.evaluate(TIGHT); check(f'{item}: the parts are apart', not tight, tight or '')
        measure(item.rstrip('…')); p.keyboard.press('Escape'); expect(p.locator('dialog')).to_have_count(0)
    # The occurrences of a long name, in a file with a long path.
    p.keyboard.press('ControlOrMeta+Shift+N'); p.fill('#quick','a_module_with'); p.locator('dialog button',has_text='a_module_with').first.wait_for(); p.press('#quick','Enter'); p.locator('.cm-line:visible',has_text=long).first.click(position={'x':120,'y':8}); menu('Refactor','Rinomina…'); p.fill('#refactor-name','refuse'); p.locator('.refactor .primary').click(); p.locator('.refactor .hits label').first.wait_for(); measure('rename'); p.keyboard.press('Escape'); expect(p.locator('dialog')).to_have_count(0)
    # Where the bar of the menus has no room, one button opens the same menus.
    every=p.locator('.menubar > div > [data-menu]').all_inner_texts(); bar=p.locator('.menubar')
    for width,height in ((720,450),(375,800),(320,800)):
        p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(150); one=bar.get_by_role('button',name='Menu',exact=True)
        rows,state=p.evaluate("[document.querySelector('.top').getBoundingClientRect().height, document.querySelectorAll('.status button')[1].getBoundingClientRect().right]"); check(f'{width}: what is above the code takes two rows at most, and the state of the checks is read', rows<=90 and state<=width, (rows,state)); p.screenshot(path=OUT/f'widths-top-{width}.png')
        if width>700: check(f'{width}: the menus are there', bar.locator('[data-menu="0"]').first.is_visible()); continue
        check(f'{width}: the menus have a button', one.is_visible())
        if not one.is_visible(): continue
        one.click(); entries=bar.get_by_role('menuitem'); check(f'{width}: the same menus', entries.all_inner_texts()==every, entries.all_inner_texts()); entries.filter(has_text='Aiuto').click(); keys=bar.get_by_role('menuitem',name='Scorciatoie da tastiera'); check(f'{width}: with what is inside', keys.is_visible()); p.screenshot(path=OUT/f'widths-menu-{width}.png')
        bar.get_by_role('menuitem').first.click(); check(f'{width}: and one goes back', entries.all_inner_texts()==every); p.keyboard.press('Escape'); check(f'{width}: Esc goes back to the button', entries.count()==0 and one.evaluate('e => e === document.activeElement'))
        p.keyboard.press('ArrowDown'); p.keyboard.press('ArrowDown'); p.keyboard.press('Enter'); check(f'{width}: from the keyboard', entries.first.inner_text()=='‹ Modifica', entries.first.inner_text()); p.keyboard.press('Escape')
        one.click(); entries.filter(has_text='Aiuto').click(); keys.click(); expect(p.locator('dialog')).to_have_count(1); p.keyboard.press('Escape')
    # The long names of the keys are those of Windows and Linux, and French leaves them the least room: a shortcut read on two lines is another shortcut.
    other=b.new_context(storage_state=p.context.storage_state(),viewport={'width':320,'height':800}).new_page(); other.context.add_cookies([{'name':'banco_language','value':'fr','url':'http://localhost:8799'}]); other.add_init_script("Object.defineProperty(navigator,'platform',{get:()=>'Linux x86_64'})"); other.goto('http://localhost:8799/')
    other.locator('.menubar').get_by_role('button',name='Menu',exact=True).click(); entries=other.locator('.menubar').get_by_role('menuitem'); expect(entries).to_have_count(len(every)); shown=0; broken=[]
    for index in range(len(every)):
        entries.nth(index).click(); lines=other.locator('.menubar .menu kbd').evaluate_all("all => all.map((e) => { const r = document.createRange(); r.selectNodeContents(e); return [e.textContent, r.getClientRects().length]; })"); shown+=len(lines); broken+=[x for x in lines if x[1]>1]
        if index==2: other.screenshot(path=OUT/'widths-keys-320.png')
        entries.first.click()
    check('320, the keys of Linux: a shortcut stays on one line', shown>10 and not broken, broken or shown); other.context.close()
    # WCAG 1.4.12: with more room between the letters a menu grows past the side it hangs from.
    spaced=p.add_style_tag(content="* { line-height: 1.5 !important; letter-spacing: .12em !important; word-spacing: .16em !important; }")
    for width,height in ((701,900),(768,1024)):
        p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300); out={}
        for index,title in enumerate(every):
            bar.locator(f'[data-menu="{index}"]').first.click(); box=bar.locator('.menu').bounding_box(); p.keyboard.press('Escape')
            if box['x']<0 or box['x']+box['width']>width: out[title]=(round(box['x']),round(box['x']+box['width']))
        check(f'{width}, spaced: every menu stays in the window', not out, out); p.screenshot(path=OUT/f'widths-spaced-{width}.png')
    p.set_viewport_size({'width':1440,'height':900}); bar.locator('[data-menu]').last.click(); p.set_viewport_size({'width':701,'height':900}); p.wait_for_timeout(300); menus=bar.locator('.menu')
    check('a window made narrower leaves no menu hanging out', menus.count()==0 or menus.bounding_box()['x']+menus.bounding_box()['width']<=693, menus.count() and menus.bounding_box()); p.keyboard.press('Escape')
    spaced.evaluate('e => e.remove()')
    def narrowed(what, row):  # a menu of the right button was placed for the window it was opened in
        p.set_viewport_size({'width':1440,'height':900}); row.click(button='right'); menus=p.locator('div.menu[role=menu]'); expect(menus).to_have_count(1)
        p.set_viewport_size({'width':1100,'height':900}); p.wait_for_timeout(300); check(f'a window made narrower leaves no menu of {what} behind', menus.count()==0, menus.count()); p.keyboard.press('Escape')
    narrowed('a tab', p.locator('.file-tabs .on').first)
    p.set_viewport_size({'width':1440,'height':900}); menu('Vista','Progetto'); narrowed('the files', p.locator('.tree [role=treeitem]',has_text='manage.py').first); p.set_viewport_size({'width':1440,'height':900}); menu('Vista','Progetto')
    p.set_viewport_size({'width':1440,'height':900}); p.click('.gear summary'); mine=p.locator('.gear .menu button').all_inner_texts(); others=[]
    p.keyboard.press('Escape'); p.mouse.click(700,880)
    for index in range(len(every)): bar.locator(f'[data-menu="{index}"]').first.click(); others+=[x.split('\n')[0].strip('✓ ') for x in bar.locator('.menu button').all_inner_texts()]; p.keyboard.press('Escape')
    twice=[x for x in mine if x.split('\n')[0].strip() in others and not re.search('Tema|Impostazioni|Esci',x)]; check('the gear does not repeat the menus', not twice, twice); check('one thing has one name', not [x for x in mine+others if 'Vista chiara' in x or 'Vista scura' in x or x=='Impostazioni progetto' or 'Aggiorna dal remoto' in x or x=='Cronologia'], mine)
    b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
