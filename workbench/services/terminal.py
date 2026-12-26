"""One persistent shell per task. It survives closed tabs, not a server restart."""

import asyncio
import contextlib
import fcntl
import os
import pty
import signal
import struct
import subprocess
import termios

from workbench.services.runtime import hub, runtime
from workbench.services.shell import project_env

SCROLLBACK = 200_000


class Terminal:
    def __init__(self, task_id: int, cwd: str, project_path: str) -> None:
        self.task_id = task_id
        self.buffer = b""
        self._master, slave = pty.openpty()
        env = project_env(project_path, {"TERM": "xterm-256color", "COLORTERM": "truecolor"})
        shell = os.environ.get("SHELL") or "/bin/bash"

        def own_terminal() -> None:
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        self.process = subprocess.Popen(
            [shell, "-i"],
            cwd=cwd,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            preexec_fn=own_terminal,
            close_fds=True,
        )
        os.close(slave)
        os.set_blocking(self._master, False)
        self.alive = True

    def listen(self, loop: asyncio.AbstractEventLoop) -> None:
        loop.add_reader(self._master, self._read, loop)

    def _read(self, loop: asyncio.AbstractEventLoop) -> None:
        try:
            data = os.read(self._master, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if data:
            self.buffer = (self.buffer + data)[-SCROLLBACK:]
            text = data.decode("latin-1")
            hub.publish({"type": "terminal", "task": self.task_id, "data": text})
            return
        loop.remove_reader(self._master)
        self.alive = False
        os.close(self._master)
        self.process.poll()
        hub.publish({"type": "terminal_closed", "task": self.task_id})

    async def write(self, data: bytes) -> None:
        while data and self.alive:
            try:
                data = data[os.write(self._master, data) :]
            except BlockingIOError:
                await asyncio.sleep(0.01)
            except OSError:
                return

    def resize(self, rows: int, columns: int) -> None:
        if self.alive:
            size = struct.pack("HHHH", rows, columns, 0, 0)
            fcntl.ioctl(self._master, termios.TIOCSWINSZ, size)

    def kill(self) -> None:
        if self.alive:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGHUP)


class Terminals:
    def __init__(self) -> None:
        self._open: dict[int, Terminal] = {}

    async def open(self, task_id: int, cwd: str, project_path: str) -> Terminal:
        terminal = self._open.get(task_id)
        if terminal is None or not terminal.alive:
            terminal = self._open[task_id] = Terminal(task_id, cwd, project_path)
            terminal.listen(runtime.loop)
        return terminal

    def get(self, task_id: int) -> Terminal | None:
        return self._open.get(task_id)

    def close(self, task_id: int) -> None:
        if terminal := self._open.pop(task_id, None):
            terminal.kill()


terminals = Terminals()
