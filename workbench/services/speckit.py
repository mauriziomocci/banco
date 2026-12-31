"""Spec-driven development with GitHub Spec Kit, ready in every project.

Banco carries the kit with itself. A project that already has its own keeps using that one.
"""

import json
import re
import shutil
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.git import exclude_locally
from workbench.services.modules import own_file

KIT = Path(__file__).resolve().parent.parent / "speckit"
CONSTITUTION = ".specify/memory/constitution.md"
# Name, what it needs first, and what the user has to write.
STEPS: dict[str, tuple[str, str]] = {
    "constitution": ("", "optional"),
    "specify": ("", "required"),
    "clarify": ("spec.md", "optional"),
    "plan": ("spec.md", "optional"),
    "checklist": ("spec.md", "optional"),
    "tasks": ("plan.md", "optional"),
    "analyze": ("tasks.md", "optional"),
    "implement": ("tasks.md", "optional"),
    "converge": ("tasks.md", "optional"),
}
FRONT_MATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
DONE = re.compile(r"^\s*[-*] \[[xX]\]", re.MULTILINE)
ITEM = re.compile(r"^\s*[-*] \[[ xX]\]", re.MULTILINE)


def feature_folder(root: Path) -> Path | None:
    """The feature this worktree is on: the one Spec Kit recorded, or the only one there is.

    The record stays out of git: a new copy of the project starts without it.
    """
    found = features(root)
    return _recorded(root) or (_inside(root, found[0]) if len(found) == 1 else None)


def _recorded(root: Path) -> Path | None:
    try:
        name = json.loads((root / ".specify/feature.json").read_text())["feature_directory"]
        return _inside(root, str(name))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _inside(root: Path, name: str) -> Path | None:
    """The folder, unless a link or a name leads out of the project."""
    folder = (root / name).resolve()
    return folder if folder.is_dir() and folder.is_relative_to(root) else None


def view(task: Task) -> dict[str, Any]:
    root = Path(task.worktree).resolve()
    folder = feature_folder(root)
    documents = []
    if folder:
        documents = [
            str(path.relative_to(root))
            for path in sorted(folder.rglob("*"))
            if path.is_file() and path.suffix in {".md", ".yaml", ".yml", ".json"}
        ]
    names = {Path(path).name for path in documents if Path(path).parent == Path(_name(root))}
    tasks = (folder / "tasks.md").read_text(errors="replace") if "tasks.md" in names else ""
    return {
        "own": own(root),
        "feature": _name(root),
        "features": features(root),
        "constitution": CONSTITUTION if _has_constitution(root) else "",
        "documents": documents,
        "done": len(DONE.findall(tasks)),
        "total": len(ITEM.findall(tasks)),
        "steps": [
            {"name": name, "ready": not needs or needs in names, "input": text}
            for name, (needs, text) in STEPS.items()
        ],
    }


def _has_constitution(root: Path) -> bool:
    """The step starts from an empty model: until the agent fills it, there is none."""
    file = root / CONSTITUTION
    return file.is_file() and file.read_bytes() != (KIT / "constitution.md").read_bytes()


def _name(root: Path) -> str:
    folder = feature_folder(root)
    return str(folder.relative_to(root)) if folder else ""


def features(root: Path) -> list[str]:
    names = (str(path.parent.relative_to(root)) for path in root.glob("specs/*/spec.md"))
    return sorted(name for name in names if _inside(root, name))


def choose(task: Task, name: str) -> None:
    """Go back to a feature that already has its specification."""
    root = Path(task.worktree).resolve()
    if name not in features(root):
        raise WorkbenchError(_("This specification is gone."))
    install(root)
    _record(root, name)


def _record(root: Path, name: str) -> None:
    (root / ".specify/feature.json").write_text(json.dumps({"feature_directory": name}))


def own(root: Path) -> bool:
    """Whether the project carries its own Spec Kit instead of the one of Banco."""
    return (root / ".specify").is_dir() and not (root / ".specify/.banco").is_file()


def install(root: Path) -> None:
    """Put scripts and templates where the kit looks for them, out of sight of git.

    Specifications and the constitution are the project's documents: those stay visible.
    """
    if own(root):
        return
    shutil.copytree(KIT / "project", root / ".specify", dirs_exist_ok=True)
    version = (KIT / "VERSION").read_text()
    (root / ".specify/.banco").write_text(version)
    exclude_locally(str(root), "/.specify/*")
    exclude_locally(str(root), "!/.specify/memory/")


def instructions(root: Path, step: str) -> str:
    """The text of a command: the project's version when there is one."""
    places = f".claude/skills/speckit-{step}/SKILL.md", f".claude/commands/speckit.{step}.md"
    mine = (own_file(root, name) for name in places if own(root))
    found = next(filter(None, mine), None)
    return FRONT_MATTER.sub("", (found or KIT / f"skills/{step}.md").read_text())


def prompt(task: Task, step: str, text: str) -> tuple[str, str]:
    """What the agent receives for a step, and the short line that the user sees."""
    if step not in STEPS:
        raise WorkbenchError(_("Unknown step of Spec Kit."))
    needs, kind = STEPS[step]
    text = text.strip()
    if kind == "required" and not text:
        raise WorkbenchError(_("Describe what you want to achieve and why."))
    root = Path(task.worktree).resolve()
    install(root)
    folder = feature_folder(root)
    # The scripts of the kit read it there: noted even when the step turns out to be too early.
    if needs and folder and not _recorded(root):
        _record(root, _name(root))
    if needs and not (folder and (folder / needs).is_file()):
        raise WorkbenchError(_("{file} is needed first: run the previous step.").format(file=needs))
    if step == "constitution" and not (root / CONSTITUTION).is_file():
        (root / CONSTITUTION).parent.mkdir(exist_ok=True)
        shutil.copyfile(KIT / "constitution.md", root / CONSTITUTION)
    body = instructions(root, step).replace("$ARGUMENTS", text or "(nothing)")
    note = (
        f"Run this step of Spec Kit (/speckit-{step}). Do only this step, then stop: the user "
        "reads the documents and starts the next one from Banco. Write the documents in the "
        "language of the user. Do not create or switch branch.\n\n"
    )
    return note + body, f"/speckit-{step} {text}".strip()
