"""What a window saves when another one has changed the same thing since it was opened. Run after reset.sh."""
from playwright.sync_api import sync_playwright, expect
failed=[]
def check(name, ok): print('ok  ' if ok else 'FAIL',name); ok or failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_context(viewport={'width':1440,'height':900},locale='it-IT').new_page(); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(10000); expect.set_options(timeout=10000)
    p.on('pageerror',lambda e:check(f'no error in the page: {e}',False))
    p.goto('http://localhost:8799/'); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path','/tmp/banco-e2e/ticketing-api'); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi')
    p.locator('.tree [role=treeitem]',has_text='manage.py').wait_for()
    p.click('.gear summary'); p.click('text=Impostazioni del progetto'); expect(p.locator('#p-notes')).to_be_visible()
    # Another window changes the same project while this one is open: one field this window shows, and one it does not.
    head={'X-CSRFToken':next(x['value'] for x in p.context.cookies() if x['name']=='banco_csrf')}
    project=f"http://localhost:8799/api/projects/{p.request.get('http://localhost:8799/api/projects/').json()[0]['id']}/"
    other={'setup_command':'make setup','run_configs':[{'name':'Altra','type':'python','command':'manage.py check','interpreter':''}]}
    check('the other window saves',p.request.patch(project,data=other,headers=head).ok)
    p.fill('#p-notes','Scrivi le prove prima.'); p.fill('#p-checks','make test\nruff check .')
    p.locator('dialog[open] button.primary').click(); expect(p.locator('dialog[open]')).to_have_count(0)
    saved=p.request.get(project).json()
    check('what was changed here is saved', saved['instructions']=='Scrivi le prove prima.' and saved['checks']==['make test','ruff check .'])
    check(f"what another window changed stays ({saved['setup_command']!r})", saved['setup_command']=='make setup')
    check('also what this window does not show', [c['name'] for c in saved['run_configs']]==['Altra'])
    # An empty line among the checks, as with Enter after the last one, is not a check.
    p.reload(); p.locator('.tree [role=treeitem]',has_text='manage.py').wait_for(); p.click('.gear summary'); p.click('text=Impostazioni del progetto'); p.fill('#p-checks','make test\n\nruff format .\n')
    p.locator('dialog[open] button.primary').click(); p.wait_for_timeout(1500); got=p.request.get(project).json()['checks']
    check(f'a blank line is not a check ({got})', got==['make test','ruff format .'] and p.locator('#p-checks').count()==0)
    # The run configurations are one list: what was done here goes on top of the list as it is now.
    api=project; run=lambda name,command: {'name':name,'type':'python','command':command,'interpreter':''}
    p.request.patch(api,data={'run_configs':[run('Server','manage.py runserver'),run('Vecchia','manage.py check')]},headers=head); p.reload(); p.locator('.tree [role=treeitem]',has_text='manage.py').wait_for()
    p.select_option('#run-config','\n'); expect(p.locator('#c-command')).to_have_value('manage.py runserver')
    p.request.patch(api,data={'run_configs':[run('Server','manage.py runserver'),run('Vecchia','manage.py check'),run('Altra','manage.py shell')]},headers=head)
    p.fill('#c-command','manage.py runserver 8011'); p.locator('dialog[open] .list button',has_text='Vecchia').click(); p.locator('dialog[open]').get_by_role('button',name='Elimina').click()
    p.locator('dialog[open]').get_by_role('button',name='Aggiungi').click(); p.fill('#c-name','Nuova qui'); p.fill('#c-command','manage.py migrate')
    p.locator('dialog[open] button.primary').click(); expect(p.locator('dialog[open]')).to_have_count(0)
    got=[(c['name'],c['command']) for c in p.request.get(api).json()['run_configs']]
    check(f'the lists are put together ({got})', got==[('Server','manage.py runserver 8011'),('Altra','manage.py shell'),('Nuova qui','manage.py migrate')])
    # A model connection, as the settings of the project: and a key goes with the address that was read.
    base='http://localhost:8799/api/providers/'
    model=p.request.post(base,data={'name':'Prova','kind':'openai','base_url':'http://localhost:1111/v1','model':'m'},headers=head).json(); one=f"{base}{model['id']}/"
    p.reload(); p.locator('.tree [role=treeitem]',has_text='manage.py').wait_for()
    def edit():
        p.click('.gear summary'); p.click('.gear >> text=Modelli'); p.locator('dialog li',has_text='Prova').get_by_role('button',name='Modifica').click(); expect(p.locator('#provider-name')).to_have_value('Prova')
    def saved():
        p.locator('dialog[open] form button.primary').click(); expect(p.locator('#provider-name')).to_have_count(0); return p.request.get(one).json()
    edit(); p.request.patch(one,data={'base_url':'http://localhost:2222/v1'},headers=head); p.fill('#provider-model','n'); got=saved()
    check(f"an address moved elsewhere stays ({got['base_url']})", got['base_url']=='http://localhost:2222/v1' and got['model']=='n')
    p.keyboard.press('Escape'); p.reload(); p.locator('.tree [role=treeitem]',has_text='manage.py').wait_for()
    edit(); p.request.patch(one,data={'base_url':'http://localhost:3333/v1'},headers=head); p.fill('#provider-key','secret-key'); got=saved()
    check(f"a key goes with the address that was on screen ({got['base_url']})", got['base_url']=='http://localhost:2222/v1' and got['has_key'])
    b.close()
print('failed:',failed)
