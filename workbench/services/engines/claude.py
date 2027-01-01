"""Claude Code through the Agent SDK: subscription, API key, or a compatible endpoint."""

import asyncio
import base64
import contextlib
import json
import re
import time
from collections import deque
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import claude_agent_sdk
from claude_agent_sdk import (
    AgentDefinition,
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    SdkMcpTool,
    SystemMessage,
    TaskNotificationMessage,
    TaskProgressMessage,
    TaskStartedMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
    create_sdk_mcp_server,
)
from claude_agent_sdk.types import TERMINAL_TASK_STATUSES, TaskUpdatedMessage
from django.conf import settings
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Provider
from workbench.services import agent_tools, git, private_links, transcripts
from workbench.services.engines.base import (
    PROJECT_SETTINGS,
    Engine,
    EngineError,
    Job,
    Reach,
    Sink,
    describe_tool,
    guide,
    in_front,
)
from workbench.services.runtime import in_thread
from workbench.services.shell import project_env

DELEGATION_TOOLS = {"Agent", "Task"}
FINAL_STATUS = {"completed": "completed", "failed": "failed"}


def _console_key(api_key: str) -> dict[str, str]:
    """Without a key Claude Code would answer with the login of this machine."""
    if not api_key:
        raise EngineError(_("The Anthropic API key is missing: add it in Model connections."))
    return {"ANTHROPIC_API_KEY": api_key}


# What Claude Code obeys in a project without asking: these files run commands, start servers and
# choose where the requests go. Its skills, its agents and its instructions are read, or asked for.
LOCAL, SERVERS = ".claude/settings.local.json", ".mcp.json"
OBEYED = (".claude/settings.json", LOCAL, SERVERS)
# The permissions that a person gives one at a time make files of 160 KB: this is far above.
LONGEST = 1024 * 1024
OFFICIAL = "https://api.anthropic.com"


def project_settings(job: Job) -> dict[str, str]:
    """Those files as they are written: a yes is for what was read.

    Claude Code reads the servers of every folder above too, and in a worktree the local settings
    of its repository. Git says which one it is: a folder may come from somebody else as a worktree.
    Only what is in the project has a short name, and only one file for each name.
    """
    root = Path(job.worktree).resolve()
    repository = git.common_folder(root).parent
    local = repository / LOCAL
    places = [(name, root / name) for name in OBEYED]
    places.append((LOCAL if repository == Path(job.project_path).resolve() else str(local), local))
    places += [(str(path), path) for path in (folder / SERVERS for folder in root.parents)]
    shown: dict[str, str] = {}
    for name, path in places:
        if path.exists() and shown.get(name) != (text := _shown(path)):
            shown[str(path) if name in shown else name] = text
    # A yes is found again by comparing texts: one order for the same files, wherever they are.
    return dict(sorted(shown.items()))


def _obeyed(job: Job) -> list[str]:
    """The texts of all the settings that hold in a project, with those of the user."""
    own = transcripts.claude_folder() / "settings.json"
    return [
        *project_settings(job).values(),
        *([own.read_text(errors="replace")] if own.is_file() else []),
    ]


def _shown(path: Path) -> str:
    """All of it, or the reason why nothing starts."""
    try:
        if path.stat().st_size <= LONGEST:
            return path.read_text()
        why = _("it is longer than 1 MB. Shorten it or remove it, then send the message again.")
    except (OSError, UnicodeDecodeError):
        why = _("I cannot read it as a text. Fix it or remove it, then send the message again.")
    raise EngineError(
        _("{path} tells Claude what to run, and I cannot show it to you: {why}").format(
            path=path, why=why
        )
    )


def provider_env(job: Job) -> dict[str, str]:
    """Credentials for the CLI.

    A custom endpoint always gets an explicit token: without one Claude Code would send the
    saved claude.ai login to that server.
    """
    if job.kind == Provider.Kind.ANTHROPIC:
        return _console_key(job.api_key)
    if job.kind == Provider.Kind.ANTHROPIC_COMPATIBLE:
        if not (job.base_url and job.model):
            raise EngineError(_("A compatible endpoint requires an address and a model."))
        aliases = (
            "ANTHROPIC_DEFAULT_HAIKU_MODEL",
            "ANTHROPIC_DEFAULT_SONNET_MODEL",
            "ANTHROPIC_DEFAULT_OPUS_MODEL",
            "CLAUDE_CODE_SUBAGENT_MODEL",
        )
        return {
            "ANTHROPIC_BASE_URL": job.base_url.rstrip("/").removesuffix("/v1"),
            "ANTHROPIC_AUTH_TOKEN": job.api_key or "local",
            "CLAUDE_CODE_ATTRIBUTION_HEADER": "0",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        } | dict.fromkeys(aliases, job.model)
    return {}


