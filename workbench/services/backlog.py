"""The list of work. What Spec Kit wrote stays in its tasks.md: here it is read, never copied."""

import re
import textwrap
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop as noop

from workbench.errors import WorkbenchError
from workbench.models import Project, Task, WorkItem
from workbench.services import history, repository
from workbench.services.git import git
from workbench.services.modules import read_file, write_file
from workbench.services.shell import capture

Texts = dict[str, tuple[bytes, ...]]
DOCUMENTS = ("spec.md", "tasks.md")
WORKERS = 8

HEADING = re.compile(r"^## +(.+?)\s*$")
ITEM = re.compile(r"^\s*[-*] \[([ xX])\]\s*(?:(T\d+\w*)\b)?\s*(.*?)\s*$")
LABELS = re.compile(r"^(?:\[(?:P|US\d+)\]\s*)+")
STORY = re.compile(r"\[(US\d+)\]")
PRIORITY = re.compile(r"\s*\([^()]*\b(P\d)\).*$")
NUMBER = re.compile(r"\bT\d+\w*")
DIGITS = re.compile(r"T(\d+)")
NAME = re.compile(r"^# +(.+?)\s*$", re.MULTILINE)
BOX = re.compile(r"\[[ xX]\]")


@dataclass
class Item:
    """A line with a box. `raw` is the whole line, to know later whether it is still the same."""

    line: int
    raw: str
    id: str
    text: str
    # Where the text starts in the line, after the box, the number and the labels.
    at: int
    done: bool
    story: str
    waits: list[str] = field(default_factory=list)
    # The lines below it that are further to the right.
    details: str = ""


@dataclass
class Group:
    """A section with its items: a story when they say so, or a phase of the work."""

    line: int
    title: str
    items: list[Item] = field(default_factory=list)
    story: str = ""
    priority: str = ""


def read(text: str) -> list[Group]:
    """The sections that have items, in the order of the file. Any other line is left alone."""
    groups = [Group(0, "")]
    lines = text.split("\n")
    for number, line in enumerate(lines, 1):
        if found := HEADING.match(line):
            groups.append(Group(number, found[1]))
        elif found := ITEM.match(line):
            groups[-1].items.append(_item(number, line, found))
    groups = [group for group in groups if group.items]
    for group in groups:
        _name_story(group)
    items = [item for group in groups for item in group.items]
    for item in items:
        below = "\n".join(line.rstrip() for line in lines[_block(lines, item)][1:])
        item.details = textwrap.dedent(below)
    _find_waits(items)
    return groups


def flat(groups: list[Group]) -> list[Item]:
    return [item for group in groups for item in group.items]


def _item(number: int, line: str, found: re.Match[str]) -> Item:
    box, key, rest = found.groups()
    labels = LABELS.match(rest)
    skip = labels.end() if labels else 0
    story = STORY.search(labels[0]) if labels else None
    return Item(
        line=number,
        raw=line,
        id=key or "",
        text=rest[skip:],
        at=found.start(3) + skip,
        done=box != " ",
        story=story[1] if story else "",
    )


def _name_story(group: Group) -> None:
    """The items name the story in every language, the title only in the one of the document."""
    group.story = next((item.story for item in group.items if item.story), "")
    if not group.story:
        return
    if found := PRIORITY.search(group.title):
        group.priority = found[1]
        group.title = group.title[: found.start()]
    group.title = re.split(r"\s[-–—]\s", group.title, maxsplit=1)[-1]


def _find_waits(items: list[Item]) -> None:
    """An item waits for the open ones it names, if they come first: the file is in work order."""
    open_before: set[str] = set()
    for item in items:
        if item.done:
            continue
        named = dict.fromkeys(NUMBER.findall(item.text))
        item.waits = [key for key in named if key in open_before]
        open_before.add(item.id)


# --- which copy an epic is read from ---------------------------------------------------------
@dataclass(frozen=True)
class Epic:
    """A folder of Spec Kit, and the copy of the project where it is read and written."""

    path: str
    root: Path
    task: Task | None


