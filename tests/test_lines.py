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


# --- moved -----------------------------------------------------------------------------------
@pytest.fixture
def patch(api, board) -> Any:
    return lambda item, **values: api.patch(f"{board}{item.pk}/", values, format="json")


@pytest.fixture
def column(api, board) -> Any:
    """The columns of an item in the copies on the board, the folder first."""

    def ask(key: str = KEY) -> list[str]:
        epics = api.get(board).data["epics"]
        lines = [line for epic in epics for group in epic["groups"] for line in group["items"]]
        return [line["state"] for line in lines if line["title"] == key]

    return ask


def test_an_item_moves_where_its_box_allows(project, root, patch, column, told) -> None:
    item = card(project, state="todo")
    moved = patch(item, state="doing", task=None)
    assert (moved.status_code, moved.data["title"], moved.data["state"]) == (200, KEY, None)
    assert (column(), told) == (["doing"], [{"type": "tasks"}])
    changed = "The file has changed in the meantime: reopen it before saving."
    refused = patch(item, state="done", task=None)
    assert (refused.status_code, refused.data["detail"]) == (409, changed)
    tick(root, 1)
    assert column() == ["review"]
    assert [patch(item, state=state, task=None).status_code for state in ("todo", "doing")] == [
        409,
        409,
    ]
    assert patch(item, state="done", task=None).status_code == 200
    assert column() == ["done"]


@pytest.mark.parametrize("state", ["backlog", "blocked", "review"])
def test_some_columns_follow_the_work_and_nobody_chooses_them(project, root, patch, state) -> None:
    refused = patch(card(project, state="todo"), state=state, task=None)
    assert refused.status_code == 409
    assert refused.data["detail"] == "An item goes to this column by itself, when its work does."


def test_an_item_that_waits_stays_where_it_is(project, root, patch, column) -> None:
    add(root, "- [ ] T004 Close, after T001 and T003")
    item = project.work_items.create(epic=EPIC, key="Close, after T001 and T003", state="todo")
    refused = patch(item, state="doing", task=None)
    assert (refused.status_code, refused.data["detail"]) == (409, "T004 waits for T001, T003.")
    assert column("Close, after T001 and T003") == ["blocked"]


def test_the_user_decides_for_one_copy(project, root, make_task, patch, column) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    item = card(project, state="todo")
    for task in (a, b):
        tick(task.worktree, 1)
    assert patch(item, state="done", task=a.pk).data["task"] == a.pk
    assert column() == ["done", "review"]
    patch(item, state="done", task=b.pk)
    assert column() == ["review", "done"]
    assert patch(item, state="done", task=None).status_code == 409


@pytest.mark.parametrize(
    ("values", "missing"), [({"state": "doing"}, "task"), ({"task": None}, "state")]
)
def test_the_column_and_its_copy_are_said_together(project, root, patch, values, missing) -> None:
    refused = patch(card(project, state="todo"), **values)
    assert (refused.status_code, refused.data.keys()) == (400, {missing})


@pytest.mark.parametrize("name", ["title", "description", "priority"])
def test_what_is_in_the_file_is_not_written_on_the_card(project, root, patch, name) -> None:
    refused = patch(card(project), **{name: "P1"})
    assert refused.status_code == 409
    assert refused.data["detail"] == "This text is in the specification: change it there."


def test_a_card_of_an_epic_takes_its_place_among_the_others(project, root, patch) -> None:
    hand = project.work_items.create(title="By hand")
    item = card(project)
    assert [row.pk for row in project.work_items.all()] == [item.pk, hand.pk]
    assert patch(item, after=hand.pk).status_code == 200
    assert [row.pk for row in project.work_items.all()] == [hand.pk, item.pk]


def test_moving_an_item_takes_it_from_the_hands_of_that_copy(
    project, root, make_task, patch, column
) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    item = card(project, state="todo")
    Task.objects.update(doing=item)
    Task.objects.filter(pk=a.pk).update(status="working")
    refused = patch(item, state="todo", task=a.pk)
    assert refused.status_code == 409
    assert refused.data["detail"].startswith("The agent is working on this epic.")
    Task.objects.filter(pk=a.pk).update(status="idle")
    tick(a.worktree, 3)
    assert patch(item, state="todo", task=a.pk).status_code == 200
    assert (column(), Task.objects.get(doing=item)) == (["todo", "doing"], b)


def test_the_folder_gives_back_the_item_its_conversation_had(
    project, root, subscription, patch, column
) -> None:
    own = repository.open_folder(project)
    item = card(project, state="todo")
    Task.objects.filter(pk=own.pk).update(doing=item)
    assert column() == ["doing"]
    assert patch(item, state="todo", task=None).data["task"] == own.pk
    assert column() == ["todo"]


# --- attached again --------------------------------------------------------------------------
def test_a_detached_card_goes_to_another_item_with_what_it_has(project, root, patch) -> None:
    item = project.work_items.create(epic=EPIC, key="Gone", number="T009", state="todo")
    item.comments.create(body="a")
    names = ("title", "number", "attached", "comments")
    moved = patch(item, key=KEY).data
    assert [moved[name] for name in names] == [KEY, "T001", True, 1]
    item.refresh_from_db()
    assert (item.key, item.number) == (KEY, "T001")


