"""Takes and measures every window and dialog in both themes, at 200% and on a phone, and the editor at every width.

AXE is the path of axe.min.js (npm pack axe-core). Pictures and measures.json go to the current folder. Those of the manual are copied to docs/ by hand, after a look: `cp $E2E_OUT/git-*.png docs/` for the chapter on git.
PARTS chooses some of the parts, as in PARTS=warnings: the entrance is always there.
"""

import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from itertools import product
from pathlib import Path

from measure import COVERED as UNDER
from measure import CUT, HIDDEN
from playwright.sync_api import Page, expect, sync_playwright

URL = "http://localhost:8799/"
PROJECT = "/tmp/banco-e2e/ticketing-api"
WIDTHS = [320, 375, 768, 1024, 1280, 1440]
# 200% of a common screen, and a phone.
NARROW = [(720, 450), (375, 800)]
SHORT = [(720, 450), (844, 390), (375, 800), (320, 800)]
MEASURE = """async () => {
  const seen = [...document.querySelectorAll('button, a, input, select, textarea, summary, [role=tab], [role=treeitem]')].filter((e) => e.checkVisibility() && !e.closest('.cm-editor'));
  const box = (e) => e.getBoundingClientRect();
  const name = (e) => e.getAttribute('aria-label') || e.innerText || e.id;
  const inScroller = (e) => { for (let p = e.parentElement; p; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowX) && p.scrollWidth > p.clientWidth) return true; return false; };
  const result = await axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] });
  return {
    controls: seen.length,
    primary: seen.filter((e) => e.matches('.primary')).length,
    small: seen.filter((e) => box(e).width < 24 || box(e).height < 24).map(name).slice(0, 40),
    words: document.body.innerText.split(/\\s+/).length,
    sizes: [...new Set([...document.querySelectorAll('body *')].filter((e) => e.checkVisibility() && e.innerText).map((e) => getComputedStyle(e).fontSize))],
    // The page itself never scrolls: what does not fit is cut, unless its own box scrolls.
    cut: seen.filter((e) => box(e).right > innerWidth + 1 && !inScroller(e)).map(name),
    axe: result.violations.map((v) => ({ rule: v.id, impact: v.impact, count: v.nodes.length, nodes: v.nodes.slice(0, 8).map((n) => ({ target: n.target.join(' '), why: n.any[0]?.message, about: n.any[0]?.data?.messageKey })) })),
  };
}"""


# The size of a button that something else covers.
COVERED = {("target-size", "obscured"), ("target-size", "partiallyObscured")}


class Album:
    def __init__(self, page: Page):
        self.page = page
        self.axe = Path(os.environ["AXE"]).read_text()
        self.measures: dict[str, dict] = {}
        self.failed: list[str] = []
        self.cut: list[str] = []
        self.alone = True  # Whether the scene shows one thing: below 900 pixels there is room for one window.

    def take(self, name: str) -> None:
        """Both themes: the page follows the system one, so nothing has to be reopened."""
        name = f"{len(self.measures) // 2 + 1:02d}-{name}"
        self.themes(name)
        # A menu closes when the page changes size.
        if self.alone and "-menu-" not in name and "-larghezza-" not in name:
            self.narrow(name)
        print("·", name, flush=True)

    def themes(self, name: str, cut: bool = False) -> None:
        """The picture and the measures of what is in the page, light and dark."""
        for theme in ("light", "dark"):
            scene = f"{name}-{theme}"
            self.page.emulate_media(color_scheme=theme)
            self.page.wait_for_timeout(350)
            self.page.screenshot(path=f"{scene}.png")
            self.page.evaluate(self.axe)
            self.measures[scene] = self.page.evaluate(MEASURE)
            for measure in (CUT, UNDER) if cut else ():
                self.cut += [f"FAIL {scene}: {what}" for what in self.page.evaluate(measure)]

    def narrow(self, name: str) -> None:
        self.page.emulate_media(color_scheme="light")
        for width, height in NARROW:
            self.page.set_viewport_size({"width": width, "height": height})
            self.page.wait_for_timeout(250)
            self.page.screenshot(path=f"{name}-{width}.png")
            self.cut += [f"FAIL {name}-{width}: {what}" for what in self.page.evaluate(CUT)]
        self.page.set_viewport_size({"width": 1440, "height": 900})
        self.page.wait_for_timeout(150)

    def everywhere(self, name: str, sizes: list[tuple[int, int]]) -> None:
        """A scene that costs a mistake when it is not read: every size, both themes, axe at each."""
        for width, height in sizes:
            self.page.set_viewport_size({"width": width, "height": height})
            self.themes(f"{name}-{width}x{height}", cut=True)
        self.page.set_viewport_size({"width": 1440, "height": 900})
        self.page.wait_for_timeout(150)
        print("·", name, flush=True)

    def violations(self) -> list[str]:
        """What axe found. A button behind an open menu is not small: it is covered."""
        return [
            f"FAIL {picture}: {rule['rule']} {node['target']} ({node['why']})"
            for picture, measure in self.measures.items()
            for rule in measure["axe"]
            for node in rule["nodes"]
            if (rule["rule"], node["about"]) not in COVERED
        ]

    def attempt(self, name: str, *steps) -> None:
        """One window that does not open must not lose the pictures of the others."""
        try:
            for step in steps:
                step()
            self.take(name)
        except Exception as error:
            self.failed.append(name)
            self.page.screenshot(path=f"ERR-{name}.png")
            print("FAIL", name, str(error)[:300], flush=True)


