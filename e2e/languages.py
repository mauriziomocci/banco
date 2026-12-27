"""Banco in its five languages: chosen from the menu, kept at the next visit, spoken by the server too, nothing cut."""
import json, os, re, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
URL='http://localhost:8799/'; OUT=Path(os.environ.get('E2E_OUT','/tmp/banco-e2e-out')); HERE=Path(__file__).resolve().parent
NAMES={'en':'English','it':'Italiano','fr':'Français','es':'Español','de':'Deutsch'}
failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
def phrases(code):
    text=(HERE/f'../frontend/src/languages/{code}.ts').read_text() if code!='en' else ''
    return {json.loads(a):json.loads(b) for a,b in re.findall(r'^  ("(?:[^"\\]|\\.)*"): ("(?:[^"\\]|\\.)*"),$',text,re.M)}
WORDS={code:phrases(code) for code in NAMES}
def say(code, text): return WORDS[code].get(text,text)
# Text that does not fit in what holds it, unless it scrolls or ends with dots on purpose.
CUT="""() => [...document.querySelectorAll('button, label, h1, h2, h3, summary, small, .status *')].filter((e) => {
  const s = getComputedStyle(e), r = e.getBoundingClientRect();
  return r.width && r.height && e.scrollWidth > e.clientWidth + 1 && !['auto', 'scroll'].includes(s.overflowX) && s.textOverflow !== 'ellipsis' && s.display !== 'inline';
}).map((e) => e.innerText.slice(0, 40))"""
WIDE="document.documentElement.scrollWidth - document.documentElement.clientWidth"
with sync_playwright() as pw:
    b=pw.chromium.launch(); c=b.new_context(viewport={'width':1440,'height':900},locale='it-IT'); p=c.new_page(); p.set_default_timeout(5000); errors=[]
    p.on('pageerror',lambda e:errors.append(str(e)))
    p.goto(URL); expect(p.locator('#username')).to_be_visible(); check('English until somebody chooses', p.evaluate('document.documentElement.lang')=='en' and 'Password' in p.locator('body').inner_text() and 'Accedi' not in p.locator('body').inner_text())
    p.select_option('#language','de'); p.wait_for_function("document.documentElement.lang==='de'"); check('the language is chosen before signing in', say('de','Username') in p.locator('body').inner_text(), say('de','Username'))
    p.fill('#username','dev'); p.fill('#password','wrong-horse-9'); p.click('.login .primary'); refused=p.locator('.login [role=alert]'); refused.wait_for(); check('a refused password is said in the same language', 'wrong' not in refused.inner_text().lower() and 'password' not in refused.inner_text(), refused.inner_text())
    p.fill('#password','correct-horse-9'); p.click('.login .primary'); p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path','/missing/x'); p.locator('dialog form button').click(); p.locator('dialog button',has_text=say('de','I trust it, add')).click(); p.locator('.notice.bad').wait_for(); check('the server refuses in the same language', 'cannot' not in p.locator('.notice.bad').inner_text(), p.locator('.notice.bad').inner_text())
    if not p.locator('#path').is_visible(): p.click('dialog summary')
    p.fill('#path','/tmp/banco-e2e/ticketing-api'); p.locator('dialog form button').click(); p.locator('dialog button',has_text=say('de','I trust it, add')).click(); p.locator('.tree').wait_for()
    for code,name in NAMES.items():
        p.click('.gear summary')
        if p.locator('#language').input_value()!=code: p.select_option('#language',code)
        p.wait_for_function("code => document.documentElement.lang===code",arg=code); p.locator('.menubar').wait_for(); p.reload(); p.locator('.menubar').wait_for(); p.wait_for_timeout(500)
        check(f'{name}: kept at the next visit', p.evaluate('document.documentElement.lang')==code)
        menus=p.locator('.menubar').inner_text(); check(f'{name}: the menus', all(say(code,word) in menus for word in ['View','Run','Tools','Help']), menus.replace('\n',' '))
        p.locator('.menubar [data-menu]').nth(1).click(); first=p.locator('.menubar .menu button').first.inner_text(); check(f'{name}: ⌘Z undoes, it does not cancel', first.startswith(say(code,'Undo')) and (code!='en' or 'Undo' in first), first.replace('\n',' ')); p.keyboard.press('Escape')
        answer=p.evaluate("async () => (await (await fetch('/api/projects/folders/?path=/missing/x')).json()).detail"); check(f'{name}: the server', ('cannot be opened' in answer)==(code=='en'), answer)
        folder=p.locator('#task option').first.inner_text(); check(f'{name}: the folder of the project', folder==say(code,'Project folder'), folder)
        who=p.locator('#task-model').get_attribute('title'); check(f'{name}: the first model connection', who.endswith(say(code,'Claude subscription')), who)
        if not p.locator('.cm-content').count():
            if not p.locator('.tree').count(): p.keyboard.press('ControlOrMeta+1')
            p.locator('.tree [role=treeitem]',has_text='manage.py').first.dblclick()
        p.locator('.cm-content').click(); p.keyboard.press('ControlOrMeta+f'); panel=p.locator('.cm-search'); panel.wait_for(); words=' '.join(panel.evaluate("(e) => [...e.querySelectorAll('input, button, label')].map((x) => x.placeholder || x.getAttribute('aria-label') || x.textContent)")); check(f'{name}: find and replace', bool(re.search(r'match case|replace all|by word',words,re.I))==(code=='en'), words); p.keyboard.press('Escape'); p.keyboard.press('ControlOrMeta+w')
        for scheme in ('light','dark'):
            p.emulate_media(color_scheme=scheme)
            for width in (1440,375):
                p.set_viewport_size({'width':width,'height':900 if width>400 else 812}); p.wait_for_timeout(250); cut=p.evaluate(CUT); over=p.evaluate(WIDE)
                p.screenshot(path=OUT/f'language-{code}-{width}-{scheme}.png'); check(f'{name}: nothing cut at {width}, {scheme}', not cut and over<=0, f'{cut[:6]} {over}')
            p.set_viewport_size({'width':1440,'height':900})
        for index,window in enumerate(['Commit…','New task…']):
            p.keyboard.press('Escape'); where=['Git','File'][index]
            p.locator('.menubar > * > button, .menubar > button',has_text=re.compile(f'^{re.escape(say(code,where))}$')).first.click(); p.locator('.menubar .menu button',has_text=say(code,window)).first.click(); p.wait_for_timeout(400); cut=p.evaluate(CUT); p.screenshot(path=OUT/f'language-{code}-{["commit","task"][index]}.png'); check(f'{name}: {window} is whole', not cut, cut[:6])
        p.keyboard.press('Escape'); p.wait_for_timeout(200)
    kept=next(k for k in c.cookies() if k['name']=='banco_language'); check('the choice outlives the browser', kept['expires']>time.time()+300*86400)
    # On a phone the language can still be changed.
    p.set_viewport_size({'width':375,'height':812}); p.reload(); p.locator('.gear').wait_for(state='attached'); p.wait_for_timeout(400); gear=p.locator('.gear summary').bounding_box(); check('on a phone the menu is seen without scrolling', gear['x']>=0 and gear['x']+gear['width']<=375, gear); p.click('.gear summary'); field=p.locator('#language'); box=field.bounding_box(); check('on a phone the language is within reach', bool(box) and box['x']>=0 and box['x']+box['width']<=375 and box['y']+box['height']<=812, box)
    check('no error in the page', not errors, errors); b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
