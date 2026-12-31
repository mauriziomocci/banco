"""The board of a project: its items written by hand, and what they are linked to."""

from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from workbench.errors import WorkbenchError
from workbench.models import Project, Task, WorkComment, WorkItem
from workbench.services import board as cards
from workbench.services.runtime import hub

CARD = {"epic": "specs/001-refunds", "key": "Reject a used ticket", "state": "todo"}


# --- what the database refuses ---------------------------------------------------------------
@pytest.mark.parametrize(
    "values",
    [
        {"title": ""},
        {"title": "Export", "state": "later"},
        {"title": "Export", "epic": "specs/001-refunds"},
        {"title": "Export", "key": "Reject a used ticket"},
        CARD | {"key": ""},
        CARD | {"epic": ""},
        CARD | {"title": "Export"},
        CARD | {"description": "why"},
        CARD | {"priority": "P1"},
        CARD | {"state": "backlog"},
        CARD | {"state": "blocked"},
        CARD | {"state": "review"},
    ],
)
def test_an_item_is_written_by_hand_or_belongs_to_a_line(project: Project, values) -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        project.work_items.create(**values)


def test_a_line_has_one_card_and_items_by_hand_have_no_limit(project: Project) -> None:
    project.work_items.create(title="Export")
    project.work_items.create(title="Export")
    project.work_items.create(**CARD)
    project.work_items.create(**CARD | {"epic": "specs/002-offline"})
    with pytest.raises(IntegrityError), transaction.atomic():
        project.work_items.create(**CARD)
    assert project.work_items.count() == 4


# --- what remains when something is deleted --------------------------------------------------
@pytest.fixture
def linked(project: Project, task) -> WorkItem:
    """An item in the hands of an agent, with a comment."""
    author = get_user_model().objects.create_user("dev")
    item = project.work_items.create(title="Export", state="doing", task=task, author=author)
    task.doing = item
    task.save()
    item.comments.create(author=author, body="Also the daily ones")
    return item


def test_deleting_an_item_leaves_the_conversation(linked: WorkItem, task) -> None:
    linked.delete()
    task.refresh_from_db()
    assert task.doing is None
    assert not WorkComment.objects.exists()


def test_deleting_the_conversation_leaves_the_item(linked: WorkItem, task) -> None:
    task.delete()
    linked.refresh_from_db()
    assert (linked.task, linked.state, linked.comments.count()) == (None, "doing", 1)


def test_deleting_the_author_leaves_what_they_wrote(linked: WorkItem) -> None:
    get_user_model().objects.all().delete()
    linked.refresh_from_db()
    assert (linked.author, linked.comments.get().author) == (None, None)


def test_a_project_is_deleted_with_its_items(linked: WorkItem, project: Project) -> None:
    project.delete()
    assert not WorkItem.objects.exists()


# --- the routes ------------------------------------------------------------------------------
@pytest.fixture
def board(project: Project) -> str:
    return f"/api/projects/{project.pk}/backlog/"


@pytest.fixture
def other(project: Project, tmp_path: Path) -> Project:
    return Project.objects.create(name="other", path=str(tmp_path), base_branch="main")


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """What the open windows are told."""
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(hub, "publish", events.append)
    return events


# --- the board -------------------------------------------------------------------------------
def test_the_board_has_the_items_of_its_project_in_their_order(api, project, board, other) -> None:
    author = get_user_model().objects.create_user("ann")
    for title, position in (("b", 1), ("a", 0), ("c", 1)):
        project.work_items.create(title=title, position=position, author=author)
    other.work_items.create(title="Import")
    seen = api.get(board)
    assert (seen.status_code, seen.data.keys(), seen.data["epics"]) == (200, {"items", "epics"}, [])
    assert [item["title"] for item in seen.data["items"]] == [*"acb"]
    assert [item["author"] for item in seen.data["items"]] == ["ann"] * 3
    assert seen.data["items"][0].keys() == SHAPE


def test_a_longer_board_does_not_ask_more_of_the_database(api, project, board) -> None:
    def asked() -> int:
        with CaptureQueriesContext(connection) as queries:
            assert len(api.get(board).data["items"]) == project.work_items.count()
        return len(queries)

    author = get_user_model().objects.create_user("ann")
    project.work_items.create(title="Export", author=author)
    one = asked()
    for title in "abc":
        project.work_items.create(title=title, author=author).comments.create(body="Why?")
    assert asked() == one


