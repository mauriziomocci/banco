"""The word a task carries in the list: "To review" is for what an agent has left to read."""

from pathlib import Path

import pytest

from workbench.models import Message, Task

pytestmark = pytest.mark.django_db(transaction=True)


def state(api, pk: int) -> str:
    return next(item["state"] for item in api.get("/api/tasks/").json() if item["id"] == pk)


def edit(task: Task) -> Task:
    Path(task.worktree, "note.txt").write_text("x\n")
    return task


def said(task: Task, role: Message.Role) -> None:
    Message.objects.create(task=task, role=role, text="x")


def test_the_project_folder_edited_by_hand_is_not_to_review(api, project, subscription) -> None:
    pk = api.post(f"/api/projects/{project.pk}/open/").json()["id"]
    edit(Task.objects.get(pk=pk))
    assert state(api, pk) == "empty"


@pytest.mark.parametrize("role", [Message.Role.ASSISTANT, Message.Role.TOOL])
def test_what_an_agent_worked_on_is_to_review(api, make_task, role) -> None:
    task = edit(make_task())
    said(task, role)
    assert state(api, task.pk) == "review"


@pytest.mark.parametrize("role", [Message.Role.USER, Message.Role.SYSTEM])
def test_a_request_or_a_note_is_not_work_of_an_agent(api, make_task, role) -> None:
    """The notes of Banco and the report of a reviewer change no file."""
    task = edit(make_task())
    said(task, role)
    assert state(api, task.pk) == "empty"


def test_the_agent_of_the_lead_works_in_the_companion_too(api, make_task) -> None:
    lead = make_task()
    companion = edit(make_task(title="Second repository", lead=lead))
    assert state(api, companion.pk) == "empty"
    said(lead, Message.Role.ASSISTANT)
    assert state(api, companion.pk) == "review"
