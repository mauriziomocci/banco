"""Subprocess helpers shared by the services."""

import ast
import asyncio
import atexit
import codecs
import contextlib
import hashlib
import logging
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from asyncio.subprocess import Process
from collections.abc import Callable, Coroutine, Iterator, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.services.runtime import runtime

logger = logging.getLogger(__name__)

CLAUDE_LOGIN = "CLAUDE_CODE_OAUTH_TOKEN"
PRIVATE_VARIABLES = {
    "BANCO_SECRET_KEY",
    "BANCO_USER",
    "BANCO_PASSWORD",
    # Claude Code takes it from the server. The code of a project must not see it.
    CLAUDE_LOGIN,
    "DJANGO_SETTINGS_MODULE",
    "VIRTUAL_ENV",
    "PYTHONHOME",
}
FINDER_MAPPING = re.compile(r"^MAPPING[^=]*= *(\{.*\})$", re.MULTILINE)


def public_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """What every program may see: Banco's environment without its secrets.

    Git is one of them, because it runs the hooks and the filters of the project.
    """
    env = {key: value for key, value in os.environ.items() if key not in PRIVATE_VARIABLES}
    return env | (extra or {})


def claude_env() -> dict[str, str]:
    """What the command of Claude Code may see: the login it takes from the server too."""
    login = {name: value for name, value in os.environ.items() if name == CLAUDE_LOGIN}
    return public_env(login)


def site_packages(project_path: str) -> list[str]:
    """The folders of the packages in the virtualenv of the project, if it has one."""
    return [
        str(folder)
        for name in (".venv", "venv")
        for folder in Path(project_path, name).glob("lib/python3*/site-packages")
    ]


def _edited_places(packages: str) -> Iterator[str]:
    """The folders outside of the packages whose code is imported as if it were in there."""
    for file in Path(packages).glob("*.pth"):
        # An empty line is none, not the folder of the packages. What is no folder falls later.
        yield from filter(None, file.read_text(errors="replace").splitlines())
    # Setuptools names the packages in a program, when next to them there is more than them.
    for file in Path(packages).glob("__editable___*_finder.py"):
        written = FINDER_MAPPING.search(file.read_text(errors="replace"))
        with contextlib.suppress(ValueError, SyntaxError):
            named = ast.literal_eval(written[1]) if written else {}
            yield from (os.path.dirname(place) for place in named.values())


def _own_code(project_path: str, folder: str) -> list[str]:
    """Where a copy of the project has the code that is installed to be edited.

    Such an install names the folder of the project: from the copy, a check would import that one,
    and be green without having tried what the task changed. These go before everything else, the
    standard library included, where the install put them last.
    """
    project, copy = Path(project_path).resolve(), Path(folder).resolve()
    if copy == project:
        return []
    places = [
        Path(packages, name).resolve()
        for packages in site_packages(project_path)
        for name in _edited_places(packages)
    ]
    own = [copy / place.relative_to(project) for place in places if place.is_relative_to(project)]
    return [str(place) for place in dict.fromkeys(own) if place.is_dir()]


def virtualenv(project_path: str) -> Path | None:
    """The environment that the project keeps in its folder."""
    places = (Path(project_path) / name for name in (".venv", "venv"))
    return next((place for place in places if (place / "bin").is_dir()), None)


def project_env(
    project_path: str, folder: str, extra: dict[str, str] | None = None
) -> dict[str, str]:
    """Environment for the commands of a project that run in this folder: its own, or a copy.

    The project's virtualenv comes first, and imports the code of the folder.
    """
    env = public_env()
    own = os.environ.get("VIRTUAL_ENV")
    paths = env.get("PATH", os.defpath).split(os.pathsep)
    if own:
        paths = [path for path in paths if path != f"{own}/bin"]
    if environment := virtualenv(project_path):
        env["VIRTUAL_ENV"] = str(environment)
        paths.insert(0, str(environment / "bin"))
    env["PATH"] = os.pathsep.join(paths)
    if own_code := _own_code(project_path, folder):
        before = env.get("PYTHONPATH")
        env["PYTHONPATH"] = os.pathsep.join([*own_code, *([before] if before else [])])
    env["BANCO_PROJECT"] = project_path
    return env | (extra or {})


def whole(command: Sequence[str]) -> Sequence[str]:
    """What runs is what was shown and approved: the system cuts a word at a null character."""
    if any("\0" in word for word in command):
        raise WorkbenchError(
            _(
                "Nothing ran: the command has a null character, which you may not see, and "
                "the system would run only a part of it. Write it again by hand, without that "
                "character: a copy would bring it back."
            )
        )
    return command


