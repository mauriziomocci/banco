"""The name of a task in Docker: another Banco on this machine numbers its tasks from one too."""

import re
from collections.abc import Callable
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
from workbench.services.shell import installation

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
    for action in ("up", "run", "logs"):
        containers.act(task, action)
        wait_for(lambda: not containers.view(task)["running"])
    containers.forget(task)
    lines = log.read_text().splitlines()
    named = [line for line in lines if "banco-" in line]
    assert {"up", "run", "logs", "ps", "down"} <= {word for line in named for word in line.split()}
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


def test_only_the_model_makes_the_name() -> None:
    """A name made elsewhere would be the old one, that two Bancos may share."""
    python = [
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "workbench").rglob("*.py")
        if re.search(r"""banco-(\{|%|["'] *\+)""", path.read_text())
    ]
    page = [
        path.name
        for path in (ROOT / "frontend/src").glob("*.ts*")
        if re.search(r"""banco-(\$\{|["'`] *\+)""", path.read_text())
    ]
    assert (python, page) == (["workbench/models.py"], [])


# --- the tasks from before, whose name another Banco may have too --------------------------------
ELSEWHERE = "/other/worktrees/shop"
INSPECTED = '[{"NetworkSettings": {}, "State": {"Status": "running"}}]'


@pytest.fixture
def old(task) -> Task:
    Task.objects.update(docker_mark="")
    task.refresh_from_db()
    Path(task.worktree, "compose.yaml").write_text(COMPOSE)
    Path(task.worktree, "Dockerfile").write_text("FROM scratch\n")
    return task


@pytest.fixture
def asked(old, tmp_path, monkeypatch) -> Callable[..., Path]:
    """A Docker with a service from a folder, and a container with the label of a Banco.

    It answers only the exact questions: any other finds nothing.
    """

    def put(folder: object = "", banco: str = "") -> Path:
        named = 'ps -a --filter {} --format {{{{.ID}}}} {{{{.Label "{}"}}}}'
        project = f"label=com.docker.compose.project={old.docker_name}"
        services = named.format(project, "com.docker.compose.project.working_dir")
        container = named.format(f"name=^{old.docker_name}$", "banco.image")
        script = f"""case "$*" in
            '{services}') echo 'c1 {folder}';;
            '{container}') echo 'c2 {banco}';;
            images*"label=banco.image={installation()} "*) ;;
            images*) echo i1;;
            *inspect*) echo '{INSPECTED}';;
            *" config --services") echo web;;
            *"-p {old.docker_name} "*" port "*) echo 0.0.0.0:7;;
        esac"""
        return stand_in(tmp_path, monkeypatch, script)

    return put


def did(log: Path, *words: str) -> list[str]:
    return [line for line in log.read_text().splitlines() if set(words) <= set(line.split())]


def press(api, task: Task, action: str) -> dict:
    """What the window shows after a button. The answer is 200 also for what does not work."""
    answer = api.post(f"/api/tasks/{task.pk}/docker/", {"action": action}, format="json")
    assert answer.status_code == 200
    wait_for(lambda: not containers.view(task)["running"])
    return containers.view(task)


ON_SERVICES = ["up", "start", "stop", "restart", "down", "logs"]
ON_CONTAINER = ["run", "stop_container", "container_logs"]


@pytest.mark.parametrize("action", ON_SERVICES)
def test_the_services_of_another_banco_are_refused(api, old, asked, action) -> None:
    log = asked(folder=ELSEWHERE)
    assert ELSEWHERE in press(api, old, action)["log"]
    assert not did(log, "up") and not did(log, "down") and not did(log, action)


@pytest.mark.parametrize("action", ON_CONTAINER)
def test_the_container_of_another_banco_is_refused(api, old, asked, action) -> None:
    log = asked(banco="0123456789ab")
    assert old.docker_name in press(api, old, action)["log"]
    assert not did(log, "rm") and not did(log, "build") and not did(log, "logs")


@pytest.mark.parametrize("action", [*ON_SERVICES, *ON_CONTAINER])
def test_what_is_ours_goes_on(api, old, asked, action) -> None:
    log = asked(folder=old.worktree, banco=installation())
    press(api, old, action)
    assert did(
        log, {"start": "up", "stop_container": "rm", "container_logs": "logs"}.get(action, action)
    )


@pytest.mark.parametrize("action", ["down", "stop_container"])
def test_a_button_does_nothing_when_docker_does_not_say_whose_it_is(
    api, old, tmp_path, monkeypatch, action
) -> None:
    log = stand_in(tmp_path, monkeypatch, 'case "$1 $2" in "ps -a"|*inspect) exit 1;; esac')
    assert press(api, old, action)["log"]
    assert not did(log, "down") and not did(log, "rm")


