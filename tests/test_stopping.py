"""A stop that arrives while a program is being born: nothing of it stays."""

import asyncio
import os

from tests.conftest import wait_for
from workbench.services import shell
from workbench.services.runtime import runtime


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_command_stopped_while_it_starts_leaves_no_child(tmp_path, monkeypatch) -> None:
    """Between the birth of the program and the moment when Banco knows it."""
    go_on = asyncio.Event()
    found: list[asyncio.subprocess.Process] = []
    child = tmp_path / "child"
    start = asyncio.create_subprocess_exec

    async def slow(*words, **options) -> asyncio.subprocess.Process:
        process = await start(*words, **options)
        found.append(process)
        await go_on.wait()
        return process

    monkeypatch.setattr("asyncio.create_subprocess_exec", slow)

    line = f"sleep 1000 & echo $! > {child}.new && mv {child}.new {child}; wait"
    running = runtime.submit(shell.stream(line, tmp_path, dict(os.environ)))
    try:
        wait_for(child.exists)
        running.cancel()
        runtime.loop.call_soon_threadsafe(go_on.set)
        pid = int(child.read_text())
        wait_for(lambda: not alive(pid), 5)
    finally:
        for process in found:
            shell.kill_group(process)
