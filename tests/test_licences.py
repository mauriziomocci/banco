"""Banco is under one licence, wherever it says it. It gives its page away with the code of others
inside: their licences ask to go with it."""

import hashlib
import json
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
# ## @scope/name - 1.2.3 (MIT). A licence may have titles of its own, without a version.
TITLE = re.compile(r"^## (\S+) - (\S+) \(", re.M)
# A line of each text in INSIDE of licences.mjs: without its own, one could leave unnoticed.
INSIDE_PDF_JS = {
    "JBIG2": "The PDFium Authors",
    "OPENJPEG": "Universite catholique de Louvain",
    "PDFJS_JBIG2": "Copyright 2026 Mozilla Foundation",
    "PDFJS_OPENJPEG": "Copyright (c) 2024, Mozilla Foundation",
    "PDFJS_QCMS": "---\n\nMIT License\n\nPermission is hereby granted",  # it names no holder
    "QCMS": "Copyright (C) 1998-2007 Marti Maria",
}

# The text of the Mozilla Foundation, as GitHub gives it: https://api.github.com/licenses/mpl-2.0
MPL_2 = "3f3d9e0024b1921b067d6f7f88deb4a60cbe7a78e76c64e3f1d7fc3b779b9d04"


def test_the_text_of_the_licence_is_the_official_one() -> None:
    assert hashlib.sha256((ROOT / "LICENSE").read_bytes()).hexdigest() == MPL_2


def test_every_part_of_banco_names_the_same_licence() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    page = json.loads((ROOT / "frontend/package.json").read_text())
    locked = json.loads((ROOT / "frontend/package-lock.json").read_text())["packages"][""]
    app = json.loads((ROOT / "desktop/package.json").read_text())
    assert [part.get("license") for part in (project, page, locked, app)] == ["MPL-2.0"] * 4


def test_the_image_carries_the_licence() -> None:
    image = (ROOT / "Dockerfile").read_text().split("\nWORKDIR /app\n")[1]
    assert "\nCOPY LICENSE ./\n" in image
    assert "LICENSE" not in (ROOT / ".dockerignore").read_text()


@pytest.mark.parametrize("name", ["README.md", "README.it.md"])
def test_the_readme_gives_the_notice_that_the_licence_asks_for(name: str) -> None:
    text = (ROOT / name).read_text()
    assert "[Mozilla Public License 2.0](LICENSE)" in text
    notice = (ROOT / "LICENSE").read_text().split("Exhibit A - Source Code Form License Notice")[1]
    words = notice.split("If it is not possible")[0].strip("\n- ").split()
    assert " ".join(words) in " ".join(text.replace("\n> ", " ").split())


def written() -> dict[tuple[str, str], str]:
    text = (ROOT / "workbench/web/licenses.md").read_text()
    titles = list(TITLE.finditer(text))
    ends = [title.start() for title in titles[1:]] + [len(text)]
    return {
        (title[1], title[2]): text[title.end() : end]
        for title, end in zip(titles, ends, strict=True)
    }


def test_the_built_page_carries_the_licence_of_every_package_in_it() -> None:
    """Also of the ones that came with another package, and may be already packed inside it."""
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text())["packages"]
    needed = {
        (path.split("node_modules/")[-1], package["version"])
        for path, package in lock.items()
        if path and not package.keys() & {"dev", "optional", "devOptional"}
    }
    assert needed == written().keys()
    assert "@fontsource-variable/jetbrains-mono" in {name for name, _ in written()}


def test_every_licence_is_there_with_its_text() -> None:
    assert [name for (name, _), body in written().items() if len(body) < 400] == []


def test_the_code_of_others_inside_a_package_is_named_too() -> None:
    """Mermaid holds parts of d3 and venn.js, in files of their own."""
    text = "".join(written().values())
    assert "Copyright 2015, Mike Bostock" in text
    assert "venn.js is used under the MIT License" in text
    # These fonts of pdf.js are not in the page: to name them would be false.
    assert "LIBERATION FONT SOFTWARE" not in text


def test_every_program_inside_pdf_js_has_its_licence() -> None:
    body = next(body for (name, _), body in written().items() if name == "pdfjs-dist")
    assert [program for program, mark in INSIDE_PDF_JS.items() if mark not in body] == []


def test_every_package_the_page_uses_is_in_the_list() -> None:
    """One moved among the tools of who develops would still be built in, and leave the list."""
    used = set()
    for source in (ROOT / "frontend/src").rglob("*.ts*"):
        used |= set(
            re.findall(
                r"""(?:from|import)[ (]["']((?:@[^/"']+/)?[^./"'][^/"']*)""", source.read_text()
            )
        )
    assert len(used) > 20
    assert used <= {name for name, _ in written()}