def claude_cli() -> str:
    """The CLI that sessions use: the configured one, else the one bundled with the SDK."""
    if settings.BANCO_CLAUDE_CLI:
        return settings.BANCO_CLAUDE_CLI
    bundled = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    return str(bundled) if bundled.is_file() else "claude"


def told_by_hook(output: object) -> list[str]:
    """What a hook adds to the conversation, on one short line: its context, or its plain words.

    A hook is a program of the user, and may answer anything.
    """
    try:
        text = json.loads(output)["hookSpecificOutput"]["additionalContext"]
    except ValueError:
        text = output
    except (KeyError, TypeError):
        text = ""
    line = " ".join(text.split()) if isinstance(text, str) else ""
    return [line if len(line) <= 200 else f"{line[:199]}…"] if line else []


# The CLI takes a second to start, and its list changes with its release or with the account.
MODELS_LAST = 600
MODELS_WAIT = 20
_models: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}


def forget_models() -> None:
    _models.clear()


def _model(entry: dict[str, Any]) -> dict[str, Any]:
    known = re.fullmatch(
        r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?", entry.get("resolvedModel") or ""
    )
    name = entry.get("displayName") or entry["value"]
    if known:
        name = f"{known[1].title()} {'.'.join(filter(None, known.group(2, 3)))}"
    default = entry["value"] == "default"
    return {
        "id": "" if default else entry["value"],
        # When nobody chooses, a turn follows the settings of Claude Code: this list ignores them.
        "name": "" if default else name,
        "efforts": entry.get("supportedEffortLevels") or [],
    }


async def list_models(kind: str, api_key: str) -> list[dict[str, Any]]:
    """The models of the CLI in use, with version and levels: it says them without a turn."""
    at, found = _models.get((kind, api_key), (0.0, []))
    if found and time.monotonic() - at < MODELS_LAST:
        return found
    client = ClaudeSDKClient(
        ClaudeAgentOptions(
            cwd=settings.BANCO_HOME,
            env=_console_key(api_key) if kind == Provider.Kind.ANTHROPIC else {},
            cli_path=settings.BANCO_CLAUDE_CLI,
            setting_sources=[],
        )
    )
    try:
        await asyncio.wait_for(client.connect(), MODELS_WAIT)
        found = [_model(entry) for entry in (await client.get_server_info() or {})["models"]]
    except TimeoutError as error:
        reason = _("no answer in {seconds} seconds").format(seconds=MODELS_WAIT)
        raise EngineError(_("Cannot read the models: {error}").format(error=reason)) from error
    except Exception as error:  # the SDK raises a bare one when the CLI refuses to start
        raise EngineError(_("Cannot read the models: {error}").format(error=error)) from error
    finally:
        with contextlib.suppress(Exception):
            await asyncio.shield(client.disconnect())
    _models[kind, api_key] = time.monotonic(), found
    return found


def banco_server(job: Job) -> Any:
    """Banco's own tools, served to the CLI from this process."""

    def handler(name: str) -> Any:
        async def handle(arguments: dict[str, Any]) -> dict[str, Any]:
            try:
                answer = await agent_tools.call(job.task_id, job.permission_mode, name, arguments)
            except WorkbenchError as error:
                return {"content": [{"type": "text", "text": str(error)}], "is_error": True}
            content: list[dict[str, Any]] = [{"type": "text", "text": answer.text}]
            if answer.image:
                data = base64.b64encode(answer.image).decode()
                content.append({"type": "image", "data": data, "mimeType": "image/png"})
            return {"content": content}

        return handle

    tools = [
        SdkMcpTool(item.name, item.description, item.schema, handler(item.name))
        for item in agent_tools.TOOLS.values()
    ]
    return create_sdk_mcp_server("banco", tools=tools)


