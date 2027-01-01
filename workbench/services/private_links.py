"""The links of a project that would give a model a file from outside of it.

A cloned project may hold a CLAUDE.md that is a link to a private file of whoever opens it. Claude
Code follows it, and those of the skills and of the agents, without a question. It has a way to
leave each of them out, but it wants them by name: here is where the names are found.
"""

import json
import os
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.services import agents, git
from workbench.services.modules import own_file

INSTRUCTIONS = ("CLAUDE.md", "CLAUDE.local.md")
SKILL = "SKILL.md"
# The folders of commands or agents that are looked at: a project has a few of them.
MOST = 1000
# The names that a workflow writes in its head: the first is its own, one more does no harm.
NAMED = re.compile(r"""\bname["']?\s*:\s*["'`]([^"'`]+)["'`]""")


@dataclass
class LeftOut:
    """What Claude Code calls them, and the files as a person knows them."""

    files: set[str] = field(default_factory=set)
    patterns: list[str] = field(default_factory=list)
    skills: set[str] = field(default_factory=set)
    agents: set[str] = field(default_factory=set)
    style: bool = False

    @property
    def settings(self) -> dict[str, Any]:
        """The options of Claude Code, only those that are needed."""
        denied = [f"Agent({name})" for name in sorted(self.agents)]
        options = {
            "claudeMdExcludes": self.patterns,
            "skillOverrides": dict.fromkeys(sorted(self.skills), "off"),
            "permissions": {"deny": denied} if denied else {},
            "outputStyle": "default" if self.style else "",
        }
        return {name: value for name, value in options.items() if value}


def for_claude(
    worktree: str, companions: Iterable[str] = (), settings: Iterable[str] = ()
) -> LeftOut:
    """All that Claude Code would read: also in the other repositories of the job.

    The settings are the texts that it obeys: one of them may choose a style of answer.
    """
    found = LeftOut()
    for folder in (worktree, *companions):
        root = Path(folder).resolve()
        listed = _listed(root)
        texts, folders = _instructions(root, listed)
        found.patterns += [*map(pattern, texts), *(f"{pattern(item)}/**" for item in folders)]
        for path, name in (*_skills(root, listed), *_commands(root)):
            found.skills.add(name)
            texts.append(path)
        for path, name in _agents(root):
            found.agents.add(name)
            texts.append(path)
        mine = folder == worktree
        if mine:  # of the others Claude Code does not read these
            for path, name in _workflows(root):
                found.skills.add(name)
                texts.append(path)
            styles = [path for path, names in _styles(root) if _chosen(names, settings)]
            found.style = bool(styles)
            texts += styles
        found.files |= {str(path.relative_to(root) if mine else path) for path in texts}
    return found


def for_banco(worktree: str) -> set[str]:
    """What the engine of Banco reads by itself: the instructions at the top, and the agents."""
    root = Path(worktree).resolve()
    paths = [path for path, _name in _agents(root)]
    if _leads_out(root, root / INSTRUCTIONS[0]):
        paths.append(root / INSTRUCTIONS[0])
    return {str(path.relative_to(root)) for path in paths}


def note(files: Iterable[str]) -> str:
    """Where a link leads is not said: the notes of a conversation may be told to a model."""
    title = _(
        "I did not give these files to the model, because they are links to files outside "
        "the project:"
    )
    return _note(title, files, _("If the model needs one of them, put a copy in the project."))


def secrets_note(files: Iterable[str]) -> str:
    title = _(
        "I did not give these files to the model, because files with these names may hold "
        "passwords or keys:"
    )
    return _note(title, files, _("If they are not meant for git, add them to `.gitignore`."))


def _note(title: str, files: Iterable[str], advice: str) -> str:
    return "\n\n".join([title, "\n".join(f"- `{name}`" for name in sorted(files)), advice])


def pattern(path: Path) -> str:
    """For a list of patterns: a sign that means something there stands for any letter."""
    return re.sub(r"[][{}()*?!+@\\]", "?", str(path))


def _leads_out(root: Path, path: Path) -> bool:
    return path.is_file() and own_file(root, str(path.relative_to(root))) is None


def _listed(root: Path) -> list[Path]:
    """The files of the project, without entering a link. What git ignores did not come with it."""
    raw = git.ask(root, "ls-files", "-z", "-co", "--exclude-standard").stdout
    return [root / name for name in raw.split("\0") if name]


def _instructions(root: Path, listed: list[Path]) -> tuple[list[Path], list[Path]]:
    """The files, and the folders that lead out: what is deeper in them is read there."""
    links = [path for path in listed if path.is_symlink()]
    away = [link for link in links if not link.resolve().is_relative_to(root)]
    folders = [link for link in away if link.is_dir()]
    places = dict.fromkeys([root, root / ".claude", *(link.parent for link in away), *folders])
    paths = (place / name for place in places for name in INSTRUCTIONS)
    return [path for path in paths if _leads_out(root, path)], folders


def _skills(root: Path, listed: list[Path]) -> Iterator[tuple[Path, str]]:
    """Those of a subfolder too: Claude Code finds them when it works there."""
    inside = (path.relative_to(root).parts for path in listed)
    above = {parts[: parts.index(".claude")] for parts in inside if ".claude" in parts}
    for holder in (root.joinpath(*parts) for parts in sorted(above | {()})):
        for path in sorted((holder / ".claude/skills").glob(f"*/{SKILL}")):
            if _leads_out(root, path):
                yield path, path.parent.name


def _commands(root: Path) -> Iterator[tuple[Path, str]]:
    """The older form of a skill, called by the folders on the way to it."""
    folder = root / ".claude/commands"
    for path in _texts(root, folder):
        named = path.parent if path.name == SKILL else path.with_suffix("")
        yield path, ":".join(named.relative_to(folder).parts)


def _agents(root: Path) -> Iterator[tuple[Path, str]]:
    for path in _texts(root, root / ".claude/agents"):
        if agent := agents.parse_agent(path, "project"):
            yield path, agent.name


def _workflows(root: Path) -> Iterator[tuple[Path, str]]:
    for path in sorted((root / ".claude/workflows").glob("*.js")):
        if _leads_out(root, path):
            yield from ((path, name) for name in NAMED.findall(path.read_text(errors="replace")))


def _styles(root: Path) -> Iterator[tuple[Path, set[str]]]:
    for path in _texts(root, root / ".claude/output-styles"):
        head = agents.parse_agent(path, "project")
        yield path, {path.stem, head.name if head else path.stem}


def _chosen(names: set[str], settings: Iterable[str]) -> bool:
    """Whether one of the settings asks for that style. What cannot be read may ask for any."""
    for text in settings:
        try:
            if json.loads(text).get("outputStyle") in names:
                return True
        except (ValueError, AttributeError, TypeError):
            return True
    return False


def _texts(root: Path, folder: Path) -> Iterator[Path]:
    """Those that lead out, in every folder: a link may be one of the folders on the way."""
    for count, (place, _folders, names) in enumerate(os.walk(folder, followlinks=True)):
        if count == MOST:
            raise WorkbenchError(
                _(
                    "{path} leads to too many folders to look at. Remove the link that is in it, "
                    "then send the message again."
                ).format(path=folder.relative_to(root))
            )
        for name in sorted(names):
            if name.endswith(".md") and _leads_out(root, path := Path(place, name)):
                yield path
