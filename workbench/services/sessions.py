"""Agent sessions: queueing, approvals, persistence and recovery after a shutdown."""

import asyncio
import json
import logging
import re
import unicodedata
from collections.abc import Iterable
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import translation
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import AgentRun, Approval, CheckRun, Comment, Message, Provider, Task
from workbench.services import (
    agent_tools,
    agents,
    git,
    handoff,
    language,
    modules,
    plans,
    private_links,
    transcripts,
    vault,
)
from workbench.services.engines import engine_for
from workbench.services.engines.base import (
    HANDOFF,
    PLANNING,
    PROJECT_SETTINGS,
    RESTORED,
    Decision,
    Engine,
    EngineError,
    Job,
    describe_tool,
    in_front,
)
from workbench.services.interpreters import Interpreter
from workbench.services.runtime import hub, in_thread, runtime

logger = logging.getLogger(__name__)
STOP_WAIT = 20
COMMIT_BLOCK = re.compile(r"```commit\s*\n(.*?)\n```", re.DOTALL)
ATTRIBUTION = re.compile(r"^(co-authored-by:|.*generated with).*$", re.IGNORECASE | re.MULTILINE)
# What an agent leaves in a conversation once it has done something.
ACTED = Q(role__in=[Message.Role.ASSISTANT, Message.Role.TOOL])


def extract_commit(text: str) -> tuple[str, str]:
    """Split an answer into what the user reads and the proposed commit message."""
    match = COMMIT_BLOCK.search(text)
    if not match:
        return text, ""
    message = re.sub(r"\n{3,}", "\n\n", ATTRIBUTION.sub("", match[1])).strip()
    return COMMIT_BLOCK.sub("", text).strip(), message


class TaskSink:
    """Writes the progress of one task to the database and tells the browsers."""

    def __init__(self, task_id: int, waiting: dict[int, asyncio.Future[Decision]]) -> None:
        self.task_id = task_id
        self._waiting = waiting
        self._granted: set[str] = set()
        self.was_compacted = False

    async def _write(self, operation: Any, *args: Any, **kwargs: Any) -> Any:
        result = await in_thread(operation)(*args, **kwargs)
        hub.task_changed(self.task_id)
        return result

    async def session(self, session_id: str) -> None:
        await self._write(Task.objects.filter(pk=self.task_id).update, session_id=session_id)

    async def lost(self) -> str:
        return await self._write(handoff.lost, self.task_id)

    async def compacted(self) -> None:
        self.was_compacted = True

    async def overflow(self, kept: list[dict[str, Any]]) -> str:
        return await self._write(handoff.cut, self.task_id, kept)

    async def history(self, history: list[dict[str, Any]]) -> None:
        await self._write(Task.objects.filter(pk=self.task_id).update, history=history)

    async def say(self, text: str, author: str = "") -> None:
        visible, commit_message = extract_commit(text)
        if commit_message and not author:
            await self._write(
                Task.objects.filter(pk=self.task_id).update, commit_message=commit_message
            )
        if visible:
            role = Message.Role.SYSTEM if author == "Banco" else Message.Role.ASSISTANT
            await self._write(
                Message.objects.create,
                task_id=self.task_id,
                role=role,
                author=author,
                text=visible,
            )

    async def left_out(self, files: Iterable[str]) -> None:
        if files:
            await self._write(_note_once, self.task_id, private_links.note(files))

    async def activity(self, text: str, author: str = "", call_id: str = "") -> None:
        if call_id:
            runs = AgentRun.objects.filter(task_id=self.task_id, call_id=call_id)
            await self._write(runs.update, activity=text[:300])
        else:
            await self._write(
                Message.objects.create,
                task_id=self.task_id,
                role=Message.Role.TOOL,
                author=author,
                text=text,
            )

    async def agent_started(self, call_id: str, name: str, description: str) -> None:
        await self._write(
            AgentRun.objects.update_or_create,
            task_id=self.task_id,
            call_id=call_id,
            defaults={"name": name, "description": description, "status": "running"},
        )

    async def agent_linked(self, call_id: str, sdk_task_id: str) -> None:
        runs = AgentRun.objects.filter(task_id=self.task_id, call_id=call_id)
        await self._write(runs.update, sdk_task_id=sdk_task_id)

    async def agent_finished(self, call_id: str, status: str) -> None:
        runs = AgentRun.objects.filter(task_id=self.task_id, call_id=call_id, status="running")
        await self._write(runs.update, status=status)

    async def ask(self, tool: str, payload: dict[str, Any]) -> Decision:
        if _what(tool, payload) in self._granted:
            return Decision(True)
        if tool == PROJECT_SETTINGS:
            before = await in_thread(_answered_before)(self.task_id, payload)
            if before is not None:
                return Decision(before)
        future: asyncio.Future[Decision] = asyncio.get_running_loop().create_future()
        written: list[int] = []

        def write() -> Approval:
            """Seen by the user only when an answer has where to go, and somebody waits for it."""
            with transaction.atomic():
                values = {"task_id": self.task_id, "tool": tool, "payload": payload}
                approval = Approval.objects.create(**values)
                if future.cancelled():
                    raise WorkbenchError(_("This request is no longer active."))
                written.append(approval.pk)
                self._waiting[approval.pk] = future
            return approval

        try:
            approval = await self._write(write)
            hub.publish({"type": "attention", "task": self.task_id})
            decision = await future
        finally:
            future.cancel()
            for pk in written:
                self._waiting.pop(pk, None)
        if decision.allowed and decision.always:
            self._granted.add(_what(tool, payload))
        # Written before the agent goes on, so that its answer comes after.
        if decision.answers:
            await self._write(_note_answers, approval, decision.answers)
        elif tool == PROJECT_SETTINGS:
            await self._write(_note_settings, approval, decision.allowed)
        elif not decision.allowed and tool != QUESTIONS:
            await self._write(_note_denied, approval, decision.message)
        return decision


