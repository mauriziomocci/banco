"""Python debugging through the Debug Adapter Protocol, spoken directly to debugpy."""

import asyncio
import contextlib
import importlib.util
import json
import os
import shlex
import socket
from collections import deque
from pathlib import Path
from typing import Any

from django.conf import settings

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.interpreters import Interpreter, Options
from workbench.services.runtime import hub, runtime
from workbench.services.shell import capture, kill_group, project_env, stream

CONTAINER_PORT = 5678
CONTAINER_DEBUGPY = "/opt/banco-debugpy"
STEPS = {"next": "next", "step_in": "stepIn", "step_out": "stepOut", "continue": "continue"}


class DebugSession:
    def __init__(self, task_id: int, root: str, remote_root: str = "") -> None:
        self.task_id, self.root, self.remote_root = task_id, root, remote_root
        self.breakpoints: dict[str, list[int]] = {}
        self.state = "starting"
        self.error = ""
        self.reason = ""
        self.container = ""
        self.thread: int | None = None
        self.frames: list[dict[str, Any]] = []
        self.variables: list[dict[str, Any]] = []
        self.output: deque[str] = deque(maxlen=400)
        self._process: asyncio.subprocess.Process | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._sequence = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._initialized = asyncio.Event()
        self._jobs: set[asyncio.Task[Any]] = set()

    # --- state ---------------------------------------------------------------
    def view(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "reason": self.reason,
            "error": self.error,
            "frames": self.frames,
            "variables": self.variables,
            "output": "".join(self.output),
        }

    def _changed(self) -> None:
        hub.publish({"type": "debug", "task": self.task_id})

    def _spawn(self, coroutine: Any) -> None:
        job = asyncio.create_task(coroutine)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    # --- lifecycle -----------------------------------------------------------
    async def launch(
        self, command: list[str], port: int, env: dict[str, str], breakpoints: Any, patience: float
    ) -> None:
        self._process = await asyncio.create_subprocess_exec(
            *command,
            cwd=self.root,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        self._spawn(self._pump_output())
        await self._attach("127.0.0.1", port, breakpoints, patience)

    async def attach(self, host: str, port: int, breakpoints: Any) -> None:
        await self._attach(host, port, breakpoints, patience=0)

    async def _connect(self, host: str, port: int, patience: float) -> None:
        """Reach debugpy. Docker accepts connections before it listens, so wait for an answer."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + patience
        while True:
            try:
                reader, self._writer = await asyncio.open_connection(host, port)
                hello = asyncio.ensure_future(
                    self._request(
                        "initialize",
                        adapterID="debugpy",
                        clientID="banco",
                        pathFormat="path",
                        linesStartAt1=True,
                        columnsStartAt1=True,
                        supportsVariableType=True,
                    )
                )
                try:
                    first = await asyncio.wait_for(self._message(reader), 10)
                except BaseException:
                    hello.cancel()
                    self._pending.clear()
                    self._writer.close()
                    raise
                self._dispatch(first)
                self._spawn(self._read(reader))
                await hello
                return
            except (OSError, asyncio.IncompleteReadError, TimeoutError) as error:
                if self._process and self._process.returncode is not None:
                    raise WorkbenchError(
                        "Il programma è terminato subito:\n" + "".join(self.output)[-1500:]
                    ) from error
                if loop.time() >= deadline:
                    raise WorkbenchError(f"Nessun debugger in ascolto su {host}:{port}.") from error
                await asyncio.sleep(0.2)

    async def _attach(self, host: str, port: int, breakpoints: Any, patience: float) -> None:
        await self._connect(host, port, patience)
        arguments: dict[str, Any] = {"justMyCode": True, "subProcess": False}
        if self.remote_root:
            arguments["pathMappings"] = [{"localRoot": self.root, "remoteRoot": self.remote_root}]
        # debugpy answers "attach" only after configurationDone.
        attached = asyncio.ensure_future(self._request("attach", **arguments))
        await asyncio.wait_for(self._initialized.wait(), 20)
        for path, lines in breakpoints.items():
            await self.set_breakpoints(path, lines)
        await self._request("setExceptionBreakpoints", filters=["userUnhandled", "uncaught"])
        await self._request("configurationDone")
        await attached
        if self.state == "starting":
            self.state = "running"
        self._changed()

    async def close(self) -> None:
        if self.state != "ended":
            if self._writer and not self._writer.is_closing():
                with contextlib.suppress(Exception):
                    terminate = self._process is not None
                    await asyncio.wait_for(
                        self._request("disconnect", terminateDebuggee=terminate), 3
                    )
            self._end()
        if self.container:
            # Killing the docker client leaves the container alive.
            env = os.environ.copy()
            await stream(["docker", "rm", "-f", self.container], self.root, env, timeout=30)
        if self._process and self._process.returncode is None:
            kill_group(self._process)
        for job in tuple(self._jobs):
            job.cancel()

    def _end(self) -> None:
        self.state, self.frames, self.variables, self.reason = "ended", [], [], ""
        for future in self._pending.values():
            if not future.done():
                future.set_exception(WorkbenchError("Il debug è terminato."))
        self._pending.clear()
        if self._writer:
            self._writer.close()
        self._changed()

    # --- protocol --------------------------------------------------------------
    async def _pump_output(self) -> None:
        assert self._process and self._process.stdout
        while data := await self._process.stdout.read(4096):
            self.output.append(data.decode(errors="replace"))
            self._changed()
        await self._process.wait()

    @staticmethod
    async def _message(reader: asyncio.StreamReader) -> dict[str, Any]:
        header = await reader.readuntil(b"\r\n\r\n")
        fields = dict(line.split(": ", 1) for line in header.decode().strip().split("\r\n"))
        return json.loads(await reader.readexactly(int(fields["Content-Length"])))

    def _dispatch(self, body: dict[str, Any]) -> None:
        if body["type"] == "response":
            future = self._pending.pop(body["request_seq"], None)
            if future and not future.done():
                future.set_result(body)
        elif body["type"] == "event":
            self._event(body["event"], body.get("body") or {})

    async def _read(self, reader: asyncio.StreamReader) -> None:
        try:
            while True:
                self._dispatch(await self._message(reader))
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            if self.state != "ended":
                self._end()

    async def _request(self, command: str, **arguments: Any) -> dict[str, Any]:
        if self._writer is None or self.state == "ended":
            raise WorkbenchError("Il debug non è attivo.")
        self._sequence += 1
        message = {
            "seq": self._sequence,
            "type": "request",
            "command": command,
            "arguments": arguments,
        }
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[self._sequence] = future
        payload = json.dumps(message).encode()
        self._writer.write(b"Content-Length: %d\r\n\r\n%s" % (len(payload), payload))
        await self._writer.drain()
        response = await asyncio.wait_for(future, 30)
        if not response["success"]:
            raise WorkbenchError(response.get("message") or f"{command} non riuscito")
        return response.get("body") or {}

    def _event(self, name: str, body: dict[str, Any]) -> None:
        if name == "initialized":
            self._initialized.set()
        elif name == "stopped":
            self.thread = body.get("threadId", self.thread)
            detail = body.get("text") or body.get("description") or ""
            self.reason = f"Eccezione: {detail}" if body.get("reason") == "exception" else ""
            self._spawn(self._inspect())
        elif name == "continued":
            self._running()
        elif name == "terminated":
            self._end()

    def _running(self) -> None:
        self.state, self.frames, self.variables, self.reason = "running", [], [], ""
        self._changed()

    # --- inspection --------------------------------------------------------------
    async def _inspect(self) -> None:
        try:
            body = await self._request("stackTrace", threadId=self.thread, startFrame=0, levels=40)
            base = Path(self.root).resolve()
            frames = []
            for frame in body["stackFrames"]:
                source = Path((frame.get("source") or {}).get("path") or "")
                inside = source.is_absolute() and source.resolve().is_relative_to(base)
                frames.append(
                    {
                        "id": frame["id"],
                        "name": frame["name"],
                        "line": frame["line"],
                        "path": str(source.resolve().relative_to(base)) if inside else "",
                        "file": source.name,
                    }
                )
            self.frames = frames
            self.variables = await self.scope(frames[0]["id"]) if frames else []
            self.state = "stopped"
            self._changed()
        except WorkbenchError:
            pass

    async def scope(self, frame_id: int) -> list[dict[str, Any]]:
        scopes = (await self._request("scopes", frameId=frame_id))["scopes"]
        return await self.expand(scopes[0]["variablesReference"]) if scopes else []

    async def expand(self, reference: int) -> list[dict[str, Any]]:
        body = await self._request("variables", variablesReference=reference)
        return [
            {
                "name": item["name"],
                "value": item["value"][:2000],
                "type": item.get("type", ""),
                "ref": item.get("variablesReference", 0),
            }
            for item in body["variables"][:300]
        ]

    async def evaluate(self, expression: str, frame_id: int) -> str:
        body = await self._request(
            "evaluate", expression=expression, frameId=frame_id, context="repl"
        )
        return body.get("result", "")

    async def step(self, action: str) -> None:
        if self.state != "stopped":
            raise WorkbenchError("Il programma non è fermo.")
        self._running()
        await self._request(STEPS[action], threadId=self.thread)

    async def pause(self) -> None:
        threads = (await self._request("threads"))["threads"]
        await self._request("pause", threadId=threads[0]["id"])

    async def set_breakpoints(self, path: str, lines: list[int]) -> None:
        source = {"path": str(Path(self.root).resolve() / path)}
        await self._request(
            "setBreakpoints", source=source, breakpoints=[{"line": line} for line in lines]
        )


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def debugpy_package() -> Path:
    spec = importlib.util.find_spec("debugpy")
    assert spec and spec.origin
    return Path(spec.origin).parent.resolve()


def bundled_debugpy() -> str:
    """Folder that exposes only Banco's debugpy, for projects that do not install it."""
    folder = settings.BANCO_HOME / "debugpy"
    folder.mkdir(exist_ok=True)
    source, link = debugpy_package(), folder / "debugpy"
    if not link.exists() or link.resolve() != source:
        link.unlink(missing_ok=True)
        link.symlink_to(source)
    return str(folder)


class DebugManager:
    def __init__(self) -> None:
        self._sessions: dict[int, DebugSession] = {}

    def view(self, task_id: int) -> dict[str, Any]:
        session = self._sessions.get(task_id)
        return session.view() if session else {"state": "off", "frames": [], "variables": []}

    def start(self, task: Task, attach: bool, command: str = "", interpreter: str = "") -> None:
        self.stop(task.pk)
        project = task.project
        place = Interpreter(task, interpreter)
        remote_root = place.remote_root if attach or place.is_container else ""
        session = DebugSession(task.pk, task.worktree, remote_root)
        self._sessions[task.pk] = session
        try:
            if attach:
                host, _, port = project.debug_attach.rpartition(":")
                if not (host and port.isdigit()):
                    raise WorkbenchError("Indirizzo del debugger non valido: usa host:porta.")
                runtime.run(session.attach(host, int(port), task.breakpoints), 40)
                return
            program = shlex.split(command.strip().removeprefix("python3 ").removeprefix("python "))
            if not program:
                raise WorkbenchError("La configurazione non ha un comando Python.")
            port_number = free_port()
            env = project_env(project.path, {"PYTHONUNBUFFERED": "1"})
            if place.is_container:
                session.container = f"banco-{task.pk}-debug"
                # One may be left over if Banco was killed during a session.
                capture(["docker", "rm", "-f", session.container], task.worktree, env=env)
                options = Options(
                    ports=True,
                    publish=[f"127.0.0.1:{port_number}:{CONTAINER_PORT}"],
                    volumes=[f"{debugpy_package()}:{CONTAINER_DEBUGPY}/debugpy:ro"],
                    env={
                        "PYDEVD_DISABLE_FILE_VALIDATION": "1",
                    },
                    name=session.container,
                )
                # Run by path, so the PYTHONPATH of the image stays as it is.
                debugpy = [f"{CONTAINER_DEBUGPY}/debugpy"]
                listen, patience = f"0.0.0.0:{CONTAINER_PORT}", 170.0
            else:
                previous = env.get("PYTHONPATH")
                extra = [previous] if previous else []
                env["PYTHONPATH"] = ":".join([*extra, bundled_debugpy()])
                env["PYDEVD_DISABLE_FILE_VALIDATION"] = "1"
                options = Options()
                debugpy = ["-m", "debugpy"]
                listen, patience = f"127.0.0.1:{port_number}", 20.0
            debugged = [
                place.python(),
                "-Xfrozen_modules=off",
                *debugpy,
                "--listen",
                listen,
                "--wait-for-client",
                *program,
            ]
            line = place.wrap(debugged, options)
            launch = session.launch(line, port_number, env, task.breakpoints, patience)
            runtime.run(launch, patience + 40)
        except (WorkbenchError, TimeoutError) as error:
            session.error = str(error) or "Il debugger non risponde."
            runtime.run(session.close())
            raise WorkbenchError(session.error) from error

    def stop(self, task_id: int) -> None:
        if session := self._sessions.get(task_id):
            runtime.run(session.close())

    def active(self, task_id: int) -> DebugSession:
        session = self._sessions.get(task_id)
        if session is None or session.state == "ended":
            raise WorkbenchError("Il debug non è attivo.")
        return session

    def sync_breakpoints(self, task_id: int, path: str, lines: list[int]) -> None:
        session = self._sessions.get(task_id)
        if session and session.state in {"running", "stopped"}:
            runtime.run(session.set_breakpoints(path, lines))


debugger = DebugManager()
