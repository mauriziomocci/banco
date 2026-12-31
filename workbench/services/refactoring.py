"""Refactoring with a preview: every operation returns edits, and nothing is written until applied.

Python goes through rope and jedi, JavaScript and TypeScript through the compiler's language
service. Other languages only get a rename by text, where the user picks every occurrence.
"""

import ast
import difflib
import hashlib
import json
import keyword
import os
import re
import shutil
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import jedi
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop as noop
from rope.base.exceptions import RopeError
from rope.base.project import Project as RopeProject
from rope.base.pynames import ImportedModule, ImportedName
from rope.base.pyobjects import AbstractModule
from rope.refactor import inline, move, rename
from rope.refactor.extract import ExtractMethod, ExtractVariable
from rope.refactor.importutils import ImportOrganizer

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import history, signatures, toolbox
from workbench.services.git import ask, git, parse_diff
from workbench.services.modules import (
    SCRIPT_SUFFIXES,
    bytes_of,
    list_files,
    movable,
    own_path,
    read_file,
    relocate,
    rename_file,
    safe_path,
)
from workbench.services.shell import capture, project_env, site_packages

SCRIPTS = tuple(end for end in SCRIPT_SUFFIXES if end != ".vue")
MAX_LOOSE = 400
MAX_NOTES = 100
# Before a key of the stamps: not a file that was read, but one that the apply has to rename.
MOVE = "move:"


@dataclass(frozen=True)
class Edit:
    path: str
    start: int
    end: int
    text: str
    # False when only the text matches: strings, templates, or code whose type is not known.
    sure: bool = True


def cannot_read(path: str, error: object) -> WorkbenchError:
    return WorkbenchError(_("Cannot read {path}. {error}").format(path=path, error=error))


@contextmanager
def naming_locked_files(root: str) -> Iterator[None]:
    """Rope and jedi read the project by themselves, and stop at a file they may not read."""
    try:
        yield
    except PermissionError as error:
        reason = _("You may not read this file: check its permissions, then try again.")
        raise cannot_read(os.path.relpath(error.filename, root), reason) from error


def to_change(root: str, path: str) -> str:
    """A file that has to change. It is not skipped: half a rename breaks the code."""
    try:
        return normalized(root, path)
    except WorkbenchError as error:
        raise cannot_read(path, error) from error


def normalized(root: str, path: str) -> str:
    return read_file(root, path).replace("\r\n", "\n")


def as_shown(root: str, path: str) -> str:
    """For a file that is looked at and not rewritten: a usage in another encoding is a usage."""
    return bytes_of(safe_path(root, path)).decode(errors="replace").replace("\r\n", "\n")


def fingerprint(root: str, path: str) -> str:
    target = safe_path(root, path)
    return hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else ""


def offset(text: str, line: int, column: int) -> int:
    """From the editor's position, which counts UTF-16 units, to a Python index."""
    lines = text.split("\n")
    if not 1 <= line <= len(lines):
        raise WorkbenchError(_("The position no longer exists: the file has changed."))
    content = lines[line - 1]
    inside = content.encode("utf-16-le")[: column * 2].decode("utf-16-le", "ignore")
    return sum(len(item) + 1 for item in lines[: line - 1]) + len(inside)


def from_utf16(text: str, position: int) -> int:
    if text.isascii():
        return position
    return len(text.encode("utf-16-le")[: position * 2].decode("utf-16-le", "ignore"))


def to_utf16(text: str, position: int) -> int:
    return position if text.isascii() else len(text[:position].encode("utf-16-le")) // 2


def word_at(text: str, position: int) -> tuple[int, int]:
    for match in re.finditer(r"[^\W\d][\w$]*", text):
        if match.start() <= position <= match.end():
            return match.span()
        if match.start() > position:
            break
    raise WorkbenchError(_("Place the caret on a name."))