WRITERS = {
    "Write": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
    "write_file": "path",
    "edit_file": "path",
}
COMMANDS = {"Bash", "run_command"}
# The name says what a request is, and not its fields: a tool of somebody else may have the same.
PLAN, QUESTIONS = "ExitPlanMode", "AskUserQuestion"
UNANSWERED = (Approval.Status.PENDING, Approval.Status.EXPIRED)


def _what(tool: str, payload: dict[str, Any]) -> str:
    """What a yes for the whole turn covers: the changes to one file, or the same request again.

    Kept here and not by the engines: Claude Code would write a wider rule in the settings of the
    project, where it outlives the turn.
    """
    if field := WRITERS.get(tool):
        return f"write {payload.get(field)}"
    # Claude writes next to a command what it is for, each time in other words.
    aside = {"description"} if tool in COMMANDS else set()
    same = {key: value for key, value in payload.items() if key not in aside}
    return f"{tool} {json.dumps(same, sort_keys=True)}"


def _answered_before(task_id: int, payload: dict[str, Any]) -> bool | None:
    """What this conversation answered to the same files, or else a yes of its project.

    A yes holds until the files change; a no is for one conversation, and stays there.
    """
    asked = Approval.objects.filter(
        tool=PROJECT_SETTINGS, payload=payload, task__project__tasks=task_id
    )
    answers = asked.exclude(status__in=UNANSWERED).order_by("id").values_list("task_id", "status")
    allowed = {task: status == Approval.Status.ALLOWED for task, status in answers}
    return allowed.get(task_id, any(allowed.values()) or None)


def _asking_the_same(approval: Approval) -> list[Approval]:
    """The other conversations of the project that wait for an answer to the same files."""
    return [
        *Approval.objects.filter(
            tool=approval.tool,
            payload=approval.payload,
            status=Approval.Status.PENDING,
            task__project__tasks=approval.task_id,
        )
    ]


