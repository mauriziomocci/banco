"""Evidence: what Banco itself saw run, not what an agent says about it."""

from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Evidence, Task
from workbench.services import git
from workbench.services.runtime import hub

LIMIT = 200_000
MAX_ITEMS = 200


def storable(value: Any) -> Any:
    """A text, or every text of a JSON value, that a database and a request can hold.

    Half an emoji can be in what a program or a model says. It becomes its escape, \\ud83d: a
    question mark would be something that nobody said.
    """
    if isinstance(value, str):
        return value.encode(errors="backslashreplace").decode()
    if isinstance(value, dict):
        return {storable(key): storable(item) for key, item in value.items()}
    return [storable(item) for item in value] if isinstance(value, list) else value


def record(
    task: Task,
    kind: str,
    title: str,
    text: str,
    *,
    passed: bool | None = None,
    image: bytes | None = None,
    author: str = "agent",
) -> Evidence:
    if kind not in Evidence.Kind.values:
        raise WorkbenchError(_("Unknown evidence type."))
    if task.evidence.count() >= MAX_ITEMS:
        raise WorkbenchError(_("Too much evidence for this task: delete some of it."))
    item = Evidence.objects.create(
        task=task,
        kind=kind,
        title=storable(title).strip()[:200] or Evidence.Kind(kind).label,
        text=storable(text)[:LIMIT],
        passed=passed,
        image=image,
        author=author,
        tree=git.snapshot(task),
    )
    hub.publish({"type": "evidence", "task": task.pk})
    return item


def listing(task: Task) -> list[dict[str, Any]]:
    """Every item says which code it refers to: before the changes, the current one, or between."""
    before = git.git(task.worktree, "rev-parse", f"{task.base_commit}^{{tree}}").strip()
    now = git.snapshot(task)
    rows = task.evidence.values(
        "id", "kind", "title", "text", "passed", "author", "tree", "created_at"
    )
    pictures = set(task.evidence.exclude(image=None).values_list("pk", flat=True))
    found = []
    for row in rows:
        tree = row.pop("tree")
        moment = "now" if tree == now else "before" if tree == before else "between"
        found.append(row | {"moment": moment, "image": row["id"] in pictures})
    return found


def summary(task: Task) -> str:
    """Markdown lines for a merge request or a ticket, in the active language."""
    outcome = {True: _("passed"), False: _("failed"), None: _("recorded")}
    moment = {"before": _(" (before the change)"), "between": _(" (on an earlier version)")}
    return "\n".join(
        f"- {item['title']}: {outcome[item['passed']]}{moment.get(item['moment'], '')}"
        for item in listing(task)
    )
