"""The end of an item: its agent says it is done, and Banco checks the evidence it has seen.

An item that was closed and is undone starts again from the beginning.
"""

from collections import defaultdict
from pathlib import Path

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Evidence, Message, Task, WorkItem
from workbench.services import backlog, board, git
from workbench.services.backlog import Change, Epic
from workbench.services.runtime import hub


def finish(task: Task) -> str:
    """The item in hand is to be reviewed. What the agent reads when it is not so says why."""
    card = WorkItem.objects.filter(workers=task).first()
    if not card:
        raise WorkbenchError("No item is in your hands: the user has moved it or removed it.")
    _check_proof(task, card)
    if card.epic:
        _tick(task, card)
        Task.objects.filter(pk=task.pk).update(doing=None)
        hub.publish(board.CHANGED)
    else:
        board.change(card, {"state": WorkItem.State.REVIEW})
    return "The item is to be reviewed by the user, who closes it. Do not start another one."


def _check_proof(task: Task, card: WorkItem) -> None:
    """The last command of this item, in this copy, has passed on the code as it is now."""
    last = task.evidence.filter(item=card, kind=Evidence.Kind.COMMAND).last()
    if not last:
        raise WorkbenchError("Run record_command first, with the tests that prove this item.")
    if not last.passed:
        raise WorkbenchError(
            "The last command of this item failed. Fix the work, then run record_command again."
        )
    changed = git.git(task.worktree, "diff", "--name-only", "-z", last.tree, git.snapshot(task))
    files = [name for name in changed.split("\0") if name and name != f"{card.epic}/tasks.md"]
    if files:
        raise WorkbenchError(
            "These files have changed after the last command, run record_command again: "
            + ", ".join(files[:20])
        )


def _tick(task: Task, card: WorkItem) -> None:
    epic = Epic(card.epic, Path(task.worktree), task)
    line = board.line_of(backlog.flat(backlog.content(epic)), card.key)
    done = Change("tick", line.line, line.raw, state=WorkItem.State.DONE)
    backlog.save(task, card.epic, *backlog.changed(task, card.epic, done))


def reopen(task: Task) -> None:
    """Before a turn, open the closed items whose box is empty again in this copy.

    Otherwise, ticked by the agent once more, they would be closed without anybody looking.
    """
    closed: dict[str, list[WorkItem]] = defaultdict(list)
    cards = task.project.work_items.filter(state=WorkItem.State.DONE).exclude(epic="")
    for card in cards.select_related("project", "task"):
        closed[card.epic].append(card)
    undone: list[int] = []
    for path, group in closed.items():
        try:
            undone += _undone(Epic(path, Path(task.worktree), task), group)
        except WorkbenchError as error:
            message = _("{file} cannot be read, and its closed items stay so: {error}")
            Message.objects.create(
                task=task,
                role=Message.Role.SYSTEM,
                author="Banco",
                text=message.format(file=f"{path}/tasks.md", error=error),
            )
    if undone:
        WorkItem.objects.filter(pk__in=undone).update(state=WorkItem.State.TODO)
        hub.publish(board.CHANGED)


def _undone(epic: Epic, cards: list[WorkItem]) -> list[int]:
    if backlog.in_conflict(epic):
        return []
    to_do = {item.text for item in backlog.flat(backlog.content(epic)) if not item.done}
    found = [card for card in cards if card.key in to_do]
    tips = backlog.tips(cards[0].project) if found else {}
    return [card.pk for card in found if board.counts(card, card.task, epic, tips)]
