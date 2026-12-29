"""The name of a task in Docker: another Banco on this machine numbers its tasks from one too."""

import re
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from tests.conftest import wait_for
from tests.test_containers import stand_in
from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.containers import containers
from workbench.services.databases import published
from workbench.services.debug import debugger
from workbench.services.runtime import runtime
from workbench.services.terminal import terminals

pytestmark = pytest.mark.django_db(transaction=True)
ROOT = Path(__file__).parent.parent
COMPOSE = "services:\n  db:\n    image: postgres\n"


def test_two_tasks_with_the_same_number_have_two_names(make_task) -> None:
    first = make_task(pk=2)
    name = first.docker_name
    Task.objects.all().delete()
    second = make_task(pk=2, title="Another Banco")
    assert name.startswith("banco-2-") and second.docker_name.startswith("banco-2-")
    assert name != second.docker_name


def test_the_name_of_a_task_never_changes(task) -> None:
    assert Task.objects.get(pk=task.pk).docker_name == task.docker_name


def test_the_tasks_from_before_keep_their_name(transactional_db) -> None:
    """Their volumes have it: with another one they would start with an empty database."""
    try:
        call_command("migrate", "workbench", "0011", verbosity=0)
        old = MigrationExecutor(connection).loader.project_state(
            [("workbench", "0011_effort_of_a_task")]
        )
        project = old.apps.get_model("workbench", "Project").objects.create(name="a", path="/a")
        provider = old.apps.get_model("workbench", "Provider").objects.create(name="b")
        before = [
            old.apps.get_model("workbench", "Task")
            .objects.create(project=project, provider=provider, title="t")
            .pk
            for _ in range(2)
        ]
    finally:
        call_command("migrate", "workbench", verbosity=0)
    assert [Task.objects.get(pk=pk).docker_name for pk in before] == [f"banco-{n}" for n in before]


def test_a_task_gets_its_mark_wherever_it_is_born(api, project, subscription) -> None:
    body = {"project": project.pk, "provider": subscription.pk, "prompt": ""}
    assert api.post("/api/tasks/", body, format="json").status_code == 201
    assert api.post(f"/api/projects/{project.pk}/open/").status_code == 200
    marks = list(Task.objects.values_list("docker_mark", flat=True))
    assert len(set(marks)) == 2 and all(marks)


def test_every_command_uses_the_name_of_the_task(task, tmp_path, monkeypatch) -> None:
    log = stand_in(tmp_path, monkeypatch, 'case "$*" in *" port "*) echo 0.0.0.0:7;; esac')
    Path(task.worktree, "compose.yaml").write_text(COMPOSE)
    for action in ("up", "run", "container_logs"):
        containers.act(task, action)
        wait_for(lambda: not containers.view(task)["running"])
    containers.forget(task)
    lines = log.read_text().splitlines()
    named = [line for line in lines if "banco-" in line]
    assert {"up", "run", "logs", "rm", "down"} <= {word for line in named for word in line.split()}
    assert not [line for line in named if task.docker_name not in line]


def test_the_database_window_asks_for_the_port_of_the_task(task, tmp_path, monkeypatch) -> None:
    script = f'case "$*" in *"-p {task.docker_name} "*) echo 0.0.0.0:7;; esac'
    stand_in(tmp_path, monkeypatch, script)
    Path(task.worktree, "compose.yaml").write_text(COMPOSE)
    assert published(task, "db", 5432) == ("127.0.0.1", 7)


def test_two_bancos_debug_in_two_containers(task, tmp_path, monkeypatch, settings) -> None:
    """Also for a task from before: the container holds nothing, so it needs no old name."""
    Task.objects.update(docker_mark="")
    task.refresh_from_db()
    log = stand_in(tmp_path, monkeypatch, "exit 1")
    for home in ("one", "two"):
        settings.BANCO_HOME = tmp_path / home
        with pytest.raises(WorkbenchError):
            debugger.start(task, attach=False, command="job.py", interpreter="image:shop")
    removed = set(re.findall(r"^rm -f (\S+-debug)$", log.read_text(), re.M))
    assert len(removed) == 2


def test_the_terminal_knows_the_name(task) -> None:
    """The button of the Docker window opens a shell in a service with it."""
    opened = runtime.run(
        terminals.open(task.pk, "1", task.worktree, task.project.path, task.docker_name)
    )
    try:
        runtime.run(opened.write(b"echo [$BANCO_DOCKER]\n"))
        wait_for(lambda: f"[{task.docker_name}]".encode() in opened.buffer)
    finally:
        terminals.close(task.pk)


