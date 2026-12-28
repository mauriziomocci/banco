"""What is done from the window of git: the history follows every action, the arrows, one commit and its actions, the stash."""
import os, pathlib, shutil, subprocess
from playwright.sync_api import sync_playwright, expect
R=pathlib.Path('/tmp/gitactionsdemo'); OUT=pathlib.Path(os.environ.get('E2E_OUT','/tmp')); URL='http://localhost:8799/'; failed=[]; broken=[]
for old in (R,pathlib.Path(f'{R}.git'),pathlib.Path(f'{R}-ada')): shutil.rmtree(old,ignore_errors=True)
R.mkdir()
# Asked many times while Banco works: without this, `git status` takes the lock of the index and Banco is refused.
os.environ['GIT_OPTIONAL_LOCKS']='0'
def g(*a, cwd=R): return subprocess.run(['git',*a],cwd=cwd,text=True,capture_output=True,check=True).stdout.strip()
def commit(message, cwd=R, **files):
    for name,text in files.items(): (cwd/name.replace('_','.')).write_text(text)
    g('add','-A',cwd=cwd); g('commit','-qm',message,cwd=cwd); return g('rev-parse','HEAD',cwd=cwd)
def me(cwd, name): g('config','user.name',name,cwd=cwd); g('config','user.email','dev@example.com',cwd=cwd)
def check(name, ok, seen=''):
    print(('ok   ' if ok else 'FAIL ')+name+(f' ({seen})' if seen!='' else ''))
    if not ok: failed.append(name)