def _note_settings(approval: Approval, allowed: bool) -> None:
    parts = [
        _("This conversation goes on without the Claude Code settings of the project."),
        _("A new conversation will ask you again."),
    ]
    if allowed:
        parts = [
            _(
                "The conversations of this project use its Claude Code settings, until one of "
                "those files changes."
            )
        ]
    _note(approval.task_id, parts)


def _note_denied(approval: Approval, reason: str) -> None:
    """Among the operations of the turn, a command that was refused looks like one that ran."""
    parts = [_("Plan not approved.")]
    if approval.tool != PLAN:
        parts = [_("Not run, because you denied it:"), _quoted(approval)]
    if reason.strip():
        parts.append(_("You told the agent: “{reason}”").format(reason=reason.strip()))
    _note(approval.task_id, parts)


def _note_answers(approval: Approval, answers: dict[str, str]) -> None:
    """A decision of the user: without this only the engine would know it.

    The model wrote the question and the choices: outside a block they read as words of Banco.
    """
    blocks = [handoff.fenced(part) for pair in answers.items() for part in pair]
    _note(approval.task_id, [_("You answered:"), *blocks])


# Letters and signs that draw nothing. The page has the same list, in `UNSEEN` of review.tsx.
BLANK = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f"
    "\uffa0\U000e0100-\U000e01ef]"
)


def _in_sight(value: object) -> str:
    """As JSON, with what nobody sees written out: a letter with an accent is not one of those."""

    def hidden(char: str) -> bool:
        return unicodedata.category(char)[0] in "CZ" or bool(BLANK.match(char))

    return "".join(
        json.dumps(char)[1:-1] if char != " " and hidden(char) else char
        for char in json.dumps(value, ensure_ascii=False)
    )


def _quoted(approval: Approval) -> str:
    """The whole command, or what the tool was going to touch, in blocks of code.

    The model wrote all of it, and outside a block it would read as words of Banco. An expression
    has a block of its own, so that copying it takes nothing else.
    """
    payload, name = approval.payload, approval.tool.removeprefix(agent_tools.PREFIX)
    if name == "debug_evaluate":
        frame = payload.get("frame")
        texts = [f"{name}, frame {frame}" if frame else name]
        if expression := payload.get("expression"):
            texts.append(str(expression))
    elif name.startswith("mcp__"):
        texts = [name, _in_sight(payload)]
    else:
        line = payload.get("command") or describe_tool(name, payload, approval.task.worktree)
        texts = [str(line)]
    return "\n\n".join(handoff.fenced(text) for text in texts)


def _remembering(task: Task, prompt: str, rest: list[str]) -> tuple[str, list[dict[str, Any]]]:
    """The message and the history of a turn, with the handoff when the model needs one."""
    # A request that died before the answer is in this history, and not in a session of Claude Code.
    note = handoff.for_turn(task, [prompt, *rest])
    if note is None:
        return prompt, task.history
    text = handoff.read(note)
    if not task.provider.keeps_history:
        return in_front(text, prompt), []
    entry = {"role": "user", "content": text, HANDOFF: note.pk}
    return prompt, [entry, *(item for item in task.history if HANDOFF not in item)]


def _drop_foreign_memory(task: Task) -> None:
    """A turn that ran while the connection changed kind left the memory of the other engine."""
    if task.provider.keeps_history:
        task.session_id = ""
    else:
        task.history = []


def _told(task: Task, prompt: str) -> str:
    """What may change between turns goes in the message: a resumed session keeps its first system
    prompt. A command of Claude Code stays as it is: it works only as the first word."""
    advice = "" if prompt.startswith("/") else Interpreter(task).advice()
    return f"{advice}\n\n{prompt}" if advice else prompt


def agent_worked(task: Task) -> bool:
    """A companion is worked on by the agent of its lead, which keeps the conversation."""
    return Message.objects.filter(ACTED, task__in=[task.pk, task.lead_id]).exists()


