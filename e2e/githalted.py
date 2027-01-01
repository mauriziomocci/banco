"""A merge, a cherry-pick or a revert that stopped, and the commands of git where the column has no room: while git works, and after a refusal."""
import os, pathlib, re, shutil, subprocess
from playwright.sync_api import sync_playwright, expect
R=pathlib.Path('/tmp/githalteddemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); URL='http://localhost:8799/'; failed=[]; broken=[]
for old in (R,pathlib.Path(f'{R}.git'),pathlib.Path(f'{R}-ada')): shutil.rmtree(old,ignore_errors=True)
R.mkdir()
# Asked many times while Banco works: without this, `git status` takes the lock of the index and Banco is refused.
os.environ['GIT_OPTIONAL_LOCKS']='0'
def g(*a, cwd=R, ok=True): return subprocess.run(['git',*a],cwd=cwd,text=True,capture_output=True,check=ok).stdout.strip()
def commit(message, cwd=R, **files):
    for name,text in files.items(): (cwd/name.replace('_','.')).write_text(text)
    g('add','-A',cwd=cwd); g('commit','-qm',message,cwd=cwd); return g('rev-parse','HEAD',cwd=cwd)
def me(cwd, name): g('config','user.name',name,cwd=cwd); g('config','user.email','dev@example.com',cwd=cwd)
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
g('init','-q','-b','main'); me(R,'Dev One'); commit('feat: basket',plain_txt='one\n')
g('init','-q','--bare','-b','main',f'{R}.git'); g('remote','add','origin',f'{R}.git'); g('push','-qu','origin','main'); A=pathlib.Path(f'{R}-ada'); g('clone','-q',f'{R}.git',str(A)); me(A,'Ada')
g('switch','-qc','feature/coupons'); clash=commit('feat: coupons',plain_txt='coupons\n'); g('switch','-q','main'); second=commit('feat: two',plain_txt='two\n'); mine=commit('feat: three',plain_txt='three\n')
# What to start, and the file git keeps while it is not finished.
HALTED={'merge':(('merge','feature/coupons'),'MERGE_HEAD'),'cherry-pick':(('cherry-pick',clash),'CHERRY_PICK_HEAD'),'revert':(('revert','--no-edit',second),'REVERT_HEAD')}
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':URL}]); p.set_default_timeout(10000); expect.set_options(timeout=10000); p.on('pageerror',lambda e:broken.append(str(e)))
    def within(ok, seconds=10):
        for _ in range(seconds*10):
            if ok(): return True
            p.wait_for_timeout(100)
        return False
    p.goto(URL); p.click('text=Crea un account'); p.fill('#username','halted'); p.fill('#password','correct-horse-9'); p.fill('#password-again','correct-horse-9'); p.click('.primary')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.tree [role=treeitem]').first.wait_for(); p.locator('.stripe [aria-label^="Git"]').click(); p.locator('.log-rows .subject').first.wait_for()
    under=p.locator('.under'); box=p.locator('dialog'); band=p.locator('.unfinished'); quiet=lambda: within(lambda: not p.locator('.pulse').count()); said=lambda: ' '.join(p.locator('.notice, [role=alert]').all_inner_texts())
    def reopen(): p.reload(); p.locator('.log-rows .subject').first.wait_for(); quiet()
    held=[]
    def hold(): held.clear(); p.route(re.compile(r'/tasks/\d+/(git|push)/$'),lambda route: held.append(route) if route.request.method=='POST' else route.continue_())
    def refuse(): [route.fulfill(status=409,json={'detail':'git ha detto di no'}) for route in held]; held.clear()
    # The same two buttons for the three of them: one at a time, a refusal changes nothing, then each does what it says.
    def halt(name):
        g(*HALTED[name][0],ok=False); (R/'plain.txt').write_text('solved\n'); g('add','-A'); reopen(); band.get_by_role('button',name=f'Continua {name}').wait_for()
    for name,(_,mark) in HALTED.items():
        g('reset','-q','--hard',mine); halt(name); kept=lambda: (R/'.git'/mark).exists() and g('rev-parse','HEAD')==mine and (R/'plain.txt').read_text()=='solved\n'; ready=lambda: band.locator('button:not(.link):enabled').all_inner_texts(); both=ready(); check(f'{name}: it can go on or be given up', both==[f'Annulla {name}…',f'Continua {name}'], both)
        go_on=lambda: band.get_by_role('button',name=f'Continua {name}').click(); give_up=lambda: (band.get_by_role('button',name=f'Annulla {name}').click(),box.get_by_role('button',name=f'Annulla {name}').click()); hold()
        for what,start in (('given up',give_up),('going on',go_on)):
            start(); check(f'{name}, {what}: while git works nothing else starts', within(lambda: len(held)==1 and ready()==[]), (len(held),ready())); refuse(); check(f'{name}, {what}: a refusal is told and changes nothing', within(lambda: 'git ha detto di no' in said() and ready()==both) and kept(), (said(),ready())); reopen()
        p.unroute_all(); go_on(); check(f'{name}: going on makes the commit', within(lambda: not band.count() and not (R/'.git'/mark).exists()) and g('rev-parse','HEAD^1')==mine and not g('status','--porcelain'), g('log','--oneline','-3'))
        g('reset','-q','--hard',mine); halt(name); give_up(); check(f'{name}: given up, all is as before', within(lambda: not band.count() and not (R/'.git'/mark).exists()) and g('rev-parse','HEAD')==mine and not g('status','--porcelain'), g('status','--short')); g('reset','-q','--hard',mine)
    # Where the column has no room, the commands are above the history and in the window of the branches: other buttons, the same rules.
    commit('feat: news from Ada',cwd=A,ada_txt='News.\n'); g('push','-q',cwd=A); g('fetch','-q'); reopen(); p.set_viewport_size({'width':375,'height':800}); under.is_visible() or p.locator('.stripe [aria-label^="Git"]').click(); tools=under.locator('.window-tools'); tools.locator('#log-ref').wait_for(); hide=p.locator('[aria-label="Nascondi Conversazione"]'); hide.count() and hide.first.is_visible() and hide.first.click()
    same=lambda: (g('rev-parse','HEAD','origin/main','feature/coupons'),g('status','--porcelain'),g('branch','--show-current'))==before; before=(g('rev-parse','HEAD','origin/main','feature/coupons'),'','main')
    def each(where, buttons, ways):
        """Every command of a place, held and then refused."""
        enabled=lambda: [x.inner_text() for x in buttons().all() if x.is_enabled()]; all_=enabled(); check(f'{where}: the commands', all(any(x.startswith(name) for x in all_) for name in ways), all_)
        for name,yes in ways.items():
            buttons().filter(has_text=re.compile('^'+re.escape(name))).first.click(); yes and p.locator('dialog').last.get_by_role('button',name=yes,exact=True).last.click()
            check(f'{where}, {name}: while git works no other starts', within(lambda: len(held)==1 and enabled()==[]), (len(held),enabled())); refuse(); check(f'{where}, {name}: a refusal is told and changes nothing', within(lambda: 'git ha detto di no' in said() and enabled()==all_) and same(), (said()[:120],enabled()))
    tools.locator('#log-ref').select_option('feature/coupons'); tools.get_by_role('button',name='Passa a feature/coupons').wait_for(); quiet(); p.screenshot(path=OUT/'githalted-375.png'); hold()
    each('375, above the history',lambda: tools.locator('button').filter(has_text=re.compile('^(Fetch|Pull|Push|Passa a)')),dict.fromkeys(('Fetch','Pull con merge','Pull con rebase','Push','Passa a feature/coupons')))
    p.locator('.status .branch').click(); box.locator('.branches button.name',has_text='feature/coupons').first.click(); box.get_by_role('button',name='Unisci in main').wait_for(); p.screenshot(path=OUT/'githalted-dialog-375.png')
    each('375, the window of the branches',lambda: box.first.locator('.row button').filter(has_text=re.compile('^(Fetch|Pull|Push|Passa a|Nuovo branch|Unisci|Rebase|Elimina)')),{'Fetch':'','Pull con merge':'','Pull con rebase':'','Push':'','Passa a feature/coupons':'','Unisci in main':'','Rebase di main su questo':'Rebase','Elimina':''})
    p.unroute_all(); b.close()
check('no error in the page', not broken, broken)
print('failed:',failed)
