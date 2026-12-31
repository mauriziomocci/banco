"""Markdown to Word, with real headings, lists, tables, code and pictures."""

import base64
import binascii
import io
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from docx.text.paragraph import Paragraph
from markdown_it import MarkdownIt
from markdown_it.token import Token

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.modules import safe_path

WIDTH = Cm(16)
CODE = "Consolas"


class Writer:
    def __init__(self, root: str, path: str, diagrams: list[str]) -> None:
        self.root, self.folder = root, Path(path).parent
        self.diagrams = list(diagrams)
        self.document = Document()
        section = self.document.sections[0]
        section.page_width, section.page_height = Cm(21), Cm(29.7)
        section.left_margin = section.right_margin = Cm(2.5)
        self.document.styles["Normal"].font.name = "Calibri"
        self.document.styles["Normal"].font.size = Pt(11)

    def write(self, text: str) -> bytes:
        # A front matter block is for tools, not for readers.
        text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.DOTALL)
        self.blocks(MarkdownIt("commonmark").enable(["table", "strikethrough"]).parse(text))
        stream = io.BytesIO()
        self.document.save(stream)
        return stream.getvalue()

    def blocks(self, tokens: list[Token]) -> None:
        lists: list[str] = []
        index, quote, first = 0, 0, False
        while index < len(tokens):
            token = tokens[index]
            match token.type:
                case "heading_open":
                    level = min(int(token.tag[1]), 9)
                    self.inline(self.document.add_heading(level=level), tokens[index + 1])
                    index += 2
                case "bullet_list_open" | "ordered_list_open":
                    lists.append("List Bullet" if token.type[0] == "b" else "List Number")
                    if lists[-1] == "List Number":
                        lists[-1] = self.numbering()
                case "bullet_list_close" | "ordered_list_close":
                    lists.pop()
                case "list_item_open":
                    first = True
                case "blockquote_open":
                    quote += 1
                case "blockquote_close":
                    quote -= 1
                case "paragraph_open":
                    self.paragraph(tokens[index + 1], lists, quote, first)
                    first = False
                    index += 2
                case "fence" | "code_block":
                    self.fence(token)
                case "table_open":
                    end = next(
                        i for i in range(index, len(tokens)) if tokens[i].type == "table_close"
                    )
                    self.table(tokens[index:end])
                    index = end
                case "hr":
                    self.rule()
                case "html_block":
                    text = re.sub(r"<!--.*?-->|<[^>]+>", "", token.content, flags=re.DOTALL)
                    if text.strip():
                        self.document.add_paragraph(text.strip())
            index += 1

    def numbering(self) -> str:
        """A numbered list of its own, so that every list starts from one."""
        part = self.document.part.numbering_part.element
        style = self.document.styles["List Number"].element
        source = style.pPr.numPr.numId.val
        number = next(item for item in part.num_lst if item.numId == source)
        fresh = part.add_num(number.abstractNumId.val)
        fresh.add_lvlOverride(0).add_startOverride(1)
        return f"#{fresh.numId}"

    def paragraph(self, token: Token, lists: list[str], quote: int, first: bool) -> None:
        paragraph = self.document.add_paragraph()
        if quote:
            paragraph.style = "Quote"
        if lists:
            depth, style = len(lists), lists[-1]
            if first:
                paragraph.style = "List Number" if style.startswith("#") else style
                if style.startswith("#"):
                    properties = paragraph._p.get_or_add_pPr().get_or_add_numPr()
                    properties.get_or_add_ilvl().val = 0
                    properties.get_or_add_numId().val = int(style[1:])
            paragraph.paragraph_format.left_indent = Cm(0.63 * depth + (0 if first else 0.1))
            if first:
                paragraph.paragraph_format.first_line_indent = Cm(-0.63)
        self.inline(paragraph, token)

    def inline(self, paragraph: Paragraph, token: Token) -> None:
        bold = italic = strike = 0
        link = ""
        for child in token.children or []:
            match child.type:
                case "strong_open" | "strong_close":
                    bold += 1 if child.nesting > 0 else -1
                case "em_open" | "em_close":
                    italic += 1 if child.nesting > 0 else -1
                case "s_open" | "s_close":
                    strike += 1 if child.nesting > 0 else -1
                case "link_open":
                    link = str(child.attrs.get("href", ""))
                case "link_close":
                    link = ""
                case "image":
                    self.image(paragraph, str(child.attrs.get("src", "")), child.content)
                case "hardbreak":
                    paragraph.add_run().add_break()
                case "text" | "code_inline" | "softbreak":
                    content = " " if child.type == "softbreak" else child.content
                    run = paragraph.add_run(content)
                    run.bold, run.italic = bool(bold) or None, bool(italic) or None
                    run.font.strike = bool(strike) or None
                    if child.type == "code_inline":
                        run.font.name, run.font.size = CODE, Pt(10)
                    if link:
                        self.link(paragraph, run, link)

    def link(self, paragraph: Paragraph, run: Any, target: str) -> None:
        run.font.color.rgb, run.font.underline = RGBColor(0x1C, 0x52, 0xCC), True
        if not re.match(r"(https?|mailto):", target):
            return
        key = paragraph.part.relate_to(target, RELATIONSHIP_TYPE.HYPERLINK, is_external=True)
        element = OxmlElement("w:hyperlink")
        element.set(qn("r:id"), key)
        run._r.addprevious(element)
        element.append(run._r)

    def picture(self, paragraph: Paragraph, data: bytes) -> bool:
        try:
            shape = paragraph.add_run().add_picture(io.BytesIO(data))
        except Exception:
            # Word does not know every format, SVG first of all.
            return False
        if shape.width > WIDTH:
            shape.height = int(shape.height * WIDTH / shape.width)
            shape.width = WIDTH
        return True

    def image(self, paragraph: Paragraph, source: str, label: str) -> None:
        if not re.match(r"\w+:", source):
            # Markdown gives an address: a space or an accent of the name comes as %20 or %C3%A9.
            name = unquote(source.split("#")[0])
            try:
                target = safe_path(self.root, str(self.folder / name))
                if target.is_file() and self.picture(paragraph, target.read_bytes()):
                    return
            except WorkbenchError:
                pass
        paragraph.add_run(f"[{label or source}]").italic = True

    def fence(self, token: Token) -> None:
        if token.info.strip().split(" ")[0] == "mermaid" and self.diagrams:
            data = self.diagrams.pop(0)
            if data:
                paragraph = self.document.add_paragraph()
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                try:
                    if self.picture(paragraph, base64.b64decode(data.rpartition(",")[2])):
                        return
                except binascii.Error:
                    pass
        paragraph = self.document.add_paragraph()
        paragraph.paragraph_format.left_indent = Cm(0.2)
        self.shade(paragraph._p.get_or_add_pPr(), "F4F5F7")
        run = paragraph.add_run(token.content.rstrip("\n"))
        run.font.name, run.font.size = CODE, Pt(9.5)

    @staticmethod
    def shade(properties: Any, color: str) -> None:
        shading = OxmlElement("w:shd")
        shading.set(qn("w:val"), "clear")
        shading.set(qn("w:fill"), color)
        properties.append(shading)

    def rule(self) -> None:
        properties = self.document.add_paragraph()._p.get_or_add_pPr()
        borders, line = OxmlElement("w:pBdr"), OxmlElement("w:bottom")
        for name, value in (("val", "single"), ("sz", "6"), ("space", "1"), ("color", "C3C6CF")):
            line.set(qn(f"w:{name}"), value)
        borders.append(line)
        properties.append(borders)

    def table(self, tokens: list[Token]) -> None:
        rows: list[list[Token]] = []
        for token in tokens:
            if token.type == "tr_open":
                rows.append([])
            elif token.type == "inline":
                rows[-1].append(token)
        table = self.document.add_table(len(rows), max(map(len, rows)), style="Table Grid")
        for number, row in enumerate(rows):
            for column, token in enumerate(row):
                cell = table.cell(number, column)
                self.inline(cell.paragraphs[0], token)
                if number == 0:
                    self.shade(cell._tc.get_or_add_tcPr(), "E4E7EE")
                    for run in cell.paragraphs[0].runs:
                        run.bold = True
        self.document.add_paragraph()


def word(task: Task, path: str, text: str, diagrams: list[str]) -> bytes:
    safe_path(task.worktree, path)
    return Writer(task.worktree, path, diagrams).write(text)
