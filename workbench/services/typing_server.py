"""Python types while editing: a Pyrefly language server for each open folder."""

import asyncio
import contextlib
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.runtime import in_thread, runtime
from workbench.services.shell import capture, kill_group, project_env, start

MAX_SERVERS = 3
# Seconds: on a very large project it is better to show late problems than none.
RECHECK = 3
# Without the project's packages these only say that a library is missing.
UNRESOLVED = {"import-error", "missing-import", "missing-source", "untyped-import"}
CREATED, CHANGED, DELETED = 1, 2, 3
SEVERITY = {1: "error", 2: "warning"}
# With these words in its name, a setting of Pyrefly makes it run a program.
PROGRAMS = ("interpreter", "conda", "build")


def _names_a_program(value: Any) -> bool:
    if isinstance(value, list):
        return any(map(_names_a_program, value))
    if not isinstance(value, dict):
        return False
    named = any(word in name for name in value for word in PROGRAMS)
    return named or any(map(_names_a_program, value.values()))


def _own_configuration(root: Path) -> Path | None:
    """The one of the project, if it only says how to check."""
    for name, section in (("pyrefly.toml", ()), ("pyproject.toml", ("tool", "pyrefly"))):
        try:
            table: Any = tomllib.loads((root / name).read_text())
            for key in section:
                table = table[key]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        return None if _names_a_program(table) else root / name
    return None


def _outermost(root: Path, file: Path) -> Path:
    """The file, or the package that holds it: what an import has to begin with."""
    while file.parent != root and (file.parent / "__init__.py").is_file():
        file = file.parent
    return file


def _import_roots(root: Path, files: Iterable[str]) -> dict[Path, set[str]]:
    """The folders that the imports start from, each with the names that it offers.

    One with a module named as one of Python is left out: it would take its place everywhere.
    """
    roots: dict[Path, set[str]] = {}
    for file in files:
        top = _outermost(root, root / file)
        roots.setdefault(top.parent, set()).add(top.stem)
    return {top: names for top, names in roots.items() if not names & sys.stdlib_module_names}


def _search_path(root: Path, roots: dict[Path, set[str]], file: str) -> list[str]:
    """The project first, unless another folder offers the same names as the one of the file."""
    own = _outermost(root, root / file).parent
    names = roots.get(own, set())
    shared = any(names & others for top, others in roots.items() if top != own)
    return list(dict.fromkeys(map(str, [*([own] if shared else []), root, *sorted(roots)])))