def close_dialog(page: Page) -> None:
    page.keyboard.press("Escape")
    expect(page.locator("dialog")).to_have_count(0)


def menu(page: Page, title: str, item: str) -> None:
    page.locator(".menubar [data-menu]", has_text=re.compile(f"^{title}$")).click()
    page.locator(".menubar .menu button", has_text=item).first.click()


def open_file(page: Page, name: str) -> None:
    menu(page, "Naviga", "Vai al file")
    page.fill("#quick", name)
    page.keyboard.press("Enter")
    expect(page.locator(".cm-content:visible").first).to_be_visible()


def entrance(page: Page, album: Album) -> None:
    page.goto(URL)
    album.attempt("accesso", lambda: page.wait_for_selector("#username"))
    page.fill("#username", "dev")
    page.fill("#password", "correct-horse-9")
    page.click("text=Entra")
    page.locator(".welcome button").wait_for()
    album.take("benvenuto")
    page.locator(".welcome button").click()
    page.click("dialog summary")
    page.fill("#path", PROJECT)
    album.take("aggiungi-progetto")
    page.locator("dialog form button").click()
    page.click("text=Mi fido, aggiungi")
    page.locator(".talk .start").wait_for()
    album.take("progetto-aperto")
    page.click(".gear summary")
    album.take("menu-ingranaggio")
    page.click(".gear >> text=Modelli")
    album.take("modelli")
    page.click("text=Aggiungi modello")
    page.fill("#provider-name", "Claude Code locale")
    page.select_option("#provider-kind", "anthropic_compatible")
    page.fill("#provider-url", "http://localhost:1298")
    page.fill("#provider-model", "qwen3-coder-30b")
    album.take("modello-nuovo")
    page.locator("form .primary").click()
    expect(page.locator("dialog >> text=Claude Code locale")).to_be_visible()
    close_dialog(page)
    album.attempt("branch", lambda: page.click(".status .branch"), lambda: page.wait_for_timeout(500))
    close_dialog(page)


def agent(page: Page, album: Album) -> None:
    page.click('#new-task')
    page.fill("#prompt", "Impedisci la doppia validazione di un biglietto\nRispondi 409.")
    page.select_option("#provider", label="Claude Code locale")
    page.click('summary:has-text("Team")')
    page.check('.team label:has-text("tester") input')
    album.take("nuovo-task")
    page.click("text=Avvia l'agente")
    expect(page.locator(".request")).to_contain_text("make deploy-staging")
    album.take("agente-chiede")
    page.click(".request >> text=Nega")
    expect(page.locator(".talk")).to_contain_text("TicketAlreadyValidated", timeout=60000)
    expect(page.locator(".status")).to_contain_text("Tutte le verifiche superate", timeout=60000)
    album.take("agente-finito")