def test_only_the_model_makes_the_name() -> None:
    """A name made elsewhere would be the old one, that two Bancos may share."""
    python = [
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "workbench").rglob("*.py")
        if re.search(r"""["']banco-["'{%]""", path.read_text())
    ]
    page = [
        path.name
        for path in (ROOT / "frontend/src").glob("*.ts*")
        if re.search(r"[`\s]banco-\$", path.read_text())
    ]
    assert (python, page) == (["workbench/models.py"], [])


# --- the tasks from before, whose name another Banco may have too --------------------------------
@pytest.fixture
def old(task) -> Task:
    Task.objects.update(docker_mark="")
    task.refresh_from_db()
    Path(task.worktree, "compose.yaml").write_text(COMPOSE)
    return task


def asked(monkeypatch, tmp_path, answer: str) -> Path:
    """A Docker with containers of that name: `answer` is the label Banco asks for."""
    return stand_in(tmp_path, monkeypatch, f'case "$1 $2" in "ps -a") {answer};; esac')


def did(log: Path, *words: str) -> list[str]:
    return [line for line in log.read_text().splitlines() if set(words) <= set(line.split())]


@pytest.mark.parametrize("action", ["up", "start", "stop", "restart", "down"])
def test_the_services_of_another_banco_are_refused(api, old, tmp_path, monkeypatch, action) -> None:
    log = asked(monkeypatch, tmp_path, "echo c1 /other/worktrees/shop")
    answer = api.post(f"/api/tasks/{old.pk}/docker/", {"action": action}, format="json")
    assert answer.status_code == 409 and "/other/worktrees/shop" in answer.json()["detail"]
    assert not did(log, "compose", "-p")


@pytest.mark.parametrize("action", ["run", "stop_container"])
def test_the_container_of_another_banco_is_refused(api, old, tmp_path, monkeypatch, action) -> None:
    log = asked(monkeypatch, tmp_path, "echo c1 0123456789ab")
    answer = api.post(f"/api/tasks/{old.pk}/docker/", {"action": action}, format="json")
    assert answer.status_code == 409
    assert not did(log, "rm") and not did(log, "build")


def test_a_deleted_task_leaves_what_belongs_to_another_banco(
    api, old, tmp_path, monkeypatch, caplog
) -> None:
    log = asked(monkeypatch, tmp_path, "echo c1 /other/worktrees/shop")
    assert api.delete(f"/api/tasks/{old.pk}/").status_code == 204
    assert not did(log, "down") and not did(log, "rm")
    assert "/other/worktrees/shop" in caplog.text


@pytest.mark.parametrize("answer", ["exit 1", "exec sleep 30"])
def test_without_an_answer_nothing_is_stopped(old, tmp_path, monkeypatch, caplog, answer) -> None:
    log = asked(monkeypatch, tmp_path, answer)
    monkeypatch.setattr("workbench.services.containers.PATIENCE", 0.5)
    containers.forget(old)
    assert not did(log, "down") and not did(log, "rm")
    assert "banco-" in caplog.text


@pytest.mark.parametrize("link", [False, True])
def test_the_services_of_the_task_itself_are_stopped(old, tmp_path, monkeypatch, link) -> None:
    """Also those started before the update: Compose has always written the folder on them."""
    folder = old.worktree
    if link:
        (tmp_path / "link").symlink_to(folder)
        folder = tmp_path / "link"
    log = asked(
        monkeypatch, tmp_path, f'case "$*" in *working_dir*) echo "c1 {folder}";; *) echo c1;; esac'
    )
    containers.forget(old)
    assert did(log, "down") and did(log, "rm")


def test_a_container_without_our_label_is_from_before(old, tmp_path, monkeypatch) -> None:
    log = asked(monkeypatch, tmp_path, "echo c1")
    containers.forget(old)
    assert did(log, "rm") and did(log, "down")


def test_nobody_else_has_the_services_of_a_name_of_its_own(task, tmp_path, monkeypatch) -> None:
    Path(task.worktree, "compose.yaml").write_text(COMPOSE)
    log = asked(monkeypatch, tmp_path, "echo c1 /other/worktrees/shop")
    containers.forget(task)
    assert did(log, "down") and "working_dir" not in log.read_text()
