"""Taking back one change of a long file, no "Restore" where the comparison gave up, and a search that says where it stopped.

In both themes and at every width. It measures with axe too when AXE is the path of axe.min.js, and says so when it is not.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.environ.get("E2E_URL", "http://localhost:8799/")
OUT = os.environ.get("E2E_OUT", "/tmp")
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
# Every line was there twice, so none tells where it was, and one in two changed: the comparison gives up.
write("other.txt", [f"changed({n})" if n % 2 else line for n, line in enumerate(twice)])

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
# Whether what is seen in the middle of an element is the element.
ON_TOP = """(node) => { const r = node.getBoundingClientRect(); return node.contains(document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2)); }"""
CONTRAST = """(node) => {
  const channel = (v) => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  const light = (c) => { const [r, g, b] = c.match(/[\\d.]+/g).map(Number); return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b); };
  const style = getComputedStyle(node), pair = [light(style.color), light(style.backgroundColor)].sort((a, b) => b - a);
  return Math.round((pair[0] + 0.05) / (pair[1] + 0.05) * 100) / 100;
}"""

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

    editor = p.locator(".editor:not([hidden])")
    restore = editor.locator(".revert:visible")
    reason = editor.locator(".notice", has_text="“Restore” is off")

    # --- a long file: one change goes back, the others stay
    open_changes("long.txt")
    expect(restore.first).to_be_visible()
    check("a long file does not say the comparison gave up", reason.count() == 0)
    restore.first.click()
    p.keyboard.press("ControlOrMeta+s")
    for _ in range(50):
        now = (shop / "long.txt").read_text().splitlines()
        if now != after:
            break
        p.wait_for_timeout(100)
    back = [n for n, line in enumerate(now) if line != after[n]]
    check("Restore takes back one change of thirty", back == [30] and now[30] == before[30], back)

    # --- a comparison that gave up
    open_changes("other.txt")
    expect(reason).to_be_visible()
    check("no Restore where the comparison gave up", restore.count() == 0, restore.count())
    check("the reason is announced", reason.get_attribute("role") == "status")
    editor.locator(".cm-line").last.click()
    times = p.evaluate(KEY)
    check("a key in the largest block is on screen within 50 ms", times[7] < 50, f"median {times[7]}, longest {times[-1]}")
    p.keyboard.press("ControlOrMeta+a")
    p.keyboard.type("short")
    expect(reason).to_have_count(0)
    check("the reason leaves with the cause", restore.count() == 1, restore.count())
    p.keyboard.press("ControlOrMeta+z")
    expect(reason).to_be_visible()

    talk = p.get_by_role("button", name="Conversation", exact=True)
    for theme in ("light", "dark"):
        p.emulate_media(color_scheme=theme)
        p.wait_for_timeout(200)
        contrast = reason.evaluate(CONTRAST)
        check(f"the reason reads well, {theme}", contrast >= 4.5, contrast)
        for width in WIDTHS:
            p.set_viewport_size({"width": width, "height": 900})
            p.wait_for_timeout(200)
            if width <= 900:  # a window takes the whole room, and nothing of the editor stays above it
                if talk.get_attribute("aria-pressed") == "false":
                    talk.click()
                expect(p.get_by_role("region", name="Conversation")).to_be_visible()
                check(f"the reason stays under the conversation, {theme} {width}", reason.evaluate(ON_TOP) is False)
                talk.click()
            check(f"the reason is in sight, {theme} {width}", reason.evaluate(ON_TOP) is True)
            box = reason.evaluate("(node) => { const r = node.getBoundingClientRect(); return [r.left, r.right, r.height, node.scrollWidth - node.clientWidth, node.scrollHeight - node.clientHeight]; }")
            page = p.evaluate("document.documentElement.scrollWidth - innerWidth")
            check(f"the reason fits, {theme} {width}", box[0] >= 0 and box[1] <= width and box[2] > 0 and box[3] <= 0 and box[4] <= 0 and page <= 0, box)
            p.screenshot(path=f"{OUT}/restore-{theme}-{width}.png")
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
            p.screenshot(path=f"{OUT}/search-{theme}-{width}.png")
        p.set_viewport_size({"width": 1440, "height": 900})
        measured(p, f"the search, {theme}", ".window-body")
    check("no errors in the page", not broken, broken)
    browser.close()

print(f"{len(failed)} failed")
sys.exit(1 if failed else 0)
