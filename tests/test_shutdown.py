"""What Banco started ends with it: each program has its own group, so nobody else would end it."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import wait_for
from workbench.services import shell
from workbench.services.interpreters import Interpreter
from workbench.services.runtime import runtime
from workbench.services.shell import stream

pytestmark = pytest.mark.django_db(transaction=True)

SERVER = """
import os, signal, sys, threading, time
import django
django.setup()
from workbench.services.runtime import runtime
from workbench.services.shell import stream
said = threading.Event()
def on_output(text):
    print(text, end="", flush=True)
    said.set()
command = eval(sys.argv[1])
runtime.submit(stream(command, "/", dict(os.environ), on_output))
said.wait(10)
time.sleep(0.5)
if sys.argv[2:]:
    import config.asgi
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    os.kill(os.getpid(), signal.SIGHUP)
    time.sleep(5)
"""
# A stand-in for Docker: it says which containers exist and writes down what it is asked.
DOCKER = """#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
case "$1" in ps) echo c0ffee ;; run) echo started; exec sleep 300 ;; esac
"""


def serve(tmp_path: Path, command: object, *how: str) -> str:
    """Run a server that starts a command and ends. Returns what the command said."""
    docker = tmp_path / "docker"
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    env = os.environ | {
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "BANCO_HOME": str(tmp_path),
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "DOCKER_LOG": str(tmp_path / "docker.log"),
    }
    line = [sys.executable, "-c", SERVER, repr(command), *how]
    return subprocess.run(line, env=env, capture_output=True, text=True, timeout=30).stdout


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def ended(pid: int) -> None:
    try:
        wait_for(lambda: not alive(pid), timeout=3)
    finally:
        if alive(pid):
            os.kill(pid, 9)


@pytest.mark.parametrize("how", [[], ["hangup"]], ids=["stopped", "terminal closed"])
def test_a_running_program_ends_with_banco(tmp_path, how) -> None:
    ended(int(serve(tmp_path, "echo $$; exec sleep 300", *how).split()[0]))


def test_what_a_command_left_behind_ends_with_banco(tmp_path) -> None:
    """The shell is over, the server it started with "&" still writes to us."""
    ended(int(serve(tmp_path, "sleep 300 & echo $!").split()[0]))


def test_a_container_ends_with_banco(tmp_path) -> None:
    """Ending the client of Docker leaves the container alive, with its port."""
    serve(tmp_path, ["docker", "run", "--label", "banco.run=x1", "image"])
    calls = (tmp_path / "docker.log").read_text().splitlines()
    assert calls[1:] == ["ps -aq --filter label=banco.run=x1", "rm -f c0ffee"]


def test_a_stopped_command_takes_its_container_away(tmp_path, monkeypatch) -> None:
    docker = tmp_path / "docker"
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(tmp_path / "docker.log"))
    command = ["docker", "run", "--label", "banco.run=x2", "image"]
    runtime.run(stream(command, tmp_path, dict(os.environ), timeout=0.5))
    assert "rm -f c0ffee" in (tmp_path / "docker.log").read_text()


def test_every_run_in_a_container_can_be_found(task) -> None:
    place = Interpreter(task, "image:python")
    first, second = (place.wrap(["python"]) for _ in range(2))
    labels = [w for line in (first, second) for w in line if w.startswith("banco.run=")]
    assert len(set(labels)) == 2


def test_programs_start_from_one_place() -> None:
    """Started elsewhere, a program would not end with Banco."""
    services = Path(shell.__file__).parent
    found = {p.name for p in services.rglob("*.py") if "create_subprocess_" in p.read_text()}
    assert found == {"shell.py"}
