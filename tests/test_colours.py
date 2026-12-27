"""The colours of the code: each one is read on everything that can be behind it, in both themes."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent / "frontend" / "src"
STYLE = (ROOT / "style.css").read_text()
CODE = re.findall(r"var\((--c-[a-z]+)\)", (ROOT / "highlight.ts").read_text())
BEHIND = ["--bg", "--panel", "--add", "--del", "--stop", "line", "selection"]
# The focused selection of CodeMirror, which Banco leaves as it is.
SELECTION = {"light": "#d7d4f0", "dark": "#223333"}


def theme(name: str) -> dict[str, str]:
    light, dark = re.findall(r"^:root[^{]*\{(.*?)^\}", STYLE, re.DOTALL | re.MULTILINE)[:2]
    values = dict(re.findall(r"(--[a-z-]+): (#[0-9a-f]{3,6})\b", light))
    if name == "dark":
        values |= re.findall(r"(--[a-z-]+): (#[0-9a-f]{3,6})\b", dark)
    return values


def channels(colour: str) -> list[int]:
    digits = colour[1:] if len(colour) == 7 else "".join(digit * 2 for digit in colour[1:])
    return [int(digits[at : at + 2], 16) for at in (0, 2, 4)]


def light_of(colour: str) -> float:
    parts = [part / 255 for part in channels(colour)]
    linear = [
        part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts
    ]
    return sum(part * weight for part, weight in zip(linear, (0.2126, 0.7152, 0.0722), strict=True))


def contrast(one: str, other: str) -> float:
    dim, bright = sorted((light_of(one), light_of(other)))
    return (bright + 0.05) / (dim + 0.05)


@pytest.mark.parametrize("name", ["light", "dark"])
def test_the_code_is_read_on_every_background(name: str) -> None:
    values = theme(name) | {"selection": SELECTION[name]}
    # The line of the cursor lets the page through: `.cm-activeLine` in the style.
    pairs = zip(channels(values["--hover"]), channels(values["--bg"]), strict=True)
    values["line"] = "#" + "".join(
        f"{round(top * 0.45 + under * 0.55):02x}" for top, under in pairs
    )
    assert len(set(CODE)) >= 6
    poor = {
        (colour, behind): round(contrast(values[colour], values[behind]), 2)
        for colour in [*CODE, "--ink"]
        for behind in BEHIND
        if contrast(values[colour], values[behind]) < 4.5
    }
    assert not poor
