"""Types follow the whole project, not only the file in the editor."""

import time
from pathlib import Path

import pytest

from workbench.services.typing_server import RECHECK, TypeServer, type_servers

CALLER = "import desk\n\ndesk.refund()\n"


@pytest.fixture
def project(task):
    root = Path(task.worktree)
    (root / "desk.py").write_text("def sell() -> int:\n    return 1\n")
    (root / "caller.py").write_text(CALLER)
    yield task
    type_servers.forget(task)


def missing(task) -> bool:
    return any(
        "refund" in item["message"] for item in type_servers.problems(task, "caller.py", CALLER)
    )


def test_a_file_changed_on_disk_is_seen(project) -> None:
    assert missing(project)
    (Path(project.worktree) / "desk.py").write_text("def refund() -> int:\n    return 2\n")
    assert not missing(project)


def test_a_file_seen_before_is_not_remembered_as_it_was(project) -> None:
    desk = Path(project.worktree) / "desk.py"
    type_servers.problems(project, "desk.py", desk.read_text())
    assert missing(project)
    desk.write_text("def refund() -> int:\n    return 2\n")
    assert not missing(project)


def test_a_new_file_is_seen(project) -> None:
    desk = Path(project.worktree) / "desk.py"
    desk.unlink()
    type_servers.problems(project, "caller.py", CALLER)
    desk.write_text("def sell() -> int:\n    return 1\n")
    assert missing(project)


def test_the_answer_comes_as_soon_as_the_server_has_looked_again(project) -> None:
    assert missing(project)
    (Path(project.worktree) / "desk.py").write_text("def refund() -> int:\n    return 2\n")
    started = time.monotonic()
    assert not missing(project)
    # Also when nothing changes for the file in use.
    (Path(project.worktree) / "other.py").write_text("x = 1\n")
    assert not missing(project)
    assert time.monotonic() - started < RECHECK


def test_only_the_problems_look_at_the_disk(project, monkeypatch) -> None:
    """The mouse moves all the time, and the problems have just looked."""
    looked = []
    stamps = TypeServer._stamps
    monkeypatch.setattr(TypeServer, "_stamps", lambda self: looked.append(1) or stamps(self))
    missing(project)
    before = len(looked)
    assert "def sell" in type_servers.hover(project, "desk.py", "def sell() -> int: ...\n", 1, 5)
    assert len(looked) == before
    missing(project)
    assert len(looked) == before + 1
