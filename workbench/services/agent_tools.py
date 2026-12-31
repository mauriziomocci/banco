"""Tools that Banco gives to its agents, whatever engine runs them.

They let an agent prove what it says: a real debugger, real requests, a real browser. What they
see is recorded by Banco, so the evidence of a task is never the word of a model.
"""

import asyncio
import contextlib
import re
from collections.abc import Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from itertools import islice
from pathlib import Path
from typing import Any

import jsonschema

from workbench.errors import WorkbenchError
from workbench.models import Evidence, Task
from workbench.services import evidence, requests
from workbench.services.browser import Page
from workbench.services.debug import (
    STEPS,
    DebugSession,
    PersonDebugs,
    debugger,
    language,
    new_session,
)
from workbench.services.integrations import is_local
from workbench.services.interpreters import Interpreter, split_words
from workbench.services.runtime import hub, in_thread
from workbench.services.shell import project_env, stream, whole
from workbench.text import storable

PREFIX = "mcp__banco__"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_TEXT = 14_000
# A null cuts a command after the part that runs. Half a character cannot be saved.
IMPOSSIBLE = re.compile("[\0\ud800-\udfff]")


@dataclass(frozen=True)
class Answer:
    text: str
    image: bytes | None = None


@dataclass
class Workspace:
    """What the tools of one task keep open during a turn."""

    page: Page | None = None
    debug: DebugSession | None = None
    request: asyncio.Task[str] | None = None


@dataclass(frozen=True)
class AgentTool:
    name: str
    description: str
    run: Callable[..., Awaitable[Answer]]
    properties: dict[str, Any] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    # Asks the user before it runs, like a command would.
    asks: bool = False

    @property
    def schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": self.properties,
            "required": list(self.required),
        }


def text(description: str) -> dict[str, str]:
    return {"type": "string", "description": description}


TITLE = text("Save the result as evidence with this title. Leave out for a quick look")
_workspaces: dict[int, Workspace] = {}


def workspace(task_id: int) -> Workspace:
    return _workspaces.setdefault(task_id, Workspace())


