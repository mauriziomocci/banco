"""The list of work. What Spec Kit wrote stays in its tasks.md: here it is read, never copied."""

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from workbench.models import Project, Task
from workbench.services.git import git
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


@dataclass
class Item:
    """A line with a box. `raw` is the whole line, to know later whether it is still the same."""

    line: int
    raw: str
    id: str
    text: str
    done: bool
    story: str
    waits: list[str] = field(default_factory=list)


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
    for number, line in enumerate(text.split("\n"), 1):
        if found := HEADING.match(line):
            groups.append(Group(number, found[1]))
        elif found := ITEM.match(line):
            groups[-1].items.append(_item(number, line, found))
    groups = [group for group in groups if group.items]
    for group in groups:
        _name_story(group)
    _find_waits([item for group in groups for item in group.items])
    return groups


def _item(number: int, line: str, found: re.Match[str]) -> Item:
    box, key, rest = found.groups()
    labels = LABELS.match(rest)
    story = STORY.search(labels[0]) if labels else None
    return Item(
        line=number,
        raw=line,
        id=key or "",
        text=rest[labels.end() :] if labels else rest,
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
    """
    root = Path(project.path)
    own = project.tasks.filter(in_place=True).select_related("lead").first()
    here = _texts(root)
    copies = list(project.tasks.filter(in_place=False, archived=False).select_related("lead"))
    with ThreadPoolExecutor(WORKERS) as pool:
        ahead = list(pool.map(lambda task: _ahead(Path(task.worktree), root, here), copies))
    covered = {name for changed, both in ahead for name in changed - both}
    found = [Epic(f"specs/{name}", root, own) for name in here if name not in covered]
    for task, (changed, _both) in zip(copies, ahead, strict=True):
        found += [Epic(f"specs/{name}", Path(task.worktree), task) for name in changed]
    # The folder comes before the copies, and the older copy before the newer.
    return sorted(found, key=lambda it: (it.path, it.root != root, it.task and it.task.pk))


def _texts(root: Path) -> Texts:
    """What the documents of each epic say. The other files of its folder are not in the list."""
    names = {file.parent.name for name in DOCUMENTS for file in root.glob(f"specs/*/{name}")}
    return {
        name: tuple(
            file.read_bytes() if file.is_file() else b""
            for file in (root / "specs" / name / document for document in DOCUMENTS)
        )
        for name in names
    }


def _ahead(copy: Path, root: Path, here: Texts) -> tuple[set[str], set[str]]:
    """The epics the copy changed since it left the folder, and the ones the folder changed too.

    Git is asked only when the texts differ: most copies never touch the epics.
    """
    there = _texts(copy)
    differ = {name for name, texts in there.items() if texts != here.get(name)}
    changed = differ and _changed(copy, root, differ)
    both = changed & here.keys() and _changed(root, copy, changed & here.keys())
    return changed, both


def _changed(root: Path, other: Path, names: set[str]) -> set[str]:
    """The ones of these epics that changed in a copy since it and another one parted."""
    files = [f":(glob)specs/*/{document}" for document in DOCUMENTS]
    tip = git(other, "rev-parse", "HEAD").strip()
    since = ["git", "diff", "--name-only", "--no-renames", "-z", "--merge-base", tip, "--", *files]
    tracked = capture(since, root)
    if tracked.returncode:
        return names  # No history in common, or more than one: both rows are shown.
    paths = tracked.stdout + git(root, "ls-files", "--others", "-z", "--", *files)
    return names & {Path(path).parent.name for path in paths.split("\0") if path}
