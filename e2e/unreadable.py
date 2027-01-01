"""A file that may not be read, as the data a container writes as root, in the folder of the project.

The project opens. What would leave the file out without a word refuses: the changes, the checks, a message that starts
a turn, going back. It names the file, and both ways out that it gives lead out, without a new reading of the page.
"""
import re

from playwright.sync_api import expect, sync_playwright

from board import OUT, SAMPLE, URL, check, done, sound, start

DUMP, FOLLOWED, IGNORED = SAMPLE / 'dump.bin', SAMPLE / 'manage.py', SAMPLE / '.gitignore'
WAY_OUT = 'Controlla i suoi permessi, poi riprova: un file che git non segue si può anche mettere in .gitignore.'


def main(pw):
    expect.set_options(timeout=8000)
    page, noise, call, project = start(pw)
    refusal = lambda path: f'Impossibile leggere {path.name}. {WAY_OUT}'
    module = page.locator('.tree [role=treeitem]', has_text='manage.py')
    commit = page.locator('.commit')
    alert, message = commit.locator('.notice[role=alert] .grow'), page.locator('#message')
    notice = page.locator('.notice.bad:not(.commit *)')  # Of the page, not of the window that reads the changes.
    bad = commit.locator('.notice.bad')
    retry = commit.get_by_role('button', name='Riprova')
    changed = lambda path: page.locator('.changes button', has_text=path.name)
    checks = lambda: call(f'tasks/{task}/')['gate']['checks']['state']
    ignored = IGNORED.read_text() if IGNORED.exists() else ''

    def soon(ready):
        """If it comes to be so, in the time a person waits."""
        for _ in range(30):
            if ready():
                return True
            page.wait_for_timeout(200)
        return False

    def back():
        """Whoever has been in another window comes back to Banco."""
        page.evaluate("window.dispatchEvent(new Event('focus'))")

    def changes():
        page.locator('.tree, .commit').first.wait_for()  # The window on the left is the one of before.
        if not commit.count():
            page.locator('.stripe [title^="Commit"]').click()
        commit.wait_for()

    # A model of this machine that answers nobody: what starts by mistake reaches no account.
    model = call('providers/', 'POST', {'name': 'Nessuno', 'kind': 'anthropic_compatible', 'base_url': 'http://localhost:9', 'model': 'none', 'is_default': True})['id']
    task = call(f'projects/{project}/open/', 'POST')['id']
    call(f'tasks/{task}/', 'PATCH', {'provider': model})
    page.goto(f'{URL}#task-{task}')
    page.reload()
    module.wait_for()
    changes()
    page.locator('.changes li').first.wait_for()
    before = page.locator('.changes').inner_text()
    as_before = lambda: soon(lambda: page.locator('.changes').inner_text() == before)

    for name, path in (('a new file', DUMP), ('a file git follows', FOLLOWED)):
        if path == DUMP:
            path.write_text('x\n')
        mode = path.stat().st_mode
        path.chmod(0)
        page.locator('.stripe button').first.click()  # The files.
        page.reload()
        check(f'{name}: the project opens', soon(lambda: module.count() == 1 and module.is_visible()))
        changes()
        check(f'{name}: the changes name it, with the way out', soon(lambda: alert.all_inner_texts() == [refusal(path)]), alert.all_inner_texts())
        check(f'{name}: and do not say that there are none', not page.locator('.changes .empty').count(), commit.inner_text())
        why = page.locator('#commit-why')
        check(f'{name}: nothing is listed, so nothing says to tick', soon(lambda: why.all_inner_texts() == ['Le modifiche non si leggono: vedi sopra']), why.all_inner_texts())
        check(f'{name}: and there is nothing to press', page.locator('button[aria-describedby=commit-why]').first.is_disabled())
        check(f'{name}: in the colour of an error', bad.evaluate_all('(all) => all.map((e) => getComputedStyle(e).backgroundColor)') not in ([], ['rgba(0, 0, 0, 0)']))
        room = bad.evaluate_all('(all) => all.map((e) => e.firstElementChild.getBoundingClientRect().left - e.getBoundingClientRect().left)')
        check(f'{name}: its words do not touch the edge', len(room) == 1 and room[0] >= 8, room)
        for theme in ('light', 'dark'):
            page.emulate_media(color_scheme=theme)
            page.wait_for_timeout(200)
            sound(page, f'{name}, {theme}', '.commit')
            page.screenshot(path=OUT / f'unreadable-{path.stem}-{theme}.png')
        page.emulate_media(color_scheme='light')

        # The history says it too: a folder with nothing to commit would look the same.
        page.locator('.stripe [aria-label^="Git"]').click()
        row = page.locator('.log-rows li.mine')
        check(f'{name}: the history says that the changes are not read', soon(lambda: row.all_inner_texts() == ['Modifiche non committate: non si leggono']), row.all_inner_texts())
        page.screenshot(path=OUT / f'unreadable-{path.stem}-history.png')
        if row.count():
            row.locator('button').click()
        check(f'{name}: and opens the window that says why', soon(lambda: alert.count() == 1 and alert.is_visible()))
        page.locator('.stripe [aria-label^="Git"]').click()
        page.locator('.log-rows').wait_for(state='detached')

        if not message.is_visible():
            page.locator('.bar [aria-label^="Conversazione"]').click()
        message.fill('Guarda i file.')
        page.click('.composer .primary')
        check(f'{name}: a message is refused, with the same words', soon(lambda: refusal(path) in ' '.join(notice.all_inner_texts())), notice.all_inner_texts())
        check(f'{name}: the words of the message are still there', message.input_value() == 'Guarda i file.' and not page.locator('.talk article').count(), (message.input_value(), page.locator('.talk article').all_inner_texts()))
        message.fill('')

        page.click('.menubar >> text=Esegui')
        page.locator('.menu [role=menuitem]', has_text='Esegui le verifiche').click()
        page.wait_for_timeout(1000)
        for _ in range(60):
            if checks() != 'running':
                break
            page.wait_for_timeout(500)
        told = page.locator('.under').all_inner_texts() + notice.all_inner_texts()[1:]
        check(f'{name}: checks without a result say why', soon(lambda: refusal(path) in ' '.join(page.locator('.under').all_inner_texts() + notice.all_inner_texts()[1:])), told)

        # Asking again before that: the window answers, also when nothing has changed.
        if path == DUMP:
            held, holding = [], [True]
            page.route('**/diff/', lambda route: held.append(route) if holding else route.continue_())
            retry.click()
            check(f'{name}: asked again, it says that it is reading', soon(lambda: held and alert.all_inner_texts() == ['Leggo le modifiche…']), alert.all_inner_texts())
            holding.clear()
            [route.continue_() for route in held]
            check(f'{name}: then why it cannot, once more', soon(lambda: alert.all_inner_texts() == [refusal(path)]), alert.all_inner_texts())
            page.unroute('**/diff/')
            check(f'{name}: with the keyboard still there', page.evaluate('document.activeElement.textContent') == 'Riprova')
            back()
            check(f'{name}: a reading that nobody asked for does not blink', not soon(lambda: alert.all_inner_texts() != [refusal(path)]), alert.all_inner_texts())
        # The permissions, given back in a terminal.
        path.chmod(mode)
        if path == DUMP:
            check(f'{name}: one can ask again from there', retry.count() == 1)
        # Without leaving the page, or coming back to it from the terminal.
        retry.click() if path == DUMP and retry.count() else back()
        check(f'{name}: with its permissions back the refusal goes away', soon(lambda: not alert.count()), alert.all_inner_texts())
        if path == DUMP:
            check(f'{name}: and the keyboard goes to the list', soon(lambda: page.evaluate("!!document.activeElement.closest('.changes')")), page.evaluate('document.activeElement.outerHTML.slice(0, 80)'))
        check(f'{name}: and the changes are those there are', soon(lambda: changed(DUMP).count() == 1) if path == DUMP else as_before(), commit.inner_text())
        DUMP.unlink(missing_ok=True)

    # The other way out: the file stays closed, and git does not look at it.
    DUMP.write_text('x\n')
    DUMP.chmod(0)
    page.reload()
    changes()
    expect(alert).to_have_text(refusal(DUMP))
    IGNORED.write_text(f'{ignored}\n{DUMP.name}\n')
    back()
    check('in .gitignore: the refusal goes away', soon(lambda: not alert.count()), alert.all_inner_texts())
    check('in .gitignore: only that change is there', soon(lambda: changed(IGNORED).count() == 1) and not changed(DUMP).count(), commit.inner_text())
    IGNORED.write_text(ignored) if ignored else IGNORED.unlink()

    # Deleted: there is nothing left to read.
    page.reload()
    changes()
    expect(alert).to_have_text(refusal(DUMP))
    page.wait_for_timeout(3000)  # A page just opened may still be reading: it would hide a refusal that stays.
    DUMP.chmod(0o644)
    DUMP.unlink()
    back()
    check('deleted: the refusal goes away', soon(lambda: not alert.count()), alert.all_inner_texts())
    check('deleted: the changes are those of before', as_before(), commit.inner_text())

    # A file that closes while the page is open.
    page.reload()
    changes()
    bare = call(f'tasks/{task}/')['gate']['tree']
    DUMP.write_text('x\n')
    # The page must have read the task with the file in it: only then is its closing a change. The
    # list alone may come from a reading still under way when the page was opened.
    with page.expect_response(lambda r: r.url.endswith(f'/api/tasks/{task}/') and r.json()['gate']['tree'] != bare):
        back()
    expect(changed(DUMP)).to_have_count(1)
    DUMP.chmod(0)
    back()
    check('closed meanwhile: the changes say so', soon(lambda: alert.all_inner_texts() == [refusal(DUMP)]), commit.inner_text())
    DUMP.chmod(0o644)
    DUMP.unlink()
    wrong = [line for line in noise if not re.search(r'409 \(Conflict\)', line)]
    check('no errors in the console but the refusals', not wrong, wrong or '')


with sync_playwright() as playwright:
    main(playwright)
done()
