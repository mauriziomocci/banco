"""Markdown to Word: what a reader sees in the document."""

import base64
import io
from pathlib import Path

import pytest
from docx import Document
from docx.oxml.ns import qn

from workbench.errors import WorkbenchError
from workbench.services import documents

pytestmark = pytest.mark.django_db(transaction=True)
# A real picture of 1x1, and one of 4000x10, wider than the page.
PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def wide() -> bytes:
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    head = struct.pack(">IIBBBBB", 4000, 10, 8, 0, 0, 0, 0)
    rows = zlib.compress(b"\0" * 4001 * 10)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", rows) + chunk(b"IEND", b"")


@pytest.fixture
def word(task):
    def write(text: str, diagrams: list[str] | None = None, path: str = "docs/a.md"):
        return Document(io.BytesIO(documents.word(task, path, text, diagrams or [])))

    return write


def lines(document) -> list[str]:
    return [paragraph.text for paragraph in document.paragraphs]


def test_the_words_keep_their_style(word) -> None:
    text = "**a** *b* ~~c~~ `d`\nsame  \nnew [e](https://x.it) [f](other.md)"
    paragraph = word(text).paragraphs[0]
    runs = {run.text: run for run in paragraph.runs}
    assert runs["a"].bold and not runs["b"].bold
    assert runs["b"].italic and not runs["a"].italic
    assert runs["c"].font.strike and not runs["d"].font.strike
    assert runs["d"].font.name == documents.CODE
    assert "d same\nnew" in paragraph.text
    links = paragraph._p.findall(qn("w:hyperlink"))
    targets = [paragraph.part.rels[link.get(qn("r:id"))].target_ref for link in links]
    assert targets == ["https://x.it"]  # one to another file of the project opens nothing in Word
    assert runs["f"].font.underline


def test_lists_quotes_and_rules(word) -> None:
    text = "- one\n\n  still one\n  1. inner\n- two\n\n> said\n\n---\n\nend\n"
    document = word(text)
    by_text = {paragraph.text: paragraph for paragraph in document.paragraphs}
    assert [by_text[name].style.name for name in ("one", "still one", "inner", "two", "said")] == [
        "List Bullet",
        "Normal",
        "List Number",
        "List Bullet",
        "Quote",
    ]
    left = {name: by_text[name].paragraph_format.left_indent for name in ("one", "inner")}
    assert left["inner"] > left["one"]
    assert by_text["end"].paragraph_format.left_indent is None  # the list is over
    assert document.element.body.findall(f".//{qn('w:pBdr')}")


def test_the_html_leaves_its_words_only(word) -> None:
    text = "<!-- a note for who writes -->\n\n<div><b>Read</b> this</div>\n\n<br>\n"
    assert lines(word(text)) == ["Read this"]


def test_the_first_row_of_a_table_is_its_head(word) -> None:
    table = word("| a | b |\n|---|---|\n| 1 | 2 |\n").tables[0]
    assert all(run.bold for cell in table.rows[0].cells for run in cell.paragraphs[0].runs)
    assert not any(run.bold for cell in table.rows[1].cells for run in cell.paragraphs[0].runs)


def test_the_pictures_of_the_project(task, word) -> None:
    folder = Path(task.worktree, "docs")
    folder.mkdir()
    (folder / "pixel.png").write_bytes(PIXEL)
    (folder / "schéma 1.png").write_bytes(PIXEL)
    (folder / "wide.png").write_bytes(wide())
    (folder / "drawing.svg").write_text("<svg/>")
    Path(task.worktree).with_name("secret.png").write_bytes(PIXEL)  # beside the project
    document = word(
        "![p](pixel.png#light)\n\n![s](<schéma 1.png>)\n\n![w](wide.png)\n\n"
        "![A drawing](drawing.svg)\n\n![](https://x.it/a.png)\n\n"
        "![out](../../secret.png)\n\n![hidden](..%2F..%2Fsecret.png)\n"
    )
    left = ["[A drawing]", "[https://x.it/a.png]", "[out]", "[hidden]"]
    assert lines(document) == ["", "", "", *left]
    small, _accents, large = document.inline_shapes
    assert small.width < documents.WIDTH == large.width
    assert abs(large.height * 400 - large.width) < 400  # in proportion


def test_a_diagram_is_a_picture_or_its_text(word) -> None:
    text = "```mermaid\ngraph A\n```\n"
    drawn = "data:image/png;base64," + base64.b64encode(PIXEL).decode()
    assert len(word(text, [drawn]).inline_shapes) == 1
    for broken in ([], [""], ["data:image/png;base64,abc"], ["data:,QUJD"]):
        document = word(text, broken)
        assert "graph A" in lines(document) and not document.inline_shapes, broken
    two = word(text + "\n```python\nx = 1\n```\n\n" + text, [drawn, ""])
    assert len(two.inline_shapes) == 1 and lines(two).count("graph A") == 1


def test_a_file_out_of_the_project_is_refused(task) -> None:
    with pytest.raises(WorkbenchError):
        documents.word(task, "../../a.md", "x", [])
