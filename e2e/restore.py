"""Taking back one change of a long file, and no "Restore" where the comparison gave up, in both themes and at every width."""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.environ.get("E2E_URL", "http://localhost:8799/")
OUT = os.environ.get("E2E_OUT", "/tmp")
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
write("other.txt", lines(5000))
git("init", "-q", "-b", "main")
git("config", "user.email", "dev@example.com")
git("config", "user.name", "Dev")
git("add", "-A")
git("commit", "-qm", "chore: start")
write("long.txt", after)
# One line in two: more changes than the comparison can tell apart in its time.
write("other.txt", [f"changed({n})" if n % 2 else line for n, line in enumerate(lines(5000))])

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
CONTRAST = """(node) => {
  const channel = (v) => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  const light = (c) => { const [r, g, b] = c.match(/[\\d.]+/g).map(Number); return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b); };
  const style = getComputedStyle(node), pair = [light(style.color), light(style.backgroundColor)].sort((a, b) => b - a);
  return Math.round((pair[0] + 0.05) / (pair[1] + 0.05) * 100) / 100;
}"""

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
        p.locator(".tree [role=treeitem]", has_text=re.compile(re.escape(name) + "$")).dblclick()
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

    for theme in ("light", "dark"):
        p.emulate_media(color_scheme=theme)
        p.wait_for_timeout(200)
        contrast = reason.evaluate(CONTRAST)
        check(f"the reason reads well, {theme}", contrast >= 4.5, contrast)
        for width in WIDTHS:
            p.set_viewport_size({"width": width, "height": 900})
            p.wait_for_timeout(200)
            box = reason.evaluate("(node) => { const r = node.getBoundingClientRect(); return [r.left, r.right, r.height, node.scrollWidth - node.clientWidth, node.scrollHeight - node.clientHeight]; }")
            page = p.evaluate("document.documentElement.scrollWidth - innerWidth")
            check(f"the reason fits, {theme} {width}", box[0] >= 0 and box[1] <= width and box[2] > 0 and box[3] <= 0 and box[4] <= 0 and page <= 0, box)
            p.screenshot(path=f"{OUT}/restore-{theme}-{width}.png")
        p.set_viewport_size({"width": 1440, "height": 900})
    check("no errors in the page", not broken, broken)
    browser.close()

print(f"{len(failed)} failed")
sys.exit(1 if failed else 0)