@pytest.mark.parametrize("mine", [True, False])
def test_the_windows_show_only_the_services_of_the_task(old, asked, mine) -> None:
    """The Docker window opens a shell in them, and that of the databases may write there."""
    asked(folder=old.worktree if mine else ELSEWHERE)
    view = containers.view(old)
    assert ([service["name"] for service in view["services"]] == ["web"]) is mine
    assert (ELSEWHERE in view["error"]) is not mine
    if mine:
        assert published(old, "db", 5432) == ("127.0.0.1", 7)
    else:
        with pytest.raises(WorkbenchError):
            published(old, "db", 5432)


@pytest.mark.parametrize("mine", [True, False])
def test_the_window_shows_only_the_container_of_the_task(old, asked, mine) -> None:
    """It has a shell for it too."""
    asked(banco=installation() if mine else "0123456789ab")
    view = containers.view(old)
    shown = {"name": old.docker_name, "state": "running", "ports": []}
    assert view["container"] == (shown if mine else None)
    assert (old.docker_name in view["error"]) is not mine


def test_the_window_says_all_that_is_not_ours(old, asked) -> None:
    asked(folder=ELSEWHERE, banco="0123456789ab")
    error = containers.view(old)["error"]
    assert ELSEWHERE in error and f"container {old.docker_name} belongs" in error


def test_a_container_with_a_name_of_its_own_is_ours(task, tmp_path, monkeypatch) -> None:
    """Also with another label: it says where the home of Banco was, and the user may move it."""
    Path(task.worktree, "Dockerfile").write_text("FROM scratch\n")
    log = stand_in(tmp_path, monkeypatch, 'case "$1" in ps) echo c2 0123456789ab;; esac')
    containers.forget(task)
    assert did(log, "rm", "c2")


@pytest.mark.parametrize("action", ["run", "stop_container"])
def test_the_buttons_remove_the_container_they_asked_about(api, old, asked, action) -> None:
    """Another Banco may take the name while the image is being built."""
    log = asked(banco=installation())
    press(api, old, action)
    assert did(log, "rm", "c2") and not did(log, "rm", old.docker_name)


@pytest.mark.parametrize("action", ON_CONTAINER)
def test_a_button_waits_for_the_end_of_the_one_before(old, tmp_path, monkeypatch, action) -> None:
    """That one may be creating the container that this one has to remove."""
    number = tmp_path / "number"
    script = f"""case "$1" in
        build) echo $$ > {number}; exec sleep 30;;
        ps) kill -0 "$(cat {number})" 2>/dev/null && echo together >> {tmp_path / "docker.log"};;
    esac; exit 0"""
    log = stand_in(tmp_path, monkeypatch, script)
    containers.act(old, "run")
    wait_for(lambda: number.exists() and number.read_text().strip())
    number_of_questions = len(did(log, "ps"))
    containers.act(old, action)
    assert len(did(log, "ps")) > number_of_questions and "together" not in log.read_text()
    containers.act(old, "cancel")


def test_a_deleted_task_leaves_what_belongs_to_another_banco(api, old, asked, caplog) -> None:
    log = asked(folder=ELSEWHERE, banco="0123456789ab")
    assert api.delete(f"/api/tasks/{old.pk}/").status_code == 204
    assert not did(log, "down") and not did(log, "rm") and not did(log, "rmi")
    assert ELSEWHERE in caplog.text and f"container {old.docker_name} belongs" in caplog.text


@pytest.mark.parametrize("answer", ["exit 1", "exec sleep 30"])
def test_without_an_answer_nothing_is_stopped(old, tmp_path, monkeypatch, caplog, answer) -> None:
    log = stand_in(tmp_path, monkeypatch, f'case "$1 $2" in "ps -a") {answer};; esac')
    monkeypatch.setattr("workbench.services.ownership.PATIENCE", 0.5)
    containers.forget(old)
    assert not did(log, "down") and not did(log, "rm")
    assert "banco-" in caplog.text


@pytest.mark.parametrize("link", ["", "container", "task"])
def test_the_services_of_the_task_itself_are_stopped(old, asked, tmp_path, link) -> None:
    """Also those started before the update: Compose has always written the folder on them."""
    folder, shortcut = old.worktree, tmp_path / "link"
    shortcut.symlink_to(folder)
    if link == "task":
        old.worktree = str(shortcut)
    log = asked(folder=shortcut if link == "container" else folder)
    containers.forget(old)
    assert did(log, "down")


@pytest.mark.parametrize("label", [True, False])
def test_the_container_of_the_task_itself_goes(old, asked, label) -> None:
    """One without our label is from before."""
    log = asked(banco=installation() if label else "")
    containers.forget(old)
    assert did(log, "rm", "c2")


def test_nobody_else_has_the_services_of_a_name_of_its_own(task, tmp_path, monkeypatch) -> None:
    Path(task.worktree, "compose.yaml").write_text(COMPOSE)
    log = stand_in(tmp_path, monkeypatch, f'case "$1 $2" in "ps -a") echo c1 {ELSEWHERE};; esac')
    containers.forget(task)
    assert did(log, "down") and "working_dir" not in log.read_text()
