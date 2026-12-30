"""The drawing of Banco: the tab shows it, and the application has it in every size."""

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parent.parent
MARK = ROOT / "assets" / "banco.svg"


def shapes(drawing: str) -> list[str]:
    """What is drawn, how thick and in which colours, whatever the quotes."""
    return re.findall(r"\b(?:d|fill|stroke|stroke-width|stop-color)=[\"']([^\"']+)", drawing)


def test_the_mark_is_only_white_grey_and_black() -> None:
    painted = re.findall(r'\b(?:fill|stroke|stop-color)="([^"]+)"', MARK.read_text())
    colours = [value for value in painted if value != "none" and not value.startswith("url(")]
    assert colours
    for colour in colours:
        channels = bytes.fromhex(colour.removeprefix("#"))
        assert max(channels) - min(channels) <= 4, f"{colour} is not neutral"


@pytest.mark.parametrize("page", ["frontend/index.html", "workbench/web/index.html"])
def test_the_tab_shows_the_mark(page: str) -> None:
    markup = (ROOT / page).read_text()
    icon = re.search(r'<link rel="icon" href="data:image/svg\+xml,([^"]+)"', markup)
    assert icon
    assert shapes(unquote(icon[1])) == shapes(MARK.read_text())


def test_the_application_has_the_sizes_that_macos_shows_clean() -> None:
    content = (ROOT / "assets" / "Banco.icns").read_bytes()
    kinds, position = set(), 8
    while position < len(content):
        kinds.add(content[position : position + 4].decode())
        position += int.from_bytes(content[position + 4 : position + 8])
    # 128, 256 and 512 points, each also at double density, and 16 and 32 only at double density.
    assert {"ic07", "ic08", "ic09", "ic10", "ic11", "ic12", "ic13", "ic14"} <= kinds
    # With 16 or 32 pixels at single density, macOS 27 closes the icon in a grey tile of its own.
    # Without them it shrinks a large one, and the tile is ours.
    assert not {"ic04", "ic05"} & kinds


@pytest.mark.parametrize("name", ["README.md", "README.it.md"])
def test_the_readme_opens_with_the_mark(name) -> None:
    title = (ROOT / name).read_text().splitlines()[0]
    assert title == '<h1><img src="assets/banco.svg" alt="" height="40"> Banco</h1>'


def test_an_empty_conversation_opens_with_the_same_mark() -> None:
    source = ROOT / "frontend" / "src"
    drawn = re.findall(r'\bd="([^"]+)"', (source / "icons.tsx").read_text())
    assert drawn == re.findall(r'\bd="([^"]+)"', MARK.read_text())
    assert '<p className="start"><Mark />{t(' in (source / "review.tsx").read_text()