def clip(value: str, limit: int = MAX_TEXT) -> str:
    if len(value) <= limit:
        return value
    return (
        f"{value[: limit // 2]}\n... {len(value) - limit} characters omitted ...\n"
        + (value[-limit // 2 :])
    )


async def load(task_id: int) -> Task:
    return await in_thread(Task.objects.select_related("project", "provider").get)(pk=task_id)


async def save(task: Task, kind: str, title: str, body: str, **values: Any) -> str:
    if not title:
        return ""
    await in_thread(evidence.record)(task, kind, title, body, **values)
    return "\n\n[Saved as evidence]"


# --- commands and requests -----------------------------------------------------------
async def record_command(task: Task, command: str, title: str) -> Answer:
    env = project_env(task.project.path, task.worktree)
    line = await in_thread(lambda: Interpreter(task).shell(command))()
    code, output = await stream(line, task.worktree, env, timeout=600)
    body = f"$ {command}\n{output}\n(exit code {code})"
    kind = Evidence.Kind.COMMAND
    note = await save(task, kind, title, clip(body, 60_000), passed=code == 0)
    return Answer(clip(body) + note)


WHY_CUT = {"size": "too long, this is its beginning", "time": "the server had not finished"}


async def http_request(
    task: Task,
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    body: str = "",
    title: str = "",
) -> Answer:
    if not is_local(url):
        raise WorkbenchError("Only requests to localhost are allowed.")
    method = method.upper()

    async def send() -> str:
        values = {str(key): str(value) for key, value in (headers or {}).items()}
        answer = await in_thread(requests.send)(method, url, values, body)
        lines = [f"{method} {url}", *([body, ""] if body else [])]
        lines += [f"{answer['status']} {answer['reason']} ({answer['ms']} ms)", answer["body"]]
        lines += [f"(answer cut: {WHY_CUT[answer['cut']]})"] if answer["cut"] else []
        content = "\n".join(lines)
        # An error status may be exactly what is wanted: only the reader can judge it.
        return clip(content) + await save(task, "http", title, clip(content, 60_000))

    space = workspace(task.pk)
    if space.debug is None or space.debug.state == "ended":
        return Answer(await send())
    # The program may stop at a breakpoint while it answers: do not wait for both.
    space.request = asyncio.create_task(send())
    return Answer(await debug_outcome(space, 30))


# --- debugger --------------------------------------------------------------------------
def describe(session: DebugSession) -> str:
    output = "".join(session.output)[-3000:]
    if session.state != "stopped":
        labels = {"running": "The program is running.", "ended": "The program has ended."}
        state = labels.get(session.state, session.state)
        return f"{state}\n\nOutput:\n{output or '(none)'}"
    frame = next((item for item in session.frames if item["path"]), None)
    frame = frame or (session.frames[0] if session.frames else None)
    if frame is None:
        return "The program is stopped, without a readable stack."
    place = frame["path"] or frame["file"]
    lines = [f"Stopped at {place}:{frame['line']} in {frame['name']}"]
    if session.reason:
        lines.append(session.reason)
    if frame["path"]:
        path, first = Path(session.root, frame["path"]), max(frame["line"] - 5, 1)
        with contextlib.suppress(OSError), path.open(errors="replace") as source:
            for number, line in enumerate(islice(source, first - 1, frame["line"] + 4), first):
                mark = "->" if number == frame["line"] else "  "
                lines.append(f"{mark} {number}\t{line.removesuffix('\n')}")
    lines += ["", "Variables of the innermost frame:"]
    lines += [f"  {row['name']} = {row['value'][:400]}" for row in session.variables[:40]]
    lines += ["", "Stack:"]
    for item in session.frames[:12]:
        lines.append(
            f"  #{item['id']} {item['name']} {item['path'] or item['file']}:{item['line']}"
        )
    if output:
        lines += ["", "Output:", output]
    return "\n".join(lines)


async def debug_outcome(space: Workspace, seconds: float) -> str:
    """Wait until something worth telling happens: a stop, the end, or the pending answer."""
    session = space.debug
    if session is None:
        raise WorkbenchError("Start the debugger first.")
    deadline = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < deadline:
        if space.request and space.request.done():
            request, space.request = space.request, None
            try:
                answer = request.result()
            except WorkbenchError as error:
                answer = f"The request failed: {error}"
            return f"The program answered the request:\n{answer}\n\n{describe(session)}"
        if session.state in {"stopped", "ended"}:
            break
        await asyncio.sleep(0.05)
    waiting = "\n\nThe HTTP request is still waiting for its answer." if space.request else ""
    return clip(describe(session)) + waiting


async def debug_start(
    task: Task, program: str, breakpoints: list[dict[str, Any]], wait: float = 20
) -> Answer:
    whole([program])  # Before the debugger of now is closed.
    points: dict[str, list[int]] = {}
    root = Path(task.worktree).resolve()
    for item in breakpoints:
        path = (root / str(item["path"])).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise WorkbenchError(f"No such file in the project: {item['path']}")
        points.setdefault(str(path.relative_to(root)), []).append(int(item["line"]))
    # Only for this session: the breakpoints of the user stay as they are.
    task.breakpoints = points
    space, words = workspace(task.pk), split_words(program)
    await end_debugger(space)
    # Kept before it starts: a stop closes this one, and never what the task has by then.
    space.debug = new_session(task, words)
    space.debug.gives_way = True
    try:
        if language(words):
            await in_thread(debugger.start_other)(task, program, session=space.debug)
        else:
            await in_thread(debugger.start)(task, False, program, session=space.debug)
    except PersonDebugs as error:
        raise ToolError("The user is debugging right now: ask them to stop first.") from error
    return Answer(await debug_outcome(space, min(max(wait, 1), 120)))


def stopped(task: Task) -> DebugSession:
    session = workspace(task.pk).debug
    if session is None or session.state != "stopped":
        raise WorkbenchError("The program is not stopped at a breakpoint.")
    return session


async def debug_step(task: Task, action: str, wait: float = 20) -> Answer:
    if action not in STEPS:
        raise WorkbenchError(f"Unknown action. Use one of: {', '.join(STEPS)}.")
    await stopped(task).step(action)
    return Answer(await debug_outcome(workspace(task.pk), min(max(wait, 1), 120)))


async def debug_evaluate(task: Task, expression: str, frame: int = 0) -> Answer:
    session = stopped(task)
    own = next((item["id"] for item in session.frames if item["path"]), session.frames[0]["id"])
    return Answer(clip(await session.evaluate(expression, frame or own)) or "(no value)")


async def debug_evidence(task: Task, title: str) -> Answer:
    return Answer((await save(task, "debug", title, describe(stopped(task)))).strip())


async def end_debugger(space: Workspace) -> None:
    while session := space.debug:
        await session.close()
        if space.debug is session:  # Meanwhile another request may have started one.
            space.debug = None


async def debug_stop(task: Task) -> Answer:
    space = workspace(task.pk)
    if space.request:
        space.request.cancel()
        space.request = None
    await end_debugger(space)
    hub.publish({"type": "debug", "task": task.pk})
    return Answer("Stopped.")


# --- browser -----------------------------------------------------------------------------
async def shown(task: Task, page: Page, title: str) -> Answer:
    body, picture = await page.look(), await page.picture()
    note = await save(task, "page", title, body, image=picture)
    return Answer(body + note, picture)


def opened(task: Task) -> Page:
    page = workspace(task.pk).page
    if page is None:
        raise WorkbenchError("Open a page first with browser_open.")
    return page


async def browser_open(task: Task, url: str, title: str = "") -> Answer:
    space = workspace(task.pk)
    if space.page is None:
        page = Page()
        await page.start()
        space.page = page
    await space.page.open(url)
    return await shown(task, space.page, title)


async def browser_click(task: Task, target: str, title: str = "") -> Answer:
    page = opened(task)
    await page.click(target)
    return await shown(task, page, title)


async def browser_fill(task: Task, target: str, text: str) -> Answer:
    await opened(task).fill(target, text)
    return Answer("Filled.")


# --- plan ------------------------------------------------------------------------------------
def store_plan(task_id: int, markdown: str) -> None:
    Task.objects.filter(pk=task_id).update(plan=markdown, plan_state=Task.PlanState.DRAFT)
    hub.task_changed(task_id)


async def save_plan(task: Task, markdown: str) -> Answer:
    if task.plan_state not in {Task.PlanState.WRITING, Task.PlanState.DRAFT}:
        raise WorkbenchError("The user has not asked for a plan.")
    await in_thread(store_plan)(task.pk, markdown)
    return Answer("Plan saved. The user will read, edit and approve it. End your turn now.")


WAIT = {"type": "number", "description": "Seconds to wait for a breakpoint, 20 by default"}
TARGET = text("CSS selector, or the visible text or label of the element")
TOOLS = {
    item.name: item
    for item in (
        AgentTool(
            "record_command",
            "Run a command where the project runs and save its real output and exit code as "
            "evidence. Use it for the tests that prove the work.",
            record_command,
            {"command": text("Shell command"), "title": text("Title of the evidence")},
            ("command", "title"),
            asks=True,
        ),
        AgentTool(
            "http_request",
            "Send an HTTP request to a server on this machine and read the answer. While the "
            "debugger is running it returns as soon as a breakpoint is hit.",
            http_request,
            {
                "method": text("GET, POST, PUT, PATCH or DELETE"),
                "url": text("Full address, on localhost"),
                "headers": {"type": "object", "additionalProperties": {"type": "string"}},
                "body": text("Request body"),
                "title": TITLE,
            },
            ("method", "url"),
            asks=True,
        ),
        AgentTool(
            "debug_start",
            "Start a program under the debugger and stop at breakpoints. Python programs are "
            "written without the interpreter: 'manage.py test tickets', '-m pytest tests/x.py', "
            "'manage.py runserver 8001 --noreload'. Node and Java use their own command. For a "
            "server, call http_request afterwards to reach the breakpoint.",
            debug_start,
            {
                "program": text("Program and arguments"),
                "breakpoints": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": text("File, relative to the project"),
                            "line": {"type": "integer"},
                        },
                        "required": ["path", "line"],
                    },
                },
                "wait": WAIT,
            },
            ("program", "breakpoints"),
            asks=True,
        ),
        AgentTool(
            "debug_step",
            "Continue a stopped program: next, step_in, step_out or continue.",
            debug_step,
            {"action": {"type": "string", "enum": list(STEPS)}, "wait": WAIT},
            ("action",),
        ),
        AgentTool(
            "debug_evaluate",
            "Evaluate an expression in the stopped program.",
            debug_evaluate,
            {
                "expression": text("Expression in the language of the program"),
                "frame": {"type": "integer", "description": "Number of a stack frame"},
            },
            ("expression",),
            # It may do whatever a command can, and nobody read it when the debugger started.
            asks=True,
        ),
        AgentTool(
            "debug_evidence",
            "Save where the program is stopped, with its variables, as evidence.",
            debug_evidence,
            {"title": text("Title of the evidence")},
            ("title",),
        ),
        AgentTool("debug_stop", "Stop the debugger.", debug_stop),
        AgentTool(
            "browser_open",
            "Open a page served by this machine in a real browser. Returns its text, the errors "
            "in the console and a screenshot.",
            browser_open,
            {"url": text("Full address, on localhost"), "title": TITLE},
            ("url",),
        ),
        AgentTool(
            "browser_click",
            "Click something in the open page and look at the result.",
            browser_click,
            {"target": TARGET, "title": TITLE},
            ("target",),
            asks=True,
        ),
        AgentTool(
            "browser_fill",
            "Write in a field of the open page.",
            browser_fill,
            {"target": TARGET, "text": text("New value")},
            ("target", "text"),
        ),
        AgentTool(
            "save_plan",
            "Hand the plan to the user, in Markdown, when they asked for one.",
            save_plan,
            {"markdown": text("The whole plan, in Markdown")},
            ("markdown",),
        ),
    )
}
PLANNING = {"save_plan"}