def test_the_board_is_only_for_who_signed_in(project, board) -> None:
    item = project.work_items.create(title="Export")
    guest = APIClient()
    assert guest.get(board).status_code == 403
    assert guest.post(board, {"title": "Import"}, format="json").status_code == 403
    assert guest.patch(f"{board}{item.pk}/", {"title": "a"}, format="json").status_code == 403
    assert guest.delete(f"{board}{item.pk}/").status_code == 403
    assert titles(project) == ["Export"]


@pytest.mark.parametrize("said", [{"epic": "specs/001-refunds"}, {"key": "Reject a used ticket"}])
def test_an_item_of_a_specification_is_refused_and_not_taken_for_one_by_hand(
    api, project, board, told, said
) -> None:
    """Were the words left out without a word, the answer would change when lines get here."""
    item = project.work_items.create(title="Export")
    sent = [
        api.post(board, {"title": "Import"} | said, format="json"),
        api.post(board, said | {"keys": ["Reject a used ticket"], "task": None}, format="json"),
        api.patch(f"{board}{item.pk}/", {"title": "Import"} | said, format="json"),
    ]
    said_why = {"detail": "An item written by hand is not in a specification."}
    assert [answer.status_code for answer in sent] == [409, 400, 409]
    assert [sent[0].data, sent[2].data] == [said_why] * 2
    assert (titles(project), told) == (["Export"], [])


@pytest.mark.parametrize("said", [{"epic": ""}, {"epic": "", "key": "", "title": "Export"}])
def test_the_card_of_a_line_does_not_become_an_item_by_hand(
    api, project, board, told, said
) -> None:
    card = project.work_items.create(**CARD)
    refused = api.patch(f"{board}{card.pk}/", said, format="json")
    assert refused.status_code == 409
    assert project.work_items.filter(**CARD, title="").exists()
    assert told == []


def test_an_item_is_written_back_as_it_was_read(api, project, board) -> None:
    read = api.post(board, {"title": "Export", "epic": "", "key": ""}, format="json")
    assert read.status_code == 201
    item = read.data["items"][0]
    sent = api.patch(f"{board}{item['id']}/", item | {"title": "Export sales"}, format="json")
    assert (sent.status_code, sent.data["epic"], sent.data["key"]) == (200, "", "")
    assert titles(project) == ["Export sales"]


# --- items by hand ---------------------------------------------------------------------------
SHAPE = {
    "id",
    "epic",
    "key",
    "number",
    "title",
    "description",
    "state",
    "priority",
    "author",
    "task",
    "attached",
    "comments",
    "created_at",
    "updated_at",
}


def titles(project: Project) -> list[str]:
    return [item.title for item in project.work_items.all()]


def test_a_new_item_is_the_first_of_the_board(api, project, board, told) -> None:
    api.post(board, {"title": "Import"}, format="json")
    told.clear()
    body = {
        "title": " Export ",
        "description": "As *CSV*",
        "state": "todo",
        "priority": "P1",
        "author": "boss",
    }
    made = api.post(board, body | {"number": "T001"}, format="json")
    assert (made.status_code, made.data.keys(), len(made.data["items"])) == (201, {"items"}, 1)
    item = made.data["items"][0]
    assert item.keys() == SHAPE
    wanted = body | {"title": "Export", "author": "dev", "task": None, "attached": True}
    assert {name: item[name] for name in wanted} == wanted
    assert (item["epic"], item["key"], item["number"], item["comments"]) == ("", "", "", 0)
    assert (titles(project), told) == (["Export", "Import"], [{"type": "tasks"}])


@pytest.mark.parametrize(
    "values",
    [
        {"title": ""},
        {"title": "x" * 201},
        {"title": "a", "description": "x" * 20_001},
        {"title": "a", "state": "later"},
        {"title": "a", "priority": "P4"},
        {"description": "a"},
    ],
)
def test_an_item_that_makes_no_sense_is_not_written(api, project, board, values) -> None:
    assert api.post(board, values, format="json").status_code == 400
    assert not project.work_items.exists()


@pytest.mark.parametrize(
    ("values", "said"),
    [
        ({"title": " "}, {"title": ["Write a title."]}),
        ({"description": "a"}, {"title": ["Write a title."]}),
        ({"title": "x" * 201}, {"title": ["The title can have at most 200 characters."]}),
        (
            {"title": "a", "description": "x" * 20_001},
            {"description": ["The description can have at most 20000 characters."]},
        ),
    ],
)
def test_what_is_refused_names_its_field(api, board, values, said) -> None:
    # The page shows the sentence alone, and the window has two fields.
    assert api.post(board, values, format="json").data == said


