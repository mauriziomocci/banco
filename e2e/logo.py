"""The bench next to the name: on the page to sign in and on the first start, in both themes and at every width."""

import os
from playwright.sync_api import sync_playwright

URL = os.environ.get("E2E_URL", "http://localhost:8799/")
OUT = os.environ.get("E2E_OUT", "/tmp")
failed = []


def check(name, ok, seen=""):
    print(("ok   " if ok else "FAIL ") + name + (f" ({seen})" if seen != "" else ""))
    if not ok:
        failed.append(name)


WIDTHS = [320, 375, 640, 768, 1024, 1280, 1440]
with sync_playwright() as pw:
    b = pw.chromium.launch()
    for theme in ["light", "dark"]:
        p = b.new_page(color_scheme=theme, device_scale_factor=2)
        p.set_default_timeout(15000)
        errors = []
        p.on(
            "console",
            lambda m: (
                errors.append(m.text)
                if m.type == "error"
                and "favicon" not in m.text
                and "401" not in m.text
                and "403" not in m.text
                else None
            ),
        )

        def look(page, where, hidden=()):
            for width in WIDTHS:
                p.set_viewport_size({"width": width, "height": 800})
                mark = p.locator(where + " .mark")
                wide = p.evaluate("document.documentElement.scrollWidth")
                check(f"{theme} {width}: {page} does not scroll sideways", wide <= width, wide)
                if width in hidden:
                    check(
                        f"{theme} {width}: {page} hides the name with its mark",
                        not mark.is_visible(),
                    )
                    continue
                drawn = mark.evaluate("(e) => e.complete && e.naturalWidth > 0")
                box = mark.bounding_box()
                name = p.locator(where).bounding_box()
                check(
                    f"{theme} {width}: {page} shows the mark",
                    drawn
                    and box["width"] == box["height"]
                    and box["x"] >= 0
                    and box["x"] + box["width"] <= width,
                    round(box["width"]),
                )
                check(
                    f"{theme} {width}: {page} keeps the name on one line",
                    name["height"] <= box["height"] + 2,
                    round(name["height"]),
                )
                p.screenshot(path=f"{OUT}/logo-{page}-{theme}-{width}.png")

        p.goto(URL)
        p.locator(".login h1").wait_for()
        look("sign-in", ".login h1")
        check(
            f"{theme}: the title is read as Banco",
            p.get_by_role("heading", name="Banco", exact=True).count() == 1,
        )
        p.set_viewport_size({"width": 1280, "height": 800})
        p.fill("#username", "dev")
        p.fill("#password", "correct-horse-9")
        p.click(".login .primary")
        p.locator(".welcome button").wait_for()
        look("start", ".bar .brand", [320, 375, 640, 768])
        check(f"{theme}: no error in the page", not errors, "; ".join(errors)[:200])
        p.context.close()
    b.close()
print("failed:", failed)
