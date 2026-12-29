"""The lines of a `tasks.md` changed from the board, and the cards that follow them."""

from pathlib import Path
from typing import Any

import pytest
from django.db import OperationalError
from django.utils import translation

from tests.test_copies import EPIC, KEY, card, tick
from tests.test_copies import root as root  # the project with an epic
from workbench.errors import WorkbenchError
from workbench.models import Task, WorkItem
from workbench.services import board, repository
from workbench.services.backlog import Change

NEW = "Add the refund model"


def file(task: Task) -> Path:
    return Path(task.worktree, EPIC, "tasks.md")


def write(task: Task, action: str, line: int, **values: object) -> None:
    """Do it as somebody who has just read the file."""
    expected = file(task).read_text().split("\n")[line - 1]
    board.write(task, EPIC, Change(action, line, expected, **values))


def refused(task: Task, action: str, line: int, message: str, **values: object) -> None:
    before = file(task).read_text()
    with pytest.raises(WorkbenchError, match=message):
        write(task, action, line, **values)
    assert file(task).read_text() == before


@pytest.fixture
def a(root, make_task) -> Task:
    """A copy with work of its own: the board reads the epic there."""
    task = make_task(title="A")
    tick(task.worktree, 3)
    return task


@pytest.fixture
def line(a) -> int:
    """Where the first item is."""
    rows = file(a).read_text().split("\n")
    return next(at for at, row in enumerate(rows, 1) if KEY in row)


# --- the text --------------------------------------------------------------------------------
def test_the_card_follows_the_text_with_what_it_has(project, a, line) -> None:
    item = card(project, a)
    item.comments.create(body="a")
    a.evidence.create(kind="command", item=item)
    write(a, "edit", line, text=f"  {NEW} ")
    item.refresh_from_db()
    assert (item.key, item.state, item.comments.count()) == (NEW, "done", 1)
    assert item.evidence.count() == 1


def test_the_card_takes_the_text_as_it_is_read_again(project, a, line) -> None:
    """A mark typed before the text is a mark in the file too."""
    item = card(project, a)
    write(a, "edit", line, text=f"[P] {NEW}")
    item.refresh_from_db()
    assert item.key == NEW


def test_the_text_of_an_item_without_a_card_is_free(project, a, line) -> None:
    write(a, "edit", line, text="x" * 501)
    assert "x" * 501 in file(a).read_text()
    assert not project.work_items.exists()


@pytest.mark.parametrize("action", ["add", "edit"])
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("Try it", "T00[134], T00[34] have the same text"),
        ("Gone", "Another item of the board has this text already."),
    ],
)
def test_a_text_is_of_one_item_only(project, a, line, action, text, message) -> None:
    card(project, a)
    project.work_items.create(epic=EPIC, key="Gone", state="todo")
    file(a).write_text(f"## Work\n{file(a).read_text()}")
    refused(a, action, line + 1 if action == "edit" else 1, message, text=text)


@pytest.mark.parametrize(
    ("text", "message"),
    [("x" * 501, "can have 500 characters at most"), ("[P]", "Write the text of the item.")],
)
def test_a_card_does_not_follow_a_text_it_cannot_have(project, a, line, text, message) -> None:
    card(project, a)
    refused(a, "edit", line, message, text=text)


def test_a_text_that_another_copy_has_too_does_not_change(
    project, root, a, line, make_task
) -> None:
    b = make_task(title="B")
    tick(b.worktree, 2)
    item = card(project, a)
    refused(a, "edit", line, "“B” has this item too", text=NEW)
    with translation.override("fr"):
        refused(a, "edit", line, "^« B » a aussi", text=NEW)
    tick(root, 3)
    b.delete()
    refused(a, "edit", line, "The project folder has this item too", text=NEW)
    item.delete()
    write(a, "edit", line, text=NEW)
    assert NEW in file(a).read_text()


def test_a_copy_without_the_item_does_not_hold_its_text(project, root, a, line) -> None:
    tasks = Path(root, EPIC, "tasks.md")
    tasks.write_text(tasks.read_text().replace(KEY, "Something else"))
    item = card(project, a)
    write(a, "edit", line, text=NEW)
    item.refresh_from_db()
    assert item.key == NEW


def test_the_project_folder_is_called_so_even_with_a_conversation(
    project, root, a, line, subscription
) -> None:
    repository.open_folder(project)
    tick(root, 2)
    card(project, a)
    refused(a, "edit", line, "The project folder has this item too", text=NEW)


def test_the_same_text_in_another_epic_is_another_item(project, root, a, line) -> None:
    other = root / "specs/002-other"
    other.mkdir()
    (other / "tasks.md").write_text(f"- [ ] T001 {KEY}\n")
    item = card(project, a)
    write(a, "edit", line, text=NEW)
    item.refresh_from_db()
    assert item.key == NEW


def test_one_of_two_equal_items_is_corrected_and_the_card_stays_with_the_other(
    project, a, line
) -> None:
    file(a).write_text(file(a).read_text() + f"- [ ] T004 {KEY}\n")
    item = card(project, a)
    write(a, "edit", line, text=NEW)
    item.refresh_from_db()
    assert item.key == KEY


def test_a_removed_line_leaves_its_card(project, a, line) -> None:
    item = card(project, a)
    write(a, "remove", line)
    assert project.work_items.get() == item
    assert KEY not in file(a).read_text()


def test_the_board_is_read_again_after_a_line_changes(a, line, monkeypatch) -> None:
    events: list[dict] = []
    monkeypatch.setattr(board.hub, "publish", events.append)
    write(a, "edit", line, text=KEY)
    assert events == []
    write(a, "edit", line, text=NEW)
    assert events == [{"type": "tasks"}]


