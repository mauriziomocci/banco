"""An item that was closed and is undone: the next turn makes it to be done, and reviewed, again."""

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import reply
from tests.test_copies import EPIC, card, merge, save, tick
from tests.test_copies import root as root  # the project with an epic
from tests.test_sessions import settled
from workbench.models import Task, WorkItem
from workbench.services import board, finishing, repository
from workbench.services.runtime import runtime
from workbench.services.sessions import manager


@pytest.fixture
def make(make_task, local) -> Callable[..., Task]:
    return lambda title: make_task(title=title, provider=local)


@pytest.fixture
def turn(endpoint) -> Callable[..., None]:
    """A turn, with what its agent does to the files of its copy."""

    def run(task: Task, *numbers: int) -> None:
        def script(body: dict[str, Any]) -> dict[str, Any]:
            for number in numbers:
                tick(task.worktree, number)
            return reply("Done")

        endpoint.script = script
        manager.send(task, "Go on")
        settled(task)

    return run


def state(item: WorkItem) -> str:
    return WorkItem.objects.get(pk=item.pk).state


def columns(task: Task) -> list[str]:
    [epic] = [epic for epic in board.overview(task.project)[1] if epic["task"] == task.pk]
    return [item["state"] for item in epic["groups"][0]["items"]]


def test_an_item_undone_and_done_again_is_to_be_reviewed(api, project, root, make, turn) -> None:
    a = make("A")
    turn(a, 1)
    item = card(project, a)
    message = a.messages.filter(role="user").first()
    assert api.post(f"/api/tasks/{a.pk}/messages/{message.pk}/restore/").status_code == 200
    assert state(item) == "done"
    turn(a, 1)
    assert state(item) == "todo"
    assert columns(a)[0] == "review"


def test_an_item_that_is_still_ticked_stays_closed(project, root, make, turn) -> None:
    a = make("A")
    tick(a.worktree, 1)
    item = card(project, a)
    turn(a)
    assert state(item) == "done"


def test_a_turn_in_a_copy_does_not_open_what_was_closed_in_another(
    project, root, make, turn
) -> None:
    a, b = make("A"), make("B")
    tick(a.worktree, 1)
    item = card(project, a)
    turn(b)
    assert state(item) == "done"


def test_an_item_closed_in_the_folder_is_opened_by_a_copy_that_undoes_it(
    project, root, make, turn
) -> None:
    tick(root, 1)
    save(root)
    item = card(project)
    b = make("B")
    tick(b.worktree, 1, " ")
    turn(b, 1, 3)
    assert state(item) == "todo"
    assert columns(b)[0] == "review"


def test_the_work_of_a_copy_that_was_deleted_is_to_do_again(project, root, make, turn) -> None:
    a = make("A")
    tick(a.worktree, 1)
    item = card(project, a)
    a.delete()
    own = repository.open_folder(project)
    turn(own)
    assert state(item) == "todo"


def test_an_item_the_user_has_started_stays_so(project, root, make, turn) -> None:
    a = make("A")
    item = card(project, a, "doing")
    turn(a)
    assert state(item) == "doing"


def test_a_line_that_is_not_there_says_nothing(project, root, make, turn) -> None:
    a = make("A")
    item = project.work_items.create(epic=EPIC, key="Gone", state="done", task=a)
    other = project.work_items.create(epic="specs/009-gone", key="Gone", state="done", task=a)
    turn(a)
    assert (state(item), state(other)) == ("done", "done")


def test_an_epic_in_conflict_is_left_as_it_is(project, root, make) -> None:
    a = make("A")
    tick(a.worktree, 1)
    save(a.worktree)
    item = card(project, a)
    file = root / EPIC / "tasks.md"
    file.write_text(file.read_text().replace("T001 Add the model", "T001 Add the model now"))
    save(root)
    with pytest.raises(Exception, match="merge"):
        merge(a.worktree, "main")
    Path(a.worktree, EPIC, "tasks.md").write_text(
        Path(a.worktree, EPIC, "tasks.md").read_text() + "- [ ] T009 Add the model\n"
    )
    finishing.reopen(a)
    assert state(item) == "done"


def test_a_file_that_cannot_be_read_does_not_stop_the_turn(project, root, make, turn) -> None:
    a = make("A")
    item = card(project, a)
    other = root / "specs/002-other"
    second = project.work_items.create(
        epic="specs/002-other", key="Elsewhere", state="done", task=a
    )
    Path(a.worktree, "specs", other.name).mkdir()
    Path(a.worktree, "specs", other.name, "tasks.md").write_text("- [ ] T001 Elsewhere\n")
    file = Path(a.worktree, EPIC, "tasks.md")
    text = file.read_text()
    file.write_text("x" * 2_000_000)
    turn(a)
    notes = [row.text for row in a.messages.filter(role="system", author="Banco")]
    assert len(notes) == 1
    assert notes[0].startswith(f"{EPIC}/tasks.md cannot be read")
    assert (state(item), state(second)) == ("done", "todo")
    assert a.messages.last().text == "Done"
    file.write_text(text)
    turn(a)
    assert state(item) == "todo"


def test_the_board_is_read_again_only_if_something_changed(
    project, root, make, monkeypatch
) -> None:
    a = make("A")
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(finishing.hub, "publish", events.append)
    finishing.reopen(a)
    item = card(project, a)
    tick(a.worktree, 1)
    finishing.reopen(a)
    assert events == []
    tick(a.worktree, 1, " ")
    finishing.reopen(a)
    assert (events, state(item)) == ([{"type": "tasks"}], "todo")


def test_an_item_by_hand_is_never_opened_by_a_turn(project, root, make, turn) -> None:
    a = make("A")
    item = project.work_items.create(title="By hand", state="done", task=a)
    Path(a.worktree, "tasks.md").write_text("- [ ] T001 [P]\n")  # An item without a text.
    turn(a)
    assert state(item) == "done"
    assert not a.messages.filter(role="system").exists()


def test_a_turn_in_a_folder_that_is_gone_ends_as_it_did_before(project, root, make) -> None:
    """With a closed item or without, the user reads the same error of the engine."""
    ends = []
    for title in ("A", "B"):
        task = make(title)
        shutil.rmtree(task.worktree)
        if title == "B":
            card(project, task)
        Task.objects.filter(pk=task.pk).update(status="queued", queue=["Go on"])
        runtime.run(manager._launch(task.pk))
        settled(task, "failed")
        ends.append(task.error.replace(task.worktree, ""))
    assert ends[0] == ends[1] != ""
