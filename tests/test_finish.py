"""An item finished by its agent: Banco believes its own evidence, not the word of the model."""

from pathlib import Path
from typing import Any

import pytest

from tests.conftest import reply, wait_for
from tests.test_agent_tools import call
from tests.test_copies import EPIC, KEY, save, tick
from tests.test_copies import root as root  # the project with an epic
from tests.test_copies import take as hold
from tests.test_openai_engine import call as tool
from tests.test_openai_engine import sequence
from tests.test_sessions import settled
from workbench.errors import WorkbenchError
from workbench.models import Task, WorkItem
from workbench.services import board, evidence, history, taking
from workbench.services.sessions import manager


@pytest.fixture
def a(root, make_task) -> Task:
    return make_task(title="A")


@pytest.fixture
def item(project, a) -> WorkItem:
    """In the hands of the agent of A."""
    found = project.work_items.create(epic=EPIC, key=KEY, number="T001", state="todo", task=a)
    hold(a, found)
    return found


def prove(task: Task, command: str = "true") -> None:
    call(task, "record_command", command=command, title="Tests")


def rows(task: Task) -> str:
    return Path(task.worktree, EPIC, "tasks.md").read_text()


def accepted(task: Task) -> None:
    call(task, "finish_item")
    task.refresh_from_db()
    assert task.doing is None
    assert f"[X] T001 {KEY}" in rows(task) or f"[x] T001 {KEY}" in rows(task)
    [epic] = [epic for epic in board.overview(task.project)[1] if epic["task"] == task.pk]
    assert epic["groups"][0]["items"][0]["state"] == "review"


def refused(task: Task, message: str) -> None:
    held, before = Task.objects.get(pk=task.pk).doing, rows(task)
    with pytest.raises(WorkbenchError, match=message):
        call(task, "finish_item")
    assert Task.objects.get(pk=task.pk).doing == held
    assert rows(task) == before


# --- the evidence ----------------------------------------------------------------------------
def test_the_evidence_is_of_the_item_in_hand(a, item) -> None:
    prove(a)
    evidence.record(a, "http", "Seen", "x", author="user")
    Task.objects.filter(pk=a.pk).update(doing=None)
    prove(a)
    assert [row.item for row in a.evidence.all()] == [item, item, None]


def test_the_item_removed_during_a_command_does_not_lose_its_evidence(project, a, item) -> None:
    stale = Task.objects.get(pk=a.pk)
    item.delete()
    assert evidence.record(stale, "command", "Tests", "ok", passed=True).item is None


# --- when an item is finished ----------------------------------------------------------------
def test_a_proven_item_is_to_be_reviewed(a, item) -> None:
    Path(a.worktree, "shop/refunds.py").write_text("REFUND = 1\n")
    prove(a)
    accepted(a)


def test_an_item_the_agent_has_ticked_by_itself_is_accepted(a, item) -> None:
    """Only the file of the items has changed after the command."""
    prove(a)
    tick(a.worktree, 1)
    accepted(a)
    assert history.versions(a, f"{EPIC}/tasks.md") == []


def test_a_commit_does_not_make_the_proof_old(a, item) -> None:
    Path(a.worktree, "shop/refunds.py").write_text("REFUND = 1\n")
    prove(a)
    save(a.worktree)
    accepted(a)


def test_an_item_without_a_proof_is_not_finished(a, item) -> None:
    evidence.record(a, "http", "I promise", "It works")
    refused(a, "Run record_command")


def test_the_last_command_is_the_one_that_counts(a, item) -> None:
    prove(a)
    prove(a, "false")
    refused(a, "The last command of this item failed")
    prove(a)
    accepted(a)


@pytest.mark.parametrize("name", ["shop/refunds.py", "specs/001-refunds/spec.md", "è nuovo.txt"])
def test_code_changed_after_the_command_is_not_proven(a, item, name) -> None:
    prove(a)
    Path(a.worktree, name).write_text("changed\n")
    refused(a, f"have changed after the last command.*{name}")


def test_the_proof_of_an_item_does_not_finish_another(project, a, item) -> None:
    prove(a)
    other = project.work_items.create(epic=EPIC, key="Write the view", state="todo", task=a)
    hold(a, other)
    refused(a, "Run record_command")


