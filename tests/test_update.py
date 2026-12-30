"""`./banco update` on a stand-in: the real launcher, with a tiny server behind it."""

import os
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.request import urlopen

import pytest

from tests.conftest import run, wait_for

LAUNCHER = Path(__file__).parent.parent / "banco"
MANAGE = """\
import os, pathlib, signal, sqlite3, sys, time
home = pathlib.Path(os.environ["BANCO_HOME"])
version = pathlib.Path("version.txt").read_text()
if sys.argv[1] == "migrate":
    if (home / "impatient").exists():
        os.killpg(0, signal.SIGTERM)
    with sqlite3.connect(home / "banco.sqlite3") as connection:
        connection.execute("create table if not exists seen (version text)")
        connection.execute("insert into seen values (?)", [version])
if sys.argv[1] == "check":
    (home / "checking").touch()
    time.sleep(60 if "slow" in version else 0)
    if "locked" in version:
        pathlib.Path(".git/index.lock").touch()
    if "logged" in version:
        # What a version that dies while writing leaves next to the data: a valid log.
        log = home / "banco.sqlite3-wal"
        connection = sqlite3.connect(home / "banco.sqlite3")
        connection.execute("pragma journal_mode=wal")
        connection.execute("insert into seen values ('unfinished')")
        connection.commit()
        content = log.read_bytes()
        connection.close()
        log.write_bytes(content)
    sys.exit("check failed" if "broken" in version else 0)
"""
DAPHNE = """\
import os, pathlib, sys, threading, time
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer
version = pathlib.Path("version.txt").read_text().encode()
if b"mute" in version:
    sys.exit("this version does not start")
def end_with_the_tests():
    while True:
        try:
            os.kill(int(os.environ["PID_OF_THE_TESTS"]), 0)
        except ProcessLookupError:
            os._exit(0)
        time.sleep(0.5)
threading.Thread(target=end_with_the_tests, daemon=True).start()
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(version)
TCPServer.allow_reuse_address = True
TCPServer(("127.0.0.1", int(sys.argv[sys.argv.index("-p") + 1])), Handler).serve_forever()
"""


class Installation:
    def __init__(self, folder: Path, virtualenv: Path) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.root, self.home, self.user = folder / "banco", folder / "data", folder / "user"
        self.bundle = folder / "new.bundle"
        self.tests = os.getpid()
        self.root.mkdir()
        self.user.mkdir()
        shutil.copy(LAUNCHER, self.root / "banco")
        files = {
            "manage.py": MANAGE,
            "daphne.py": DAPHNE,
            "version.txt": "one",
            "requirements.txt": "",
            ".gitignore": ".venv/\n.venv.old/\n",
        }
        for name, content in files.items():
            (self.root / name).write_text(content)
        run(self.root, "git", "init", "-q", "-b", "main")
        run(self.root, "git", "config", "user.email", "dev@example.com")
        run(self.root, "git", "config", "user.name", "Dev")
        run(self.root, "git", "add", "-A")
        run(self.root, "git", "commit", "-qm", "one")
        shutil.copytree(virtualenv, self.root / ".venv", symlinks=True)

    @property
    def env(self) -> dict[str, str]:
        return {
            "PATH": os.environ["PATH"],
            "HOME": str(self.user),
            "BANCO_HOME": str(self.home),
            "BANCO_PORT": str(self.port),
            "PID_OF_THE_TESTS": str(self.tests),
            # A package that is not there must fail at once, without asking the network.
            "PIP_NO_INDEX": "1",
        }

    def banco(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.root / "banco"), *args],
            cwd=self.root.parent,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def publish(self, version: str, requirements: str = "") -> str:
        """Put a newer version in a bundle, and leave the installation where it was."""
        old = self.head
        (self.root / "version.txt").write_text(version)
        (self.root / "requirements.txt").write_text(requirements)
        run(self.root, "git", "commit", "-qam", version)
        new = self.head
        run(self.root, "git", "bundle", "create", "-q", str(self.bundle), "main")
        run(self.root, "git", "reset", "-q", "--hard", old)
        return new

    @property
    def head(self) -> str:
        return run(self.root, "git", "rev-parse", "HEAD").strip()

    @property
    def answer(self) -> str:
        with urlopen(f"http://127.0.0.1:{self.port}/", timeout=5) as response:
            return response.read().decode()

    @property
    def listening(self) -> bool:
        with socket.socket() as probe:
            return probe.connect_ex(("127.0.0.1", self.port)) == 0

    @property
    def pid(self) -> str:
        return (self.home / "banco.pid").read_text().strip()

    @property
    def migrated(self) -> set[str]:
        with sqlite3.connect(self.home / "banco.sqlite3") as connection:
            return {row[0] for row in connection.execute("select version from seen")}


@pytest.fixture(scope="module")
def virtualenv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("update") / "venv"
    subprocess.run([sys.executable, "-m", "venv", str(folder)], check=True)
    daphne = folder / "bin" / "daphne"
    daphne.write_text('#!/bin/sh\nexec python daphne.py "$@"\n')
    daphne.chmod(0o755)
    return folder


