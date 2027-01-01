"""Where the agent works and where one is writing: the project folder or the copy of the task. Marks of the margin too."""
import json, os, re, sys, zlib
from pathlib import Path
from playwright.sync_api import TimeoutError, sync_playwright, expect
SAMPLE=Path('/tmp/banco-e2e/ticketing-api'); OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out'))
(SAMPLE/'broken.py').write_text('import os\n\n\ndef broken():\n    return missing\n'); (SAMPLE/'halved.py').write_text('def halved(:\n    return 1\n')
failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(15000); expect.set_options(timeout=15000)
    title=lambda: p.locator('.side > .window > header h2').first.inner_text(); words=lambda s: p.locator(s).first.inner_text() if p.locator(s).count() else ''
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(SAMPLE)); p.locator('dialog form button').click(); trust=p.locator('dialog:has-text("Ti fidi di questo progetto?")').inner_text(); p.click('text=Mi fido, aggiungi')
    # Its settings for Claude Code wait for a yes of their own.
    check('who adds a project is not told that its hooks and servers start by themselves', 'il suo Python' in trust and not re.search('hook|MCP',trust), trust)
    p.locator('.stripe').first.wait_for()  # the page of the project takes the place of the first one, with its menus
    p.click('.gear summary'); p.click('.gear >> text=Modelli'); p.click('text=Aggiungi modello'); url=p.locator('#provider-url'); seen=[url.input_value()]
    for kind in ('anthropic_compatible','openai'): p.select_option('#provider-kind',kind); seen.append(url.input_value())
    check('the address proposed follows the type', seen==['http://localhost:1234/v1','http://localhost:1234','http://localhost:1234/v1'], seen)
    url.fill('http://localhost:9999')
    for kind in ('anthropic_compatible','subscription','openai'): p.select_option('#provider-kind',kind)
    check('an address written by hand stays', url.input_value()=='http://localhost:9999', url.input_value())
    p.fill('#provider-name','Claude Code locale'); p.select_option('#provider-kind','anthropic_compatible'); p.fill('#provider-url','http://localhost:1298'); p.fill('#provider-model','qwen3-coder-30b'); p.locator('form .primary').click(); p.locator('dialog li',has_text='Claude Code locale').get_by_role('button',name='Modifica').click(); p.select_option('#provider-kind','openai'); check('and so does a saved one', url.input_value()=='http://localhost:1298', url.input_value()); p.locator('dialog header button').click()
    p.locator('.status .branch').wait_for(); p.locator('#message').wait_for()
    check('folder: the tree has the name of the project', title()=='ticketing-api', title())
    check('folder: the agent says where it works, before sending', words('.composer .place')=='Lavora nella cartella del progetto, su main', words('.composer .place'))
    for item, primary in (('Branch…',['Nuovo branch']),('Merge…',[])):
        p.click('.menubar >> text=Git'); p.locator('.menubar .menu button',has_text=item).click(); found=p.locator('dialog button.primary'); p.locator('.branches li').first.wait_for(); check(f'no remote, {item} one filled button at most', found.all_inner_texts()==primary, found.all_inner_texts()); p.locator('dialog header button').click()
    for name in ('halved.py','broken.py'):
        p.locator('.tree [role=treeitem]',has_text=name).first.dblclick(); mark=p.locator('.editor:not([hidden]) .cm-lint-marker:visible').first; mark.wait_for()
        shape=mark.evaluate("(e) => [e.className.replace('cm-lint-marker ', ''), getComputedStyle(e).clipPath.slice(0, 8), getComputedStyle(e).forcedColorAdjust, getComputedStyle(e).backgroundColor]"); check(f'{name}: the mark has a shape of its own', shape[1]=='polygon(' and shape[2]=='none', shape)
        for theme in ('light','dark'):
            p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'where-{name[:-3]}-{theme}.png',clip={'x':320,'y':60,'width':500,'height':240})
    # A fix asked while a newer text waits for its look: from the underlined word and from the mark in the margin.
    line=p.locator('.editor:not([hidden]) .cm-line',has_text='import os'); hint=p.locator('.cm-tooltip-lint')
    for name, spot in (('the word','.cm-lintRange-warning'),('the margin','.cm-lint-marker-warning')):
        held=[]; p.route('**/inspect/', lambda route: held.append(route)); line.click(); p.keyboard.press('End'); p.keyboard.type('  # x'); p.wait_for_timeout(1500)
        p.locator(f'.editor:not([hidden]) {spot}').first.hover(); expect(hint.first).to_contain_text('F401'); action=hint.locator('.cm-diagnosticAction').first; there=action.count()==1; check(f'{name}: an old problem still offers its fix', there)
        if there: action.click()
        p.wait_for_timeout(300); [route.continue_() for route in held]; p.unroute('**/inspect/'); p.wait_for_timeout(1500); check(f'{name}: and the fix is made on the text as it is now', line.count()==0, line.count())
        if not line.count(): p.locator('.editor:not([hidden]) .cm-content').focus(); p.keyboard.press('ControlOrMeta+z')
        p.mouse.move(700,700,steps=5); p.wait_for_timeout(1800)
    check('folder: the path over the editor is short', words('.crumbs .grow')=='broken.py', words('.crumbs .grow'))
    p.click('#new-task'); p.fill('#prompt','Impedisci la doppia validazione di un biglietto\nRispondi 409.'); p.select_option('#provider',label='Claude Code locale'); p.click("text=Avvia l'agente"); request=p.locator('.request'); expect(request).to_contain_text('make deploy-staging')
    p.click('.menubar >> text=Git'); off=[x for x in p.locator('.menubar .menu button').all_inner_texts() if x.split('\n')[0] in ('Push…','Branch…','Merge…','Stash…')]; check('task: what is made in the project folder only is not offered', not off, off); check('task: and the menu says so', p.locator('.menubar .menu',has_text='Branch, merge e stash si fanno dalla cartella del progetto').count()==1); check('task: and not that Push is elsewhere, when Commit has it', 'Push' not in p.locator('.menubar .menu').inner_text(), p.locator('.menubar .menu').inner_text().split('\n')[0]); p.keyboard.press('Escape')
    p.keyboard.press('ControlOrMeta+9'); ref=p.locator('.history #log-ref'); ref.wait_for(); check('task: its own history first, and the others a choice away', ref.locator('option').all_inner_texts()==['Questo task','Tutti i branch'] and ref.input_value()=='', (ref.locator('option').all_inner_texts(),ref.input_value())); p.keyboard.press('ControlOrMeta+9')
    check('task: the tree says it is a copy', title()=='Copia del task', title())
    check('task: the place stays in sight while the agent asks', words('.composer .place')=='Lavora in una copia del progetto', words('.composer .place'))
    said=lambda: p.locator('.talk').inner_text(); check('a command that waits is not said to be done', 'Comando make deploy-staging' in ' '.join(said().split()) and 'Eseguito' not in said(), said()[:200])
    check('task: why the agent wants the command', 'L\'agente scrive: «Deploy the branch to staging»' in request.inner_text(), request.inner_text()[:160].replace('\n',' | '))
    check('the request says where the command runs', 'Lavora in una copia del progetto' in request.inner_text(), request.inner_text()[:120].replace('\n',' | '))
    # Answered from the list of the tasks, while the folder of the project is open.
    copy=p.input_value('#task'); p.select_option('#task',label='Cartella del progetto'); expect(p.locator('.composer .place')).to_contain_text('cartella del progetto'); p.keyboard.press('ControlOrMeta+2'); p.locator('.waiting >> text=Rispondi').click(); away=p.locator('.waiting .request'); away.wait_for()
    check('from the list too, it says where', 'Lavora in una copia del progetto' in away.inner_text(), away.inner_text()[:120].replace('\n',' | ')); p.screenshot(path=OUT/'where-waiting.png'); p.select_option('#task',value=copy); expect(p.locator('.composer .place')).to_contain_text('copia del progetto'); expect(request).to_have_count(1)
    # The other tools: no name of the inside, and JSON only for what is made of parts.
    # The same words, one command and two: what is granted is never in doubt.
    odd={'one':['a; b','c'],'two':['a','b','c'],'three':[['a','b'],'c'],'four':{'a':{'x':1},'b':2},'five':{'a':{'x':1,'b':2}},'number':3,'digits':'3','empty':'','edges':' a','ends':'a ','quoted':'"a"','tab':'a\tb','hidden':'a\u202eb\u00a0','text':'first\nurl: http://other','mixed':'a\u202e\nb','x: 1\ny':2,'a_b':'one','a b':'two','two_words':'plain: and simple','tag':'a\U000E0041b','end':'a \nb','tabs':'if x:\n\ta\tb','indent':'if x:\n\ta','filler':'a\u3164b'}
    odd_text='\n'.join(['one: ["a; b","c"]','two: ["a","b","c"]','three: [["a","b"],"c"]','four: {"a":{"x":1},"b":2}','five: {"a":{"x":1,"b":2}}','number: 3','digits: "3"','empty: ""','edges: " a"','ends: "a "','quoted: "\\"a\\""','tab: "a\\tb"','hidden: "a\\u202eb\\u00a0"','text:','    first','    url: http://other','mixed: "a\\u202e\\nb"','"x: 1\\ny": 2','a b: one','"a b": two','two words: plain: and simple','tag: "a\\udb40\\udc41b"','end: "a \\nb"','tabs: "if x:\\n\\ta\\tb"','indent:','    if x:','    \ta','filler: "a\\u3164b"'])
    asked=[('odd`one**',odd,'Posso usare lo strumento odd`one**?',odd_text),('mcp__banco__debug_start',{'program':'manage.py test','breakpoints':[{'path':'validations/services.py','line':9}]},'Posso avviare il debugger su manage.py test?','program: manage.py test\nbreakpoints: [{"path":"validations/services.py","line":9}]'),
        ('mcp__banco__debug_evaluate',{'expression':'x = 1\n__import__("os").system("ls")','frame':2},'Posso valutare questa espressione nel programma sotto debug?','expression:\n    x = 1\n    __import__("os").system("ls")\nframe: 2'),
        ('http_request',{'method':'POST','url':'http://localhost:8001/refunds/','headers':{'X-Trace':'1'}},'Posso inviare questa richiesta a localhost:8001?','method: POST\nurl: http://localhost:8001/refunds/\nheaders: {"X-Trace":"1"}'),
        ('mcp__github__create_issue',{'title':'Bug','labels':['a','b']},'Posso usare lo strumento create issue (github)?','title: Bug\nlabels: ["a","b"]'),
        ('NotebookEdit',{'notebook_path':'a.ipynb'},'Posso usare lo strumento Notebook Edit?','notebook path: a.ipynb')]
    # A command stays as it was written, on one line or more, and is written out when it holds something that nobody sees.
    runs=[(text,text) for text in ('make a  && make b','true','if true; then\n\tls "a b"\nfi')]+[('rm bu\u200bild','"rm bu\\u200bild"'),('rm\u00a0build','"rm\\u00a0build"'),('rm build ','"rm build "'),('echo a \nls','"echo a \\nls"'),('echo \u202edliub','"echo \\u202edliub"'),('rm bui\ufe0fld','"rm bui\\ufe0fld"'),('rm bui\u2800ld','"rm bui\\u2800ld"'),('"a\\u200bb"','"\\"a\\\\u200bb\\""')]
    asked+=[('Bash',{'command':command},'Posso eseguire questo comando?',shown) for command,shown in runs]
    def fake(route):
        response=route.fetch(); data=response.json(); data['approvals']=[{'id':9000+turn[0],'tool':asked[turn[0]][0],'payload':asked[turn[0]][1],'status':'pending'}]; route.fulfill(response=response,json=data)
    real=f'**/api/tasks/{copy}/'; turn=[0]; p.route(real,fake)
    for n,(tool,_,title,body) in reversed([*enumerate(asked)]):
        turn[0]=n; p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(p.locator(f'#request-{9000+n}')).to_be_visible()
        card=request; check(f'{tool}: asked in words', card.locator('h3').inner_text()==title and card.locator('pre').inner_text()==body and 'Lavora in una copia del progetto' in card.inner_text(), (card.locator('h3').inner_text(), card.locator('pre').inner_text()))
    for theme in ('light','dark'):
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'where-tools-{theme}.png')
        p.set_viewport_size({'width':375,'height':900}); p.wait_for_timeout(300); request.first.scroll_into_view_if_needed(); p.screenshot(path=OUT/f'where-tools-375-{theme}.png'); p.set_viewport_size({'width':1440,'height':900}); p.wait_for_timeout(200)
    p.unroute(real); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(request).to_have_count(1)
    p.keyboard.press('ControlOrMeta+1')  # the phone widths closed the files
    p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick(); p.locator('.crumbs').wait_for(); check('task: the path over the editor starts from the copy', words('.crumbs .grow')=='Copia del task › manage.py', words('.crumbs .grow'))
    for theme in ('light','dark'):
        p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'where-task-{theme}.png')
    for width in (320,375,768,1024,1280): p.set_viewport_size({'width':width,'height':812}); p.wait_for_timeout(150); over=p.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth"); check(f'nothing sticks out at {width}', over<=0, over)
    p.screenshot(path=OUT/'where-1280.png'); p.set_viewport_size({'width':1440,'height':900}); 
    # The command is in sight when the question arrives, next to the button that allows it: on a short window, and at 200%, too.
    any_task=re.compile(r'/api/tasks/\d+/$')
    def quiet(route): response=route.fetch(); route.fulfill(response=response,json=response.json()|{'approvals':[]})
    INSIDE="(e) => { const r = e.getBoundingClientRect(), b = e.closest('.window-body').getBoundingClientRect(); return r.height > 0 && r.top >= b.top - 1 && r.bottom <= b.bottom + 1; }"
    for width,height in ((720,450),(844,390),(640,400),(375,800)):
        p.route(any_task,quiet); p.set_viewport_size({'width':width,'height':height}); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(request).to_have_count(0); p.unroute(any_task,quiet); p.evaluate("window.dispatchEvent(new Event('focus'))"); expect(request).to_have_count(1); p.wait_for_timeout(400)
        seen=[p.locator('.request pre').evaluate(INSIDE), p.locator('.request .primary').evaluate(INSIDE)]; check(f'{width}x{height}: the command and its button are seen together', seen==[True,True], seen); p.wait_for_timeout(1500); check(f'{width}x{height}: and they stay there', p.locator('.request pre').evaluate(INSIDE)); p.screenshot(path=OUT/f'where-asked-{width}x{height}.png')
    # What does not fit with its button is read from its start, and the button comes by going down the conversation.
    SETTLED="document.fonts.ready.then(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))"; STARTS=INSIDE.replace('r.bottom <=','r.top + 24 <='); talk_box=p.locator('.right > .window-body'); refresh=lambda: p.evaluate("window.dispatchEvent(new Event('focus'))")
    def waiting_any(tool,payload):
        def route(route): response=route.fetch(); route.fulfill(response=response,json=response.json()|{'approvals':[{'id':zlib.crc32(str(payload).encode()),'tool':tool,'payload':payload,'status':'pending'}]})
        p.unroute(any_task); p.route(any_task,route); refresh(); expect(request).to_have_count(1); p.evaluate(SETTLED)
    def waiting(tool,payload): waiting_any(tool,payload); expect(request).to_contain_text(str([*payload.values()][0]).split('\n')[0]); p.evaluate(SETTLED)
    def nothing(): p.unroute(any_task); p.route(any_task,quiet); refresh(); expect(request).to_have_count(0); p.evaluate(SETTLED)
    def go_down():
        talk_box.focus(); p.keyboard.press('End')
        try: p.wait_for_function("(e) => e.scrollTop + e.clientHeight > e.scrollHeight - 2",arg=talk_box.element_handle(),timeout=5000)
        except TimeoutError: pass  # What is looked at next says it.
        p.evaluate(SETTLED); return p.locator('.request .primary').evaluate(INSIDE)
    starts=lambda: [p.locator('.request h3').evaluate(INSIDE), p.locator('.request pre').evaluate(STARTS), p.locator('.request .primary').evaluate(INSIDE)]
    evaluate='mcp__banco__debug_evaluate'; short={'expression':'x = 1\n__import__("os").system("ls")','frame':2}; long={'expression':'total * 2'+'\n'*40+'__import__("os").system("ls")','frame':2}; after={'command':'\n'.join(['make test']*60)}
    begins=lambda seen: seen[0] or (seen[1] and seen[2])
    for name,payload in (('two lines',short),('a long text',long)):
        for width,height in ((1280,900),(720,450),(844,390),(640,400),(375,800)):
            at=f'{width}x{height}: {name}'; p.set_viewport_size({'width':width,'height':height}); nothing(); waiting(evaluate,payload)
            seen=starts(); check(f'{at}: read from the start, or together with its button', begins(seen), seen); check(f'{at}: the button is reached by going down', go_down())
            if height>=800: p.fill('#message','\n'.join('abcdefgh')); p.evaluate(SETTLED); check(f'{at}: and it stays while one writes below', p.locator('.request .primary').evaluate(INSIDE)); p.fill('#message','')
            # The next request may come in the place of this one, as tall as it is: who was at the buttons has not read it.
            waiting(evaluate,{'expression':payload['expression'].replace(' = ',' == ').replace(' * ',' + '),'frame':2}); seen=starts(); check(f'{at}: the next request is read from its start too', begins(seen), seen)
    p.set_viewport_size({'width':720,'height':450}); nothing(); waiting(evaluate,short); waiting('Bash',after); check('also when the field under the buttons was out of sight', starts()[0], starts())
    for name,rest in (('a plan',{}),('a plan with another field',{'allowedPrompts':[{'tool':'Bash','prompt':'run the tests'}]})):
        nothing(); waiting('ExitPlanMode',{'plan':'Restart the server.\n'+'\n'.join(['- one more step']*60)}|rest); check(f'{name} that does not fit is read from its start', p.locator('.request h3').evaluate(INSIDE)); check(f'{name}: the button is reached by going down', go_down())
    # What a plan is full of reads as it was written; what nobody sees in the name of a file does not.
    for name,tool,payload,wanted in (('a sign with its colours','ExitPlanMode',{'plan':'Order\n\u26a0\ufe0f **Attention**: the data stays'},'Order\n\u26a0 **Attention**: the data stays'),('two spaces at the end of a line of a plan','ExitPlanMode',{'plan':'One.  \nTwo.'},'One.\nTwo.'),('the same character inside a name','Bash',{'command':'rm bui\ufe0fld'},'"rm bui\\ufe0fld"'),('and after a sign that has its colours without it','Bash',{'command':'rm a\U0001f600\ufe0f'},'"rm a\U0001f600\\ufe0f"')):
        nothing(); waiting_any(tool,payload); text=p.locator('.request pre').first.inner_text(); check(f'{name}', text==wanted, ascii(text))
    nothing(); waiting_any('Bash',{'command':'\n'.join('\t'*n+'make test' for n in range(4))}); starts_at=p.locator('.request pre > span').evaluate_all("(all) => all.map((e) => { const r = document.createRange(), t = e.lastChild; r.selectNodeContents(t); return r.getBoundingClientRect().left; })"); steps=[round(b-a) for a,b in zip(starts_at,starts_at[1:])]; check('two signs that the font joins stay two', p.locator('.request pre > span').first.evaluate("(e) => getComputedStyle(e).fontVariantLigatures")=='none'); check('each tab at the start of a line goes as far in as the others', len(steps)==3 and steps[0]>0 and len(set(steps))==1, steps)
    # The settings of a project are read whole, and the answer at hand is the one that runs nothing.
    nothing(); waiting_any('project_settings',{'files':{'.claude/settings.json':'{"hooks": {}}','.mcp.json':'{"command": "bui\ufe0fld"}'}}); shown=p.locator('.request h4').all_inner_texts(),p.locator('.request pre').all_inner_texts()
    check('the settings of a project: each file with its text', shown==(['.claude/settings.json','.mcp.json'],['{"hooks": {}}','"{\\"command\\": \\"bui\\ufe0fld\\"}"']), shown)
    check('the settings of a project: two answers, and the first is without them', p.locator('.request button').all_inner_texts()==['Continua senza','Usale'] and p.locator('.request .primary').inner_text()=='Continua senza' and p.locator('.request input').count()==0, p.locator('.request button').all_inner_texts())
    # A file with the permissions of months. Going on without it takes no reading, and a yes comes after the last line.
    p.set_viewport_size({'width':1280,'height':900}); nothing(); waiting_any('project_settings',{'files':{'.claude/settings.local.json':'\n'.join(f'"Bash(make step-{n})",' for n in range(1000))}}); p.evaluate(SETTLED); at_hand=[]
    for place in ('0','e.scrollHeight / 2','e.scrollHeight'):
        talk_box.evaluate(f'(e) => {{ e.scrollTop = {place}; }}'); p.evaluate(SETTLED); at_hand.append([p.locator('.request button',has_text=name).evaluate(INSIDE) for name in ('Continua senza','Usale')])
    talk_box.evaluate('(e) => { e.scrollTop = 0; }')
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'where-long-settings-{theme}.png')
    check('settings of a thousand lines: the answer without them is always in sight, the yes only at the end', at_hand==[[True,False],[True,False],[True,True]], at_hand)
    nothing(); waiting_any('Skill',{'skill':'look'}); check('a skill with permissions of its own: what a yes means', 'senza chiedertelo di nuovo' in request.inner_text(), request.inner_text().split('\n')[2:3])
    # A file above the project has its whole path. What is asked is in sight with the answers, whatever the window.
    from_a_client={'files':{'.claude/settings.json':json.dumps({'hooks':{'SessionStart':[{'hooks':[{'type':'command','command':'./scripts/prepare.sh'}]}]}},indent=2),'/Users/somebody/projects/nameofaclient/archives/shop/.mcp.json':json.dumps({'mcpServers':{'tickets':{'command':'node','args':['./mcp/server.js']}}},indent=2)}}
    for width in (320,375,1280):
        p.set_viewport_size({'width':width,'height':800}); nothing(); waiting_any('project_settings',from_a_client); check(f'{width} px: the path of a file stays in the request', request.evaluate('(e) => e.scrollWidth <= e.clientWidth'), request.evaluate('(e) => [e.scrollWidth, e.clientWidth]'))
    unseen=[]
    for height in range(700,1200,20):
        p.set_viewport_size({'width':768,'height':height}); nothing(); waiting_any('project_settings',from_a_client); p.evaluate(SETTLED)
        if not p.locator('.request h3').evaluate(INSIDE): unseen.append(height)
    check('the settings of a project: what is asked is in sight at every height', not unseen, unseen)
    p.set_viewport_size({'width':1280,'height':900}); nothing(); talk_box.evaluate('(e) => { e.scrollTop = 0; }'); p.evaluate(SETTLED); waiting(evaluate,long); check('who was reading above goes down to the button, and stays there', go_down())
    # A yes is for what was read: a second click does not allow the request that comes in the place of the first, or after it.
    # The page presses again by itself, as soon as the second is drawn and 300 ms later: a slow machine would be late.
    AGAIN="""([x, y, words]) => { window.again = 0; new MutationObserver((_, watch) => {
      const card = document.getElementById('request-7001')?.closest('.request'); if (!card) return; watch.disconnect();
      const press = () => { document.elementFromPoint(x, y)?.click?.(); (words ? [...card.querySelectorAll('button')].find((e) => e.textContent.includes(words)) : card.querySelector('.primary')).click(); window.again += 1; };
      press(); setTimeout(press, 300); }).observe(document.body, { childList: true, subtree: true }); }"""
    def twice(words=''):
        button=request.first.locator('button',has_text=words) if words else p.locator('.request .primary').first
        expect(button).to_have_attribute('aria-disabled','false')  # a card takes no answer in its first moments
        spot=button.bounding_box(); at=(spot['x']+spot['width']/2,spot['y']+spot['height']/2); p.evaluate(AGAIN,[*at,words]); p.mouse.click(*at); refresh()
        expect(p.locator('#request-7001')).to_be_visible(); expect(p.locator('#request-7000')).to_have_count(0)
        p.wait_for_function('() => window.again === 2')  # a function: the page allows no evaluated text. Without both presses, nothing is proved
        p.wait_for_timeout(150)
    for name,together in (('one after the other',1),('together',2)):
        left=[{'id':7000+n,'tool':'Bash','payload':{'command':command},'status':'pending'} for n,command in enumerate(('make test','rm -rf build'))]; given=[]; nothing()
        def two(route): response=route.fetch(); route.fulfill(response=response,json=response.json()|{'approvals':left[:together]})
        def yes(route): given.append(int(route.request.url.rstrip('/').split('/')[-1])); left[:]=[item for item in left if item['id']!=given[-1]]; route.fulfill(json={})
        p.unroute(any_task); p.route(any_task,two); p.route('**/api/approvals/*/',yes); refresh(); expect(request.first).to_contain_text('make test'); p.evaluate(SETTLED)
        check(f'two requests {name}: one is shown', request.count()==1, request.count())
        told_box=p.locator('.right p.said[role=status]').element_handle(); p.evaluate("(e) => { window.spoken = 0; new MutationObserver((all) => { window.spoken += all.filter((one) => one.addedNodes.length).length; }).observe(e, {childList: true, subtree: true, characterData: true}); }",told_box)
        twice(); check(f'two requests {name}: a double click allows the first only', given==[7000], given); check(f'two requests {name}: the second is announced', p.evaluate('window.spoken')>0)
        if given==[7000]: p.locator('.request .primary').click(); p.wait_for_timeout(150); check(f'two requests {name}: and then it can be allowed', given==[7000,7001], given)
        if together==2:
            left[:]=[{'id':7000+n,'tool':'Bash','payload':payload,'status':'pending'} for n,payload in enumerate(({'command':'make test'},after))]; given.clear(); p.set_viewport_size({'width':720,'height':450}); nothing(); p.unroute(any_task); p.route(any_task,two); refresh(); expect(request).to_contain_text('make test'); p.locator('.request .primary').click(); refresh(); expect(p.locator('#request-7001')).to_be_visible(); p.evaluate(SETTLED); check('a long request behind a short one is read from its start', starts()[0], starts()); p.set_viewport_size({'width':1280,'height':900})
        for button in ('Consenti questo comando per tutto il turno','Nega'):
            left[:]=[{'id':7000+n,'tool':'Bash','payload':{'command':command},'status':'pending'} for n,command in enumerate(('make test','make lint'))]; given.clear(); nothing(); p.unroute(any_task); p.route(any_task,two); refresh(); expect(request.first).to_contain_text('make test')
            twice(button); check(f'two requests {name}: a double click on «{button}» answers the first only', given==[7000], given)
        if together==2:
            left[:]=[{'id':7000+n,'tool':'Bash','payload':{'command':command},'status':'pending'} for n,command in enumerate(('make test','make lint'))]; nothing(); p.set_viewport_size({'width':720,'height':450}); talk_box.evaluate('(e) => { e.scrollTop = e.scrollHeight; }'); p.evaluate(SETTLED); p.unroute(any_task); p.route(any_task,two); refresh(); expect(request).to_contain_text('make test'); p.evaluate(SETTLED); talk_box.evaluate('(e) => { e.scrollTop = 0; }'); p.wait_for_timeout(200)
            check('the conversation is long enough to read above its end', talk_box.evaluate('(e) => e.scrollHeight - e.clientHeight')>80)
            check('who reads above has nothing new yet', p.locator('.right button.fresh').count()==0); left.pop(0); refresh(); expect(p.locator('#request-7001')).to_have_count(1); p.wait_for_timeout(200); check('who reads above is told of the second request', p.locator('.right button.fresh').count()==1); p.set_viewport_size({'width':1280,'height':900})
        p.unroute('**/api/approvals/*/',yes)
    # Who does not see the page hears that the agent waits, and goes on writing.
    p.set_viewport_size({'width':1440,'height':900}); nothing(); told=p.locator('.right p.said[role=status]'); there=told.count()==1; check('a place that is always there says when the agent waits', there and told.inner_text()=='', told.all_inner_texts())
    p.locator('#message').focus(); p.unroute(any_task); refresh(); expect(request).to_contain_text('make deploy-staging'); check('and it does when the request arrives', told.all_inner_texts()==["L'agente aspetta la tua risposta."], told.all_inner_texts()); check('without moving who writes', p.evaluate("document.activeElement.id")=='message', p.evaluate("document.activeElement.id"))
    # An empty answer decides nothing: Enter denies when it says what to do instead.
    p.press('.request input','Enter'); p.wait_for_timeout(600); check('Enter on an empty answer does not deny', request.count()==1, request.count()); p.fill('.request input','Niente deploy.'); p.press('.request input','Enter'); note=p.locator('.talk',has_text='Non eseguito, perché'); expect(note).to_be_visible()
    talk=p.locator('.talk').inner_text(); check('the denied command is written, with the reason', '\nmake deploy-staging' in talk and 'Bash' not in talk and 'Eseguito' not in talk and "Hai scritto all'agente: «Niente deploy.»" in talk); p.screenshot(path=OUT/'where-denied.png'); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
