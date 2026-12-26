"""Types follow the whole project, not only the file in the editor."""

from pathlib import Path

import pytest

from workbench.services.typing_server import type_servers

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
