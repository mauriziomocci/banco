"""The browser of the agents: what it finds in a page, what it says, and how it ends."""

import asyncio
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler

import pytest

from tests.conftest import serving
from tests.test_agent_tools import CHROME
from workbench.errors import WorkbenchError
from workbench.services import browser
from workbench.services.runtime import runtime

PAGE = b"""<!doctype html><title>Orders</title>
<p hidden><button>Hidden</button></p>
<input placeholder="Find an order"><select name=state><option value=a>A<option value=b>B</select>
<textarea aria-label=Note></textarea>
<button onclick="console.warn('odd', 7); fetch('/gone')">Send the order</button>
<button onclick="out.textContent = [...document.querySelectorAll('input,select,textarea')]
  .map((e) => e.value).join('|')">Show</button><p id=out></p>
"""


class Site(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        away = self.path == "/away"
        self.send_response(302 if away else 200 if self.path == "/" else 404)
        if away:
            self.send_header("Location", "https://example.com/")
        self.end_headers()
        self.wfile.write(PAGE if self.path == "/" else b"")

    def log_message(self, *args: object) -> None: ...


@pytest.fixture
def page(settings) -> Iterator[tuple[browser.Page, str]]:
    if not CHROME:
        pytest.skip("needs a browser")
    settings.BANCO_BROWSER, settings.BANCO_BROWSER_FLAGS = CHROME, ["--no-sandbox"]
    found = browser.Page()
    with serving(Site) as port:
        runtime.run(found.start())
        try:
            yield found, f"http://127.0.0.1:{port}/"
        finally:
            runtime.run(found.close())


def test_the_agent_finds_things_by_the_words_a_person_reads(page) -> None:
    found, url = page
    runtime.run(found.open(url))
    for target, text in (("find an ORDER", "T-1"), ("state", "b"), ("Note", "two\nlines")):
        runtime.run(found.fill(target, text))
    runtime.run(found.click("Show"))
    assert "T-1|b|two" in runtime.run(found.look())
    for missing in ("Hidden", "button[", "Delete"):
        for action in (found.click(missing), found.fill(missing, "x")):
            with pytest.raises(WorkbenchError, match="Nothing visible matches"):
                runtime.run(action)


def test_the_problems_of_a_page_are_told_until_the_next_one(page) -> None:
    found, url = page
    runtime.run(found.open(url))
    runtime.run(found.click("Send the order"))
    told = runtime.run(found.look())
    assert told.startswith(f"Page: {url}\nTitle: Orders\n")
    assert "console.warning: odd 7" in told and f"HTTP 404: {url}gone" in told
    runtime.run(found.open(url))
    assert "Problems seen" not in runtime.run(found.look())
    with pytest.raises(WorkbenchError, match="script in the page failed"):
        runtime.run(found.run("() => missing.name"))
    with pytest.raises(WorkbenchError, match="wasn't found"):
        runtime.run(found.send("Page.nothing"))


def test_a_page_that_leaves_this_machine_does_not_open(page) -> None:
    found, url = page
    for address in (f"{url}away", "http://127.0.0.1:1/"):
        with pytest.raises(WorkbenchError, match="The page does not open: net::ERR_"):
            runtime.run(found.open(address))


def test_a_browser_that_ends_does_not_hold_who_waits(page) -> None:
    found, url = page
    runtime.run(found.open(url))

    async def killed_while_it_works() -> None:
        waiting = asyncio.create_task(found.run("() => new Promise(() => {})"))
        await asyncio.sleep(0.2)
        found._process.kill()
        await asyncio.wait_for(waiting, 10)

    with pytest.raises(WorkbenchError, match="The browser closed"):
        runtime.run(killed_while_it_works())
    runtime.run(found.close())
    with pytest.raises(WorkbenchError, match="The browser is closed"):
        runtime.run(found.look())


def test_the_browser_that_is_there(tmp_path, settings, monkeypatch) -> None:
    settings.BANCO_BROWSER = ""
    monkeypatch.setattr(browser.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(browser, "MAC_BROWSERS", ("Its.app/its", "Other.app/other"))
    monkeypatch.setattr(browser.shutil, "which", lambda name: None)
    with pytest.raises(WorkbenchError, match="must be installed"):
        browser.executable()
    monkeypatch.setattr(
        browser.shutil, "which", lambda name: "/bin/chromium" if name == "chromium" else None
    )
    assert browser.executable() == "/bin/chromium"
    program = tmp_path / "Applications/Other.app/other"
    program.parent.mkdir(parents=True)
    program.touch()
    assert browser.executable() == str(program)
    settings.BANCO_BROWSER = "/its/own"
    assert browser.executable() == "/its/own"
