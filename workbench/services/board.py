"""The board of a project: the items the user keeps in Banco, and what people say about them.

The lines of `tasks.md` are read and written in `backlog.py`.
"""

from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

from django.contrib.auth.models import AbstractBaseUser
from django.db import transaction
from django.db.models import Count, Prefetch, QuerySet
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Evidence, Project, Task, WorkComment, WorkItem
from workbench.services import backlog, speckit
from workbench.services.backlog import Change, Epic, Group, Item
from workbench.services.runtime import hub

# The board is read again on the same event as the conversations: its columns depend on both.
CHANGED = {"type": "tasks"}
MAX_KEY = 500


def items(project: Project) -> QuerySet[WorkItem]:
    counted = project.work_items.annotate(comment_count=Count("comments"))
    # Counting drops the order of the model.
    return counted.select_related("author").order_by(*WorkItem._meta.ordering)


def add(project: Project, author: AbstractBaseUser, values: dict[str, Any]) -> WorkItem:
    """A new item by hand. `WorkItem.Meta.ordering` puts it before the ones that were there."""
    return change(WorkItem(project=project, author=author), values)


def change(item: WorkItem, values: dict[str, Any]) -> WorkItem:
    """Write these values and no other: an agent may be changing the state in the meantime."""
    if item.epic:
        values = _allowed(item, values)
    elif "key" in values:
        raise WorkbenchError(_("An item written by hand is not in a specification."))
    return _apply(item, values)


def _apply(item: WorkItem, values: dict[str, Any]) -> WorkItem:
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
    """In progress, an item is in the hands of its conversation. Otherwise of nobody.

    An item of an epic is only taken away, in that copy: its agent takes it with a message.
    """
    if item.epic:
        item.workers.filter(pk=item.task_id).update(doing=None)
        return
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
    if item.epic:
        _check_accepted(item)
    item.delete()
    hub.publish(CHANGED)