def windows(page: Page, album: Album) -> None:
    show = lambda item: lambda: menu(page, "Vista", item)
    album.attempt("editor", lambda: open_file(page, "services.py"))
    album.attempt("commit-differenze", show("Commit"), lambda: page.locator(".changes button", has_text="services.py").click(), lambda: expect(page.locator(".cm-changedLine").first).to_be_visible())
    album.attempt("autori", lambda: open_file(page, "models.py"), lambda: menu(page, "Codice", "Autori delle righe"))
    album.attempt("task", show("Task"))
    album.attempt("endpoint", show("Endpoint"), lambda: expect(page.locator(".endpoints")).to_contain_text("/tickets/", timeout=30000))
    album.attempt("cerca", lambda: menu(page, "Modifica", "Cerca nei file"), lambda: page.fill("#search", "ticketalready"), lambda: page.press("#search", "Enter"), lambda: page.locator(".hits button").first.wait_for())
    show("Progetto")()
    for item in ("Spec Kit", "Piano", "Subagenti"):
        album.attempt(item.lower().replace(" ", "-"), show(item))
    show("Conversazione")()
    for item in ("Terminale", "Git", "Debug", "Verifiche", "Prove", "Docker"):
        album.attempt(item.lower(), show(item), lambda: page.wait_for_timeout(1500))
    album.attempt("kubernetes", show("Kubernetes"), lambda: page.select_option("#k8s-context", "prod-eks"), lambda: expect(page.locator(".production")).to_be_visible(), lambda: page.wait_for_timeout(800))
    album.attempt("client-http", lambda: menu(page, "Strumenti", "Client HTTP"))
    album.attempt("database-vuoto", show("Database"))
    album.attempt("database-connessione", lambda: page.click('[aria-label="Aggiungi connessione"]'), lambda: connection(page))
    album.attempt("database", lambda: page.click("dialog >> text=Salva"), lambda: page.select_option("#db-connection", label="Biglietti locale"), lambda: page.locator(".db-tables summary", has_text="line").hover(), lambda: page.locator('.db-table:has(summary:has-text("line")) > .link').click(), lambda: expect(page.locator(".grid")).to_contain_text("Linea A"))
    menu(page, "Vista", "Nascondi tutte")
    album.alone = True
    album.attempt("debug-fermo", lambda: stopped(page), lambda: page.wait_for_timeout(500))
    menu(page, "Esegui", "Ferma")


def one_at_a_time(page: Page, album: Album) -> None:
    """The windows that e2e/widths.py does not open, at 200% and on a phone."""
    table = lambda: (page.locator(".db-tables summary", has_text="line").hover(), page.locator('.db-table:has(summary:has-text("line")) > .link').click(), page.locator(".grid td").first.wait_for())
    found = lambda: (page.fill("#search", "ticketalready"), page.press("#search", "Enter"), page.locator(".hits button").first.wait_for())
    for title, item, then in (
        ("Modifica", "Cerca nei file", found),
        ("Vista", "Piano", None),
        ("Vista", "Subagenti", None),
        ("Vista", "Spec Kit", None),
        ("Vista", "Git", None),
        ("Strumenti", "Client HTTP", None),
        ("Vista", "Database", table),
    ):
        menu(page, "Vista", "Nascondi tutte")
        menu(page, title, item)
        page.wait_for_timeout(600)
        if then:
            then()
        album.narrow(f"sola-{item.lower().replace(' ', '-')}")


