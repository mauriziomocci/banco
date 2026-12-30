"""What a program writes reaches Banco in blocks, and a block may end inside a character."""

import os
import sys

import pytest

from tests.conftest import wait_for
from workbench.services.debug import DebugSession
from workbench.services.runtime import runtime
from workbench.services.shell import stream

# It writes the second half only when the first has been read: the blocks are two, whatever their
# size.
SPLIT = """
import sys, time
from pathlib import Path

sys.stdout.buffer.write(b"citt\\xc3")
sys.stdout.flush()
while not Path("read").exists():
    time.sleep(0.01)
sys.stdout.buffer.write(b"\\xa0 \\xf0\\x9f\\x98\\x80")
"""


def test_a_command_keeps_a_character_between_two_blocks(tmp_path) -> None:
    told = []

    def tell(text: str) -> None:
        told.append(text)
        (tmp_path / "read").touch()

    command = [sys.executable, "-c", SPLIT]
    code, output = runtime.run(stream(command, tmp_path, dict(os.environ), tell, timeout=20))
    assert (code, output) == (0, "citt\u00e0 \U0001f600") and "".join(told) == output


@pytest.mark.parametrize(
    ("then", "end"),
    [("", ""), ("; sleep 30", "\nStopped after 2 seconds.")],
    ids=["ended", "stopped"],
)
def test_a_character_left_half_is_seen(tmp_path, then, end) -> None:
    """The program ended, or was stopped, before the rest of it."""
    command = rf"printf 'citt\303'{then}"
    _code, output = runtime.run(stream(command, tmp_path, dict(os.environ), timeout=2))
    assert output == f"citt\ufffd{end}"


def test_the_debugger_keeps_a_character_between_two_blocks(tmp_path) -> None:
    session = DebugSession(0, str(tmp_path))
    command = [sys.executable, "-c", SPLIT]
    runtime.run(session._start_process(command, dict(os.environ)))
    wait_for(lambda: "".join(session.output).startswith("citt"))
    (tmp_path / "read").touch()
    wait_for(lambda: not session._jobs)
    assert "".join(session.output) == "citt\u00e0 \U0001f600"