# --- the box and the route -------------------------------------------------------------------
@pytest.fixture
def send(api) -> Any:
    def ask(task: Task, action: str, line: int, **values: Any) -> Any:
        expected = file(task).read_text().split("\n")[line - 1]
        body = {"action": action, "path": EPIC, "line": line, "expected": expected} | values
        return api.post(f"/api/tasks/{task.pk}/backlog/", body, format="json")

    return ask


def first(epic: dict[str, Any]) -> dict[str, Any]:
    return epic["groups"][0]["items"][0]


def test_the_box_and_the_column_change_together(project, a, line, send) -> None:
    item = card(project, state="todo")
    Task.objects.filter(pk=a.pk).update(doing=item)
    for state, done in (("done", True), ("todo", False), ("done", True), ("doing", False)):
        answer = send(a, "tick", line, state=state)
        assert answer.status_code == 200
        assert (first(answer.data)["state"], first(answer.data)["done"]) == (state, done)
        item.refresh_from_db()
        assert (item.state, item.task) == (state, a)
        a.refresh_from_db()
        assert a.doing is None


def test_an_item_ticked_by_the_agent_is_closed_without_touching_the_file(
    project, a, line, send
) -> None:
    item = card(project, a, "todo")
    tick(a.worktree, 1)
    before = file(a).read_text()
    assert first(send(a, "tick", line, state="done").data)["state"] == "done"
    item.refresh_from_db()
    assert (item.state, file(a).read_text()) == ("done", before)


def test_an_item_that_waits_can_be_said_done(project, a, send) -> None:
    file(a).write_text(f"- [ ] T001 {KEY}\n- [ ] T002 After T001\n")
    project.work_items.create(epic=EPIC, key="After T001", state="todo")
    [group] = send(a, "tick", 2, state="done").data["groups"]
    assert [item["state"] for item in group["items"]] == ["backlog", "done"]


def test_a_box_without_a_card_is_only_a_box(project, a, line, send) -> None:
    assert first(send(a, "tick", line, state="done").data)["state"] == "done"
    assert not project.work_items.exists()


def test_the_card_of_another_epic_is_left_alone(project, a, line, send) -> None:
    other = project.work_items.create(epic="specs/002-other", key=KEY, state="todo")
    send(a, "tick", line, state="done")
    other.refresh_from_db()
    assert (other.state, other.task) == ("todo", None)


def test_two_equal_items_with_a_card_are_told_apart_first(project, a, line, send) -> None:
    file(a).write_text(file(a).read_text() + f"- [ ] T004 {KEY}\n")
    card(project, a, "todo")
    before = file(a).read_text()
    refused = send(a, "tick", line, state="done")
    assert (refused.status_code, file(a).read_text()) == (409, before)
    assert refused.data["detail"] == "T001, T004 have the same text: change one of them."


def test_when_only_the_file_is_written_the_item_is_to_be_reviewed(
    project, a, line, send, monkeypatch, api
) -> None:
    card(project, a, "todo")

    def broken(*args: Any, **kwargs: Any) -> None:
        raise OperationalError("database is locked")

    with monkeypatch.context() as patch, pytest.raises(OperationalError):
        patch.setattr(WorkItem, "save", broken)
        send(a, "tick", line, state="done")
    [epic] = api.get(f"/api/projects/{project.pk}/backlog/").data["epics"]
    assert (first(epic)["state"], first(epic)["done"]) == ("review", True)


@pytest.mark.parametrize(
    ("action", "values"),
    [
        ("tick", {"state": "done"}),
        ("edit", {"text": NEW}),
        ("move", {"step": 1}),
        ("remove", {}),
    ],
)
def test_an_epic_is_not_written_while_its_agent_works(a, line, send, action, values) -> None:
    Task.objects.filter(pk=a.pk).update(status="working")
    before = file(a).read_text()
    refused = send(a, action, line, **values)
    assert (refused.status_code, file(a).read_text()) == (409, before)
    assert refused.data["detail"].startswith("The agent is working on this epic.")
    Task.objects.filter(pk=a.pk).update(status="idle")
    assert send(a, action, line, **values).status_code == 200
    assert file(a).read_text() != before


def test_the_answer_is_the_epic_as_the_board_shows_it(project, a, line, send, api) -> None:
    item = card(project, a, "todo")
    a.evidence.create(kind="command", item=item, passed=True)
    answer = send(a, "edit", line, text=NEW)
    [shown] = api.get(f"/api/projects/{project.pk}/backlog/").data["epics"]
    assert answer.data == shown
    assert (first(shown)["title"], first(shown)["proven"]) == (NEW, True)


@pytest.mark.parametrize(
    ("action", "values", "wrong"),
    [
        ("add", {}, "text"),
        ("edit", {}, "text"),
        ("move", {}, "step"),
        ("move", {"step": 5}, "step"),
        ("tick", {}, "state"),
        ("tick", {"state": "review"}, "state"),
        ("burn", {}, "action"),
        ("remove", {"expected": ""}, "expected"),
    ],
)
def test_a_request_that_is_not_whole_is_refused(a, line, send, action, values, wrong) -> None:
    before = file(a).read_text()
    refused = send(a, action, line, **values)
    assert (refused.status_code, refused.data.keys()) == (400, {wrong})
    assert file(a).read_text() == before


def test_the_line_is_compared_with_its_spaces(a, send) -> None:
    file(a).write_text(f"  - [ ] T001 {KEY}  \n")
    assert send(a, "edit", 1, text=NEW).status_code == 200
    refused = send(a, "edit", 1, text=KEY, expected=f"- [ ] T001 {NEW}")
    assert refused.status_code == 409
    assert refused.data["detail"].startswith("The file has changed in the meantime")
