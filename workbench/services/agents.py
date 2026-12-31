"""The subagents available to a project: the user's own first, then Banco's defaults."""

import re
from pathlib import Path

from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop as noop

from workbench.services.engines.base import AgentSpec
from workbench.services.modules import own_file

DEFAULTS = [
    AgentSpec(
        "implementer",
        noop("Writes the code for a well defined part of the task."),
        "You implement one well defined change. Follow the conventions of the surrounding code, "
        "keep the change small and complete, and report which files you touched.",
    ),
    AgentSpec(
        "tester",
        noop("Writes and runs tests, including edge cases and concurrency."),
        "You write and run automated tests for the described behaviour. Cover edge cases, failure "
        "paths and concurrency where relevant. Never weaken a test to make it pass: report bugs.",
    ),
    AgentSpec(
        "code-reviewer",
        noop("Reviews the current changes for bugs, security and clarity."),
        "You review the uncommitted changes (use git diff). Do not edit files. Report only real "
        "problems, most serious first, each with file, line, failure scenario and suggested fix.",
        # Without a command it would not see the changes.
        tools=("Read", "Grep", "Glob", "Bash"),
    ),
    AgentSpec(
        "explorer",
        noop("Reads the codebase and explains how something works."),
        "You explore the codebase without editing it. Answer with the relevant files, the flow "
        "between them and the conventions the change must respect.",
        tools=("Read", "Grep", "Glob"),
    ),
]


COMMENT = re.compile(r"(^|\s)#.*", re.MULTILINE)
# A tool, with the commands it is for: Read, mcp__banco__*, Bash(git diff *).
TOOL = re.compile(r"(?:\w[\w*-]*|\*(?!\w))(?:\([^)]*\))?")
BETWEEN = r"""(?:[\s,-]|"[\s,]*"|'[\s,]*')*"""
ONLY_TOOLS = re.compile(rf"{BETWEEN}|\s*\[{BETWEEN}\]\s*")
KEY = r"""["']?{}["']?[ \t]*:(?!\S)"""
NAMES_TOOLS = re.compile(r"^(?:\W*|\{.*\W)tools[\"']?\s*:", re.MULTILINE)


def tool_names(head: str, field: str) -> tuple[str, ...] | None:
    """The tools of a field. None when it is not there, or cannot be read to its end."""
    # Every line that does not start another field is of this one.
    found = re.findall(rf"^{KEY.format(field)}(.*(?:\n(?!{KEY.format(r'[\w-]+')}).*)*)", head, re.M)
    if len(found) != 1 or not ONLY_TOOLS.fullmatch(TOOL.sub("", found[0])):
        return None
    return tuple(TOOL.findall(found[0]))


def declared_tools(head: str) -> tuple[tuple[str, ...] | None, tuple[str, ...]]:
    """What the file of an agent gives, None for every tool, and what it takes away."""
    head = COMMENT.sub("", head)
    given, denied = tool_names(head, "tools"), tool_names(head, "disallowedTools")
    # With a limit that Banco cannot read the agent has no tool, never one that the file denies.
    if given is None and NAMES_TOOLS.search(head) or denied is None and "disallowedTools" in head:
        return (), ()
    return given, denied or ()


def parse_agent(path: Path, source: str) -> AgentSpec | None:
    match = re.match(r"---\n(.*?)\n---\n?(.*)", path.read_text(errors="replace"), re.DOTALL)
    if not match:
        return None
    fields = dict(re.findall(r"^(name|description):[ \t]*(.+)$", match[1], re.MULTILINE))
    name = fields.get("name", path.stem).strip(" \"'")
    description = fields.get("description", "").strip(" \"'")[:300]
    return AgentSpec(name, description, match[2].strip(), source, *declared_tools(match[1]))


def described(agent: AgentSpec) -> str:
    """What it does, for a person: the words of the user stay as they are."""
    return _(agent.description) if agent.source == "banco" else agent.description


def available(project_path: str) -> list[AgentSpec]:
    """Project agents override user agents, which override the defaults."""
    found = {agent.name: agent for agent in DEFAULTS}
    for folder, source in ((Path.home(), "user"), (Path(project_path), "project")):
        for path in sorted((folder / ".claude" / "agents").glob("**/*.md")):
            # The links of the user are theirs. One of a project may lead to any file of theirs.
            if source == "project" and not own_file(folder, str(path.relative_to(folder))):
                continue
            if agent := parse_agent(path, source):
                found[agent.name] = agent
    return sorted(found.values(), key=lambda agent: (agent.source == "banco", agent.name))