def spot(text: str, position: int) -> tuple[int, str]:
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    return text.count("\n", 0, position) + 1, text[start : end if end >= 0 else None]


# --- Python ----------------------------------------------------------------------------------
class Python:
    def __init__(self, task: Task) -> None:
        self.root = str(Path(task.worktree).resolve())
        self.paths = [path for path in list_files(self.root) if path.endswith(".py")]
        self.project = RopeProject(
            self.root,
            ropefolder=None,
            python_path=site_packages(task.project.path),
            ignored_resources=[".git", ".venv", "venv", "node_modules", "__pycache__", "*.pyc"],
            automatic_soa=False,
            save_history=False,
        )

    def _all(self) -> list[Any]:
        return [self.project.get_resource(path) for path in self.paths]

    def _edits(self, changes: Any) -> tuple[list[Edit], list[dict[str, str]]]:
        edits: list[Edit] = []
        moves: list[dict[str, str]] = []
        for change in getattr(changes, "changes", [changes]):
            if hasattr(change, "changes"):
                more, moved = self._edits(change)
                edits += more
                moves += moved
            elif hasattr(change, "new_contents"):
                path = change.resource.path
                edits += difference(path, to_change(self.root, path), change.new_contents)
            elif hasattr(change, "new_resource"):
                moves.append({"from": change.resource.path, "to": change.new_resource.path})
        return edits, moves

    def run(self, action: str, path: str, start: int, end: int, data: dict[str, Any]) -> Any:
        try:
            with naming_locked_files(self.root):
                return self._run(action, path, start, end, data)
        except RopeError as error:
            raise WorkbenchError(
                _("This cannot be done here: {error}").format(error=error)
            ) from error
        except RecursionError as error:
            text = _("Banco cannot follow this code well enough to change it: nothing was changed.")
            raise WorkbenchError(text) from error
        except SyntaxError as error:
            raise WorkbenchError(
                _("The Python code cannot be parsed: {error}").format(error=error)
            ) from error
        finally:
            self.project.close()

    def _run(self, action: str, path: str, start: int, end: int, data: dict[str, Any]) -> Any:
        project, resource = self.project, self.project.get_resource(path)
        name, everywhere = str(data.get("name", "")), self._all()
        match action:
            case "rename":
                renaming = rename.Rename(project, resource, start)
                changes = renaming.get_changes(name, in_hierarchy=True, resources=everywhere)
                # The words are those of rope, the file or folder to rename is decided here.
                return self._edits(changes)[0], self._module_move(renaming, name)
            case "extract_variable":
                changes = ExtractVariable(project, resource, start, end).get_changes(name)
            case "extract_function":
                changes = ExtractMethod(project, resource, start, end).get_changes(name)
            case "inline":
                changes = inline.create_inline(project, resource, start).get_changes(
                    resources=everywhere
                )
            case "move":
                mover = move.create_move(project, resource, start)
                if not isinstance(mover, move.MoveGlobal):
                    raise WorkbenchError(_("Only functions and classes of a module can be moved."))
                target = project.get_resource(existing(self.root, str(data.get("to", "")), ".py"))
                changes = mover.get_changes(target, resources=everywhere)
            case "imports":
                changes = ImportOrganizer(project).organize_imports(resource)
                if changes is None:
                    return [], []
            case "move_file":
                return self._move_file(resource, path, str(data.get("to", "")))
            case _:
                raise WorkbenchError(_("This operation is not available for Python."))
        return self._edits(changes)

    def _named(self, renaming: Any) -> Any:
        """The file or folder of the module that the word names, or None."""
        pyname = renaming.old_pyname
        # Only an import names a module: a variable that holds one has a name of its own.
        if not isinstance(pyname, ImportedModule | ImportedName):
            return None
        found = pyname.get_object()
        if isinstance(found, AbstractModule):
            return found.get_resource()
        if not isinstance(pyname, ImportedModule) or pyname.level:
            return None
        # A folder without __init__.py is a package to Python; rope takes it for a source folder,
        # and does not look for modules in the root, where Python is started.
        return self.project.find_relative_module(pyname.module_name, self.project.root, 1)

    def _module_move(self, renaming: Any, name: str) -> list[dict[str, str]]:
        """The file or folder that a rename takes with it: the one of the module so called.

        Rope also moves a module when only an alias of it is renamed, puts a folder inside the
        one that already has the new name, and leaves where it is one without __init__.py.
        """
        resource = self._named(renaming)
        if resource is None:
            return []
        old, inside = Path(resource.path), f"{resource.path}/"
        ours = any(path == resource.path or path.startswith(inside) for path in self.paths)
        if not ours or (old.name if resource.is_folder() else old.stem) != renaming.old_name:
            return []
        new = old.with_name(name if resource.is_folder() else name + old.suffix)
        return [{"from": resource.path, "to": new.as_posix()}]

    def _move_file(self, resource: Any, path: str, target: str) -> Any:
        """Edits for the modules that import a file about to be renamed or moved."""
        if not target.endswith(".py"):
            return [], []
        old, new = Path(path), Path(target)
        edits: list[Edit] = []
        everywhere = self._all()
        if old.parent != new.parent:
            if old.name != new.name:
                raise WorkbenchError(_("Change the name and the folder in two separate steps."))
            folder = str(new.parent) if str(new.parent) != "." else ""
            destination = self.project.get_resource(folder)
            if not (Path(self.root, folder) / "__init__.py").is_file() and folder:
                raise WorkbenchError(
                    _("The destination folder is not a package: __init__.py is missing.")
                )
            changes = move.create_move(self.project, resource).get_changes(
                destination, resources=everywhere
            )
        else:
            changes = rename.Rename(self.project, resource).get_changes(
                new.stem, resources=everywhere
            )
        edits = self._edits(changes)[0]
        return edits, []


