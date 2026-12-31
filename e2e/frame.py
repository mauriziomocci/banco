"""What is around the code: one row above, one strip of windows, the conversation with its title and its commands. Both themes."""
import base64, os, re, sys
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; OUT=os.environ.get('E2E_OUT','/tmp')
failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
# Two commands in a row have eight pixels between them; the parts of a menu, of a tree and of a strip of tabs touch by design.
CLOSE="""() => { const all = [...document.querySelectorAll('.bar :is(button, select, summary), .window > header :is(button, select), .composer .row > *')]
    .filter((e) => e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) && !e.closest('.menu')).map((e) => [e, e.getBoundingClientRect()]);
  return all.flatMap(([a, r], i) => all.slice(i + 1).filter(([b, s]) => a.parentElement === b.parentElement && s.left - r.right < 7.5 && s.left >= r.right - 1 && s.top < r.bottom && r.top < s.bottom)
    .map(([b, s]) => `${a.id || a.getAttribute('aria-label')} ${Math.round(s.left - r.right)} ${b.id || b.getAttribute('aria-label')}`)); }"""
SMALL="""() => [...document.querySelectorAll('button, summary, select, input')].filter((e) => e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })).map((e) => [e, e.getBoundingClientRect()])
  .filter(([, r]) => r.width < 23.5 || r.height < 23.5).map(([e, r]) => (e.getAttribute('aria-label') || e.textContent || e.id).trim().slice(0, 24) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height))"""
COVERED="""() => [...document.querySelectorAll('.top :is(button, select, summary), .right > header :is(button, select), .composer :is(button, select)')].filter((e) => e.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }) && !e.closest('.menu')).filter((e) => { const r = e.getBoundingClientRect(), hit = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return !hit || !(e.contains(hit) || hit.contains(e)); }).map((e) => e.id || e.getAttribute('aria-label') || e.textContent)"""
# On a small phone only the icon is in sight: the name is for a screen reader, for who stops on it, and for the menu File.
NAMED="""() => { const e = document.querySelector('#new-task'); if (!e) return ['no button']; const r = e.getBoundingClientRect(), top = document.querySelector('.top').getBoundingClientRect().height, w = e.querySelector('span').getBoundingClientRect(), i = e.querySelector('svg').getBoundingClientRect(), small = innerWidth <= 400;
  const near = [e.previousElementSibling, e.nextElementSibling].map((other) => other.getBoundingClientRect()).filter((o) => o.width && o.top < r.bottom && o.bottom > r.top).map((o) => Math.max(o.left - r.right, r.left - o.right));
  return [e.textContent.trim() ? '' : 'no words', !small && w.width < 40 ? 'no words in sight' : '', small && !e.title ? 'no title' : '', small && Math.abs(i.left - r.left - (r.right - i.right)) > 2 ? 'icon not in the middle' : '', w.left < r.left || w.right > r.right ? 'cut' : '', r.left < 0 || r.right > innerWidth ? 'out' : '', r.height > 50 ? 'on two lines' : '', near.some((room) => room < 7.5) ? `near ${near}` : '', top > (matchMedia('(pointer: coarse)').matches ? 106 : 90) ? `above the code ${Math.round(top)}` : ''].filter(Boolean); }"""
# What starts is read in the bar, nothing leaves the window, and with a finger there is room around.
STARTS="""() => { const chosen = document.querySelector('#run-config'), e = chosen.getBoundingClientRect(), copy = chosen.cloneNode(true); copy.value = chosen.value; copy.style.cssText = 'position: absolute; flex: none; width: auto; max-width: none'; chosen.parentElement.append(copy); const enough = Math.min(88, copy.getBoundingClientRect().width); copy.remove(); const parts = [...document.querySelectorAll('.top :is(button, select, summary)')].filter((e) => e.checkVisibility() && !e.closest('.menu')).map((e) => [e.id || e.getAttribute('aria-label') || e.textContent, e.getBoundingClientRect()]);
  const lines = [...document.querySelectorAll('.bar > :is(button, select, .gear)')].filter((e) => e.checkVisibility()).map((e) => e.getBoundingClientRect()), top = document.querySelector('.top').getBoundingClientRect(), high = Math.min(...lines.map((r) => r.top)) - top.top;
  return [e.width < enough - .5 ? `the configuration has ${Math.round(e.width)}` : '', ...parts.filter(([, r]) => r.right > innerWidth + .5 || r.left < -.5).map(([name, r]) => `${name} out by ${Math.round(r.right - innerWidth)}`), matchMedia('(pointer: coarse)').matches && high < 3.5 ? `the edge is at ${high}` : ''].filter(Boolean); }"""
