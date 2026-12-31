"""A small coding agent for any OpenAI-compatible endpoint: LM Studio, Ollama, cloud APIs."""

import asyncio
import json
import math
import os
import re
from collections.abc import Awaitable, Callable
from fnmatch import fnmatchcase
from functools import partial
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.services import agent_tools, private_links, vault
from workbench.services.agent_tools import ToolError
from workbench.services.engines.base import (
    CHARS_PER_TOKEN,
    HANDOFF,
    HANDOFF_SHARE,
    AgentSpec,
    Engine,
    EngineError,
    Job,
    Reach,
    Sink,
    describe_tool,
    guide,
)
from workbench.services.git import ask
from workbench.services.modules import LINE_END, held, inside_git, replace
from workbench.services.runtime import in_thread
from workbench.services.shell import project_env, stream
from workbench.text import storable

MAX_STEPS = 80
MAX_AGENT_STEPS = 40
TOOL_OUTPUT_LIMIT = 16_000
# No tool needs more than four levels, and the database cannot save a thousand.
MAX_DEPTH = 20
OMITTED = "[Old output removed to save context. Read it again if you need it.]"

RULES = """\
You are a senior software engineer working with tools. Look at the code before you change it, make \
focused changes, and verify them. Paths are relative to the working directory. Call tools instead \
of describing what you would do. When the work is done, answer without calling tools."""


def tool(name: str, description: str, required: list[str], **properties: str) -> dict[str, Any]:
    kinds = {"start": "integer", "limit": "integer"}
    schema = {
        key: {"type": kinds.get(key, "string"), "description": text}
        for key, text in properties.items()
    }
    parameters = {"type": "object", "properties": schema, "required": required}
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


TOOLS = [
    tool(
        "list_files",
        "List project files, optionally only those containing a text in the path.",
        [],
        contains="Text the path must contain",
    ),
    tool(
        "search",
        "Search a regular expression in the project files.",
        ["pattern"],
        pattern="Extended regular expression",
        path="Limit to this file or folder",
    ),
    tool(
        "read_file",
        "Read a text file with line numbers.",
        ["path"],
        path="File path",
        start="First line, from 1",
        limit="How many lines",
    ),
    tool(
        "write_file",
        "Create a new file, or replace one entirely.",
        ["path", "content"],
        path="File path",
        content="Full content",
    ),
    tool(
        "edit_file",
        "Change an existing file: replace an exact text, which must appear only once.",
        ["path", "old_text", "new_text"],
        path="File path",
        old_text="Exact current text",
        new_text="New text",
    ),
    tool(
        "run_command",
        "Run a shell command in the working directory.",
        ["command"],
        command="Shell command",
    ),
]
TOOLS += [
    {
        "type": "function",
        "function": {
            "name": item.name,
            "description": item.description,
            "parameters": item.schema,
        },
    }
    for item in agent_tools.TOOLS.values()
]
TOOLS.append(
    {
        "type": "function",
        "function": {
            "name": "ask_user",
            "description": "Ask the user to choose when the job is ambiguous and it matters.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "options": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["question", "options"],
            },
        },
    }
)


SCHEMAS = {item["function"]["name"]: item["function"]["parameters"] for item in TOOLS}
READING = {"list_files", "search", "read_file"}


# The names that the file of an agent uses are those of Claude Code, where the tools of Banco
# come from a server.
SERVER = agent_tools.PREFIX.removesuffix("__")
CALLED = {
    "list_files": {"Glob", "LS"},
    "search": {"Grep"},
    "read_file": {"Read"},
    "write_file": {"Write"},
    "edit_file": {"Edit", "MultiEdit"},
    "run_command": {"Bash"},
    "ask_user": {"AskUserQuestion"},
} | {name: {agent_tools.PREFIX + name, SERVER} for name in agent_tools.TOOLS}


def tools_of(agent: AgentSpec) -> set[str]:
    """What an agent may use. A rule for some commands, Bash(git diff *), counts for all."""

    def named(rules: tuple[str, ...]) -> set[str]:
        plain = {rule.partition("(")[0] for rule in rules}
        return {
            own
            for own, called in CALLED.items()
            if any(fnmatchcase(name, rule) for name in called for rule in plain)
        }

    given = set(CALLED) if agent.tools is None else named(agent.tools)
    return given - named(agent.denied)


def allowed(job: Job) -> set[str]:
    """What the whole job may use: no agent of its team has more."""
    return set(SCHEMAS) if job.reach == Reach.ALL else READING


