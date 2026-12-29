"""The name of a task in Docker: another Banco on this machine numbers its tasks from one too."""

import re
import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import translation

from tests.conftest import wait_for
from tests.test_containers import stand_in
from workbench.errors import WorkbenchError
from workbench.models import CheckRun, Project, Task
from workbench.services import agent_tools
from workbench.services.containers import containers
from workbench.services.databases import published
from workbench.services.debug import debugger
from workbench.services.engines.base import Job
from workbench.services.interpreters import Interpreter, run_line
from workbench.services.runtime import runtime
from workbench.services.sessions import manager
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
            *" config --format json") echo '{{"services": {{}}}}';;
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
    assert not any(did(log, word) for word in ("build", "up", "down", action))


def test_the_refusal_is_in_the_language_of_who_pressed_the_button(old, asked) -> None:
    asked(folder=ELSEWHERE)
    with translation.override("it"):
        containers.act(old, "down")
    assert "Rimuovili da lì" in wait_for(lambda: containers.view(old)["log"])


def changing(folder: str, script: str, tmp_path: Path, monkeypatch) -> Path:
    """A Docker where another Banco takes the name while an image is being built."""
    built = tmp_path / "built"
    script = script.format(built=built, elsewhere=ELSEWHERE, mine=folder)
    return stand_in(tmp_path, monkeypatch, script)


def test_the_services_that_change_owner_during_a_build_are_left_alone(
    api, old, tmp_path, monkeypatch
) -> None:
    script = """case "$*" in
        *" build"*) touch {built};;
        *compose.project=*) [ -e {built} ] && echo c1 {elsewhere} || echo c1 {mine};;
    esac"""
    log = changing(old.worktree, script, tmp_path, monkeypatch)
    assert ELSEWHERE in press(api, old, "up")["log"]
    assert did(log, "compose", "build") and not did(log, "up")


def test_the_container_that_changes_owner_during_a_build_is_left_alone(
    api, old, tmp_path, monkeypatch
) -> None:
    script = """case "$*" in
        build*) touch {built};;
        *name=^*) [ -e {built} ] && echo c2 0123456789ab;;
    esac; exit 0"""
    log = changing(old.worktree, script, tmp_path, monkeypatch)
    assert f"container {old.docker_name} belongs" in press(api, old, "run")["log"]
    assert did(log, "build") and not did(log, "rm") and not did(log, "run")


@pytest.mark.parametrize("body", [{"action": "erase"}, {"action": "up", "service": "--help"}])
def test_what_no_button_asks_for_is_refused(api, old, asked, body) -> None:
    log = asked(folder=old.worktree)
    assert api.post(f"/api/tasks/{old.pk}/docker/", body, format="json").status_code == 409
    assert not log.exists()


def test_one_service_is_built_with_those_it_needs(old, asked) -> None:
    """As `up --build` did, when the two were one command."""
    log = asked(folder=old.worktree)
    containers.act(old, "up", "web")
    wait_for(lambda: not containers.view(old)["running"])
    assert did(log, "up", "-d", "web")
    assert did(log, "build", "--with-dependencies", "web")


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
        with pytest.raises(WorkbenchError, match=ELSEWHERE):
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
    before = len(did(log, "ps"))
    containers.act(old, action)
    wait_for(lambda: len(did(log, "ps")) > before)
    assert "together" not in log.read_text()
    containers.act(old, "cancel")


# Compose starts the services that the one of the interpreter needs, or makes them again.
@pytest.fixture
def inside(old) -> Task:
    """The project runs in a Compose service."""
    Project.objects.update(interpreter="compose:web", checks=["pytest"])
    Path(old.worktree, "manage.py").write_text("")
    Path(old.worktree, "celery.py").write_text('app = Celery("shop")\n')
    return Task.objects.get(pk=old.pk)


@pytest.mark.parametrize(
    ("route", "body"),
    [
        ("django", None),
        ("migrations", None),
        ("celery", None),
        ("debug", {"action": "launch", "command": "manage.py"}),
        ("databases", {"action": "schema", "connection": "django:default"}),
        ("map", {"connection": "django:default", "sql": "select 1"}),
    ],
)
def test_nothing_runs_among_the_services_of_another_banco(api, inside, asked, route, body) -> None:
    log, url = asked(folder=ELSEWHERE), f"/api/tasks/{inside.pk}/{route}/"
    answer = api.post(url, body, format="json") if body else api.get(url)
    assert answer.status_code == 409 and ELSEWHERE in answer.json()["detail"]
    assert not did(log, "compose", "run")


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ("echo cannot connect >&2; exit 1", "cannot connect"),
        ("exec sleep 30", "docker did not respond within 0.5 seconds."),
    ],
)
def test_the_terminal_says_why_also_when_docker_is_off(
    api, inside, tmp_path, monkeypatch, answer, said
) -> None:
    stand_in(tmp_path, monkeypatch, answer)
    monkeypatch.setattr("workbench.services.ownership.PATIENCE", 0.5)
    config = {"type": "shell", "command": "ls"}
    monkeypatch.setattr(Interpreter, "_ports", lambda _place: [])
    answer = api.post(f"/api/tasks/{inside.pk}/run-line/", config, format="json")
    assert (answer.status_code, answer.json()["text"]) == (200, f"echo '{said}'")


