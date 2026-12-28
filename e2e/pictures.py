"""Takes and measures every window and dialog in both themes, at 200% and on a phone, and the editor at every width.

AXE is the path of axe.min.js (npm pack axe-core). Pictures and measures.json go to the current folder.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from measure import CUT
from playwright.sync_api import Page, expect, sync_playwright

URL = "http://localhost:8799/"
PROJECT = "/tmp/banco-e2e/ticketing-api"
WIDTHS = [320, 375, 768, 1024, 1280, 1440]
# 200% of a common screen, and a phone.
NARROW = [(720, 450), (375, 800)]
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
        for theme in ("light", "dark"):
            self.page.emulate_media(color_scheme=theme)
            self.page.wait_for_timeout(350)
            self.page.screenshot(path=f"{name}-{theme}.png")
            self.page.evaluate(self.axe)
            self.measures[f"{name}-{theme}"] = self.page.evaluate(MEASURE)
        # A menu closes when the page changes size.
        if self.alone and "-menu-" not in name and "-larghezza-" not in name:
            self.narrow(name)
        print("·", name, flush=True)

    def narrow(self, name: str) -> None:
        self.page.emulate_media(color_scheme="light")
        for width, height in NARROW:
            self.page.set_viewport_size({"width": width, "height": height})
            self.page.wait_for_timeout(250)
            self.page.screenshot(path=f"{name}-{width}.png")
            self.cut += [f"FAIL {name}-{width}: {what}" for what in self.page.evaluate(CUT)]
        self.page.set_viewport_size({"width": 1440, "height": 900})
        self.page.wait_for_timeout(150)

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
    page.click('[aria-label="Nuovo task"]')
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
    album.attempt("database", lambda: page.click("dialog >> text=Salva"), lambda: page.select_option("#db-connection", label="Biglietti locale"), lambda: page.locator(".db-tables summary", has_text="line").hover(), lambda: page.locator('.db-table:has(summary:has-text("line")) > .link').click(), lambda: expect(page.locator(".grid")).to_contain_text("PF"))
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


def connection(page: Page) -> None:
    for field, value in {"name": "Biglietti locale", "host": "127.0.0.1", "port": "5544", "user": "banco", "password": "secret", "database": "postgres"}.items():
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


def main() -> None:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="it-IT")
        page.context.add_cookies([{'name':'banco_language','value':'it','url':'http://localhost:8799'}])
        page.set_default_timeout(12000)
        expect.set_options(timeout=20000)
        album = Album(page)
        try:
            for part in (entrance, agent, windows, one_at_a_time, dialogs, widths, git_window):
                album.alone = part is not windows
                part(page, album)
        finally:
            Path("measures.json").write_text(json.dumps(album.measures, ensure_ascii=False, indent=1))
        wrong = album.violations() + album.cut
        print("\n".join(["ok" if not album.failed else f"FAIL {album.failed}", *wrong]))
        sys.exit(1 if album.failed or wrong else 0)


main()
