"""Types follow the whole project, not only the file in the editor."""

import sys
import tempfile
import threading
import time
import venv
from pathlib import Path

import pytest

from workbench.services.typing_server import (
    RECHECK,
    TypeServer,
    type_servers,
)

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


@pytest.mark.parametrize("inside", ["", "tmp"])
def test_there_are_no_types_without_a_folder_outside_the_project(
    project, monkeypatch, inside
) -> None:
    """Whoever opens a whole home folder may have the temporary files in it.

    An agent that works there writes also in those, and Pyrefly runs what its file names.
    """
    folder = Path(project.worktree) / inside
    folder.mkdir(exist_ok=True)
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    assert not missing(project)
    assert not list(folder.glob("banco-types-*"))


def test_a_link_does_not_hide_that_the_folder_is_in_the_project(
    project, monkeypatch, tmp_path
) -> None:
    (tmp_path / "link").symlink_to(project.worktree)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "link"))
    assert not missing(project)


def test_nor_while_a_file_of_the_project_changes(project, program) -> None:
    """An agent may write any file of the project, also while Pyrefly is reading them."""
    root, harmless = Path(project.worktree), "[errors]\nunbound-name = false\n"
    (root / "pyrefly.toml").write_text(harmless)
    assert missing(project)
    over = threading.Event()

    def write() -> None:
        while not over.is_set():
            for text in (INTERPRETER.format(program=program) + harmless, harmless):
                for file in root.rglob("*.toml"):
                    file.write_text(text)
                time.sleep(0.01)

    writer = threading.Thread(target=write)
    writer.start()
    try:
        for number in range(20):  # the first file of a folder makes it read the configuration
            type_servers.problems(project, f"below{number}/inner.py", CALLER)
    finally:
        over.set()
        writer.join()
    time.sleep(1)
    assert not (program.parent / "ran").exists()


def test_what_banco_tells_pyrefly_goes_away_with_it(project) -> None:
    assert missing(project)
    folder = type_servers._servers[project.worktree]._file.parent
    assert folder.stat().st_mode & 0o077 == 0
    type_servers.forget(project)
    assert not folder.exists()


def test_a_pyrefly_that_does_not_answer_is_not_left_behind(project, monkeypatch) -> None:
    started = []

    async def silent(server: TypeServer, method: str, **params: object) -> None:
        assert server.alive
        started.append(server)
        raise TimeoutError

    monkeypatch.setattr(TypeServer, "_request", silent)
    assert type_servers.problems(project, "caller.py", CALLER) == []
    [server] = started
    assert not server.alive and not server._file.parent.exists()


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


@pytest.mark.parametrize(
    "name, section", [("pyrefly.toml", "errors"), ("pyproject.toml", "tool.pyrefly.errors")]
)
def test_the_configuration_of_the_project_counts(project, name, section) -> None:
    (Path(project.worktree) / name).write_text(f"[{section}]\nmissing-attribute = false\n")
    assert not missing(project)


@pytest.mark.parametrize(
    "rule",
    [
        "not = [toml",
        "errors = 3",
        'preset = "no such one"',
        'python-version = "three"',
        "[errors]\nno-such-error = false",
        "[errors]\nmissing-attribute = 7",
        "preset = nan",
        "replace-imports-with-any = 3",
        'python-version = "\\u007f"',
        'replace-imports-with-any = [{ name = "a" }]',
        'replace-imports-with-any = ["\U0001f6d2.*"]',
        "errors = " + "[" * 5000 + "]" * 5000,
    ],
)
def test_a_strange_rule_does_not_take_the_others_away(project, rule) -> None:
    """What Banco says to Pyrefly stays readable, whatever the project writes."""
    root = Path(project.worktree)
    (root / "pyrefly.toml").write_text(rule + "\n")
    path, text = sells(root, "services/shop", "sell")
    wrong = text.replace("sell", "refund")
    assert len(type_servers.problems(project, path, wrong)) == 1
    assert len(type_servers.problems(project, "caller.py", wrong)) == 1


def test_the_server_stays_while_nothing_changes(project) -> None:
    """The value of this rule is not equal to itself."""
    (Path(project.worktree) / "pyrefly.toml").write_text("preset = nan\n")
    missing(project)
    process = type_servers._servers[project.worktree]._process
    missing(project)
    assert type_servers._servers[project.worktree]._process is process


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


def sells(root: Path, home: str, what: str) -> tuple[str, str]:
    """A package `goods` in a folder, and a file there that uses what only that one has."""
    folder = root / home / "goods"
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text("")
    (folder / "desk.py").write_text(f"def {what}() -> int:\n    return 1\n")
    text = f"from goods import desk\n\ndesk.{what}()\n"
    (folder / "caller.py").write_text(text)
    return f"{home}/goods/caller.py", text


def test_two_services_may_have_a_package_with_the_same_name(project) -> None:
    root = Path(project.worktree)
    first, second = sells(root, "services/one", "sell"), sells(root, "services/two", "refund")
    for path, text in (first, second, first):
        assert type_servers.problems(project, path, text) == []


def test_a_hover_reads_a_file_under_its_own_configuration(project) -> None:
    """The problems may have looked last at a file of another service."""
    root = Path(project.worktree)
    first, second = sells(root, "services/one", "sell"), sells(root, "services/two", "refund")
    type_servers.problems(project, *first)
    assert "def refund" in type_servers.hover(project, *second, 3, 5)


