"""Contract between the session manager and the engines."""

import os
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from workbench.services.modules import own_file

CHARS_PER_TOKEN = 3.5
# The part of the context that a handoff may take.
HANDOFF_SHARE = 0.25
# In an entry of the history: Banco wrote it, for a model that does not remember the rest.
HANDOFF = "handoff"
INSTRUCTIONS = """\
You are working inside Banco, a review workbench. Your working directory is {place}. Rules:
- Work only inside this directory. Do not commit, push, switch branch or touch other worktrees: \
the user reviews the diff and commits from Banco.
- Tests, linters and type checks also run automatically when you finish. Run the relevant ones \
yourself before finishing when you can.
- Answer in the language the user writes in. Keep code, identifiers and commit messages in English.
- If you changed files, end your final answer with a conventional commit message in a fenced block \
whose language is `commit`: a `type(scope): summary` line, then a line starting with `CHANGE:` \
that explains the change. Never mention AI tools or co-authors in it.
"""

GUIDE = """\
Banco gives you extra tools, named debug_*, browser_*, http_request and record_command. Use them \
to prove things instead of guessing:
- To understand a bug, prefer debug_start with breakpoints, debug_step and debug_evaluate over \
adding prints or logs to the code.
- record_command, http_request, debug_evidence and browser_open with a title save evidence that \
the user reads next to the diff. For a bug, record the failure before you change the code and the \
same check after it. Keep titles short, in the language of the user.
"""
PLANNING = """\
The user wants a plan, not a change. Read the code first. If something that matters is ambiguous, \
ask the user before you write. Then call the banco tool save_plan with the whole plan in Markdown, \
in the language of the user: goal, what you found in the code with file paths, the steps in order, \
data and API changes, tests, risks and what stays out. Add a Mermaid diagram only where it helps. \
After save_plan end your turn with one sentence. Do not change any file.
"""
RESTORED = "Note: I restored the files to an earlier state. Read them again."
WORKTREE = "a dedicated git worktree on branch {branch}"
OWN_FOLDER = (
    "the user's own project folder, on branch {branch}. It may hold uncommitted work of theirs: "
    "build on it, never discard or stash it"
)


@dataclass(frozen=True)
class AgentSpec:
    name: str
    description: str
    prompt: str
    source: str = "banco"
    # What its file gives and takes away, by the names of Claude Code. None gives every tool.
    tools: tuple[str, ...] | None = None
    denied: tuple[str, ...] = ()


# What Banco asks before an engine obeys the settings that come with a project.
PROJECT_SETTINGS = "project_settings"


class Reach(StrEnum):
    """What a model may touch in a turn."""

    ALL = "all"
    READ = "read"


@dataclass(frozen=True)
class Job:
    """Everything an engine needs for one turn, detached from the database."""

    task_id: int
    prompt: str
    worktree: str
    project_path: str
    branch: str
    kind: str
    base_url: str
    api_key: str
    model: str
    context_tokens: int
    permission_mode: str
    session_id: str
    instructions: str
    team: list[AgentSpec] = field(default_factory=list)
    history: list[dict[str, Any]] = field(default_factory=list)
    in_place: bool = False
    # Worktrees of other repositories that belong to the same job.
    companions: list[str] = field(default_factory=list)
    planning: bool = False
    effort: str = ""
    # A reviewer or a judge: nothing of the user's settings, of the project's or of Banco's tools
    # reaches it, so no text that it reads can make it act.
    reach: Reach = Reach.ALL

    @property
    def system_prompt(self) -> str:
        place = OWN_FOLDER if self.in_place else WORKTREE
        parts = [INSTRUCTIONS.format(place=place.format(branch=self.branch)), GUIDE]
        if self.companions:
            folders = "\n".join(f"- {path}" for path in self.companions)
            parts.append(
                "This job spans several repositories. You may also read and change these "
                "worktrees, with absolute paths; each one is reviewed and committed on its own. "
                f"Keep their contracts consistent:\n{folders}"
            )
        if self.instructions:
            parts.append(f"Project instructions:\n{self.instructions}")
        if self.team:
            names = ", ".join(agent.name for agent in self.team)
            parts.append(
                f"The user assembled this team of subagents: {names}. Coordinate them: delegate "
                "each part to the best suited one, in parallel when the parts are independent, "
                "and check their results before you finish."
            )
        return "\n\n".join(parts)


def guide(worktree: str) -> str:
    """What the project asks of whoever works on it, for an engine that does not read it."""
    path = own_file(worktree, "CLAUDE.md")
    if path is None:
        return ""
    with path.open(errors="replace") as file:
        return f"\n\nCLAUDE.md:\n{file.read(12_000)}"


@dataclass(frozen=True)
class Decision:
    allowed: bool
    always: bool = False
    message: str = ""
    answers: dict[str, str] | None = None


class Sink(Protocol):
    """Where an engine reports progress. Implemented by the session manager."""

    async def session(self, session_id: str) -> None: ...
    async def lost(self) -> str:
        """The saved session is gone. Returns the handoff the model starts from, if there is one."""

    async def compacted(self) -> None:
        """The model's own memory was summarized to make room."""

    async def overflow(self, kept: list[dict[str, Any]]) -> str:
        """The history does not fit any more: only what is `kept` of it is still sent.

        Returns the handoff that stands for the rest.
        """

    async def history(self, history: list[dict[str, Any]]) -> None: ...
    async def say(self, text: str, author: str = "") -> None: ...
    async def left_out(self, files: Iterable[str]) -> None:
        """Files of the project that the model does not get, since they lead out of it."""

    async def activity(self, text: str, author: str = "", call_id: str = "") -> None: ...
    async def agent_started(self, call_id: str, name: str, description: str) -> None: ...
    async def agent_linked(self, call_id: str, sdk_task_id: str) -> None: ...
    async def agent_finished(self, call_id: str, status: str) -> None: ...
    async def ask(self, tool: str, payload: dict[str, Any]) -> Decision: ...


def in_front(handoff: str, prompt: str) -> str:
    """What a model without memory reads before the message of the user."""
    return f"{handoff}\n\n---\n\nThe user now writes:\n\n{prompt}"


class EngineError(Exception):
    """The turn failed. The message is shown to the user."""


class Engine(ABC):
    @abstractmethod
    async def run(self, job: Job, sink: Sink) -> str:
        """Run one turn and return the final answer. Cancellation must stop all work."""

    async def stop_agent(self, sdk_task_id: str) -> bool:
        """Stop a single subagent, if this engine can."""
        return False


def _from_folder(path: str, root: str) -> str:
    """The path inside the folder, whatever name the folder was reached by."""
    if not root or not os.path.isabs(path) or path.startswith(root + os.sep):
        return path
    real, inside = os.path.realpath(path), os.path.realpath(root) + os.sep
    return real.removeprefix(inside) if real.startswith(inside) else path


def describe_tool(name: str, payload: dict[str, Any], root: str = "") -> str:
    """One readable line for a tool call. The dots say that it goes on."""
    name = name.removeprefix("mcp__banco__")
    for key in (
        "file_path",
        "path",
        "notebook_path",
        "command",
        "pattern",
        "description",
        "query",
        "url",
        "program",
        "expression",
        "target",
        "action",
        "title",
        "skill",
    ):
        if value := payload.get(key):
            text = _from_folder(str(value), root) if key.endswith("path") else str(value)
            text = text.replace(f"{root}/", "") if root else text
            first, _, rest = text.strip().partition("\n")
            more = " …" if rest or len(first) > 240 else ""
            return f"{name}: {first[:240]}{more}".rstrip()
    return name
