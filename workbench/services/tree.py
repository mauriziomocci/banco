"""The tree of the conversations: where a task comes from, and what may be put away."""

from __future__ import annotations

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Approval, Project, Task


def check_origin(origin: Task | None, project: Project) -> None:
    if origin and origin.project_id != project.pk:
        raise WorkbenchError(_("A task and the one it comes from are in the same project."))


def check_put_away(task: Task) -> None:
    """Nothing that works or waits for the user may leave the sight."""
    if task.in_place:
        raise WorkbenchError(_("The project folder is not a task to put away."))
    if task.is_busy:
        raise WorkbenchError(_("The model is working: wait or stop it."))
    if task.approvals.filter(status=Approval.Status.PENDING).exists():
        raise WorkbenchError(_("This task waits for your answer."))


def close_gap(task: Task) -> None:
    """Before a task is deleted: what came from it goes up one level."""
    task.children.update(parent=task.parent_id)
