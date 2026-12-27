"""One drawing of Banco everywhere: the tab, the pages, the application and the README."""

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parent.parent
MARK = ROOT / "frontend" / "src" / "banco.svg"
ICON = ROOT / "assets" / "banco-app-icon.svg"


def shapes(drawing: str) -> list[str]:
    """The outlines of the bench, whatever its colours and quotes."""
    return re.findall(r"<path[^>]* d=[\"']([^\"']+)", drawing)


@pytest.mark.parametrize("page", ["frontend/index.html", "workbench/web/index.html"])
def test_the_tab_shows_the_bench(page: str) -> None:
    markup = (ROOT / page).read_text()
    icon = re.search(r'<link rel="icon" href="data:image/svg\+xml,([^"]+)"', markup)
    assert icon
    assert shapes(unquote(icon[1])) == shapes(MARK.read_text())


def test_the_application_shows_the_bench_at_every_size() -> None:
    assert shapes(ICON.read_text()) == shapes(MARK.read_text())
    content = (ROOT / "assets" / "Banco.icns").read_bytes()
    kinds, position = set(), 8
    while position < len(content):
        kinds.add(content[position : position + 4].decode())
        position += int.from_bytes(content[position + 4 : position + 8])
    # 16, 32, 128, 256 and 512 points, each also at double density.
    # Without the small ones macOS shrinks a large one.
    assert {"ic04", "ic05", "ic07", "ic08", "ic09", "ic10", "ic11", "ic12", "ic13", "ic14"} <= kinds


@pytest.mark.parametrize("name", ["README.md", "README.it.md"])
def test_the_readme_opens_with_the_name_in_both_themes(name: str) -> None:
    head = (ROOT / name).read_text().split("</h1>")[0]
    pictures = re.findall(r'(?:src|srcset)="([^"]+)"', head)
    assert 'alt="Banco"' in head
    assert len(pictures) == 2
    for picture in pictures:
        assert shapes((ROOT / picture).read_text())[:2] == shapes(MARK.read_text())
