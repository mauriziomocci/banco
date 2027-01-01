"""The memory of a Claude conversation is a file of Claude Code, which deletes it after a month.

Banco keeps a copy of it for as long as the task exists, and puts it back when it is missing.
Not part of `Engine`: the copy belongs to the task, and is made and deleted when no engine runs.
"""

import logging
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

from claude_agent_sdk import project_key_for_directory
from django.conf import settings

logger = logging.getLogger(__name__)
# Of Banco, next to the copies: a longer session of before, and a copy that was cut short.
PREVIOUS, PART = ".previous", ".part"


def keep(task_id: int, worktree: str, session_id: str) -> Path | None:
    """Copy what changed since the last time. A link would be emptied together with its file.

    Returns where the longer copy went, when the conversation is now shorter than before.
    """
    longer = None
    place, copies = _original(worktree), _copies(task_id)
    for source in _files(place, session_id):
        target = copies / source.relative_to(place)
        now, before = source.stat(), target.stat() if target.exists() else None
        if not now.st_size or before and _same(now, before):
            continue
        if before and now.st_size < before.st_size:
            aside = _set_aside(target)
            if target.suffix == ".jsonl" and target.parent == copies:
                longer = aside
        _copy(source, target)
    return longer


def put_back(task_id: int, worktree: str, session_id: str) -> None:
    """Before a turn: nothing is missing, and nothing is old enough to be cleaned up."""
    place, copies = _original(worktree), _copies(task_id)
    for copy in _files(copies, session_id):
        original = place / copy.relative_to(copies)
        if not original.exists() or not original.stat().st_size:
            _copy(copy, original)
    for original in _files(place, session_id):
        os.utime(original)
        copy, now = copies / original.relative_to(place), original.stat()
        if copy.exists() and copy.stat().st_size == now.st_size:
            # The date alone: the copy stays readable by its owner only.
            os.utime(copy, ns=(now.st_atime_ns, now.st_mtime_ns))


def forget(task_id: int) -> None:
    try:
        shutil.rmtree(_copies(task_id))
    except FileNotFoundError:
        pass
    except OSError as error:
        logger.warning("Task %s: its copy is still in %s: %s", task_id, _copies(task_id), error)


def claude_folder() -> Path:
    """Where Claude Code keeps what is of the user, who may have moved it."""
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _original(worktree: str) -> Path:
    return claude_folder() / "projects" / project_key_for_directory(worktree)


def _copies(task_id: int) -> Path:
    return settings.BANCO_HOME / "sessions" / str(task_id)


def _files(folder: Path, session_id: str) -> Iterator[Path]:
    """The conversation, then what Claude Code keeps beside it: long results, its agents."""
    if not session_id:
        return
    for path in [folder / f"{session_id}.jsonl", *(folder / session_id).rglob("*")]:
        if path.is_file() and path.suffix not in {PREVIOUS, PART}:
            yield path


def _same(one: os.stat_result, other: os.stat_result) -> bool:
    return (one.st_size, one.st_mtime_ns) == (other.st_size, other.st_mtime_ns)


def _set_aside(copy: Path) -> Path:
    """Of the longer ones of before, the longest stays."""
    previous = copy.with_name(copy.name + PREVIOUS)
    if not previous.exists() or previous.stat().st_size < copy.stat().st_size:
        os.replace(copy, previous)
    return previous


def _copy(source: Path, target: Path) -> None:
    """All of it or nothing, also when the power goes in the middle."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + PART)
    part.touch(mode=0o600)
    shutil.copyfile(source, part)
    with part.open("rb") as written:
        os.fsync(written.fileno())
    before = source.stat()
    os.utime(part, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.replace(part, target)