class Toolbox:
    """Executes tool calls, confined to the worktree and subject to the user's approval."""

    def __init__(self, job: Job, sink: Sink, given: set[str]) -> None:
        self.job, self.sink, self.given = job, sink, given
        self.root = Path(job.worktree).resolve()
        self.roots = [self.root, *(Path(path).resolve() for path in job.companions)]

    def owner(self, target: Path) -> Path:
        """The worktree that holds a path."""
        for root in self.roots:
            if target.is_relative_to(root) and not inside_git(target.relative_to(root)):
                return root
        raise ToolError("Path outside the working directory.")

    def path(self, value: str) -> Path:
        target = (self.root / value).resolve()
        self.owner(target)
        return target

    async def allow(self, name: str, payload: dict[str, Any], *, edits: bool) -> None:
        mode = self.job.permission_mode
        if mode == "plan":
            raise ToolError("Plan mode: do not change anything, describe the plan instead.")
        if edits and mode == "acceptEdits":
            return
        decision = await self.sink.ask(name, payload)
        if not decision.allowed:
            raise ToolError(decision.message or "The user did not allow this action.")

    async def execute(self, name: str, arguments: dict[str, Any]) -> str:
        handlers: dict[str, Callable[..., Awaitable[str]]] = {
            "list_files": self.list_files,
            "search": self.search,
            "read_file": self.read_file,
            "write_file": self.write_file,
            "edit_file": self.edit_file,
            "run_command": self.run_command,
            "ask_user": self.ask_user,
        }
        if name not in self.given:
            raise ToolError(f"Unknown tool: {name}")
        arguments = agent_tools.checked(arguments, SCHEMAS[name])
        if name in agent_tools.TOOLS:
            return await self.banco_tool(name, arguments)
        try:
            return await handlers[name](**arguments)
        except OSError as error:
            raise ToolError(f"{type(error).__name__}: {error.strerror}") from error
        except UnicodeDecodeError as error:
            raise ToolError("The file is not UTF-8 text.") from error

    async def banco_tool(self, name: str, arguments: dict[str, Any]) -> str:
        if agent_tools.needs_approval(name, arguments):
            await self.allow(name, arguments, edits=False)
        mode = self.job.permission_mode
        return (await agent_tools.call(self.job.task_id, mode, name, arguments)).text

    async def ask_user(self, question: str, options: list[str]) -> str:
        choices = [{"label": str(option)} for option in options]
        payload = {"questions": [{"question": question, "options": choices}]}
        decision = await self.sink.ask("AskUserQuestion", payload)
        if not decision.allowed:
            raise ToolError("The user did not answer.")
        return "\n".join((decision.answers or {}).values()) or "No preference."

    async def list_files(self, contains: str = "") -> str:
        files = []
        for root in self.roots:
            result = await in_thread(ask)(root, "ls-files", "-co", "--exclude-standard")
            names = [
                item for item in result.stdout.splitlines() if contains.lower() in item.lower()
            ]
            files += names if root == self.root else [str(root / item) for item in names]
        rest = f"\n... {len(files) - 400} more" if len(files) > 400 else ""
        return "\n".join(files[:400]) + rest or "No files."

    async def search(self, pattern: str, path: str = ".") -> str:
        place = self.path(path)
        root = self.owner(place)
        target = str(place.relative_to(root))
        command = "grep", "-nIE", "--untracked", "-e", pattern, "--", target
        result = await in_thread(ask)(root, *command)
        if result.returncode > 1:
            raise ToolError(result.stderr.strip())
        return result.stdout or "No matches."

    async def read_file(self, path: str, start: int = 1, limit: int = 400) -> str:
        with self.path(path).open(errors="replace") as handle:
            lines = [line.rstrip("\n") for line in handle]
        first = max(int(start), 1)  # 3.0 is an integer too
        chosen = lines[first - 1 : first - 1 + int(limit)]
        body = "\n".join(f"{number}\t{line}" for number, line in enumerate(chosen, first))
        return f"{body}\n({len(lines)} lines in total)"

    async def write_file(self, path: str, content: str) -> str:
        target = self.path(path)
        before = held(target)
        written = like(content, (before or b"").decode(errors="replace")).encode()
        await self.allow("write_file", {"path": path, "content": content}, edits=True)
        self.put(target, written, before)
        return "Written."

    async def edit_file(self, path: str, old_text: str, new_text: str) -> str:
        target = self.path(path)
        edited(target.read_bytes(), old_text, new_text)  # nothing to ask, when it cannot be made
        payload = {"path": path, "old_text": old_text, "new_text": new_text}
        await self.allow("edit_file", payload, edits=True)
        now = target.read_bytes()  # the answer may come after hours
        self.put(target, edited(now, old_text, new_text), now)
        return "Edited."

    def put(self, target: Path, content: bytes, before: bytes | None) -> None:
        if not replace(target, content, before):
            raise ToolError("The file has changed in the meantime. Read it again.")

    async def run_command(self, command: str) -> str:
        await self.allow("run_command", {"command": command}, edits=False)
        env = project_env(self.job.project_path, self.job.worktree)
        code, output = await stream(command, self.root, env, timeout=600)
        return f"Exit code {code}\n{output}"


