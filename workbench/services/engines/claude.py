"""Claude Code through the Agent SDK: subscription, API key, or a compatible endpoint."""

import asyncio
import contextlib
from collections import deque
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
    SystemMessage,
    TaskNotificationMessage,
    TaskProgressMessage,
    TaskStartedMessage,
    TextBlock,
    ToolPermissionContext,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from claude_agent_sdk.types import TERMINAL_TASK_STATUSES, TaskUpdatedMessage
from django.conf import settings

from workbench.models import Provider
from workbench.services.engines.base import Engine, EngineError, Job, Sink, describe_tool
from workbench.services.shell import project_env

DELEGATION_TOOLS = {"Agent", "Task"}
FINAL_STATUS = {"completed": "completed", "failed": "failed"}


def provider_env(job: Job) -> dict[str, str]:
    """Credentials for the CLI.

    A custom endpoint always gets an explicit token: without one Claude Code would send the
    saved claude.ai login to that server.
    """
    if job.kind == Provider.Kind.ANTHROPIC:
        if not job.api_key:
            raise EngineError("Manca la chiave API di Anthropic: aggiungila in Modelli.")
        return {"ANTHROPIC_API_KEY": job.api_key}
    if job.kind == Provider.Kind.ANTHROPIC_COMPATIBLE:
        if not (job.base_url and job.model):
            raise EngineError("Per un endpoint compatibile servono indirizzo e modello.")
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


class ClaudeEngine(Engine):
    def __init__(self) -> None:
        self._client: ClaudeSDKClient | None = None
        self._names: dict[str, str] = {}
        self._calls: dict[str, str] = {}

    async def run(self, job: Job, sink: Sink) -> str:
        errors: deque[str] = deque(maxlen=20)
        try:
            return await self._turn(job, sink, job.session_id, errors)
        except ClaudeSDKError as error:
            detail = "\n".join(errors) or str(error)
            if job.session_id and "No conversation found" in detail:
                await sink.say("La sessione salvata non c'è più: ne apro una nuova.", "Banco")
                return await self._turn(job, sink, "", errors)
            raise EngineError(detail[-2000:]) from error

    def _options(self, job: Job, sink: Sink, resume: str, errors: deque[str]) -> ClaudeAgentOptions:
        async def can_use_tool(
            tool: str, payload: dict[str, Any], context: ToolPermissionContext
        ) -> PermissionResultAllow | PermissionResultDeny:
            decision = await sink.ask(tool, payload)
            if not decision.allowed:
                return PermissionResultDeny(message=decision.message or "The user said no.")
            updated = payload
            if decision.answers is not None:
                updated = payload | {"answers": decision.answers}
            permissions = context.suggestions if decision.always else None
            return PermissionResultAllow(updated_input=updated, updated_permissions=permissions)

        own_agents = {
            agent.name: AgentDefinition(description=agent.description, prompt=agent.prompt)
            for agent in job.team
            if agent.source == "banco"
        }
        environment = project_env(job.project_path)
        return ClaudeAgentOptions(
            cwd=job.worktree,
            resume=resume or None,
            model=job.model or None,
            permission_mode=job.permission_mode,  # type: ignore[arg-type]
            can_use_tool=can_use_tool,
            system_prompt={
                "type": "preset",
                "preset": "claude_code",
                "append": job.system_prompt,
            },
            setting_sources=["user", "project", "local"],
            agents=own_agents or None,
            env={"PATH": environment["PATH"]} | provider_env(job),
            cli_path=settings.BANCO_CLAUDE_CLI,
            stderr=errors.append,
            max_buffer_size=20 * 1024 * 1024,
            wait_for_background_agents=True,
        )

    async def _turn(self, job: Job, sink: Sink, resume: str, errors: deque[str]) -> str:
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
                    final = await self._handle(message, job, sink) or final
            return final
        finally:
            self._client = None
            with contextlib.suppress(Exception):
                await asyncio.shield(client.disconnect())

    @staticmethod
    def _explain(message: ResultMessage, errors: deque[str]) -> str:
        text = message.result or "\n".join(errors) or message.subtype
        if "login" in text.lower():
            return (
                "Claude Code non è collegato al tuo abbonamento su questa macchina. "
                "Nella cartella di Banco esegui: ./banco login"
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
            case SystemMessage(subtype="init"):
                await sink.session(message.data["session_id"])
        return ""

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
