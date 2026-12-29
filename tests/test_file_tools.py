"""The tools that read and write files, for the models that are not Claude."""

from collections.abc import Callable
from pathlib import Path

import pytest

from workbench.models import Task
from workbench.services.engines.base import Decision
from workbench.services.engines.openai import Toolbox, ToolError
from workbench.services.runtime import runtime
from workbench.services.sessions import manager

pytestmark = pytest.mark.django_db(transaction=True)
BEFORE = "one\ntwo\nthree\n"


class Person:
    """Says yes, after doing something else."""

    def __init__(self, meanwhile: Callable[[], object] = lambda: None) -> None:
        self.meanwhile = meanwhile
        self.asked: list[dict] = []

    async def ask(self, tool: str, payload: dict) -> Decision:
        self.asked.append(payload)
        self.meanwhile()
        return Decision(True)


def use(task: Task, person: Person, name: str, **arguments: object) -> str:
    Task.objects.filter(pk=task.pk).update(queue=["x"], permission_mode="default")
    return runtime.run(Toolbox(manager._next_job(task.pk), person).execute(name, arguments))


@pytest.fixture
def file(task) -> Path:
    path = Path(task.worktree, "notes.txt")
    path.write_text(BEFORE)
    return path


# --- somebody writes in the file while the user decides ------------------------------------------
def test_an_edit_keeps_what_others_wrote_meanwhile(task, file) -> None:
    person = Person(lambda: file.write_text("zero\n" + BEFORE))
    use(task, person, "edit_file", path="notes.txt", old_text="two", new_text="2")
    assert file.read_text() == "zero\none\n2\nthree\n"


@pytest.mark.parametrize("now", ["one\nthree\n", "two\n" + BEFORE])
def test_an_edit_that_no_longer_has_one_place_is_refused(task, file, now) -> None:
    person = Person(lambda: file.write_text(now))
    with pytest.raises(ToolError, match="old_text"):
        use(task, person, "edit_file", path="notes.txt", old_text="two", new_text="2")
    assert file.read_text() == now


def test_a_file_that_changed_meanwhile_is_not_replaced(task, file) -> None:
    person = Person(lambda: file.write_text("mine\n"))
    with pytest.raises(ToolError, match="changed"):
        use(task, person, "write_file", path="notes.txt", content="all new\n")
    assert file.read_text() == "mine\n"


def test_a_file_born_meanwhile_is_not_replaced(task) -> None:
    path = Path(task.worktree, "new.txt")
    with pytest.raises(ToolError, match="changed"):
        use(task, Person(lambda: path.touch()), "write_file", path="new.txt", content="x")
    assert path.read_text() == ""


def test_a_file_gone_meanwhile_is_not_written_again(task, file) -> None:
    with pytest.raises(ToolError, match="changed"):
        use(task, Person(file.unlink), "write_file", path="notes.txt", content="x")
    assert not file.exists()


def test_a_file_is_written_and_replaced(task, file) -> None:
    use(task, Person(), "write_file", path="notes.txt", content="all new\n")
    use(task, Person(), "write_file", path="folder/new.txt", content="first\n")
    assert file.read_text() == "all new\n"
    assert Path(task.worktree, "folder/new.txt").read_text() == "first\n"
