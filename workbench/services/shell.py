"""Subprocess helpers shared by the services."""

import asyncio
import atexit
import contextlib
import os
import signal
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError

PRIVATE_VARIABLES = {
    "BANCO_SECRET_KEY",
    "BANCO_USER",
    "BANCO_PASSWORD",
    # Claude Code takes it from the server. The code of a project must not see it.
    "CLAUDE_CODE_OAUTH_TOKEN",
    "DJANGO_SETTINGS_MODULE",
    "VIRTUAL_ENV",
    "PYTHONHOME",
}


def project_env(project_path: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for project commands: the project's virtualenv first, Banco's secrets out."""
    env = {key: value for key, value in os.environ.items() if key not in PRIVATE_VARIABLES}
    own = os.environ.get("VIRTUAL_ENV")
    paths = env.get("PATH", os.defpath).split(os.pathsep)
    if own:
        paths = [path for path in paths if path != f"{own}/bin"]
    for name in (".venv", "venv"):
        virtualenv = Path(project_path) / name
        if (virtualenv / "bin").is_dir():
            env["VIRTUAL_ENV"] = str(virtualenv)
            paths.insert(0, str(virtualenv / "bin"))
            break
    env["PATH"] = os.pathsep.join(paths)
    env["BANCO_PROJECT"] = project_path
    return env | (extra or {})


def capture(
    args: Sequence[str],
    cwd: str | Path,
    *,
    env: dict[str, str] | None = None,
    timeout: float = 60,
    stdin: str | None = None,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            cwd=cwd,
            env=env,
            timeout=timeout,
            input=stdin,
            stdin=subprocess.DEVNULL if stdin is None else None,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
        )
    except FileNotFoundError as error:
        raise WorkbenchError(
            _("Command or folder not found: {name}").format(name=error.filename)
        ) from error
    except subprocess.TimeoutExpired as error:
        raise WorkbenchError(
            _("{command} did not respond within {timeout} seconds.").format(
                command=args[0], timeout=timeout
            )
        ) from error


def kill_group(process: asyncio.subprocess.Process) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


# Every run in a container carries this label, with a value of its own: see Interpreter.wrap.
RUN_LABEL = "banco.run"
_started: dict[asyncio.subprocess.Process, Sequence[str]] = {}
_streaming: set[asyncio.subprocess.Process] = set()


async def start(command: Sequence[str], **options: Any) -> asyncio.subprocess.Process:
    """Start a program in a group of its own, that ends with Banco at the latest.

    Left running it would keep its port, and nothing in the interface could stop it.
    """
    process = await asyncio.create_subprocess_exec(*command, start_new_session=True, **options)
    for old in [old for old in _started if old.returncode is not None and old not in _streaming]:
        del _started[old]
    _started[process] = command
    return process


def end(process: asyncio.subprocess.Process, command: Sequence[str]) -> None:
    """Kill a program and its container: without its client, that one would go on."""
    kill_group(process)
    label = next((word for word in command if word.startswith(f"{RUN_LABEL}=")), "")
    if not label:
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        found = ["docker", "ps", "-aq", "--filter", f"label={label}"]
        names = subprocess.run(found, capture_output=True, text=True, timeout=10).stdout.split()
        if names:
            subprocess.run(["docker", "rm", "-f", *names], capture_output=True, timeout=30)


@atexit.register
def _end_started() -> None:
    for process, command in list(_started.items()):
        # A finished shell may have left a program behind, that still writes to us.
        if process.returncode is None or process in _streaming:
            end(process, command)


async def stream(
    command: str | Sequence[str],
    cwd: str | Path,
    env: dict[str, str],
    on_output: Callable[[str], None] | None = None,
    *,
    timeout: float | None = None,
    limit: int = 200_000,
) -> tuple[int, str]:
    """Run a command in its own process group. Returns exit code and the last output."""
    words = ["/bin/sh", "-c", command] if isinstance(command, str) else command
    process = await start(
        words,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    _streaming.add(process)
    chunks = ""

    async def pump() -> None:
        nonlocal chunks
        assert process.stdout is not None
        while data := await process.stdout.read(8192):
            text = data.decode(errors="replace")
            chunks = (chunks + text)[-limit:]
            if on_output:
                on_output(text)
        await process.wait()

    try:
        await asyncio.wait_for(pump(), timeout)
    except TimeoutError:
        await asyncio.to_thread(end, process, words)
        await process.wait()
        return 124, chunks + _("\nStopped after {timeout} seconds.").format(timeout=round(timeout))
    except asyncio.CancelledError:
        await asyncio.to_thread(end, process, words)
        await process.wait()
        raise
    finally:
        _streaming.discard(process)
    return process.returncode or 0, chunks