def read_arguments(text: str) -> dict[str, Any]:
    """What the model wrote, if it can be shown and saved: JSON allows more than that."""
    deep = "Arguments are nested too deep."
    try:
        arguments = json.loads(text or "{}")
    except RecursionError as error:
        raise ToolError(deep) from error
    except ValueError as error:  # a number of too many digits is not a JSONDecodeError
        raise ToolError(f"invalid JSON arguments ({error}).") from error
    if not isinstance(arguments, dict):
        raise ToolError("Arguments must be a JSON object.")
    level: list[Any] = [arguments]
    for _depth in range(MAX_DEPTH):
        if any(isinstance(item, float) and not math.isfinite(item) for item in level):
            raise ToolError("Arguments hold a number that is not finite.")
        level = [child for item in level for child in agent_tools.inside(item)]
    if level:
        raise ToolError(deep)
    return arguments


def edited(content: bytes, old: str, new: str) -> bytes:
    """What a file becomes when `old`, which must be there once, gives its place to `new`.

    The model is shown lines, not how they end: a line end of `old` stands for any.
    """
    text = content.decode()
    lines = map(re.escape, LINE_END.split(old))
    places = list(re.finditer(LINE_END.pattern.join(lines), text)) if old else []
    if not places:
        raise ToolError("old_text not found. Read the file and copy the exact text.")
    if len(places) > 1:
        raise ToolError(f"old_text appears {len(places)} times: add context.")
    place = places[0]
    ends = place[0] if LINE_END.search(place[0]) else text
    return f"{text[: place.start()]}{like(new, ends)}{text[place.end() :]}".encode()


def like(text: str, other: str) -> str:
    """The text with the line ends of the other one, if those are all alike.

    A lone \\r ends a line only where nothing else does. In the new text it always stays.
    """
    ends = set(re.findall("\r?\n", other) or re.findall("\r", other))
    return re.sub("(?<!\r)\r?\n", ends.pop(), text) if len(ends) == 1 else text


def clip(text: str) -> str:
    if len(text) <= TOOL_OUTPUT_LIMIT:
        return text
    half = TOOL_OUTPUT_LIMIT // 2
    return f"{text[:half]}\n... {len(text) - 2 * half} characters omitted ...\n{text[-half:]}"