# --- JavaScript and TypeScript -----------------------------------------------------------------
def scripts(task: Task, action: str, path: str, start: int, end: int, data: Any) -> dict[str, Any]:
    root = str(Path(task.worktree).resolve())
    env = project_env(task.project.path, task.worktree)
    node = shutil.which("node", path=env["PATH"])
    if not node:
        raise WorkbenchError(_("JavaScript and TypeScript require Node to be installed."))
    source = normalized(root, path)
    library = toolbox.folder(toolbox.TYPESCRIPT) / "package/lib/typescript.js"
    request = {
        "typescript": str(library),
        "root": root,
        "files": [name for name in list_files(root) if name.endswith(SCRIPTS)],
        "action": action,
        "path": path,
        "start": to_utf16(source, start),
        "end": to_utf16(source, end),
        "name": str(data.get("name", "")),
        "to": str(data.get("to", "")),
    }
    command = [node, "--max-old-space-size=4096", str(toolbox.BUNDLED / "refactor.js")]
    result = capture(command, root, env=env, stdin=json.dumps(request), timeout=120)
    if result.returncode:
        raise WorkbenchError(
            _("The analysis failed:\n{error}").format(error=result.stderr.strip()[-1200:])
        )
    answer = json.loads(result.stdout)
    if answer.get("error"):
        raise WorkbenchError(answer["error"])
    return answer


def script_edits(root: str, answer: dict[str, Any]) -> list[Edit]:
    edits = []
    for item in answer["edits"]:
        text = "" if item["create"] else to_change(root, item["path"])
        start, end = from_utf16(text, item["start"]), from_utf16(text, item["end"])
        edits.append(Edit(item["path"], start, end, item["text"]))
    return edits


# --- shared --------------------------------------------------------------------------------------
def difference(path: str, old: str, new: str) -> list[Edit]:
    """The smallest line edits that turn one text into the other."""
    before, after = old.splitlines(keepends=True), new.splitlines(keepends=True)
    starts = [0]
    for line in before:
        starts.append(starts[-1] + len(line))
    return [
        Edit(path, starts[a], starts[b], "".join(after[c:d]))
        for kind, a, b, c, d in difflib.SequenceMatcher(None, before, after, False).get_opcodes()
        if kind != "equal"
    ]