class TypeServer:
    def __init__(self, root: str, python: str, env: dict[str, str]) -> None:
        self.root, self.python, self._env = Path(root).resolve(), python, env
        self.used = time.monotonic()
        self._process: asyncio.subprocess.Process | None = None
        self._reading: asyncio.Task[None] | None = None
        self._sequence = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        # Only the file in use is open: the server reads the others from the disk.
        self._open: tuple[str, int, str] | None = None
        self._files: dict[str, int] = {}
        self._checked = asyncio.Event()
        self._lock = asyncio.Lock()
        self._roots: dict[Path, set[str]] = {}
        # Where the configuration is, and what it said when the server started.
        self._configuration = "", ""

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.returncode is None

    async def start(self, path: str) -> None:
        self._files = await in_thread(self._stamps)()
        self._roots = await in_thread(_import_roots)(self.root, self._files)
        self._configuration = await in_thread(self._configure)(path)
        self._process = await start(
            [
                str(Path(sys.executable).parent / "pyrefly"),
                "lsp",
            ],
            cwd=self.root,
            env=self._env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._reading = asyncio.create_task(self._read())
        uri = self.root.as_uri()
        await self._request(
            "initialize",
            processId=None,
            rootUri=uri,
            workspaceFolders=[{"uri": uri, "name": self.root.name}],
            capabilities={
                "workspace": {"configuration": True},
                "textDocument": {"diagnostic": {}, "hover": {"contentFormat": ["markdown"]}},
            },
            initializationOptions=self._options(),
        )
        await self._notify("initialized")

    def _configure(self, file: str) -> tuple[str, str]:
        """The only configuration that Pyrefly will read, for this file.

        It looks for one in every folder, at any time, and runs the programs that it names: a file
        of the project, written by an agent or by a stranger, must not choose them.
        """
        if own := _own_configuration(self.root):
            return str(own), own.read_text()
        path = (
            settings.BANCO_HOME
            / "types"
            / f"{hashlib.sha256(str(self.root).encode()).hexdigest()[:16]}.toml"
        )
        # These are also the words of TOML for a list of texts.
        roots = json.dumps(_search_path(self.root, self._roots, file), ensure_ascii=False)
        files = json.dumps([f"{self.root}/**/*.py*"], ensure_ascii=False)
        return str(path), f"search-path = {roots}\nproject-includes = {files}\n"

    def _write_configuration(self) -> None:
        """Before every message: any of them can make Pyrefly read the file again.

        Somebody may have changed it, or put a link in its place. Who writes it between this and
        the reading of Pyrefly still wins: only a file out of everybody's reach would prevent it.
        """
        path, text = Path(self._configuration[0]), self._configuration[1]
        if path.parent != settings.BANCO_HOME / "types":  # the one of the project stays as it is
            return
        path.parent.mkdir(exist_ok=True)
        handle, part = tempfile.mkstemp(dir=path.parent)
        with os.fdopen(handle, "w") as file:
            file.write(text)
        os.replace(part, path)

    def _options(self) -> dict[str, Any]:
        own = {"displayTypeErrors": "force-on", "configPath": self._configuration[0]}
        return {"pythonPath": self.python, "pyrefly": own}

    async def _send(self, message: dict[str, Any]) -> None:
        if not self.alive:
            raise WorkbenchError(_("Type checking is not active."))
        assert self._process and self._process.stdin
        await in_thread(self._write_configuration)()
        data = json.dumps({"jsonrpc": "2.0", **message}).encode()
        self._process.stdin.write(b"Content-Length: %d\r\n\r\n%s" % (len(data), data))
        await self._process.stdin.drain()

    async def _request(self, method: str, **params: Any) -> Any:
        self._sequence += 1
        key = self._sequence
        future = self._pending[key] = asyncio.get_running_loop().create_future()
        try:
            await self._send({"id": key, "method": method, "params": params})
            return await asyncio.wait_for(future, 20)
        finally:
            self._pending.pop(key, None)

    async def _read(self) -> None:
        assert self._process and self._process.stdout
        reader = self._process.stdout
        with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError, WorkbenchError):
            while True:
                header = (await reader.readuntil(b"\r\n\r\n")).decode().lower()
                size = next(
                    int(line.split(":")[1])
                    for line in header.splitlines()
                    if line.startswith("content-length")
                )
                message = json.loads(await reader.readexactly(size))
                await self._handle(message)
        for future in self._pending.values():
            if not future.done():
                future.set_exception(WorkbenchError(_("Type checking has shut down.")))

    async def _handle(self, message: dict[str, Any]) -> None:
        match message:
            case {"method": method, "id": key}:
                asked = method == "workspace/configuration"
                count = len(message["params"].get("items", [])) if asked else 0
                await self._send(
                    {"id": key, "result": [self._options()] * count if asked else None}
                )
            case {"method": "textDocument/publishDiagnostics", "params": {"uri": uri}}:
                if self._open and uri == self._open[0]:
                    self._checked.set()
            case {"method": _}:
                pass
            case {"id": key} if (future := self._pending.get(key)) and not future.done():
                if "error" in message:
                    future.set_exception(WorkbenchError(message["error"].get("message", "")))
                else:
                    future.set_result(message.get("result"))

    def _stamps(self) -> dict[str, int]:
        """When each Python file of the project was last written."""
        listed = capture(
            ["git", "ls-files", "-z", "-co", "--exclude-standard", "*.py", "*.pyi"], str(self.root)
        )
        found = {}
        for name in filter(None, listed.stdout.split("\0")):
            with contextlib.suppress(OSError):
                found[name] = (self.root / name).stat().st_mtime_ns
        return found

    async def _follow_disk(self) -> None:
        """An agent, git or another editor may have written files that this one depends on."""
        before, now = self._files, await in_thread(self._stamps)()
        self._files = now
        kinds = {
            CREATED: now.keys() - before.keys(),
            DELETED: before.keys() - now.keys(),
            CHANGED: {name for name in now.keys() & before.keys() if now[name] != before[name]},
        }
        changes = [
            {"uri": (self.root / name).as_uri(), "type": kind}
            for kind, names in kinds.items()
            for name in names
        ]
        if before.keys() != now.keys():
            self._roots = await in_thread(_import_roots)(self.root, now)
        if changes and self._open:
            await self._recheck("workspace/didChangeWatchedFiles", changes=changes)
        elif changes:
            await self._notify("workspace/didChangeWatchedFiles", changes=changes)

    async def _notify(self, method: str, **params: Any) -> None:
        await self._send({"method": method, "params": params})

    async def _recheck(self, method: str, **params: Any) -> None:
        """The server answers with the old problems until it says that it has looked again."""
        self._checked.clear()
        await self._notify(method, **params)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._checked.wait(), RECHECK)

    async def _sync(self, path: str, text: str) -> dict[str, str]:
        """Tell the server what the editor holds, saved or not."""
        place = {"uri": (self.root / path).as_uri()}
        uri, version, known = self._open or ("", 0, "")
        if uri != place["uri"]:
            if uri:
                await self._notify("textDocument/didClose", textDocument={"uri": uri})
            self._open = place["uri"], 1, text
            document = {**place, "languageId": "python", "version": 1, "text": text}
            await self._recheck("textDocument/didOpen", textDocument=document)
        elif known != text:
            self._open = uri, version + 1, text
            await self._recheck(
                "textDocument/didChange",
                textDocument={**place, "version": version + 1},
                contentChanges=[{"text": text}],
            )
        return place

    async def problems(self, path: str, text: str) -> list[dict[str, Any]]:
        async with self._lock:
            await self._follow_disk()
            if await in_thread(self._configure)(path) != self._configuration:
                await self.close()
                self._open = None
                await self.start(path)
            document = await self._sync(path, text)
            result = await self._request("textDocument/diagnostic", textDocument=document)
        found = []
        for item in (result or {}).get("items", [])[:200]:
            if item.get("code") in UNRESOLVED or item.get("severity", 1) > 2:
                continue
            start, end = item["range"]["start"], item["range"]["end"]
            found.append(
                {
                    "line": start["line"] + 1,
                    "column": start["character"] + 1,
                    "end_line": end["line"] + 1,
                    "end_column": end["character"] + 1,
                    "message": item["message"],
                    "code": item.get("code", ""),
                    "severity": SEVERITY[item.get("severity", 1)],
                    "fix": None,
                }
            )
        return found

    async def hover(self, path: str, text: str, line: int, column: int) -> str:
        async with self._lock:
            document = await self._sync(path, text)
            place = {"line": line - 1, "character": column}
            result = await self._request(
                "textDocument/hover", textDocument=document, position=place
            )
        contents = (result or {}).get("contents") or {}
        value = contents.get("value", "") if isinstance(contents, dict) else str(contents)
        # What follows the first rule are links that only VS Code can open.
        return value.split("\n---\n**Type source**")[0].strip()

    async def close(self) -> None:
        if self._reading:
            self._reading.cancel()
        if self._process and self._process.returncode is None:
            kill_group(self._process)
            await self._process.wait()