def epics(project: Project) -> list[Epic]:
    """Each epic from the copies that changed it, and from the project folder if none has.

    An epic changed in two places has two rows: choosing one would hide the work of the other.
    A copy that has an item in its hands has a row too, even before its agent writes anything.
    """
    root = Path(project.path)
    if not root.is_dir():
        raise WorkbenchError(_("The folder does not exist on the machine where Banco runs."))
    own = project.tasks.filter(in_place=True).select_related("lead").first()
    here = _texts(root)
    copies = project.tasks.filter(in_place=False, archived=False)
    copies = list(copies.select_related("lead", "doing"))
    with ThreadPoolExecutor(WORKERS) as pool:
        ahead = list(pool.map(lambda task: _ahead(task, root, here), copies))
    covered = {name for changed, both in ahead for name in changed - both}
    found = [Epic(f"specs/{name}", root, own) for name in here if name not in covered]
    for task, (changed, _both) in zip(copies, ahead, strict=True):
        found += [Epic(f"specs/{name}", Path(task.worktree), task) for name in changed]
    # The folder comes before the copies, and the older copy before the newer.
    return sorted(found, key=lambda it: (it.path, it.root != root, it.task and it.task.pk))


def content(epic: Epic) -> list[Group]:
    """The items of an epic. None until its tasks.md is written: that is not an error."""
    if not (epic.root / epic.path / "tasks.md").exists():
        return []
    return read(read_file(str(epic.root), f"{epic.path}/tasks.md"))


def title(epic: Epic) -> str:
    """The name in spec.md, after the words of the template: `# Feature Specification: Refunds`."""
    try:
        found = NAME.search(read_file(str(epic.root), f"{epic.path}/spec.md"))
    except WorkbenchError:
        found = None
    if not found:
        return epic.path.removeprefix("specs/")
    return found[1].partition(": ")[2] or found[1]


def in_conflict(epic: Epic) -> bool:
    # The folder has no conversation until the user opens it, and git is asked by folder.
    task = epic.task or Task(worktree=str(epic.root))
    return f"{epic.path}/tasks.md" in repository.conflicts(task)


def _texts(root: Path) -> Texts:
    """What the documents of each epic say. The other files of its folder are not in the list."""
    base = root.resolve()
    files = {
        file.relative_to(root)
        for name in DOCUMENTS
        for file in root.glob(f"specs/*/{name}")
        # A link may lead out of the project: that file is not ours to show.
        if file.is_file() and file.resolve().is_relative_to(base)
    }
    return {
        name: tuple(
            (root / file).read_bytes() if file in files else b""
            for file in (Path("specs", name, document) for document in DOCUMENTS)
        )
        for name in {file.parent.name for file in files}
    }


def _ahead(task: Task, root: Path, here: Texts) -> tuple[set[str], set[str]]:
    """The epics to show from this copy, and the ones to show from the folder as well.

    Git is asked only when the texts differ: most copies never touch the epics.
    """
    copy = Path(task.worktree)
    there = _texts(copy)
    differ = {name for name, texts in there.items() if texts != here.get(name)}
    changed = differ and _changed(copy, root, differ)
    both = changed & here.keys() and _changed(root, copy, changed & here.keys())
    held = {task.doing.epic.removeprefix("specs/")} if task.doing else set()
    held = held & there.keys() - changed
    return changed | held, both | (held & differ)


def _changed(root: Path, other: Path, names: set[str]) -> set[str]:
    """The ones of these epics that changed in a copy since it and another one parted."""
    files = [f":(glob)specs/*/{document}" for document in DOCUMENTS]
    # A branch without commits has no tip: like two copies without a history in common.
    tip = capture(["git", "rev-parse", "--verify", "HEAD"], other).stdout.strip()
    since = ["git", "diff", "--name-only", "--no-renames", "-z", "--merge-base", tip, "--", *files]
    tracked = capture(since, root)
    if tracked.returncode:
        return names  # No history in common, or more than one: both rows are shown.
    paths = tracked.stdout + git(root, "ls-files", "--others", "-z", "--", *files)
    return names & {Path(path).parent.name for path in paths.split("\0") if path}


def tips(project: Project) -> dict[Path, str]:
    """The last commit of the project folder and of every copy, in two questions to git."""
    # Git lists the folder of a submodule, and of any repository kept elsewhere, by another name.
    own = capture(["git", "rev-parse", "--verify", "HEAD"], project.path).stdout.strip()
    found = {Path(project.path).resolve(): own}
    for copy in git(project.path, "worktree", "list", "--porcelain").split("\n\n"):
        said = dict(line.partition(" ")[::2] for line in copy.split("\n"))
        if "HEAD" in said:
            found[Path(said["worktree"]).resolve()] = said["HEAD"]
    return found


