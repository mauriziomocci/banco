"""The page of an epic: its sections, what is next, a new item, two copies, equal texts, a conflict, the agent at work."""
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
from board import EPIC, OUT, SAMPLE, check, done, epics, git, sound, start
FILE=SAMPLE/EPIC/'tasks.md'
SECTIONS="""# Tasks

## Phase 1: Setup

- [x] T001 Write the migration of the refunds
- [ ] T002 Refuse the refund of a used ticket
- [ ] T003 Add POST /refunds/, after T002

## Phase 3: User Story 1 - Rimborsare un biglietto (Priority: P1)

- [ ] T004 [US1] Remove the old module
- [ ] T005 [US1] Warn when a refund is paid
"""
with sync_playwright() as pw:
    expect.set_options(timeout=10000); p,noise,call,pk=start(pw); board=p.locator('.backlog'); sheet=p.locator('dialog.sheet'); lane=lambda name: board.get_by_role('region',name=name,exact=True); card=lambda text: board.locator('.card',has_text=text)
    button=lambda name, where=sheet: where.get_by_role('button',name=name,exact=True); story=lambda text: sheet.locator('.story',has_text=text); row=lambda number: sheet.locator('.story li').filter(has=p.locator('.id',has_text=number)); show=lambda: (p.goto(p.url.split('#')[0]), p.evaluate("localStorage.removeItem('banco-task')"), p.reload(), p.locator('.welcome >> text=Backlog').click())
    epics(); FILE.write_text(SECTIONS); git('add','-A'); git('commit','-qm','docs: sections'); call('providers/','POST',{'name':'Nobody','kind':'openai','base_url':'http://localhost:1297/v1','model':'m','is_default':True})
    # The whole epic is one card: it opens its page.
    show(); card('Rimborsi').focus(); p.keyboard.press('Enter'); expect(sheet.locator('h2')).to_have_text('Rimborsi dei biglietti'); check('it says how far it is', 'Epica, 1 di 5 fatte' in ' '.join(sheet.locator('header').inner_text().split()), sheet.locator('header').inner_text())
    heads=[' '.join(h.split()) for h in sheet.locator('.story h3 .grow').all_inner_texts()]; check('its sections, in the order of the file', heads==['Phase 1: Setup','Rimborsare un biglietto · Alta'], heads); check('each item says where it is', 'Fatta' in row('T001').inner_text() and 'Backlog' in row('T002').inner_text() and 'Aspetta T002' in row('T003').inner_text(), [row(n).inner_text() for n in ('T001','T002','T003')])
    p.keyboard.press('Escape'); expect(sheet).to_have_count(0); check('Esc goes back to the card', 'Rimborsi' in p.evaluate("document.activeElement.textContent"))
    # A section to the board, and an item from there and back.
    card('Rimborsi').click(); button('Porta in bacheca',story('Setup')).click(); expect(lane('Da fare')).to_contain_text('Refuse the'); check('a section comes to the board, without what is done', lane('Bloccate').locator('.card').count()==1 and lane('Fatte').locator('.card').count()==1 and card('Remove the').count()==0); expect(button('Porta in bacheca',story('Setup'))).to_have_count(0); check('the other one can still come', button('Porta in bacheca',story('Rimborsare')).count()==1); check('the page stays open', sheet.locator('h2').inner_text()=='Rimborsi dei biglietti')
    row('T004').get_by_role('button').click(); expect(sheet.locator('h2')).to_have_text('Remove the old module'); check('an item off the board opens too', button('Porta in bacheca').count()==1 and 'per commentarla' in sheet.inner_text()); button('Rimborsi dei biglietti',sheet.locator('header')).click(); expect(sheet.locator('h2')).to_have_text('Rimborsi dei biglietti'); check('and its epic is one click away', True); p.keyboard.press('Escape'); expect(sheet).to_have_count(0); check('the keyboard is never lost', p.evaluate("document.activeElement !== document.body"))
    # A new item in its section.
    card('Refuse the').click(); button('Rimborsi dei biglietti',sheet.locator('header')).click(); button('Nuova voce qui',story('Rimborsare')).click(); new=sheet.get_by_label('Testo della nuova voce'); expect(new).to_be_focused(); new.fill('Print the receipt'); p.keyboard.press('Enter'); expect(row('T006')).to_contain_text('Print the receipt'); check('it is written in the file, with the first free number and the story', '- [ ] T006 [US1] Print the receipt\n' in FILE.read_text(), FILE.read_text()); expect(new).to_have_value(''); check('another one can follow', new.count()==1); p.keyboard.press('Escape'); expect(new).to_have_count(0); check('Esc puts away the field, not the page', sheet.count()==1)
    button('Nuova voce qui',story('Rimborsare')).click(); new.fill('Too late'); FILE.write_text(FILE.read_text().replace('Rimborsare un biglietto','Rendere un biglietto')); p.keyboard.press('Enter'); expect(p.locator('dialog .notice.bad')).to_be_visible(); check('if the section changed meanwhile nothing is written, and the text stays', 'Too late' not in FILE.read_text() and new.input_value()=='Too late'); expect(story('Rendere un')).to_be_visible(); p.keyboard.press('Enter'); expect(row('T007')).to_contain_text('Too late'); check('then it is, in the section as it is now', True); p.keyboard.press('Escape')
    # Two equal texts.
    FILE.write_text(FILE.read_text().replace('Too late','Print the receipt')); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(story('Rendere')).to_contain_text('T006, T007 hanno lo stesso testo'); sound(p,'equal texts','dialog.sheet'); p.screenshot(path=OUT/'epic-twins.png'); check('with two equal texts the section stays here', button('Porta in bacheca',story('Rendere')).is_disabled()); button('Modifica T007',story('Rendere')).click(); field=sheet.get_by_label('Testo della voce'); expect(field).to_have_value('Print the receipt'); field.fill('Send the receipt'); button('Salva').click(); expect(sheet.locator('h2')).to_have_text('Send the receipt'); button('Rimborsi dei biglietti',sheet.locator('header')).click(); check('changing one of them is enough', 'stesso testo' not in sheet.inner_text() and button('Porta in bacheca',story('Rendere')).is_enabled())
    # The next one.
    check('the next one is the first that waits for nobody', button('Fai la prossima: T002').count()==1); folder=call(f'projects/{pk}/open/','POST')['id']; button('Fai la prossima: T002').click(); expect(row('T002')).to_contain_text('In corso'); check('the agent takes it', 'Refuse the refund' in str(call(f'tasks/{folder}/')))
    # The agent at work.
    address=f'**/api/projects/{pk}/backlog/'
    def busy(route):
        said=route.fetch().json(); [e.update(busy=True) for e in said['epics'] if e['path']==EPIC]; route.fulfill(json=said)
    p.route(address,busy); show(); card('Refuse the').click(); button('Rimborsi dei biglietti',sheet.locator('header')).click(); expect(sheet.get_by_role('status')).to_contain_text('L’agente sta lavorando'); check('while it works the epic is only to read', button('Apri la conversazione').count()==1 and sheet.locator('.story h3 button').count()==0 and 'Agente al lavoro' in row('T002').inner_text(), row('T002').inner_text()); sound(p,'agent at work','dialog.sheet'); p.screenshot(path=OUT/'epic-busy.png'); p.unroute(address)
    # A conflict.
    def conflict(route):
        said=route.fetch().json(); [e.update(conflict=True) for e in said['epics'] if e['path']==EPIC]; route.fulfill(json=said)
    p.route(address,conflict); show(); card('Refuse the').click(); button('Rimborsi dei biglietti',sheet.locator('header')).click(); expect(sheet.get_by_role('status')).to_contain_text('conflitto'); check('in conflict too, and it leads to the file', sheet.locator('.story h3 button').count()==0); row('T004').get_by_role('button').click(); expect(sheet.locator('h2')).to_have_text('Remove the old module'); check('its items can only be read', button('Modifica').count()==0 and sheet.get_by_label('Colonna').is_disabled() and button('Porta in bacheca').count()==0 and button('Risolvi il conflitto').count()==1); button('Rimborsi dei biglietti',sheet.locator('header')).click(); sound(p,'conflict','dialog.sheet'); p.screenshot(path=OUT/'epic-conflict.png'); button('Risolvi il conflitto').click(); expect(p.locator('.editors')).to_contain_text('T002'); check('the file of the conflict is open', board.count()==0); p.unroute(address)
    # Two copies.
    copy=call('tasks/','POST',{'project':pk,'provider':call('providers/')[-1]['id'],'prompt':''})['id']; call(f'tasks/{copy}/','PATCH',{'title':'Rimborsi in cassa'}); there=Path(call(f'tasks/{copy}/')['worktree'])/EPIC/'tasks.md'; there.write_text(there.read_text().replace('Remove the old module','Remove the legacy module'))
    show(); card('Refuse the').first.click(); button('Rimborsi dei biglietti',sheet.locator('header')).click(); pick=sheet.get_by_label('Copia'); check('two copies: it says so, and one chooses', pick.locator('option').all_inner_texts()==['Cartella del progetto','Conversazione «Rimborsi in cassa»'] and 'in più posti' in sheet.get_by_role('status').inner_text(), pick.locator('option').all_inner_texts()); pick.select_option(label='Conversazione «Rimborsi in cassa»'); expect(row('T004')).to_contain_text('legacy'); check('the other copy is the one of its conversation', True); sound(p,'two copies','dialog.sheet'); p.screenshot(path=OUT/'epic-copies.png')
    button('Apri la specifica').click(); expect(p.locator('.editors')).to_contain_text('Rimborsi dei biglietti'); check('it opens the specification of that copy', p.url.endswith(f'#task-{copy}')); show(); call(f'tasks/{copy}/','DELETE')
    # No model yet.
    p.route('**/api/providers/',lambda r: r.fulfill(json=[])); show(); card('senza rete').click(); expect(sheet.get_by_role('status')).to_contain_text('Aggiungi prima un modello'); check('without a model it is only to read', sheet.locator('.story h3 button').count()==0 and sheet.locator('.story li').count()==2); sound(p,'no model','dialog.sheet'); p.screenshot(path=OUT/'epic-no-model.png'); button('Aggiungi un modello').click(); expect(p.locator('dialog')).to_have_count(2); check('and it leads to the models', True); p.unroute('**/api/providers/')
    # An epic that cannot be read, from its card.
    late=SAMPLE/'specs/002-offline/tasks.md'; late.write_text('x'*2_000_000); show(); card('senza rete').click(); expect(sheet.get_by_role('status')).to_contain_text('troppo grande'); check('it says why, and has no sections', sheet.locator('.story').count()==0 and button('Apri tasks.md').count()==1); p.keyboard.press('Escape'); git('checkout','specs/002-offline/tasks.md')
    for theme in ('light','dark'):
        p.evaluate(f"localStorage.setItem('banco-theme','{theme}')")
        for width in (320,375,768,1024,1280,1440):
            p.set_viewport_size({'width':width,'height':800}); show()
            if width<=600: board.locator('.pick').select_option('backlog')
            card('senza rete').click(); button('Nuova voce qui').click(); sound(p,f'{width} {theme}, one section','dialog.sheet'); p.keyboard.press('Escape'); p.keyboard.press('Escape')
            if width<=600: board.locator('.pick').select_option('done')
            card('Write the mig').click(); button('Rimborsi dei biglietti',sheet.locator('header')).click(); sound(p,f'{width} {theme}','dialog.sheet'); low=min(sheet.locator('.story li button').evaluate_all('(all) => all.map((e) => e.getBoundingClientRect().height)')); check(f'{width} {theme}: the rows are easy to touch', low>=(44 if width<=900 else 24), low); p.screenshot(path=OUT/f'epic-{width}-{theme}.png')
    for language in ('en','fr','es','de'):
        p.context.add_cookies([{'name':'banco_language','value':language,'url':p.url.split('#')[0]}])
        for width in (320,1280):
            p.set_viewport_size({'width':width,'height':800}); show()
            if width<=600: board.locator('.pick').select_option('done')
            card('Write the mig').click(); sheet.locator('header .label').click(); expect(sheet.locator('.story').first).to_be_visible(); sound(p,f'{width} {language}','dialog.sheet'); p.screenshot(path=OUT/f'epic-{width}-{language}.png')
    noise=[n for n in noise if '409' not in n]; check('no errors in the console', not noise, noise or '')
done()
