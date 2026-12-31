"""What Banco leaves in Docker when a task goes. The real ones need only a running Docker."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import wait_for
from workbench.models import Task
from workbench.services import shell
from workbench.services.containers import containers

pytestmark = pytest.mark.django_db(transaction=True)


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], capture_output=True, text=True, check=False)
    return done.stdout.strip() if done.returncode == 0 else ""


running = shutil.which("docker") and docker("version", "--format", "{{.Server.Version}}")
needs_docker = pytest.mark.skipif(not running, reason="Docker is not running")


def stand_in(tmp_path: Path, monkeypatch, script: str) -> Path:
    """A Docker that writes down what it is asked, and then does what `script` says."""
    program, log = tmp_path / "bin" / "docker", tmp_path / "docker.log"
    program.parent.mkdir()
    program.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n{script}\n')
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{program.parent}:/usr/bin:/bin")
    if SILENT in script:  # The others answer, however long they take to start.
        monkeypatch.setattr("workbench.services.ownership.PATIENCE", 5)
    return log


SWITCHED_OFF = "echo cannot connect >&2; exit 1"
SILENT = ": silent; exec sleep 30"  # Told by its first word: others too sleep.


@pytest.mark.parametrize("script", [SWITCHED_OFF, SILENT])
def test_a_docker_that_does_not_answer_keeps_no_task(
    api, task, tmp_path, monkeypatch, caplog, script
) -> None:
    stand_in(tmp_path, monkeypatch, script)
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    # Docker was asked. Not from what the stand-in writes: on a busy machine it may start too late.
    assert task.docker_name in caplog.text
    assert not Task.objects.filter(pk=task.pk).exists()


@pytest.mark.parametrize(
    ("script", "reason"), [(SWITCHED_OFF, "cannot connect"), (SILENT, "within 5 s")]
)
def test_what_may_be_left_is_in_the_log(
    task, tmp_path, monkeypatch, caplog, script, reason
) -> None:
    stand_in(tmp_path, monkeypatch, script)
    containers.forget(task)
    assert task.docker_name in caplog.text and reason in caplog.text


HOLDS = 'case "$1" in ps) echo c1;; images) echo i1;; *) echo "refused <$1>" >&2; exit 1;; esac'


def test_what_docker_refuses_to_remove_does_not_keep_the_rest(
    task, tmp_path, monkeypatch, caplog
) -> None:
    Path(task.worktree, "compose.yaml").write_text("services: {}\n")
    log = stand_in(tmp_path, monkeypatch, HOLDS)
    containers.forget(task)
    asked = log.read_text()
    assert "rm -f c1\n" in asked and f"rmi {task.docker_name}\n" in asked and " down " in asked
    assert all(f"refused <{command}>" in caplog.text for command in ("rm", "rmi", "compose"))


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        (HOLDS.replace("echo i1", "echo busy >&2; exit 1"), "busy"),
        (HOLDS.replace("*)", f"rm) {SILENT};; *)"), "within 10 s"),
    ],
)
def test_the_container_is_the_first_to_go(
    task, tmp_path, monkeypatch, caplog, script, reason
) -> None:
    """Whatever Docker does afterwards."""
    log = stand_in(tmp_path, monkeypatch, script)
    containers.forget(task)
    assert "rm -f c1\n" in log.read_text()
    assert task.docker_name in caplog.text and reason in caplog.text


def build(name: str, *lines: str) -> None:
    """An image that Banco did not build."""
    recipe = "\n".join(["FROM scratch", 'CMD ["/none"]', *lines])
    subprocess.run(["docker", "build", "-q", "-t", name, "-"], input=recipe, text=True, check=True)


@pytest.fixture
def named(docker_task):
    """A task from before and its name in Docker, where nothing with that name stays."""
    docker_task.docker_mark = ""
    docker_task.save()
    name = docker_task.docker_name
    yield docker_task, name
    docker("rm", "-f", name, f"{name}-other", f"other-{name}")
    docker("rmi", "-f", name, f"{name}-mine")


@pytest.fixture
def built(named):
    """A task with its image."""
    task, name = named
    Path(task.worktree, "Dockerfile").write_text('FROM scratch\nCMD ["/none"]\n')
    containers.act(task, "run")
    wait_for(lambda: not containers.view(task)["running"], timeout=60)
    assert docker("images", "-q", name)
    return named


@needs_docker
def test_the_image_of_a_deleted_task_goes(api, built) -> None:
    task, name = built
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    assert not docker("images", "-q", name)


@needs_docker
def test_an_image_somebody_else_gave_the_same_name_stays(built) -> None:
    """Another Banco on this machine counts its tasks from one too."""
    task, name = built
    docker("rm", "-f", name)
    docker("tag", name, f"{name}-mine")  # one of ours is still there, with another name
    build(name)
    containers.forget(task)
    assert docker("images", "-q", name)


@needs_docker
def test_the_container_of_another_banco_stays(named) -> None:
    task, name = named
    build(name, "LABEL banco.image=another")
    assert docker("create", "--name", name, name)
    containers.forget(task)
    assert docker("container", "inspect", name)


@needs_docker
def test_a_container_from_before_the_label_goes(named) -> None:
    task, name = named
    build(name)
    assert docker("create", "--name", name, name)
    containers.forget(task)
    assert not docker("container", "inspect", name)


@needs_docker
@pytest.mark.parametrize("longer", ["{}-other", "other-{}"])
def test_a_container_with_a_longer_name_stays(built, longer) -> None:
    task, name = built
    docker("rm", "-f", name)
    assert docker("create", "--name", longer.format(name), name)
    containers.forget(task)
    assert docker("container", "inspect", longer.format(name))


@needs_docker
def test_an_image_in_use_stays(built, caplog) -> None:
    task, name = built
    assert docker("create", "--name", f"{name}-other", name)
    containers.forget(task)
    assert docker("images", "-q", name)
    assert name in caplog.text


@needs_docker
def test_the_name_the_user_gave_to_the_image_stays(built) -> None:
    task, name = built
    docker("tag", name, f"{name}-mine")
    containers.forget(task)
    assert (docker("images", "-q", name), bool(docker("images", "-q", f"{name}-mine"))) == (
        "",
        True,
    )


@needs_docker
def test_banco_ending_leaves_the_containers_of_the_window(built) -> None:
    """A container takes the labels of its image: that one must not be the label of the sweep."""
    _task, name = built
    shell._remove_containers(shell.container_flags()[1])
    assert docker("container", "inspect", name)


SERVICES = """\
services:
  db:
    image: busybox
    command: sleep 600
    stop_signal: SIGKILL
    volumes: ["data:/data"]