# Tab follows the eye: no command comes before one that is above it, or on its left.
BACK="""() => { const all = [...document.querySelectorAll('.bar :is(button, select, summary)')].filter((e) => e.checkVisibility() && !e.closest('.menu')).map((e) => [e.getAttribute('aria-label') || e.textContent, e.getBoundingClientRect()]);
  return all.slice(1).filter(([, r], i) => { const was = all[i][1]; return r.bottom <= was.top || r.top < was.bottom && r.left < was.left; }).map(([name]) => name); }"""
# The contrast between the middle of a picture and its first row.
RATIO="""async (png) => { const image = new Image(); image.src = 'data:image/png;base64,' + png; await image.decode(); const canvas = document.createElement('canvas'); canvas.width = image.width; canvas.height = image.height; const pen = canvas.getContext('2d'); pen.drawImage(image, 0, 0);
  const light = (x, y) => { const [r, g, b] = [...pen.getImageData(x, y, 1, 1).data].map((v) => v / 255).map((v) => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
  const [low, high] = [light(image.width >> 1, 0), light(image.width >> 1, (image.height + 3) >> 1)].sort((a, b) => a - b); return (high + .05) / (low + .05); }"""
def bar(page, where):
    named=page.evaluate(NAMED); check(f'{where}: the button of a new task is there, in two rows at most', named==[], named)
    back=page.evaluate(BACK); check(f'{where}: Tab follows the eye in the bar', back==[], back)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.on('pageerror',lambda e: check('no error in the page',False,str(e))); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(15000); expect.set_options(timeout=15000)
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','frame'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',SAMPLE); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); start=p.locator('.talk .start'); start.wait_for()
    check('an empty conversation asks one thing', start.inner_text()=='Che cosa facciamo?', start.inner_text())
    mark=start.locator('svg'); box,below=mark.bounding_box(),p.locator('.composer').bounding_box(); check('under its mark, above where one writes', bool(box) and box['y']+box['height']<below['y'], (box,below))
    p.set_viewport_size({'width':1440,'height':520}); check('a low window keeps the words alone', start.is_visible() and not mark.is_visible()); p.set_viewport_size({'width':1440,'height':900})
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=f'{OUT}/frame-empty-{theme}.png')
    # The work starts from one button with its name, wherever the reader is.
    new=p.locator('#new-task'); starts=lambda: p.locator('button:visible').evaluate_all("(all) => all.filter((e) => [e.textContent.trim(), e.getAttribute('aria-label')].includes('Nuovo task')).length")
    check('a new task has a button with its name', new.count()==1 and new.inner_text().strip()=='Nuovo task', new.all_inner_texts()); check('and one is enough', starts()==1, starts())
    p.locator('.stripe [aria-label^=Task]').click(); check('in the window of the tasks too', starts()==1, starts()); p.locator('.stripe [aria-label^=Progetto]').click()
    if new.count(): new.click(); p.locator('dialog #prompt').wait_for(); p.keyboard.press('Escape'); expect(p.locator('dialog')).to_have_count(0); check('Esc goes back to it', new.evaluate('e => e === document.activeElement'))
    # The windows: those of every day have an icon, the others are one click away.
    icons=lambda: [e.get_attribute('aria-label').split(' (')[0].split(',')[0] for e in p.locator('.stripe .icon').all()]
    usual=['Progetto','Commit','Task','Cerca nei file','Git','Verifiche','Debug','Terminale','Altre finestre']; check('nine icons, in one strip', icons()==usual and p.locator('.stripe').count()==1, icons())
    more=p.locator('[aria-label="Altre finestre"]'); more.click(); items=p.locator('.menu [role=menuitem]'); check('the others are in a menu', [x.replace('✓','').split('(')[0].strip() for x in items.all_inner_texts()]==['Endpoint','Backlog','Database','Docker','Kubernetes','Prove'], items.all_inner_texts()); check('with the keys that open it', re.search(r'^✓?\s*Backlog \(\S+7\)', items.nth(1).inner_text()) is not None, items.nth(1).inner_text())
    p.keyboard.press('Escape'); check('Esc goes back to its button', more.evaluate('e => e === document.activeElement')); more.click(); items.filter(has_text='Prove').click(); p.locator('.under .window').wait_for()
    check('open, a window has its icon', 'Prove' in icons() and p.locator('.stripe [aria-label="Prove"]').get_attribute('aria-pressed')=='true', icons()); p.locator('.stripe [aria-label="Prove"]').click(); check('closed, it goes back in the menu', icons()==usual and p.locator('.under').count()==0, icons())
    # The conversation: its title above, its other windows in its place, everything one needs in the box.
    check('the title of the conversation is above it', p.locator('.right > header #task').count()==1 and p.locator('.top #task').count()==0); check('the branch is said once, below', p.locator('.branch').count()==1 and p.locator('.status .branch').is_visible())
    p.click('[aria-label="Piano, subagenti e Spec Kit"]'); p.locator('.menu [role=menuitem]',has_text='Subagenti').click(); back=p.locator('.right [aria-label="Torna alla conversazione"]'); check('the subagents take its place, with their name', p.locator('.right h2').inner_text()=='Subagenti'); p.screenshot(path=f'{OUT}/frame-team.png'); back.click(); p.locator('#message').wait_for(); check('and one goes back', p.locator('.right #task').count()==1)
    send=p.locator('.composer .send'); check('the arrow is called Send', p.get_by_role('button',name='Invia',exact=True).count()==1); check('nothing to send, nothing to press', send.is_disabled()); idle=send.evaluate('e => getComputedStyle(e).backgroundColor'); p.fill('#message','Una bozza'); check('with a text it takes the accent', send.is_enabled() and send.evaluate('e => getComputedStyle(e).backgroundColor')!=idle)
    inside=p.locator('.composer .box'); check('where it works, the model and the permissions are in the box', all(inside.locator(x).count()==1 for x in ('.place','#task-model','#task-mode','.send','#quick-actions')))
    toggle=p.locator('.bar [aria-label="Conversazione"]'); toggle.click(); check('one icon closes the conversation', p.locator('.right').count()==0 and toggle.get_attribute('aria-pressed')=='false'); toggle.click(); check('and opens it, with its draft', p.input_value('#message')=='Una bozza')
    # The state of a file is a letter too, not only a colour.
    p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); p.locator('.cm-content').wait_for(); p.locator('.cm-content').click(); p.keyboard.press('ControlOrMeta+End'); p.keyboard.type('# changed'); row=p.locator('.tree [role=treeitem]',has_text='manage.py').first
    expect(row.locator('.letter')).to_have_text('M'); check('the letter is said in words', p.get_by_role('treeitem',name="manage.py Modificato dall'ultimo commit",exact=True).count()==1, row.aria_snapshot())
    glyph=lambda name: p.locator(f'.side [aria-label="{name}"] path').first.get_attribute('d'); check('to collapse and to hide are two icons', glyph('Comprimi tutto')!=p.locator('.side [title="Nascondi"] path').first.get_attribute('d'))
    for theme in ('light','dark'):
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(250); p.screenshot(path=f'{OUT}/frame-{theme}.png'); close=p.evaluate(CLOSE); check(f'{theme}: commands have room between them', not close, close[:6])
    small=p.evaluate(SMALL); check('nothing is under 24 pixels', not small, small[:6])
    # To debug: the way to stop takes the place of the way to start.
    p.select_option('#run-config','Test'); check('at rest there is nothing to stop', p.locator('.bar [aria-label="Ferma"]').count()==0); p.keyboard.press('Shift+F9'); stop=p.locator('.bar [aria-label="Ferma"]'); stop.wait_for(timeout=40000); check('while it runs, Stop is in the place of Debug', p.locator('.bar [aria-label="Debug"]').count()==0)
    if stop.count(): stop.click()
    p.locator('.bar [aria-label="Debug"]').wait_for(timeout=40000)
    p.locator('.under [title="Nascondi"]').click()
    for width,height in ((1440,900),(1280,800),(1024,768),(768,1024),(720,450),(375,800),(320,800)):
        p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300); over=p.evaluate("[document.documentElement, ...document.querySelectorAll('.top, .bar, .right, .composer .box')].filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.className + ' ' + e.scrollWidth + '>' + e.clientWidth)"); check(f'{width}: nothing sticks out', not over, over)
        if not p.locator('.right').count(): p.locator('.bar [aria-label="Conversazione"]').click(); p.wait_for_timeout(200)
        arrow=p.evaluate("(() => { const box = document.querySelector('.composer .box').getBoundingClientRect(), send = document.querySelector('.send').getBoundingClientRect(); return [Math.round(box.right - send.right), Math.round(box.bottom - send.bottom)]; })()"); check(f'{width}: the arrow is in its corner', max(arrow)<=10, arrow)
        bar(p,width)
        hidden=p.evaluate(COVERED); check(f'{width}: no command is covered', not hidden, hidden[:6]); p.screenshot(path=f'{OUT}/frame-{width}.png')
    finger=b.new_context(has_touch=True,is_mobile=True,storage_state=p.context.storage_state()); hand=finger.new_page(); hand.set_default_timeout(15000)
    detail=re.compile(r'/api/tasks/\d+/$'); waits=[{'id':1,'tool':'Bash','payload':{'command':'make deploy'},'status':'pending'}]; states={'rest':{},'working':{'status':'working'},'waiting':{'status':'working','approvals':waits}}
    def pretend(page, extra):  # the task as the server gives it, with something else going on
        def answer(route): real=route.fetch(); route.fulfill(response=real,json={**real.json(),**extra})
        page.unroute(detail); page.route(detail,answer)
    def narrow(page, talk, where, width, wide, sentence):
        page.set_viewport_size({'width':width,'height':800}); page.wait_for_timeout(150); bar(page,where); lost=page.evaluate(STARTS); check(f'{where}: what starts is read, and nothing leaves the window', lost==[], lost)
        if not sentence: return
        if width>700: check(f'{where}: the state of the agent is written', page.locator('.bar .pulse').all_inner_texts()==[sentence], [sentence, page.locator('.bar .pulse').all_inner_texts()]); return
        told=[talk.get_attribute(name) for name in ('aria-label','title')]; check(f'{where}: the button shows the state of the agent and says it', talk.locator('.badge').is_visible() and talk.locator('.badge').inner_text().split()==wide[0].split(', ')[1:] and told==[f'{x}, {sentence}' for x in wide], told)
    written='1. Prima\n\n2. Seconda\n\n```\nx\n```\n\n3. Terza\n   - un dettaglio\n   - un altro\n4. Quarta\n- un punto\n5. Quinta\n   Si spiega.\n   1. prima parte\n   2. seconda parte\n6. Sesta'
    p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); pretend(p,{'status':'working','approvals':[{'id':1,'tool':'ExitPlanMode','payload':{'plan':written},'status':'pending'}]}); p.set_viewport_size({'width':1440,'height':900}); p.reload(); plan=p.locator('.request').first; plan.wait_for()
    lines=[line.strip('\n') for line in plan.locator('pre > span').all_inner_texts()]; check('a plan is read as it was written, every line with its number and its place', lines==written.split('\n'), lines); check('a plan says that the agent waits', "L'agente aspetta la tua risposta." in plan.inner_text(), plan.inner_text()[:80]); p.screenshot(path=f'{OUT}/frame-plan.png')
    for language in ('en','fr','es','de','it'):
        for who,page,widths in (('mouse',p,(320,375,400,401,521,600,601,700,701,768,1024,1096,1280)),('finger',hand,(320,375,390,412,600,640,667,700,768))):
            page.context.add_cookies([{'name':'banco_language','value':language,'url':'http://localhost:8799'}])
            for state,extra in states.items():
                pretend(page,extra); page.set_viewport_size({'width':1440,'height':800}); page.goto(p.url); page.reload(); talk=page.locator('.bar .icon[aria-pressed]').first; talk.wait_for()
                if talk.get_attribute('aria-pressed')=='true': talk.click()
                wide=[talk.get_attribute(name) for name in ('aria-label','title')]; sentence='' if state=='rest' else page.locator('.bar .pulse').inner_text()
                if language=='it': check(f'{who} {state}: the sentence is the right one', sentence=={'rest':'','working':'Agente al lavoro','waiting':"L'agente aspetta te"}[state], sentence)
                if state=='waiting': check(f'{language} {who}: how many requests wait is in the name', wide[0].split(', ')[1:]==['1']==talk.locator('.badge').all_inner_texts(), wide)
                for width in widths: narrow(page,talk,f'{language} {who} {state} {width}',width,wide,sentence)
                for theme in ('light','dark') if language in ('it','de') else (): page.emulate_media(color_scheme=theme); [(page.set_viewport_size({'width':width,'height':800}),page.wait_for_timeout(150),page.screenshot(path=f"{OUT}/frame-{language}-{who}-{'' if state=='rest' else state+'-'}{width}-{theme}.png")) for width in (320,412,600)]
            page.unroute(detail)
    # The dot is the only sign of the agent in a narrow bar: three to one with what is under it, in every state of its button.
    pretend(p,{'status':'working'}); p.set_viewport_size({'width':375,'height':800}); p.reload(); talk=p.locator('.bar .icon[aria-pressed]').first; dot=talk.locator('.badge'); dot.wait_for()
    def seen(where):
        p.wait_for_timeout(300); r=dot.bounding_box(); shot=base64.b64encode(p.screenshot(clip={'x':r['x'],'y':r['y']-3,'width':r['width'],'height':r['height']+3})).decode(); ratio=p.evaluate(RATIO,shot); check(f'{where}: the dot of the agent is seen', ratio>=3, round(ratio,2))
    for theme in ('light','dark'):
        p.emulate_media(color_scheme=theme); p.mouse.move(0,700); seen(f'{theme}, at rest'); talk.hover(); seen(f'{theme}, under the mouse')
        talk.click(); p.click('[aria-label="Piano, subagenti e Spec Kit"]'); p.locator('.menu [role=menuitem]',has_text='Subagenti').click(); p.mouse.move(0,700); seen(f'{theme}, with the subagents open')
        p.emulate_media(color_scheme=theme,forced_colors='active'); seen(f'{theme}, with the colours of the system'); p.emulate_media(color_scheme=theme,forced_colors='none'); p.locator('.right [aria-label="Torna alla conversazione"]').click(); talk.click(); dot.wait_for()
    p.unroute(detail)
    finger.close()
    # What waits next to the conversation is told where one writes; on this machine nobody is told whose it is.
    p.set_viewport_size({'width':1440,'height':900}); aside=p.locator('.composer'); one=f"http://localhost:8799/api/tasks/{p.request.get('http://localhost:8799/api/tasks/').json()[0]['id']}/"; real=p.request.get(one).json(); said=lambda: [x for x in aside.locator('button.text').all_inner_texts()]
    check('nothing waits, nothing is told', not said(), said()); check('on this machine nothing is told', p.locator('.status',has_text='Sessioni su').count()==0)
    worker={'id':1,'name':'tester','description':'','activity':'','status':'running','can_stop':False}
    for change,wanted in (({'plan_state':'draft','plan':'# Un piano'},'Piano da approvare'),({'agents':[worker]},'1 subagente al lavoro')):
        p.route(one,(lambda extra: lambda route: route.fulfill(json={**real,**extra}))(change)); p.reload(); p.wait_for_timeout(1500); opened=p.locator('.right > header [aria-label="Torna alla conversazione"]'); opened.click() if opened.count() else None; aside.wait_for(); check(f'told where one writes: {wanted}', said()==[wanted], said()); p.unroute(one)
    away=b.new_context(viewport={'width':1440,'height':900}); mine='; '.join(f"{c['name']}={c['value']}" for c in p.context.cookies()); kept=p.evaluate('JSON.stringify(localStorage)'); away.add_init_script(f'Object.assign(localStorage, {kept})'); away.add_cookies([{'name':'banco_language','value':'it','url':'http://work.example'}]); far=away.new_page()
    far.route('http://work.example/**',lambda route: route.fulfill(response=route.fetch(url=route.request.url.replace('http://work.example','http://localhost:8799'),headers={**route.request.headers,'cookie':mine}))); far.route_web_socket('**/ws/',lambda socket: None); far.goto('http://work.example/'); far.locator('.status').wait_for(); far.wait_for_timeout(800); check('from another machine, whose sessions these are', far.locator('.status',has_text='Sessioni su').count()==1, far.locator('.status').inner_text()); far.unroute_all(behavior='ignoreErrors')
    b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