class TypeServers:
    def __init__(self) -> None:
        self._servers: dict[str, TypeServer] = {}
        self._starting: asyncio.Lock | None = None

    async def _get(self, task: Task, path: str) -> TypeServer:
        if self._starting is None:
            self._starting = asyncio.Lock()
        async with self._starting:
            server = self._servers.get(task.worktree)
            if server is None or not server.alive:
                env = project_env(task.project.path)
                names = (shutil.which(name, path=env["PATH"]) for name in ("python", "python3"))
                python = next(filter(None, names), sys.executable)
                server = TypeServer(task.worktree, python, env)
                await server.start(path)
                self._servers[task.worktree] = server
                while len(self._servers) > MAX_SERVERS:
                    oldest = min(self._servers, key=lambda key: self._servers[key].used)
                    await self._servers.pop(oldest).close()
            server.used = time.monotonic()
            return server

    def problems(self, task: Task, path: str, text: str) -> list[dict[str, Any]]:
        async def ask() -> list[dict[str, Any]]:
            return await (await self._get(task, path)).problems(path, text)

        try:
            return runtime.run(ask(), 25)
        except (WorkbenchError, TimeoutError, OSError):
            # Types are a help, not a duty: the other problems are shown anyway.
            return []

    def hover(self, task: Task, path: str, text: str, line: int, column: int) -> str:
        async def ask() -> str:
            return await (await self._get(task, path)).hover(path, text, line, column)

        try:
            return runtime.run(ask(), 25)
        except (WorkbenchError, TimeoutError, OSError):
            return ""

    def forget(self, task: Task) -> None:
        if server := self._servers.pop(task.worktree, None):
            runtime.run(server.close())


type_servers = TypeServers()