def words(text: str, word: str) -> list[int]:
    return [m.start() for m in re.finditer(rf"(?<![\w$]){re.escape(word)}(?![\w$])", text)]


def renamed_words(path: str, old: str, new: str, word: str, name: str) -> list[Edit]:
    """Which occurrences of the word a rename changed, one by one."""
    edits, shift = [], 0
    for start in words(old, word):
        if new.startswith(name, start + shift) and not (
            new.startswith(word, start + shift) and len(word) > len(name)
        ):
            edits.append(Edit(path, start, start + len(word), name))
            shift += len(name) - len(word)
    return edits


def valid_name(name: str) -> str:
    if not re.fullmatch(r"[^\W\d][\w$]*", name) or keyword.iskeyword(name):
        raise WorkbenchError(_("The name is not valid."))
    return name


def existing(root: str, path: str, *endings: str) -> str:
    if not path.endswith(endings) or not safe_path(root, path).is_file():
        raise WorkbenchError(_("Choose an existing file of the project."))
    return path


def loose(
    root: str, word: str, name: str, known: set[tuple[str, int]]
) -> tuple[list[Edit], list[str]]:
    """The same word elsewhere: templates, strings, comments, code that could not be resolved.

    With the files that have it and could not be read.
    """
    result = ask(root, "grep", "-lIwFz", "--untracked", "-e", word)
    edits: list[Edit] = []
    unread: list[str] = []
    for path in sorted(filter(None, result.stdout.split("\0"))):
        try:
            text = normalized(root, path)
        except WorkbenchError as error:
            unread.append(f"{path}: {error}")
            continue
        for start in words(text, word):
            if (path, start) not in known:
                edits.append(Edit(path, start, start + len(word), name, sure=False))
        if len(edits) > MAX_LOOSE:
            break
    return edits[:MAX_LOOSE], shortened(unread)


def rename_edits(
    task: Task, path: str, start: int, end: int, data: Any
) -> tuple[list[Edit], list[dict[str, str]], list[str]]:
    """The words to change, the files or folders to rename (a module is both), and the notes."""
    root = str(Path(task.worktree).resolve())
    name = valid_name(str(data.get("name", "")).strip())
    source = normalized(root, path)
    first, last = word_at(source, start)
    word = source[first:last]
    if word == name:
        raise WorkbenchError(_("The name has not changed."))
    sure: list[Edit] = []
    moves: list[dict[str, str]] = []
    if path.endswith(".py"):
        python = Python(task)
        changes, moves = python.run("rename", path, first, last, {"name": name})
        by_path = defaultdict(list)
        for edit in changes:
            by_path[edit.path].append(edit)
        for changed, edits in by_path.items():
            old = normalized(root, changed)
            sure += renamed_words(changed, old, applied(old, edits), word, name)
    elif path.endswith(SCRIPTS):
        sure = script_edits(root, scripts(task, "rename", path, first, last, {"name": name}))
    others, unread = loose(root, word, name, {(edit.path, edit.start) for edit in sure})
    return sure + others, moves, unread


def applied(text: str, edits: list[Edit]) -> str:
    ordered = sorted(edits, key=lambda edit: (edit.start, edit.end))
    for before, after in zip(ordered, ordered[1:], strict=False):
        if before.end > after.start:
            raise WorkbenchError(_("Two changes overlap: run the preview again."))
    for edit in reversed(ordered):
        text = text[: edit.start] + edit.text + text[edit.end :]
    return text


