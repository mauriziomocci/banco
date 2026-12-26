"""Change the parameters of a Python function, its definition and its calls."""

import ast
import io
import re
import tokenize
from dataclasses import dataclass, field
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError

Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class Source:
    """A parsed file, with syntax tree positions turned into text indexes."""

    text: str
    tree: ast.Module = field(init=False)

    def __post_init__(self) -> None:
        try:
            self.tree = ast.parse(self.text)
        except SyntaxError as error:
            raise WorkbenchError(
                _("The code has a syntax error: {error}").format(error=error)
            ) from error
        self.lines = self.text.split("\n")
        self.starts = [0]
        for line in self.lines:
            self.starts.append(self.starts[-1] + len(line) + 1)

    def index(self, line: int, column: int) -> int:
        """The tree counts bytes, the text counts characters."""
        content = self.lines[line - 1]
        inside = column if content.isascii() else len(content.encode()[:column].decode())
        return self.starts[line - 1] + inside

    def start(self, node: Any) -> int:
        return self.index(node.lineno, node.col_offset)

    def end(self, node: Any) -> int:
        return self.index(node.end_lineno, node.end_col_offset)

    def segment(self, node: ast.AST | None) -> str:
        return self.text[self.start(node) : self.end(node)] if node else ""

    def tokens(self, start: int) -> Any:
        line = self.text.count("\n", 0, start)
        lead = start - self.starts[line]
        reader = io.StringIO(self.text[start:]).readline
        for token in tokenize.generate_tokens(reader):
            (row, column), (last, end) = token.start, token.end
            yield (
                token,
                self.starts[line + row - 1] + column + (lead if row == 1 else 0),
                self.starts[line + last - 1] + end + (lead if last == 1 else 0),
            )

    def parenthesis(self, start: int) -> tuple[int, int]:
        """What is inside the first round brackets after a position."""
        depth, square, opened = 0, 0, 0
        for token, first, last in self.tokens(start):
            if token.type != tokenize.OP:
                continue
            if token.string in "[]":
                square += 1 if token.string == "[" else -1
            elif token.string == "(" and (depth or not square):
                depth += 1
                opened = last if depth == 1 else opened
            elif token.string == ")" and depth:
                depth -= 1
                if not depth:
                    return opened, first
        raise WorkbenchError(_("The signature cannot be read."))


@dataclass(frozen=True)
class Definition:
    node: Function
    source: Source
    owner: str

    @property
    def bound(self) -> bool:
        """Called on an instance or a class, so the first parameter is not in the call."""
        names = {getattr(item, "id", "") for item in self.node.decorator_list}
        return bool(self.owner) and "staticmethod" not in names

    @property
    def positional(self) -> list[ast.arg]:
        return [*self.node.args.posonlyargs, *self.node.args.args]

    @property
    def editable(self) -> list[str]:
        """The names the user can move, remove or add to. self and *args stay where they are."""
        first = 1 if self.bound else 0
        plain = [item.arg for item in self.positional[first:]]
        return plain + [item.arg for item in self.node.args.kwonlyargs]


def find(text: str, position: int) -> Definition:
    source = Source(text)
    stack: list[tuple[ast.AST, str]] = [(source.tree, "")]
    while stack:
        parent, owner = stack.pop()
        for node in ast.iter_child_nodes(parent):
            if isinstance(node, Function):
                start = source.start(node)
                name = start + text[start:].index("def ") + 4
                name += len(text[name:]) - len(text[name:].lstrip())
                if name <= position <= name + len(node.name):
                    return Definition(node, source, owner)
            stack.append((node, node.name if isinstance(node, ast.ClassDef) else ""))
    raise WorkbenchError(_("Place the caret on the name of a function, where it is defined."))