def needs_approval(name: str, arguments: dict[str, Any]) -> bool:
    if name == "http_request" and str(arguments.get("method", "")).upper() in SAFE_METHODS:
        return False
    return TOOLS[name].asks


def inside(value: Any) -> Iterable[Any]:
    """What a value that was JSON holds, without the names."""
    if isinstance(value, dict):
        return value.values()
    return value if isinstance(value, list) else ()


class ToolError(WorkbenchError):
    """Said to the model as the result of its call: in English, and never translated."""


def checked(arguments: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """The arguments of a call, before anybody is asked. A null stands for one left out."""
    given = {key: value for key, value in arguments.items() if value is not None}
    for key, value in given.items():
        if any(IMPOSSIBLE.search(text) for text in texts(value)):
            reason = "a text holds a null, or half a character."
            raise ToolError(f"Wrong arguments: {key!r}: {reason}")
    try:
        jsonschema.validate(given, {**schema, "additionalProperties": False})
    except jsonschema.ValidationError as error:
        # The other messages repeat the whole value, that the model has already.
        reason = f"expected {error.validator}: {error.validator_value}"
        if error.validator in {"required", "additionalProperties"}:
            reason = error.message
        raise ToolError(f"Wrong arguments: {error.json_path}: {reason}") from error
    return given


def texts(value: Any) -> Iterator[str]:
    """Every text inside a value that was JSON, names included."""
    left = [value]
    while left:
        item = left.pop()
        if isinstance(item, str):
            yield item
        left += [*(item if isinstance(item, dict) else ()), *inside(item)]


async def call(task_id: int, permission_mode: str, name: str, arguments: dict[str, Any]) -> Answer:
    """Run a tool. The engine has already asked the user when the tool needs it."""
    if permission_mode == "plan" and name not in PLANNING:
        raise WorkbenchError("Plan mode: nothing runs until the user approves the plan.")
    task = await load(task_id)
    try:
        answer = await TOOLS[name].run(task, **arguments)
    except WorkbenchError as error:  # a debugger repeats what the program said
        raise WorkbenchError(storable(str(error))) from error
    except TimeoutError as error:
        raise WorkbenchError("The program did not answer in time.") from error
    return replace(answer, text=storable(answer.text))


async def release(task_id: int) -> None:
    """End of the turn: nothing that an agent started keeps running."""
    space = _workspaces.pop(task_id, None)
    if space is None:
        return
    if space.request:
        space.request.cancel()
    with contextlib.suppress(Exception):
        await end_debugger(space)
    if space.page:
        with contextlib.suppress(Exception):
            await space.page.close()
