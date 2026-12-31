"""The Kubernetes window while a cluster is slow: what is on screen belongs to the cluster that is named there.

The cluster is a false one, `bin/kubectl`: "dev" runs web:1.3 and "prod-eks" web:1.2.
"""
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from board import URL, check, done, start

LOG = Path('/tmp/kubectl.log')
RUNS = {'dev': 'web:1.3', 'prod-eks': 'web:1.2'}


def main(pw):
    expect.set_options(timeout=8000)
    page, noise, call, project = start(pw)
    here, dialog = page.locator('.window[aria-label=Kubernetes]'), page.locator('dialog[open]')
    context, namespace, held = page.locator('#k8s-context'), page.locator('#k8s-namespace'), []
    button = lambda name, at=here: at.get_by_role('button', name=name, exact=True)
    web = here.locator('li', has=button('Riavvia', page))

    def fresh():
        """The window from the start, on dev and with its list."""
        page.evaluate("localStorage.setItem('banco-k8s', 'dev')")
        page.goto(f"{URL}#task-{call(f'projects/{project}/open/', 'POST')['id']}")
        page.reload()
        page.locator('.status .branch').wait_for()
        if not here.is_visible():
            page.click('[aria-label="Altre finestre"]')
            page.locator('.menu').get_by_role('menuitem', name='Kubernetes', exact=True).click()
        expect(web).to_contain_text(RUNS['dev'])

    def slow():
        """From now on the cluster does not answer."""
        page.route('**/kubernetes/', lambda route: held.append(route) if route.request.method == 'POST' else route.continue_())

    def answered():
        """It answers now. What it was asked first."""
        first = held[0].request.post_data_json
        for route in held:
            route.continue_()
        held.clear()
        page.unroute('**/kubernetes/')
        return first

    def choose(select, value):
        """From the keyboard, with the first letter: nothing comes of it, when the choice is closed."""
        select.focus()
        page.keyboard.press(value[0])
        page.wait_for_timeout(300)

    def named():
        """The question, as it is read: the context and the namespace."""
        return [part.inner_text() for part in dialog.locator('p').first.locator('b').all()]

    # Another cluster, chosen while the first one answers.
    fresh()
    context.select_option('prod-eks')
    expect(web).to_contain_text(RUNS['prod-eks'])
    slow()
    context.select_option('dev')
    page.wait_for_timeout(300)
    choose(context, 'prod-eks')
    answered()
    web.wait_for()
    name, text = context.input_value(), web.inner_text()
    check('the list is of the cluster that is named above it', RUNS[name] in text, f'{name}: {text!r}')

    # The same with a namespace.
    fresh()
    slow()
    namespace.select_option('stage')
    page.wait_for_timeout(300)
    before = namespace.input_value()
    choose(namespace, 'default' if before == 'stage' else 'stage')
    check('while the cluster answers another namespace cannot be chosen', namespace.input_value() == before and not namespace.is_enabled())
    check('and trying to leaves no warning behind', not page.locator('.notice').count(), page.locator('.notice').all_inner_texts())
    answered()
    expect(namespace).to_have_value('stage')

    # Another cluster, chosen while a manifest is compared.
    slow()
    button('Confronta e applica').click()
    page.wait_for_timeout(300)
    choose(context, 'prod-eks')
    compared = answered()
    dialog.wait_for()
    check('a comparison is of the cluster and the namespace in the question', named() == [compared['context'], compared['namespace']], f'{named()} {compared}')

    # The keyboard stays on the menu that was used.
    fresh()
    for name, select, letter, value in (('context', context, 'p', 'prod-eks'), ('namespace', namespace, 's', 'stage')):
        select.focus()
        slow()
        page.keyboard.press(letter)
        page.wait_for_timeout(300)
        answered()
        expect(select).to_have_value(value)
        expect(button('Aggiorna')).to_be_enabled()
        check(f'after a choice the keyboard is still on the {name}', select.evaluate('e => e === document.activeElement'), page.evaluate('document.activeElement.outerHTML.slice(0, 60)'))

    # And what is confirmed goes where the question says.
    fresh()
    namespace.select_option('stage')
    expect(namespace).to_have_value('stage')
    expect(button('Riavvia')).to_be_enabled()
    button('Riavvia').click()
    LOG.write_text('')
    asked = named()
    button('Riavvia', dialog).click()
    expect(here.locator('.log')).to_contain_text('rollout restart')
    sent = next(words for words in map(json.loads, LOG.read_text().splitlines()) if 'rollout' in words)
    check('a change goes to the cluster and the namespace in the question', [sent[1], sent[-1]] == asked, f'{asked} {sent}')
    check('no errors in the console', not noise, noise or '')


with sync_playwright() as playwright:
    main(playwright)
done()