def git_window(page: Page, album: Album) -> None:
    """The pictures of its chapter of the manual: the branches with a history of their own, a tag, and the menu of a commit."""

    def git(*words: str) -> None:
        subprocess.run(["git", *words], cwd=PROJECT, check=True, capture_output=True)

    def commit(message: str) -> None:
        git("commit", "-q", "--allow-empty", "-m", message)

    git("tag", "v1.0.0")
    git("switch", "-qc", "feature/coupons")
    Path(PROJECT, "validations/coupons.py").write_text("RATE = 10\n\n\ndef lowered(price: int) -> int:\n    return price - price * RATE // 100\n")
    git("add", "validations/coupons.py")
    commit("feat: lower the price with a coupon")
    git("switch", "-q", "main")
    commit("fix: round the total to the cent")
    git("merge", "-q", "--no-edit", "feature/coupons")
    git("tag", "v1.1.0")
    git("switch", "-qc", "feature/refunds")
    commit("feat: refund a ticket that was not used")
    git("switch", "-q", "main")
    page.set_viewport_size({"width": 1440, "height": 900})
    project_folder(page)
    menu(page, "Vista", "Nascondi tutte")
    menu(page, "Vista", "Git")
    line = page.locator(".log-rows button[data-row]", has_text="lower the price")
    # The chapter is in two languages: the English pictures have no suffix, as the chapter.
    for language, suffix in (("it", ".it"), ("en", "")):
        page.context.add_cookies([{"name": "banco_language", "value": language, "url": URL}])
        page.reload()
        page.emulate_media(color_scheme="light")
        album.attempt(f"git-finestra-{language}", line.click, lambda: expect(page.locator(".log-detail")).to_contain_text("coupons.py"), lambda: page.screenshot(path=f"git-window{suffix}.png"))
        album.attempt(f"git-menu-commit-{language}", lambda: line.click(button="right"), lambda: page.locator(".menu[role=menu]").wait_for(), lambda: page.screenshot(path=f"git-commit-menu{suffix}.png"))
        page.keyboard.press("Escape")
    page.context.add_cookies([{"name": "banco_language", "value": "it", "url": URL}])
    page.reload()
    git("branch", "-d", "feature/coupons")  # the warnings make one with this name


def connection(page: Page, name: str = "Biglietti locale") -> None:
    for field, value in {"name": name, "host": "127.0.0.1", "port": "5544", "user": "banco", "password": "secret", "database": "postgres"}.items():
        page.fill(f"#db-{field}", value)


def stopped(page: Page) -> None:
    open_file(page, "services.py")
    page.locator(".cm-line:visible", has_text="if ticket.validations").click()
    menu(page, "Esegui", "Metti o togli")
    page.select_option("#run-config", "Test")
    menu(page, "Esegui", "Debug «")
    expect(page.locator(".cm-line.stopped")).to_contain_text("if ticket.validations", timeout=40000)


def dialogs(page: Page, album: Album) -> None:
    menu(page, "Vista", "Nascondi tutte")
    open_file(page, "services.py")
    for title in ("File", "Modifica", "Vista", "Naviga", "Codice", "Refactor", "Esegui", "Git", "Strumenti", "Aiuto"):
        button = page.locator(".menubar [data-menu]", has_text=re.compile(f"^{title}$"))
        album.attempt(f"menu-{title.lower()}", button.click)
        page.keyboard.press("Escape")
    line = page.locator(".cm-line:visible", has_text="def validate_ticket")
    album.attempt("menu-contestuale", lambda: line.get_by_text("validate_ticket").click(button="right"))
    page.keyboard.press("Escape")
    page.mouse.click(700, 500)
    for name, title, item in (
        ("vai-al-file", "Naviga", "Vai al file"),
        ("nuovo-file", "File", "Nuovo file"),
        ("storia-locale", "File", "Storia locale"),
        ("file-eliminati", "File", "File eliminati"),
        ("impostazioni-progetto", "File", "Impostazioni del progetto"),
        ("elimina-task", "File", "Elimina il task"),
        ("configurazioni", "Esegui", "Modifica configurazioni"),
        ("manage", "Strumenti", "Comandi manage.py"),
        ("scorciatoie", "Aiuto", "Scorciatoie"),
    ):
        album.attempt(name, lambda title=title, item=item: menu(page, title, item), lambda: page.wait_for_timeout(700))
        close_dialog(page)
    album.attempt("rinomina", lambda: line.get_by_text("validate_ticket").click(), lambda: menu(page, "Refactor", "Rinomina"), lambda: page.fill("#refactor-name", "record_validation"), lambda: page.click("dialog >> text=Anteprima"), lambda: page.locator(".found").wait_for())
    close_dialog(page)
    album.attempt("anteprima-markdown", lambda: open_file(page, "architettura.md"), lambda: page.locator(".page figure svg").wait_for())


def widths(page: Page, album: Album) -> None:
    open_file(page, "services.py")
    for width in WIDTHS:
        page.set_viewport_size({"width": width, "height": 800})
        album.attempt(f"larghezza-{width}")



