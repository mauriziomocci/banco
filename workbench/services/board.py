"""The board of a project: the items the user keeps in Banco."""

from typing import Any

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Count, QuerySet
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import CheckRun, Project, Task, WorkItem
from workbench.services.runtime import hub

# The board is read again on the same event as the conversations: its columns depend on both.
CHANGED = {"type": "tasks"}


def items(project: Project) -> QuerySet[WorkItem]:
    counted = project.work_items.annotate(comment_count=Count("comments"))
    # Counting drops the order of the model.
    return counted.select_related("author").order_by(*WorkItem._meta.ordering)


def add(project: Project, author: AbstractBaseUser, values: dict[str, Any]) -> WorkItem:
    """A new item by hand. `WorkItem.Meta.ordering` puts it before the ones that were there."""
    return change(WorkItem(project=project, author=author), values)


def change(item: WorkItem, values: dict[str, Any]) -> WorkItem:
    """Write what these values change and no other: an agent may be changing the state in the
    meantime, and who sends the whole item back does not mean to undo it."""
    fields = {
        name: value
        for name, value in values.items()
        if name != "after" and value != getattr(item, name)
    }
    if {"epic", "key"} & fields.keys():
        raise WorkbenchError(_("An item written by hand is not in a specification."))
    for name, value in fields.items():
        setattr(item, name, value)
    with transaction.atomic():
        if fields.get("task") and not item.project.tasks.filter(pk=item.task_id).exists():
            raise WorkbenchError(_("This conversation is no longer in the project."))
        try:
            item.save(update_fields=[*fields, "updated_at"] if item.pk else None)
        except WorkItem.NotUpdated:
            raise _gone() from None
        if {"state", "task"} & fields.keys():
            # The one not written here may have changed since this item was read.
            item.refresh_from_db(fields=["state", "task"])
            _hand_over(item)
        if "after" in values and values["after"] != item:
            _place(item, values["after"])
    hub.publish(CHANGED)
    return item


def _hand_over(item: WorkItem) -> None:
    """The item that goes in progress goes in the hands of its conversation, which holds one:
    the last. In any other state it is in the hands of nobody."""
    holder = item.task_id if item.state == WorkItem.State.DOING else None
    _let_go(item.workers.exclude(pk=holder))
    if not holder:
        return
    task = Task.objects.get(pk=holder)
    if task.doing_id not in (None, item.pk):
        _wait_for(task, _("The agent of “{task}” is working on another item."))
    Task.objects.filter(pk=task.pk).update(doing=item)


def _let_go(workers: QuerySet[Task]) -> None:
    """Empty their hands. At work, a conversation with nothing in its hands takes any item: it
    would leave this one for another in two steps."""
    message = _("The agent of “{task}” is working on this item. Wait for it to finish, or stop it.")
    for task in workers.select_related("lead"):
        _wait_for(task, message)
    workers.update(doing=None)


def _wait_for(task: Task, message: str) -> None:
    if task.is_busy:
        raise WorkbenchError(message.format(task=task))
    # Its checks are part of its work: until they end no message goes, and the item stays.
    if task.check_runs.filter(status=CheckRun.Status.RUNNING).exists():
        raise WorkbenchError(_("Wait for the running checks to finish."))


def _gone() -> WorkbenchError:
    return WorkbenchError(_("This item is no longer on the board."))


def _place(item: WorkItem, after: WorkItem | None) -> None:
    """Number the items of the project again, with this one under the other or before all."""
    rows = list(item.project.work_items.exclude(pk=item.pk))
    if after and after not in rows:
        raise _gone()
    rows.insert(rows.index(after) + 1 if after else 0, item)
    for position, row in enumerate(rows):
        row.position = position
    WorkItem.objects.bulk_update(rows, ["position"])


def delete(item: WorkItem) -> None:
    with transaction.atomic():
        _let_go(item.workers.all())
        item.delete()
    hub.publish(CHANGED)
