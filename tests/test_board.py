"""The board of a project: its items, its comments, and what they are linked to."""

from pathlib import Path
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework.test import APIClient

from workbench.models import Evidence, Project, WorkComment, WorkItem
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