def _restored_unheard(task: Task) -> bool:
    """Whether the files went back and the agent has done nothing since: it does not know."""
    told = Q(role=Message.Role.SYSTEM) & ~Q(checkpoint="")
    last = task.messages.filter(told | ACTED).last()
    return last is not None and last.role == Message.Role.SYSTEM


def _note(task_id: int, parts: list[str]) -> None:
    Message.objects.create(
        task_id=task_id,
        role=Message.Role.SYSTEM,
        author="Banco",
        text="\n\n".join(parts),
    )


def _note_once(task_id: int, text: str) -> None:
    """What is the same at every turn is said the first time, and again when it changes."""
    if not Message.objects.filter(task=task_id, text=text).exists():
        _note(task_id, [text])


def _unread(task_id: int, waiting: int) -> list[str]:
    """The last messages of the user as the conversation shows them: the queue has longer ones."""
    written = Message.objects.filter(task=task_id, role=Message.Role.USER).order_by("-pk")
    return [handoff.fenced(item.text) for item in reversed(written[:waiting])]


def _expire(approvals: QuerySet[Approval]) -> None:
    """A stop, an error or a restart: nobody can answer these questions any more."""
    waiting = approvals.filter(status=Approval.Status.PENDING)
    for approval in waiting.select_related("task"):
        if approval.tool == PROJECT_SETTINGS:
            _note(
                approval.task_id,
                [
                    _(
                        "The agent stopped before you answered about the Claude Code settings of "
                        "this project. At your next message I will ask you again."
                    )
                ],
            )
        elif approval.tool not in {PLAN, QUESTIONS}:
            why = _("Not run, because the agent stopped before your answer:")
            _note(approval.task_id, [why, _quoted(approval)])
    waiting.update(status=Approval.Status.EXPIRED)


def check_effort(provider: Provider, effort: str) -> None:
    if effort and not provider.has_levels:
        raise WorkbenchError(_("This connection does not say which levels it accepts."))


