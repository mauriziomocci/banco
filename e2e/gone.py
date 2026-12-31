"""A project removed in another window: its conversation and its dialogs leave the page, and nothing of them goes to another project."""
import shutil
import subprocess

from playwright.sync_api import expect, sync_playwright

from board import SAMPLE, URL, check, done, start

OTHER = SAMPLE.parent / 'the-project-that-stays'


def main(pw):
    expect.set_options(timeout=10000)
    page, noise, call, _first = start(pw)
    shutil.rmtree(OTHER, ignore_errors=True)
    subprocess.run(['git', 'clone', '-q', str(SAMPLE), str(OTHER)], check=True)
    call('projects/', 'POST', {'path': str(OTHER)})
    lines, held = [], []
    page.route_web_socket('**/ws/', lambda line: (line.connect_to_server(), lines.append(line)))
    dialog = page.locator('dialog[open]')

    def on_a_card(project):
        call(f'projects/{project}/backlog/', 'POST', {'title': 'Rimborsi', 'state': 'todo'})
        page.keyboard.press('ControlOrMeta+7')
        page.locator('.backlog .card').focus()

    def in_its_settings(_project):
        page.locator('.menubar [data-menu]', has_text='File').click()
        page.get_by_role('menuitem', name='Impostazioni del progetto…').click()
        dialog.locator('#p-base').fill('of-the-one-that-goes')

    def in_its_configurations(_project):
        page.select_option('#run-config', label='Modifica configurazioni…')
        dialog.locator('#c-name').fill('Of the one that goes')

    def in_a_new_task(_project):
        page.get_by_role('button', name='Nuovo task').click()
        dialog.locator('#prompt').fill('For the one that goes')

    for where, go in (('on a card', on_a_card), ('in its settings', in_its_settings), ('in its configurations', in_its_configurations), ('in a new task', in_a_new_task)):
        project = next((item['id'] for item in call('projects/') if item['path'] == str(SAMPLE.resolve())), None) or call('projects/', 'POST', {'path': str(SAMPLE)})['id']
        page.goto(f"{URL}#task-{call(f'projects/{project}/open/', 'POST')['id']}")
        page.reload()
        page.locator('.menubar').wait_for()
        go(project)
        # Nobody tells this window, which has no connection. When it comes back the projects are read before the conversations.
        page.route('**/api/tasks/', held.append)
        call(f'projects/{project}/', 'DELETE')
        noise.clear()
        lines[-1].close(code=1012)
        try: expect(page.locator('.welcome h1')).to_have_text(OTHER.name)
        except AssertionError: pass
        left = page.locator('dialog, .backlog, #message')
        check(f'the keyboard was {where}: the page is of the project that stays', page.locator('.welcome h1').all_inner_texts() == [OTHER.name], page.evaluate('document.body.innerText.slice(0, 120)'))
        check(f'the keyboard was {where}: and nothing is left of the other', not left.count(), left.all_inner_texts())
        for route in held: route.continue_()
        held.clear()
        page.unroute('**/api/tasks/')
        page.wait_for_timeout(300)
        # What was removed is no longer found: that is an answer, not a page that breaks.
        broken = [line for line in noise if 'Failed to load resource' not in line]
        check(f'the keyboard was {where}: and nothing breaks', not broken, broken or '')
    shutil.rmtree(OTHER)


with sync_playwright() as playwright:
    main(playwright)
done()
