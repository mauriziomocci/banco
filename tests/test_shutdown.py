"""What Banco started ends with it: each program has its own group, so nobody else would end it."""

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from asyncio.subprocess import Process
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import wait_for
from workbench.errors import WorkbenchError
from workbench.services import shell
from workbench.services.browser import Page
from workbench.services.interpreters import Interpreter
from workbench.services.runtime import runtime
from workbench.services.shell import container_flags, stream

pytestmark = pytest.mark.django_db(transaction=True)

SERVER = """
import os, signal, sys, threading, time
import django
django.setup()
from workbench.services.runtime import runtime
runtime.loop  # started before `shell` is imported: the order of the end must not depend on it
from workbench.services.shell import container_flags, stream
said = threading.Event()
def on_output(text):
    print(text, end="", flush=True)
    said.set()
commands = eval(sys.argv[1])
async def work():
    for command in commands:
        await stream(command, "/", dict(os.environ), on_output)
    print("reacted", flush=True)
runtime.submit(work())
said.wait(10)
time.sleep(0.5)
if "killed" in sys.argv:
    os.killpg(0, signal.SIGKILL)  # as macOS does with what an application leaves
if "hangup" in sys.argv:
    import config.asgi
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    os.kill(os.getpid(), signal.SIGHUP)
    time.sleep(5)
"""
# A stand-in for Docker: it says which containers exist and writes down what it is asked.
DOCKER = """#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
case "$1" in ps) sleep 0.4; echo c0ffee ;; run) echo started; exec sleep 300 ;; esac
"""


def serve(tmp_path: Path, commands: str, *how: str) -> str:
    """Run a server that starts one command after the other, and ends. Returns what they said."""
    docker = tmp_path / "docker"
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    env = os.environ | {
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "BANCO_HOME": str(tmp_path),
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "DOCKER_LOG": str(tmp_path / "docker.log"),
    }
    line = [sys.executable, "-c", SERVER, f"[{commands}]", *how]
    done = subprocess.run(
        line, env=env, capture_output=True, text=True, timeout=30, start_new_session=True
    )
    return done.stdout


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


@pytest.mark.parametrize(
    "how", [[], ["hangup"], ["killed"]], ids=["stopped", "terminal closed", "killed"]
)
def test_a_running_program_ends_with_banco(tmp_path, how) -> None:
    ended(int(serve(tmp_path, "'echo $$; exec sleep 300'", *how).split()[0]))


@pytest.mark.parametrize("how", [[], ["killed"]], ids=["stopped", "killed"])
@pytest.mark.parametrize("output", ["", ">/dev/null 2>&1"], ids=["heard", "silent"])
def test_what_a_command_left_behind_ends_with_banco(tmp_path, output, how) -> None:
    ended(int(serve(tmp_path, f"'sleep 300 {output} & echo $!'", *how).split()[0]))


def test_a_silent_one_is_remembered_when_others_start(tmp_path) -> None:
    said = serve(tmp_path, "'sleep 300 >/dev/null 2>&1 & echo $!', 'echo later; sleep 300'")
    assert "later" in said
    ended(int(said.split()[0]))


def test_nobody_reacts_to_the_end_of_its_program(tmp_path) -> None:
    """A session that saw its program die would be marked as failed, and not resumed."""
    said = serve(tmp_path, "'echo $$; exec sleep 300'", "hangup")
    assert said and "reacted" not in said
    assert (tmp_path / "docker.log").exists()  # it took the time in which one could react


def test_a_number_taken_by_somebody_else_is_left_alone() -> None:
    """The system gives the number of a finished program to another one, sooner or later."""
    stranger = subprocess.Popen(["sleep", "300"], start_new_session=True)
    try:
        finished = SimpleNamespace(pid=stranger.pid, returncode=0)
        assert not shell._goes_on(finished)
        assert shell._goes_on(SimpleNamespace(pid=stranger.pid, returncode=None))
    finally:
        stranger.kill()
        stranger.wait()


@pytest.mark.parametrize("name", ["sh", "dash", "bash"])
def test_the_guard_leaves_a_number_taken_by_somebody_else_alone(name) -> None:
    """The shell of a system is one of these: they do not read `kill` in the same way."""
    if not (program := shutil.which(name)):
        pytest.skip(f"{name} is not installed")
    stranger = subprocess.Popen(["sleep", "300"], start_new_session=True)
    try:
        said = f"over:{stranger.pid}\n".encode()
        subprocess.run([program, *shell.GUARD[1:]], input=said, timeout=5)
        assert stranger.poll() is None
        subprocess.run([program, *shell.GUARD[1:]], input=said[5:], timeout=5)
        assert stranger.wait(5) == -signal.SIGKILL
    finally:
        stranger.kill()
        stranger.wait()


