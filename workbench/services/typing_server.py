"""Python types while editing: a Pyrefly language server for each open folder."""

import asyncio
import contextlib
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.runtime import runtime
from workbench.services.shell import kill_group, project_env

MAX_SERVERS = 3
# Without the project's packages these only say that a library is missing.
UNRESOLVED = {"import-error", "missing-import", "missing-source", "untyped-import"}
SEVERITY = {1: "error", 2: "warning"}


class TypeServer:
    def __init__(self, root: str, python: str, env: dict[str, str]) -> None:
        self.root, self.python, self._env = Path(root).resolve(), python, env
        self.used = time.monotonic()
        self._process: asyncio.subprocess.Process | None = None
        self._reading: asyncio.Task[None] | None = None
        self._sequence = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._open: dict[str, tuple[int, str]] = {}
        self._lock = asyncio.Lock()

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.returncode is None

    async def start(self) -> None:
        self._process = await asyncio.create_subprocess_exec(
            str(Path(sys.executable).parent / "pyrefly"),
            "lsp",
            cwd=self.root,
            env=self._env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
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
        await self._send({"method": "initialized", "params": {}})

    def _options(self) -> dict[str, Any]:
        return {"pythonPath": self.python, "pyrefly": {"displayTypeErrors": "force-on"}}

    async def _send(self, message: dict[str, Any]) -> None:
        if not self.alive:
            raise WorkbenchError("Il controllo dei tipi non è attivo.")
        assert self._process and self._process.stdin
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
                if "method" in message:
                    if "id" in message:
                        asked = message["method"] == "workspace/configuration"
                        count = len(message["params"].get("items", [])) if asked else 0
                        result = [self._options()] * count if asked else None
                        await self._send({"id": message["id"], "result": result})
                elif (future := self._pending.get(message["id"])) and not future.done():
                    if "error" in message:
                        text = message["error"].get("message", "")
                        future.set_exception(WorkbenchError(text))
                    else:
                        future.set_result(message.get("result"))
        for future in self._pending.values():
            if not future.done():
                future.set_exception(WorkbenchError("Il controllo dei tipi si è chiuso."))

    async def _sync(self, path: str, text: str) -> dict[str, str]:
        """Tell the server what the editor holds, saved or not."""
        uri = (self.root / path).as_uri()
        version, known = self._open.get(uri, (0, ""))
        if not version:
            document = {"uri": uri, "languageId": "python", "version": 1, "text": text}
            method, params = "didOpen", {"textDocument": document}
        elif known != text:
            place = {"uri": uri, "version": version + 1}
            method = "didChange"
            params = {"textDocument": place, "contentChanges": [{"text": text}]}
        else:
            return {"uri": uri}
        await self._send({"method": f"textDocument/{method}", "params": params})
        self._open[uri] = version + 1, text
        return {"uri": uri}

    async def problems(self, path: str, text: str) -> list[dict[str, Any]]:
        async with self._lock:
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

    async def _get(self, task: Task) -> TypeServer:
        if self._starting is None:
            self._starting = asyncio.Lock()
        async with self._starting:
            server = self._servers.get(task.worktree)
            if server is None or not server.alive:
                env = project_env(task.project.path)
                names = (shutil.which(name, path=env["PATH"]) for name in ("python", "python3"))
                python = next(filter(None, names), sys.executable)
                server = TypeServer(task.worktree, python, env)
                await server.start()
                self._servers[task.worktree] = server
                while len(self._servers) > MAX_SERVERS:
                    oldest = min(self._servers, key=lambda key: self._servers[key].used)
                    await self._servers.pop(oldest).close()
            server.used = time.monotonic()
            return server

    def problems(self, task: Task, path: str, text: str) -> list[dict[str, Any]]:
        async def ask() -> list[dict[str, Any]]:
            return await (await self._get(task)).problems(path, text)

        try:
            return runtime.run(ask(), 25)
        except (WorkbenchError, TimeoutError, OSError):
            # Types are a help, not a duty: the other problems are shown anyway.
            return []

    def hover(self, task: Task, path: str, text: str, line: int, column: int) -> str:
        async def ask() -> str:
            return await (await self._get(task)).hover(path, text, line, column)

        try:
            return runtime.run(ask(), 25)
        except (WorkbenchError, TimeoutError, OSError):
            return ""

    def forget(self, task: Task) -> None:
        if server := self._servers.pop(task.worktree, None):
            runtime.run(server.close())


type_servers = TypeServers()
