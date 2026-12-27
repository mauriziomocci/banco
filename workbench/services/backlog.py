"""The list of work. What Spec Kit wrote stays in its tasks.md: here it is read, never copied."""

import re
from dataclasses import dataclass, field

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
