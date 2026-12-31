"""A file that may not be read does not close the project, and the changes name it. Run after reset.sh."""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright, expect
SAMPLE=Path('/tmp/banco-e2e/ticketing-api'); OUT=Path(os.environ.get('E2E_OUT','.')); failed=[]
def check(name, ok): print('ok  ' if ok else 'FAIL',name); ok or failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_context(viewport={'width':1440,'height':900},locale='it-IT').new_page(); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(10000); expect.set_options(timeout=10000)
    p.on('pageerror',lambda e:check(f'no error in the page: {e}',False))
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(SAMPLE)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi')
    module=p.locator('.tree [role=treeitem]',has_text='manage.py'); module.wait_for()
    # As the data a container writes as root in the folder of the project.
    dump=SAMPLE/'dump.bin'; dump.write_text('x'); dump.chmod(0)
    try:
        p.reload()
        expect(module).to_be_visible(); check('the project opens', True)
        p.locator('.stripe [title^="Commit"]').click()
        said=p.locator('.changes [role=alert]'); expect(said).to_contain_text('dump.bin'); check(f'the changes name the file ({said.inner_text()})', 'gitignore' in said.inner_text())
        check('and do not say that there are none', p.locator('.changes .empty').count()==0)
        check('in the colour of an error', said.evaluate('e => getComputedStyle(e).backgroundColor')!='rgba(0, 0, 0, 0)')
        p.screenshot(path=OUT/'unreadable.png')
    finally:
        dump.chmod(0o644); dump.unlink()
    b.close()
print('failed:',failed)
