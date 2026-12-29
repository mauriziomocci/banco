"""Whose the two versions of a conflict are, in what git can stop halfway besides a merge of branches."""
import os, pathlib, shutil, subprocess, sys
from playwright.sync_api import sync_playwright, expect
R=pathlib.Path('/tmp/versionsdemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); shutil.rmtree(R,ignore_errors=True); R.mkdir()
def g(*a, ok=True): return subprocess.run(['git',*a],cwd=R,text=True,capture_output=True,check=ok).stdout.strip()
F=R/'prices.txt'; BASE=['first','a','b','c','d','e','last']
def put(message, **lines): F.write_text('\n'.join(text for n,old in enumerate(BASE) if (text:=lines.get(f'l{n}',old)) is not None)+'\n'); g('commit','-qam',message)
g('init','-q','-b','main'); g('config','user.name','Dev'); g('config','user.email','dev@example.com'); F.write_text('\n'.join(BASE)+'\n'); g('add','-A'); g('commit','-qm','chore: start')
g('switch','-qc','other'); put('feat: other', l0='other first', l6='other last'); there=g('rev-parse','HEAD'); g('switch','-q','main'); put('feat: mine', l0='my first', l6=None); start=g('rev-parse','HEAD')
failed=[]
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.on('pageerror',lambda e: check('no error in the page',False,str(e))); p.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}]); p.set_default_timeout(12000); expect.set_options(timeout=12000)
    p.goto('http://localhost:8799/'); p.click('text=Crea un account'); p.fill('#username','versions'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.talk .start').wait_for()
    band=p.locator('.unfinished'); bars=p.locator('.conflict-bar:visible'); row=band.locator('li',has_text='prices.txt'); look=lambda: p.evaluate("window.dispatchEvent(new Event('focus'))")
    def stop(*command): g(*command,ok=False); look(); expect(row).to_contain_text('da risolvere'); row.locator('button').click(); bars.first.wait_for(); p.wait_for_timeout(300)
    def back(*command): g(*command); look(); expect(band).to_have_count(0); p.locator('.file-tabs .on .icon').first.click(); expect(bars).to_have_count(0)
    whose=lambda ours,theirs: check(f'{ours} | {theirs}', ours in bars.nth(0).inner_text() and theirs in bars.nth(1).inner_text(), bars.all_inner_texts())
    # What pull does: the other side has the name of a commit.
    stop('merge',there); whose('main','main sul remoto'); check('a conflict on the first line is the first to be shown', p.evaluate("document.activeElement.closest('.conflict-bar')?.dataset.line")=='1', p.evaluate("document.activeElement.closest('.conflict-bar')?.dataset.line"))
    # A side without lines: choosing it leaves none, and the end of the file as it was.
    use=lambda name: bars.get_by_role('button',name=name,exact=True); use('Usa la versione di main').first.click(); expect(bars.first).not_to_contain_text('di 2')
    # From the choice to the next answer of the server, nobody says that git left one version only.
    held=[]; p.route('**/api/tasks/*/',held.append); use('Usa la versione di main').first.click(); expect(bars).to_have_count(0); p.wait_for_timeout(300); told=p.locator('.notice.waits:not(.unfinished):visible'); check('after the last choice no other question', told.count()==0, told.all_inner_texts()); p.unroute('**/api/tasks/*/',held.append)
    expect(row).not_to_contain_text('da risolvere'); check('no line is left of the conflict', F.read_text()=='my first\na\nb\nc\nd\ne\n', F.read_text()); back('merge','--abort')
    put('feat: again', l0='mine again', l6=None); stop('revert','--no-edit',start); whose("Com'è adesso",'Prima di “feat: mine”'); back('revert','--abort')
    F.write_text(F.read_text().replace('mine again','put aside')); g('stash'); put('feat: more', l0='mine once more', l6=None); stop('stash','pop'); whose('Nella cartella','Dallo stash'); back('reset','-q','--hard')
    # Nothing is under way for git here either, and the other text comes from a branch.
    stop('merge','--squash','other'); whose('Nella cartella','other'); check('no stash is named without one', 'stash' not in band.inner_text().lower(), band.inner_text()); band.get_by_role('button',name="Risolvi con l'agente").click(); told=p.locator('.composer textarea').input_value(); check('the agent is told of no operation', 'conflitti in prices.txt' in told and 'merge' not in told.lower().split('\n')[0], told[:80]); p.locator('.composer textarea').fill(''); back('reset','-q','--hard')
    g('switch','-qc','topic','main~2'); put('feat: topic', l0='topic first'); look(); expect(p.locator('.status .branch')).to_contain_text('topic'); stop('cherry-pick',there); whose('Già nel branch','feat: other'); back('cherry-pick','--abort')
    b.close()
print('failed:',failed); sys.exit(1 if failed else 0)
