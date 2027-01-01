"""A second opinion: another model reads the change with fresh eyes and leaves draft comments."""

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Comment, Message, Provider, Task
from workbench.services import git, private_links, vault
from workbench.services.engines import engine_for
from workbench.services.engines.base import Decision, EngineError, Job, Reach
from workbench.services.modules import holds_secrets
from workbench.services.runtime import hub, in_thread, runtime

PROMPT = """\
You are an independent reviewer. You did not write this change: look for what is wrong with it.

Request the change must satisfy:
{request}

Read the changed files and the code around them, then review the diff below. Report only real \
problems: wrong behaviour, missing cases, races, security, performance (for example N+1 queries), \
tests that do not prove what they claim. No style remarks, no praise. Do not edit anything.{hidden}

Finish with a fenced block whose language is `review`, holding a JSON array. Each item has "path", \
"line" (line number in the new file, on a line of the diff) and "body" (the problem, how it fails \
and the fix, in the language of the request). Use an empty array if you found nothing.

```diff
{diff}
```"""
HIDDEN = """

These files changed too, but they may hold passwords or keys and are not in the diff. Do not open \
or search them: {files}."""
BLOCK = re.compile(r"```(?:review|json)\s*\n(.*?)\n\s*```", re.DOTALL)
MAX_DIFF = 60_000
MAX_REQUESTS = 10


def _requests(task: Task) -> str:
    """What the user asked: the first request says what was wanted, the last ones what changed."""
    asked = task.messages.filter(role=Message.Role.USER).values_list("text", flat=True)
    said, left_out = list(asked[:MAX_REQUESTS]), asked.count() - MAX_REQUESTS
    if left_out > 0:
        last = reversed(asked.reverse()[: MAX_REQUESTS - 1])
        said = [said[0], f"(Requests left out here: {left_out}.)", *last]
    return "\n\n".join(said) or task.title


def _change(task: Task, tree: str) -> tuple[str, list[str]]:
    """The diff to read, and the files that are not in it because they hold secrets.

    One that had such a name stays out too: its diff shows the lines it had then.
    """
    found = [names for names in git.changed_names(task, tree) if any(map(holds_secrets, names))]
    hidden = sorted(set().union(*found))
    return git.raw_diff(task, tree, hidden), hidden


def _prompt(task: Task, raw: str, hidden: list[str]) -> str:
    if len(raw) > MAX_DIFF:
        raw = f"{raw[:MAX_DIFF]}\n... diff cut here: read the files for the rest ..."
    told = HIDDEN.format(files=", ".join(hidden)) if hidden else ""
    return PROMPT.format(request=_requests(task), hidden=told, diff=raw)


class ReviewSink:
    """Keeps nothing of the reviewer's work except its report, and allows no action."""

    async def session(self, session_id: str) -> None: ...
    async def compacted(self) -> None: ...
    async def lost(self) -> str:
        return ""

    async def overflow(self, kept: list[dict[str, Any]]) -> str:
        return ""

    async def history(self, history: list[dict[str, Any]]) -> None: ...
    async def say(self, text: str, author: str = "") -> None: ...
    async def left_out(self, files: Iterable[str]) -> None: ...
    async def activity(self, text: str, author: str = "", call_id: str = "") -> None: ...
    async def agent_started(self, call_id: str, name: str, description: str) -> None: ...
    async def agent_linked(self, call_id: str, sdk_task_id: str) -> None: ...
    async def agent_finished(self, call_id: str, status: str) -> None: ...

    async def ask(self, tool: str, payload: dict[str, Any]) -> Decision:
        return Decision(allowed=False, message="Read-only review: use what you can read.")


def parse_report(text: str) -> list[dict[str, Any]]:
    blocks = BLOCK.findall(text)
    if not blocks:
        raise EngineError(_("The reviewer did not reply in the requested format."))
    try:
        items = json.loads(blocks[-1])
        return [
            {"path": str(item["path"]), "line": int(item["line"]), "body": str(item["body"])}
            for item in items
        ]
    except (ValueError, KeyError, TypeError) as error:
        raise EngineError(_("The reviewer returned an unreadable list.")) from error


class Reviews:
    def __init__(self) -> None:
        self.running: set[int] = set()

    def start(self, task: Task, provider: Provider, model: str) -> None:
        if task.pk in self.running:
            raise WorkbenchError(_("A review is already running."))
        tree = git.snapshot(task)
        raw, hidden = _change(task, tree)
        note = private_links.secrets_note(hidden) if hidden else ""
        if not raw.strip() and not hidden:
            raise WorkbenchError(_("There are no changes to review."))
        if not raw.strip():
            self._say(task.pk, provider.name, note)
            hub.task_changed(task.pk)
            return
        job = Job(
            task_id=task.pk,
            prompt=_prompt(task, raw, hidden),
            worktree=task.worktree,
            project_path=task.project.path,
            branch=task.branch,
            kind=provider.kind,
            base_url=provider.base_url,
            api_key=vault.get(provider.pk),
            model=model or provider.model,
            context_tokens=provider.context_tokens,
            permission_mode="default",
            reach=Reach.READ,
            session_id="",
            instructions=task.project.instructions,
        )
        self.running.add(task.pk)
        hub.task_changed(task.pk)
        runtime.spawn(self._run(job, provider.name, tree, note))

    async def _run(self, job: Job, name: str, tree: str, note: str) -> None:
        try:
            report = parse_report(await engine_for(job.kind).run(job, ReviewSink()))
            text = await in_thread(self._store)(job, report, tree)
        except Exception as error:
            text = _("Review failed: {error}").format(error=error)
        try:
            await in_thread(self._say)(job.task_id, name, f"{text}\n\n{note}".strip())
        finally:
            self.running.discard(job.task_id)
            hub.task_changed(job.task_id)

    @staticmethod
    def _say(task_id: int, name: str, text: str) -> None:
        author = f"{_('Reviewer')} ({name})"
        Message.objects.create(task_id=task_id, role=Message.Role.SYSTEM, author=author, text=text)

    @staticmethod
    def _store(job: Job, report: list[dict[str, Any]], tree: str) -> str:
        root = Path(job.worktree).resolve()
        saved = 0
        for item in report:
            path = (root / item["path"]).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                continue
            relative = str(path.relative_to(root))
            # The numbers belong to the tree the reviewer read: the file may have changed since.
            text = git.content(job.worktree, tree, relative)
            if text is None:
                continue
            lines = text.removesuffix("\n").split("\n")
            line = min(max(item["line"], 1), len(lines))
            Comment.objects.create(
                task_id=job.task_id,
                path=relative,
                line=line,
                line_text=lines[line - 1],
                body=item["body"],
                author=_("Reviewer"),
            )
            saved += 1
        if not saved:
            return _("No problems found.")
        if saved == 1:
            return _(
                "1 comment in the diff. Delete it if you disagree, otherwise send it to the agent."
            )
        return _(
            "{count} comments in the diff. "
            "Delete the ones you disagree with and send the others to the agent."
        ).format(count=saved)


reviews = Reviews()