def test_items_are_written_only_in_a_project_that_exists(api, project) -> None:
    url = f"/api/projects/{project.pk + 1}/backlog/"
    assert api.post(url, {"title": "Export"}, format="json").status_code == 404
    assert not WorkItem.objects.exists()


def test_changing_an_item_touches_only_what_was_sent(api, project, board, told) -> None:
    item = project.work_items.create(title="Export", description="As CSV", state="review")
    item.comments.create(body="Also the daily ones")
    changed = api.patch(f"{board}{item.pk}/", {"title": "Export sales"}, format="json")
    assert (changed.status_code, changed.data.keys(), told) == (200, SHAPE, [{"type": "tasks"}])
    names = ("title", "description", "state", "comments")
    assert [changed.data[name] for name in names] == ["Export sales", "As CSV", "review", 1]
    assert api.patch(f"{board}{item.pk}/", {"title": ""}, format="json").status_code == 400


def test_a_new_title_does_not_undo_what_the_agent_wrote_meanwhile(project) -> None:
    stale = project.work_items.create(title="Export", state="doing")
    WorkItem.objects.filter(pk=stale.pk).update(state="review")
    cards.change(stale, {"title": "Export sales"})
    stale.refresh_from_db()
    assert (stale.title, stale.state) == ("Export sales", "review")


def test_an_item_moved_meanwhile_does_not_go_back_to_a_conversation(project, task) -> None:
    stale = project.work_items.create(title="Export", state="doing")
    WorkItem.objects.filter(pk=stale.pk).update(state="review")
    cards.change(stale, {"task": task})
    task.refresh_from_db()
    assert task.doing is None


def test_an_item_goes_right_after_the_one_it_was_dropped_under(api, project, board, other) -> None:
    for title in "dcba":
        api.post(board, {"title": title}, format="json")
    pk = {item.title: item.pk for item in project.work_items.all()}

    def drop(title: str, after: int | None) -> int:
        return api.patch(f"{board}{pk[title]}/", {"after": after}, format="json").status_code

    assert (titles(project), drop("a", pk["c"]), titles(project)) == ([*"abcd"], 200, [*"bcad"])
    assert (drop("d", None), titles(project)) == (200, [*"dbca"])
    assert (drop("b", pk["b"]), titles(project)) == (200, [*"dbca"])
    foreign = other.work_items.create(title="Export").pk
    assert (drop("b", foreign), titles(project)) == (404, [*"dbca"])


@pytest.mark.parametrize("gone", ["the one above", "the item"])
def test_what_another_window_deleted_meanwhile_is_said(project, told, gone) -> None:
    above, item = (project.work_items.create(title=title) for title in ("Export", "Import"))
    WorkItem.objects.filter(pk=(above if gone == "the one above" else item).pk).delete()
    with pytest.raises(WorkbenchError, match="^This item is no longer on the board.$"):
        cards.change(item, {"state": "todo", "after": above})
    left = [] if gone == "the item" else [("Import", "backlog")]
    assert list(project.work_items.exclude(pk=above.pk).values_list("title", "state")) == left
    assert told == []


def test_a_new_item_goes_where_it_was_asked(api, project, board) -> None:
    for title in "cba":
        api.post(board, {"title": title}, format="json")
    above = project.work_items.get(title="b").pk
    made = api.post(board, {"title": "new", "after": above}, format="json")
    assert (made.status_code, titles(project)) == (201, ["a", "b", "new", "c"])


def test_a_new_item_in_progress_is_in_the_hands_of_its_conversation(
    api, project, board, task
) -> None:
    sent = {"title": "Export", "task": task.pk, "state": "doing"}
    made = api.post(board, sent, format="json")
    assert (made.status_code, in_hands(task)) == (201, project.work_items.get())
    Task.objects.filter(pk=task.pk).update(status="working")
    refused = api.post(board, sent | {"title": "Import"}, format="json")
    assert (refused.status_code, titles(project)) == (409, ["Export"])


def test_an_item_is_deleted_only_from_its_own_project(api, project, board, other, told) -> None:
    item = project.work_items.create(title="Export")
    foreign = f"/api/projects/{other.pk}/backlog/{item.pk}/"
    assert api.delete(foreign).status_code == 404
    assert api.patch(foreign, {"title": "a"}, format="json").status_code == 404
    assert (titles(project), told) == (["Export"], [])
    assert api.delete(f"{board}{item.pk}/").status_code == 204
    assert (titles(project), told) == ([], [{"type": "tasks"}])


