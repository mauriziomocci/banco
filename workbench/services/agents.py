"""The subagents available to a project: the user's own first, then Banco's defaults."""

import re
from pathlib import Path

from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop as noop

from workbench.services.engines.base import AgentSpec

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
    ),
    AgentSpec(
        "explorer",
        noop("Reads the codebase and explains how something works."),
        "You explore the codebase without editing it. Answer with the relevant files, the flow "
        "between them and the conventions the change must respect.",
    ),
]


def parse_agent(path: Path, source: str) -> AgentSpec | None:
    match = re.match(r"---\n(.*?)\n---\n?(.*)", path.read_text(errors="replace"), re.DOTALL)
    if not match:
        return None
    fields = dict(re.findall(r"^(name|description):[ \t]*(.+)$", match[1], re.MULTILINE))
    name = fields.get("name", path.stem).strip(" \"'")
    description = fields.get("description", "").strip(" \"'")[:300]
    return AgentSpec(name, description, match[2].strip(), source)


def described(agent: AgentSpec) -> str:
    """What it does, for a person: the words of the user stay as they are."""
    return _(agent.description) if agent.source == "banco" else agent.description


def available(project_path: str) -> list[AgentSpec]:
    """Project agents override user agents, which override the defaults."""
    found = {agent.name: agent for agent in DEFAULTS}
    for folder, source in ((Path.home(), "user"), (Path(project_path), "project")):
        for path in sorted((folder / ".claude" / "agents").glob("**/*.md")):
            if agent := parse_agent(path, source):
                found[agent.name] = agent
    return sorted(found.values(), key=lambda agent: (agent.source == "banco", agent.name))
