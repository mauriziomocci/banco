"""Banco gives its page away with the code of others inside: their licences ask to go with it."""

import json
import re
from pathlib import Path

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