@pytest.fixture
def alone(monkeypatch) -> None:
    """A guard for this test, that knows nothing of the programs of the others."""
    monkeypatch.setattr(shell, "_started", {})
    monkeypatch.setattr(shell, "_guard", None)


def test_the_guard_is_told_when_a_program_is_over(alone, tmp_path, monkeypatch) -> None:
    """Also when nothing else starts: from now on its number may be of somebody else."""
    told = tmp_path / "told"
    writer = ["/bin/sh", "-c", f"exec cat > {shlex.quote(str(told))}"]
    monkeypatch.setattr(shell, "GUARD", writer)
    _code, said = runtime.run(stream("echo $$", tmp_path, dict(os.environ)))
    pid = said.strip()
    wait_for(lambda: told.exists() and len(told.read_text().splitlines()) == 2, 3)
    assert told.read_text().splitlines() == [pid, f"over:{pid}"]


def sleeping() -> Process:
    return runtime.run(shell.start(["/bin/sleep", "300"]))


def test_a_guard_that_died_is_replaced(alone) -> None:
    """The new one is told of everything that runs, and not only of what starts now."""
    first = sleeping()
    shell._guard.kill()
    os.waitid(os.P_PID, shell._guard.pid, os.WEXITED | os.WNOWAIT)
    second = sleeping()
    shell._guard.stdin.close()  # what the system does when Banco dies
    ended(first.pid)
    ended(second.pid)


def test_a_program_starts_also_without_a_guard(alone, monkeypatch, caplog) -> None:
    monkeypatch.setattr(shell, "GUARD", ["/nonexistent"])
    process = sleeping()
    assert alive(process.pid)
    shell.end(process)
    assert "would outlive Banco: " in caplog.text and "/nonexistent" in caplog.text


BROWSING = """
import sys, time
import django
django.setup()
from pathlib import Path
from workbench.services.browser import Page
from workbench.services.runtime import runtime
runtime.submit(Page().start())
while not list(Path(sys.argv[1]).glob("banco-browser-*/written*")):
    time.sleep(0.05)
"""
# Its helpers go on writing until the very end, as those of Chrome do.
BROWSER = """#!/bin/sh
for word; do case $word in --user-data-dir=*) cd "${word#*=}" ;; esac; done
for helper in 1 2 3 4; do
  (n=0; while :; do n=$((n+1)); mkdir -p "d$n"; : > "d$n/$helper"; : > "written$helper"; done) &
done
wait
"""


def test_the_profile_of_the_browser_is_deleted_when_banco_ends(tmp_path) -> None:
    program, folder = tmp_path / "browser", tmp_path / "temporary"
    program.write_text(BROWSER)
    program.chmod(0o755)
    folder.mkdir()
    env = os.environ | {
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "BANCO_HOME": str(tmp_path),
        "BANCO_BROWSER": str(program),
        "TMPDIR": str(folder),
    }
    line = [sys.executable, "-c", BROWSING, str(folder)]
    subprocess.run(line, env=env, check=True, timeout=30)
    assert list(folder.glob("banco-browser-*")) == []


@pytest.mark.parametrize("program", ["/usr/bin/false", "/nonexistent"], ids=["ends", "missing"])
def test_the_profile_of_a_browser_that_is_closed_is_deleted(
    tmp_path, monkeypatch, settings, program
) -> None:
    """At once, and not when Banco ends, also when a last write puts back a part of it."""
    settings.BANCO_BROWSER = program
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    monkeypatch.setattr(shell, "_private_folders", set())
    delete, tried = shutil.rmtree, []

    def with_a_last_write(folder: str, **options: bool) -> None:
        delete(folder, **options)
        if not tried:
            os.makedirs(f"{folder}/late")
        tried.append(folder)

    monkeypatch.setattr(shutil, "rmtree", with_a_last_write)
    with pytest.raises((WorkbenchError, FileNotFoundError)):
        runtime.run(Page().start())
    assert list(temporary.iterdir()) == []
    assert shell._private_folders == set()


