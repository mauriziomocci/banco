"""Taking back one change of a long file, also when no line tells where it was, and a search that says where it stopped.

In both themes and at every width. It measures with axe too when AXE is the path of axe.min.js, and says so when it is not.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.environ.get("E2E_URL", "http://localhost:8799/")
OUT = Path(os.environ.get("E2E_OUT", "/tmp/banco-e2e-out"))
OUT.mkdir(parents=True, exist_ok=True)
AXE = os.environ.get("AXE")
WIDTHS = [320, 375, 768, 1024, 1280, 1440]
failed = []


def check(name, ok, seen=""):
    print(("ok   " if ok else "FAIL ") + name + (f" ({seen})" if seen != "" else ""), flush=True)
    if not ok:
        failed.append(name)


shop = Path(tempfile.mkdtemp(prefix="banco-restore-")).resolve() / "restore-shop"
shop.mkdir()


def git(*args):
    subprocess.check_call(["git", *args], cwd=shop)


def lines(count):
    return [f'    total_{n} = compute({n * 7}, "row")' for n in range(count)]


def write(name, content):
    (shop / name).write_text("\n".join(content) + "\n")


before = lines(1800)
after = [f"    changed({n})" if n % 60 == 30 else line for n, line in enumerate(before)]
write("long.txt", before)
twice = lines(2500) * 2
write("other.txt", twice)
write("few.txt", lines(3))
git("init", "-q", "-b", "main")
git("config", "user.email", "dev@example.com")
git("config", "user.name", "Dev")
git("add", "-A")
git("commit", "-qm", "chore: start")
write("long.txt", after)
# Every line was there twice, so none tells where it was, and one in two changed.
other = [f"changed({n})" if n % 2 else line for n, line in enumerate(twice)]
write("other.txt", other)

# From the key to the end of the work it asks for, layout included.
KEY = """async () => {
  const content = [...document.querySelectorAll('.editor:not([hidden]) .cm-content')][0], times = [];
  const next = () => new Promise((done) => { const c = new MessageChannel(); c.port1.onmessage = done; c.port2.postMessage(0); });
  for (let n = 0; n < 15; n++) {
    await new Promise(requestAnimationFrame);
    const start = performance.now();
    document.execCommand('insertText', false, 'x');
    await next();
    content.getBoundingClientRect();
    times.push(performance.now() - start);
  }
  return times.sort((a, b) => a - b).map((time) => Math.round(time * 10) / 10);
}"""
# The boxes that go out of the window at the left or at the right, and by how much the page does.
OUTSIDE = """(node) => {
  const out = [node, ...node.querySelectorAll('input, button, label')].filter((e) => { const r = e.getBoundingClientRect(); return r.left < 0 || r.right > innerWidth; });
  return [...out.map((e) => e.name || e.className), document.documentElement.scrollWidth - innerWidth];
}"""
# Whether what is seen in the middle of an element is the element.
ON_TOP = """(node) => { const r = node.getBoundingClientRect(); return node.contains(document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2)); }"""
WRONG = "axe.run(%r, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] }).then((r) => r.violations.map((v) => v.id + ': ' + v.nodes[0].target))"


def measured(page, name, where):
    if AXE:
        page.evaluate(Path(AXE).read_text())
        wrong = page.evaluate(WRONG % where)
        check(f"axe finds nothing in {name}", wrong == [], wrong or "")


if not AXE:
    print("skip axe: AXE is not set")
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    context = browser.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light")
    context.add_cookies([{"name": "banco_language", "value": "en", "url": URL}])
    p = context.new_page()
    p.set_default_timeout(15000)
    broken = []
    p.on("pageerror", lambda error: broken.append(str(error)))
    p.goto(URL)
    p.fill("#username", "dev")
    p.fill("#password", "correct-horse-9")
    p.click(".primary")
    p.locator(".welcome button").click()
    p.click("dialog summary")
    p.fill("#path", str(shop))
    p.locator("dialog form button").click()
    p.click("text=I trust it")

    def open_changes(name):
        p.locator(".tree [role=treeitem]", has_text=name).dblclick()
        p.get_by_role("button", name="Differences").click()

    def taken_back(name, changed):
        """The lines of the file on the disk that are not as they were changed, after the first "Restore"."""
        restore.first.click()
        p.keyboard.press("ControlOrMeta+s")
        for _ in range(50):
            now = (shop / name).read_text().splitlines()
            if now != changed:
                break
            p.wait_for_timeout(100)
        return {n: line for n, line in enumerate(now) if line != changed[n]}

    editor = p.locator(".editor:not([hidden])")
    restore = editor.locator(".revert:visible")

    # --- a long file: one change goes back, the others stay
    open_changes("long.txt")
    expect(restore.first).to_be_visible()
    back = taken_back("long.txt", after)
    check("Restore takes back one change of thirty", back == {30: before[30]}, back)

    # --- a file with no line to hold on to
    open_changes("other.txt")
    expect(restore.first).to_be_visible()
    back = taken_back("other.txt", other)
    check("Restore takes back one change of 2,500", back == {1: twice[1]}, back)
    editor.locator(".cm-line").last.click()
    times = p.evaluate(KEY)
    check("a key is on screen within 50 ms", times[7] < 50, f"median {times[7]}, longest {times[-1]}")
    for _ in times:
        p.keyboard.press("Backspace")

    # --- a window takes the whole room, and nothing of the editor stays above it
    p.keyboard.press("ControlOrMeta+f")
    bar = editor.locator(".cm-search")
    talk = p.get_by_role("button", name="Conversation", exact=True)
    for theme in ("light", "dark"):
        p.emulate_media(color_scheme=theme)
        for width in WIDTHS:
            p.set_viewport_size({"width": width, "height": 900})
            p.wait_for_timeout(200)
            if width <= 900:
                if talk.get_attribute("aria-pressed") == "false":
                    talk.click()
                expect(p.get_by_role("region", name="Conversation")).to_be_visible()
                check(f"the search bar stays under the conversation, {theme} {width}", bar.evaluate(ON_TOP) is False)
                talk.click()
            check(f"the search bar is in sight, {theme} {width}", bar.evaluate(ON_TOP) is True)
            outside = bar.evaluate(OUTSIDE)
            check(f"the search bar fits, {theme} {width}", outside == [0], outside)
            box = bar.locator("[name=close]").bounding_box()
            check(f"the search bar closes with a button of 24 px, {theme} {width}", min(box["width"], box["height"]) >= 24, box)
            p.screenshot(path=OUT / f"restore-{theme}-{width}.png")
        p.set_viewport_size({"width": 1440, "height": 900})
        measured(p, f"the comparison, {theme}", ".editor:not([hidden])")

    # --- a search with more than the server gives
    find = p.locator(".stripe [aria-label^='Find in files']")
    find.click()
    p.fill("#search", "compute")
    p.press("#search", "Enter")
    cut = p.locator(".hits summary em")
    expect(cut.first).to_be_visible()
    told = p.locator(".hits summary").all_inner_texts()
    check("the search says in which files it stopped", ["First 50 results" in text for text in told] == ["few.txt" not in text for text in told] and len(told) == 3, told)
    check("and that there may be more", p.locator(".window-body > .muted", has_text="First 103 results").count() == 1)
    for theme in ("light", "dark"):
        p.emulate_media(color_scheme=theme)
        for width in WIDTHS:
            p.set_viewport_size({"width": width, "height": 900})
            p.wait_for_timeout(200)
            if not p.locator("#search").is_visible():  # it closes when the window becomes narrow
                find.click()
            expect(cut).to_have_count(2)
            boxes = cut.evaluate_all("(all) => all.map((node) => { const r = node.getBoundingClientRect(), w = node.closest('.window-body').getBoundingClientRect(); return [r.left - w.left, w.right - r.right, r.height]; })")
            check(f"where the search stopped fits, {theme} {width}", len(boxes) == 2 and all(min(box) >= 0 and box[2] > 0 for box in boxes), boxes)
            p.screenshot(path=OUT / f"search-{theme}-{width}.png")
        p.set_viewport_size({"width": 1440, "height": 900})
        measured(p, f"the search, {theme}", ".window-body")
    check("no errors in the page", not broken, broken)
    browser.close()

print(f"{len(failed)} failed")
sys.exit(1 if failed else 0)