def _unstartable(command: Sequence[str]) -> WorkbenchError:
    """For a null in the folder or in a variable: `whole` has refused it in the words already."""
    return WorkbenchError(_("Cannot start: {command}").format(command=command[0]))


def capture(
    args: Sequence[str],
    cwd: str | Path,
    *,
    env: dict[str, str] | None = None,
    timeout: float = 60,
    stdin: str | None = None,
) -> subprocess.CompletedProcess[str]:
    given = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
    return _finished(args, cwd, timeout, env, text=True, errors="replace", **given)


def capture_bytes(
    args: Sequence[str], cwd: str | Path, env: dict[str, str]
) -> subprocess.CompletedProcess[bytes]:
    """For the content of a file: as text it would lose what is not UTF-8, and its line ends."""
    return _finished(args, cwd, 60, env, stdin=subprocess.DEVNULL)


def _finished(
    args: Sequence[str],
    cwd: str | Path,
    timeout: float,
    env: dict[str, str] | None,
    **options: Any,
) -> subprocess.CompletedProcess[Any]:
    try:
        return subprocess.run(
            whole(args),
            cwd=cwd,
            env=public_env() if env is None else env,
            timeout=timeout,
            capture_output=True,
            check=False,
            **options,
        )
    except ValueError as error:
        raise _unstartable(args) from error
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


def kill_group(process: Process) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)


_started: dict[Process, str] = {}
_private_folders: set[str] = set()
_sweeping = False

# Outlives this process, by as long as it takes to end what is left. Each line it reads is all that
# runs now; no more lines means that Banco is over, also when nothing here could run any more.
# `kill -9 -- -5` is an error for dash, that is the `sh` of Debian.
_ENDING = """while read -r line; do last=$line; done
for group in $last; do
  case $group in
    over:*) group=${group#over:}; kill -0 "$group" 2>/dev/null && continue ;;
  esac
  kill -s KILL -- "-$group" 2>/dev/null
done"""
GUARD = ["/bin/sh", "-c", _ENDING]
_guard: subprocess.Popen[bytes] | None = None
_watching: set[asyncio.Task[None]] = set()


def _tell_guard() -> None:
    """Tell the guard what runs now. One that died gives its place to another.

    A program that is over may have left something in its group, but its number may be of somebody
    else by then: "over:" says to look first, as `_goes_on` does.
    """
    global _guard
    running = " ".join("over:" * (one.returncode is not None) + str(one.pid) for one in _started)
    for _attempt in range(2):
        try:
            if _guard is None:
                _guard = subprocess.Popen(
                    GUARD,
                    stdin=subprocess.PIPE,
                    bufsize=0,
                    env=public_env(),
                    start_new_session=True,
                )
            assert _guard.stdin
            _guard.stdin.write(f"{running}\n".encode())
            return
        except OSError as error:
            _guard, reason = None, error
    logger.warning("What runs now would outlive Banco: %s", reason)


async def _until_over(process: Process) -> None:
    await process.wait()
    _tell_guard()


def sweep_at_exit() -> None:
    """This process is Banco itself: when it ends, every container of this Banco ends too.

    A command given beside it, like `./banco password`, shares the home and must not touch them.
    """
    global _sweeping
    _sweeping = True


def installation() -> str:
    """Tells this Banco from the others on the machine, which number their tasks from one too."""
    return hashlib.sha256(str(settings.BANCO_HOME).encode()).hexdigest()[:12]


def container_flags() -> list[str]:
    """What every `docker run` of Banco carries, so that its container can be found again."""
    return ["--label", f"banco.server={installation()}"]


# On the images built by Banco. Their containers inherit it: with the label of `container_flags`
# they would all be removed when Banco ends.
IMAGE_LABEL = "banco.image"


def image_label() -> str:
    return f"{IMAGE_LABEL}={installation()}"


def _remove_containers(label: str) -> None:
    """`./banco stop` waits ten seconds.

    Two are for the loop, six at most for Docker, one for the folders that resist.
    """
    found = ["docker", "ps", "-aq", "--filter", f"label={label}"]
    try:
        listed = subprocess.run(
            found, env=public_env(), capture_output=True, text=True, timeout=2, check=True
        )
        if names := listed.stdout.split():
            remove = ["docker", "rm", "-f", *names]
            subprocess.run(remove, env=public_env(), capture_output=True, timeout=4, check=True)
    except FileNotFoundError:
        return  # without Docker there is nothing to remove
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("Containers with the label %s may still be running: %s", label, error)