# --- the lines of `tasks.md` -----------------------------------------------------------------
def column(item: Item, decided: str | None, *, held: bool = False, twice: bool = False) -> str:
    """Where a line of one copy stands. `decided` is what the user said there, None off the board.

    A done line goes to `done` only when the user closed it: the box says what the agent did.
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


class Placed(NamedTuple):
    item: Item
    card: WorkItem | None
    column: str
    evidence: list[Evidence]


def counts(card: WorkItem, task: Task | None, epic: Epic, tips: dict[Path, str]) -> bool:
    """Whether what was done to this card in the copy of the task is in this copy too."""
    root = epic.root.resolve()
    home = Path(task.worktree if task else card.project.path).resolve()
    if home == root:
        return True
    # A copy that git no longer knows has no commit, and nothing in common with the others.
    pair = sorted((tips.get(root, ""), tips.get(home, "")))
    return card.key in backlog.done_when_parted(card.project.path, epic.path, *pair)


def placed(
    epic: Epic, groups: list[Group], cards: dict[str, WorkItem], tips: dict[Path, str]
) -> Iterator[Placed]:
    """The items of one copy of an epic, with their card, their column and their evidence there.

    What was done in another copy counts here only if git says that work is here too.
    """
    items = [item for group in groups for item in group.items]
    times = Counter(item.text for item in items)
    for item in items:
        card = cards.get(item.text)
        if card is None:
            yield Placed(item, None, column(item, None), [])
            continue
        held = bool(epic.task and epic.task.doing_id == card.pk)
        decided = card.state if counts(card, card.task, epic, tips) else WorkItem.State.TODO
        where = column(item, decided, held=held, twice=times[item.text] > 1)
        proofs = [it for it in card.evidence.all() if counts(card, it.task, epic, tips)]
        yield Placed(item, card, where, proofs)


# --- the cards on those lines ----------------------------------------------------------------
def bring(
    project: Project, author: AbstractBaseUser, path: str, keys: list[str], task: Task | None
) -> list[int]:
    """Put these items of an epic on the board, all or none. The ones already there stay."""
    epic = _copy(project, path, task)
    check_free(epic)
    items = _items(epic)
    lines = {key: _find(items, key) for key in keys}
    with transaction.atomic():
        there = project.work_items.filter(epic=path, key__in=keys)
        found = dict(there.values_list("key", "pk"))
        # The last one written is the first of the board: they keep the order of the file.
        for key in reversed([key for key in lines if key not in found]):
            found[key] = _new_card(project, author, epic, lines[key]).pk
    hub.publish(CHANGED)
    return list(found.values())


def _new_card(project: Project, author: AbstractBaseUser, epic: Epic, item: Item) -> WorkItem:
    return project.work_items.create(
        epic=epic.path,
        key=item.text,
        number=item.id,
        state=WorkItem.State.TODO,
        task=epic.task,
        author=author,
    )


def _allowed(card: WorkItem, values: dict[str, Any]) -> dict[str, Any]:
    """What the user may change of an item whose text, box and priority are in the file."""
    if {"title", "description", "priority"} & values.keys():
        raise WorkbenchError(_("This text is in the specification: change it there."))
    if "key" in values:
        values = values | {"number": _free_line(card, values["key"]).id}
    if "state" in values:
        epic = _copy(card.project, card.epic, values["task"])
        check_free(epic)
        _check_column(_find(_items(epic), card.key), values["state"])
        values = values | {"task": epic.task}
    return values


def _check_column(item: Item, column: str) -> None:
    state = WorkItem.State
    if column not in {state.TODO, state.DOING, state.DONE}:
        raise WorkbenchError(_("An item goes to this column by itself, when its work does."))
    if item.done != (column == state.DONE):
        message = _("The file has changed in the meantime: reopen it before saving.")
        raise WorkbenchError(message)
    _check_waits(item)


def _check_waits(item: Item) -> None:
    if item.waits:
        message = _("{item} waits for {others}.")
        raise WorkbenchError(message.format(item=item.id, others=", ".join(item.waits)))


def _free_line(card: WorkItem, key: str) -> Item:
    """The line a detached card goes to: no other card has it, and it is only one."""
    epics = [epic for epic in backlog.epics(card.project) if epic.path == card.epic]
    copies = [_items(epic) for epic in epics]
    if any(item.text == card.key for items in copies for item in items):
        raise WorkbenchError(_("This item still has its line."))
    if card.project.work_items.filter(epic=card.epic, key=key).exists():
        raise WorkbenchError(_("Another item of the board has this text already."))
    having = (items for items in copies if any(item.text == key for item in items))
    return _find(next(having, []), key)


def _check_accepted(card: WorkItem) -> None:
    """Without its card, a line with its box ticked would be among the finished ones."""
    epics = [epic for epic in backlog.epics(card.project) if epic.path == card.epic]
    if not epics:
        raise WorkbenchError(_("This specification is gone."))
    state, tips = WorkItem.State, backlog.tips(card.project)
    for epic in epics:
        for it in placed(epic, backlog.content(epic), {card.key: card}, tips):
            waiting = it.item.done and it.column != state.DONE
            if waiting or it.column == state.DOING:
                message = _(
                    "This item is in progress, or is still to be reviewed: finish that first."
                )
                raise WorkbenchError(message)


def _items(epic: Epic) -> list[Item]:
    return _flat(backlog.content(epic))


def _flat(groups: list[Group]) -> list[Item]:
    return [item for group in groups for item in group.items]


def _copy(project: Project, path: str, task: Task | None) -> Epic:
    """The epic in the copy the user was reading: without a task it is the project folder."""
    root = Path(task.worktree if task else project.path)
    for epic in backlog.epics(project):
        if (epic.path, epic.root) == (path, root):
            return epic
    raise WorkbenchError(_("This specification is gone."))


def check_free(epic: Epic) -> None:
    if epic.task and epic.task.is_busy:
        message = _(
            "The agent is working on this epic. Wait until it finishes, or stop it from the "
            "conversation."
        )
        raise WorkbenchError(message)


def _find(items: list[Item], key: str) -> Item:
    """The only line with this text: a card is tied to it, and never to the number."""
    if not key:
        raise WorkbenchError(_("Write the text of the item."))
    if len(key) > MAX_KEY:
        message = _("On the board the text of an item can have {count} characters at most.")
        raise WorkbenchError(message.format(count=MAX_KEY))
    return _only(items, key)


def _only(items: list[Item], key: str) -> Item:
    found = [item for item in items if item.text == key]
    if not found:
        message = _("“{text}” is not in the specification any more.")
        raise WorkbenchError(message.format(text=key))
    if len(found) > 1:
        numbers = ", ".join(item.id for item in found)
        message = _("{items} have the same text: change one of them.")
        raise WorkbenchError(message.format(items=numbers))
    return found[0]


# --- the lines themselves --------------------------------------------------------------------
def write(task: Task, path: str, change: Change) -> None:
    """Change one item in the tasks.md of this copy, then its card.

    If the second fails, the file says less than what was asked and never more: a ticked item
    is to be reviewed.
    """
    epic = Epic(path, Path(task.worktree), task)
    check_free(epic)
    before, after = backlog.changed(task, path, change)
    was, now = _flat(backlog.read(before)), _flat(backlog.read(after))
    if change.action == "tick":
        card = _ticked(epic, now, change.line)
        values = {"state": change.state, "task": task}
    else:
        card, key = _follow(epic, was, now)
        values = {"key": key}
    if before != after:
        backlog.save(task, path, before, after)
    if card:
        _apply(card, values)
    elif before != after:
        hub.publish(CHANGED)


def _ticked(epic: Epic, now: list[Item], line: int) -> WorkItem | None:
    """The card of this line. Of two equal lines nobody knows which one it is."""
    [text] = [item.text for item in now if item.line == line]
    card = epic.task.project.work_items.filter(epic=epic.path, key=text).first()
    if card:
        _only(now, text)
    return card


def _follow(epic: Epic, was: list[Item], now: list[Item]) -> tuple[WorkItem | None, str]:
    """The card whose line has a new text, and that text, which no other item may have."""
    old, new = (Counter(item.text for item in items) for items in (was, now))
    added, lost = new - old, [text for text in old if text not in new]
    if not added:
        return None, ""
    [text] = added
    _only(now, text)
    cards = epic.task.project.work_items.filter(epic=epic.path)
    if cards.filter(key=text).exists():
        raise WorkbenchError(_("Another item of the board has this text already."))
    card = cards.filter(key__in=lost).first()
    if card:
        _find(now, text)
        _check_alone(epic, card)
    return card, text


def _check_alone(epic: Epic, card: WorkItem) -> None:
    """The card has one text for all the copies: a new one would leave the others without it."""
    for other in backlog.epics(card.project):
        elsewhere = other.path == epic.path and other.root != epic.root
        if elsewhere and any(item.text == card.key for item in _items(other)):
            if not other.task or other.task.in_place:
                message = _(
                    "The project folder has this item too: bring the two copies together first."
                )
            else:
                message = _("“{task}” has this item too: bring the two copies together first.")
            raise WorkbenchError(message.format(task=other.task))


# --- an item for the agent -------------------------------------------------------------------
TAKEN = """\
Do only {item} of {path}/tasks.md: {text}
Read the rest of that file to understand the item, and leave the other items to their turn. \
Do not change tasks.md, whatever the step below says: Banco ticks the item.
"""


def take(task: Task, author: AbstractBaseUser, path: str, change: Change) -> tuple[str, str]:
    """Put an item in the hands of this conversation. What its agent receives, and what is shown.

    Whoever calls has checked that the agent is free.
    """
    if task.lead_id:
        message = _("The agent of “{task}” works here: write to that one.")
        raise WorkbenchError(message.format(task=task.lead))
    epic = Epic(path, Path(task.worktree), task)
    items = _flat(backlog.read(backlog.as_read(task, path, change)))
    item = next((item for item in items if item.line == change.line), None)
    if not item:
        raise WorkbenchError(_("Unknown action."))
    _find(items, item.text)
    _check_waits(item)
    speckit.choose(task, path)
    steps, shown = speckit.prompt(task, "implement", f"{item.id} {item.text}")
    card = task.project.work_items.filter(epic=path, key=item.text).first()
    card = card or _new_card(task.project, author, epic, item)
    tips = backlog.tips(task.project)
    if card.state == WorkItem.State.DONE and counts(card, card.task, epic, tips):
        # Done again, it is to be reviewed again.
        WorkItem.objects.filter(pk=card.pk).update(state=WorkItem.State.TODO)
    Task.objects.filter(pk=task.pk).update(doing=card)
    hub.publish(CHANGED)
    return f"{TAKEN.format(item=item.id, path=path, text=item.text)}\n{steps}", shown


# --- the whole board -------------------------------------------------------------------------
def overview(project: Project) -> tuple[list[tuple[WorkItem, dict[str, Any]]], list[dict]]:
    """The cards, each with what it takes from its file, and the epics. Nothing is written."""
    cards = _cards(project)
    of_epic: dict[str, dict[str, WorkItem]] = defaultdict(dict)
    for card in cards:
        of_epic[card.epic][card.key] = card
    tips = backlog.tips(project)
    epics = [_epic(epic, of_epic[epic.path], tips) for epic in backlog.epics(project)]
    faces = _faces(epics)
    readable = {epic["path"] for epic in epics} - {epic["path"] for epic in epics if epic["error"]}
    shown = []
    for card in cards:
        if card.pk in faces or not card.epic:
            shown.append((card, faces.get(card.pk, {})))
        elif card.epic in readable:
            shown.append((card, _detached(card)))
    return shown, epics


def read(task: Task, path: str) -> dict[str, Any]:
    """One epic in the copy of this conversation, as the board shows it."""
    cards = {card.key: card for card in _cards(task.project).filter(epic=path)}
    return _epic(Epic(path, Path(task.worktree), task), cards, backlog.tips(task.project))


def _cards(project: Project) -> QuerySet[WorkItem]:
    # The images and the output of the evidence stay in the database.
    proofs = Evidence.objects.select_related("task")
    proofs = proofs.only("kind", "passed", "item", "task__worktree")
    cards = items(project).select_related("author", "task")
    return cards.prefetch_related(Prefetch("evidence", proofs))


def _epic(epic: Epic, cards: dict[str, WorkItem], tips: dict[Path, str]) -> dict[str, Any]:
    task = epic.task
    row = {
        "path": epic.path,
        "title": backlog.title(epic),
        "task": task and task.pk,
        "copy": task.title if task and not task.in_place else "",
        "busy": bool(task and task.is_busy),
        "conflict": backlog.in_conflict(epic),
        "error": "",
        "groups": [],
    }
    try:
        groups = backlog.content(epic)
    except WorkbenchError as error:
        return row | {"error": str(error), "state": WorkItem.State.BLOCKED}
    lines = {it.item.line: _line(it) for it in placed(epic, groups, cards, tips)}
    row["groups"] = [
        {
            "line": group.line,
            "title": group.title,
            "story": group.story,
            "priority": group.priority,
            "items": [lines[item.line] for item in group.items],
        }
        for group in groups
    ]
    return row | {"state": _state(list(lines.values()))}


def _state(lines: list[dict[str, Any]]) -> str | None:
    """The column of the epic as one card, or None once the board shows its items instead."""
    state = WorkItem.State
    if any(line["card"] and line["state"] != state.DONE for line in lines):
        return None
    if not any(line["done"] for line in lines):
        return state.BACKLOG
    return state.DONE if all(line["done"] for line in lines) else state.TODO


def _line(it: Placed) -> dict[str, Any]:
    commands = [proof for proof in it.evidence if proof.kind == Evidence.Kind.COMMAND]
    return {
        "line": it.item.line,
        "raw": it.item.raw,
        "number": it.item.id,
        "title": it.item.text,
        "details": it.item.details,
        "state": it.column,
        "done": it.item.done,
        "proven": bool(commands and commands[-1].passed),
        "evidence": [proof.pk for proof in it.evidence],
        "waits": it.item.waits,
        "card": it.card and it.card.pk,
    }


def _faces(epics: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """What a card takes from its line. Its column is in the line: there is one for each copy."""
    faces: dict[int, dict[str, Any]] = {}
    for epic in epics:
        for group in epic["groups"]:
            for line in group["items"]:
                face = {
                    "number": line["number"],
                    "title": line["title"],
                    "description": line["details"],
                    "priority": group["priority"],
                    "state": None,
                }
                faces.setdefault(line["card"], face)
    return faces


def _detached(card: WorkItem) -> dict[str, Any]:
    """A card whose text is in no copy any more: it waits for the user to say what it was."""
    state = WorkItem.State
    column = state.DONE if card.state == state.DONE else state.BLOCKED
    return {"title": card.key, "state": column, "attached": False}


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