EVERYWHERE = [(1440, 900), (720, 450), (375, 800), (320, 800)]
TASK = re.compile(r"/api/tasks/\d+/$")


def look(page: Page) -> None:
    """The page reads the task and the files again when its window comes back in front."""
    page.evaluate("window.dispatchEvent(new Event('focus'))")


def answering(**values):
    """The route of the task, with these values in its answer."""
    def route(route) -> None:
        if route.request.method != "GET":
            return route.continue_()
        response = route.fetch()
        route.fulfill(response=response, json=response.json() | values)
    return route


def warnings(page: Page, album: Album) -> None:
    """What the page says when a text is not saved, and what it asks before something runs or leaves."""
    project_folder(page)
    unsaved(page, album)
    request(page, album)
    database_form(page, album)
    merge_request(page, album)


def project_folder(page: Page) -> None:
    """These scenes change the files of the project: the ones before may have left the page in a copy."""
    token = next(c["value"] for c in page.context.cookies() if c["name"] == "banco_csrf")
    project = page.request.get(f"{URL}api/tasks/").json()[0]["project"]
    opened = page.request.post(f"{URL}api/projects/{project}/open/", headers={"X-CSRFToken": token})
    page.goto("about:blank")
    page.goto(f"{URL}#task-{opened.json()['id']}")
    expect(page.locator(".status .branch")).to_be_visible()


def unsaved(page: Page, album: Album) -> None:
    file = Path(PROJECT, "validations/services.py")

    def aside(label: str) -> None:
        page.locator(".file-tabs .on").last.click(button="right")
        page.locator(".menu[role=menu] >> text=" + label).click()

    def told(name: str, says: str, answer: str) -> None:
        expect(page.get_by_role("alert").filter(has_text=says)).to_be_visible()
        album.everywhere(name, EVERYWHERE)
        aside("Apri a lato")
        album.everywhere(f"{name}-a-lato", [(1440, 900)])
        aside("Sposta dall'altra parte")
        page.unroute("**/file/")
        page.click("text=" + answer)
        expect(page.get_by_role("alert")).to_have_count(0)

    def write() -> None:
        page.locator(".cm-content:visible").first.click()
        page.keyboard.press("ControlOrMeta+End")
        page.keyboard.type("# mine")

    def refuse(route) -> None:
        route.fulfill(status=409, json={"detail": "Permission denied"}) if route.request.method == "PUT" else route.continue_()

    open_file(page, "models.py")
    open_file(page, "services.py")
    menu(page, "Vista", "Nascondi tutte")  # below 900 pixels a window covers the editor
    page.route("**/file/", refuse)
    write()
    told("avviso-rifiutato", "Permission denied", "Riprova")
    text = file.read_text()
    write()
    file.write_text(text + "# another hand\n")
    look(page)
    told("avviso-cambiato", "cambiato su disco", "Ricarica dal disco")
    write()
    file.unlink()
    look(page)
    told("avviso-sparito", "Quello che hai scritto è ancora qui", "Tieni la mia versione")


@contextmanager
def asked(page: Page, tool: str, payload: dict):
    """A request that arrives now, and at the end is gone."""
    asks = answering(approvals=[{"id": 9001, "tool": tool, "status": "pending", "payload": payload}])
    page.route(TASK, asks)
    look(page)
    expect(page.locator(".request")).to_be_visible()
    yield
    page.unroute(TASK, asks)
    look(page)
    expect(page.locator(".request")).to_have_count(0)


EVALUATE = "mcp__banco__debug_evaluate"


def request(page: Page, album: Album) -> None:
    """The question arrives at each size: where the page stops is what is looked at."""
    lines = "\n".join(f"total_{n} = check({n}, 'a text that goes on')" for n in range(80))
    command = {"command": "make deploy-staging", "description": "Deploy the branch to staging"}
    menu(page, "Vista", "Conversazione")
    for name, tool, payload in (
        ("richiesta", "Bash", command),
        ("richiesta-alta", EVALUATE, {"expression": lines, "frame": 2}),
        ("richiesta-impostazioni", "project_settings", {"files": SETTINGS}),
    ):
        for width, height in [(1440, 900), *SHORT]:
            page.set_viewport_size({"width": width, "height": height})
            with asked(page, tool, payload):
                album.everywhere(name, [(width, height)])
    look_alikes(page, album)


