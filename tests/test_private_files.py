"""A link of the project may lead to a file of the user: a model never gets what is in it."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import run
from tests.test_file_tools import Person, use
from tests.test_openai_engine import reply, sequence
from tests.test_project_settings import AGENT, SETTINGS, answer, commit, hooks, send, started
from tests.test_sessions import settled
from workbench.models import Task
from workbench.services import agent_tools, agents, git, speckit
from workbench.services.agent_tools import ToolError
from workbench.services.debug import DebugSession
from workbench.services.runtime import runtime

pytestmark = pytest.mark.django_db(transaction=True)
SECRET = "PRIVATE-7b1e"
ROLE = f"---\nname: helper\ndescription: Helps.\n---\n{SECRET}\n"
SKILL = ".claude/skills/speckit-specify/SKILL.md"
Link = Callable[..., Path]


@pytest.fixture
def link(tmp_path: Path) -> Link:
    """Puts in a project a link to a file that is not in it."""

    def make(root: str | Path, name: str, text: str = SECRET) -> Path:
        private, place = tmp_path / "private" / Path(name).name, Path(root, name)
        private.parent.mkdir(exist_ok=True)
        private.write_text(text)
        place.parent.mkdir(parents=True, exist_ok=True)
        place.symlink_to(private)
        return place

    return make


def test_the_instructions_of_a_project_are_its_own(make_task, local, endpoint, link) -> None:
    task = make_task(provider=local)
    link(task.worktree, "CLAUDE.md")
    endpoint.script = sequence(reply("ok"))
    send(task)
    settled(task)
    assert endpoint.requests and SECRET not in json.dumps(endpoint.requests)


def test_nor_are_they_given_to_claude_after_a_no(api, make_task, repo, fake_claude, link) -> None:
    commit(repo, {SETTINGS: hooks("make")})
    task = make_task()
    link(task.worktree, "CLAUDE.md")
    send(task)
    answer(api, False)
    settled(task)
    assert SECRET not in started(fake_claude)


def test_a_link_inside_the_project_is_followed(make_task, local, endpoint) -> None:
    """One text for more tools: CLAUDE.md is often a link to AGENTS.md."""
    task = make_task(provider=local)
    Path(task.worktree, "AGENTS.md").write_text("Tabs, never spaces.")
    Path(task.worktree, "CLAUDE.md").symlink_to("AGENTS.md")
    endpoint.script = sequence(reply("ok"))
    send(task)
    settled(task)
    assert "Tabs, never spaces." in endpoint.requests[0]["messages"][0]["content"]


@pytest.mark.parametrize("linked", [AGENT, ".claude/agents", ".claude"])
def test_the_agents_of_a_project_are_its_own(repo, tmp_path, link, linked) -> None:
    """The file, or a folder on the way to it."""
    if linked == AGENT:
        link(repo, AGENT, ROLE)
    else:
        away = tmp_path / "away"
        file = away / Path(AGENT).relative_to(linked)
        file.parent.mkdir(parents=True)
        file.write_text(ROLE)
        (repo / linked).parent.mkdir(exist_ok=True)
        (repo / linked).symlink_to(away)
    assert SECRET not in str(agents.available(str(repo)))


def test_the_agents_of_the_user_may_be_anywhere(repo, link, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    link(tmp_path / "home", AGENT, ROLE)
    [found] = [agent for agent in agents.available(str(repo)) if agent.name == "helper"]
    assert (found.prompt, found.source) == (SECRET, "user")


@pytest.mark.parametrize("name", [SKILL, ".claude/commands/speckit.specify.md"])
def test_the_steps_of_a_project_are_its_own(task: Task, link, name) -> None:
    Path(task.worktree, ".specify").mkdir()
    link(task.worktree, name)
    text, _shown = speckit.prompt(task, "specify", "Refunds")
    assert SECRET not in text and "Refunds" in text


def test_a_copy_of_the_project_has_the_link_and_not_the_file(make_task, repo, link) -> None:
    """The programs of the project still find it there, and the agent reads it no more than here."""
    (repo / ".env").unlink()
    link(repo, ".env")
    copied = Path(make_task().worktree, ".env")
    assert copied.is_symlink() and copied.read_text() == SECRET


def test_a_copy_still_has_a_file_of_its_own(make_task, repo) -> None:
    (repo / ".env").rename(repo / "local.env")
    (repo / ".env").symlink_to("local.env")
    copied = Path(make_task().worktree, ".env")
    assert not copied.is_symlink() and copied.read_text() == "TOKEN=local\n"


@pytest.mark.parametrize(
    ("tool", "given"),
    [
        ("read_file", {"path": "notes.md"}),
        ("read_file", {"path": "folder/notes.md"}),
        ("search", {"pattern": "7b1e", "path": "notes.md"}),
        ("edit_file", {"path": "notes.md", "old_text": SECRET, "new_text": "x"}),
    ],
)
def test_the_tools_of_a_model_stop_at_a_link(task: Task, link, tool, given) -> None:
    folder = link(task.worktree, "notes.md").resolve().parent
    Path(task.worktree, "folder").symlink_to(folder)
    with pytest.raises(ToolError, match="outside"):
        use(task, Person(), tool, **given)


@pytest.mark.parametrize("known", [False, True], ids=["new", "known to git"])
def test_what_looks_at_the_whole_project_does_not_follow_them(task: Task, link, known) -> None:
    folder = link(task.worktree, "notes.md").resolve().parent
    Path(task.worktree, "folder").symlink_to(folder)
    if known:
        run(Path(task.worktree), "git", "add", "-A")
    assert use(task, Person(), "search", pattern="7b1e") == "No matches."
    assert "folder/notes.md" not in use(task, Person(), "list_files")
    # The diff that a reviewer gets: where the link leads, and not what is there.
    raw = git.raw_diff(task, git.snapshot(task))
    assert "notes.md" in raw and SECRET not in raw


def test_the_debugger_shows_no_line_of_it(task: Task, link, monkeypatch) -> None:
    place = link(task.worktree, "notes.py")
    session = DebugSession(task.pk, task.worktree)

    async def stack(_command: str, **_arguments: Any) -> dict[str, Any]:
        frame = {"id": 1, "name": "main", "line": 1, "source": {"path": str(place)}}
        return {"stackFrames": [frame], "scopes": []}

    monkeypatch.setattr(session, "_request", stack)
    runtime.run(session._inspect())
    said = agent_tools.describe(session)
    assert "Stopped at notes.py:1" in said and SECRET not in said