@pytest.fixture
def installed(tmp_path: Path, virtualenv: Path) -> Iterator[Installation]:
    installation = Installation(tmp_path, virtualenv)
    try:
        started = installation.banco("serve")
        assert started.returncode == 0, started.stderr
        yield installation
    finally:
        installation.banco("stop")


@pytest.mark.parametrize("known", [True, False], ids=["", "started before versions were written"])
def test_opening_replaces_a_server_older_than_the_code(installed: Installation, known) -> None:
    """Its page names files that the new code has replaced: the window would stay black."""
    if not known:
        (installed.home / "banco.version").unlink()
    (installed.root / "version.txt").write_text("two")
    run(installed.root, "git", "commit", "-qam", "two")
    assert installed.banco("serve").returncode == 0
    assert installed.answer == "two"


def test_a_server_does_not_outlive_the_tests_that_were_killed(installed: Installation) -> None:
    """Then nobody stops it: eight of them were found on a Mac, up to two days old."""
    installed.banco("stop")
    tests = subprocess.Popen(["sleep", "300"])
    try:
        installed.tests = tests.pid
        assert installed.banco("serve").returncode == 0
    finally:
        tests.kill()
        tests.wait()
    wait_for(lambda: not installed.listening, 5)


def test_opening_leaves_a_server_of_the_same_code_alone(installed: Installation) -> None:
    before = (installed.home / "banco.pid").read_text()
    assert installed.banco("serve").returncode == 0
    assert (installed.home / "banco.pid").read_text() == before


def test_update_from_a_bundle(installed: Installation) -> None:
    new = installed.publish("two")
    result = installed.banco("update", "new.bundle")  # relative to where the user is
    assert result.returncode == 0, result.stderr
    assert (installed.head, installed.answer) == (new, "two")
    assert installed.migrated == {"one", "two"}
    left = {path.name for path in [*installed.root.iterdir(), *installed.home.iterdir()]}
    assert not left & {".venv.old", "before-update.sqlite3", "updating"}


def test_update_from_the_remote(installed: Installation) -> None:
    new = installed.publish("two")
    run(installed.root, "git", "remote", "add", "origin", str(installed.bundle))
    result = installed.banco("update")
    assert result.returncode == 0, result.stderr
    assert (installed.head, installed.answer) == (new, "two")


def test_nothing_new_leaves_the_server_alone(installed: Installation) -> None:
    run(installed.root, "git", "bundle", "create", "-q", str(installed.bundle), "main")
    before = installed.pid
    result = installed.banco("update", str(installed.bundle))
    assert result.returncode == 0 and "already up to date" in result.stdout
    assert installed.pid == before and installed.answer == "one"


@pytest.mark.parametrize(
    ("version", "requirements"),
    [("two", "no-such-package-of-banco==1\n"), ("broken", ""), ("mute", ""), ("logged broken", "")],
    ids=["dependencies", "check", "start", "log"],
)
def test_a_failure_brings_the_old_version_back(
    installed: Installation, version: str, requirements: str
) -> None:
    old = installed.head
    marker = installed.root / ".venv" / "of-the-old-version"
    marker.touch()
    installed.publish(version, requirements)
    started = time.monotonic()
    result = installed.banco("update", str(installed.bundle))
    if version == "mute":
        # A server that dies at once is not waited for as one that is slow to answer.
        assert time.monotonic() - started < 12
    assert result.returncode != 0 and "previous version stays" in result.stderr
    assert (installed.head, installed.answer) == (old, "one")
    assert installed.migrated == {"one"}
    assert marker.exists() and not (installed.root / ".venv.old").exists()