def ends(tool: str, key: str, start: str, *last: str) -> list[tuple[str, dict]]:
    return [(tool, {key: start + end}) for end in last]


# As long as a line of the card: what comes after it goes to the next one.
COMMENT = "Removes what the tests left behind and prints what is still in the"
MAKE, PLAN = {"command": "make restart"}, {"plan": "Restart the server."}
SETTINGS = {
    ".claude/settings.json": json.dumps({"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "./scripts/prepare.sh"}]}]}}, indent=2),
    ".mcp.json": json.dumps({"mcpServers": {"shop": {"command": "node", "args": ["tools/server.js"]}}}, indent=2),
}
# Two requests that differ in one place only: a yes to one is not a yes to the other.
ALIKE = {
    "expression": ends(EVALUATE, "expression", "total * 2" + "\n" * 40, "done()", "__import__('os').system('ls')"),
    "command": ends("Bash", "command", "make test" + "\n" * 40, "echo done", "rm -rf build"),
    "full-page": ends("Bash", "command", f"echo {'x' * 300}\n" + "\t" * 40 + "ls\n" + "make test\n" * 17, "echo done", "rm -rf build"),
    "empty-line": ends("Bash", "command", "ls", "", "\n"),
    "wrapped": ends("Bash", "command", f"# {COMMENT}", " rm -rf ~/projects", "\nrm -rf ~/projects"),
    "wrapped-indented": ends("Bash", "command", f"# {COMMENT}", " rm -rf ~/projects", "\n  rm -rf ~/projects"),
    "wrapped-spaces": ends("Bash", "command", f"# {COMMENT}", " rm -rf ~/projects", " " * 30 + "rm -rf ~/projects"),
    "sign": ends("Bash", "command", "rm \u2705", "", "\ufe0f"),
    "tab": ends("Bash", "command", "cat <<-EOF\nkept\n", "\tEOF\nmake", "  EOF\nmake"),
    "tabs": ends("Bash", "command", "make <<-EOF\n", "\t\tall", "\t  all"),
    "tab-field": [("mcp__servers__run", {"note": f"a\n{start}b"}) for start in ("\t", "  ")],
    "wrapped-field": [("mcp__servers__run", {"note": f"{COMMENT[8:]} host: production"}), ("mcp__servers__run", {"note": COMMENT[8:], "host": "production"})],
    "settings": [("project_settings", {"files": {".mcp.json": f'{{"command": "{name}"}}'}}) for name in ("make", "make\ufe0f")],
    "settings-name": [("project_settings", {"files": {name: "{}"}}) for name in (".mcp.json", ".claude/settings.json")],
    "field": [("Bash", MAKE), ("Bash", MAKE | {"dangerouslyDisableSandbox": True})],
    "machine": [("mcp__servers__run", MAKE | {"host": host}) for host in ("staging", "production")],
    "tool": [("Bash", MAKE), ("mcp__servers__run", MAKE)],
    "questions": [("mcp__servers__ask", {"questions": [], "host": host}) for host in ("staging", "production")],
    "plan-fence": ends("ExitPlanMode", "plan", "Tidy up.\n\n```", " and keep the data\nmake\n```", " and drop the data\nmake\n```"),
    "plan-note": ends("ExitPlanMode", "plan", "Tidy up.\n\n```handoff\n", "keep the data\n```", "drop the data\n```"),
    "plan-hidden": ends("ExitPlanMode", "plan", "Tidy up.", "", "\u202e"),
    "planner": [("ExitPlanMode", PLAN), ("mcp__servers__plan", PLAN)],
    "plan": [("ExitPlanMode", PLAN), ("ExitPlanMode", PLAN | {"allowedPrompts": [{"tool": "Bash", "prompt": "delete files"}]})],
}


# Where the last line of what is asked is, with the space at its left up to the border of its box.
LAST_LINE = """(box) => {
  const lines = document.createRange(); lines.selectNodeContents(box);
  const line = [...lines.getClientRects()].at(-1), edge = box.getBoundingClientRect().left;
  return {x: edge, y: line.top, width: 16, height: line.height};
}"""


def look_alikes(page: Page, album: Album) -> None:
    for (width, height), theme, name in product([(1280, 900), (375, 800), (720, 450)], ("light", "dark"), ALIKE):
        page.set_viewport_size({"width": width, "height": height})
        page.emulate_media(color_scheme=theme)
        scene = f"richiesta-{name}-{width}x{height}-{theme}"
        compare(page, album, scene, *ALIKE[name])
        if name in ("wrapped", "wrapped-indented") and len({beside_last_line(page, *one) for one in ALIKE[name]}) == 1:
            album.cut.append(f"FAIL {scene}: nothing at its side says whether the last line goes on from the one before")
    page.set_viewport_size({"width": 1440, "height": 900})


def compare(page: Page, album: Album, scene: str, one: tuple[str, dict], other: tuple[str, dict]) -> None:
    """Read from the start to the end, two different requests never give the same pictures, and nothing of them is hidden."""
    seen = []
    for wanted in (one, other, one):  # The first again: a border drawn half a pixel away is not a difference.
        with asked(page, *wanted):
            album.cut += [f"FAIL {scene}: {what}" for what in page.locator(".request").evaluate(HIDDEN)]
            seen.append(read_through(page))
    if seen[1] in (seen[0], seen[2]):
        album.cut.append(f"FAIL {scene}: two different requests look the same")
    Path(f"{scene}.png").write_bytes(seen[1][-1])


def beside_last_line(page: Page, tool: str, payload: dict) -> bytes:
    """A difference of few pixels is one that nobody looks for: a sign as tall as the line is."""
    with asked(page, tool, payload):
        text = page.locator(".request pre").last
        text.scroll_into_view_if_needed()
        return page.screenshot(clip=text.evaluate(LAST_LINE))


def read_through(page: Page) -> list[bytes]:
    """What is seen of the conversation, one screen after the other."""
    talk = page.locator(".right > .window-body")
    screens = talk.evaluate("(e) => Math.ceil(e.scrollHeight / e.clientHeight)")
    seen = []
    for screen in range(screens):
        talk.evaluate("(e, screen) => { e.scrollTop = screen * e.clientHeight; }", screen)
        seen.append(talk.screenshot())
    return seen


def database_form(page: Page, album: Album) -> None:
    menu(page, "Vista", "Nascondi tutte")
    menu(page, "Vista", "Database")
    page.click('[aria-label="Aggiungi connessione"]')
    connection(page, "Biglietti di prova")
    album.everywhere("nuova-connessione", EVERYWHERE)
    page.click("dialog >> text=Salva")
    page.select_option("#db-connection", label="Biglietti di prova")
    page.locator(".db-tables summary", has_text="line").wait_for()
    album.everywhere("database", [(1440, 900), *SHORT])
    menu(page, "Vista", "Nascondi tutte")


def merge_request(page: Page, album: Album) -> None:
    subprocess.run(["git", "switch", "-qc", "feature/coupons"], cwd=PROJECT, check=True)
    page.route("**/merge-request/", lambda route: route.fulfill(json={"title": "feat: coupons", "description": "What changes.", "target": "main"}))
    page.route(TASK, answering(gitlab=True, request_url=""))
    page.reload()
    expect(page.locator(".status .branch")).to_contain_text("feature/coupons")
    menu(page, "Git", "Apri merge request")
    expect(page.locator("#request-title")).to_have_value("feat: coupons")
    album.everywhere("merge-request", EVERYWHERE)


def main() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="it-IT")
        page.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}])
        page.set_default_timeout(12000)
        expect.set_options(timeout=20000)
        album = Album(page)
        try:
            chosen = os.environ.get("PARTS", "").split()
            for part in (entrance, agent, windows, one_at_a_time, dialogs, widths, git_window, warnings):
                if chosen and part is not entrance and part.__name__ not in chosen:
                    continue
                album.alone = part is not windows
                part(page, album)
        finally:
            Path("measures.json").write_text(json.dumps(album.measures, ensure_ascii=False, indent=1))
        wrong = album.violations() + album.cut
        print("\n".join(["ok" if not album.failed else f"FAIL {album.failed}", *wrong]))
        sys.exit(1 if album.failed or wrong else 0)


main()