volumes:
  data:
"""


@needs_docker
@pytest.mark.parametrize("from_before", [False, True])
def test_two_bancos_share_nothing(docker_task, make_task, request, from_before) -> None:
    """Two tasks with the same number, one in each Banco: never together in one database."""

    def ready(task: Task) -> Task:
        Path(task.worktree, "compose.yaml").write_text(SERVICES)
        if from_before:
            task.docker_mark = ""
            task.save()
        request.addfinalizer(lambda: clean(task.docker_name))
        request.addfinalizer(lambda: containers.act(task, "cancel"))  # the first to run
        return task

    def clean(name: str) -> None:
        docker("rm", "-f", f"{name}-db-1")
        docker("network", "rm", f"{name}_default")
        docker("volume", "rm", f"{name}_data")

    def up(task: Task) -> None:
        containers.act(task, "up")
        wait_for(lambda: not containers.view(task)["running"], timeout=60)

    theirs = ready(docker_task)
    up(theirs)
    service = f"{theirs.docker_name}-db-1"
    docker("exec", service, "touch", "/data/theirs")
    assert docker("exec", service, "ls", "/data") == "theirs"
    Task.objects.all().delete()  # it stays in Docker, as for a Banco with another database
    ours = ready(make_task(pk=theirs.pk, title="Another Banco"))
    up(ours)
    if from_before:
        assert theirs.worktree in containers.view(ours)["log"]
    else:
        docker("exec", f"{ours.docker_name}-db-1", "touch", "/data/ours")
        assert docker("exec", f"{ours.docker_name}-db-1", "ls", "/data") == "ours"
    containers.forget(ours)
    assert docker("exec", service, "ls", "/data") == "theirs"
