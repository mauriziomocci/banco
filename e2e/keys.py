"""Every shortcut that Banco shows exists on the keyboard of who reads it."""
import re
from playwright.sync_api import sync_playwright
failed=[]
def check(name, ok, detail=''):
    print(('ok   ' if ok else 'FAIL ')+name, '' if ok else detail)
    if not ok: failed.append(name)
SHOWN="""() => [...document.querySelectorAll('kbd, [title], [placeholder]')].flatMap((e) => [e.tagName === 'KBD' ? e.innerText : '', e.title, e.placeholder || '']).filter(Boolean).join('\\n')"""
with sync_playwright() as pw:
    b=pw.chromium.launch()
    def look(platform, first=False):
        """What one platform shows: icons, page, every menu, the menu of the editor and the list of shortcuts."""
        p=b.new_page(viewport={'width':1600,'height':1000}); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.add_init_script(f"Object.defineProperty(navigator,'platform',{{get:()=>'{platform}'}})")
        p.goto('http://localhost:8799/')
        p.locator('#username').wait_for(); p.fill('#username','dev'); p.fill('#password','correct-horse-9')
        p.click('.primary'); p.locator('.welcome button').first.click()
        if first: p.click('dialog summary'); p.fill('#path','/tmp/banco-e2e/ticketing-api'); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi')
        p.locator('.talk .start').wait_for(); seen=[p.evaluate(SHOWN)]
        # As in the first instants of the page: one Shift alone is not two, neither the first key nor after another one.
        def alone(): p.evaluate("()=>{const key=new KeyboardEvent('keydown',{key:'Shift',bubbles:true}); Object.defineProperty(key,'timeStamp',{value:100}); document.body.dispatchEvent(key)}"); p.wait_for_timeout(150); return p.locator('dialog[open]').count()==0
        single=[alone()]; p.keyboard.press('Escape'); p.keyboard.press('Escape'); single.append(alone()); p.keyboard.press('Escape')
        for n in range(p.locator('.menubar [data-menu]').count()):
            p.locator(f'[data-menu="{n}"]').click(); seen.append(p.evaluate(SHOWN)); p.keyboard.press('Escape')
        p.click('.menubar >> text=Aiuto'); p.click('.menubar .menu >> text=Scorciatoie'); p.wait_for_timeout(200); seen.append(p.locator('dialog').inner_text()); p.locator('dialog header button').click()
        p.keyboard.press('Shift'); p.keyboard.press('Shift'); p.fill('#quick','nessun-file-si-chiama-cosi'); p.wait_for_timeout(150); empty=p.locator('dialog .empty').count()
        p.locator('dialog .empty button').click(); p.wait_for_timeout(300); searched=p.input_value('#search')
        p.close(); return '\n'.join(seen), (empty, searched), single
    linux, empty, single=look('Linux x86_64', first=True); mac=look('MacIntel')[0]
    wrong=sorted({line for line in linux.splitlines() if re.search('[⌘⌥⇧⌃↩]|Cmd|Maiusc',line)})
    check('one Shift as soon as the page is there opens nothing', single[0]); check('nor after another key', single[1])
    check('Linux shows no key of a Mac', not wrong, wrong[:12]); check('Linux shows its own', 'Ctrl+Shift+F' in linux and 'Alt+F12' in linux, '')
    check('a Mac shows its symbols', '⇧⌘F' in mac and 'Ctrl+' not in mac, sorted({l for l in mac.splitlines() if 'Ctrl+' in l})[:5])
    check('a search that finds no file says so and goes on in the files', empty==(1,'nessun-file-si-chiama-cosi'))
print('failed:',failed)