def preview(task: Task, action: str, path: str, data: dict[str, Any]) -> dict[str, Any]:
    root = str(Path(task.worktree).resolve())
    source = normalized(root, path)
    start = offset(source, int(data.get("line", 1)), int(data.get("column", 0)))
    end = offset(source, int(data.get("end_line", 1)), int(data.get("end_column", 0)))
    start, end = min(start, end), max(start, end)
    if action.startswith("extract"):
        valid_name(str(data.get("name", "")))
        # A selection often takes the spaces around the expression too.
        chosen = source[start:end]
        end -= len(chosen) - len(chosen.rstrip())
        start += len(chosen) - len(chosen.lstrip())
        if start >= end:
            raise WorkbenchError(_("Select the code to extract first."))
    notes: list[str] = []
    moves: list[dict[str, str]] = []
    if action == "rename":
        edits, moves, notes = rename_edits(task, path, start, end, data)
    elif action == "signature":
        if not path.endswith(".py"):
            raise WorkbenchError(_("Changing the signature is currently possible only in Python."))
        edits, notes = signature_edits(root, path, start, data.get("parameters") or [])
    elif path.endswith(".py"):
        edits = Python(task).run(action, path, start, end, data)[0]
    elif path.endswith(SCRIPTS):
        if action == "move":
            existing(root, str(data.get("to", "")), *SCRIPTS)
        edits = script_edits(root, scripts(task, action, path, start, end, data))
    else:
        raise WorkbenchError(_("Only rename is available for this file type."))
    if path.endswith(".py"):
        still_valid(root, [edit for edit in edits if edit.sure])
    rows = []
    for edit in sorted(edits, key=lambda item: (not item.sure, item.path, item.start)):
        text = normalized(root, edit.path)
        line, content = spot(text, edit.start)
        rows.append(asdict(edit) | {"line": line, "before": content[:300]})
    changed = {edit.path for edit in edits}
    return {
        "action": action,
        "edits": rows,
        "stamps": {name: fingerprint(root, name) for name in changed}
        | {MOVE + move["from"]: move["to"] for move in moves},
        "notes": [*map(move_note, moves), *notes],
        "files": diff(root, [edit for edit in edits if edit.sure]) if action != "rename" else [],
    }


def move_note(move: dict[str, str]) -> str:
    return _("When you apply, {old} becomes {new}.").format(old=move["from"], new=move["to"])


def diff(root: str, edits: list[Edit]) -> list[dict[str, Any]]:
    """The preview as a diff, in the form the page already knows."""
    raw = []
    for path in sorted({edit.path for edit in edits}):
        old = normalized(root, path)
        new = applied(old, [edit for edit in edits if edit.path == path])
        raw.append(f"diff --git a/{path} b/{path}")
        lines = difflib.unified_diff(old.split("\n"), new.split("\n"), "a", "b", lineterm="")
        raw += list(lines)[2:]
    return parse_diff("\n".join(raw))


# What the last refactoring of each task changed and renamed, to take it back.
_last: dict[int, tuple[dict[str, tuple[bytes, str]], dict[str, str]]] = {}


def moved(path: str, moves: dict[str, str]) -> str:
    """Where a path is once the files and folders of `moves` have been renamed."""
    for old, new in moves.items():
        if path == old or path.startswith(f"{old}/"):
            return new + path[len(old) :]
    return path


def writable(path: Path) -> Path:
    """Asked of every file before the first is touched: a refusal half way leaves half a change."""
    if not os.access(path, os.W_OK):
        text = _("You may not write this file: check its permissions, then try again.")
        raise WorkbenchError(text)
    return path


def put(root: str, renames: list[tuple[Path, Path]], files: dict[str, bytes], moves: dict) -> None:
    """The renames first, which the disk may refuse; then the files, where they are after them."""
    for source, destination in renames:
        relocate(source, destination)
    for path, content in files.items():
        safe_path(root, moved(path, moves)).write_bytes(content)


