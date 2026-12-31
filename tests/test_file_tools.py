"""The tools that read and write files, for the models that are not Claude."""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.agent_tools import ToolError
from workbench.services.engines.base import Decision
from workbench.services.engines.openai import TOOLS, Toolbox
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
    box = Toolbox(manager._next_job(task.pk), person, {name})
    return runtime.run(box.execute(name, arguments))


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
    with pytest.raises(ToolError, match="Read it again"):
        use(task, person, "write_file", path="notes.txt", content="all new\n")
    assert file.read_text() == "mine\n"


def test_a_file_born_meanwhile_is_not_replaced(task) -> None:
    path = Path(task.worktree, "new.txt")
    with pytest.raises(ToolError, match="Read it again"):
        use(task, Person(lambda: path.touch()), "write_file", path="new.txt", content="x")
    assert path.read_text() == ""


def test_a_file_gone_meanwhile_is_not_written_again(task, file) -> None:
    with pytest.raises(ToolError, match="Read it again"):
        use(task, Person(file.unlink), "write_file", path="notes.txt", content="x")
    assert not file.exists()


def test_a_refused_file_leaves_no_folder(task) -> None:
    folder = Path(task.worktree, "folder")
    folder.mkdir()
    (folder / "notes.txt").write_text(BEFORE)
    with pytest.raises(ToolError, match="Read it again"):
        gone = Person(lambda: shutil.rmtree(folder))
        use(task, gone, "write_file", path="folder/notes.txt", content="x")
    assert not folder.exists()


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
    with pytest.raises(WorkbenchError, match="replace_all"):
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
        (b"one\ntwo\n", "one\r\ntwo", "1\r\n2", b"1\n2\n"),
        (b"one\ntwo\n", "two", "2\r\n2", b"one\n2\n2\n"),
        (b"one\rtwo\rthree\r", "one\ntwo", "1\n2", b"1\r2\rthree\r"),
        (b"one\r\ntwo\nthree\n", "two\r\nthree", "2\r\n3", b"one\r\n2\n3\n"),
        (b"one\r\ntwo\rthree\n", "two", "2\n2", b"one\r\n2\n2\rthree\n"),
        (b"one\r\ntwo\rthree\n", "two", "2\r\n2", b"one\r\n2\r\n2\rthree\n"),
        # What a file converted twice looks like: the lone \r is not a second kind of line end.
        (b"a\r\r\ntwo\r\nc\r\n", "two", "2\n2", b"a\r\r\n2\r\n2\r\nc\r\n"),
        (b"one\rtwo\r\n", "one\ntwo", "1\n2", b"1\r2\r\n"),
        (b"10%\r20%\rdone\nnext\n", "next", "a\rb", b"10%\r20%\rdone\na\rb\n"),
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
        (b"one\rtwo\r", b"all\rnew\r"),
        (b"a\r\r\ntwo\r\nc\r\n", b"all\r\nnew\r\n"),
        (b"one", b"all\nnew\n"),
    ],
)
def test_a_replaced_file_keeps_its_line_ends(task, file, before, after) -> None:
    file.write_bytes(before)
    use(task, Person(), "write_file", path="notes.txt", content="all\nnew\n")
    assert file.read_bytes() == after


@pytest.mark.parametrize(
    ("before", "content"),
    [
        (b"10%\r20%\rdone\nnext\n", "10%\r20%\r30%\rdone\nnext\n"),
        (b"a\r\r\ntwo\r\n", "a\r\r\n2\r\n"),
        (b"one\ntwo\n", "a\r\r\nb\n"),
        (b"one\ntwo\n", "one\rtwo"),
    ],
)
def test_a_lone_return_of_the_new_text_stays(task, file, before, content) -> None:
    """The card showed it: it is a character of the text, not one of its line ends."""
    file.write_bytes(before)
    use(task, Person(), "write_file", path="notes.txt", content=content)
    assert file.read_bytes() == content.encode()


def test_a_replaced_file_does_not_take_the_ends_of_windows(task, file) -> None:
    use(task, Person(), "write_file", path="notes.txt", content="all\r\nnew\r\n")
    assert file.read_bytes() == b"all\nnew\n"


def test_one_line_end_of_windows_is_not_two(task, file) -> None:
    file.write_bytes(b"one\r\ntwo\r\n")
    with pytest.raises(ToolError, match="not found"):
        use(task, Person(), "edit_file", path="notes.txt", old_text="one\n\ntwo", new_text="x")


@pytest.mark.parametrize("text", ["a\x0cb", "a\u2028b", "a\x85b"])
def test_what_is_read_as_a_line_can_be_edited(task, file, text) -> None:
    """Python ends a line in more places than an editor does."""
    file.write_text(f"{text}\nc\n")
    shown = use(task, Person(), "read_file", path="notes.txt")
    assert shown == f"1\t{text}\n2\tc\n(2 lines in total)"
    use(task, Person(), "edit_file", path="notes.txt", old_text=f"{text}\nc", new_text="d")
    assert file.read_text() == "d\n"