@pytest.mark.parametrize(
    ("key", "message"),
    [
        (VIEW, "Another item of the board has this text already."),
        ("Not there", "“Not there” is not in the specification any more."),
        ("Twice", "T004, T005 have the same text: change one of them."),
        ("", "Write the text of the item."),
    ],
)
def test_a_card_goes_only_to_an_item_that_is_free(project, root, patch, key, message) -> None:
    add(root, "- [ ] T004 Twice\n- [ ] T005 Twice")
    project.work_items.create(epic=EPIC, key=VIEW, state="todo")
    item = project.work_items.create(epic=EPIC, key="Gone", state="todo")
    refused = patch(item, key=key)
    assert (refused.status_code, refused.data["detail"]) == (409, message)


def test_a_card_that_has_its_line_does_not_leave_it(project, root, make_task, patch) -> None:
    a = make_task(title="A")
    add(a.worktree, "- [ ] T004 Only in A")
    tick(root, 1)
    item = project.work_items.create(epic=EPIC, key="Only in A", state="todo")
    refused = patch(item, key=KEY)
    assert (refused.status_code, refused.data["detail"]) == (409, "This item still has its line.")


def test_a_card_goes_to_an_item_of_any_copy(project, root, make_task, patch) -> None:
    a = make_task(title="A")
    add(a.worktree, "- [ ] T004 Only in A")
    tick(root, 1)
    item = project.work_items.create(epic=EPIC, key="Gone", state="todo")
    assert patch(item, key="Only in A").data["number"] == "T004"


def test_a_card_does_not_go_to_an_item_of_another_epic(project, root, patch) -> None:
    other = Path(root, "specs/002-offline")
    other.mkdir()
    (other / "tasks.md").write_text("- [ ] T001 Keep the tickets\n")
    item = project.work_items.create(epic=EPIC, key="Gone", state="todo")
    refused = patch(item, key="Keep the tickets")
    assert (refused.status_code, refused.data["detail"]) == (
        409,
        "“Keep the tickets” is not in the specification any more.",
    )


def test_nothing_is_attached_while_a_copy_cannot_be_read(project, root, make_task, patch) -> None:
    Path(make_task(title="A").worktree, EPIC, "tasks.md").write_text("x" * 2_000_000)
    item = project.work_items.create(epic=EPIC, key="Gone", state="todo")
    assert patch(item, key=KEY).status_code == 409


def test_an_item_by_hand_has_no_line_to_go_to(project, root, api, board, patch) -> None:
    refused = patch(project.work_items.create(title="By hand"), key=KEY)
    assert (refused.status_code, refused.data["detail"]) == (
        409,
        "An item written by hand is not in a specification.",
    )
    assert api.post(board, {"title": "a", "key": KEY}, format="json").status_code == 409


# --- removed ---------------------------------------------------------------------------------
@pytest.fixture
def remove(api, board) -> Any:
    return lambda item: api.delete(f"{board}{item.pk}/")


@pytest.mark.parametrize(("done", "state"), [(False, "todo"), (True, "done")])
def test_an_item_leaves_the_board_and_stays_in_its_epic(
    project, root, remove, column, done, state
) -> None:
    if done:
        tick(root, 1)
    assert remove(card(project, state=state)).status_code == 204
    assert column() == ["done" if done else "backlog"]


def test_a_detached_card_can_always_be_removed(project, root, task, remove) -> None:
    item = project.work_items.create(epic=EPIC, key="Gone", state="todo")
    Task.objects.update(doing=item)
    assert remove(item).status_code == 204


def test_work_that_is_not_accepted_yet_keeps_its_card(project, root, make_task, remove) -> None:
    """Without its card, a line with its box ticked would be among the finished ones."""
    a, b = make_task(title="A"), make_task(title="B")
    tick(a.worktree, 1)
    item = card(project, a)
    assert remove(item).status_code == 204
    item = card(project, a)
    tick(b.worktree, 1)
    refused = remove(item)
    assert (refused.status_code, refused.data["detail"]) == (
        409,
        "This item is in progress, or is still to be reviewed: finish that first.",
    )
    tick(b.worktree, 1, " ")
    Task.objects.filter(pk=b.pk).update(doing=item)
    assert remove(item).status_code == 409


def test_a_ticked_text_that_is_twice_keeps_its_card(project, root, remove) -> None:
    add(root, f"- [x] T004 {KEY}")
    assert remove(card(project)).status_code == 409


def test_the_same_text_ticked_in_another_epic_does_not_keep_a_card(project, root, remove) -> None:
    other = Path(root, "specs/002-offline")
    other.mkdir()
    (other / "tasks.md").write_text(f"- [x] T001 {KEY}\n")
    assert remove(card(project, state="todo")).status_code == 204


def test_a_card_whose_epic_is_put_away_waits_for_it(project, make_task, remove) -> None:
    a = make_task(title="A")
    folder = Path(a.worktree, EPIC)
    folder.mkdir(parents=True)
    (folder / "tasks.md").write_text(f"- [x] T001 {KEY}\n")
    item = card(project, a, "todo")
    Task.objects.filter(pk=a.pk).update(archived=True)
    refused = remove(item)
    assert (refused.status_code, refused.data["detail"]) == (409, "This specification is gone.")
