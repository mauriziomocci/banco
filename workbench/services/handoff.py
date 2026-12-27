"""The summary of a conversation, for a model that does not remember it.

Banco writes it from what it saved, without asking a model: it costs nothing, and it says only
what really happened.
"""

import re
from dataclasses import dataclass, field

from django.utils import timezone
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import CheckRun, Message, Task
from workbench.services import evidence, git
from workbench.services.agent_tools import clip

MAX_MESSAGE = 8_000
# What `clip` writes in the place of the text it takes away.
MARKER = 60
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
    match = ROW.match(message.text) if message.role == Message.Role.SYSTEM else None
    return match[2] if match else ""


def write(task: Task, limit: int, waiting: int = 0) -> str:
    """At most `limit` characters. The last `waiting` requests have not run yet: they stay out."""
    told = _conversation(task, waiting)
    if not told:
        return ""
    opening = _(
        "Handoff of the conversation up to {when}, written by Banco for a model that does not "
        "remember it. The files may have changed since then: read them again."
    ).format(when=timezone.localtime().strftime("%Y-%m-%d %H:%M"))
    state = _state(task, limit // 3)
    parts = [_block(title, clip(text, min(MAX_MESSAGE, limit // 4))) for title, text in told]
    room = limit - len(opening) - len(state) - 2 * MARKER
    kept: list[str] = []
    while parts and len(parts[-1]) + 2 <= room:
        room -= len(parts[-1]) + 2
        kept.insert(0, parts.pop())
    left_out = _("Earlier messages left out: {count}.").format(count=len(parts)) if parts else ""
    return "\n\n".join(filter(None, [opening, left_out, *kept, state]))


@dataclass
class _Stretch:
    """What happened from one request to the next."""

    request: Message | None = None
    events: list[Message] = field(default_factory=list)

    @property
    def answers(self) -> list[Message]:
        return [item for item in self.events if item.role == Message.Role.ASSISTANT]


def _conversation(task: Task, waiting: int) -> list[tuple[str, str]]:
    messages = list(task.messages.all())
    requests = [item.pk for item in messages if item.role == Message.Role.USER]
    if len(requests) <= waiting:
        return []
    hidden = set(requests[len(requests) - waiting :])
    stretches = [_Stretch()]
    for item in messages:
        if item.role == Message.Role.USER:
            stretches.append(_Stretch(item))
        elif _belongs(item):
            stretches[-1].events.append(item)
    parts: list[tuple[str, str]] = []
    late = False  # an answer to an earlier request may still come
    for index, stretch in enumerate(stretches):
        # A request without a restore point was written while the agent worked on another one.
        late = late or bool(stretch.request and not stretch.request.checkpoint)
        if stretch.request and stretch.request.pk not in hidden:
            answered = any(item.answers for item in stretches[index + 1 :])
            parts += _request(stretch, late, answered)
        # The texts before the last one are steps, unless one of them closes another turn.
        steps = [] if late else stretch.answers[:-1]
        parts += [_event(item) for item in stretch.events if item not in steps]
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
