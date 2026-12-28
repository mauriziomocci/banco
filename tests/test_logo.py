"""The drawing of Banco: the tab shows it, and the application has it in every size."""

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parent.parent
MARK = ROOT / "assets" / "banco.svg"


def shapes(drawing: str) -> list[str]:
    """What is drawn and in which colours, whatever the quotes."""
    return re.findall(r"\b(?:d|fill|stroke)=[\"']([^\"']+)", drawing)


@pytest.mark.parametrize("page", ["frontend/index.html", "workbench/web/index.html"])
def test_the_tab_shows_the_mark(page: str) -> None:
    markup = (ROOT / page).read_text()
    icon = re.search(r'<link rel="icon" href="data:image/svg\+xml,([^"]+)"', markup)
    assert icon
    assert shapes(unquote(icon[1])) == shapes(MARK.read_text())


def test_the_application_has_an_icon_for_every_size() -> None:
    content = (ROOT / "assets" / "Banco.icns").read_bytes()
    kinds, position = set(), 8
    while position < len(content):
        kinds.add(content[position : position + 4].decode())
        position += int.from_bytes(content[position + 4 : position + 8])
    # 16, 32, 128, 256 and 512 points, each also at double density.
    # Without the small ones macOS shrinks a large one.
    assert {"ic04", "ic05", "ic07", "ic08", "ic09", "ic10", "ic11", "ic12", "ic13", "ic14"} <= kinds


@pytest.mark.parametrize("name", ["README.md", "README.it.md"])
def test_the_readme_opens_with_the_mark(name) -> None:
    title = (ROOT / name).read_text().splitlines()[0]
    assert title == '<h1><img src="assets/banco.svg" alt="" height="40"> Banco</h1>'
