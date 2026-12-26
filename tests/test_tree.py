"""The tree of the conversations: where a task comes from, and the ones put away."""

from __future__ import annotations

import pytest

from tests.conftest import run
from workbench.models import Approval, CheckRun, Project, Task

ROW = {"id", "project", "title", "state", "in_place", "group", "lead", "parent", "archived"}


@pytest.fixture
def body(project, subscription) -> dict:
    return {"project": project.pk, "provider": subscription.pk, "prompt": ""}


def rows(api) -> dict[int, dict]:
    return {row["id"]: row for row in api.get("/api/tasks/").json()}


def test_the_list_has_these_fields_and_no_other(api, task) -> None:
    [row] = api.get("/api/tasks/").json()
    assert set(row) == ROW
    assert (row["parent"], row["archived"]) == (None, False)


def test_a_task_may_come_from_another(api, task, body) -> None:
    made = api.post("/api/tasks/", body | {"parent": task.pk}, format="json").json()["id"]
    assert rows(api)[made]["parent"] == task.pk
    assert api.get(f"/api/tasks/{made}/").json()["parent"] == task.pk


def test_every_attempt_has_the_same_origin(api, task, body, fake_claude) -> None:
    attempts = body | {"prompt": "Do it", "parent": task.pk, "attempts": [{"model": "haiku"}]}
    api.post("/api/tasks/", attempts, format="json")
    assert [row["parent"] for pk, row in rows(api).items() if pk != task.pk] == [task.pk] * 2


def test_the_origin_is_in_the_same_project(api, task, body, tmp_path) -> None:
    other = Project.objects.create(name="other", path=str(tmp_path), base_branch="main")
    Task.objects.filter(pk=task.pk).update(project=other)
    response = api.post("/api/tasks/", body | {"parent": task.pk}, format="json")
    assert response.status_code == 409
    assert response.json()["detail"] == "A task and the one it comes from are in the same project."
    assert Task.objects.count() == 1


def test_the_repositories_of_a_job_are_under_the_task_that_leads(api, task, body, tmp_path) -> None:
    run(tmp_path, "git", "clone", "-q", task.project.path, "second")
    path = str(tmp_path / "second")
    second = Project.objects.create(name="second", path=path, base_branch="main")
    job = body | {"parent": task.pk, "projects": [second.pk]}
    lead = api.post("/api/tasks/", job, format="json").json()["id"]
    [other] = [row for row in rows(api).values() if row["project"] == second.pk]
    assert (rows(api)[lead]["parent"], other["parent"], other["lead"]) == (task.pk, None, lead)


def test_the_origin_does_not_change_later(api, make_task) -> None:
    first, second = make_task(title="First"), make_task(title="Second")
    api.patch(f"/api/tasks/{first.pk}/", {"parent": second.pk}, format="json")
    assert rows(api)[first.pk]["parent"] is None


def test_deleting_a_task_moves_what_came_from_it_up(api, make_task) -> None:
    top = make_task(title="Top")
    middle = make_task(title="Middle", parent=top)
    low = make_task(title="Low", parent=middle)
    assert api.delete(f"/api/tasks/{middle.pk}/").status_code == 204
    assert rows(api)[low.pk]["parent"] == top.pk


def test_a_task_is_put_away_and_brought_back(api, task) -> None:
    for archived in (True, False):
        response = api.patch(f"/api/tasks/{task.pk}/", {"archived": archived}, format="json")
        assert (response.status_code, response.json()["archived"]) == (200, archived)
        assert rows(api)[task.pk]["archived"] is archived


@pytest.mark.parametrize("state", ["working", "queued"])
def test_a_task_at_work_is_not_put_away(api, task, state) -> None:
    Task.objects.filter(pk=task.pk).update(status=state)
    response = api.patch(f"/api/tasks/{task.pk}/", {"archived": True}, format="json")
    assert response.status_code == 409
    assert rows(api)[task.pk]["archived"] is False


def test_a_question_is_not_put_away(api, task) -> None:
    Approval.objects.create(task=task, tool="Bash", payload={"command": "make"})
    response = api.patch(f"/api/tasks/{task.pk}/", {"archived": True}, format="json")
    assert response.json()["detail"] == "This task waits for your answer."
    assert rows(api)[task.pk]["archived"] is False


def test_running_checks_are_not_put_away(api, task) -> None:
    CheckRun.objects.create(task=task, command="pytest")
    response = api.patch(f"/api/tasks/{task.pk}/", {"archived": True}, format="json")
    assert response.json()["detail"] == "The checks are running: wait for them to end."
    assert rows(api)[task.pk]["archived"] is False


def test_a_plan_nobody_wants_can_be_put_away(api, task) -> None:
    """It waits until somebody approves it: refused, the task could never leave."""
    Task.objects.filter(pk=task.pk).update(plan_state=Task.PlanState.DRAFT)
    response = api.patch(f"/api/tasks/{task.pk}/", {"archived": True}, format="json")
    assert (response.status_code, rows(api)[task.pk]["state"]) == (200, "plan")


def test_the_project_folder_is_not_put_away(api, task) -> None:
    Task.objects.filter(pk=task.pk).update(in_place=True)
    response = api.patch(f"/api/tasks/{task.pk}/", {"archived": True}, format="json")
    assert response.json()["detail"] == "The project folder is not a task to put away."
    assert rows(api)[task.pk]["archived"] is False


def test_writing_to_a_task_put_away_brings_it_back(api, make_task, fake_claude) -> None:
    task = make_task(archived=True)
    api.post(f"/api/tasks/{task.pk}/messages/", {"text": "slow job"}, format="json")
    assert rows(api)[task.pk]["archived"] is False