def _goes_on(process: Process) -> bool:
    """Whether it runs, or is over but left something behind in its group."""
    if process.returncode is None:
        return True
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.kill(process.pid, 0)
        return False  # ours is over: the number belongs to a program of somebody else
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, 0)
        return True
    return False


def _with_own_label(command: Sequence[str]) -> tuple[list[str], str]:
    """Tell apart the containers of this command, also inside a line written by an agent."""
    own = f"banco.run={uuid4().hex}"
    flag, value = container_flags()
    text, words = f"{flag} {value}", []
    for word in command:
        # The flag and its value are two words of a command, or two in a text.
        label = [flag, own] if [*words[-1:], word] == [flag, value] else []
        words += [word.replace(text, f"{text} {flag} {own}"), *label]
    return words, own if words != list(command) else ""


async def _born(birth: Coroutine[Any, Any, Process]) -> Process:
    """Cancelled alone, asyncio would kill the program and leave what it had already started."""

    def end_whole(starting: asyncio.Task[Process]) -> None:
        if not starting.cancelled() and not starting.exception():
            # In a thread: it may wait for Docker.
            asyncio.get_running_loop().run_in_executor(None, end, starting.result())

    starting = asyncio.create_task(birth)
    try:
        return await asyncio.shield(starting)
    except asyncio.CancelledError:
        starting.add_done_callback(end_whole)
        raise


async def start(
    command: Sequence[str], *, env: dict[str, str] | None = None, **options: Any
) -> Process:
    """Start a program in a group of its own, that ends with Banco at the latest.

    Left running it would keep its port, and nothing in the interface could stop it. When Banco
    ends in order `_end_started` ends it, and when Banco is killed the guard does.
    """
    words, own = _with_own_label(whole(command))

    async def birth() -> Process:
        try:
            process = await asyncio.create_subprocess_exec(
                *words, start_new_session=True, env=public_env() if env is None else env, **options
            )
        except ValueError as error:
            raise _unstartable(command) from error
        for old in [old for old in _started if not _goes_on(old)]:
            del _started[old]
        _started[process] = own
        _tell_guard()
        watching = asyncio.create_task(_until_over(process))
        _watching.add(watching)
        watching.add_done_callback(_watching.discard)
        return process

    return await _born(birth())


def end(process: Process) -> None:
    """Kill a program and its container: without its client, that one would go on."""
    kill_group(process)
    if own := _started.get(process):
        _remove_containers(own)


def private_folder(prefix: str) -> str:
    """A folder for one program, that writes in it until its end. `delete` takes it away."""
    folder = tempfile.mkdtemp(prefix=prefix)
    _private_folders.add(folder)
    return folder


def delete(*folders: str) -> None:
    """Take private folders away. Those that resist have one second in all, and the end of Banco.

    Who has just been killed may still finish a write, that puts back a part of the folder.
    """
    limit = time.monotonic() + 1
    while left := [folder for folder in folders if os.path.exists(folder)]:
        if time.monotonic() > limit:
            break
        for folder in left:
            shutil.rmtree(folder, ignore_errors=True)
        time.sleep(0.05)
    _private_folders.difference_update(set(folders).difference(left))


@atexit.register
def _end_started() -> None:
    # First the loop: a session that saw its own program die would not be resumed.
    runtime.stand_still()
    for process in list(_started):
        if _goes_on(process):
            kill_group(process)
    if _sweeping:
        _remove_containers(container_flags()[1])
    delete(*_private_folders)


async def follow(output: asyncio.StreamReader, tell: Callable[[str], None]) -> None:
    """Tell what a program writes, as text.

    It comes in blocks that may end inside a character: the rest is in the next one. What is left
    half when the program ends, or is stopped, is told too.
    """
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        while data := await output.read(8192):
            if text := decoder.decode(data):
                tell(text)
    finally:
        if rest := decoder.decode(b"", final=True):
            tell(rest)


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
    chunks = ""

    async def pump() -> None:
        def tell(text: str) -> None:
            nonlocal chunks
            chunks = (chunks + text)[-limit:]
            if on_output:
                on_output(text)

        assert process.stdout is not None
        await follow(process.stdout, tell)
        await process.wait()

    try:
        await asyncio.wait_for(pump(), timeout)
    except TimeoutError:
        await asyncio.to_thread(end, process)
        await process.wait()
        return 124, chunks + _("\nStopped after {timeout} seconds.").format(timeout=round(timeout))
    except asyncio.CancelledError:
        await asyncio.to_thread(end, process)
        await process.wait()
        raise
    return process.returncode or 0, chunks
