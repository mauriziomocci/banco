"""What Banco leaves in Docker when a task goes. The real ones need only a running Docker."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import wait_for
from workbench.errors import WorkbenchError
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
    return log


@pytest.mark.parametrize("script", ["echo cannot connect >&2; exit 1", "exec sleep 30"])
def test_a_docker_that_does_not_answer_keeps_no_task(
    api, task, tmp_path, monkeypatch, script
) -> None:
    log = stand_in(tmp_path, monkeypatch, script)
    monkeypatch.setattr("workbench.services.containers.PATIENCE", 0.5)
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    assert log.exists()
    assert not Task.objects.filter(pk=task.pk).exists()


def test_what_may_be_left_is_in_the_log(task, tmp_path, monkeypatch, caplog) -> None:
    stand_in(tmp_path, monkeypatch, "exec sleep 30")
    monkeypatch.setattr("workbench.services.containers.PATIENCE", 0.5)
    containers.forget(task)
    assert task.docker_name in caplog.text


@pytest.fixture
def built(docker_task):
    """A task with its image."""
    task = docker_task
    Path(task.worktree, "Dockerfile").write_text('FROM scratch\nCMD ["/none"]\n')
    name = task.docker_name
    containers.act(task, "run")
    wait_for(lambda: not containers.view(task)["running"], timeout=60)
    assert docker("images", "-q", name)
    yield task, name
    docker("rm", "-f", name, f"{name}-other")
    docker("rmi", "-f", name, f"{name}-mine")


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
    subprocess.run(
        ["docker", "build", "-q", "-t", name, "-"], input="FROM scratch\nLABEL a=b\n", text=True
    )
    containers.forget(task)
    assert docker("images", "-q", name)


@needs_docker
def test_an_image_in_use_stays(built) -> None:
    task, name = built
    assert docker("create", "--name", f"{name}-other", name)
    containers.forget(task)
    assert docker("images", "-q", name)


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
    if from_before:
        with pytest.raises(WorkbenchError):
            containers.act(ours, "up")
    else:
        up(ours)
        assert docker("container", "inspect", f"{ours.docker_name}-db-1")
        assert docker("exec", f"{ours.docker_name}-db-1", "ls", "/data") == ""
    containers.forget(ours)
    assert docker("exec", service, "ls", "/data") == "theirs"
