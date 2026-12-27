"""The lines of a `tasks.md` changed from the board, and the cards that follow them."""

from pathlib import Path

import pytest

from tests.test_copies import EPIC, KEY, card, tick
from tests.test_copies import root as root  # the project with an epic
from workbench.errors import WorkbenchError
from workbench.models import Task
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
    tick(root, 3)
    b.delete()
    refused(a, "edit", line, "The project folder has this item too", text=NEW)
    item.delete()
    write(a, "edit", line, text=NEW)
    assert NEW in file(a).read_text()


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