class SessionManager:
    def __init__(self) -> None:
        self._runs: dict[int, asyncio.Task[None]] = {}
        self._engines: dict[int, Engine] = {}
        self._waiting: dict[int, asyncio.Future[Decision]] = {}
        self._slots: asyncio.Semaphore | None = None

    # --- called from request threads ---------------------------------------
    def send(self, task: Task, text: str, shown: str = "") -> None:
        """Start a turn, or queue the message behind the one that is running.

        Long instructions that the user did not write are shown as a short line.
        """
        with transaction.atomic():
            start = self._enqueue(Task.objects.select_for_update().get(pk=task.pk), text, shown)
        self._leave(task.pk, start)

    def send_comments(self, task: Task) -> None:
        """Send the comments still to send, once: who sends them too waits here for its turn."""
        with transaction.atomic():
            locked = Task.objects.select_for_update().get(pk=task.pk)
            drafts = locked.comments.filter(state=Comment.State.DRAFT)
            leaving = list(drafts)
            if not leaving:
                raise WorkbenchError(_("There are no comments to send."))
            start = self._enqueue(locked, comments_prompt(leaving))
            drafts.filter(pk__in=[one.pk for one in leaving]).update(state=Comment.State.SENT)
        self._leave(task.pk, start)

    def _enqueue(self, locked: Task, text: str, shown: str = "") -> bool:
        """Write the message on a locked task, and say if a turn starts with it."""
        language.remember()
        if locked.check_runs.filter(status=CheckRun.Status.RUNNING).exists():
            raise WorkbenchError(_("Wait for the running checks to finish."))
        if locked.lead_id:
            raise WorkbenchError(
                _("The agent of “{task}” works here: write to that one.").format(task=locked.lead)
            )
        start = not locked.is_busy
        saved = git.checkpoint(locked) if start else ""
        Message.objects.create(
            task=locked, role=Message.Role.USER, text=shown or text, checkpoint=saved
        )
        locked.queue = [*locked.queue, text]
        if start:
            locked.status, locked.error = Task.Status.QUEUED, ""
        locked.archived = False
        locked.save(update_fields=["queue", "status", "error", "archived", "updated_at"])
        return start

    def _leave(self, task_id: int, start: bool) -> None:
        """After the commit: the turn reads the queue from the database."""
        if start:
            runtime.run(self._launch(task_id))
        hub.task_changed(task_id)

    def stop(self, task_id: int) -> None:
        runtime.run(self._cancel(task_id))

    def stop_agent(self, run: AgentRun) -> bool:
        engine = self._engines.get(run.task_id)
        return bool(engine and runtime.run(engine.stop_agent(run.sdk_task_id)))

    def decide(self, approval: Approval, decision: Decision) -> None:
        if not runtime.run(self._answer(approval.pk, decision)):
            _expire(Approval.objects.filter(pk=approval.pk))
            hub.task_changed(approval.task_id)
            raise WorkbenchError(_("This request is no longer active."))
        hub.task_changed(approval.task_id)
        if approval.tool == PROJECT_SETTINGS and decision.allowed:
            for other in _asking_the_same(approval):
                runtime.run(self._answer(other.pk, decision))
                hub.task_changed(other.task_id)

    async def _answer(self, pk: int, decision: Decision) -> bool:
        """Whether the answer reached the agent."""
        future = self._waiting.get(pk)
        if future is None or future.done():
            return False
        # Written before the agent goes on: a stop would call it a question nobody answered.
        answered = Approval.objects.filter(pk=pk)
        status = Approval.Status.ALLOWED if decision.allowed else Approval.Status.DENIED
        waiting = answered.filter(status=Approval.Status.PENDING)
        if not await in_thread(waiting.update)(status=status):
            return False
        if future.done():  # The stop came meanwhile: the answer reached nobody.
            await in_thread(answered.update)(status=Approval.Status.PENDING)
            return False
        future.set_result(decision)
        return True

    def recover(self) -> None:
        """At startup: resume the interrupted turns, in the language last used here."""
        with translation.override(language.last()):
            runtime.spawn(self._recover())

    # --- background loop ----------------------------------------------------
    async def _launch(self, task_id: int) -> None:
        self._runs[task_id] = asyncio.create_task(self._run(task_id))

    async def _cancel(self, task_id: int) -> None:
        run = self._runs.get(task_id)
        if run and not run.done():
            if not run.cancelling():  # Again it would stop what is ending the work of the agent.
                run.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(run), STOP_WAIT)
            except asyncio.CancelledError:
                pass
            except TimeoutError as error:
                raise WorkbenchError(
                    _("Still stopping: what the agent started takes long to end. Try again soon.")
                ) from error
        else:
            await in_thread(self._close)(task_id, Task.Status.IDLE)

    async def _recover(self) -> None:
        def interrupted() -> list[int]:
            _expire(Approval.objects.all())
            AgentRun.objects.filter(status=AgentRun.Status.RUNNING).update(
                status=AgentRun.Status.STOPPED
            )
            CheckRun.objects.filter(Q(status=CheckRun.Status.RUNNING) | Q(tree="")).delete()
            busy = Task.objects.filter(status__in=[Task.Status.WORKING, Task.Status.QUEUED])
            if not settings.BANCO_AUTO_RESUME:
                for pk, queue in busy.values_list("pk", "queue"):
                    lost = [_("Not read:"), *_unread(pk, len(queue))] if queue else []
                    _note(pk, [_("Banco was closed while the agent worked."), *lost])
                busy.update(status=Task.Status.IDLE, active_prompt="", queue=[])
                return []
            for task in busy.exclude(active_prompt=""):
                task.queue = [handoff.RESUME.format(prompt=task.active_prompt), *task.queue]
                task.active_prompt = ""
                task.save(update_fields=["queue", "active_prompt"])
                Message.objects.create(
                    task=task,
                    role=Message.Role.SYSTEM,
                    author="Banco",
                    text=_("Resumed automatically after the shutdown."),
                )
            return list(busy.values_list("pk", flat=True))

        def keep_all() -> None:
            kept = Task.objects.exclude(session_id="").order_by("pk")
            for pk in kept.values_list("pk", flat=True):
                self._keep(pk)

        try:
            if task_ids := await in_thread(interrupted)():
                await asyncio.sleep(settings.BANCO_RESUME_DELAY)
            await in_thread(keep_all)()
            for task_id in task_ids:
                await self._launch(task_id)
        except Exception:
            logger.exception("Recovery failed: run the migrations and restart")

    def _next_job(self, task_id: int) -> Job | None:
        """Take the next queued message and mark the task as working on it."""
        with transaction.atomic():
            task = Task.objects.select_related("project", "provider").get(pk=task_id)
            if not task.queue:
                task.status, task.active_prompt = Task.Status.IDLE, ""
                task.save(update_fields=["status", "active_prompt", "updated_at"])
                return None
            prompt, *rest = task.queue
            # A resumed turn may be interrupted again: keep the original request, not the wrapper.
            original = handoff.request(prompt)
            task.status, task.active_prompt, task.queue = Task.Status.WORKING, original, rest
            _drop_foreign_memory(task)
            task.save(
                update_fields=[
                    "status",
                    "active_prompt",
                    "queue",
                    "session_id",
                    "history",
                    "updated_at",
                ]
            )
        if _restored_unheard(task):
            prompt = f"{RESTORED}\n\n{prompt}"
        chosen = set(task.team)
        provider = task.provider
        # Out of the transaction: it reads the files with git.
        prompt, history = _remembering(task, prompt, rest)
        planning = task.plan_state in {Task.PlanState.WRITING, Task.PlanState.DRAFT}
        return Job(
            task_id=task.pk,
            prompt=_told(task, f"{PLANNING}\n{prompt}" if planning else prompt),
            worktree=task.worktree,
            project_path=task.project.path,
            branch=task.branch,
            in_place=task.in_place,
            kind=provider.kind,
            base_url=provider.base_url,
            api_key=vault.get(provider.pk),
            model=task.model or provider.model,
            effort=task.effort,
            context_tokens=provider.context_tokens,
            permission_mode="plan" if planning else task.permission_mode,
            planning=planning,
            companions=list(task.companions.values_list("worktree", flat=True)),
            session_id=task.session_id,
            instructions=task.project.instructions,
            history=history,
            team=[item for item in agents.available(task.project.path) if item.name in chosen],
        )

    @staticmethod
    def _keep(task_id: int) -> None:
        """A copy that fails is said, and is not a reason to fail the turn."""
        task = Task.objects.filter(pk=task_id).first()
        if task is None:  # deleted while its agent worked
            return
        try:
            longer = transcripts.keep(task_id, task.worktree, task.session_id)
        except OSError as error:
            logger.warning("Task %s: no copy of its session: %s", task_id, error)
            why = _("Banco could not save its copy of this conversation's memory: {error}")
            _note(task_id, [why.format(error=error)])
            return
        if longer:
            why = _(
                "Claude Code made its file of this conversation shorter: the model may remember "
                "less. The longer copy is in `{path}`."
            )
            _note(task_id, [why.format(path=longer)])

    @staticmethod
    def _put_back(job: Job) -> None:
        try:
            transcripts.put_back(job.task_id, job.worktree, job.session_id)
        except OSError as error:  # the engine says it, if the session is gone
            logger.warning("Task %s: its session was not put back: %s", job.task_id, error)

    @staticmethod
    def _close(task_id: int, status: str, error: str = "") -> None:
        """End a turn: WORKING when it went well, FAILED on an error, IDLE when the user says stop.

        What the user asked for next is dropped only by the user's own stop.
        """
        _expire(Approval.objects.filter(task_id=task_id))
        AgentRun.objects.filter(task_id=task_id, status=AgentRun.Status.RUNNING).update(
            status=AgentRun.Status.COMPLETED
            if status == Task.Status.WORKING
            else AgentRun.Status.STOPPED
        )
        fields: dict[str, Any] = {"status": status, "error": error}
        if status != Task.Status.WORKING:
            fields["active_prompt"] = ""
        if status == Task.Status.IDLE:
            # Read again: the task may be gone by now, deleted while its agent worked.
            if dropped := Task.objects.filter(pk=task_id).values_list("queue", flat=True).first():
                why = _("Not read, because you stopped the agent:")
                _note(task_id, [why, *_unread(task_id, len(dropped))])
            fields["queue"] = []
        Task.objects.filter(pk=task_id).update(**fields)
        hub.task_changed(task_id)
        for pk in Task.objects.filter(lead=task_id).values_list("pk", flat=True):
            hub.task_changed(pk)

    @staticmethod
    def _say_checks_broke(task_id: int, error: str) -> None:
        """Those of a turn already over: the one that runs now has done nothing wrong."""
        if Task.objects.filter(pk=task_id).exists():  # it may be deleted by now
            why = _("Banco could not start the checks: {error}")
            _note(task_id, [why.format(error=error)])
            hub.task_changed(task_id)

    async def _work(self, job: Job) -> None:
        hub.task_changed(job.task_id)
        engine = self._engines[job.task_id] = engine_for(job.kind)
        sink = TaskSink(job.task_id, self._waiting)
        try:
            await in_thread(self._put_back)(job)
            final = await engine.run(job, sink)
            await in_thread(plans.settle)(job, final)
        finally:
            # Here and not at the end of _run: by then a newer run may have put its own.
            self._engines.pop(job.task_id, None)
            await agent_tools.release(job.task_id)
            await in_thread(self._keep)(job.task_id)
            if sink.was_compacted:
                await in_thread(handoff.compacted)(job.task_id)

    async def _run(self, task_id: int) -> None:
        from workbench.services import checks

        close = in_thread(self._close)
        if self._slots is None:
            self._slots = asyncio.Semaphore(settings.BANCO_MAX_SESSIONS)
        try:
            async with self._slots:
                while job := await in_thread(self._next_job)(task_id):
                    await self._work(job)
                    await close(task_id, Task.Status.WORKING)
            hub.task_changed(task_id)
            await checks.run_after_turn(task_id)
        except asyncio.CancelledError:
            await close(task_id, Task.Status.IDLE)
        except EngineError as error:
            await close(task_id, Task.Status.FAILED, str(error))
        except Exception as error:
            logger.exception("Task %s failed", task_id)
            expected = isinstance(error, WorkbenchError)
            why = str(error) if expected else f"{type(error).__name__}: {error}"
            if self._runs.get(task_id) is asyncio.current_task():
                await close(task_id, Task.Status.FAILED, why)
            else:  # a newer turn took the task while the checks of this one were starting
                await in_thread(self._say_checks_broke)(task_id, why)
        finally:
            if self._runs.get(task_id) is asyncio.current_task():
                self._runs.pop(task_id, None)


def restore(task: Task, message: Message) -> None:
    """Undo the turns from this message on. The state before the undo is kept as well."""
    if not message.checkpoint:
        raise WorkbenchError(_("This message has no restore point."))
    saved = git.checkpoint(task)
    git.restore(task, message.checkpoint)
    Message.objects.create(
        task=task,
        role=Message.Role.SYSTEM,
        author="Banco",
        checkpoint=saved,
        text=_("Files restored to before an earlier turn."),
    )
    hub.task_changed(task.pk)


def comments_prompt(comments: list[Comment]) -> str:
    lines = ["Address these review comments on your changes:"]
    for comment in comments:
        where = f"{comment.path}:{comment.line}"
        if comment.side == "old":
            where += " (removed line)"
        # The line of an .env is shown to who writes the comment, and not sent.
        secret = modules.holds_secrets(comment.path)
        code = "" if secret else f"\n  Code: `{comment.line_text.strip()}`"
        lines.append(f"\n- {where}{code}\n  {comment.body}")
    return "\n".join(lines)


manager = SessionManager()
