"""Named shells for each task. They survive closed browser tabs, not a server restart."""

import asyncio
import contextlib
import fcntl
import os
import pty
import signal
import struct
import subprocess
import termios

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.services.runtime import hub, runtime
from workbench.services.shell import project_env

SCROLLBACK = 200_000
MAX_SHELLS = 20


class Terminal:
    def __init__(
        self, task_id: int, name: str, cwd: str, project_path: str, docker_name: str
    ) -> None:
        self.task_id = task_id
        self.name = name
        self.buffer = b""
        self._master, slave = pty.openpty()
        env = project_env(
            project_path,
            cwd,
            {
                "TERM": "xterm-256color",
                "COLORTERM": "truecolor",
                # The Docker window opens the shell of a service with it.
                "BANCO_DOCKER": docker_name,
            },
        )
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
            hub.publish({"type": "terminal", "task": self.task_id, "name": self.name, "data": text})
            return
        loop.remove_reader(self._master)
        self.alive = False
        os.close(self._master)
        self.process.poll()
        terminals.forget(self)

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
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self.process.pid, signal.SIGHUP)


class Terminals:
    def __init__(self) -> None:
        self._open: dict[int, dict[str, Terminal]] = {}

    async def open(
        self, task_id: int, name: str, cwd: str, project_path: str, docker_name: str
    ) -> Terminal:
        shells = self._open.setdefault(task_id, {})
        if name not in shells:
            if len(shells) >= MAX_SHELLS:
                raise WorkbenchError(_("Too many terminals open: close one."))
            shells[name] = Terminal(task_id, name, cwd, project_path, docker_name)
            shells[name].listen(runtime.loop)
            self._announce(task_id)
        return shells[name]

    def names(self, task_id: int) -> list[str]:
        return list(self._open.get(task_id, {}))

    def get(self, task_id: int, name: str) -> Terminal | None:
        return self._open.get(task_id, {}).get(name)

    def forget(self, terminal: Terminal) -> None:
        """Drop a shell that has ended."""
        shells = self._open.get(terminal.task_id, {})
        if shells.get(terminal.name) is terminal:
            del shells[terminal.name]
            self._announce(terminal.task_id)

    def close(self, task_id: int) -> None:
        for terminal in self._open.pop(task_id, {}).values():
            terminal.kill()

    def _announce(self, task_id: int) -> None:
        hub.publish({"type": "terminals", "task": task_id, "names": self.names(task_id)})


terminals = Terminals()
