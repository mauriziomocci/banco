"""A project that cannot start yet: what is missing, the ways to have it, and a real container when one is chosen."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from measure import CUT, LEFT, RING_CONTRAST
from playwright.sync_api import expect, sync_playwright

URL = "http://localhost:8799/"
SAMPLE = Path("/tmp/banco-e2e/starts")
OUT = Path(os.environ.get("E2E_OUT", "/tmp/banco-e2e-out"))
AXE = os.environ.get("AXE", "")
IMAGE = "python:3.13-slim"
# The names are of nobody: any Python that this machine has lacks them.
MANAGE = """\
import sys
if "shell" in sys.argv:
    import banco_not_there
print("started with", sys.version_info[:2], "-".join(["the", "end"]))
"""
LIST = {"requirements.txt": "banco-not-there==1.0\nbanco-neither>=2\n"}
COMPOSE = f"services:\n  web:\n    image: {IMAGE}\n  worker:\n    image: {IMAGE}\n"
# What is in the folder, and what the dialog says or, with None, that the program starts.
CASES = [
    ("a list of packages", LIST, ["mancano 2 pacchetti", "-m venv .venv", "pip install -r requirements.txt", "banco-neither>=2"]),
    ("pyproject.toml", {"pyproject.toml": '[project]\ndependencies = ["banco-not-there"]\n'}, ["manca banco-not-there", "pip install -e ."]),
    ("a lock file of uv", LIST | {"uv.lock": ""}, ["uv sync"]),
    ("the usual Compose file", LIST | {"compose.yaml": COMPOSE}, ["Il progetto ha compose.yaml", "web, worker", "Senza Docker"]),
    ("a Compose file for this machine", LIST | {"docker-compose.local.yml": COMPOSE}, ["docker-compose.local.yml", "web, worker"]),
    ("two Compose files", LIST | {"docker-compose.local.yml": COMPOSE, "docker-compose.dev.yml": COMPOSE}, ["docker-compose.dev.yml, docker-compose.local.yml", "chiamalo compose.yaml"]),
    ("the Python of the Dockerfile", LIST | {"Dockerfile": "FROM python:3.4-slim\n"}, ["Python 3.4 (Dockerfile)", "python3.4 -m venv"]),
    ("no list", {}, None),
    ("a Compose file of production", {"docker-compose.prod.yml": COMPOSE}, None),
]
failed = []


def check(name, ok, seen=""):
    print(("ok   " if ok else "FAIL ") + name + (f" ({seen})" if seen != "" else ""), flush=True)
    if not ok:
        failed.append(name)


# How much of what has the keyboard can be seen, in a dialog whose last row stays in sight.
# Past the last button the keyboard goes to the browser, and then comes back.
SEEN = """() => { const e = document.activeElement; if (!e.closest("dialog")) return null; const box = e.getBoundingClientRect(), around = e.closest("dialog").getBoundingClientRect(), foot = document.querySelector("dialog .foot");
  const end = foot && !foot.contains(e) ? foot.getBoundingClientRect().top : around.bottom;
  return [e.getAttribute("aria-label") || e.textContent.trim().slice(0, 30) || e.tagName, Math.round(Math.min(box.bottom, end) - Math.max(box.top, around.top)), Math.round(Math.min(box.height, 24))]; }"""
# From the last row to the edge of the dialog: a line of text that goes by there is cut.
UNDER = """() => { const dialog = document.querySelector("dialog"), edge = dialog.getBoundingClientRect().top + dialog.clientTop + dialog.clientHeight; return Math.round(edge - dialog.querySelector(".foot").getBoundingClientRect().bottom); }"""
# Between the last line of the explanation and the buttons under it.
GAP = """(e) => Math.round(e.querySelector(".row").getBoundingClientRect().top - e.querySelector(".explained").getBoundingClientRect().bottom)"""
MAIN = "(e) => e.classList.contains('primary')"
HELD = "(e) => e === document.activeElement"
# The ring is drawn outside the button, and what scrolls cuts it.
RING = """(e) => { e.focus({ focusVisible: true }); const look = getComputedStyle(e); return e.getBoundingClientRect().top - e.closest(".db-side").getBoundingClientRect().top - parseFloat(look.outlineWidth) - parseFloat(look.outlineOffset); }"""


def within(part, whole):
    """How many pixels of the part are under the edge of what contains it."""
    inside, around = part.bounding_box(), whole.bounding_box()
    return round(inside["y"] + inside["height"] - around["y"] - around["height"])


def folder(files):
    for path in SAMPLE.iterdir():
        if path.name not in {".git", "manage.py"}:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    for name, text in files.items():
        (SAMPLE / name).write_text(text)


shutil.rmtree(SAMPLE, ignore_errors=True)
SAMPLE.mkdir(parents=True)
(SAMPLE / "manage.py").write_text(MANAGE)
git = ["git", "-c", "user.name=Dev", "-c", "user.email=dev@example.com"]
for words in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "chore: start"]):
    subprocess.run([*git, *words], cwd=SAMPLE, check=True)

with sync_playwright() as pw:
    b = pw.chromium.launch()
    p = b.new_page(viewport={"width": 1440, "height": 900}, color_scheme="light")
    broken = []
    p.on("pageerror", lambda error: broken.append(str(error)))
    p.context.add_cookies([{"name": "banco_language", "value": "it", "url": URL}])
    p.set_default_timeout(8000)
    expect.set_options(timeout=8000)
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

    def change(**values):
        """The settings of the project, as its dialog would save them."""
        token = next(x["value"] for x in p.context.cookies() if x["name"] == "banco_csrf")
        assert p.request.patch(f"{URL}api/projects/1/", data=values, headers={"X-CSRFToken": token}).ok
        p.reload()
        p.locator("#message").wait_for()

    program = {"name": "Avvio", "type": "python", "command": "manage.py", "interpreter": ""}
    change(run_configs=[program])
    dialog = p.locator("dialog[open]")
    run = p.locator('.icon.go[aria-label="Esegui"]')
    screen = p.locator(".xterm-rows:visible")
    choice = dialog.locator("button", has_text="Scegli dove gira")

    def ends(python=r"\d+, \d+"):
        """In the terminal: the line of the command does not have these words."""
        expect(screen).to_contain_text(re.compile(rf"started with \({python}\) the-end"), timeout=60000)

    for name, files, said in CASES:
        folder(files)
        if said is None:
            run.click()
            ends()
            check(f"{name}: it starts", dialog.count() == 0)
            p.reload()
            p.locator("#message").wait_for()
            continue
        with p.expect_response("**/interpreters/"):
            run.click()
        expect(dialog.locator("h2")).to_have_text("Il progetto non può ancora partire")
        text = dialog.inner_text()
        check(f"{name}: what is missing and what to do", all(x in text for x in said), [x for x in said if x not in text] or "")
        check(f"{name}: no words of the interpreter", "Traceback" not in text and "No module" not in text)
        p.wait_for_timeout(200)
        check(f"{name}: a place is offered only when there is one", choice.count() == ("web, worker" in said))
        p.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        check(f"{name}: the keyboard goes back to the button", run.evaluate("(e) => e === document.activeElement"))

    # While it looks for what is missing the button waits, and who uses the keyboard still sees where it is.
    folder(LIST)
    waiting = []
    p.route("**/run-line/", waiting.append)
    run.focus()
    p.keyboard.press("Enter")
    expect(run).to_have_attribute("aria-disabled", "true")
    for theme in ("dark", "light"):
        p.emulate_media(color_scheme=theme)
        p.wait_for_timeout(150)
        ring = run.evaluate(RING_CONTRAST)
        check(f"{theme}: while it waits the ring of the keyboard does not fade", ring >= 3, ring)
    check("and its picture does", run.locator("svg").evaluate(LEFT) == 0.45, run.locator("svg").evaluate(LEFT))
    # The debugger may be closed for another reason too: it does not fade twice.
    left = p.locator('.icon.go[aria-label="Debug"]').evaluate("(e) => { e.disabled = true; const all = getComputedStyle(e).opacity * getComputedStyle(e.firstElementChild).opacity; e.disabled = false; return all; }")
    check("a button that waits and cannot be used fades once", left == 0.45, left)
    for route in waiting:
        route.continue_()
    p.unroute("**/run-line/")
    expect(dialog.locator("h2")).to_have_text("Il progetto non può ancora partire")
    p.keyboard.press("Escape")

    # The debugger stops in the same way, and does not say that it started.
    p.keyboard.press("Shift+F9")
    expect(dialog.locator("h2")).to_have_text("Il progetto non può ancora partire")
    p.keyboard.press("Escape")

    # A command written by hand is of who writes it.
    change(run_configs=[program | {"type": "shell", "command": "python3 manage.py"}])
    run.click()
    ends()
    check("a command written by hand starts", dialog.count() == 0)
    change(run_configs=[program])

    # Every width and both themes, with a list as long as a real one.
    folder({"requirements.txt": "".join(f"banco-nobody-{n}=={n}.0\n" for n in range(80)), "docker-compose.local.yml": COMPOSE, "Dockerfile": "FROM ubuntu:24.04\n"})
    run.click()
    choice.wait_for()
    titles = dialog.locator("strong").all_inner_texts()
    check("the two ways have a title", titles == ["Con Docker", "Senza Docker", "Pacchetti che mancano"], titles)
    weights = {item.evaluate("(e) => getComputedStyle(e).fontWeight") for item in dialog.locator("strong").all()}
    check("the titles have the weight of every other title", weights == {"600"}, weights)
    labels = [item.get_attribute("aria-label") for item in dialog.locator(".code button").all()]
    check("the two texts to copy have different names", labels == ["Copia i comandi", "Copia l'elenco"], labels)
    for theme in ("light", "dark"):
        p.emulate_media(color_scheme=theme)
        for width in (320, 375, 768, 1024, 1280, 1440):
            p.set_viewport_size({"width": width, "height": 800})
            p.wait_for_timeout(150)
            check(f"{theme} {width}: nothing is cut", not (cut := p.evaluate(CUT)), cut or "")
            check(f"{theme} {width}: the way on is in sight", within(choice, dialog) <= 0, within(choice, dialog))
            check(f"{theme} {width}: no line goes by under it", p.evaluate(UNDER) <= 0, p.evaluate(UNDER))
            if width in (375, 1440):
                p.screenshot(path=OUT / f"start-{theme}-{width}.png")
        if AXE:
            p.evaluate(Path(AXE).read_text())
            wrong = p.evaluate("async () => (await axe.run('dialog')).violations.map((v) => `${v.id}: ${v.nodes[0].html.slice(0, 80)}`)")
            check(f"{theme}: axe finds nothing", not wrong, wrong or "")
    # A page made four times larger, from the keyboard: what has it is not behind the button.
    for width, height in ((427, 240), (320, 256)):
        p.set_viewport_size({"width": width, "height": height})
        dialog.locator("button").first.focus()
        behind, met = [], set()
        for _ in range(8):
            p.keyboard.press("Tab")
            p.wait_for_timeout(80)
            if found := p.evaluate(SEEN):
                name, seen, enough = found
                met.add(name)
                if seen < enough:
                    behind.append((name, seen))
        check(f"{width}x{height}: what has the keyboard can be seen", {"Copia i comandi", "Copia l'elenco", "Scegli dove gira"} <= met and not behind, behind or met)
    p.set_viewport_size({"width": 1440, "height": 900})
    p.keyboard.press("Escape")

    # The windows that ask the project explain first, and then give the error.
    folder(LIST)
    p.click('[aria-label="Altre finestre"]')
    p.click('.menu [role=menuitem]:has-text("Endpoint")')
    window = p.locator(".window", has=p.locator("header", has_text="Endpoint"))
    expect(window).to_contain_text("mancano 2 pacchetti")
    text = window.inner_text()
    check("Endpoints explains, then gives the error", text.index("mancano 2") < text.index("No module named 'banco_not_there'") and "Traceback" not in text)
    way = p.locator("button", has_text="Scegli dove gira")
    p.wait_for_timeout(1000)
    check("without a container there is no way to one", way.count() == 0)
    p.screenshot(path=OUT / "start-endpoints.png")
    p.click('[aria-label="Altre finestre"]')
    p.click('.menu [role=menuitem]:has-text("Database")')
    p.locator("details.warn summary").click()
    expect(p.locator("details.warn")).to_contain_text("mancano 2 pacchetti")
    check("Database explains", "Traceback" not in p.locator("details.warn").inner_text())
    p.screenshot(path=OUT / "start-database.png")
    ring = p.locator('.db-side [aria-label="Aggiungi connessione"]').evaluate(RING)
    check("the ring of the first button of Database is whole", ring >= 0, ring)
    side, last = p.locator(".db-side"), p.locator("details.warn .explained > :last-child")
    for width in (1024, 1280, 1440):
        p.set_viewport_size({"width": width, "height": 900})
        side.hover()
        p.mouse.wheel(0, 4000)
        p.wait_for_timeout(200)
        check(f"Database {width}: the wheel gets to the last line", within(last, side) <= 0, within(last, side))
    # An environment of its own is to complete: a service is no answer, not even one with the name of what is missing.
    folder({"requirements.txt": "banco-not-there==1.0\n", "compose.yaml": f"services:\n  banco-not-there:\n    image: {IMAGE}\n"})
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", SAMPLE / ".venv"], check=True)
    for name, place in (("Endpoints", window), ("Database", p.locator("details.warn"))):
        with p.expect_response("**/interpreters/"):
            place.locator("button", has_text="Riprova").click()
        expect(place).to_contain_text("ambiente del progetto manca banco-not-there")
        p.wait_for_timeout(300)
        check(f"{name}, with an environment of its own: no place is offered", place.locator("button", has_text="Scegli dove gira").count() == 0)
    folder(LIST | {"docker-compose.local.yml": COMPOSE})
    p.locator("details.warn button", has_text="Riprova").click()
    expect(p.locator("details.warn")).to_contain_text("Con Docker")
    window.locator("button", has_text="Riprova").click()
    expect(window).to_contain_text("Con Docker")
    where = p.locator("#p-interpreter")
    for place, name in ((window, "Endpoints"), (p.locator("details.warn"), "Database")):
        there = place.locator("button", has_text="Scegli dove gira")
        p.wait_for_timeout(1000)  # it comes when the places are known
        check(f"{name}: the way is not the main button of the window", there.count() == 1 and not there.evaluate(MAIN))
        there.click() if there.count() else None
        check(f"{name} has the way to choose it", where.count() == 1 and where.evaluate("(e) => e === document.activeElement"))
        p.keyboard.press("Escape")
        expect(dialog).to_have_count(0)

    gap = p.locator("details.warn").evaluate(GAP)
    check("Database: the buttons are apart from the text", gap >= 8, gap)
    after = p.locator(".db-side").evaluate("side => parseFloat(getComputedStyle(side).rowGap)")
    check("and from what comes after them", after >= 8, after)

    # From the explanation to a program that runs, in a real container.
    run.click()
    check("in the dialog the way is the main button", choice.evaluate(MAIN))
    choice.click()
    where.wait_for()
    p.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    p.wait_for_timeout(100)
    check("leaving the second dialog, the keyboard goes back to the button", run.evaluate(HELD))
    run.click()
    choice.click()
    check("the choice is where the keyboard is", where.evaluate("(e) => e === document.activeElement"))
    expect(where.locator("option", has_text="servizio web")).to_have_count(1)
    where.select_option("compose:web")
    held = []
    p.route("**/databases/", held.append)
    dialog.locator(".primary").first.click()
    expect(dialog).to_have_count(0)
    p.wait_for_timeout(500)
    check("saving the second dialog, the keyboard goes back to the button", run.evaluate(HELD))
    told = p.locator(".db-side").inner_text()
    check("Database says that it reads again, and drops the old advice", "Leggo i database" in told and "mancano 2" not in told, told[:80])
    for route in held:
        route.continue_()
    p.unroute("**/databases/")
    expect(window).not_to_contain_text("mancano 2 pacchetti", timeout=60000)
    expect(p.locator("details.warn")).not_to_contain_text("mancano 2 pacchetti", timeout=60000)
    with p.expect_response("**/run-line/") as answer:
        run.click()
    line = answer.value.json()["text"]
    try:
        ends("3, 13")
        check("the program runs in the service that was chosen", True)
        p.screenshot(path=OUT / "start-container.png")
        # A configuration may have a place of its own, which wins over the one of the project: the way leads there.
        change(run_configs=[program | {"interpreter": "local"}])
        run.click()
        text = dialog.inner_text()
        check("the advice does not name a place that would change nothing", "impostazioni del progetto" not in text and "in quale servizio" in text, text[:200])
        choice.click()
        where = p.locator("#c-where")
        check("from its own place, the way leads to the configuration", where.count() == 1 and where.evaluate("(e) => e === document.activeElement"))
        if where.count():
            where.select_option("compose:web")
            dialog.locator(".primary").first.click()
            expect(dialog).to_have_count(0)
            with p.expect_response("**/run-line/") as answer:
                run.click()
            p.wait_for_timeout(500)
            check("and following it the program starts", answer.value.ok and dialog.count() == 0)
        # Two choices, one after the other: Database is of the last, whatever answers first.
        p.click('[aria-label="Altre finestre"]')
        p.click('.menu [role=menuitem]:has-text("Database")')
        p.locator(".db-side").wait_for()
        p.wait_for_timeout(500)
        p.screenshot(path=OUT / "start-two-choices.png")
        held = []
        p.route("**/databases/", held.append)
        for place in ("local", "compose:worker"):
            p.click('footer [title="Interprete del progetto"]')
            p.locator("#p-interpreter").select_option(place)
            dialog.locator(".primary").first.click()
            expect(dialog).to_have_count(0)
            p.wait_for_timeout(500)
        check("every choice reads the databases", len(held) == 2, len(held))
        for said, route in reversed([*zip(("of the first", "of the last"), held, strict=False)]):
            route.fulfill(json={"connections": [], "problem": said})
            p.wait_for_timeout(300)
        p.unroute("**/databases/")
        told = p.locator("details.warn").text_content()
        check("Database is of the last choice", "of the last" in told, told)
        # A command that a window proposes goes with its dialog, also by the way to the places.
        empty = {"key": "django:default", "name": "db", "engine": "sqlite", "origin": "django"}
        found = {"connections": [empty], "problem": ""}
        p.route("**/databases/", lambda route: route.fulfill(json=[] if route.request.method == "POST" else found))
        change(interpreter="local")
        p.locator(".db-side button", has_text="Esegui le migrazioni").click()
        check("the dialog has the command that was proposed", p.locator("#manage").input_value() == "migrate")
        choice.click()
        p.locator("#p-interpreter").wait_for()
        p.keyboard.press("Escape")
        expect(dialog).to_have_count(0)
        p.click("button.branch")
        p.locator("#branch-filter").wait_for()
        check("and the next dialog does not", p.locator("#new-branch").count() == 0)
        p.unroute("**/databases/")
    finally:
        name = re.search(r"-p (\S+)", line)[1]
        down = ["docker", "compose", "-p", name, "-f", "docker-compose.local.yml", "down"]
        subprocess.run(down, cwd=SAMPLE, check=True, capture_output=True)
    check("the page has no errors", not broken, broken or "")
    b.close()

print("failed:", failed)
raise SystemExit(bool(failed))