def test_an_empty_file_has_no_lines(task, file) -> None:
    file.write_text("")
    assert use(task, Person(), "read_file", path="notes.txt") == "\n(0 lines in total)"


def test_a_file_that_is_not_text_is_not_edited(task, file) -> None:
    file.write_bytes(b"two \xff")
    with pytest.raises(ToolError, match="not UTF-8"):
        use(task, Person(), "edit_file", path="notes.txt", old_text="two", new_text="2")
    assert file.read_bytes() == b"two \xff"


# --- arguments that make no sense ----------------------------------------------------------------
RIGHT = {"string": "x", "integer": 1, "number": 1, "array": [], "object": {}}
FUNCTIONS = [item["function"] for item in TOOLS]
ALL = [pytest.param(item, id=item["name"]) for item in FUNCTIONS]
WRONG = [
    pytest.param(item, key, id=f"{item['name']}-{key}")
    for item in FUNCTIONS
    for key in item["parameters"]["properties"]
]
TEXTS = [
    case
    for case in WRONG
    if case.values[0]["parameters"]["properties"][case.values[1]]["type"] == "string"
]


def right(item: dict) -> dict:
    """What a tool needs, and nothing else."""
    kinds = item["parameters"]["properties"]
    needed = item["parameters"].get("required", [])
    return {key: kinds[key].get("enum", [RIGHT[kinds[key]["type"]]])[0] for key in needed}


def refusal(task: Task, name: str, arguments: dict) -> str:
    """What the model is told, before the user is asked."""
    person = Person()
    with pytest.raises(WorkbenchError, match="Wrong arguments: ") as error:
        use(task, person, name, **arguments)
    assert not person.asked
    return str(error.value)


@pytest.mark.parametrize(("item", "key"), WRONG)
def test_a_wrong_kind_of_argument_is_told_to_the_model(task, item, key) -> None:
    kind = item["parameters"]["properties"][key]["type"]
    wrong = right(item) | {key: 5 if kind == "string" else "abc"}
    assert f"$.{key}: expected " in refusal(task, item["name"], wrong)


@pytest.mark.parametrize("item", ALL)
def test_an_argument_that_does_not_exist_is_refused_before_the_card(task, item) -> None:
    assert "'colour'" in refusal(task, item["name"], right(item) | {"colour": "x"})


@pytest.mark.parametrize(("item", "key"), TEXTS)
def test_a_text_that_no_tool_can_use_is_refused_before_the_card(task, item, key) -> None:
    """A null cuts a command after the part that runs. Half a character cannot be saved."""
    for text in ("a\0b", "\ud800"):
        assert f"'{key}'" in refusal(task, item["name"], right(item) | {key: text})


@pytest.mark.parametrize("headers", [{"A": "b\0"}, {"\ud800": "b"}, {"\ud800": 5}])
def test_such_a_text_is_found_inside_an_argument_too(task, headers) -> None:
    said = refusal(task, "http_request", {"url": "http://localhost", "headers": headers})
    assert "'headers'" in said and said.isprintable()


def test_such_a_text_is_found_in_a_list_too(task) -> None:
    assert "'options'" in refusal(task, "ask_user", {"question": "x", "options": ["a", "b\0"]})


def test_an_impossible_name_does_not_come_back_as_it_is(task) -> None:
    """The answer goes in the conversation, that is saved."""
    assert refusal(task, "read_file", {"path": "x", "\ud800": "x"}).isprintable()


def test_a_missing_argument_is_named(task) -> None:
    said = refusal(task, "read_file", {})
    assert said == "Wrong arguments: $: 'path' is a required property"


def test_a_null_stands_for_an_argument_that_is_not_there(task, file) -> None:
    """Many models send it for every argument that they may leave out."""
    text = use(task, Person(), "read_file", path="notes.txt", start=None, limit=None)
    assert text.startswith("1\tone")
    assert "'path'" in refusal(task, "read_file", {"path": None})


def test_a_number_written_as_a_text_is_refused(task, file) -> None:
    said = refusal(task, "read_file", {"path": "notes.txt", "start": "10"})
    assert said == "Wrong arguments: $.start: expected type: integer"


def test_a_refused_value_does_not_come_back(task) -> None:
    content = {"key": "x" * 20_000}
    said = refusal(task, "write_file", {"path": "a.json", "content": content})
    assert said == "Wrong arguments: $.content: expected type: string"


def test_a_defect_of_banco_is_not_told_as_a_mistake_of_the_model(task, monkeypatch) -> None:
    async def broken(self, pattern: str) -> str:
        raise ValueError("ours")

    monkeypatch.setattr(Toolbox, "search", broken)
    with pytest.raises(ValueError, match="ours"):
        use(task, Person(), "search", pattern="x")
