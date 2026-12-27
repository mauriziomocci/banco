"""The board of a project: the items the user keeps in Banco, and what people say about them.

The lines of `tasks.md` are read and written in `backlog.py`.
"""

from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Count, QuerySet
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Project, Task, WorkComment, WorkItem
from workbench.services import backlog
from workbench.services.backlog import Epic, Group, Item
from workbench.services.runtime import hub

# The board is read again on the same event as the conversations: its columns depend on both.
CHANGED = {"type": "tasks"}


def items(project: Project) -> QuerySet[WorkItem]:
    counted = project.work_items.annotate(comment_count=Count("comments"))
    return counted.select_related("author")


def add(project: Project, author: AbstractBaseUser, values: dict[str, Any]) -> WorkItem:
    """A new item by hand. `WorkItem.Meta.ordering` puts it before the ones that were there."""
    return change(WorkItem(project=project, author=author), values)


def change(item: WorkItem, values: dict[str, Any]) -> WorkItem:
    """Write these values and no other: an agent may be changing the state in the meantime."""
    fields = {name: value for name, value in values.items() if name != "after"}
    for name, value in fields.items():
        setattr(item, name, value)
    with transaction.atomic():
        item.save(update_fields=[*fields, "updated_at"] if item.pk else None)
        if {"state", "task"} & fields.keys():
            _hand_over(item)
        if "after" in values and values["after"] != item:
            _place(item, values["after"])
    hub.publish(CHANGED)
    return item


def _hand_over(item: WorkItem) -> None:
    """In progress, an item is in the hands of its conversation. Otherwise of nobody."""
    item.workers.update(doing=None)
    if item.state != WorkItem.State.DOING or not item.task_id:
        return
    task = Task.objects.get(pk=item.task_id)
    if task.doing_id and task.is_busy:
        message = _("The agent of “{task}” is working on another item.")
        raise WorkbenchError(message.format(task=task))
    Task.objects.filter(pk=task.pk).update(doing=item)


def _place(item: WorkItem, after: WorkItem | None) -> None:
    """Number the items of the project again, with this one under the other or before all."""
    rows = list(item.project.work_items.exclude(pk=item.pk))
    rows.insert(rows.index(after) + 1 if after else 0, item)
    for position, row in enumerate(rows):
        row.position = position
    WorkItem.objects.bulk_update(rows, ["position"])


def delete(item: WorkItem) -> None:
    item.delete()
    hub.publish(CHANGED)


# --- the lines of `tasks.md` -----------------------------------------------------------------
def column(item: Item, decided: str | None, *, held: bool = False, twice: bool = False) -> str:
    """Where a line of one copy stands. `decided` is what the user said there, None off the board.

    A done line goes to «done» only when the user closed it: the box says what the agent did.
    """
    state = WorkItem.State
    if decided is None:
        return state.DONE if item.done else state.BACKLOG
    if twice:
        return state.BLOCKED
    if held:
        return state.DOING
    if item.done:
        return state.DONE if decided == state.DONE else state.REVIEW
    if item.waits:
        return state.BLOCKED
    return state.DOING if decided == state.DOING else state.TODO


def placed(
    epic: Epic, groups: list[Group], cards: dict[str, WorkItem]
) -> Iterator[tuple[Item, WorkItem | None, str]]:
    """The items of one copy of an epic, with their card and their column there."""
    items = [item for group in groups for item in group.items]
    times = Counter(item.text for item in items)
    homes = {_home(card) for card in cards.values()} - {epic.root}
    parted = {home: backlog.done_when_parted(epic, home) for home in homes}
    for item in items:
        card = cards.get(item.text)
        if card is None:
            yield item, None, column(item, None)
            continue
        # What was decided in another copy counts here only if git says that work is here too.
        counts = _home(card) == epic.root or card.key in parted[_home(card)]
        held = bool(epic.task and epic.task.doing_id == card.pk)
        decided = card.state if counts else WorkItem.State.TODO
        yield item, card, column(item, decided, held=held, twice=times[item.text] > 1)


def _home(card: WorkItem) -> Path:
    """The copy where the user decided about this card."""
    return Path(card.task.worktree if card.task else card.project.path)


# --- comments --------------------------------------------------------------------------------
def comment(item: WorkItem, author: AbstractBaseUser, body: str) -> WorkComment:
    made = item.comments.create(author=author, body=body)
    hub.publish(CHANGED)
    return made


def delete_comment(comment: WorkComment, user: AbstractBaseUser) -> None:
    if comment.author_id != user.pk:
        raise WorkbenchError(_("Only who wrote a comment can delete it."))
    comment.delete()
    hub.publish(CHANGED)
