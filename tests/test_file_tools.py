"""The tools that read and write files, for the models that are not Claude."""

from collections.abc import Callable
from pathlib import Path

import pytest

from workbench.models import Task
from workbench.services.engines.base import Decision
from workbench.services.engines.openai import TOOLS, Toolbox, ToolError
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


# --- what the card shows is what happens ---------------------------------------------------------
def test_no_edit_changes_more_places_than_the_card_shows(task, file) -> None:
    file.write_text("two\ntwo\n")
    person = Person()
    edit = {"path": "notes.txt", "old_text": "two", "new_text": "2"}
    with pytest.raises(ToolError, match="replace_all"):
        use(task, person, "edit_file", **edit, replace_all=True)
    with pytest.raises(ToolError, match="2 times: add context"):
        use(task, person, "edit_file", **edit)
    assert file.read_text() == "two\ntwo\n" and not person.asked


def test_the_models_are_offered_no_edit_of_many_places() -> None:
    assert "replace_all" not in str(TOOLS)


# --- the bytes that nobody asked to change stay --------------------------------------------------
@pytest.mark.parametrize(
    ("before", "old", "new", "after"),
    [
        (b"one\r\ntwo\r\nthree\r\n", "two", "2", b"one\r\n2\r\nthree\r\n"),
        (b"one\r\ntwo\r\nthree\r\n", "one\ntwo\n", "1\n2\n", b"1\r\n2\r\nthree\r\n"),
        (b"one\r\ntwo\r\nthree\r\n", "two", "2\n2", b"one\r\n2\r\n2\r\nthree\r\n"),
        (b"one\r\ntwo\nthree\r\n", "two\nthree", "2\n3", b"one\r\n2\n3\r\n"),
        (b"one\r\ntwo\nthree\r\n", "one\n", "1\n", b"1\r\ntwo\nthree\r\n"),
        (b"\xef\xbb\xbfone\ntwo", "two", "2", b"\xef\xbb\xbfone\n2"),
    ],
)
def test_an_edit_keeps_the_line_ends_of_the_file(task, file, before, old, new, after) -> None:
    """The model never sees them: `read_file` gives it lines."""
    file.write_bytes(before)
    use(task, Person(), "edit_file", path="notes.txt", old_text=old, new_text=new)
    assert file.read_bytes() == after


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (b"one\r\ntwo\r\n", b"all\r\nnew\r\n"),
        (b"one\r\ntwo\n", b"all\nnew\n"),  # mixed: what the model says is as good
        (b"one", b"all\nnew\n"),
    ],
)
def test_a_replaced_file_keeps_its_line_ends(task, file, before, after) -> None:
    file.write_bytes(before)
    use(task, Person(), "write_file", path="notes.txt", content="all\nnew\n")
    assert file.read_bytes() == after


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("write_file", {"content": "all \ud800"}),
        ("edit_file", {"old_text": "two", "new_text": "\ud800"}),
    ],
)
def test_a_text_that_cannot_be_written_leaves_the_file(task, file, name, arguments) -> None:
    person = Person()
    with pytest.raises(ToolError, match="can't encode"):
        use(task, person, name, path="notes.txt", **arguments)
    assert file.read_text() == BEFORE and not person.asked


def test_a_file_that_is_not_text_is_not_edited(task, file) -> None:
    file.write_bytes(b"two \xff")
    with pytest.raises(ToolError, match="not UTF-8"):
        use(task, Person(), "edit_file", path="notes.txt", old_text="two", new_text="2")
    assert file.read_bytes() == b"two \xff"


# --- arguments that make no sense ----------------------------------------------------------------
RIGHT = {"string": "x", "integer": 1, "number": 1, "array": [], "object": {}}
FUNCTIONS = [item["function"] for item in TOOLS]
WRONG = [
    pytest.param(item, key, id=f"{item['name']}-{key}")
    for item in FUNCTIONS
    for key in item["parameters"]["properties"]
]


@pytest.mark.parametrize(("item", "key"), WRONG)
def test_a_wrong_kind_of_argument_is_told_to_the_model(task, item, key) -> None:
    """Every argument of every tool, and before the user is asked."""
    kinds = {name: value["type"] for name, value in item["parameters"]["properties"].items()}
    arguments = {name: RIGHT[kinds[name]] for name in item["parameters"].get("required", [])}
    arguments[key] = 5 if kinds[key] == "string" else "abc"
    person = Person()
    with pytest.raises(ToolError, match="Wrong arguments"):
        use(task, person, item["name"], **arguments)
    assert not person.asked


@pytest.mark.parametrize("arguments", [{}, {"path": "a\0b"}, {"path": "notes.txt", "colour": "x"}])
def test_missing_impossible_and_unknown_arguments_are_told_too(task, file, arguments) -> None:
    with pytest.raises(ToolError, match="Wrong arguments"):
        use(task, Person(), "read_file", **arguments)