@dataclass
class Plan:
    """The new order, checked against the current function."""

    definition: Definition
    wanted: list[dict[str, Any]]

    def __post_init__(self) -> None:
        current = self.definition.editable
        self.only = {item.arg for item in self.definition.node.args.kwonlyargs}
        kept = [item["name"] for item in self.wanted if not item.get("new")]
        fresh = [item["name"] for item in self.wanted if item.get("new")]
        if any(name not in current for name in kept):
            raise WorkbenchError(_("The parameters no longer match the function."))
        if len({*kept, *fresh}) != len(self.wanted) or set(fresh) & set(current):
            raise WorkbenchError(_("Two parameters have the same name."))
        for item in self.wanted:
            if not item.get("new"):
                continue
            if not item["name"].isidentifier():
                raise WorkbenchError(
                    _("{name} is not a valid name.").format(name=item["name"] or _("Empty"))
                )
            for key in ("value", "default"):
                if text := str(item.get(key) or "").strip():
                    expression(text)
            if not str(item.get("value") or item.get("default") or "").strip():
                raise WorkbenchError(
                    _("{name} needs a default value or one for the calls.").format(
                        name=item["name"]
                    )
                )
        if kept == current and not fresh:
            raise WorkbenchError(_("The signature has not changed."))
        self.plain = [item for item in self.wanted if item["name"] not in self.only]
        self.keyword = [item for item in self.wanted if item["name"] in self.only]

    def header(self) -> str:
        """The new text between the brackets of the definition, types and defaults included."""
        node, source = self.definition.node.args, self.definition.source
        places = self.definition.positional
        defaults = [None] * (len(places) - len(node.defaults)) + list(node.defaults)
        values = dict(zip((item.arg for item in places), defaults, strict=True))
        values |= dict(zip((item.arg for item in node.kwonlyargs), node.kw_defaults, strict=True))
        known = {item.arg: item for item in [*places, *node.kwonlyargs]}

        def write(item: dict[str, Any]) -> str:
            if item.get("new"):
                default = str(item.get("default") or "").strip()
                return item["name"] + (f"={default}" if default else "")
            text = source.segment(known[item["name"]])
            value = source.segment(values[item["name"]])
            typed = known[item["name"]].annotation is not None
            return text if not value else f"{text} = {value}" if typed else f"{text}={value}"

        first = [source.segment(places[0])] if self.definition.bound and places else []
        parts = first + [write(item) for item in self.plain]
        if node.posonlyargs:
            old = {item.arg for item in node.posonlyargs}
            count = max(
                (at for at, item in enumerate(self.plain, 1) if item["name"] in old), default=0
            )
            if count or first:
                parts.insert(len(first) + count, "/")
        if node.vararg:
            parts.append(f"*{source.segment(node.vararg)}")
        elif self.keyword:
            parts.append("*")
        parts += [write(item) for item in self.keyword]
        if node.kwarg:
            parts.append(f"**{source.segment(node.kwarg)}")
        return ", ".join(parts)

    def call(self, source: Source, node: ast.Call, write: Any) -> str | None:
        """The new arguments of a call, or None when it cannot be told what goes where."""
        if any(isinstance(item, ast.Starred) for item in node.args):
            return None
        if any(item.arg is None for item in node.keywords):
            return None
        definition = self.definition
        given = list(node.args)
        lead: list[str] = []
        if definition.bound:
            receiver = node.func.value if isinstance(node.func, ast.Attribute) else None
            if isinstance(receiver, ast.Name) and receiver.id == definition.owner:
                decorators = {getattr(item, "id", "") for item in definition.node.decorator_list}
                if "classmethod" not in decorators:
                    if not given:
                        return None
                    lead = [write(given.pop(0))]
        skip = 1 if definition.bound else 0
        names = [item.arg for item in definition.positional[skip:]]
        if len(given) > len(names):
            return None
        by_place = dict(zip(names, given, strict=False))
        by_name = {item.arg: item.value for item in node.keywords}
        parts, keywords = lead, []
        contiguous = True
        for item in self.plain:
            name = item["name"]
            if item.get("new"):
                value = str(item.get("value") or "").strip()
                if not value:
                    contiguous = False
                    continue
                if contiguous:
                    parts.append(value)
                else:
                    keywords.append(f"{name}={value}")
            elif name in by_place:
                text = write(by_place[name])
                if contiguous:
                    parts.append(text)
                else:
                    keywords.append(f"{name}={text}")
            else:
                contiguous = False
                if name in by_name:
                    keywords.append(f"{name}={write(by_name[name])}")
        kept = {item["name"] for item in self.keyword}
        for name, value in by_name.items():
            known = name in definition.editable
            if name in kept or not known:
                keywords.append(f"{name}={write(value)}")
        return ", ".join([*parts, *keywords])


def expression(text: str) -> None:
    try:
        ast.parse(text, mode="eval")
    except SyntaxError as error:
        raise WorkbenchError(_("{text} is not a Python expression.").format(text=text)) from error


def rewrite_calls(
    text: str, names: set[int], plan: Plan
) -> tuple[list[tuple[int, int, str]], list[tuple[int, str]]]:
    """Edits for the calls whose function name starts at one of these positions.

    The second list tells the uses that the user has to look at, and why.
    """
    source = Source(text)
    calls: dict[int, ast.Call] = {}
    for node in ast.walk(source.tree):
        if isinstance(node, ast.Call):
            function = node.func
            place = source.start(function)
            if isinstance(function, ast.Attribute):
                place = source.end(function) - len(function.attr)
            if place in names:
                calls[place] = node
    done: dict[tuple[int, int], str] = {}

    def write(node: ast.AST) -> str:
        """The text of an argument, with the calls inside it already rewritten."""
        start, end = source.start(node), source.end(node)
        inner = [span for span in done if start <= span[0] and span[1] <= end]
        result = text[start:end]
        for first, last in sorted(inner, reverse=True):
            result = result[: first - start] + done.pop((first, last)) + result[last - start :]
        return result

    doubts = []
    size = {place: source.end(node) - source.start(node) for place, node in calls.items()}
    for place in sorted(calls, key=size.__getitem__):
        node = calls[place]
        opened, closed = source.parenthesis(source.end(node.func))
        before = dict(done)
        arguments = plan.call(source, node, write)
        if arguments is None:
            done.clear()
            done.update(before)
            doubts.append(
                (place, _("the arguments are passed with * or **, or cannot be recognized"))
            )
        elif arguments != text[opened:closed].strip():
            done[opened, closed] = arguments
    for place in names - set(calls):
        before = text[text.rfind("\n", 0, place) + 1 : place]
        if not re.search(r"\b(import|def|from)\b", before):
            doubts.append((place, _("it is used without being called")))
    return [(start, end, value) for (start, end), value in done.items()], doubts