def test_a_way_back_that_fails_says_so_and_keeps_the_data(installed: Installation) -> None:
    old = installed.head
    new = installed.publish("locked broken")
    result = installed.banco("update", str(installed.bundle))
    assert result.returncode != 0 and "running again" not in result.stderr
    assert installed.head == new
    with sqlite3.connect(installed.home / "before-update.sqlite3") as backup:
        assert backup.execute("select version from seen").fetchall() == [("one",)]
    assert (installed.root / ".venv.old").is_dir()
    # A second update would delete the only copy of the data.
    (installed.root / ".git" / "index.lock").unlink()
    run(installed.root, "git", "reset", "-q", "--hard", old)
    again = installed.banco("update", str(installed.bundle))
    assert again.returncode != 0 and "before-update.sqlite3" in again.stderr
    assert installed.head == old
    run(installed.root, "git", "reset", "-q", "--hard", new)
    # What it says to do brings everything back.
    commands = [line.strip() for line in result.stderr.splitlines() if line.startswith("  ")]
    assert next(line for line in commands if "&& mv" in line and "sqlite3" in line) in again.stderr
    done = subprocess.run(
        ["sh", "-ec", "\n".join(commands)],
        env=installed.env,
        cwd="/",
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert (installed.head, installed.answer) == (old, "one")
    assert installed.migrated == {"one"}


def listen() -> None:
    """As in a terminal: tests in the background are deaf to SIGINT, and with nohup to SIGHUP."""
    for name in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(name, signal.SIG_DFL)


@pytest.mark.parametrize("again", [False, True], ids=["once", "again"])
@pytest.mark.parametrize("name", ["SIGHUP", "SIGINT", "SIGTERM"])
def test_an_interruption_brings_the_old_version_back(
    installed: Installation, name: str, again: bool
) -> None:
    """Who thinks it is stuck presses Ctrl+C twice: the second must not stop the way back."""
    old = installed.head
    installed.publish("slow")
    command = [str(installed.root / "banco"), "update", str(installed.bundle)]
    update = subprocess.Popen(
        command,
        env=installed.env,
        start_new_session=True,
        preexec_fn=listen,
    )
    wait_for((installed.home / "checking").exists)
    os.killpg(update.pid, signal.Signals[name])
    while again and (installed.root / ".venv.old").exists() and update.poll() is None:
        os.killpg(update.pid, signal.Signals[name])
        time.sleep(0.01)
    assert update.wait(30) != 0
    assert (installed.head, installed.answer) == (old, "one")
    assert installed.migrated == {"one"}
    assert not (installed.root / ".venv.old").exists()


def test_a_signal_in_the_first_instant_of_the_way_back_does_not_stop_it(
    installed: Installation,
) -> None:
    """It landed before the signals were ignored: no way back, no message, Banco stopped."""
    launcher, start = installed.root / "banco", "\nrevert() {\n"
    text = launcher.read_text()
    assert text.count(start) == 1
    once = '[ -n "${hit:-}" ] || { hit=1; kill -s TERM $$; }'
    launcher.write_text(text.replace(start, f"{start}  {once}\n"))
    run(installed.root, "git", "commit", "-qam", "impatient")
    old = installed.head
    installed.publish("broken")
    done = installed.banco("update", str(installed.bundle))
    assert "The previous version stays, and is running again." in done.stderr
    assert (done.returncode, installed.head, installed.answer) == (1, old, "one")


def test_a_signal_at_every_start_does_not_leave_banco_stopped(installed: Installation) -> None:
    """The first one interrupts the new version, the second one the restart of the old one."""
    old = installed.head
    installed.publish("two")
    (installed.home / "impatient").touch()
    command = [str(installed.root / "banco"), "update", str(installed.bundle)]
    update = subprocess.run(
        command, env=installed.env, start_new_session=True, check=False, timeout=60
    )
    assert (update.returncode, installed.head, installed.answer) == (1, old, "one")
    assert installed.banco("stop").stdout == "Banco stopped.\n"


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("changes", "uncommitted changes"),
        ("branch", "the branch main"),
        ("diverged", "commits here that the new version does not have"),
        ("file", "missing.bundle"),
        ("remote", "the new version cannot be read"),
    ],
)
def test_what_cannot_be_updated_is_refused_before_stopping(
    installed: Installation, problem: str, message: str
) -> None:
    installed.publish("two")
    source = str(installed.bundle)
    if problem == "changes":
        (installed.root / "version.txt").write_text("mine")
    elif problem == "branch":
        run(installed.root, "git", "switch", "-qc", "work")
    elif problem == "diverged":
        run(installed.root, "git", "commit", "-q", "--allow-empty", "-m", "mine")
    elif problem == "file":
        source = "missing.bundle"
    head, before = installed.head, installed.pid
    result = installed.banco("update", *([source] if problem != "remote" else []))
    assert result.returncode != 0 and message in result.stderr
    assert (installed.head, installed.pid, installed.answer) == (head, before, "one")
    if problem == "changes":
        assert (installed.root / "version.txt").read_text() == "mine"


def test_nobody_starts_banco_in_the_middle(installed: Installation) -> None:
    """The window asks for the server whenever it gets the focus."""
    installed.banco("stop")
    lock = installed.home / "updating"
    lock.write_text(str(os.getpid()))
    result = installed.banco("serve")
    assert result.returncode != 0 and "is updating" in result.stderr
    assert "already updating" in installed.banco("update").stderr
    gone = subprocess.Popen(["true"])
    gone.wait()
    lock.write_text(str(gone.pid))  # left by an update that was killed
    assert installed.banco("serve").returncode == 0


@pytest.mark.skipif(sys.platform != "darwin", reason="the application is only for the Mac")
def test_an_old_application_does_not_undo_the_update(installed: Installation) -> None:
    application = installed.user / "Applications" / "Banco.app"
    application.mkdir(parents=True)
    new = installed.publish("two")  # without desktop/, so the application cannot be made
    result = installed.banco("update", str(installed.bundle))
    assert result.returncode != 0 and "./banco app" in result.stderr
    assert application.is_dir()
    assert (installed.head, installed.answer) == (new, "two")