g('init','-q','-b','main'); me(R,'Dev One'); first=commit('feat: basket',basket_py='def total(lines):\n    return sum(lines)\n',plain_txt='Plain.\n')
g('init','-q','--bare','-b','main',f'{R}.git'); g('remote','add','origin',f'{R}.git'); g('push','-qu','origin','main')
g('switch','-qc','feature/coupons'); coupon=commit('feat: coupons',coupons_py='RATE = 10\n'); clash=commit('feat: coupons on the total',basket_py='def total(lines, coupon=0):\n    return sum(lines) - coupon\n')
g('switch','-q','main'); rounded=commit('fix: round the total',basket_py='def total(lines):\n    return round(sum(lines), 2)\n'); notes=commit('docs: notes',notes_md='# Notes\n')
A=pathlib.Path(f'{R}-ada'); g('clone','-q',f'{R}.git',str(A)); me(A,'Ada')
with sync_playwright() as pw:
    b=pw.chromium.launch(); p=b.new_page(viewport={'width':1440,'height':900}); p.context.add_cookies([{'name':'banco_language','value':'it','url':URL}]); p.set_default_timeout(10000); expect.set_options(timeout=10000); p.on('pageerror',lambda e:broken.append(str(e)))
    def within(ok, seconds=10):
        for _ in range(seconds*10):
            if ok(): return True
            p.wait_for_timeout(100)
        return False
    p.goto(URL); p.fill('#username','dev'); p.fill('#password','correct-horse-9'); p.click('text=Entra')
    p.locator('.welcome button').click(); p.click('dialog summary'); p.fill('#path',str(R)); p.locator('dialog form button').click(); p.click('text=Mi fido, aggiungi'); p.locator('.tree [role=treeitem]').first.wait_for()
    under=p.locator('.under'); rows=p.locator('.log-rows button[data-row]'); column=p.locator('.branch-column'); detail=p.locator('.log-detail'); menu=p.locator('.menu[role=menu]'); box=p.locator('dialog')
    branch=lambda name: column.locator('li',has_text=name); titles=lambda: p.locator('.log-rows .subject').all_inner_texts(); has=lambda text: any(text in x for x in titles()); chosen=lambda where: p.locator(f'{where} [aria-current]')
    def reopen(): p.reload(); p.locator('.log-rows .subject').first.wait_for()
    p.locator('.stripe [aria-label^="Git"]').click(); p.locator('.log-rows .subject').first.wait_for(); branch('feature/coupons').wait_for()
    # The history follows what was done, without asking for it again.
    commit('feat: from Ada',cwd=A,ada_txt='Ada.\n'); g('push','-q',cwd=A); under.get_by_role('button',name='Fetch').click(); check('after Fetch the history has what came', within(lambda: has('from Ada')), titles())
    commit('feat: more from Ada',cwd=A,ada_txt='Ada, again.\n'); g('push','-q',cwd=A); p.locator('.status .branch').click(); box.get_by_role('button',name='Fetch').click(); within(lambda: not box.locator('.pulse').count()); p.keyboard.press('Escape'); expect(box).to_have_count(0); check('also from the window of the branches', within(lambda: has('more from Ada')), titles())
    # The arrows.
    below=titles()[next(n for n,x in enumerate(titles()) if 'docs: notes' in x)+1].split('\n')[-1]; under.locator('.log-rows .subject',has_text='docs: notes').click(); detail.locator('h3').wait_for(); p.keyboard.press('ArrowDown'); check('down goes to the next commit', within(lambda: detail.locator('h3').inner_text()==below), detail.locator('h3').inner_text()); p.keyboard.press('ArrowUp'); check('up goes back', within(lambda: 'docs: notes' in detail.locator('h3').inner_text())); check('the keyboard stays on the chosen one', p.evaluate("document.activeElement.hasAttribute('aria-current')"))
    p.keyboard.press('End'); check('End goes to the last', within(lambda: 'feat: basket' in detail.locator('h3').inner_text()), detail.locator('h3').inner_text()); check('one stop of Tab for the whole list', p.evaluate("[...document.querySelectorAll('.log-rows button')].filter((e) => e.tabIndex === 0).length")==1)
    names=column.locator('.name span').all_inner_texts(); column.locator('.name',has_text='Tutti i branch').click(); p.keyboard.press('ArrowDown'); p.keyboard.press('ArrowDown'); check('and the same between the branches', within(lambda: names[2] in chosen('.branch-column').first.inner_text()), chosen('.branch-column').all_inner_texts()); check('without moving there', g('branch','--show-current')=='main'); column.locator('.name',has_text='Tutti i branch').click()
    # What is not committed yet is the first row, and leads to the window of the commit.
    mine=p.locator('.log-rows .mine button'); check('nothing to commit, no row', mine.count()==0)
    (R/'plain.txt').write_text('Mine.\n'); (R/'new.txt').write_text('New.\n'); reopen(); check('what is not committed comes first', within(lambda: mine.count()==1) and mine.inner_text()=='Modifiche non committate (2)' and 'committate' in p.locator('.log-rows li').first.inner_text(), mine.all_inner_texts())
    if mine.count():
        p.screenshot(path=OUT/'gitactions-uncommitted.png'); branch('feature/coupons').locator('.name').click(); check('not in the history of another branch', within(lambda: mine.count()==0)); column.locator('.name',has_text='Tutti i branch').click(); mine.click(); expect(p.locator('#commit')).to_be_visible(); check('it opens the window of the commit', p.locator('.changes').count()==1); p.keyboard.press('ControlOrMeta+9'); within(column.count)
        if not column.count(): p.keyboard.press('ControlOrMeta+9'); column.wait_for()
    g('checkout','-q','--','plain.txt'); (R/'new.txt').unlink(); reopen()
    # One commit: the right click says what the detail says, and a label leads to its branch.
    line=lambda text: p.locator('.log-rows li',has_text=text).first
    # What is read may come late: here, the addresses that sessionStorage.slow says.
    p.add_init_script("const swift = fetch; window.fetch = async (...asked) => { const answer = await swift(...asked); if (sessionStorage.slow && !asked[1]?.body && new RegExp(sessionStorage.slow).test(asked[0])) await new Promise((done) => setTimeout(done, 900)); return answer; }"); slow=lambda what='': p.evaluate('(what) => { sessionStorage.slow = what; }',what)
    # A menu asked before the branches are read opens whole: a command that came later would move the others under the mouse.
    slow('/git/$'); reopen(); line('feat: coupons on the total').locator('button').click(button='right'); menu.wait_for(); early=menu.get_by_role('menuitem').all_inner_texts(); p.wait_for_timeout(1000); same=menu.get_by_role('menuitem').all_inner_texts(); check('a menu opens whole and stays as it is', 'Passa a feature/coupons' in early and same==early, (early,same)); p.keyboard.press('Escape'); slow(); reopen()
    line('feat: coupons on the total').locator('button').click(button='right'); menu.wait_for(); items=menu.get_by_role('menuitem').all_inner_texts(); check('the menu of a commit', items==['Copia hash','Nuovo branch da qui','Passa a feature/coupons','Cherry-pick','Revert'], items); p.keyboard.press('Escape'); act=detail.get_by_role('button',name='Azioni'); act.focus(); p.keyboard.press('Enter'); menu.wait_for(); same=menu.get_by_role('menuitem').all_inner_texts(); check('the same in its detail', same==items, same); p.keyboard.press('Escape'); check('and the keyboard goes back to its button', act.evaluate('e => e === document.activeElement')); line('feat: coupons on the total').locator('button').click(button='right')
    if items:
        p.screenshot(path=OUT/'gitactions-menu.png'); menu.get_by_text('Passa a feature/coupons').click(); check('to the branch of the label', within(lambda: g('branch','--show-current')=='feature/coupons')); within(lambda: not column.locator('.pulse').count()); g('switch','-q','main'); reopen()
        line('fix: round the total').locator('button').click(button='right'); menu.get_by_text('Nuovo branch da qui').click(); box.locator('code',has_text=rounded[:10]).wait_for(); p.fill('#new-branch','from-here'); p.keyboard.press('Enter'); check('a branch from a commit', within(lambda: 'from-here' in g('branch')) and g('rev-parse','from-here')==rounded); expect(box).to_have_count(0); within(lambda: not column.locator('.pulse').count()); g('switch','-q','main'); g('branch','-D','from-here'); reopen()
        # What is already here brings nothing, and leaves nothing halfway.
        line('fix: round the total').locator('button').click(button='right'); menu.get_by_text('Cherry-pick').click(); box.get_by_role('button',name='Cherry-pick').click(); p.locator('.notice.bad').first.wait_for(); check('a commit that is already here is told', 'già' in p.locator('.notice.bad').first.inner_text(), p.locator('.notice.bad').first.inner_text()); check('and nothing is left halfway', not (R/'.git/CHERRY_PICK_HEAD').exists() and p.locator('.unfinished').count()==0)
        if (R/'.git/CHERRY_PICK_HEAD').exists(): g('cherry-pick','--abort')
        reopen(); line('feat: coupons on the total').locator('button').click(button='right'); menu.get_by_text('Cherry-pick').click(); check('it is asked first', box.count()==1 and g('rev-parse','HEAD')==notes); box.get_by_role('button',name='Cherry-pick').click(); band=p.locator('.unfinished'); band.wait_for(); check('a conflict comes to the band', 'Cherry-pick in corso' in band.inner_text() and 'basket.py' in band.inner_text(), band.inner_text()); p.wait_for_timeout(300); check('no commit is told where there is none', 'Commit creato' not in p.locator('body').inner_text(), p.locator('.notice').all_inner_texts()); p.screenshot(path=OUT/'gitactions-conflict.png')
        band.get_by_role('button',name='Annulla cherry-pick').click(); box.get_by_role('button',name='Annulla cherry-pick').click(); expect(band).to_have_count(0); check('and can be given up', g('rev-parse','HEAD')==notes and not g('status','--porcelain'))
        reopen(); line('docs: notes').locator('button').click(button='right'); menu.get_by_text('Revert').click(); box.get_by_role('button',name='Crea il revert').click(); check('a revert is a new commit', within(lambda: g('log','-1','--format=%s').startswith('Revert')) and has('docs: notes')); expect(box).to_have_count(0); check('and it is told', within(lambda: 'Commit creato' in p.locator('body').inner_text())); g('reset','-q','--hard',notes)
        commit('fix: other notes',notes_md='# Notes\n\nOther.\n'); reopen(); line('docs: notes').locator('button').click(button='right'); menu.get_by_text('Revert').click(); box.get_by_role('button',name='Crea il revert').click(); band.wait_for(); p.wait_for_timeout(300); check('nor for a revert that stops', 'Revert in corso' in band.inner_text() and 'Commit creato' not in p.locator('body').inner_text(), p.locator('.notice').all_inner_texts()); g('revert','--abort'); g('reset','-q','--hard',notes); reopen()
    # A commit is found by its hash too, on whatever branch it is.
    column.locator('.name',has_text='main').first.click(); p.fill('#log-text',clash[:8]); p.keyboard.press('Enter'); check('a commit is found by its hash', within(lambda: [x.split('\n')[-1] for x in titles()]==['feat: coupons on the total']), titles()); p.fill('#log-text','round'); p.keyboard.press('Enter'); check('and by its message', within(lambda: titles()==['fix: round the total']), titles()); p.fill('#log-text',''); p.keyboard.press('Enter'); column.locator('.name',has_text='Tutti i branch').click(); within(lambda: has('from Ada'))
    # Many branches: a filter, that few do not need.
    few=[f'few-{n}' for n in range(12-column.locator('li [data-row]').count()+1)]
    for name in few: g('branch',name)
    reopen(); check('twelve branches, no filter', within(lambda: column.locator('li [data-row]').count()==13) and column.locator('input').count()==0, column.locator('li [data-row]').count()); g('branch','one-more'); reopen(); check('one more, and there is', within(lambda: column.locator('input').count()==1)); g('branch','-D','one-more',*few); many=[f'team/part-{n}' for n in range(14)]
    for name in many: g('branch',name)
    reopen(); check('many branches have a filter', within(lambda: column.locator('input').count()==1))
    if column.locator('input').count():
        field,around=column.locator('input').bounding_box(),column.bounding_box(); check('the filter stays in its column', field['x']>=around['x'] and field['x']+field['width']<=around['x']+around['width'], (field,around))
        column.locator('input').fill('PART-1'); check('it leaves the ones with that text', within(lambda: sorted(column.locator('li .name span').all_inner_texts())==sorted(['Tutti i branch','team/part-1','team/part-10','team/part-11','team/part-12','team/part-13'])), column.locator('li .name span').all_inner_texts()); p.screenshot(path=OUT/'gitactions-filter.png'); column.locator('input').fill('nothing like it'); check('and says when there is none', 'Nessun branch' in column.inner_text()); column.locator('input').fill('')
    for name in many: g('branch','-D',name)
    reopen()
    start=g('rev-parse','HEAD'); (R/'other.txt').write_text('other\n'); g('add','other.txt'); g('commit','-qm','untracked files on purpose, a commit like any other')
    # A stash says what is in it before it is taken back: the files changed and the new ones, that git keeps apart.
    (R/'plain.txt').write_text('Plain.\nmine\n'); (R/'brand new.txt').write_text('fresh\n'); g('stash','push','-qu','-m','half done'); (R/'plain.txt').write_text('Plain.\nlater\n'); g('stash','push','-qm','no new files'); kept=g('stash','list')
    reopen(); column.get_by_role('button',name='Stash…').click(); stash=lambda text: box.locator('.rows > li',has_text=text); stash('half done').wait_for(); opener=stash('half done').locator('button[aria-expanded]'); check('a stash can be opened', opener.count()==1)
    if opener.count():
        opener.focus(); p.keyboard.press('Enter'); inside=stash('half done').locator('.stashed'); check('it has the changed file and the new one', within(lambda: sorted(inside.locator('summary b').all_inner_texts())==['brand new.txt','plain.txt']), inside.all_inner_texts())
        for path,text in (('plain.txt','+mine'),('brand new.txt','+fresh')): inside.locator('summary',has_text=path).click(); check(f'and what changed in {path}', within(lambda: text in inside.locator('details',has_text=path).inner_text()), inside.locator('details',has_text=path).inner_text())
        p.screenshot(path=OUT/'gitactions-stash.png'); check('looking takes nothing back', g('stash','list')==kept and not (R/'brand new.txt').exists())
        stash('no new files').locator('button[aria-expanded]').click(); other=stash('no new files').locator('.stashed'); check('the other has its own', within(lambda: other.locator('summary b').all_inner_texts()==['plain.txt']) and '+later' in other.inner_text(), other.all_inner_texts()); check('one at a time', inside.count()==0); stash('no new files').locator('button[aria-expanded]').click(); check('a second click closes it', within(lambda: other.count()==0))
        half=g('rev-parse','stash@{1}'); p.route(lambda url: url.endswith(half+'/'),lambda r: r.fulfill(status=409,json={'detail':'git does not answer'})); opener.click(); check('new files that cannot be read are not passed over', within(lambda: stash('half done').get_by_role('alert').all_inner_texts()==['git does not answer']), stash('half done').all_inner_texts()); p.unroute_all()
    p.keyboard.press('Escape'); g('stash','drop','-q'); g('stash','drop','-q'); g('reset','-q','--hard',start); reopen()
    # Where the detail takes the place of the list, the menu of a row does not take the list away.
    p.set_viewport_size({'width':768,'height':1024}); p.wait_for_timeout(300)
    if not under.count(): p.locator('.stripe [aria-label^="Git"]').click()
    rows.nth(1).click(button='right'); menu.wait_for(); p.wait_for_timeout(300); check('small, the menu of a commit leaves the list', rows.nth(1).is_visible()); p.keyboard.press('Escape'); p.set_viewport_size({'width':1440,'height':900})
    # There the arrows only move, Enter opens, and going back finds the row that was read: every commit is in reach of the keyboard.
    focused=lambda: p.evaluate("document.activeElement.closest('.log-rows') ? document.activeElement.querySelector('.subject').innerText.split('\\n').pop() : ''"); p.set_viewport_size({'width':720,'height':900}); p.wait_for_timeout(300)
    if not under.count(): p.locator('.stripe [aria-label^="Git"]').click()
    if detail.locator('.back-to').is_visible(): detail.locator('.back-to').click()
    order=[x.split('\n')[-1] for x in titles()]; rows.first.focus()
    for _ in range(3): p.keyboard.press('ArrowDown')
    check('small, the arrows go past the second commit', rows.first.is_visible() and focused()==order[3], focused())
    if rows.first.is_visible():
        p.keyboard.press('Enter'); check('Enter opens it', within(lambda: detail.locator('h3').is_visible() and detail.locator('h3').inner_text()==order[3])); detail.locator('.back-to').focus(); p.keyboard.press('Enter'); check('going back finds the row that was read', within(lambda: focused()==order[3]), focused())
        p.keyboard.press('ArrowDown'); check('and goes on from there', focused()==order[4], focused()); p.keyboard.press('Shift+Tab'); p.keyboard.press('Tab'); check('Tab comes back to it', focused()==order[4], focused())
    p.set_viewport_size({'width':1440,'height':900})
    # What waits for git waits everywhere, and a count is an arrow only where there is a remote to send to.
    rows.first.click(); detail.locator('.about > .row button').first.wait_for(); held=[]; p.route('**/git/',lambda r: held.append(r) if r.request.method=='POST' else r.continue_()); under.get_by_role('button',name='Fetch').click(); within(lambda: held)
    check('the commands of a commit wait for the one under way', within(lambda: detail.locator('.about > .row button:enabled').count()==0), detail.locator('.about > .row button:enabled').all_inner_texts())
    for route in held: route.continue_()
    p.unroute_all(); check('and come back', within(lambda: detail.locator('.about > .row button:disabled').count()==0))
    g('switch','-q','--detach'); g('commit','-q','--allow-empty','-m','chore: on no branch'); reopen(); state=p.locator('.status .branch'); check('on no branch there is nothing to send', within(lambda: 'HEAD' in state.inner_text()) and '↑' not in state.inner_text(), state.inner_text()); g('switch','-q','main'); reopen()
    # The terminal moves git while the page is open: what is asked and what is refused come from data read at that moment.
    quiet=lambda: within(lambda: column.locator('.pulse').count()==0 and column.locator('li',has_text='feature/coupons').count()==1); alert=under.locator('[role=alert]'); told=p.locator('.notice[role=status]'); head=lambda: g('rev-parse','--abbrev-ref','HEAD')
    quiet(); g('switch','-q','--detach'); g('commit','-q','--allow-empty','-m','chore: from the terminal'); loose=g('rev-parse','HEAD')
    branch('feature/coupons').locator('.name').dblclick(); check('commits made in the terminal are asked about', within(lambda: box.count()==1) and '1 commit' in box.inner_text() and g('rev-parse','HEAD')==loose, (box.all_inner_texts(),head()))
    if box.count(): box.get_by_role('button',name='Chiudi').click()
    g('switch','-q','main'); reopen(); quiet(); g('switch','-q','--detach',loose); branch('feature/coupons').locator('.icon').click(); menu.get_by_text('Nuovo branch da qui').click(); p.fill('#new-branch','elsewhere'); box.get_by_role('button',name='Crea').click()
    check('and by a new branch that starts elsewhere', within(lambda: 'Lasciare i commit' in ' '.join(box.all_inner_texts())) and g('rev-parse','HEAD')==loose, (box.all_inner_texts(),head())); reopen()
    if g('branch','--list','elsewhere'): g('switch','-q','main'); g('branch','-D','elsewhere')
    g('switch','-q','main'); g('push','-q','origin','main:late'); reopen(); quiet(); branch('origin/late').wait_for(); g('branch','--no-track','late','HEAD~1')
    branch('origin/late').locator('.name').dblclick(); check('a namesake made in the terminal is refused', within(lambda: alert.count()==1) and 'late' in alert.inner_text() and head()=='main', (alert.all_inner_texts(),head()))
    g('switch','-q','main'); g('branch','-qu','origin/late','late'); g('reset','-q','--hard','main'); branch('origin/late').first.locator('.name').dblclick(); check('its copy made in the terminal is not made again', within(lambda: head()=='late') and not any('Ho creato' in x for x in told.all_inner_texts()), (told.all_inner_texts(),head()))
    g('switch','-q','main'); g('branch','-D','late'); reopen(); quiet(); p.route(lambda url: url.rstrip('/').split('/')[-2]=='tasks',lambda r: r.fulfill(status=500,body='down') if r.request.method=='GET' else r.continue_())
    branch('feature/coupons').locator('.name').dblclick(); check('without fresh data nothing moves, and it is told', within(lambda: alert.count()==1) and 'non è cambiato niente' in alert.inner_text() and head()=='main', (alert.all_inner_texts(),head())); p.unroute_all(); g('switch','-q','main'); g('push','-q','origin',':late'); reopen()
    # A rebase writes commits again: it is asked, and told at the end. So is what else git does.
    done=lambda: ' '.join(p.locator('[role=status]').all_inner_texts()); here=g('rev-parse','main'); g('switch','-qc','topic','HEAD~1'); mine=commit('feat: topic',topic_txt='Topic.\n'); reopen(); quiet()
    branch('main').first.locator('.icon').click(); menu.get_by_text('Rebase di topic su questo').click(); p.wait_for_timeout(800); check('a rebase is asked first', box.count()==1 and g('rev-parse','HEAD')==mine, box.all_inner_texts())
    if box.count():
        check('it says what changes', 'topic' in box.inner_text() and 'main' in box.inner_text() and 'hash' in box.inner_text(), box.inner_text()); p.screenshot(path=OUT/'gitactions-rebase.png')
        p.keyboard.press('Escape'); expect(box).to_have_count(0); check('without a yes nothing moves', g('rev-parse','HEAD')==mine); branch('main').first.locator('.icon').click(); menu.get_by_text('Rebase di topic su questo').click(); box.get_by_role('button',name='Rebase',exact=True).click()
    check('then it is done', within(lambda: g('rev-parse','HEAD~1')==g('rev-parse','main'))); check('and told', within(lambda: 'Rebase finito' in done()), done()); g('switch','-q','main'); g('merge','-q','--no-edit','topic'); reopen(); quiet()
    branch('topic').locator('.icon').click(); check('Delete stands apart', menu.locator('hr + [role=menuitem], [role=separator] + [role=menuitem]').all_inner_texts()==['Elimina'], menu.inner_html()[-200:]); menu.get_by_text('Elimina').click(); check('a branch deleted is told', within(lambda: 'Branch topic eliminato' in done()) and 'topic' not in g('branch'), done()); g('reset','-q','--hard',here); reopen(); quiet()
    # A tag is what one looks for in a history: it is in sight next to the branch, by its name, and a pointer of the remote is not a branch to count.
    g('tag','v1.0.0'); g('tag','v1.1.0'); g('push','-q','origin','main:refs/heads/shown'); g('symbolic-ref','refs/remotes/origin/HEAD','refs/remotes/origin/shown'); reopen(); quiet(); labels=p.locator('.log-rows li',has_text=g('log','-1','--format=%s')).first.locator('.refs'); seen=[e.inner_text().split('\n')[-1] for e in labels.locator('em').all()]
    check('the tags of a commit are in sight', seen[0]=='main' and sorted(seen[1:3])==['v1.0.0','v1.1.0'], seen); check('with a sign of their own', labels.locator('em svg').count()==2); check('what is left is counted, without the pointer of the remote', seen[3:]==['+1'] and 'HEAD' not in labels.get_attribute('title'), (seen,labels.get_attribute('title'))); check('a tag is called so to who does not see it', 'tag v1.1.0' in ' '.join(labels.text_content().split()), labels.text_content())
    g('tag','v0.9.0'); g('tag','v0.8.0'); reopen(); quiet(); seen=[e.inner_text().split('\n')[-1] for e in labels.locator('em').all()]; check('many of them leave room for the title', len(seen)==4 and seen[-1]=='+3', seen); g('tag','-d','v0.9.0','v0.8.0')
    # The name of a branch is read whole, in the lists and on the commits, with the distance from its remote next to it.
    long='feature/coupons-for-companies'; g('push','-q','origin',f'main:refs/heads/{long}'); g('fetch','-q'); g('branch','--track',long,f'origin/{long}'); g('branch','-f',long,'main~2'); reopen(); quiet()
    cut=lambda where: p.evaluate("(where) => [...document.querySelectorAll(where)].filter((e) => e.checkVisibility() && (e.scrollWidth > e.clientWidth + 1 || e.offsetHeight > (e.textContent.length > 20 ? 44 : 24))).map((e) => `${e.textContent} ${e.clientWidth}/${e.scrollWidth}, ${e.offsetHeight} high`)",where)
    for theme in ('light','dark'): p.emulate_media(color_scheme=theme); p.wait_for_timeout(200); p.screenshot(path=OUT/f'gitactions-names-{theme}.png')
    for width,height in ((1440,900),(1280,800),(1024,768),(901,768),(768,1024),(375,800),(320,700)):
        p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300); check(f'{width}: the branches are read whole', not cut('.branch-column .name span, .log-rows .refs em'), cut('.branch-column .name span, .log-rows .refs em')); p.screenshot(path=OUT/f'gitactions-names-{width}.png')
        p.locator('.status .branch').click(); box.locator('.branches li',has_text=long).first.wait_for(); check(f'{width}: in the dialog too', not cut('.branches .name span') and 'indietro di 2' in box.locator('.branches li',has_text=long).first.inner_text(), cut('.branches .name span')); p.screenshot(path=OUT/f'gitactions-dialog-{width}.png'); p.keyboard.press('Escape'); expect(box).to_have_count(0)
    p.emulate_media(color_scheme='light'); p.set_viewport_size({'width':1440,'height':900}); g('branch','-D',long); g('push','-q','origin',f':refs/heads/{long}'); g('fetch','-qp'); reopen(); quiet()
    # What git is doing and how it ended are told in one line, that is there before them: only so a screen reader says it.
    line_of=column.locator('[role=status]'); check('the line is there before git starts', line_of.count()==1 and line_of.first.inner_text().strip()=='' and line_of.first.evaluate("e => getComputedStyle(e).display")!='none', line_of.count())
    if line_of.count():
        p.add_init_script("const real = fetch; window.fetch = async (...asked) => { const answer = await real(...asked); if (sessionStorage.slow && asked[1]?.method === 'POST') await new Promise((done) => setTimeout(done, 500)); return answer; }"); p.evaluate('sessionStorage.slow = 1'); told_by=lambda text: within(lambda: line_of.inner_text().strip()==text)
        def tells(name,doing,ends): column.get_by_role('button',name=name).click(); check(f'{name}: while it goes', told_by(doing), line_of.inner_text()); check(f'{name}: at the end', told_by(ends), line_of.inner_text())
        base=g('rev-parse','main'); g('reset','-q','--hard','origin/main'); reopen(); quiet(); tells('Fetch','Fetch…','Fetch finito: main non ha niente da prendere.')
        commit('feat: news from Ada',cwd=A,ada_txt='News.\n'); g('push','-q',cwd=A); tells('Fetch','Fetch…','Fetch finito: main è indietro di 1.'); tells('Pull','Pull…','Branch aggiornato.'); commit('feat: mine',mine_txt='Mine.\n'); reopen(); quiet(); tells('Push','Push…','Push finito: main è sul remoto.')
        branch('feature/coupons').locator('.name').dblclick(); check('a switch is told', told_by('Ora sei su feature/coupons.'), line_of.inner_text()); branch('main').first.locator('.name').dblclick(); told_by('Ora sei su main.')
        g('branch','more','HEAD~1'); g('switch','-q','more'); commit('feat: more',more_txt='More.\n'); g('switch','-q','main'); reopen(); quiet(); branch('more').locator('.icon').click(); menu.get_by_text('Unisci in main').click(); check('a merge too', told_by('Merge finito: more è in main.'), line_of.inner_text())
        p.screenshot(path=OUT/'gitactions-told.png'); p.evaluate('sessionStorage.clear()')
        p.locator('.status .branch').click(); inside=box.locator('[role=status]').first; check('the dialog has its own line', inside.count()==1); box.get_by_role('button',name='Fetch').click(); check('and tells there', within(lambda: 'Fetch finito' in inside.inner_text())); p.keyboard.press('Escape'); expect(box).to_have_count(0)
        g('branch','-D','more'); g('reset','-q','--hard',base); reopen(); quiet()
    # A search that finds nothing has a way out, and an empty field is no search.
    whole=len(titles()); p.fill('#log-text','zzz'); p.keyboard.press('Enter'); within(lambda: not titles()); away=p.get_by_role('button',name='Togli la ricerca'); check('nothing found has a way out', within(lambda: away.count()==1), p.locator('.log-rows').inner_text()); p.screenshot(path=OUT/'gitactions-nothing.png')
    if away.count(): away.click(); check('that brings the history back', within(lambda: len(titles())==whole) and p.input_value('#log-text')=='', titles()); check('and gives the keyboard to the field', p.evaluate('document.activeElement.id')=='log-text')
    p.fill('#log-text','coupons'); p.keyboard.press('Enter'); within(lambda: 0<len(titles())<whole); p.fill('#log-text',''); check('an empty field is the whole history', within(lambda: len(titles())==whole), titles())
    # While the history is read, it says so: an empty list would look like an empty repository.
    p.add_init_script("const plain = fetch; window.fetch = async (...asked) => { if (sessionStorage.late && String(asked[0]).includes('/log/')) await new Promise((done) => setTimeout(done, 1500)); return plain(...asked); }"); p.evaluate('sessionStorage.late = 1'); p.reload(); column.wait_for()
    reading=p.locator('.log-rows').get_by_text('Leggo la storia'); check('the history says it is being read', within(reading.count)); check('and does not ask to choose a commit yet', p.locator('.log-detail').get_by_text('Scegli un commit').count()==0); p.screenshot(path=OUT/'gitactions-reading.png'); p.locator('.log-rows .subject').first.wait_for(); check('then it is gone', reading.count()==0)
    line('feat: basket').locator('button').click(); check('so do the files of a commit', within(lambda: detail.get_by_text('Leggo i file').count()==1)); detail.locator('.folders .name').first.wait_for(); check('and then they are there', detail.get_by_text('Leggo i file').count()==0); p.evaluate('sessionStorage.clear()'); reopen(); quiet()
    # After a command the keyboard is where it was: the button is off while git works, and the browser would forget it.
    at=lambda: p.evaluate("document.activeElement.closest('dialog, .branch-column, body').className + '|' + (document.activeElement.getAttribute('aria-label') || document.activeElement.textContent)")
    quietly=lambda: within(lambda: not p.locator('.pulse').count())
    column.get_by_role('button',name='Fetch').focus(); p.keyboard.press('Enter'); within(lambda: 'Fetch finito' in done()); check('the keyboard is still on Fetch', within(lambda: at()=='branch-column|Fetch'), at())
    branch('feature/coupons').locator('.icon').focus(); p.keyboard.press('Enter'); menu.wait_for(); p.keyboard.press('Enter'); within(lambda: g('branch','--show-current')=='feature/coupons'); quietly(); check('from the menu, on its three dots', within(lambda: at()=='branch-column|Azioni su feature/coupons'), at())
    branch('main').first.locator('.name').focus(); p.keyboard.press('Enter'); column.locator('.row').last.get_by_role('button').first.focus(); p.keyboard.press('Enter'); check('a command leaves the page ready for the next one', within(lambda: g('branch','--show-current')=='main'), g('branch','--show-current')); quietly(); check('a button with nothing left to do gives it to the list', within(lambda: at().startswith('branch-column|main')), at())
    # The server tells the page that the task has changed while the command is still under way: the command ends when that has been read too.
    slow(r'/tasks/\d+/$'); reopen(); quiet()
    branch('feature/coupons').locator('.name').focus(); p.keyboard.press('Enter'); column.locator('.row').last.get_by_role('button').first.focus(); p.keyboard.press('Enter'); within(lambda: g('branch','--show-current')=='feature/coupons',9); within(lambda: not p.locator('.pulse').count(),9); check('a command ends with the page on the new branch', 'feature/coupons' in p.locator('.status .branch').inner_text(), p.locator('.status .branch').inner_text()); p.wait_for_timeout(1500); check('and the keyboard stays in the list', at().startswith('branch-column|feature/coupons'), at()[:80]); p.evaluate('sessionStorage.clear()'); g('switch','-q','main'); reopen(); quiet()
    p.locator('.status .branch').click(); box.get_by_role('button',name='Fetch').focus(); p.keyboard.press('Enter'); within(lambda: 'Fetch finito' in box.inner_text()); check('in the dialog too', within(lambda: at().endswith('|Fetch')), at()); p.keyboard.press('Escape'); expect(box).to_have_count(0)
    # On no branch: it is said, and what needs a branch is not offered.
    g('switch','-q','--detach'); reopen(); quiet(); check('on no branch, it is said', 'Non sei su un branch' in column.inner_text(), column.inner_text()[:200]); branch('feature/coupons').locator('.icon').click(); check('and nothing is merged or rebased there', menu.get_by_role('menuitem').all_inner_texts()[1:]==['Nuovo branch da qui','Elimina'], menu.get_by_role('menuitem').all_inner_texts()); p.keyboard.press('Escape'); p.screenshot(path=OUT/'gitactions-nowhere.png'); g('switch','-q','main'); reopen(); quiet(); check('on a branch it is not', 'Non sei su un branch' not in column.inner_text())
    # On a narrow page the words come after the buttons, and do not push the last one on a row by itself.
    p.set_viewport_size({'width':375,'height':800}); tools=under.locator('.window-tools'); tools.get_by_role('button',name='Fetch').click(); said=tools.locator('[role=status]'); within(lambda: 'Fetch finito' in said.inner_text()); check('375: the words are under all the buttons', said.bounding_box()['y']>=max(x.bounding_box()['y']+x.bounding_box()['height'] for x in tools.locator('button').all()), said.bounding_box()); p.set_viewport_size({'width':1440,'height':900})
    # What the column told is true until something else moves the branch: two answers to «where am I» would be one too many.
    moved=lambda: 'Ora sei su feature/coupons' in column.inner_text()
    branch('feature/coupons').locator('.name').dblclick(); within(moved); p.locator('.status .branch').click(); box.locator('.branches .name',has_text='main').first.dblclick(); expect(box).to_have_count(0); check('the column does not tell another branch than the dialog', within(lambda: 'Ora sei su main' in done()) and not moved(), (column.inner_text()[:120],done()))
    quiet(); branch('feature/coupons').locator('.name').dblclick(); within(moved); quietly(); g('switch','-q','main'); p.evaluate("window.dispatchEvent(new Event('focus'))"); check('nor than the terminal', within(lambda: not moved(),12), column.inner_text()[:120]); reopen(); quiet()
    # On a narrow page a label has its own row: it is nearer to its commit than to the one above.
    for width in (768,720,375,320):
        p.set_viewport_size({'width':width,'height':900}); p.wait_for_timeout(300)
        near=p.evaluate("""() => [...document.querySelectorAll('.log-rows li')].map((row, at, all) => { const label = row.querySelector('.refs')?.getBoundingClientRect(), title = (li) => li?.querySelector('.subject > span:last-child')?.getBoundingClientRect(), above = title(all[at - 1]);
          return label && above && [Math.round(title(row).top - label.bottom), Math.round(label.top - above.bottom)]; }).filter(Boolean)"""); check(f'{width}: a label is near its own commit', near and all(own*2<=other for own,other in near), near); p.screenshot(path=OUT/f'gitactions-near-{width}.png')
    p.set_viewport_size({'width':1440,'height':900})
    # A command that stops on a conflict says it in the line that is read aloud: silence there sounds like success.
    here=g('rev-parse','HEAD'); branch('feature/coupons').locator('.icon').click(); menu.get_by_text('Unisci in main').click(); band=p.locator('.unfinished'); band.wait_for(); check('a merge that stops is told', within(lambda: line_of.inner_text().strip()=='Merge fermo: 1 file da risolvere.'), line_of.inner_text()); p.screenshot(path=OUT/'gitactions-stopped.png'); g('merge','--abort'); reopen(); quiet()
    line('feat: coupons on the total').locator('button').click(button='right'); menu.get_by_text('Cherry-pick').click(); box.get_by_role('button',name='Cherry-pick').click(); band.wait_for(); check('a cherry-pick too', within(lambda: 'Cherry-pick fermo: 1 file da risolvere.' in told.all_inner_texts()[0] if told.count() else False), told.all_inner_texts()); g('cherry-pick','--abort'); g('reset','-q','--hard',here); reopen(); quiet()
    # Red is for what loses something: a new commit loses nothing.
    for item,button in (('Cherry-pick','Cherry-pick'),('Revert','Crea il revert')):
        line('feat: coupons on the total').locator('button').click(button='right'); menu.get_by_text(item).click(); yes=box.get_by_role('button',name=button); check(f'{item} is not a red button', yes.get_attribute('class')=='primary', yes.get_attribute('class')); p.screenshot(path=OUT/f'gitactions-ask-{item.lower()}.png'); p.keyboard.press('Escape'); expect(box).to_have_count(0)
    branch('feature/coupons').locator('.icon').click(); menu.get_by_text('Rebase di main su questo').click(); check('a rebase still is', box.get_by_role('button',name='Rebase',exact=True).get_attribute('class')=='danger'); p.keyboard.press('Escape'); expect(box).to_have_count(0)
    # The dialog of the branches is about branches. The stash has its own, and is offered where git asks for it.
    (R/'plain.txt').write_text('Plain.\nput aside\n'); g('stash','push','-qm','for later'); (R/'basket.py').write_text('mine = 1\n'); reopen(); quiet(); p.locator('.status .branch').click(); box.locator('.branches li').first.wait_for(); p.wait_for_timeout(300); check('no stash among the branches', box.locator('#stash-note').count()==0 and 'for later' not in box.inner_text(), box.locator('button').count()); check('nor its button, with nothing refused', box.get_by_role('button',name='Stash…').count()==0)
    box.locator('.branches .name',has_text='feature/coupons').first.dblclick(); refused=box.locator('[role=alert]'); refused.wait_for(); aside=refused.get_by_role('button',name='Stash…'); check('a refusal for what is not committed offers it', within(lambda: aside.count()==1), refused.inner_text()); p.screenshot(path=OUT/'gitactions-refused.png')
    if aside.count(): aside.click(); check('and it opens the stash', within(lambda: box.locator('#stash-note').count()==1 and 'for later' in box.inner_text()), box.all_inner_texts()); box.get_by_role('button',name='Metti da parte le modifiche').click(); check('that puts them aside', within(lambda: not g('status','--porcelain')), (g('status','--porcelain'), g('stash','list'), box.all_inner_texts()))
    p.keyboard.press('Escape'); expect(box).to_have_count(0); g('stash','clear'); g('checkout','-q','--','.'); reopen(); quiet()
    # What waits for the user is a part of the page with a name: who moves from one part to the next finds it.
    branch('feature/coupons').locator('.icon').click(); menu.get_by_text('Unisci in main').click(); band.wait_for(); check('the band is a part of the page', p.get_by_role('region',name='Merge in corso').count()==1, band.evaluate('e => e.tagName')); g('merge','--abort'); reopen(); quiet()
    # The field says whole what it looks for.
    for width in (1440,1024,375):
        p.set_viewport_size({'width':width,'height':900}); p.wait_for_timeout(300); field=p.locator('#log-text'); check(f'{width}: the search field is wide enough for its words', field.evaluate("e => { const c = document.createElement('canvas').getContext('2d'), s = getComputedStyle(e); c.font = s.font; return c.measureText(e.placeholder).width <= e.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight); }"), field.bounding_box())
    p.set_viewport_size({'width':1440,'height':900})
    g('push','-q','origin','main:late'); g('fetch','-q'); reopen(); quiet()
    # Two weights of letters, and the steps of 4 and 8 pixels.
    rows.first.click(); css=lambda where,name: p.locator(where).first.evaluate('(e, name) => getComputedStyle(e)[name]',name); check('the title of a commit has the weight of the others', css('.about h3','fontWeight')=='600', css('.about h3','fontWeight'))
    check('a label keeps the steps of the page', css('.refs em','paddingLeft')=='4px' and css('.branch-column .head','paddingTop')=='8px', (css('.refs em','paddingLeft'),css('.branch-column .head','paddingTop'))); g('push','-q','origin',':late')
    # The files are what one opens a commit for: they are in sight on a small laptop too, under a title of two lines.
    base=g('rev-parse','HEAD'); commit('feat: coupons on the total of the basket, with a title that has to be read whole and takes more than one line',**{f'part_{n}':f'{n}\n' for n in range(4)}); reopen(); quiet(); rows.first.click(); detail.locator('.folders li').nth(3).wait_for()
    for width,height in ((1024,768),(1280,800),(1440,900)):
        p.set_viewport_size({'width':width,'height':height}); p.wait_for_timeout(300); shown=p.evaluate("() => { const edge = document.querySelector('.about').getBoundingClientRect().bottom; return [...document.querySelectorAll('.about .folders li')].filter((e) => e.getBoundingClientRect().bottom <= edge + 1).length; }"); p.screenshot(path=OUT/f'gitactions-files-{width}.png'); check(f'{width}: the files of a commit are in sight', shown>=3, f'{shown} of 4')
    p.set_viewport_size({'width':1440,'height':900}); g('reset','-q','--hard',base); reopen(); quiet()
    # The word on the current branch stays next to its name, however long is what is written under it.
    ahead=commit('feat: ahead',ahead_txt='1\n'); reopen(); quiet(); p.locator('.status .branch').click(); here=box.locator('.branches li',has=p.locator('em')).first; here.wait_for(); gap=here.evaluate("e => { const text = document.createRange(); text.selectNodeContents(e.querySelector('.name span')); return e.querySelector('em').getBoundingClientRect().left - text.getBoundingClientRect().right; }"); check('«attuale» is next to the name', gap<=12 and 'avanti' in here.inner_text(), (gap,here.inner_text())); p.screenshot(path=OUT/'gitactions-current.png'); p.keyboard.press('Escape'); expect(box).to_have_count(0); g('reset','-q','--hard',base); reopen(); quiet()
    # The ring of the keyboard is seen whole: a list that scrolls cuts what sticks out of it.
    rows.first.click(); detail.locator('.folders .name').first.wait_for()
    for name,item in (('a commit',rows.first),('a branch',column.locator('[data-row]').first),('a file',detail.locator('.folders .name').first)):
        p.keyboard.press('Tab'); item.focus(); cut=item.evaluate("e => { const look = getComputedStyle(e), out = parseFloat(look.outlineOffset) + parseFloat(look.outlineWidth), own = e.getBoundingClientRect(); let list = e.parentElement; while (getComputedStyle(list).overflowY === 'visible') list = list.parentElement; const edge = list.getBoundingClientRect(); return look.outlineStyle === 'none' ? 'no ring' : [edge.left - own.left + out, edge.top - own.top + out, own.right + out - edge.right].map(Math.round).filter((n) => n > 0).join(' '); }"); check(f'the ring on {name} is whole', not cut, cut)
    b.close()
check('no error in the page', not broken, broken)
print('failed:',failed)
