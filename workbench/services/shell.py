"""Subprocess helpers shared by the services."""

import asyncio
import atexit
import contextlib
import os
import signal
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path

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


_started: set[asyncio.subprocess.Process] = set()


def ends_with_banco(process: asyncio.subprocess.Process) -> asyncio.subprocess.Process:
    """A program has a group of its own: left running, it keeps its port and nobody can stop it."""
    _started.difference_update([old for old in _started if old.returncode is not None])
    _started.add(process)
    return process


@atexit.register
def _end_started() -> None:
    for process in _started:
        if process.returncode is None:
            kill_group(process)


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
    options = {
        "cwd": cwd,
        "env": env,
        "stdin": asyncio.subprocess.DEVNULL,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.STDOUT,
        "start_new_session": True,
    }
    if isinstance(command, str):
        process = await asyncio.create_subprocess_shell(command, **options)
    else:
        process = await asyncio.create_subprocess_exec(*command, **options)
    ends_with_banco(process)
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
        kill_group(process)
        await process.wait()
        return 124, chunks + _("\nStopped after {timeout} seconds.").format(timeout=round(timeout))
    except asyncio.CancelledError:
        kill_group(process)
        await process.wait()
        raise
    return process.returncode or 0, chunks