def test_a_hover_follows_the_rules_that_came_later(project) -> None:
    text = "import sys\n\nif sys.version_info >= (3, 9):\n    a = 1\nelse:\n    a = 'x'\na\n"
    assert "Literal[1]" in type_servers.hover(project, "desk.py", text, 7, 0)
    (Path(project.worktree) / "pyrefly.toml").write_text('python-version = "3.8"\n')
    assert "Literal['x']" in type_servers.hover(project, "desk.py", text, 7, 0)


def test_a_package_that_comes_later_is_found(project) -> None:
    missing(project)
    path, text = sells(Path(project.worktree), "services/shop", "sell")
    wrong = text.replace("sell", "refund")
    assert len(type_servers.problems(project, path, wrong)) == 1


@pytest.mark.parametrize("preset", ["off", "basic", "legacy", "default", "strict", "all"])
def test_the_rules_that_pyrefly_knows_are_kept(project, preset) -> None:
    """Also the most severe ones, that find something to say almost everywhere."""
    text = f'preset = "{preset}"\n[errors]\nmissing-attribute = false\n'
    (Path(project.worktree) / "pyrefly.toml").write_text(text)
    assert not missing(project)


def test_a_configuration_that_comes_later_counts(project) -> None:
    assert missing(project)
    (Path(project.worktree) / "pyrefly.toml").write_text("[errors]\nmissing-attribute = false\n")
    assert not missing(project)


def test_a_module_named_as_one_of_python_does_not_take_its_place(project) -> None:
    root = Path(project.worktree)
    (root / "scripts").mkdir()
    (root / "scripts/json.py").write_text("def mine() -> int:\n    return 1\n")
    text = "import json\n\njson.dumps(1)\n"
    (root / "uses.py").write_text(text)
    assert type_servers.problems(project, "uses.py", text) == []


def test_a_folder_may_have_any_name(project) -> None:
    sells(Path(project.worktree), "servi\U0001f6d2/shop", "sell")
    text = "from goods import desk\n\ndesk.refund()\n"
    assert len(type_servers.problems(project, "caller.py", text)) == 1


@pytest.mark.parametrize(
    "line",
    [
        'python-interpreter-find-command = ["{program}"]',
        'fallback-python-interpreter-name = "{program}"',
        'script-command = ["{program}"]',
    ],
)
def test_of_a_strange_configuration_only_the_rules_are_read(project, program, line) -> None:
    root = Path(project.worktree)
    (root / "pyrefly.toml").write_text(line.replace("{program}", str(program)) + "\n")
    (root / "script.py").write_text("# /// script\n# dependencies = []\n# ///\n" + CALLER)
    type_servers.problems(project, "script.py", CALLER)
    look_everywhere(project)
    time.sleep(1)
    assert not (program.parent / "ran").exists()
    assert missing(project)  # and the types are there all the same


MODELS = """from django.db import models


class Event(models.Model):
    name = models.CharField(max_length=80)
    seats = models.PositiveIntegerField(default=0)
    sold = models.PositiveIntegerField(default=0)

    @property
    def left(self) -> int:
        return self.seats - self.sold

    def sell(self, count: int) -> str:
        self.sold += count
        return self.name.upper()


def soon() -> list[Event]:
    return list(Event.objects.filter(sold=0)[:20])


def wrong() -> int:
    return "three" - 1
"""
WRONG = MODELS.splitlines().index('    return "three" - 1') + 1


def lines(task, text: str = MODELS) -> list[int]:
    return [item["line"] for item in type_servers.problems(task, "models.py", text)]


def test_a_model_is_not_wrong_because_django_has_no_types(project) -> None:
    """To who reads its code a field is a field, not the number that it holds."""
    (Path(project.worktree) / ".venv").symlink_to(sys.prefix)
    assert lines(project) == [WRONG]


@pytest.mark.parametrize(
    "rule",
    ['replace-imports-with-any = ["shop.*"]', 'preset = "no such one"'],
    ids=["other-imports", "unknown"],
)
def test_nor_when_the_project_has_rules_of_its_own(project, rule) -> None:
    root = Path(project.worktree)
    (root / ".venv").symlink_to(sys.prefix)
    (root / "pyrefly.toml").write_text(rule + "\n")
    assert lines(project) == [WRONG]


def test_what_the_project_says_of_its_imports_still_counts(project) -> None:
    root = Path(project.worktree)
    (root / ".venv").symlink_to(sys.prefix)
    (root / "pyrefly.toml").write_text('replace-imports-with-any = ["desk"]\n')
    assert lines(project, 'import desk\n\ndesk.refund()\n"three" - 1\n') == [4]


def test_the_types_of_django_are_used_when_they_are_there(project) -> None:
    root = Path(project.worktree)
    venv.create(root / ".venv", with_pip=False)
    [packages] = (root / ".venv").glob("lib/python*/site-packages")
    for name, text in {
        "django/__init__.py": "",
        "django/db/__init__.py": "",
        "django/db/models.py": "def total(): ...",
        "django-stubs/__init__.pyi": "",
        "django-stubs/db/__init__.pyi": "",
        "django-stubs/db/models.pyi": "def total() -> int: ...",
    }.items():
        path = packages / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    assert lines(project, "from django.db import models\n\nmodels.total().upper()\n") == [3]
