"""The board of a project: the items the user keeps in Banco, and what people say about them.

The lines of `tasks.md` are read and written in `backlog.py`.
"""

from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Count, QuerySet
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Project, Task, WorkComment, WorkItem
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


def comment(item: WorkItem, author: AbstractBaseUser, body: str) -> WorkComment:
    made = item.comments.create(author=author, body=body)
    hub.publish(CHANGED)
    return made


def delete_comment(comment: WorkComment, user: AbstractBaseUser) -> None:
    if comment.author_id != user.pk:
        raise WorkbenchError(_("Only who wrote a comment can delete it."))
    comment.delete()
    hub.publish(CHANGED)
