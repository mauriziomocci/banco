"""A project that cannot start yet: what is missing, the ways to have it, and a real container when one is chosen."""

import os
import re
import shutil
import subprocess
from pathlib import Path

from measure import CUT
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


def within(part, whole):
    """How many pixels of the part are under the edge of what contains it."""
    inside, around = part.bounding_box(), whole.bounding_box()
    return round(inside["y"] + inside["height"] - around["y"] - around["height"])


def folder(files):
    for path in SAMPLE.iterdir():
        if path.name not in {".git", "manage.py"}:
            path.unlink()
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

    # The debugger stops in the same way, and does not say that it started.
    folder(LIST)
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
    labels = [item.get_attribute("aria-label") for item in dialog.locator(".code button").all()]
    check("the two texts to copy have different names", labels == ["Copia i comandi", "Copia l'elenco"], labels)
    for theme in ("light", "dark"):
        p.emulate_media(color_scheme=theme)
        for width in (320, 375, 768, 1024, 1280, 1440):
            p.set_viewport_size({"width": width, "height": 800})
            p.wait_for_timeout(150)
            check(f"{theme} {width}: nothing is cut", not (cut := p.evaluate(CUT)), cut or "")
            check(f"{theme} {width}: the way on is in sight", within(choice, dialog) <= 0, within(choice, dialog))
            if width in (375, 1440):
                p.screenshot(path=OUT / f"start-{theme}-{width}.png")
        if AXE:
            p.evaluate(Path(AXE).read_text())
            wrong = p.evaluate("async () => (await axe.run('dialog')).violations.map((v) => `${v.id}: ${v.nodes[0].html.slice(0, 80)}`)")
            check(f"{theme}: axe finds nothing", not wrong, wrong or "")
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
    p.screenshot(path=OUT / "start-endpoints.png")
    p.click('[aria-label="Altre finestre"]')
    p.click('.menu [role=menuitem]:has-text("Database")')
    p.locator("details.warn summary").click()
    expect(p.locator("details.warn")).to_contain_text("mancano 2 pacchetti")
    check("Database explains", "Traceback" not in p.locator("details.warn").inner_text())
    p.screenshot(path=OUT / "start-database.png")
    side, last = p.locator(".db-side"), p.locator("details.warn .explained > :last-child")
    for width in (1024, 1280, 1440):
        p.set_viewport_size({"width": width, "height": 900})
        side.hover()
        p.mouse.wheel(0, 4000)
        p.wait_for_timeout(200)
        check(f"Database {width}: the wheel gets to the last line", within(last, side) <= 0, within(last, side))
    folder(LIST | {"docker-compose.local.yml": COMPOSE})
    p.locator("details.warn button", has_text="Riprova").click()
    expect(p.locator("details.warn")).to_contain_text("Con Docker")
    window.locator("button", has_text="Riprova").click()
    expect(window).to_contain_text("Con Docker")

    # From the explanation to a program that runs, in a real container.
    run.click()
    choice.click()
    where = p.locator("#p-interpreter")
    check("the choice is where the keyboard is", where.evaluate("(e) => e === document.activeElement"))
    expect(where.locator("option", has_text="servizio web")).to_have_count(1)
    where.select_option("compose:web")
    dialog.locator(".primary").first.click()
    expect(dialog).to_have_count(0)
    expect(window).not_to_contain_text("mancano 2 pacchetti", timeout=60000)
    expect(p.locator("details.warn")).not_to_contain_text("mancano 2 pacchetti", timeout=60000)
    check("the windows ask again where it was chosen", True)
    with p.expect_response("**/run-line/") as answer:
        run.click()
    line = answer.value.json()["text"]
    try:
        ends("3, 13")
        check("the program runs in the service that was chosen", True)
        p.screenshot(path=OUT / "start-container.png")
    finally:
        name = re.search(r"-p (\S+)", line)[1]
        down = ["docker", "compose", "-p", name, "-f", "docker-compose.local.yml", "down"]
        subprocess.run(down, cwd=SAMPLE, check=True, capture_output=True)
    check("the page has no errors", not broken, broken or "")
    b.close()

print("failed:", failed)
raise SystemExit(bool(failed))
