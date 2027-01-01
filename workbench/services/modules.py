"""Files of a worktree, the links between modules, and go to definition."""

import ast
import contextlib
import os
import posixpath
import re
import sys
from collections.abc import Iterable, Iterator
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

import jedi
from django.conf import settings
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.services.git import ask, git
from workbench.services.shell import site_packages

MAX_FILE_BYTES = settings.MAX_FILE_BYTES
# As one group that is never tried again: the two halves of `\r\n` are not two ends.
LINE_END = re.compile(r"(?>\r\n|\r|\n)")
SCRIPT_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue")
SCRIPT_IMPORT = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*|\bimport\s+)["']([^"'\n]+)["']"""
)
# The standard library alone: what is installed beside it is what Banco needs, not the project.
BASE_PREFIX = Path(sys.base_prefix).resolve()
STANDARD_PATHS = tuple(
    entry
    for entry in sys.path
    if not entry.endswith("-packages") and Path(entry).resolve().is_relative_to(BASE_PREFIX)
)
JAVA_IMPORT = re.compile(r"^\s*import\s+(?:static\s+)?([\w.]+)\s*;", re.MULTILINE)

SETTINGS_FILE = re.compile(r"\.env(rc)?([._-].*)?|.*\.env")
# Their names without the values: these are written to be read by everybody.
SAMPLE = re.compile(r"(?<![a-z])(dist|example|sample|template)(?![a-z])")
KEY_FILES = (
    *(".netrc", ".npmrc", ".pgpass", ".pypirc", "credentials.json"),
    *("id_dsa", "id_ecdsa", "id_ed25519", "id_rsa"),
    *("*.jks", "*.key", "*.keystore", "*.p12", "*.pem", "*.pfx"),
)


def holds_secrets(path: str) -> bool:
    """Whether passwords or keys are what a file is for. Only its name says it: a password written
    in a file of code is not found here."""
    name = PurePosixPath(path).name.lower()
    if SETTINGS_FILE.fullmatch(name):
        return not SAMPLE.search(name)
    return any(fnmatchcase(name, pattern) for pattern in KEY_FILES)


def inside_git(path: Path) -> bool:
    """Whether a relative path enters the folder of git, whose hooks run at the next command.

    A Mac and Windows open it as .GIT too, Windows also as ".git." and as GIT~1.
    """
    return any(part.casefold().rstrip(". ") in {".git", "git~1"} for part in path.parts)


def safe_path(root: str, relative: str) -> Path:
    base = Path(root).resolve()
    with _refusing_the_impossible():
        target = (base / relative).resolve()
    return _inside(base, target)


def own_file(root: str | Path, relative: str) -> Path | None:
    """A file to give to a model, if it is there and no link on the way leads out of the project."""
    try:
        path = safe_path(str(root), relative)
    except WorkbenchError:
        return None
    return path if path.is_file() else None


def own_path(root: str, relative: str) -> Path:
    """As safe_path, but a link at the end is itself, and not the file it leads to."""
    base, name = Path(root).resolve(), Path(relative).name
    if name in {"", ".."}:
        raise WorkbenchError(_("Path outside the worktree."))
    with _refusing_the_impossible():
        target = (base / relative).parent.resolve() / name
        with contextlib.suppress(OSError):  # Only for its name: here it may be missing.
            target.lstat()
    return _inside(base, target)


@contextlib.contextmanager
def _refusing_the_impossible() -> Iterator[None]:
    try:
        yield
    except RuntimeError as error:  # Python 3.12 does not follow a link that leads to itself
        raise WorkbenchError(_("The file does not exist.")) from error
    except ValueError as error:  # a null, or half a character: no file has such a name
        raise WorkbenchError(_("Path outside the worktree.")) from error


def is_taken(root: str, relative: str) -> bool:
    """Whether the name is in use. That of a link that leads nowhere is, though nothing exists."""
    return os.path.lexists(own_path(root, relative))


def _inside(base: Path, target: Path) -> Path:
    if not target.is_relative_to(base) or inside_git(target.relative_to(base)):
        raise WorkbenchError(_("Path outside the worktree."))
    return target


def list_files(root: str) -> list[str]:
    raw = git(root, "ls-files", "-z", "-co", "--exclude-standard", "--deduplicate")
    return sorted(path for path in raw.split("\0") if path and (Path(root) / path).is_file())


def bytes_of(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except PermissionError as error:
        text = _("You may not read this file: check its permissions, then try again.")
        raise WorkbenchError(text) from error


def read_file(root: str, relative: str) -> str:
    path = safe_path(root, relative)
    if not path.is_file():
        raise WorkbenchError(_("The file does not exist."))
    if path.stat().st_size > MAX_FILE_BYTES:
        raise WorkbenchError(_("File too large for the editor."))
    data = bytes_of(path)
    if b"\0" in data[:8000]:
        raise WorkbenchError(_("Binary file: it cannot be shown."))
    try:
        return data.decode()
    except UnicodeDecodeError as error:
        raise WorkbenchError(_("The file is not UTF-8.")) from error


MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def media(root: str, relative: str) -> tuple[Path, str]:
    """A document or picture that the page previews, with its type."""
    path = safe_path(root, relative)
    kind = MEDIA_TYPES.get(path.suffix.lower())
    if kind is None or not path.is_file():
        raise WorkbenchError(_("This file has no preview."))
    return path, kind


def write_file(root: str, relative: str, content: str, expected: str) -> None:
    """Save what the editor holds."""
    read_file(root, relative)  # refuses what the editor cannot open
    try:
        written, shown = content.encode(), expected.encode()
    except UnicodeEncodeError as error:
        text = _(
            "The text has a damaged character, which you may not see. It came in after "
            "the last save: undo or rewrite what you added since then, then try again."
        )
        raise WorkbenchError(text) from error
    if len(written) > MAX_FILE_BYTES:  # Once written, the editor could not open it again.
        raise WorkbenchError(
            _("The text was not saved: it is larger than 1.5 MB. Make it shorter.")
        )
    if not replace(safe_path(root, relative), written, shown):
        raise WorkbenchError(_("The file has changed in the meantime: reopen it before saving."))


def held(path: Path) -> bytes | None:
    """What is in a file, None when there is no file."""
    return path.read_bytes() if path.exists() else None


def replace(path: Path, content: bytes, expected: bytes | None) -> bool:
    """Write, unless somebody, agent included, changed the file since `expected` was read."""
    if held(path) != expected:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except PermissionError as error:
        text = _("You may not write this file: check its permissions, then try again.")
        raise WorkbenchError(text) from error
    except OSError as error:
        text = _("Cannot write it: {error}").format(error=error.strerror)
        raise WorkbenchError(text) from error
    return True


@contextlib.contextmanager
def _changing(failed: str) -> Iterator[None]:
    """Creating, moving and removing are refused by the folder, not by the file."""
    try:
        yield
    except PermissionError as error:
        text = _("You may not change this folder: check its permissions, then try again.")
        raise WorkbenchError(text) from error
    except OSError as error:
        raise WorkbenchError(failed.format(error=error.strerror)) from error


def create_file(root: str, relative: str) -> None:
    path = safe_path(root, relative)
    if path == Path(root).resolve() or not relative.strip() or relative.endswith("/"):
        raise WorkbenchError(_("Enter the file name."))
    if is_taken(root, relative):
        raise WorkbenchError(_("It already exists."))
    with _changing(_("Cannot create it: {error}")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()


def _hides(source: Path, destination: Path) -> bool:
    """Python reads a name once: a package and a module side by side hide one another."""
    if source.is_dir():
        return destination.with_name(f"{destination.name}.py").is_file()
    return source.suffix == ".py" and any(destination.with_suffix("").glob("*.py"))


def movable(root: str, relative: str, target: str) -> tuple[Path, Path]:
    """The two ends of a rename of a file or of a folder, if it can be done.

    A link is renamed itself, and leads where it led.
    """
    source, destination = own_path(root, relative), own_path(root, target)
    if not os.path.lexists(source):
        raise WorkbenchError(_("The file does not exist."))
    if is_taken(root, target) or _hides(source, destination):
        raise WorkbenchError(_("A file with that name already exists."))
    return source, destination


def relocate(source: Path, destination: Path) -> None:
    with _changing(_("Cannot write it: {error}")):
        destination.parent.mkdir(parents=True, exist_ok=True)
        source.rename(destination)


def rename_file(root: str, relative: str, target: str) -> None:
    """A link to a folder is renamed too: a folder is not."""
    source = own_path(root, relative)
    if source.is_dir() and not source.is_symlink():
        raise WorkbenchError(_("The file does not exist."))
    relocate(*movable(root, relative, target))


def delete_file(root: str, relative: str) -> None:
    """Of a link only the link goes away: the file it leads to stays."""
    path = own_path(root, relative)
    if not (path.is_symlink() or path.is_file()):
        raise WorkbenchError(_("The file does not exist."))
    with _changing(_("Cannot write it: {error}")):
        path.unlink()


def search(root: str, text: str) -> list[dict[str, Any]]:
    """Find a literal text in the project files, ignoring case.

    50 lines of a file and 300 in all are shown: one more of each says that there are others.
    """
    result = ask(root, "grep", "-nIiFz", "--untracked", "--max-count=51", "-e", text)
    if result.returncode > 1:
        raise WorkbenchError(result.stderr.strip())
    found = []
    for row in result.stdout.split("\n")[:301]:
        path, _, rest = row.partition("\0")
        line, _, content = rest.partition("\0")
        if line.isdigit():
            found.append({"path": path, "line": int(line), "text": content[:300]})
    return found


def complete(
    root: str, project_path: str, path: str, source: str, line: int, column: int
) -> list[dict[str, str]]:
    """Python completions at the cursor, computed on the unsaved text."""
    # Its folders are only read: no Python of the project runs, and any version of it will do.
    packages = [*site_packages(project_path), *STANDARD_PATHS]
    project = jedi.Project(Path(root).resolve(), sys_path=packages)
    script = jedi.Script(source, path=safe_path(root, path), project=project)
    try:
        names = script.complete(line, column)
    except (ValueError, RecursionError):
        return []
    return [{"label": item.name, "type": item.type} for item in names[:80]]


# --- links -------------------------------------------------------------------
def _python_links(source: str, path: str, files: frozenset[str]) -> list[tuple[int, str]]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    folder = posixpath.dirname(path)
    parents = [""]
    for part in folder.split("/") if folder else []:
        parents.append(posixpath.join(parents[-1], part))
    roots = [*parents, "src"]

    def resolve(module: str, bases: list[str]) -> str | None:
        stem = module.replace(".", "/")
        for base in bases:
            for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
                full = posixpath.normpath(posixpath.join(base, candidate))
                if full in files and full != path:
                    return full
        return None

    links: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            links += [
                (node.lineno, target)
                for alias in node.names
                if (target := resolve(alias.name, roots))
            ]
        elif isinstance(node, ast.ImportFrom):
            bases = roots
            if node.level:
                base = folder
                for _level in range(node.level - 1):
                    base = posixpath.dirname(base)
                bases = [base]
            prefix = f"{node.module}." if node.module else ""
            submodules = [resolve(prefix + alias.name, bases) for alias in node.names]
            package = resolve(node.module, bases) if node.module else None
            links += [(node.lineno, target) for target in submodules if target]
            if package and not all(submodules):
                links.append((node.lineno, package))
    return links


def _script_links(source: str, path: str, files: frozenset[str]) -> list[tuple[int, str]]:
    links = []
    for match in SCRIPT_IMPORT.finditer(source):
        name = match[1]
        if name.startswith("."):
            bases = [posixpath.join(posixpath.dirname(path), name)]
        elif name.startswith("@/"):
            before = path.split("src/")[0] if "src/" in path else ""
            bases = [f"{before}src/{name[2:]}"]
        else:
            continue
        for base in map(posixpath.normpath, bases):
            stem = re.sub(r"\.(js|jsx|mjs)$", "", base)
            options = [base, *(f"{stem}{end}" for end in SCRIPT_SUFFIXES)]
            options += [f"{base}/index{end}" for end in SCRIPT_SUFFIXES]
            if target := next((item for item in options if item in files and item != path), None):
                links.append((source.count("\n", 0, match.start(1)) + 1, target))
    return links


def _java_links(source: str, path: str, files: frozenset[str]) -> list[tuple[int, str]]:
    links = []
    for match in JAVA_IMPORT.finditer(source):
        parts = match[1].split(".")
        for size in (len(parts), len(parts) - 1):
            tail = "/".join(parts[:size]) + ".java"
            if target := next((f for f in files if f == tail or f.endswith(f"/{tail}")), None):
                links.append((source.count("\n", 0, match.start(1)) + 1, target))
                break
    return links


@lru_cache(maxsize=20_000)
def _links(root: str, path: str, _stamp: int, files: frozenset[str]) -> tuple[tuple[int, str], ...]:
    source = (Path(root) / path).read_text(errors="replace")
    if path.endswith(".py"):
        found = _python_links(source, path, files)
    elif path.endswith(SCRIPT_SUFFIXES):
        found = _script_links(source, path, files)
    else:
        found = _java_links(source, path, files)
    return tuple(sorted(set(found)))


def links(root: str, path: str) -> dict[str, Any]:
    """What this module imports, line by line, and which modules import it."""
    names = [name for name in list_files(root) if name.endswith((".py", ".java", *SCRIPT_SUFFIXES))]
    files = frozenset(names)

    def of(name: str) -> tuple[tuple[int, str], ...]:
        try:
            found = (Path(root) / name).stat()
            return _links(root, name, found.st_mtime_ns, files) if found.st_size < 500_000 else ()
        # Deleted since the list was made, by the agent or by the user, or not theirs to read.
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            return ()

    uses = [{"line": line, "path": target} for line, target in of(path)] if path in files else []
    family = (
        (".py",)
        if path.endswith(".py")
        else (".java",)
        if path.endswith(".java")
        else (SCRIPT_SUFFIXES)
    )
    used_by = [
        name
        for name in names
        if name != path and name.endswith(family) and any(target == path for _, target in of(name))
    ]
    return {"uses": uses, "used_by": used_by if path in files else []}


def definition(root: str, path: str, line: int, column: int) -> dict[str, Any] | None:
    """Where the symbol under the cursor is defined, inside the worktree."""
    base = Path(root).resolve()
    source = read_file(root, path)
    if path.endswith(".py"):
        script = jedi.Script(source, path=base / path, project=jedi.Project(base))
        try:
            names = script.goto(line, column, follow_imports=True, follow_builtin_imports=False)
        except (ValueError, RecursionError):
            return None
        for name in names:
            if name.module_path and Path(name.module_path).is_relative_to(base):
                target = str(Path(name.module_path).relative_to(base))
                return {"path": target, "line": name.line or 1}
        return None
    lines = LINE_END.split(source)
    text = lines[line - 1] if 0 < line <= len(lines) else ""
    word = next((m[0] for m in re.finditer(r"[\w$]+", text) if m.start() <= column <= m.end()), "")
    if not word:
        return None
    linked = [item["path"] for item in links(root, path)["uses"]]
    return _declaration(root, word, dict.fromkeys([path, *linked]))


def _declaration(root: str, word: str, paths: Iterable[str]) -> dict[str, Any] | None:
    keyword = r"\b(?:class|interface|enum|record|type|function\*?|const|let|var)\s+"
    pattern = re.compile(keyword + re.escape(word) + r"(?![\w$])")
    unread = []
    for candidate in paths:
        try:
            lines = LINE_END.split(read_file(root, candidate))
        except WorkbenchError as error:  # it is gone or is not text: look in the next one
            unread.append(f"{candidate}: {error}")
            continue
        for number, content in enumerate(lines, 1):
            if pattern.search(content):
                return {"path": candidate, "line": number}
    if unread:
        text = _("Definition not found, but some files could not be read. {files}")
        raise WorkbenchError(text.format(files=" ".join(unread)))
    return None