def test_the_proof_of_a_copy_does_not_finish_the_item_in_another(
    a, item, make_task, project
) -> None:
    prove(a)
    b = make_task(title="B")
    hold(b, item)
    refused(b, "Run record_command")


# --- when there is nothing to finish ---------------------------------------------------------
def test_without_an_item_in_hand_there_is_nothing_to_finish(a, item) -> None:
    prove(a)
    item.delete()
    refused(a, "No item is in your hands")


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        (KEY, "Something else", "is not in the specification any more"),
        ("Write the view", KEY, "have the same text"),
    ],
)
def test_the_line_of_the_item_must_be_there_once(a, item, old, new, message) -> None:
    prove(a)
    file = Path(a.worktree, EPIC, "tasks.md")
    file.write_text(file.read_text().replace(old, new))
    refused(a, message)


def test_an_item_by_hand_is_finished_in_the_same_way(project, a) -> None:
    item = project.work_items.create(title="By hand", state="doing", task=a)
    hold(a, item)
    refused(a, "Run record_command")
    prove(a)
    call(a, "finish_item")
    item.refresh_from_db()
    a.refresh_from_db()
    assert (item.state, a.doing) == ("review", None)


# --- in a real turn --------------------------------------------------------------------------
@pytest.fixture
def asked(api, a, item, local, endpoint) -> Task:
    """The agent has proven the item, and has ended its turn with a question."""
    Task.objects.filter(pk=a.pk).update(provider=local)
    endpoint.script = sequence(
        reply("", tool("finish_item")),
        reply("", tool("record_command", command="true", title="Tests")),
        reply("Which colour?"),
    )
    manager.send(a, "Do it")
    approval = wait_for(lambda: a.approvals.filter(status="pending").first())
    api.post(f"/api/approvals/{approval.pk}/", {"allow": True}, format="json")
    settled(a)
    assert "Run record_command" in str(endpoint.requests[1]["messages"][-1]["content"])
    assert a.doing == item
    endpoint.script = sequence(reply("", tool("finish_item")), reply("Done"))
    return a


def test_an_item_by_hand_is_given_to_a_new_conversation(api, project, local, endpoint) -> None:
    """As the page does it: the task is created with the text, then the item is put in its hands."""
    item = project.work_items.create(title="Export the sales", state="todo")
    endpoint.script = sequence(
        reply("", tool("record_command", command="true", title="Tests")),
        reply("", tool("finish_item")),
        reply("Done"),
    )
    text = "Export the sales\n\nOne row for each."
    body = {"project": project.pk, "provider": local.pk, "prompt": text}
    task = Task.objects.get(pk=api.post("/api/tasks/", body, format="json").data["id"])
    given = {"task": task.pk, "state": "doing"}
    url = f"/api/projects/{project.pk}/backlog/{item.pk}/"
    assert api.patch(url, given, format="json").status_code == 200
    approval = wait_for(lambda: task.approvals.filter(status="pending").first())
    assert Task.objects.get(pk=task.pk).doing == item
    api.post(f"/api/approvals/{approval.pk}/", {"allow": True}, format="json")
    settled(task)
    item.refresh_from_db()
    assert (item.state, item.task, task.doing) == ("review", task, None)
    assert endpoint.requests[0]["messages"][-1]["content"] == text
    assert [proof.item for proof in task.evidence.all()] == [item]


def test_an_item_is_finished_a_turn_after_a_question(asked) -> None:
    manager.send(asked, "Blue")
    settled(asked)
    assert asked.doing is None
    assert f"[X] T001 {KEY}" in rows(asked)


def test_an_item_is_finished_after_banco_is_closed_in_the_middle(asked) -> None:
    Task.objects.filter(pk=asked.pk).update(status="working", active_prompt="Do it")
    manager.recover()
    settled(asked)
    assert asked.doing is None
    assert f"[X] T001 {KEY}" in rows(asked)


def test_the_agent_that_takes_an_item_knows_how_to_finish_it() -> None:
    assert "record_command" in taking.ONLY and "finish_item" in taking.ONLY


def test_the_board_is_read_again_when_an_item_is_finished(a, item, monkeypatch) -> None:
    events: list[dict[str, Any]] = []
    prove(a)
    monkeypatch.setattr(board.hub, "publish", events.append)
    call(a, "finish_item")
    assert {"type": "tasks"} in events
