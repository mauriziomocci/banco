"""Two files side by side: each half has its tabs, each file is in one place, nothing written gets lost."""

import os
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = "http://localhost:8799/"
SAMPLE = Path("/tmp/banco-e2e/ticketing-api")
OUT = Path(os.environ.get("E2E_OUT", "/tmp/banco-e2e-out"))
failed = []


def check(name, ok, seen=""):
    print(("ok   " if ok else "FAIL ") + name + (f" ({seen})" if seen != "" else ""), flush=True)
    if not ok:
        failed.append(name)


with sync_playwright() as pw:
    b = pw.chromium.launch()
    p = b.new_page(viewport={"width": 1440, "height": 900})
    broken = []
    p.on("pageerror", lambda error: broken.append(str(error)))
    p.context.add_cookies([{"name": "banco_language", "value": "it", "url": URL}])
    p.set_default_timeout(6000)
    expect.set_options(timeout=6000)
    p.goto(URL)
    p.fill("#username", "dev")
    p.fill("#password", "correct-horse-9")
    p.click("text=Entra")
    p.locator(".welcome button").click()
    p.click("dialog summary")
    p.fill("#path", str(SAMPLE))
    p.locator("dialog form button").click()
    p.click("text=Mi fido, aggiungi")
    p.locator("#message").wait_for()

    tab = lambda name: p.locator(".file-tabs .tab", has_text=name)
    halves = p.locator(".half:visible")
    code = lambda: p.locator(".cm-content:visible")
    names = lambda n: [x.strip() for x in halves.nth(n).locator(".file-tabs .name span.name").all_inner_texts()]
    wide = lambda n: round(halves.nth(n).bounding_box()["width"])

    def pick(name):
        p.locator(".tree [role=treeitem]", has_text=name).first.dblclick()
        expect(tab(name)).to_have_count(1)

    def aside(name, entry="Apri a lato"):
        tab(name).click(button="right")
        p.locator(".menu[role=menu] [role=menuitem]", has_text=entry).click()

    pick("manage.py")
    tab("manage.py").click(button="right")
    alone = p.locator(".menu[role=menu] [role=menuitem]", has_text="Apri a lato")
    check("the only file has nowhere to go", alone.count() == 1 and alone.is_disabled())
    p.keyboard.press("Escape")
    pick("compose.yaml")
    pick("pyproject.toml")
    talking = p.locator(".composer")
    check("before, the conversation is there", talking.is_visible())
    # Something to undo, written before the file moves.
    code().click()
    p.keyboard.press("ControlOrMeta+End")
    p.keyboard.type("# scritto prima")
    aside("pyproject.toml")
    expect(halves).to_have_count(2)
    check("each half has its tabs", (names(0), names(1)) == (["manage.py", "compose.yaml"], ["pyproject.toml"]), (names(0), names(1)))
    check("two files are in sight together", code().count() == 2)
    check("each half has room for the code", min(wide(0), wide(1)) >= 460, (wide(0), wide(1)))
    check("the conversation made room", not talking.is_visible())
    for theme in ("light", "dark"):
        p.emulate_media(color_scheme=theme)
        p.wait_for_timeout(150)
        p.screenshot(path=OUT / f"side-{theme}.png")
    p.emulate_media(color_scheme="light")

    # One history, one text.
    text = lambda n: halves.nth(n).locator(".cm-content:visible").inner_text()
    check("what was written moved along", "# scritto prima" in text(1))
    halves.nth(1).locator(".cm-content:visible").click()
    p.keyboard.press("ControlOrMeta+z")
    p.wait_for_timeout(200)
    check("and it can still be undone", "# scritto prima" not in text(1))
    p.keyboard.press("ControlOrMeta+End")
    p.keyboard.type("# a destra")
    halves.nth(0).locator(".cm-content:visible").click()
    p.keyboard.press("ControlOrMeta+End")
    p.keyboard.type("# a sinistra")
    p.keyboard.press("ControlOrMeta+s")
    p.wait_for_timeout(1500)
    saved = [(SAMPLE / name).read_text() for name in ("compose.yaml", "pyproject.toml")]
    check("both are saved, each in its file", "# a sinistra" in saved[0] and "# a destra" in saved[1] and "# a destra" not in saved[0])

    # Where the work goes.
    pick("Dockerfile")
    check("a new file opens where one works", names(0)[-1] == "Dockerfile", names(0))
    halves.nth(1).locator(".cm-content:visible").click()
    pick(".gitignore")
    check("also on the other side", names(1) == ["pyproject.toml", ".gitignore"], names(1))
    pick("manage.py")
    check("a file that is open already is shown where it is", "manage.py" in names(0) and "manage.py" not in names(1) and halves.nth(0).locator(".file-tabs .on span.name").inner_text() == "manage.py", (names(0), names(1)))
    lit = p.locator(".half.focused")
    check("one half is the one at work", lit.count() == 1 and "manage.py" in lit.inner_text())
    edges = p.locator(".file-tabs .on").evaluate_all("all => all.map(e => getComputedStyle(e).boxShadow)")
    check("and one sees which", len(edges) == 2 and edges[0] != edges[1], edges)

    # The edge in the middle.
    middle = p.get_by_role("separator", name="Larghezza dei file affiancati")
    check("the edge has a name", middle.count() == 1)
    if middle.count():
        first = wide(0)
        middle.focus()
        p.keyboard.press("ArrowRight")
        p.keyboard.press("ArrowRight")
        check("the arrows move it", wide(0) > first, (first, wide(0)))
        middle.dblclick()
        check("a double click makes the halves equal", abs(wide(0) - wide(1)) <= 1, (wide(0), wide(1)))

    # The next visit.
    before = (names(0), names(1))
    p.reload()
    expect(halves).to_have_count(2)
    check("at the next visit the halves are the same", (names(0), names(1)) == before, (names(0), names(1)))
    # The file next to the one at work changes on the disk: the bar below still tells where one is.
    beside = p.locator(".half:not(.focused) .file-tabs .on span.name").inner_text()
    p.locator(".half.focused .cm-content:visible").click()
    p.keyboard.press("ControlOrMeta+End")
    p.wait_for_timeout(200)
    before = p.locator(".status").inner_text().split("\n")[-1]
    (SAMPLE / beside).write_text("# first\n" + (SAMPLE / beside).read_text())
    p.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(p.locator(".half:not(.focused) .cm-content:visible")).to_contain_text("# first")
    after = p.locator(".status").inner_text().split("\n")[-1]
    check("the bar tells the line of the file at work", after == before and not after.startswith("1:"), (beside, before, after))

    # A narrow window shows one file at a time.
    p.set_viewport_size({"width": 800, "height": 900})
    p.wait_for_timeout(300)
    p.get_by_role("button", name="Nascondi ticketing-api").click()  # there the project tree is over the code
    code().first.wait_for()
    check("narrow, one file at a time", code().count() == 1, code().count())
    check("and all the tabs can be reached", p.locator(".file-tabs .tab:visible").count() == 5, p.locator(".file-tabs .tab:visible").count())
    page = p.evaluate("document.documentElement.scrollWidth")
    check("nothing goes out sideways", page <= 800, page)
    p.screenshot(path=OUT / "side-narrow.png")
    tab(".gitignore").locator("button.name").click()
    expect(code()).to_have_count(1)
    check("a tab of the other side shows its file", "Codice di .gitignore" in code().get_attribute("aria-label"), code().get_attribute("aria-label"))
    p.screenshot(path=OUT / "side-narrow.png")
    p.set_viewport_size({"width": 1440, "height": 900})
    p.wait_for_timeout(300)

    # Closing.
    aside(".gitignore", "Sposta dall'altra parte")
    check("a file can go back", names(1) == ["pyproject.toml"] and ".gitignore" in names(0), (names(0), names(1)))
    tab("pyproject.toml").locator("button.icon").click()
    expect(halves).to_have_count(1)
    check("the last tab closes its half", code().count() == 1)
    check("the conversation comes back", talking.is_visible())
    p.click(".menubar >> text=Vista")
    check("the menu has it too", p.locator(".menubar .menu button", has_text="Apri a lato").count() == 1)
    p.keyboard.press("Escape")

    # Opened beside from the project tree, with nothing open and then next to a file that is not the first.
    for name in names(0):
        tab(name).locator("button.icon").click()
    row = lambda name: p.locator(".tree [role=treeitem]", has_text=name).first
    def from_tree(name):
        row(name).click(button="right")
        p.locator(".menu [role=menuitem]", has_text="Apri a lato").click()
        expect(tab(name)).to_have_count(1)
    p.keyboard.press("ControlOrMeta+1")
    from_tree("manage.py")
    check("beside nothing, the file just opens", halves.count() == 1 and names(0) == ["manage.py"], names(0))
    pick("compose.yaml")
    pick("Dockerfile")
    # The file at work is not the neighbour of the new one: a tab closed would leave another in sight.
    tab("compose.yaml").locator("span.name").click()
    from_tree("pyproject.toml")
    seen = p.locator(".half .file-tabs .on span.name").all_inner_texts()
    check("the file at work stays in sight", seen == ["compose.yaml", "pyproject.toml"], seen)
    tab("pyproject.toml").locator("button.icon").click()

    # What an older Banco had stored.
    task = p.evaluate("Object.keys(localStorage).find(k => k.startsWith('banco-open-')).split('-').pop()")
    p.evaluate("""(id) => { for (const k of Object.keys(localStorage)) if (k.endsWith('-' + id)) localStorage.removeItem(k);
      localStorage.setItem('banco-tabs-' + id, '["manage.py","compose.yaml"]'); localStorage.setItem('banco-active-' + id, '"manage.py"'); }""", task)
    p.reload()
    expect(tab("manage.py")).to_have_count(1)
    check("the tabs of an older Banco are found again", names(0) == ["manage.py", "compose.yaml"] and halves.count() == 1, names(0))
    check("no error in the page", not broken, broken[:2])
    b.close()
print("failed:", failed)
sys.exit(1 if failed else 0)
