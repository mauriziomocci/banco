"""The page to sign in: only what is needed, in both themes, at every width, with a high zoom and with a finger."""

import os
from playwright.sync_api import expect, sync_playwright

URL = os.environ.get("E2E_URL", "http://localhost:8799/")
OUT = os.environ.get("E2E_OUT", "/tmp")
failed = []


def check(name, ok, seen=""):
    print(("ok   " if ok else "FAIL ") + name + (f" ({seen})" if seen != "" else ""))
    if not ok:
        failed.append(name)


with sync_playwright() as pw:
    b = pw.chromium.launch()
    for theme in ["light", "dark"]:
        p = b.new_page(color_scheme=theme, device_scale_factor=2)
        p.set_default_timeout(8000)
        errors = []
        p.on(
            "console", lambda m: m.type == "error" and "40" not in m.text and errors.append(m.text)
        )
        p.goto(URL)
        p.locator(".login h1").wait_for()
        for width in [320, 375, 768, 1024, 1280, 1440]:
            p.set_viewport_size({"width": width, "height": 800})
            wide = p.evaluate("document.documentElement.scrollWidth")
            check(f"{theme} {width}: nothing goes out sideways", wide <= width, wide)
            p.screenshot(path=f"{OUT}/login-{theme}-{width}.png")
        rows = p.evaluate(
            "() => ['.login .primary', '.login .link'].map((s) => Math.round(document.querySelector(s).getBoundingClientRect().y))"
        )
        check(f"{theme}: the two ways to go on are on one line", abs(rows[0] - rows[1]) < 2, rows)
        check(
            f"{theme}: the name stands alone",
            p.get_by_role("heading", name="Banco", exact=True).count() == 1
            and not p.locator(".login img").count(),
        )
        tongue = p.get_by_role("combobox", name="Language", exact=True)
        check(
            f"{theme}: the language is at the bottom, out of the form",
            tongue.count() == 1 and not p.locator(".login form select").count(),
        )
        p.click(".login .link")
        expect(p.locator("#password-again")).to_be_visible()
        told, name = (
            p.locator(".login .muted").bounding_box(),
            p.locator("#username").bounding_box(),
        )
        check(f"{theme}: who creates an account is warned before", told["y"] < name["y"])
        p.screenshot(path=f"{OUT}/login-create-{theme}.png")
        # 1280 x 1024 with a zoom of 400%.
        p.set_viewport_size({"width": 320, "height": 256})
        p.locator("#language").focus()
        p.mouse.move(160, 120)
        p.mouse.wheel(0, -4000)
        p.wait_for_timeout(400)
        top = p.locator(".login h1").bounding_box()["y"]
        check(f"{theme}: with a high zoom the wheel finds the title again", 0 <= top < 256, top)
        p.mouse.wheel(0, 4000)
        p.wait_for_timeout(400)
        end = p.locator("#language").bounding_box()
        check(f"{theme}: and the end of the page", end["y"] + end["height"] <= 256, end["y"])
        check(f"{theme}: no error in the page", not errors, "; ".join(errors)[:200])
        p.context.close()
    hand = b.new_context(viewport={"width": 375, "height": 800}, has_touch=True, is_mobile=True)
    p = hand.new_page()
    p.goto(URL)
    p.locator(".login h1").wait_for()
    sizes = p.evaluate(
        "() => [...document.querySelectorAll('.login input, .login button, .login select')].map((e) => Math.round(e.getBoundingClientRect().height))"
    )
    check("every control takes a finger", min(sizes) >= 44, sizes)
    b.close()
print("failed:", failed)
