"""Types follow the whole project, not only the file in the editor."""

import time
from pathlib import Path

import pytest

from workbench.services.typing_server import RECHECK, TypeServer, type_servers

CALLER = "import desk\n\ndesk.refund()\n"
INTERPRETER = 'python-interpreter-path = "{program}"\n'
BUILDER = '[build-system]\ntype = "custom"\ncommand = ["{program}"]\n'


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


@pytest.fixture
def program(project, tmp_path) -> Path:
    """A program of the project, that leaves a trace when somebody runs it."""
    path = tmp_path / "program"
    path.write_text(f"#!/bin/sh\ntouch {tmp_path}/ran\n")
    path.chmod(0o755)
    return path


def look_everywhere(task) -> None:
    """The file in the folder below comes first: it is its configuration that counts then."""
    for name in ("below/inner.py", "caller.py"):
        type_servers.problems(task, name, CALLER)


@pytest.mark.parametrize("late", [False, True])
@pytest.mark.parametrize(
    "name, text",
    [
        ("pyrefly.toml", INTERPRETER),
        ("pyrefly.toml", BUILDER),
        ("below/pyrefly.toml", INTERPRETER),
        ("pyproject.toml", "[tool.pyrefly]\n" + INTERPRETER),
    ],
)
def test_the_project_does_not_choose_what_banco_runs(project, program, name, text, late) -> None:
    """Whoever writes a file, an agent or a stranger, must not get a program started by it."""
    root = Path(project.worktree)
    (root / "below").mkdir()
    (root / "below/inner.py").write_text(CALLER)
    if late:
        missing(project)
    (root / name).write_text(text.format(program=program))
    look_everywhere(project)
    time.sleep(1)  # the program would start aside
    assert not (program.parent / "ran").exists()
    assert missing(project)  # and the types are there all the same


def test_a_harmless_configuration_does_not_become_a_program_later(project, program) -> None:
    file = Path(project.worktree) / "pyrefly.toml"
    file.write_text("[errors]\nunbound-name = false\n")
    assert missing(project)
    file.write_text(INTERPRETER.format(program=program))
    (file.parent / "below").mkdir()
    (file.parent / "below/inner.py").write_text(CALLER)
    look_everywhere(project)
    time.sleep(1)
    assert not (program.parent / "ran").exists()


def test_the_configuration_of_the_project_counts(project) -> None:
    (Path(project.worktree) / "pyrefly.toml").write_text("[errors]\nmissing-attribute = false\n")
    assert not missing(project)


@pytest.mark.parametrize("home", ["", "src", "services/shop"])
def test_what_is_imported_is_found_from_the_folder_it_starts_in(project, home) -> None:
    root = Path(project.worktree) / home / "goods"
    root.mkdir(parents=True)
    (root / "__init__.py").write_text("")
    (root / "desk.py").write_text("def sell() -> int:\n    return 1\n")
    text = "from goods import desk\n\ndesk.refund()\n"
    (root / "caller.py").write_text(text)
    path = str((root / "caller.py").relative_to(project.worktree))
    found = type_servers.problems(project, path, text)
    assert ["refund" in item["message"] for item in found] == [True]
