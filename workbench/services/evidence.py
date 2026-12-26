"""Evidence: what Banco itself saw run, not what an agent says about it."""

from typing import Any

from workbench.errors import WorkbenchError
from workbench.models import Evidence, Task
from workbench.services import git
from workbench.services.runtime import hub

LIMIT = 200_000
MAX_ITEMS = 200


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
        raise WorkbenchError("Tipo di prova sconosciuto.")
    if task.evidence.count() >= MAX_ITEMS:
        raise WorkbenchError("Troppe prove per questo task: eliminane qualcuna.")
    item = Evidence.objects.create(
        task=task,
        kind=kind,
        title=title.strip()[:200] or Evidence.Kind(kind).label,
        text=text[:LIMIT],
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


WORDS = {
    "en": {
        True: "passed",
        False: "failed",
        None: "recorded",
        "before": " (before the change)",
        "between": " (on an earlier version)",
    },
    "it": {
        True: "superata",
        False: "fallita",
        None: "registrata",
        "before": " (prima della modifica)",
        "between": " (su una versione precedente)",
    },
}


def summary(task: Task, language: str) -> str:
    """Markdown lines for a merge request or a ticket."""
    words = WORDS[language]
    return "\n".join(
        f"- {item['title']}: {words[item['passed']]}{words.get(item['moment'], '')}"
        for item in listing(task)
    )
