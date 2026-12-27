"""The cards on the lines of a `tasks.md`: brought to the board, moved, attached again, removed."""

from pathlib import Path
from typing import Any

import pytest

from tests.test_copies import EPIC, KEY, card, tick
from tests.test_copies import root as root  # the project with an epic
from workbench.models import Project, Task
from workbench.services import repository
from workbench.services.runtime import hub

VIEW, TRY = "Write the view", "Try it"


@pytest.fixture
def board(project: Project) -> str:
    return f"/api/projects/{project.pk}/backlog/"


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(hub, "publish", events.append)
    return events


@pytest.fixture
def bring(api, board) -> Any:
    def send(*keys: str, **values: Any) -> Any:
        body = {"epic": EPIC, "keys": keys, "task": None} | values
        return api.post(board, body, format="json")

    return send


def add(root: str | Path, line: str) -> None:
    with Path(root, EPIC, "tasks.md").open("a") as file:
        file.write(f"{line}\n")


# --- brought to the board --------------------------------------------------------------------
def test_the_items_of_a_section_go_to_the_board_in_their_order(project, root, bring, told) -> None:
    project.work_items.create(title="By hand")
    made = bring(KEY, VIEW, TRY)
    assert (made.status_code, made.data.keys()) == (201, {"items"})
    names = ("title", "number", "state", "attached", "author", "task")
    assert [[item[name] for name in names] for item in made.data["items"]] == [
        [KEY, "T001", None, True, "dev", None],
        [VIEW, "T002", None, True, "dev", None],
        [TRY, "T003", None, True, "dev", None],
    ]
    kept = project.work_items.values_list("key", "number", "state")
    assert list(kept) == [
        (KEY, "T001", "todo"),
        (VIEW, "T002", "todo"),
        (TRY, "T003", "todo"),
        ("", "", "backlog"),
    ]
    assert told == [{"type": "tasks"}]


def test_a_card_that_is_there_already_stays_as_it_is(project, root, bring) -> None:
    item = card(project)
    assert [row["id"] for row in bring(KEY, KEY).data["items"]] == [item.pk]
    item.refresh_from_db()
    assert (item.state, project.work_items.count()) == ("done", 1)


def test_the_cards_say_from_which_copy_they_come(project, root, make_task, bring) -> None:
    a = make_task(title="A")
    add(a.worktree, "- [ ] T004 Only in A")
    assert bring("Only in A").status_code == 409
    [item] = bring("Only in A", task=a.pk).data["items"]
    assert (item["task"], item["number"]) == (a.pk, "T004")


def test_the_copy_is_always_said(root, api, board) -> None:
    answer = api.post(board, {"epic": EPIC, "keys": [KEY]}, format="json")
    assert (answer.status_code, answer.data.keys()) == (400, {"task"})
    answer = api.post(board, {"epic": EPIC, "keys": [], "task": None}, format="json")
    assert (answer.status_code, answer.data.keys()) == (400, {"keys"})


@pytest.mark.parametrize(
    ("line", "key", "message"),
    [
        (f"- [ ] T004 {KEY}", KEY, "T001, T004 have the same text: change one of them."),
        ("- [ ] T004", "", "Write the text of the item."),
        ("", "Gone", "“Gone” is not in the specification any more."),
        (f"- [ ] T004 {'x' * 501}", "x" * 501, "On the board the text of an item can have 500"),
    ],
)
def test_all_the_items_go_to_the_board_or_none(project, root, bring, line, key, message) -> None:
    add(root, line)
    refused = bring(VIEW, key)
    assert (refused.status_code, project.work_items.count()) == (409, 0)
    assert refused.data["detail"].startswith(message)


def test_a_text_of_the_longest_length_goes_to_the_board(root, bring) -> None:
    add(root, f"- [ ] T004 {'x' * 500}")
    assert bring("x" * 500).status_code == 201


def test_an_epic_that_a_copy_does_not_have_gives_no_cards(project, root, make_task, bring) -> None:
    gone = "This specification is gone."
    for values in ({"epic": "specs/009-gone"}, {"task": make_task(title="A").pk}):
        refused = bring(KEY, **values)
        assert (refused.status_code, refused.data["detail"]) == (409, gone)


def test_the_items_come_from_a_conversation_of_the_project(
    project, root, make_task, bring, tmp_path
) -> None:
    other = Project.objects.create(name="other", path=str(tmp_path), base_branch="main")
    task = make_task(title="A")
    Task.objects.filter(pk=task.pk).update(project=other)
    assert bring(KEY, task=task.pk).status_code == 404


def test_the_board_of_an_epic_stands_still_while_its_agent_works(
    project, root, make_task, bring
) -> None:
    a = make_task(title="A")
    tick(a.worktree, 3)
    Task.objects.filter(pk=a.pk).update(status="working")
    refused = bring(KEY, task=a.pk)
    assert (refused.status_code, project.work_items.count()) == (409, 0)
    assert refused.data["detail"].startswith("The agent is working on this epic.")
    Task.objects.filter(pk=a.pk).update(status="idle")
    assert bring(KEY, task=a.pk).status_code == 201


def test_the_folder_is_the_same_copy_once_it_has_a_conversation(
    project, root, subscription, bring
) -> None:
    own = repository.open_folder(project)
    assert bring(KEY).data["items"][0]["task"] == own.pk
    assert bring(VIEW, task=own.pk).data["items"][0]["task"] == own.pk
