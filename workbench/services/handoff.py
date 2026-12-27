"""The summary of a conversation, for a model that does not remember it.

Banco writes it from what it saved, without asking a model: it costs nothing, and it says only
what really happened.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import CheckRun, Message, Provider, Task
from workbench.services import evidence, git
from workbench.services.agent_tools import clip
from workbench.services.engines.base import (
    CHARS_PER_TOKEN,
    HANDOFF,
    HANDOFF_SHARE,
    PLANNING,
    RESTORED,
)

MAX_MESSAGE = 8_000
MAX_FOR_CLAUDE = 60_000
# What `clip` writes in the place of the text it takes away.
MARKER = 60
RESUME = (
    "The previous turn was interrupted because the machine or the server stopped. Check the "
    "current state of the files, then finish this request:\n\n{prompt}"
)
RESUMED = RESUME.split("{prompt}", 1)[0]
ROW = re.compile(r"\A[^\n]+\n\n(`{3,})handoff\n(.*)\n\1\Z", re.DOTALL)


def fenced(text: str, kind: str = "") -> str:
    """A block of code that holds other blocks of code."""
    fence = "`" * max(3, 1 + max(map(len, re.findall("`+", text)), default=0))
    return f"{fence}{kind}\n{text}\n{fence}"


def row(sentence: str, text: str) -> str:
    """The message of the conversation that shows a summary, exactly as the model receives it."""
    return f"{sentence}\n\n{fenced(text, 'handoff')}"


def read(message: Message) -> str:
    """The summary that a message shows, or nothing."""
    ours = message.role == Message.Role.SYSTEM and message.author == "Banco"
    match = ROW.match(message.text) if ours else None
    return match[2] if match else ""


def pending(task: Task) -> Message | None:
    """The handoff that no agent has worked on yet, because its turn has not run or has died."""
    acted = task.messages.filter(role__in=[Message.Role.ASSISTANT, Message.Role.TOOL]).last()
    notes = task.messages.filter(role=Message.Role.SYSTEM, text__contains="handoff\n")
    if acted:
        notes = notes.filter(pk__gt=acted.pk)
    return next((note for note in notes.reverse() if read(note)), None)


def _bare(prompt: str) -> str:
    """Without what Banco puts in front of a request when its turn starts."""
    return prompt.removeprefix(f"{PLANNING}\n").removeprefix(f"{RESTORED}\n\n")


def request(prompt: str) -> str:
    """What the user wrote: a turn resumed after a shutdown says it again inside other words."""
    return _bare(prompt).removeprefix(RESUMED)


def asked(texts: Iterable[str]) -> int:
    """How many of these the user wrote, without those that a resumed turn says again."""
    return sum(not _bare(text).startswith(RESUMED) for text in texts)


def leave(
    task: Task,
    sentence: str,
    waiting: int,
    note: Message | None = None,
    kept: Sequence[dict[str, Any]] = (),
) -> Message | None:
    """Show in the conversation what the model receives, in the row that is already there."""
    text = write(task, _room(task.provider), waiting, kept)
    if not text:
        return None
    note = note or Message(task=task, role=Message.Role.SYSTEM, author="Banco")
    note.text = row(sentence, text)
    note.save()
    return note


def for_turn(task: Task, queue: list[str]) -> Message | None:
    """What this turn must hear first: the handoff nobody heard, or one for a lost memory.

    Written again at every attempt: a request that died in between is in no memory.
    """
    note = pending(task)
    memory = task.history if task.provider.keeps_history else task.session_id
    if note and task.provider.keeps_history and memory and memory[0].get(HANDOFF) != note.pk:
        return None  # the notice of a cut: the whole history is still here
    if note is None and memory:
        return None
    sentence = note.text.split("\n", 1)[0] if note else _forgotten()
    # A resumed request that never reached the memory is still to be done, not one of the past.
    known = {request(item["content"]) for item in task.history if item["role"] == "user"}
    resumed = not asked(queue[:1]) and request(queue[0]) not in known
    return leave(task, sentence, asked(queue) + resumed, note, task.history)


def lost(task_id: int) -> str:
    """Claude Code refused the session of the turn that is starting."""
    Task.objects.filter(pk=task_id).update(session_id="")
    task = Task.objects.select_related("provider").get(pk=task_id)
    # Already in front of the message.
    note = None if pending(task) else leave(task, _forgotten(), asked(task.queue) + 1)
    return read(note) if note else ""


def compacted(task_id: int) -> None:
    """The turn is over, and the next one also receives what Claude Code may have left out."""
    if task := Task.objects.select_related("provider").filter(pk=task_id).first():
        sentence = _(
            "The conversation was long and Claude Code summarized it to make room. The model also "
            "gets this handoff."
        )
        leave(task, sentence, asked(task.queue), pending(task))


def cut(task_id: int, kept: list[dict[str, Any]]) -> str:
    """The model still gets what is `kept`: here is the rest. One row for all cuts."""
    task = Task.objects.select_related("provider").get(pk=task_id)
    start = next((item[HANDOFF] for item in task.history if HANDOFF in item), 0)
    rows = task.messages.filter(role=Message.Role.SYSTEM, pk__gt=start)
    sentence = _(
        "The conversation is long: the model gets the recent part in full and the rest in this "
        "handoff, which Banco keeps up to date."
    )
    known = next((item for item in rows.reverse() if read(item)), None)
    note = leave(task, sentence, asked(task.queue), known, kept)
    return read(note) if note else ""


def new_connection(task: Task) -> None:
    """After the change, with the memory of the old one already gone."""
    sentence = _("From here {connection} answers. It starts from this handoff.")
    leave(task, sentence.format(connection=task.provider), asked(task.queue), pending(task))


def new_kind(provider: Provider) -> None:
    """The engines of the two kinds do not read each other's memory.

    Each conversation gets its handoff with the next message: here there may be hundreds.
    """
    provider.tasks.update(session_id="", history=[], model="", effort="")


def _forgotten() -> str:
    return _("The model does not remember this conversation. It starts from this handoff.")


def _room(provider: Provider) -> int:
    if provider.keeps_history:
        return int(provider.context_tokens * CHARS_PER_TOKEN * HANDOFF_SHARE)
    return MAX_FOR_CLAUDE


def write(task: Task, limit: int, waiting: int = 0, kept: Sequence[dict[str, Any]] = ()) -> str:
    """At most `limit` characters. The last `waiting` requests have not run, and the model still
    has what is `kept` of its history."""
    told = _conversation(task, waiting, kept)
    if not told:
        return ""
    opening = _(
        "Handoff of the conversation up to {when}, written by Banco for a model that does not "
        "remember it. The files may have changed since then: read them again."
    ).format(when=timezone.localtime().strftime("%Y-%m-%d %H:%M"))
    state = _state(task, limit // 3)
    parts = [_block(title, clip(text, min(MAX_MESSAGE, limit // 4))) for title, text in told]
    room = limit - len(opening) - len(state) - 2 * MARKER
    fitting: list[str] = []
    while parts and len(parts[-1]) + 2 <= room:
        room -= len(parts[-1]) + 2
        fitting.insert(0, parts.pop())
    left_out = _("Earlier messages left out: {count}.").format(count=len(parts)) if parts else ""
    return "\n\n".join(filter(None, [opening, left_out, *fitting, state]))


@dataclass
class _Stretch:
    """What happened from one request to the next."""

    request: Message | None = None
    events: list[Message] = field(default_factory=list)

    @property
    def answers(self) -> list[Message]:
        return [item for item in self.events if item.role == Message.Role.ASSISTANT]


def _still_known(kept: Sequence[dict[str, Any]]) -> tuple[int, list[str]]:
    """The requests in a history, and what was answered after the first of them."""
    requests, answers = 0, []
    for item in kept:
        text = item.get("content") or ""
        if item["role"] == "user" and HANDOFF not in item:
            requests += asked([text])
        elif item["role"] == "assistant" and requests and text:
            answers.append(text)
    return requests, answers


def _repeated(messages: list[Message], first: int, answers: list[str]) -> set[int]:
    """The answers after the request `first` that the model has in its history, from the last."""
    found = set()
    for item in reversed(messages):
        if item.pk <= first:
            break
        if item.role == Message.Role.ASSISTANT and not item.author and item.text in answers:
            answers = answers[: len(answers) - 1 - answers[::-1].index(item.text)]
            found.add(item.pk)
    return found


def _conversation(
    task: Task, waiting: int, kept: Sequence[dict[str, Any]]
) -> list[tuple[str, str]]:
    messages = list(task.messages.all())
    requests = [item.pk for item in messages if item.role == Message.Role.USER]
    count, answers = _still_known(kept)
    if len(requests) <= waiting + count:
        return []
    hidden = requests[len(requests) - waiting - count :]
    known = hidden[:count]
    repeated = _repeated(messages, known[0], answers) if known else set()
    stretches = [_Stretch()]
    for item in messages:
        if item.role == Message.Role.USER:
            stretches.append(_Stretch(item))
        elif _belongs(item):
            stretches[-1].events.append(item)
    parts: list[tuple[str, str]] = []
    late = False  # an answer to an earlier request may still come
    for index, stretch in enumerate(stretches):
        if stretch.request and stretch.request.pk in known and stretch.request.checkpoint:
            break  # the model still has it with all that followed
        # A request without a restore point was written while the agent worked on another one.
        late = late or bool(stretch.request and not stretch.request.checkpoint)
        if stretch.request and stretch.request.pk not in hidden:
            answered = any(item.answers for item in stretches[index + 1 :])
            parts += _request(stretch, late, answered)
        # The texts before the last one are steps, unless one of them closes another turn.
        steps = [] if late else stretch.answers[:-1]
        told = [item for item in stretch.events if item.pk not in repeated and item not in steps]
        parts += map(_event, told)
        late = bool(stretch.request) and not stretch.answers
    return parts


def _request(stretch: _Stretch, late: bool, answered_later: bool) -> list[tuple[str, str]]:
    parts = [(_("Request"), stretch.request.text)]
    if stretch.answers and late:
        parts.append(("Banco", _("The next answers may belong to more than one request.")))
    elif not stretch.answers and answered_later:
        parts.append((_("Answer"), _("No answer before the next request.")))
    elif not stretch.answers:
        parts.append((_("Answer"), _("No answer.")))
    return parts


def _event(item: Message) -> tuple[str, str]:
    return _("Answer") if item.role == Message.Role.ASSISTANT else "Banco", item.text


def _belongs(item: Message) -> bool:
    """The agent's own words and the notes of Banco, not its helpers, reviewers or summaries."""
    if item.role == Message.Role.ASSISTANT:
        return not item.author
    return item.role == Message.Role.SYSTEM and item.author == "Banco" and not read(item)


def _state(task: Task, limit: int) -> str:
    try:
        tree = git.snapshot(task)
        files = "\n".join(f"- {item['path']}: {item['status']}" for item in git.diff(task, tree))
        proof = evidence.summary(task)
    except (WorkbenchError, OSError):
        files, proof = _("The state of the files could not be read."), ""
    outcome = {CheckRun.Status.PASSED: _("passed"), CheckRun.Status.FAILED: _("failed")}
    runs = task.check_runs.filter(status__in=outcome)
    checks = "\n".join(f"- `{run.command}`: {outcome[run.status]}" for run in runs)
    parts = [
        (_("Changed files"), files),
        (_("Checks"), checks),
        (_("Evidence"), proof),
        (_("Plan"), task.plan),
    ]
    share = limit // len(parts) - MARKER
    return "\n\n".join(_block(title, clip(text, share)) for title, text in parts if text)


def _block(title: str, text: str) -> str:
    return f"**{title}**\n\n{text}"