# --- who has an item in its hands ------------------------------------------------------------
def in_hands(task: Task) -> WorkItem | None:
    task.refresh_from_db()
    return task.doing


def test_an_item_in_progress_is_in_the_hands_of_its_conversation(api, project, board, task) -> None:
    item = project.work_items.create(title="Export")
    url = f"{board}{item.pk}/"
    assert api.patch(url, {"state": "doing"}, format="json").status_code == 200
    assert in_hands(task) is None
    sent = api.patch(url, {"task": task.pk, "state": "doing"}, format="json")
    assert (sent.data["task"], in_hands(task)) == (task.pk, item)
    api.patch(url, {"title": "Export sales"}, format="json")
    assert in_hands(task) == item
    api.patch(url, {"state": "review"}, format="json")
    assert in_hands(task) is None
    api.patch(url, {"state": "doing"}, format="json")
    assert in_hands(task) == item


def test_an_item_moves_from_a_conversation_to_another(project, make_task) -> None:
    first, second = make_task(title="First"), make_task(title="Second")
    item = project.work_items.create(title="Export")
    cards.change(item, {"task": first, "state": "doing"})
    cards.change(item, {"task": second})
    assert (in_hands(first), in_hands(second)) == (None, item)


def test_a_new_title_does_not_take_the_conversation_back(project, task) -> None:
    left, held = (project.work_items.create(title=title) for title in ("Export", "Import"))
    for item in (left, held):
        cards.change(item, {"task": task, "state": "doing"})
    cards.change(left, {"title": "Export sales"})
    assert in_hands(task) == held


@pytest.mark.parametrize("status", ["idle", "working"])
def test_an_item_written_back_as_it_was_read_does_not_take_the_conversation_back(
    api, project, board, task, status
) -> None:
    """The whole item with a new title: `state` and `task` are there, and are the same."""
    left, held = (project.work_items.create(title=title) for title in ("Export", "Import"))
    for item in (left, held):
        cards.change(item, {"task": task, "state": "doing"})
    Task.objects.filter(pk=task.pk).update(status=status)
    read = next(item for item in api.get(board).data["items"] if item["id"] == left.pk)
    sent = api.patch(f"{board}{left.pk}/", read | {"title": "Export sales"}, format="json")
    assert (sent.status_code, sent.data.get("title")) == (200, "Export sales")
    assert in_hands(task) == held


def test_what_did_not_change_is_not_written_over_what_did_meanwhile(project, task) -> None:
    item = project.work_items.create(title="Export", task=task, state="doing")
    WorkItem.objects.filter(pk=item.pk).update(state="review")
    cards.change(item, {"title": "Export sales", "state": "doing"})
    item.refresh_from_db()
    assert (item.title, item.state, in_hands(task)) == ("Export sales", "review", None)


@pytest.mark.parametrize("state", ["todo", "doing"])
@pytest.mark.parametrize("why", ["deleted", "of another project"])
def test_a_conversation_that_is_not_in_the_project_takes_no_item(
    project, other, task, state, why
) -> None:
    item = project.work_items.create(title="Export")
    if why == "deleted":
        Task.objects.filter(pk=task.pk).delete()
    else:
        Task.objects.filter(pk=task.pk).update(project=other)
    with pytest.raises(WorkbenchError, match="no longer in the project"):
        cards.change(item, {"task": task, "state": state})
    item.refresh_from_db()
    assert (item.state, item.task) == ("backlog", None)


def test_an_agent_at_work_does_not_change_item(api, project, board, task) -> None:
    held, item = (project.work_items.create(title=title) for title in ("Export", "Import"))
    cards.change(held, {"task": task, "state": "doing"})
    values = {"task": task.pk, "state": "doing"}
    Task.objects.filter(pk=task.pk).update(status="working")
    refused = api.patch(f"{board}{item.pk}/", values, format="json")
    assert refused.status_code == 409
    assert refused.data["detail"] == "The agent of “Fix validation” is working on another item."
    item.refresh_from_db()
    assert (item.state, item.task, in_hands(task)) == ("backlog", None, held)
    Task.objects.filter(pk=task.pk).update(status="idle")
    assert api.patch(f"{board}{item.pk}/", values, format="json").status_code == 200
    assert in_hands(task) == item


