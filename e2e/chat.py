"""The conversation: who reads is left where they are, and the edges move with the mouse and with the keys."""
import os, re, sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE='/tmp/banco-e2e/ticketing-api'; OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''),flush=True)
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); broken=[]; p.on('pageerror',lambda e: broken.append(str(e))); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(15000); expect.set_options(timeout=15000)
    width=lambda s: p.locator(s).last.bounding_box()['width']
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',SAMPLE); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('#message').wait_for()
    p.click('.gear summary'); p.click('.gear >> text=Modelli'); p.click('text=Aggiungi modello'); p.fill('#provider-name','Claude Code locale'); p.select_option('#provider-kind','anthropic_compatible'); p.fill('#provider-url','http://localhost:1298'); p.fill('#provider-model','qwen3-coder-30b'); p.locator('form .primary').click(); p.locator('dialog header button').click()
    # No file open: the conversation has all the room, whatever an older Banco had stored, and tells how to begin.
    room=lambda: [round(p.locator(s).bounding_box()['width']) if p.locator(s).is_visible() else 0 for s in ('.editors','.upper > .side:last-child')]
    p.evaluate("localStorage.setItem('banco-size', JSON.stringify({ left: 280, right: 380, bottom: 280 }))"); p.reload(); p.locator('#message').wait_for(); p.wait_for_timeout(500)
    check('without files the conversation takes the place of the editor', room()[0]==0 and room()[1]>1000, room()); check('and says where to begin', p.locator('.talk .start').count()==1 and p.locator('.talk .start').is_visible())
    p.keyboard.press('ControlOrMeta+3'); p.wait_for_timeout(200); check('closed, the hints stay', p.locator('.hints:visible').count()==1); p.keyboard.press('ControlOrMeta+3')
    p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); p.locator('.cm-content').first.wait_for()
    for width, least in ((1920,680),(1440,640),(1280,540),(1024,280)):
        p.set_viewport_size({'width':width,'height':900}); p.wait_for_timeout(250); check(f'{width}: room for the code and for the conversation', room()[0]>=least and room()[1]>=360, room())
    p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(250)
    # The edges.
    for name, target, key, back in (('Larghezza di Conversazione','.side','ArrowLeft','ArrowRight'),('Larghezza di ticketing-api','.side >> nth=0','ArrowRight','ArrowLeft')):
        edge=p.get_by_role('separator',name=name); found=edge.count()==1; check(f'{name}: the edge has a name', found)
        if not found: continue
        size=lambda: round(p.locator(target).last.bounding_box()['width']); first=size(); edge.focus(); p.keyboard.press(key); p.keyboard.press(key); wider=size(); check(f'{name}: the arrows move it', wider==first+48, (first,wider)); p.wait_for_timeout(150); check(f'{name}: it says its size', edge.get_attribute('aria-valuenow')==str(wider), edge.get_attribute('aria-valuenow'))
        p.keyboard.press(back); check(f'{name}: and back', size()==first+24, size()); at=edge.bounding_box(); p.mouse.move(at['x']+at['width']/2,400); p.mouse.down(); p.mouse.move(at['x']+at['width']/2+(-60 if key=='ArrowLeft' else 60),400,steps=4); p.mouse.up(); check(f'{name}: the mouse drags it', size()==first+84, size())
        edge.dblclick(); check(f'{name}: a double click brings back the first size', size()==first, size())
    # Who reads is not moved.
    p.click('#new-task'); p.fill('#prompt','Impedisci la doppia validazione di un biglietto\n'+'\n'.join(f'Punto {n}: rispondi 409.' for n in range(30))); p.select_option('#provider',label='Claude Code locale'); p.click("text=Avvia l'agente"); expect(p.locator('.request')).to_contain_text('make deploy-staging')
    p.set_viewport_size({'width':1440,'height':520}); body=p.locator('.right .window-body'); place=lambda: body.evaluate('e => [Math.round(e.scrollTop), Math.round(e.scrollHeight - e.scrollTop - e.clientHeight)]')
    # A plan and a question are read from their start too, as a command is.
    detail=re.compile(r'/api/tasks/\d+/$'); long='\n\n'.join(f'{n}. Un passo del piano.' for n in range(40)); asks={'questions':[{'question':'Quale stato usare?','header':'Stato','multiSelect':False,'options':[{'label':f'Stato {n}','description':'Una scelta.'} for n in range(20)]}]}
    for name,tool,payload,first in (('a plan','ExitPlanMode',{'plan':long},'Il piano è pronto'),('a question','AskUserQuestion',asks,'Una domanda per te')):
        def other(route): answer=route.fetch(); body_=answer.json(); body_['approvals']=[{**body_['approvals'][0],'id':900+len(name),'tool':tool,'payload':payload}]; route.fulfill(response=answer,json=body_)
        p.route(detail,other); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(p.locator('.request h3')).to_have_text(first); p.wait_for_timeout(400)
        top=p.locator('.request h3').bounding_box()['y']-body.bounding_box()['y']; check(f'{name} is read from its start', 0<=top<60, round(top)); p.screenshot(path=OUT/f'chat-{name.split()[1]}.png'); p.unroute(detail,other)
    p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(p.locator('.request pre')).to_contain_text('make deploy-staging')
    # What to write when denying is read whole on a phone, in every language.
    whole="""e => { const c = document.createElement('canvas').getContext('2d'), s = getComputedStyle(e); c.font = s.font; return Math.round(e.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight) - c.measureText(e.placeholder).width); }"""
    for language in ('en','fr','es','de','it'):
        p.context.add_cookies([{'name':'banco_language','value':language,'url':'http://localhost:8799'}]); p.set_viewport_size({'width':320,'height':800}); p.reload(); hint=p.locator('.request [id^=reason-]'); hint.wait_for(); spare=hint.evaluate(whole); check(f'{language}: the hint next to «deny» is whole at 320', spare>=0, spare)
    p.set_viewport_size({'width':1440,'height':520}); p.reload(); p.locator('.request').wait_for(); p.wait_for_timeout(300)
    body.evaluate('e => { e.scrollTop = 0; }'); p.wait_for_timeout(200); check('a request says that the agent waits', "L'agente aspetta la tua risposta." in p.locator('.request').inner_text(), p.locator('.request').inner_text()); no=p.locator('.request button',has_text='Nega'); expect(no).to_be_enabled(); no.evaluate('e => e.click()'); expect(p.locator('.talk')).to_contain_text('TicketAlreadyValidated',timeout=60000); p.wait_for_timeout(300)
    check('who reads above stays there', place()[0]==0, place()); fresh=p.locator('.composer button',has_text='Nuovi messaggi'); there=fresh.count()==1 and fresh.is_visible(); check('and sees that something came', there)
    if there: p.screenshot(path=OUT/'chat-fresh.png'); fresh.click(); p.wait_for_timeout(500); check('one click goes down', place()[1]<4, place()); check('and the button goes away', fresh.count()==0)
    body.evaluate('e => { e.scrollTop = 0; }'); p.wait_for_function("() => fetch('/api/tasks/').then((r) => r.json()).then((all) => all.every((x) => x.state !== 'checking'))",polling=300)  # While the checks run a message is refused.
    p.fill('#message','Grazie.'); said=p.locator('.talk article',has_text='Grazie.')
    for _ in range(20):  # The checks may start just now: the message is refused and comes back in the box.
        if said.count(): break
        if p.locator('#message').input_value(): p.click('.composer .primary')
        p.wait_for_timeout(500)
    expect(said).to_have_count(1); p.wait_for_timeout(1500); check('who sends goes down', place()[1]<4, place())
    # With the keyboard: what has the focus is never under the box where one writes, also when the box has grown.
    UNDER="""() => { const e = document.activeElement, r = e.getBoundingClientRect(); if (!e.closest('.talk') || e.closest('.composer') || r.width < 2) return ''; const box = document.querySelector('.composer').getBoundingClientRect(); return r.bottom > box.top + 1 ? e.textContent.slice(0, 40) || e.tagName : 'seen'; }"""
    for size, words in (((1440,520),'Una riga'),((1440,900),'\n'.join(['Una riga']*12)),((720,450),'\n'.join(['Una riga']*12)),((320,640),'Una riga')):
        p.set_viewport_size({'width':size[0],'height':size[1]}); p.fill('#message',words); body.evaluate('e => { e.scrollTop = 0; }'); p.locator('.right > header :is(select, button)').first.focus(); met=[]
        left=body.bounding_box()['height']; edge=p.locator('.composer').bounding_box(); window=p.locator('.right').last.bounding_box(); check(f'{size[0]}x{size[1]}: the box leaves room to read, and stays in the window', left>=88 and edge['y']+edge['height']<=window['y']+window['height']+1, round(left))
        for _ in range(40):
            p.keyboard.press('Tab'); p.wait_for_timeout(30); met.append(p.evaluate(UNDER))
            if p.evaluate("document.activeElement.id === 'message'"): break
        covered=[x for x in met if x not in ('','seen')]; check(f'{size[0]}x{size[1]}: Tab never goes under the box', 'seen' in met and not covered, (met.count('seen'),covered))
    p.fill('#message','')
    # One shape, at every width.
    look=lambda s,what: p.locator(s).last.evaluate('(e, what) => getComputedStyle(e)[what]', what); box=lambda s: p.locator(s).last.bounding_box(); p.set_viewport_size({'width':1440,'height':900}); expect(p.locator('.pulse')).to_have_count(0,timeout=60000)
    check('the text is 594 px wide', round(box('.talk .assistant .rich')['width'])==594, box('.talk .assistant .rich')['width']); check('the box is 626 px wide', round(box('.composer')['width'])==626, box('.composer')['width'])
    words=box('.talk .user .plain'); column=box('.talk .assistant .rich'); check('what I wrote is on the right', abs(words['x']+words['width']-column['x']-column['width'])<=1 and words['x']>column['x']+60, (words['x'],column['x']))
    title=p.locator('.talk article h3').first; check('who speaks is said, not shown', title.inner_text()=='Tu' and title.bounding_box()['width']<=1, title.bounding_box())
    all_tools=p.locator('.talk .tools summary'); tools=all_tools.filter(has_text='modifiche').first; check('the operations are one line', re.fullmatch(r'Ha chiesto 4 modifiche(, .+)?',tools.inner_text().strip()) is not None and tools.bounding_box()['height']<=26, (tools.inner_text(),tools.bounding_box()['height'])); tools.click(); check('that opens', tools.locator('xpath=../ol/li').count()==6 and tools.locator('xpath=../ol/li').first.is_visible()); said=tools.locator('xpath=../ol/li').all_inner_texts(); check('each says in words what was done', not [x for x in said if re.match(r'(Bash|Read|Write|Edit|Grep|Glob|Agent|Task)\b',x)], said); tools.click()
    text,send,plus=box('#message'),box('.composer .primary'),box('#quick-actions'); edge=p.locator('.composer .box'); check('the text, the actions and Send are in one box', edge.count()==1 and all(edge.bounding_box()['x']<=o['x'] and o['y']+o['height']<=edge.bounding_box()['y']+edge.bounding_box()['height'] for o in (text,send,plus)) and send['y']>=text['y']+text['height'])
    check('an empty box has four lines', 95<=text['height']<=112, text['height']); check('the text says how to send', '↩' in p.locator('#message').get_attribute('placeholder') or 'Invio' in p.locator('#message').get_attribute('placeholder'), p.locator('#message').get_attribute('placeholder'))
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'chat-whole-{theme}.png')
    p.emulate_media(color_scheme='light')
    # What one writes is never lost.
    draft=lambda: p.input_value('#message'); held=[]; p.fill('#message','Una bozza'); p.select_option('#quick-actions',index=1); check('a quick action goes after the draft', draft().startswith('Una bozza\n\n') and len(draft())>30, draft())
    p.route('**/messages/', lambda route: route.fulfill(status=409,json={'detail':'Non ora'})); p.fill('#message','Da tenere'); p.click('.composer .primary'); expect(p.locator('.notice')).to_contain_text('Non ora'); check('a message that did not go comes back', draft()=='Da tenere', draft()); p.unroute('**/messages/')
    p.route('**/messages/', lambda route: held.append(route)); p.fill('#message','Primo.'); p.click('.composer .primary'); p.wait_for_timeout(200); p.locator('#message').press_sequentially('Secondo.'); [r.continue_() for r in held]; p.wait_for_timeout(700); check('what is written while a message goes stays', draft()=='Secondo.', draft())
    held.clear(); p.fill('#message','Terzo.'); p.click('.composer .primary'); p.wait_for_timeout(200); p.keyboard.press('ControlOrMeta+2'); p.locator('.tasks [role=treeitem]',has_text='Cartella del progetto').click(); p.wait_for_timeout(500); [r.continue_() for r in held]; p.wait_for_timeout(700); p.unroute('**/messages/')
    p.locator('.tasks [role=treeitem]',has_text='Impedisci').click(); p.locator('#message').wait_for(); p.wait_for_timeout(500); check('a sent message is not there again after another task', draft()=='', draft()); p.keyboard.press('ControlOrMeta+1'); expect(p.locator('.pulse')).to_have_count(0,timeout=60000)
    # The first file: the conversation makes room, and keeps its end and its draft.
    p.fill('#message','Una bozza'); body.evaluate('e => { e.scrollTop = e.scrollHeight; }'); p.wait_for_timeout(200)
    p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); p.locator('.cm-content:visible').first.wait_for(); p.wait_for_timeout(400); check('narrower, it is still at its end', place()[1]<4, place()); check('the same text at the side', look('.talk .assistant .rich','fontSize')=='15px', look('.talk .assistant .rich','fontSize'))
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'chat-side-{theme}.png')
    p.locator('.file-tabs button.icon, .file-tabs [aria-label^=Chiudi]').first.click(); p.wait_for_timeout(300); check('without files again, all the room and the same draft', room()[0]==0 and draft()=='Una bozza', (room(),draft()))
    check('no error in the page', not broken, broken[:2]); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
