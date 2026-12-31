"""Claude Code follows the links of a project by itself: it is told which ones lead out of it."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import SECRET, run
from tests.test_openai_engine import reply, sequence
from tests.test_private_files import ROLE
from tests.test_project_settings import AGENT, SETTINGS, answer, send, started
from tests.test_sessions import settled
from workbench.models import Message, Task
from workbench.services import private_links

pytestmark = pytest.mark.django_db(transaction=True)
SKILL, COMMAND = ".claude/skills/look/SKILL.md", ".claude/commands/order.md"
STYLE, WORKFLOW = ".claude/output-styles/short.md", ".claude/workflows/file.js"
Told = Callable[[Task], dict[str, Any]]


@pytest.fixture
def told(fake_claude) -> Told:
    """The settings that Claude Code is started with, without the address."""

    def start(task: Task) -> dict[str, Any]:
        send(task)
        settled(task)
        given = json.loads(fake_claude.read_text().splitlines()[-1])["args"]
        found = json.loads(given[given.index("--settings") + 1])
        assert found.pop("env")
        return found

    return start


def linked_folder(root: str, name: str, away: Path, text: str) -> None:
    """The folder of the file is the link, and not the file."""
    place = Path(root, name)
    away.mkdir()
    (away / place.name).write_text(text)
    place.parent.parent.mkdir(parents=True, exist_ok=True)
    place.parent.symlink_to(away)


def notes(task: Task) -> list[str]:
    said = task.messages.filter(role=Message.Role.SYSTEM, author="Banco")
    return [item.text for item in said if "links to files outside the project" in item.text]


@pytest.mark.parametrize(
    "name", ["CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md", "shop/CLAUDE.md"]
)
def test_the_instructions_that_lead_out_are_excluded(task, told, link, name) -> None:
    place = link(task.worktree, name)
    assert told(task) == {"claudeMdExcludes": [str(place)]}
    [note] = notes(task)
    assert f"- `{name}`" in note and "private" not in note


def test_also_those_that_git_ignores(task, told, link) -> None:
    Path(task.worktree, ".gitignore").write_text(".claude\nCLAUDE.local.md\n")
    places = [link(task.worktree, name) for name in ("CLAUDE.local.md", ".claude/CLAUDE.md")]
    assert told(task) == {"claudeMdExcludes": [str(place) for place in places]}


def test_a_folder_that_leads_out_has_no_instructions(task, told, tmp_path) -> None:
    linked_folder(task.worktree, "docs/CLAUDE.md", tmp_path / "away", SECRET)
    docs = Path(task.worktree, "docs")
    assert told(task) == {"claudeMdExcludes": [f"{docs}/CLAUDE.md", f"{docs}/**"]}
    assert "- `docs/CLAUDE.md`" in notes(task)[0]


def test_other_links_are_nobody_s_business(task, told, link) -> None:
    link(task.worktree, "data.csv")
    assert (told(task), notes(task)) == ({}, [])


def test_the_signs_of_a_pattern_are_letters_of_a_path() -> None:
    assert private_links.pattern(Path("/a/sh[o]p (1)/docs")) == "/a/sh?o?p ?1?/docs"


@pytest.mark.parametrize("whole", [False, True], ids=["file", "folder"])
@pytest.mark.parametrize(
    ("name", "called"),
    [
        (SKILL, "look"),
        (f"shop/{SKILL}", "look"),
        (COMMAND, "order"),
        (".claude/commands/sub/order.md", "sub:order"),
        (".claude/commands/order/SKILL.md", "order"),
    ],
)
def test_the_skills_that_lead_out_are_off(
    task,
    told,
    link,
    tmp_path,
    name,
    called,
    whole,
) -> None:
    if whole:
        linked_folder(task.worktree, name, tmp_path / "away", ROLE)
    else:
        link(task.worktree, name, ROLE)
    assert told(task)["skillOverrides"] == {called: "off"}
    assert f"- `{name}`" in notes(task)[0]


@pytest.mark.parametrize("whole", [False, True], ids=["file", "folder"])
@pytest.mark.parametrize("name", [AGENT, ".claude/agents/sub/other.md"])
def test_the_agents_that_lead_out_are_denied(
    task,
    told,
    link,
    tmp_path,
    name,
    whole,
) -> None:
    """By the name that is written in the file."""
    if whole:
        linked_folder(task.worktree, name, tmp_path / "away", ROLE)
    else:
        link(task.worktree, name, ROLE)
    assert told(task)["permissions"] == {"deny": ["Agent(helper)"]}
    assert f"- `{name}`" in notes(task)[0]


def test_what_is_in_the_project_stays(task, told) -> None:
    """Its own files, and the links from one to another."""
    root = Path(task.worktree)
    for name in ("AGENTS.md", "shop/CLAUDE.md", SKILL, COMMAND, AGENT):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(ROLE)
    (root / "CLAUDE.md").symlink_to("AGENTS.md")
    (root / ".claude/skills/again").symlink_to("look")
    (root / ".claude/commands/again.md").symlink_to("order.md")
    assert (told(task), notes(task)) == ({}, [])


def test_the_other_repositories_of_the_job_count_too(task, told, make_task, link) -> None:
    other = make_task(title="The other one", lead=task)
    link(other.worktree, SKILL, ROLE)
    assert told(task) == {"skillOverrides": {"look": "off"}}
    assert f"- `{Path(other.worktree) / SKILL}`" in notes(task)[0]


def test_it_is_said_once_until_it_changes(task, told, link) -> None:
    link(task.worktree, "CLAUDE.md")
    told(task)
    told(task)
    assert len(notes(task)) == 1
    link(task.worktree, COMMAND)
    told(task)
    assert [COMMAND in note for note in notes(task)] == [False, True]


def test_the_engine_of_banco_says_what_it_leaves_out(make_task, local, endpoint, link) -> None:
    """It reads the instructions at the top and the agents: the rest was never for it."""
    task = make_task(provider=local)
    for name in ("CLAUDE.md", AGENT, SKILL, "shop/CLAUDE.md"):
        link(task.worktree, name, ROLE)
    endpoint.script = sequence(reply("ok"))
    send(task)
    settled(task)
    [note] = notes(task)
    named = [line for line in note.splitlines() if line.startswith("- ")]
    assert named == [f"- `{AGENT}`", "- `CLAUDE.md`"]


def test_a_link_to_a_whole_disk_starts_nothing(task, fake_claude, link, monkeypatch) -> None:
    """Its files cannot be named one by one, and what has no name would be read."""
    monkeypatch.setattr(private_links, "MOST", 3)
    away = link(task.worktree, "x.md").resolve().parent
    for number in range(4):
        (away / f"{number}").mkdir()
    commands = Path(task.worktree, ".claude/commands")
    commands.parent.mkdir()
    commands.symlink_to(away)
    send(task)
    assert ".claude/commands leads to too many folders" in settled(task, "failed").error
    assert not fake_claude.exists()


def test_the_links_known_to_git_are_found_too(task, told, link) -> None:
    place = link(task.worktree, "shop/CLAUDE.md")
    run(Path(task.worktree), "git", "add", "-A")
    assert told(task) == {"claudeMdExcludes": [str(place)]}


def accepted(api: Any, task: Task, chosen: str) -> None:
    """The settings of the project choose a style of answer, and the user says yes to them."""
    place = Path(task.worktree, SETTINGS)
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(chosen)
    send(task)
    answer(api, True)
    settled(task)


@pytest.mark.parametrize(
    ("text", "chosen", "away"),
    [
        (ROLE, '{"outputStyle": "helper"}', True),
        (SECRET, '{"outputStyle": "short"}', True),
        (ROLE, '{"output\\u0053tyle": "helper"}', True),
        (ROLE, "{not a json", True),
        (ROLE, '{"outputStyle": ["helper"]}', True),
        (ROLE, '{"outputStyle": "Explanatory"}', False),
    ],
    ids=["name", "file", "written with a code", "unreadable", "a list", "another one"],
)
def test_a_style_that_leads_out_is_not_used(
    api, task, fake_claude, link, text, chosen, away
) -> None:
    link(task.worktree, STYLE, text)
    accepted(api, task, chosen)
    assert ('"outputStyle": "default"' in started(fake_claude)) == away
    assert [STYLE in note for note in notes(task)] == [True] * away


def test_the_style_that_the_user_chose_for_every_project_counts(
    task, told, link, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home/.claude").mkdir(parents=True)
    (tmp_path / "home/.claude/settings.json").write_text('{"outputStyle": "helper"}')
    link(task.worktree, STYLE, ROLE)
    assert told(task) == {"outputStyle": "default"}


def test_a_style_that_nobody_chose_is_not_read(task, told, link) -> None:
    link(task.worktree, STYLE, ROLE)
    assert (told(task), notes(task)) == ({}, [])


@pytest.mark.parametrize("written", ["name: 'look'", '"name": "look"', "name : `look`"])
def test_the_workflows_that_lead_out_are_off(task, told, link, written) -> None:
    text = f"export const meta = {{ {written}, description: '{SECRET}' }}\n"
    link(task.worktree, WORKFLOW, text)
    assert told(task) == {"skillOverrides": {"look": "off"}}
    assert f"- `{WORKFLOW}`" in notes(task)[0]


def test_a_script_that_is_no_workflow_is_not_read(task, told, link) -> None:
    link(task.worktree, WORKFLOW, SECRET)
    assert (told(task), notes(task)) == ({}, [])
