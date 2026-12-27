"""An item of an epic given to the agent of a conversation."""

import json
from pathlib import Path
from typing import Any

import pytest

from tests.test_copies import EPIC, KEY, card, save, tick
from tests.test_copies import root as root  # the project with an epic
from tests.test_speckit import sent as sent  # what the agent receives
from workbench.models import Task, WorkItem
from workbench.services import board

OTHER = "specs/002-other"


@pytest.fixture
def a(root, make_task) -> Task:
    """A copy with two epics. Spec Kit is on the second one."""
    for name in (EPIC, OTHER):
        (root / name).mkdir(exist_ok=True)
        (root / name / "spec.md").write_text("# Feature Specification: x\n")
    (root / OTHER / "tasks.md").write_text("- [ ] T001 Elsewhere\n")
    save(root)
    task = make_task(title="A")
    active(task).parent.mkdir()
    active(task).write_text(json.dumps({"feature_directory": OTHER}))
    return task


def active(task: Task) -> Path:
    return Path(task.worktree, ".specify/feature.json")


def feature(task: Task) -> str:
    return json.loads(active(task).read_text())["feature_directory"]


@pytest.fixture
def take(api) -> Any:
    def ask(task: Task, number: str = "T001", path: str = EPIC, **values: Any) -> Any:
        rows = Path(task.worktree, path, "tasks.md").read_text().split("\n")
        [(line, row)] = [(at, row) for at, row in enumerate(rows, 1) if f" {number} " in row]
        body = {"action": "take", "path": path, "line": line, "expected": row} | values
        return api.post(f"/api/tasks/{task.pk}/backlog/", body, format="json")

    return ask


@pytest.fixture
def column(api, project) -> Any:
    """The column of the first item in each copy, by the name of the copy."""

    def ask() -> dict[str, str]:
        epics = api.get(f"/api/projects/{project.pk}/backlog/").data["epics"]
        found = {}
        for epic in epics:
            for group in epic["groups"]:
                for item in group["items"]:
                    if item["title"] == KEY:
                        found[epic["copy"] or "folder"] = item["state"]
        return found

    return ask


def refused(answer: Any, message: str, task: Task, sent: list) -> None:
    assert (answer.status_code, sent) == (409, [])
    assert message in answer.data["detail"]
    assert feature(task) == OTHER
    task.refresh_from_db()
    assert task.doing is None


# --- the message -----------------------------------------------------------------------------
def test_the_agent_works_on_that_item_of_that_epic(project, a, take, sent) -> None:
    item = card(project, state="todo")
    answer = take(a)
    assert answer.status_code == 200
    a.refresh_from_db()
    assert (a.doing, feature(a)) == (item, EPIC)
    [(text, shown)] = sent
    assert shown == f"/speckit-implement T001 {KEY}"
    assert text.startswith(f"Do only T001 of {EPIC}/tasks.md: {KEY}\n")
    assert "Do not change tasks.md" in text.split("Run this step of Spec Kit")[0]
    [first] = [i for g in answer.data["groups"] for i in g["items"] if i["title"] == KEY]
    assert (first["state"], first["done"]) == ("doing", False)


def test_the_board_is_read_again_when_an_item_is_taken(a, take, sent, monkeypatch) -> None:
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(board.hub, "publish", events.append)
    take(a)
    assert {"type": "tasks"} in events


def test_an_item_without_a_card_gets_one(project, a, take, sent) -> None:
    take(a)
    a.refresh_from_db()
    made = a.doing
    assert (made.epic, made.key, made.number) == (EPIC, KEY, "T001")
    assert (made.state, made.task, made.author.username) == ("todo", a, "dev")


def test_the_board_shows_the_copy_that_has_the_item(project, a, take, column, sent) -> None:
    """Its file is still the one of the folder."""
    assert column() == {"folder": "backlog"}
    take(a)
    assert column() == {"A": "doing"}


def test_another_item_takes_the_place_of_the_one_before(project, a, take, sent) -> None:
    take(a)
    take(a, "T002")
    a.refresh_from_db()
    assert (a.doing.number, len(sent)) == ("T002", 2)


def test_an_item_the_user_had_started_stays_so(project, a, take, sent) -> None:
    item = card(project, a, "doing")
    take(a)
    item.refresh_from_db()
    assert item.state == "doing"


# --- an item done before ---------------------------------------------------------------------
def test_an_item_closed_in_a_copy_and_taken_in_another_stays_closed_there(
    project, a, make_task, take, column, sent
) -> None:
    b = make_task(title="B")
    tick(a.worktree, 1)
    item = card(project, a)
    take(b)
    item.refresh_from_db()
    assert (item.state, column()) == ("done", {"A": "done", "B": "doing"})


def test_an_item_closed_before_the_copy_left_is_to_be_reviewed_when_done_again(
    project, root, a, make_task, take, column, sent
) -> None:
    tick(root, 1)
    save(root)
    item = card(project)
    b = make_task(title="B")
    tick(b.worktree, 1, " ")
    take(b)
    item.refresh_from_db()
    assert item.state == "todo"
    tick(b.worktree, 1)
    Task.objects.filter(pk=b.pk).update(doing=None)
    tick(b.worktree, 3)
    assert column()["B"] == "review"


def test_a_done_item_can_be_done_again_whatever_it_waited_for(project, a, take, sent) -> None:
    file = Path(a.worktree, EPIC, "tasks.md")
    file.write_text(f"- [ ] T001 {KEY}\n- [x] T002 After T001\n")
    assert take(a, "T002").status_code == 200


# --- what is refused -------------------------------------------------------------------------
@pytest.mark.parametrize("status", ["working", "queued"])
def test_a_busy_agent_takes_nothing(a, take, sent, status) -> None:
    Task.objects.filter(pk=a.pk).update(status=status)
    refused(take(a), "The model is working", a, sent)


def test_nothing_is_taken_while_the_checks_run(a, take, sent) -> None:
    a.check_runs.create(status="running")
    refused(take(a), "Wait for the running checks", a, sent)


def test_a_repository_that_follows_another_has_no_agent_of_its_own(
    a, make_task, take, sent
) -> None:
    lead = make_task(title="Lead")
    Task.objects.filter(pk=a.pk).update(lead=lead)
    refused(take(a), "The agent of “Lead” works here", a, sent)


def test_an_epic_without_its_specification_is_not_taken(a, take, sent) -> None:
    Path(a.worktree, EPIC, "spec.md").unlink()
    refused(take(a), "This specification is gone.", a, sent)
    assert not WorkItem.objects.exists()


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("- [ ] T004 After T001", "T004 waits for T001."),
        (f"- [ ] T004 {KEY}", "T001, T004 have the same text"),
        (f"- [ ] T004 {'x' * 501}", "500 characters at most"),
    ],
)
def test_an_item_that_cannot_be_on_the_board_is_not_taken(a, take, sent, line, message) -> None:
    with Path(a.worktree, EPIC, "tasks.md").open("a") as file:
        file.write(f"{line}\n")
    refused(take(a, "T004"), message, a, sent)


def test_a_line_that_changed_is_not_taken(a, take, sent) -> None:
    refused(take(a, expected="- [ ] T001 Old"), "The file has changed in the meantime", a, sent)


def test_a_section_is_not_an_item(a, take, sent) -> None:
    file = Path(a.worktree, EPIC, "tasks.md")
    file.write_text(f"## Work\n{file.read_text()}")
    refused(take(a, line=1, expected="## Work"), "Unknown action", a, sent)
