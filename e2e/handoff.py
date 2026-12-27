"""Another connection gets a handoff: the menu says it before, the conversation shows the text that leaves."""

import os
import re
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = "http://localhost:8799/"
OUT = Path(os.environ.get("E2E_OUT", "/tmp/banco-e2e-out"))
CALL = """async ([path, method, body]) => {
  const { csrf } = await (await fetch('/api/auth/')).json();
  const r = await fetch('/api/' + path, { method, headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf }, body: body ? JSON.stringify(body) : undefined });
  return r.status === 204 ? null : await r.json(); }"""
ASKED = "Ricorda la parola handoff e questo:\n```python\nprint('ciao')\n```\nPoi vai avanti."
failed = []


def check(name, ok, seen=""):
    print(("ok   " if ok else "FAIL ") + name + (f" ({seen})" if seen != "" else ""), flush=True)
    if not ok:
        failed.append(name)


with sync_playwright() as pw:
    b = pw.chromium.launch()
    p = b.new_page(viewport={"width": 1280, "height": 900})
    p.context.add_cookies([{"name": "banco_language", "value": "it", "url": URL}])
    p.set_default_timeout(8000)
    expect.set_options(timeout=8000)
    call = lambda path, method="GET", body=None: p.evaluate(CALL, [path, method, body])
    p.goto(URL)
    p.fill("#username", "dev")
    p.fill("#password", "correct-horse-9")
    p.click("text=Entra")
    p.locator(".welcome button").wait_for()
    project = call("projects/", "POST", {"path": "/tmp/banco-e2e/ticketing-api"})["id"]
    call(f"projects/{project}/open/", "POST")
    local = {"kind": "anthropic_compatible", "base_url": "http://localhost:1298", "model": "one"}
    one = call("providers/", "POST", {"name": "Primo", **local})["id"]
    call("providers/", "POST", {"name": "Secondo", **local, "model": "two"})
    task = call("tasks/", "POST", {"project": project, "provider": one, "prompt": ASKED})["id"]
    p.goto(f"{URL}#task-{task}")
    p.reload()
    p.locator(".request button", has_text="Nega").click()
    expect(p.locator(".talk")).to_contain_text("TicketAlreadyValidated")
    expect(p.locator(".composer button", has_text="Ferma")).to_have_count(0)
    # The checks of the project start by themselves at the end of a turn.
    for _ in range(40):
        if not any(run["status"] == "running" for run in call(f"tasks/{task}/")["checks"]):
            break
        p.wait_for_timeout(250)

    p.click("#task-model")
    other = p.locator(".menu [role=menuitem]", has_text="Secondo")
    told = p.locator(".menu .note", has_text="riceve un riepilogo")
    check("the menu says it before the connections", told.count() == 1 and told.bounding_box()["y"] < other.bounding_box()["y"])
    said = other.evaluate("e => document.getElementById(e.getAttribute('aria-describedby'))?.innerText ?? ''")
    check("and it is read with each connection", "riepilogo" in said, said)
    if told.count():
        cut = told.evaluate("e => e.scrollWidth > e.clientWidth")
        check("the whole sentence is in sight", not cut)
    p.screenshot(path=OUT / "handoff-menu-light.png")
    other.click()

    row = p.locator(".talk article.system").last
    expect(row).to_contain_text("Secondo")
    fold = row.locator("details")
    check("the text that leaves is one closed line", fold.count() == 1 and not row.locator("pre:visible").count())
    if fold.count():
        fold.locator("summary").focus()
        p.keyboard.press("Enter")
        shown = row.locator("pre").inner_text()
        sent = next(m for m in reversed(call(f"tasks/{task}/")["messages"]) if m["role"] == "system")["text"]
        fence = re.search(r"(`{3,})handoff\n(.*)\n\1$", sent, re.S)
        check("open, it is the text that leaves, whole", shown == fence[2], (len(shown), len(fence[2])))
        check("with the code that was in it", "```python" in shown and "Poi vai avanti." in shown)
        check("and nothing goes out of it", row.locator("pre").count() == 1)
        check("a long one is read with the keys", row.locator("pre").get_attribute("tabindex") == "0")
        for theme in ("light", "dark"):
            p.emulate_media(color_scheme=theme)
            fold.scroll_into_view_if_needed()
            p.screenshot(path=OUT / f"handoff-open-{theme}.png")

    p.click(".menubar >> text=File")
    menu = p.locator(".menubar .menu")
    check("the menu says that the conversation goes", menu.locator("button", has_text="Elimina il task").count() == 1)
    p.keyboard.press("Escape")
    folder = call(f"projects/{project}/open/", "POST")["id"]
    p.goto(f"{URL}#task-{folder}")
    p.reload()
    p.locator("#message").wait_for()
    p.click(".menubar >> text=File")
    p.screenshot(path=OUT / "handoff-folder.png")
    check("also in the folder of the project", menu.locator("button", has_text="Elimina la conversazione").count() == 1, menu.inner_text()[-120:])
    p.keyboard.press("Escape")
    p.click(".gear summary")
    p.click(".gear >> text=Modelli")
    p.locator("dialog li", has_text="Primo").get_by_role("button").first.click()
    check("a new address says what it does to the conversations", p.get_by_text("proseguono al nuovo indirizzo").count() == 1)
    p.screenshot(path=OUT / "handoff-address.png")
    b.close()
print("failed:", failed)
sys.exit(1 if failed else 0)