RESISTING = """
import atexit, os, time
atexit.register(lambda: print(time.monotonic() - began))  # the first registered is the last to run
import django
django.setup()
from workbench.services import shell
for _ in range(3):
    shell.private_folder("banco-test-")
os.chmod(os.environ["TMPDIR"], 0o500)
began = time.monotonic()
"""


def test_the_folders_that_cannot_be_deleted_share_one_second(tmp_path) -> None:
    """`./banco stop` waits for ten in all, whatever their number."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    env = os.environ | {
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "BANCO_HOME": str(tmp_path),
        "TMPDIR": str(folder),
    }
    line = [sys.executable, "-c", RESISTING]
    try:
        done = subprocess.run(line, env=env, capture_output=True, text=True, timeout=30, check=True)
    finally:
        folder.chmod(0o700)
    assert len(list(folder.iterdir())) == 3
    assert 1 <= float(done.stdout) < 2


def test_a_folder_that_resisted_is_tried_again_when_banco_ends(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(shell, "_private_folders", set())
    folder = Path(shell.private_folder("banco-test-"))
    tmp_path.chmod(0o500)
    try:
        shell.delete(str(folder))
    finally:
        tmp_path.chmod(0o700)
    assert folder.exists()
    shell.delete(*shell._private_folders)
    assert not folder.exists()


def test_the_containers_end_with_banco(tmp_path) -> None:
    """Ending the client of Docker leaves the container alive, with its port."""
    serve(tmp_path, "['docker', 'run', *container_flags(), 'image']", "hangup")
    ran, looked, removed = (tmp_path / "docker.log").read_text().splitlines()
    label = ran.split()[2]
    assert label.startswith("banco.server=")
    assert (looked, removed) == (f"ps -aq --filter label={label}", "rm -f c0ffee")


def test_a_command_beside_the_server_leaves_its_containers_alone(tmp_path) -> None:
    """`./banco password`, given while Banco works, shares its home and nothing else."""
    serve(tmp_path, "'echo done'")
    assert not (tmp_path / "docker.log").exists()


@pytest.mark.parametrize("fails", ["ps", "rm"])
def test_the_log_says_which_containers_may_be_left(tmp_path, monkeypatch, caplog, fails) -> None:
    docker = tmp_path / "docker"
    docker.write_text(f'#!/bin/sh\n[ "$1" = {fails} ] && exit 1\necho c0ffee\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/bin")
    shell._remove_containers("banco.server=x")
    assert "banco.server=x may still be running" in caplog.text


def test_without_docker_there_is_nothing_to_say(tmp_path, monkeypatch, caplog) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    shell._remove_containers("banco.server=x")
    assert not caplog.text


def test_only_a_run_gets_a_label_of_its_own() -> None:
    label = container_flags()[1]
    line = f"docker ps --filter label={label} && docker run --label {label} image"
    words, own = shell._with_own_label(["/bin/sh", "-c", line])
    assert words[2] == line.replace(" image", f" --label {own} image")
    looking = ["docker", "ps", "--filter", f"label={label}"]
    assert shell._with_own_label(looking) == (looking, "")


@pytest.mark.parametrize("by_hand", [False, True], ids=["words", "text of an agent"])
def test_a_stopped_command_takes_only_its_container_away(tmp_path, monkeypatch, by_hand) -> None:
    docker = tmp_path / "docker"
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(tmp_path / "docker.log"))
    words = ["docker", "run", *container_flags(), "image"]
    command = f"cd / && {shlex.join(words)}" if by_hand else words
    runtime.run(stream(command, tmp_path, dict(os.environ), timeout=0.5))
    ran, looked, removed = (tmp_path / "docker.log").read_text().splitlines()
    own = next(word for word in ran.split() if word.startswith("banco.run="))
    assert (looked, removed) == (f"ps -aq --filter label={own}", "rm -f c0ffee")


def test_every_container_of_a_project_is_marked(task) -> None:
    """Also those that the agents start with the line they are told."""
    place = Interpreter(task, "image:python")
    assert shlex.join(container_flags()) in shlex.join(place.wrap(["python"]))
    assert shlex.join(container_flags()) in place.advice()
    assert place.advice() == place.advice()


def test_programs_start_from_one_place() -> None:
    """Started elsewhere, a program would not end with Banco. A terminal ends by losing its own."""
    services = Path(shell.__file__).parent
    starts = re.compile(r"create_subprocess_|Popen\(")
    found = {p.name for p in services.rglob("*.py") if starts.search(p.read_text())}
    assert found == {"shell.py", "terminal.py"}