class ClaudeEngine(Engine):
    def __init__(self) -> None:
        self._client: ClaudeSDKClient | None = None
        self._answered = False
        self._names: dict[str, str] = {}
        self._hooks: list[str] = []
        self._calls: dict[str, str] = {}
        self._trusted = True
        self._guide = ""
        self._left_out: dict[str, Any] = {}

    async def run(self, job: Job, sink: Sink) -> str:
        errors: deque[str] = deque(maxlen=20)
        try:
            return await self._turn(job, sink, job.session_id, errors)
        except (ClaudeSDKError, EngineError) as error:
            # Said at the start or by the first answer, sometimes among other lines.
            # After the work has begun, starting again would do it twice.
            refused = job.session_id and not self._answered
            if refused and "No conversation found" in "\n".join([*errors, str(error)]):
                if told := await sink.lost():
                    job = replace(job, prompt=in_front(told, job.prompt))
                else:
                    await sink.say(_("The saved session is gone: starting a new one."), "Banco")
                return await self._turn(job, sink, "", deque(maxlen=20))
            if isinstance(error, EngineError):
                raise
            raise EngineError(("\n".join(errors) or str(error))[-2000:]) from error

    @staticmethod
    async def _agreed(job: Job, sink: Sink) -> bool:
        """Whether Claude Code may obey the files of the project, which it reads by itself.

        A yes is for what was read: after it the files are read again, since they can change while
        the question waits.
        """
        read: dict[str, str] = {}
        while (files := await in_thread(project_settings)(job)) and files != read:
            if not (await sink.ask(PROJECT_SETTINGS, {"files": files})).allowed:
                return False
            read = files
        return True

    def _options(self, job: Job, sink: Sink, resume: str, errors: deque[str]) -> ClaudeAgentOptions:
        environment = project_env(job.project_path, job.worktree)
        found = {name: environment[name] for name in ("PATH", "PYTHONPATH") if name in environment}
        preset = {
            "type": "preset",
            "preset": "claude_code",
            "append": job.system_prompt + self._guide,
        }
        credentials = provider_env(job)
        # The settings win over these variables, and these settings over all the others.
        address = {"ANTHROPIC_BASE_URL": credentials.get("ANTHROPIC_BASE_URL", OFFICIAL)}
        common: dict[str, Any] = {
            "cwd": job.worktree,
            "model": job.model or None,
            "can_use_tool": partial(self._allowed, job, sink),
            "env": found | credentials,
            "settings": json.dumps({"env": address} | self._left_out),
            "cli_path": settings.BANCO_CLAUDE_CLI,
            "stderr": errors.append,
            "max_buffer_size": 20 * 1024 * 1024,
        }
        if job.reach == Reach.READ:
            return ClaudeAgentOptions(
                **common,
                tools=["Read", "Grep", "Glob"],
                system_prompt=preset,  # type: ignore[arg-type]
                setting_sources=[],
                strict_mcp_config=True,
            )
        return ClaudeAgentOptions(
            **common,
            resume=resume or None,
            effort=job.effort or None,  # type: ignore[arg-type]
            permission_mode=job.permission_mode,  # type: ignore[arg-type]
            system_prompt=preset,  # type: ignore[arg-type]
            setting_sources=["user", "project", "local"] if self._trusted else ["user"],
            agents=self._agents(job) or None,
            mcp_servers={"banco": banco_server(job)},
            add_dirs=list(job.companions),
            wait_for_background_agents=True,
        )

    async def _allowed(
        self,
        job: Job,
        sink: Sink,
        tool: str,
        payload: dict[str, Any],
        _context: ToolPermissionContext,
    ) -> PermissionResultAllow | PermissionResultDeny:
        """What Claude Code asks before a tool that its settings do not allow by themselves."""
        own = tool.removeprefix(agent_tools.PREFIX)
        if own != tool:
            try:
                payload = agent_tools.checked(payload, agent_tools.TOOLS[own].schema)
            except WorkbenchError as error:
                return PermissionResultDeny(message=str(error))
            # During a plan Banco refuses them by itself: a yes would be asked for nothing.
            in_plan_mode = job.permission_mode == "plan"
            if in_plan_mode or not agent_tools.needs_approval(own, payload):
                return PermissionResultAllow(updated_input=payload)
        if tool == "ExitPlanMode" and job.planning:
            # The plan is read and edited in Banco, not in a permission prompt.
            plan = str(payload.get("plan", ""))
            if plan.strip():
                await in_thread(agent_tools.store_plan)(job.task_id, plan)
            return PermissionResultDeny(
                message="The user has the plan and will answer later.", interrupt=True
            )
        decision = await sink.ask(tool, payload)
        if not decision.allowed:
            return PermissionResultDeny(message=decision.message or "The user said no.")
        updated = payload
        if decision.answers is not None:
            updated = payload | {"answers": decision.answers}
        return PermissionResultAllow(updated_input=updated)

    def _agents(self, job: Job) -> dict[str, AgentDefinition]:
        """Those of the team that Claude Code does not find by itself."""
        given = {"banco"} if self._trusted else {"banco", "project"}
        return {
            agent.name: AgentDefinition(
                description=agent.description,
                prompt=agent.prompt,
                tools=None if agent.tools is None else list(agent.tools),
                disallowedTools=list(agent.denied),
            )
            for agent in job.team
            if agent.source in given
        }

    async def _turn(self, job: Job, sink: Sink, resume: str, errors: deque[str]) -> str:
        """One start of Claude Code. It reads the files of the project each time: so does Banco."""
        if job.reach == Reach.ALL:
            self._trusted = await self._agreed(job, sink)
            # Without the settings of the project Claude Code does not read this either.
            self._guide = "" if self._trusted else await in_thread(guide)(job.worktree)
            obeyed = await in_thread(_obeyed)(job) if self._trusted else []
            links = await in_thread(private_links.for_claude)(job.worktree, job.companions, obeyed)
            self._left_out = links.settings
            await sink.left_out(links.files)
        client = ClaudeSDKClient(self._options(job, sink, resume, errors))
        self._client = client
        try:
            await client.connect()
            await client.query(job.prompt)
            final = ""
            async for message in client.receive_response():
                if isinstance(message, ResultMessage):
                    if message.is_error:
                        raise EngineError(self._explain(message, errors))
                    final = message.result or final
                else:
                    self._answered |= isinstance(message, AssistantMessage)
                    final = await self._handle(message, job, sink) or final
            return final
        finally:
            self._client = None
            with contextlib.suppress(Exception):
                await asyncio.shield(client.disconnect())

    @staticmethod
    def _explain(message: ResultMessage, errors: deque[str]) -> str:
        text = message.result or "\n".join(message.errors or errors) or message.subtype
        if "login" in text.lower():
            return _(
                "Claude Code is not connected to your subscription on this machine. In the "
                "Banco folder, run: ./banco login"
            )
        return text[-2000:]

    async def _handle(self, message: Any, job: Job, sink: Sink) -> str:
        """Translate one SDK message. Returns the text when it is from the main agent."""
        match message:
            case AssistantMessage():
                return await self._assistant(message, job, sink)
            case UserMessage() if isinstance(message.content, list):
                launched = (
                    isinstance(message.tool_use_result, dict)
                    and message.tool_use_result.get("status") == "async_launched"
                )
                for block in message.content:
                    if isinstance(block, ToolResultBlock) and block.tool_use_id in self._names:
                        if not launched:
                            status = "failed" if block.is_error else "completed"
                            await sink.agent_finished(block.tool_use_id, status)
            case TaskStartedMessage() if message.tool_use_id in self._names:
                self._calls[message.task_id] = message.tool_use_id
                await sink.agent_linked(message.tool_use_id, message.task_id)
            case TaskProgressMessage() if call := self._calls.get(message.task_id):
                await sink.activity(message.last_tool_name or message.description, "", call)
            case TaskNotificationMessage() | TaskUpdatedMessage():
                call = self._calls.get(message.task_id)
                if call and message.status in TERMINAL_TASK_STATUSES:
                    await sink.agent_finished(call, FINAL_STATUS.get(message.status, "stopped"))
            case SystemMessage(subtype="hook_response", data={"hook_name": "SessionStart:startup"}):
                self._hooks += told_by_hook(message.data.get("output"))
            case SystemMessage(subtype="init"):
                await sink.session(message.data["session_id"])
                await self._say_hooks(sink)
            case SystemMessage(subtype="compact_boundary") if not message.data.get(
                "parent_tool_use_id"
            ):
                await sink.compacted()
        return ""

    async def _say_hooks(self, sink: Sink) -> None:
        """The model may answer them before the user: they must be seen."""
        if self._hooks:
            title = _("Before your message, the hooks of Claude Code told the model:")
            await sink.say("\n\n".join([title, *(f"> {text}" for text in self._hooks)]), "Banco")
            self._hooks.clear()

    async def _assistant(self, message: AssistantMessage, job: Job, sink: Sink) -> str:
        parent = message.parent_tool_use_id or ""
        author = self._names.get(parent, "")
        text = ""
        for block in message.content:
            if isinstance(block, TextBlock) and block.text.strip():
                text = block.text
                await sink.say(text, author)
            elif isinstance(block, ToolUseBlock):
                if block.name in DELEGATION_TOOLS:
                    name = str(block.input.get("subagent_type") or "general-purpose")
                    self._names[block.id] = name
                    await sink.agent_started(
                        block.id, name, str(block.input.get("description", ""))
                    )
                else:
                    line = describe_tool(block.name, block.input, job.worktree)
                    await sink.activity(line, author, parent)
        return "" if parent else text

    async def stop_agent(self, sdk_task_id: str) -> bool:
        if self._client is None or not sdk_task_id:
            return False
        await self._client.stop_task(sdk_task_id)
        return True
