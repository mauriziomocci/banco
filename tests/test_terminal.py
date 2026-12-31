"""The shells of the user: real ones, each with its own terminal."""

import signal
import subprocess
import time

import pytest

from tests.conftest import wait_for
from workbench.errors import WorkbenchError
from workbench.services import terminal
from workbench.services.runtime import hub, runtime

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def shells(task, monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")
    monkeypatch.setenv("PS1", "")
    told = []
    monkeypatch.setattr(hub, "publish", told.append)
    found = terminal.Terminals()
    monkeypatch.setattr(terminal, "terminals", found)

    def opened(name: str) -> terminal.Terminal:
        place = (task.worktree, task.project.path, "banco-x")
        return runtime.run(found.open(task.pk, name, *place))

    yield opened, found, told
    found.close(task.pk)


def shown(shell: terminal.Terminal, text: bytes) -> bytes:
    return wait_for(lambda: text in shell.buffer and shell.buffer)


def test_a_shell_answers_and_keeps_its_size(task, shells) -> None:
    opened, found, told = shells
    shell = opened("1")
    assert opened("1") is shell and found.get(task.pk, "1") is shell
    shell.resize(31, 97)
    runtime.run(shell.write(b"stty size; echo $BANCO_DOCKER-$((40+2)); pwd\n"))
    assert b"31 97" in shown(shell, b"banco-x-42")
    shown(shell, task.worktree.encode())
    assert any(row["type"] == "terminal" and row["name"] == "1" for row in told)


def test_the_buffer_keeps_the_last_part(shells, monkeypatch) -> None:
    monkeypatch.setattr(terminal, "SCROLLBACK", 200)
    shell = shells[0]("1")
    runtime.run(shell.write(b"i=0; while [ $i -lt 300 ]; do echo line $i; i=$((i+1)); done\n"))
    assert len(shown(shell, b"line 299")) <= 200


def test_a_long_text_arrives_whole(shells) -> None:
    shell = shells[0]("1")
    size = 300_000  # more than the terminal holds at once
    count = f"stty -echo -icanon; echo ready; head -c {size} | wc -c; echo over\n"
    runtime.run(shell.write(count.encode()))
    shown(shell, b"\nready")
    runtime.run(shell.write(b"x" * size), timeout=20)
    assert str(size).encode() in shown(shell, b"\nover")


def test_a_shell_that_ends_leaves_the_list(task, shells) -> None:
    opened, found, told = shells
    first, second = opened("1"), opened("2")
    assert found.names(task.pk) == ["1", "2"]
    runtime.run(first.write(b"exit\n"))
    wait_for(lambda: not first.alive)
    assert found.names(task.pk) == ["2"]
    lists = [row for row in told if row["type"] == "terminals"]
    assert lists[-1] == {"type": "terminals", "task": task.pk, "names": ["2"]}
    runtime.run(first.write(b"echo late\n"))
    first.resize(10, 10)
    first.kill()  # nobody is there any more: nothing happens, and nothing is said
    found.close(task.pk)
    assert found.names(task.pk) == []
    wait_for(lambda: not second.alive)
    assert second.process.wait(5) in {0, -signal.SIGHUP, 128 + signal.SIGHUP}


def until_over(pid: int) -> None:
    """The process has ended, and nobody has asked how."""
    state = ["ps", "-o", "stat=", "-p", str(pid)]
    while b"Z" not in subprocess.run(state, capture_output=True).stdout:
        time.sleep(0.05)


def test_a_task_closes_when_a_shell_has_just_ended(task, shells) -> None:
    """A Mac does not let a signal reach a group in which nobody is left."""
    opened, found, _told = shells
    first, second = opened("1"), opened("2")

    async def ended_and_not_yet_known() -> None:  # the loop is held here, and reads nothing
        first.process.send_signal(signal.SIGKILL)
        until_over(first.process.pid)
        found.close(task.pk)

    runtime.run(ended_and_not_yet_known())
    wait_for(lambda: not first.alive and not second.alive)


def test_the_shells_of_a_task_have_a_limit(shells, monkeypatch) -> None:
    monkeypatch.setattr(terminal, "MAX_SHELLS", 1)
    opened = shells[0]
    opened("1")
    with pytest.raises(WorkbenchError, match="Too many terminals"):
        opened("2")
    opened("1")