def test_the_reason_says_how_to_free_the_name(old, asked) -> None:
    """To stop them is not enough: a stopped container still has the name."""
    asked(folder=ELSEWHERE)
    assert "Stop all" in containers.view(old)["error"]


def test_a_connection_that_is_gone_is_only_not_found(api, inside, asked) -> None:
    """The services have nothing to do with a connection that the user saved, then removed."""
    asked(folder=ELSEWHERE)
    body = {"action": "schema", "connection": "99"}
    answer = api.post(f"/api/tasks/{inside.pk}/databases/", body, format="json")
    assert answer.json()["detail"] == "Connection not found."


def test_the_databases_say_why_with_the_answer_of_always(api, inside, asked) -> None:
    log = asked(folder=ELSEWHERE)
    answer = api.get(f"/api/tasks/{inside.pk}/databases/")
    assert answer.status_code == 200 and ELSEWHERE in answer.json()["problem"]
    assert not did(log, "compose", "run")


def test_a_check_says_why_it_did_not_run(api, inside, asked) -> None:
    log = asked(folder=ELSEWHERE)
    assert api.post(f"/api/tasks/{inside.pk}/checks/run/").status_code < 300
    done = wait_for(lambda: inside.check_runs.exclude(status=CheckRun.Status.RUNNING).first())
    assert done.status == CheckRun.Status.FAILED and ELSEWHERE in done.output
    assert not did(log, "compose", "run")


def test_an_agent_is_told_why(inside, asked) -> None:
    log = asked(folder=ELSEWHERE)
    arguments = {"command": "ls", "title": "Files"}
    with pytest.raises(WorkbenchError, match=ELSEWHERE):
        runtime.run(agent_tools.call(inside.pk, "acceptEdits", "record_command", arguments))
    assert not did(log, "compose", "run")


def turn(task: Task, prompt: str = "Go on") -> Job:
    Task.objects.filter(pk=task.pk).update(queue=[prompt])
    return manager._next_job(task.pk)


def test_every_turn_says_how_to_run_whatever_docker_says(inside, asked) -> None:
    """Not in the instructions: a resumed conversation keeps those of its first turn."""
    log = asked(folder=ELSEWHERE)
    job = turn(inside)
    assert "record_command" in job.prompt and job.prompt.endswith("Go on")
    # The line would run among the services of whoever has them then: nobody asks in a shell.
    assert f"-p {inside.docker_name}" not in job.prompt
    assert job.instructions == "" and not log.exists()


def test_a_name_of_its_own_gives_the_line_at_every_turn(inside) -> None:
    Task.objects.filter(pk=inside.pk).update(docker_mark="0a1b2c3d")
    job = turn(inside)
    assert f"docker compose -p banco-{inside.pk}-0a1b2c3d" in job.prompt
    assert job.instructions == ""
    Project.objects.update(interpreter="image:shop")
    assert "compose" not in turn(inside).prompt


def test_a_command_of_claude_code_stays_the_first_word(inside) -> None:
    assert turn(inside, "/compact").prompt == "/compact"


def test_the_terminal_says_why_instead_of_the_line(api, inside, asked) -> None:
    """The terminal runs what it gets: the reason must be only words for it."""
    folder = f"{ELSEWHERE}; echo $(echo made)"
    asked(folder=folder)
    config = {"type": "python", "command": "manage.py check"}
    answer = api.post(f"/api/tasks/{inside.pk}/run-line/", config, format="json")
    assert answer.status_code == 200
    said = subprocess.check_output(["/bin/sh", "-c", answer.json()["text"]], text=True)
    assert folder in said


def test_an_image_asks_nothing(inside, asked) -> None:
    """Its container has no name that another Banco may have."""
    log = asked(folder=ELSEWHERE)
    assert Interpreter(inside, "image:shop").wrap(["python"])[:2] == ["docker", "run"]
    assert not log.exists()


def test_a_docker_switched_off_is_not_another_banco(inside, tmp_path, monkeypatch) -> None:
    stand_in(tmp_path, monkeypatch, "echo cannot connect >&2; exit 1")
    with pytest.raises(WorkbenchError, match="^cannot connect$"):
        Interpreter(inside).wrap(["python"])


@pytest.mark.parametrize("mine", ["name", "folder"])
def test_what_is_ours_runs_among_its_services(inside, asked, mine) -> None:
    asked(folder=ELSEWHERE if mine == "name" else inside.worktree)
    if mine == "name":
        inside.docker_mark = "0a1b2c3d"
    line = Interpreter(inside).wrap(["python"])
    assert line[:4] == ["docker", "compose", "-p", inside.docker_name] and "run" in line
    assert shlex.join(line[:4]) in run_line(inside, {"type": "python", "command": "x.py"})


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