def apply(task: Task, edits: list[dict[str, Any]], stamps: dict[str, str]) -> int:
    """Write the chosen edits, all or none, if no file changed since the preview."""
    root = str(Path(task.worktree).resolve())
    by_path: dict[str, list[Edit]] = defaultdict(list)
    for item in edits:
        edit = Edit(str(item["path"]), int(item["start"]), int(item["end"]), str(item["text"]))
        by_path[edit.path].append(edit)
    if not by_path:
        raise WorkbenchError(_("Select at least one change."))
    moves = {key.removeprefix(MOVE): str(to) for key, to in stamps.items() if key.startswith(MOVE)}
    # Before anything is written: imports of a file that did not move stop the program.
    renames = [movable(root, old, new) for old, new in moves.items()]
    written: dict[str, bytes] = {}
    before: dict[str, bytes] = {}
    for path, group in by_path.items():
        target = safe_path(root, path)
        if stamps.get(path) != fingerprint(root, path):
            raise WorkbenchError(
                _("{path} changed after the preview: run it again.").format(path=path)
            )
        before[path] = writable(target).read_bytes()
        text = applied(normalized(root, path), group)
        windows = b"\r\n" in before[path]
        written[path] = (text.replace("\n", "\r\n") if windows else text).encode()
    for path in before:
        history.remember(task, path, noop("refactoring"))
    put(root, renames, written, moves)
    after = {path: (old, fingerprint(root, moved(path, moves))) for path, old in before.items()}
    _last[task.pk] = after, moves
    return len(written)


def undo(task: Task) -> int:
    root = str(Path(task.worktree).resolve())
    last = _last.get(task.pk)
    if not last:
        raise WorkbenchError(_("There is no refactoring to undo."))
    files, moves = last
    if changed := [
        path
        for path, (_old, stamp) in files.items()
        if fingerprint(root, moved(path, moves)) != stamp
    ]:
        raise WorkbenchError(
            _("Cannot undo: {files} changed afterwards.").format(files=", ".join(changed))
        )
    renames = [movable(root, new, old) for old, new in moves.items()]
    for path in files:
        writable(safe_path(root, moved(path, moves)))
    # Back under the old names, so the files are written there and not at their new places.
    put(root, renames, {path: old for path, (old, _stamp) in files.items()}, {})
    del _last[task.pk]
    return len(files)


def parameters(task: Task, path: str, data: dict[str, Any]) -> list[str]:
    if not path.endswith(".py"):
        raise WorkbenchError(_("Changing the signature is currently possible only in Python."))
    source = normalized(task.worktree, path)
    start = offset(source, int(data.get("line", 1)), int(data.get("column", 0)))
    return signatures.find(source, word_at(source, start)[0]).editable


def signature_edits(
    root: str, path: str, start: int, wanted: list[dict[str, Any]]
) -> tuple[list[Edit], list[str]]:
    """The definition and the calls that jedi can tie to it. The rest is told to the user."""
    source = normalized(root, path)
    first, last = word_at(source, start)
    definition = signatures.find(source, first)
    plan = signatures.Plan(definition, wanted)
    places: dict[str, set[int]] = defaultdict(set)
    for name in references(root, path, source, first):
        places[name[0]].add(name[1])
    opened, closed = definition.source.parenthesis(first)
    edits = [Edit(path, opened, closed, plan.header())]
    unread, notes = [], []
    word = source[first:last]
    for other in [name for name in list_files(root) if name.endswith(".py")]:
        found, doubts = [], []
        try:
            text = normalized(root, other)
            if places[other]:
                found, doubts = signatures.rewrite_calls(text, places[other], plan)
        except WorkbenchError as error:  # it may call the function: the user is told to look
            unread.append(f"{other}: {error}")
            continue
        edits += [Edit(other, *item) for item in found]
        for place in words(text, word):
            if place not in places[other] and text[place + len(word) :].lstrip(" ")[:1] == "(":
                before = text[text.rfind("\n", 0, place) + 1 : place]
                reason = _("another definition with the same name") if "def " in before else ""
                doubts.append((place, reason or _("not sure it is this function")))
        notes += [f"{other}:{spot(text, place)[0]}, {why}" for place, why in sorted(doubts)]
    return edits, shortened(unread + notes)