def repair(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Close tool calls left open by an interruption: endpoints reject dangling ones."""
    answered = {item.get("tool_call_id") for item in history if item["role"] == "tool"}
    fixed: list[dict[str, Any]] = []
    for item in history:
        fixed.append(item)
        for call in item.get("tool_calls") or []:
            if call["id"] not in answered:
                fixed.append(
                    {"role": "tool", "tool_call_id": call["id"], "content": "Interrupted."}
                )
    return fixed


def fit(messages: list[dict[str, Any]], context_tokens: int) -> list[dict[str, Any]]:
    """Drop the oldest tool outputs, then the oldest turns, until the context has room.

    The first message, the request that is running and the last step always stay.
    """
    budget = int(context_tokens * CHARS_PER_TOKEN * 0.75)
    fitted = [dict(item) for item in messages]

    def size() -> int:
        return sum(len(json.dumps(item, ensure_ascii=False)) for item in fitted)

    for item in fitted[1:-6]:
        if size() <= budget:
            return fitted
        if item["role"] == "tool":
            item["content"] = OMITTED
    asked = next((item for item in reversed(fitted) if item["role"] == "user"), None)
    while size() > budget and len(fitted) > 2:
        start = 3 if fitted[2] is asked else 2
        end = start + 1
        # The outputs go with their call: endpoints reject one without the other.
        while end < len(fitted) and fitted[end]["role"] == "tool":
            end += 1
        if end >= len(fitted):
            break
        del fitted[start:end]
    return fitted


class _Cut:
    """The handoff in the place of the messages that left the history of a turn."""

    def __init__(self, sink: Sink, context_tokens: int) -> None:
        self.sink, self.context_tokens = sink, context_tokens
        self.kept, self.handoff = -1, ""

    async def told(
        self, messages: list[dict[str, Any]], history: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        # The room is taken before the handoff is written: it tells what the cut leaves out.
        room = int(self.context_tokens * CHARS_PER_TOKEN * HANDOFF_SHARE)
        opening, _room, *rest = fit(
            [messages[0], {"role": "user", "content": "x" * room}, *history], self.context_tokens
        )
        kept = sum(item["role"] == "user" and HANDOFF not in item for item in rest)
        # Writing it reads the files with git: again only when something more has left.
        if kept != self.kept:
            self.kept, self.handoff = kept, await self.sink.overflow(rest)
        if not self.handoff:
            return messages
        return [opening, {"role": "user", "content": self.handoff}, *rest]


def strip_reasoning(text: str) -> str:
    return re.sub(r"<think>.*?(</think>|\Z)", "", text, flags=re.DOTALL).strip()


class OpenAIEngine(Engine):
    def __init__(self) -> None:
        self._agents: dict[str, asyncio.Task[str]] = {}

    async def run(self, job: Job, sink: Sink) -> str:
        if not job.base_url:
            raise EngineError(_("The API address is missing: add it in Model connections."))
        if not job.model:
            raise EngineError(_("Choose a model for this provider."))
        headers = _headers(job.api_key)
        timeout = httpx.Timeout(1800, connect=10)
        async with httpx.AsyncClient(headers=headers, timeout=timeout) as client:
            history = [*repair(job.history), {"role": "user", "content": job.prompt}]
            system = f"{RULES}\n\n{job.system_prompt}"
            if job.reach == Reach.ALL:
                system += await in_thread(guide)(job.worktree)
                await sink.left_out(await in_thread(private_links.for_banco)(job.worktree))
            given = allowed(job)
            return await self._loop(client, job, sink, system, history, MAX_STEPS, given)

    async def _loop(
        self,
        client: httpx.AsyncClient,
        job: Job,
        sink: Sink,
        system: str,
        history: list[dict[str, Any]],
        steps: int,
        given: set[str],
        agent: str = "",
        call_id: str = "",
    ) -> str:
        main = not agent
        toolbox = Toolbox(job, sink, given)
        tools = [item for item in TOOLS if item["function"]["name"] in given]
        if main and job.team:
            tools.append(self._delegate_tool(job.team))
        cut = _Cut(sink, job.context_tokens) if main else None
        for _step in range(steps):
            if main:
                await sink.history(history)
            messages = fit([{"role": "system", "content": system}, *history], job.context_tokens)
            if cut and len(messages) <= len(history):
                messages = await cut.told(messages, history)
            reply = await self._complete(client, job, messages, tools)
            calls = reply.get("tool_calls") or []
            text = strip_reasoning(reply.get("content") or "")
            entry: dict[str, Any] = {"role": "assistant", "content": text}
            if calls:
                for call in calls:
                    call["id"] = call.get("id") or f"call_{uuid4().hex[:12]}"
                entry["tool_calls"] = [
                    {"id": call["id"], "type": "function", "function": call["function"]}
                    for call in calls
                ]
            history.append(entry)
            if text:
                await sink.say(text, agent)
            if not calls:
                if main:
                    await sink.history(history)
                return text
            if main:
                await sink.history(history)
            history.extend(await self._execute(client, job, sink, toolbox, calls, agent, call_id))
        raise EngineError(_("The model did not finish within {steps} steps.").format(steps=steps))

    async def _execute(
        self,
        client: httpx.AsyncClient,
        job: Job,
        sink: Sink,
        toolbox: Toolbox,
        calls: list[dict[str, Any]],
        agent: str,
        call_id: str,
    ) -> list[dict[str, Any]]:
        """Subagents run in parallel, everything else in order."""
        one = partial(self._answer, client, job, sink, toolbox, agent, call_id)
        delegated = {
            call["id"]: asyncio.create_task(one(call))
            for call in calls
            if call["function"]["name"] == "delegate"
        }
        results: dict[str, str] = {}
        try:
            for call in calls:
                if call["id"] not in delegated:
                    results[call["id"]] = await one(call)
            for key, pending in delegated.items():
                results[key] = await pending
        finally:
            for pending in delegated.values():
                pending.cancel()
        return [
            {"role": "tool", "tool_call_id": call["id"], "content": results[call["id"]]}
            for call in calls
        ]

    async def _answer(
        self,
        client: httpx.AsyncClient,
        job: Job,
        sink: Sink,
        toolbox: Toolbox,
        agent: str,
        call_id: str,
        call: dict[str, Any],
    ) -> str:
        """What a call gives back to the model, its own mistakes included."""
        name = call["function"]["name"]
        try:
            arguments = read_arguments(call["function"].get("arguments", ""))
            if name == "delegate" and not agent:
                return await self._delegate(client, job, sink, call["id"], arguments)
            await sink.activity(describe_tool(name, arguments), agent, call_id)
            return clip(await toolbox.execute(name, arguments))
        except WorkbenchError as error:
            return clip(f"Error: {error}")

    @staticmethod
    def _delegate_tool(team: list[AgentSpec]) -> dict[str, Any]:
        roles = "; ".join(f"{agent.name}: {agent.description}" for agent in team)
        return tool(
            "delegate",
            "Give a self-contained job to a subagent and get its report. Several calls in the "
            f"same reply run in parallel. Agents: {roles}",
            ["agent", "job"],
            agent="Agent name",
            job="Complete instructions for the agent",
        )

    async def _delegate(
        self,
        client: httpx.AsyncClient,
        job: Job,
        sink: Sink,
        call_id: str,
        arguments: dict[str, Any],
    ) -> str:
        schema = self._delegate_tool(job.team)["function"]["parameters"]
        arguments = agent_tools.checked(arguments, schema)
        spec = next((item for item in job.team if item.name == arguments["agent"]), None)
        assignment = arguments["job"]
        if spec is None or not assignment:
            raise ToolError("Unknown agent or empty job.")
        await sink.agent_started(call_id, spec.name, assignment[:300])
        await sink.agent_linked(call_id, call_id)
        system = f"{RULES}\n\n{spec.prompt}\n\nReport your result to the coordinator."
        history = [{"role": "user", "content": assignment}]
        steps, given = MAX_AGENT_STEPS, tools_of(spec) & allowed(job)
        run = asyncio.create_task(
            self._loop(client, job, sink, system, history, steps, given, spec.name, call_id)
        )
        self._agents[call_id] = run
        try:
            report = await run
        except asyncio.CancelledError:
            if not run.cancelled():
                run.cancel()
            await sink.agent_finished(call_id, "stopped")
            current = asyncio.current_task()
            if current and current.cancelling():
                raise
            return "The user stopped this agent."
        except EngineError as error:
            await sink.agent_finished(call_id, "failed")
            return f"Error: {error}"
        finally:
            self._agents.pop(call_id, None)
        await sink.agent_finished(call_id, "completed")
        return clip(report)

    async def stop_agent(self, sdk_task_id: str) -> bool:
        run = self._agents.get(sdk_task_id)
        return bool(run and run.cancel())

    async def _complete(
        self,
        client: httpx.AsyncClient,
        job: Job,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        url = f"{job.base_url.rstrip('/')}/chat/completions"
        known = [{key: item[key] for key in item if key != HANDOFF} for item in messages]
        body = {"model": job.model, "messages": known} | ({"tools": tools} if tools else {})
        for attempt in range(4):
            try:
                response = await client.post(url, json=body)
            except httpx.ConnectError as error:
                raise EngineError(
                    _(
                        "{address} is not responding. With LM Studio, start the local server."
                    ).format(address=job.base_url)
                ) from error
            except httpx.HTTPError as error:
                raise EngineError(
                    _("Connection interrupted: {error}").format(error=type(error).__name__)
                ) from error
            if response.status_code in {429, 500, 502, 503, 529} and attempt < 3:
                await asyncio.sleep(float(os.environ.get("BANCO_RETRY_SECONDS", "2")) * 2**attempt)
                continue
            break
        if response.is_error:
            raise EngineError(
                _("The API replied {status}: {text}").format(
                    status=response.status_code, text=response.text[:800]
                )
            )
        try:
            return storable(response.json()["choices"][0]["message"])
        except (ValueError, KeyError, IndexError, RecursionError) as error:
            raise EngineError(
                _("Invalid response: {text}").format(text=response.text[:400])
            ) from error


def _headers(api_key: str) -> dict[str, str]:
    try:
        return {"Authorization": f"Bearer {vault.in_header(api_key) or 'local'}"}
    except WorkbenchError as error:
        raise EngineError(str(error)) from error


async def list_models(base_url: str, api_key: str) -> list[dict[str, Any]]:
    """The names a server gives. It does not say which levels of effort each one accepts."""
    headers = _headers(api_key)
    try:
        async with httpx.AsyncClient(headers=headers, timeout=10) as client:
            response = await client.get(f"{base_url.rstrip('/')}/models")
            response.raise_for_status()
            names = sorted(item["id"] for item in response.json()["data"])
            return [{"id": name, "name": name, "efforts": []} for name in names]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
        raise EngineError(_("Cannot read the models: {error}").format(error=error)) from error