def test_a_conversation_under_its_checks_does_not_change_item(api, project, board, task) -> None:
    """The message that goes with the item would be refused: the one it has would lose its agent."""
    held, item = (project.work_items.create(title=title) for title in ("Export", "Import"))
    cards.change(held, {"task": task, "state": "doing"})
    run = task.check_runs.create(command="pytest", status="running")
    back = project.work_items.create(title="Archive", task=task, state="todo")
    values = {"task": task.pk, "state": "doing"}
    # Given to the agent, or only moved on the board: the other one would leave its hands.
    for card, said in ((item, values), (back, {"state": "doing"})):
        refused = api.patch(f"{board}{card.pk}/", said, format="json")
        assert refused.status_code == 409
        assert refused.data["detail"] == "Wait for the running checks to finish."
    for card, before in ((item, ("backlog", None)), (back, ("todo", task))):
        card.refresh_from_db()
        assert (card.state, card.task) == before
    assert in_hands(task) == held
    task.check_runs.filter(pk=run.pk).update(status="passed")
    assert api.patch(f"{board}{item.pk}/", values, format="json").status_code == 200
    assert in_hands(task) == item


AT_WORK = (
    "The agent of “Fix validation” is working on this item. Wait for it to finish, or stop it."
)
CHECKING = "Wait for the running checks to finish."


@pytest.fixture(params=["agent", "agent of its lead", "checks"])
def at_work(request, task, make_task) -> str:
    """The conversation works, in each of the ways it can. What a refusal says of it."""
    if request.param == "checks":
        task.check_runs.create(command="pytest", status="running")
        return CHECKING
    if request.param == "agent":
        Task.objects.filter(pk=task.pk).update(status="working")
    else:
        lead = make_task(title="Lead", status="working")
        Task.objects.filter(pk=task.pk).update(lead=lead)
    return AT_WORK


@pytest.mark.parametrize("leave", ["review", "nobody", "another", "delete"])
def test_an_item_does_not_leave_a_conversation_at_work(
    api, project, board, make_task, task, told, at_work, leave
) -> None:
    """In two requests as in one: once its hands were empty it would take the other item."""
    held, item = (project.work_items.create(title=title) for title in ("Export", "Import"))
    held.task, held.state = task, "doing"
    held.save()
    Task.objects.filter(pk=task.pk).update(doing=held)
    values = {
        "review": {"state": "review"},
        "nobody": {"task": None},
        "another": {"task": make_task(title="Second").pk},
    }
    url = f"{board}{held.pk}/"
    said = values.get(leave)
    refused = api.patch(url, said, format="json") if said else api.delete(url)
    given = api.patch(f"{board}{item.pk}/", {"task": task.pk, "state": "doing"}, format="json")
    assert str(in_hands(task)) == "Export"
    assert (refused.status_code, refused.data) == (409, {"detail": at_work})
    assert (given.status_code, told) == (409, [])
    held.refresh_from_db()
    assert (held.state, held.task) == ("doing", task)


def test_the_item_of_a_conversation_at_work_can_still_be_written(
    api, project, board, task, at_work
) -> None:
    held = project.work_items.create(title="Export", task=task, state="doing")
    project.work_items.create(title="Import")
    Task.objects.filter(pk=task.pk).update(doing=held)
    assert titles(project) == ["Import", "Export"]
    url = f"{board}{held.pk}/"
    for values in ({"title": "Export sales"}, {"state": "doing"}, {"after": None}):
        assert api.patch(url, values, format="json").status_code == 200
    assert (titles(project), in_hands(task)) == (["Export sales", "Import"], held)


def test_with_nothing_in_its_hands_a_conversation_takes_an_item_during_its_checks(
    project, task
) -> None:
    task.check_runs.create(command="pytest", status="running")
    item = project.work_items.create(title="Export")
    cards.change(item, {"task": task, "state": "doing"})
    assert in_hands(task) == item


def test_an_agent_that_just_started_takes_its_first_item(project, task) -> None:
    Task.objects.filter(pk=task.pk).update(status="working")
    item = project.work_items.create(title="Export")
    cards.change(item, {"task": task, "state": "doing"})
    assert in_hands(task) == item


def test_a_conversation_of_another_project_is_not_found(api, project, board, other, task) -> None:
    item = other.work_items.create(title="Export")
    url = f"/api/projects/{other.pk}/backlog/{item.pk}/"
    assert api.patch(url, {"task": task.pk}, format="json").status_code == 404
    assert api.patch(url, {"task": None}, format="json").status_code == 200
