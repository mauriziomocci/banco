"""The board of a project: its items, its comments, and what they are linked to."""

from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from workbench.models import Evidence, Project, Task, WorkComment, WorkItem
from workbench.services import backlog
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
    """An item in the hands of an agent, with a proof and a comment."""
    author = get_user_model().objects.create_user("dev")
    item = project.work_items.create(title="Export", state="doing", task=task, author=author)
    task.doing = item
    task.save()
    Evidence.objects.create(task=task, item=item, kind="command", title="pytest", tree="0" * 40)
    item.comments.create(author=author, body="Also the daily ones")
    return item


def test_deleting_an_item_leaves_the_conversation_and_the_proof(linked: WorkItem, task) -> None:
    linked.delete()
    task.refresh_from_db()
    assert task.doing is None
    assert [proof.item for proof in task.evidence.all()] == [None]
    assert not WorkComment.objects.exists()


def test_deleting_the_conversation_leaves_the_item(linked: WorkItem, task) -> None:
    task.delete()
    linked.refresh_from_db()
    assert (linked.task, linked.state, linked.comments.count()) == (None, "doing", 1)
    assert not Evidence.objects.exists()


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


def user(name: str) -> APIClient:
    client = APIClient()
    client.force_authenticate(get_user_model().objects.create_user(name))
    return client


# --- comments --------------------------------------------------------------------------------
def test_a_comment_says_who_wrote_it_and_to_whom_it_belongs(api, project, board, told) -> None:
    url = f"{board}{project.work_items.create(title='Export').pk}/comments/"
    made = api.post(url, {"body": " Also **daily** ones\n", "author": "boss"}, format="json")
    assert made.status_code == 201
    assert made.data.keys() == {"id", "author", "body", "mine", "created_at"}
    assert (made.data["author"], made.data["mine"]) == ("dev", True)
    assert made.data["body"] == "Also **daily** ones"
    assert api.get(url).data == [made.data]
    assert [row["mine"] for row in user("ann").get(url).data] == [False]
    assert told == [{"type": "tasks"}]


def test_a_comment_of_who_is_gone_belongs_to_nobody(api, project, board) -> None:
    item = project.work_items.create(title="Export")
    item.comments.create(body="Also the daily ones")
    row = api.get(f"{board}{item.pk}/comments/").data[0]
    assert (row["author"], row["mine"]) == ("", False)


@pytest.mark.parametrize(("body", "status"), [("", 400), (" \n", 400), ("x" * 4001, 400)])
def test_a_comment_has_a_text_of_a_reasonable_length(api, project, board, body, status) -> None:
    url = f"{board}{project.work_items.create(title='Export').pk}/comments/"
    assert api.post(url, {"body": body}, format="json").status_code == status
    assert api.post(url, {"body": "x" * 4000}, format="json").status_code == 201


def test_everyone_deletes_only_their_own_comments(api, project, board, told) -> None:
    url = f"{board}{project.work_items.create(title='Export').pk}/comments/"
    first = api.post(url, {"body": "Mine"}, format="json").data["id"]
    told.clear()
    refused = user("ann").delete(f"{url}{first}/")
    assert (refused.status_code, refused.data) == (
        409,
        {"detail": "Only who wrote a comment can delete it."},
    )
    assert (len(api.get(url).data), told) == (1, [])
    assert api.delete(f"{url}{first}/").status_code == 204
    assert (api.get(url).data, told) == ([], [{"type": "tasks"}])


def test_comments_are_reached_only_through_their_own_item(api, project, board, other) -> None:
    item, near = (project.work_items.create(title=title) for title in ("Export", "Import"))
    comment = api.post(f"{board}{item.pk}/comments/", {"body": "a"}, format="json").data["id"]
    foreign = f"/api/projects/{other.pk}/backlog/{item.pk}/comments/"
    assert api.get(foreign).status_code == 404
    assert api.post(foreign, {"body": "a"}, format="json").status_code == 404
    assert api.delete(f"{foreign}{comment}/").status_code == 404
    assert api.delete(f"{board}{near.pk}/comments/{comment}/").status_code == 404
    assert WorkComment.objects.count() == 1


def test_comments_are_only_for_who_signed_in(project, board) -> None:
    url = f"{board}{project.work_items.create(title='Export').pk}/comments/"
    assert APIClient().get(url).status_code == 403
    assert APIClient().post(url, {"body": "a"}, format="json").status_code == 403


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
    made = api.post(board, body, format="json")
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


# --- the column of a line of `tasks.md` ------------------------------------------------------
@pytest.mark.parametrize(
    ("line", "decided", "facts", "column"),
    [
        ("- [ ] T001 a", None, {}, "backlog"),
        ("- [x] T001 a", None, {}, "done"),
        ("- [ ] T001 a", "todo", {}, "todo"),
        ("- [ ] T001 a", "doing", {}, "doing"),
        ("- [ ] T001 a", "done", {}, "todo"),
        ("- [x] T001 a", "todo", {}, "review"),
        ("- [x] T001 a", "doing", {}, "review"),
        ("- [x] T001 a", "done", {}, "done"),
        ("- [ ] T001 a", "todo", {"held": True}, "doing"),
        ("- [x] T001 a", "done", {"held": True}, "doing"),
        ("- [ ] T001 a", "todo", {"twice": True, "held": True}, "blocked"),
        ("- [x] T001 a", "done", {"twice": True}, "blocked"),
        ("- [ ] T001 a", None, {"twice": True}, "backlog"),
    ],
)
def test_the_column_of_an_item(line, decided, facts, column) -> None:
    [group] = backlog.read(line)
    assert cards.column(group.items[0], decided, **facts) == column


@pytest.mark.parametrize(
    ("decided", "facts", "column"),
    [
        (None, {}, "backlog"),
        ("todo", {}, "blocked"),
        ("doing", {}, "blocked"),
        ("todo", {"held": True}, "doing"),
    ],
)
def test_the_column_of_an_item_that_waits(decided, facts, column) -> None:
    [group] = backlog.read("- [ ] T001 a\n- [ ] T002 b, after T001")
    assert cards.column(group.items[1], decided, **facts) == column