# Two commits always parted at the same point, and what it says never changes.
@lru_cache(maxsize=4096)
def done_when_parted(root: str, path: str, tip: str, other: str) -> frozenset[str]:
    """The items of an epic that were already done when two copies parted.

    What is done in one is then in the other too. Git cannot tell it after a squash or a rebase.
    """
    base = capture(["git", "merge-base", tip, other], root)
    if base.returncode:
        return frozenset()
    text = capture(["git", "show", f"{base.stdout.strip()}:{path}/tasks.md"], root).stdout
    return frozenset(item.text for group in read(text) for item in group.items if item.done)


# --- writing one item ------------------------------------------------------------------------
@dataclass(frozen=True)
class Change:
    """What the user does to a line, which must still be the one they read."""

    action: str
    line: int
    expected: str
    text: str = ""
    step: int = 0
    state: str = ""


def changed(task: Task, path: str, change: Change) -> tuple[str, str]:
    """The tasks.md as it is, and as it becomes: only the lines of one item are different."""
    before = as_read(task, path, change)
    return before, _changed_text(before, change)


def as_read(task: Task, path: str, change: Change) -> str:
    """The tasks.md, if this line is still the one the user read and nobody is merging it."""
    if path not in {f"specs/{name}" for name in _texts(Path(task.worktree))}:
        raise WorkbenchError(_("This specification is gone."))
    file = f"{path}/tasks.md"
    if file in repository.conflicts(task):
        raise WorkbenchError(_("There are still conflicts to resolve in: ") + file)
    text = read_file(task.worktree, file)
    if text.split("\n")[change.line - 1 : change.line] != [change.expected]:
        message = _("The file has changed in the meantime: reopen it before saving.")
        raise WorkbenchError(message)
    return text


def save(task: Task, path: str, before: str, after: str) -> None:
    if before == after:
        return
    file = f"{path}/tasks.md"
    history.remember(task, file, noop("edits in the backlog"))
    write_file(task.worktree, file, after, expected=before)


def _changed_text(text: str, change: Change) -> str:
    lines = text.split("\n")
    groups = read(text)
    for group in groups:
        if group.line == change.line and change.action == "add":
            _add(lines, groups, group, change.text)
            return "\n".join(lines)
        for item in group.items:
            if item.line == change.line and change.action in ON_ITEM:
                ON_ITEM[change.action](lines, group, item, change)
                return "\n".join(lines)
    raise WorkbenchError(_("Unknown action."))


def _add(lines: list[str], groups: list[Group], group: Group, text: str) -> None:
    numbers = [
        int(found[1]) for each in groups for item in each.items if (found := DIGITS.match(item.id))
    ]
    label = f"[{group.story}] " if group.story else ""
    end = "\r" if lines[group.line - 1].endswith("\r") else ""
    row = f"- [ ] T{max(numbers, default=0) + 1:03d} {label}{_one_line(text)}{end}"
    lines.insert(_block(lines, group.items[-1]).stop, row)


def _edit(lines: list[str], group: Group, item: Item, change: Change) -> None:
    head, tail = item.raw[: item.at], item.raw[item.at + len(item.text) :]
    lines[item.line - 1] = f"{head}{_one_line(change.text)}{tail}"


def _tick(lines: list[str], group: Group, item: Item, change: Change) -> None:
    done = change.state == WorkItem.State.DONE
    if item.done != done:
        box = "[X]" if done else "[ ]"
        lines[item.line - 1] = BOX.sub(box, item.raw, count=1)


def _remove(lines: list[str], group: Group, item: Item, change: Change) -> None:
    del lines[_block(lines, item)]


def _move(lines: list[str], group: Group, item: Item, change: Change) -> None:
    """Past the item before or after it in the section, over whatever is between the two."""
    place = group.items.index(item) + (1 if change.step > 0 else -1)
    if not 0 <= place < len(group.items):
        return
    own, other = _block(lines, item), _block(lines, group.items[place])
    rows = lines[own]
    del lines[own]
    at = other.stop - len(rows) if change.step > 0 else other.start
    lines[at:at] = rows


ON_ITEM = {"edit": _edit, "tick": _tick, "remove": _remove, "move": _move}


def _block(lines: list[str], item: Item) -> slice:
    """The line of an item and its details: the ones below it that are further to the right."""
    stop = item.line
    while stop < len(lines) and _indent(lines[stop]) > _indent(item.raw):
        if ITEM.match(lines[stop]):
            break
        stop += 1
    return slice(item.line - 1, stop)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip()) if line.strip() else -1


def _one_line(text: str) -> str:
    if not (words := text.split()):
        raise WorkbenchError(_("Write the text of the item."))
    return " ".join(words)
