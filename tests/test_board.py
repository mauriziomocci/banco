"""The board of a project: its items, its comments, and what they are linked to."""

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction

from workbench.models import Evidence, Project, WorkComment, WorkItem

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