def shortened(notes: list[str]) -> list[str]:
    more = len(notes) - MAX_NOTES
    if more <= 0:
        return notes
    return [*notes[:MAX_NOTES], _("Other places not listed here: {count}.").format(count=more)]


def still_valid(root: str, edits: list[Edit]) -> None:
    """Whatever computed the edits, code that no longer parses is never offered."""
    for path in {edit.path for edit in edits if edit.path.endswith(".py")}:
        new = applied(normalized(root, path), [edit for edit in edits if edit.path == path])
        try:
            ast.parse(new)
        except SyntaxError as error:
            raise WorkbenchError(
                _("This way {path} would no longer be valid: {error}, line {line}.").format(
                    path=path, error=error.msg, line=error.lineno
                )
            ) from error


def references(root: str, path: str, source: str, start: int) -> list[tuple[str, int]]:
    """Every use of a Python name in the project: file and index of the name."""
    row, _ = spot(source, start)
    column = start - (source.rfind("\n", 0, start) + 1)
    script = jedi.Script(source, path=Path(root, path), project=jedi.Project(root))
    found = []
    with naming_locked_files(root):
        names = script.get_references(row, column, include_builtins=False)
    for name in names:
        if not name.module_path or not Path(name.module_path).is_relative_to(root):
            continue
        file = str(Path(name.module_path).relative_to(root))
        text = as_shown(root, file)
        starts = [0, *(match.end() for match in re.finditer("\n", text))]
        found.append((file, starts[name.line - 1] + name.column))
    return found


def move_file(task: Task, path: str, target: str) -> None:
    """Rename or move a file, and correct the modules that import it."""
    root = str(Path(task.worktree).resolve())
    edits: list[Edit] = []
    if path.endswith(".py"):
        edits = Python(task).run("move_file", path, 0, 0, {"to": target})[0]
    elif path.endswith(SCRIPTS):
        edits = script_edits(root, scripts(task, "move_file", path, 0, 0, {"to": target}))
    if own_path(root, path).is_symlink():  # What it leads to does not move.
        edits = [edit for edit in edits if edit.path != path]
    if not edits:
        rename_file(root, path, target)
        return
    stamps = {edit.path: fingerprint(root, edit.path) for edit in edits}
    apply(task, [asdict(edit) for edit in edits], stamps | {MOVE + path: target})


def usages(task: Task, path: str, line: int, column: int) -> dict[str, Any]:
    root = str(Path(task.worktree).resolve())
    source = normalized(root, path)
    first, last = word_at(source, offset(source, line, column))
    word, found, exact = source[first:last], set(), True
    if path.endswith(".py"):
        for name, place in references(root, path, source, first):
            found.add((name, spot(as_shown(root, name), place)[0]))
    elif path.endswith(SCRIPTS):
        for item in scripts(task, "usages", path, first, last, {})["usages"]:
            text = as_shown(root, item["path"])
            found.add((item["path"], spot(text, from_utf16(text, item["start"]))[0]))
    else:
        exact = False
        raw = git(root, "ls-files", "-z", "-co", "--exclude-standard")
        ending = Path(path).suffix
        for name in filter(lambda item: item.endswith(ending), raw.split("\0")):
            try:
                text = normalized(root, name)
            except WorkbenchError:
                continue
            found |= {(name, spot(text, start)[0]) for start in words(text, word)}
    known = set(list_files(root))
    hits = []
    for name, number in sorted(item for item in found if item[0] in known):
        content = as_shown(root, name).split("\n")[number - 1]
        hits.append({"path": name, "line": number, "text": content[:300]})
    return {"word": word, "exact": exact, "hits": hits}
