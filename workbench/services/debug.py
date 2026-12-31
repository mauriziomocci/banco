"""Debugging of Python, Node and Java through the Debug Adapter Protocol."""

import asyncio
import contextlib
import importlib.util
import json
import logging
import shutil
import socket
from collections import deque
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import guidance, shell, toolbox
from workbench.services.interpreters import HOST_PREFIX, Interpreter, Options, split_words
from workbench.services.runtime import hub, in_thread, runtime
from workbench.services.shell import (
    installation,
    kill_group,
    project_env,
    public_env,
    start,
    stream,
    whole,
)
from workbench.text import storable

logger = logging.getLogger(__name__)

CONTAINER_PORT = 5678
CONTAINER_DEBUGPY = "/opt/banco-debugpy"
# Closing gives up the start (5 seconds), says goodbye (3 for each channel) and asks Docker (30).
CLOSE_WAIT = 45
# What opens a session, and for how many seconds it may go on.
Opening = tuple[Coroutine[Any, Any, None], float]
STEPS = {"next": "next", "step_in": "stepIn", "step_out": "stepOut", "continue": "continue"}


# What is read of each kind of message after it has been handed over: too late to refuse it.
READ_LATER: dict[str, set[str]] = {
    "response": {"success"},
    "event": set(),
    "request": {"seq", "command"},
}


class NoSense(ConnectionError):
    """Who answers does not speak the protocol of the debuggers, or stopped speaking it."""


class PersonDebugs(WorkbenchError):
    """An agent asked for the debugger while the person uses it: it never takes their place."""


class Channel:
    """One connection to a debug adapter. Node opens one for each process it follows."""

    def __init__(self, on_event: Any, on_request: Any, on_close: Any) -> None:
        self._on_event, self._on_request, self._on_close = on_event, on_request, on_close
        self._writer: asyncio.StreamWriter | None = None
        self._reading: asyncio.Task[None] | None = None
        self._sequence = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self.initialized = asyncio.Event()
        self.closed = False

    async def open(self, host: str, port: int, adapter: str) -> None:
        """Connect and say hello. A port may accept connections before anybody listens."""
        reader, self._writer = await asyncio.open_connection(host, port)
        hello = asyncio.ensure_future(
            self.request(
                "initialize",
                adapterID=adapter,
                clientID="banco",
                pathFormat="path",
                linesStartAt1=True,
                columnsStartAt1=True,
                supportsVariableType=True,
                supportsStartDebuggingRequest=True,
            )
        )
        try:
            await asyncio.wait_for(self._receive(reader), 10)
        except BaseException:
            hello.cancel()
            self._pending.clear()
            self._writer.close()
            raise
        self._reading = asyncio.create_task(self._read(reader))
        await hello

    async def request(self, command: str, **arguments: Any) -> dict[str, Any]:
        if self._writer is None or self.closed:
            raise WorkbenchError(_("The debugger is not active."))
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[self._sequence + 1] = future
        await self._send({"type": "request", "command": command, "arguments": arguments})
        response = await asyncio.wait_for(future, 30)
        if not response["success"]:
            detail = ((response.get("body") or {}).get("error") or {}).get("format")
            raise WorkbenchError(
                detail or response.get("message") or _("{command} failed").format(command=command)
            )
        return response.get("body") or {}

    async def _send(self, message: dict[str, Any]) -> None:
        assert self._writer
        self._sequence += 1
        payload = json.dumps({"seq": self._sequence, **message}).encode()
        self._writer.write(b"Content-Length: %d\r\n\r\n%s" % (len(payload), payload))
        await self._writer.drain()

    async def answer(self, request: dict[str, Any]) -> None:
        reply = {"request_seq": request["seq"], "command": request["command"], "success": True}
        await self._send({"type": "response", **reply})

    async def _receive(self, reader: asyncio.StreamReader) -> None:
        """Read one message and hand it over: up to there, what breaks is wrong in what it says."""
        try:
            header = await reader.readuntil(b"\r\n\r\n")
            fields = dict(line.split(": ", 1) for line in header.decode().strip().split("\r\n"))
            body = json.loads(await reader.readexactly(int(fields["Content-Length"])))
            if missing := READ_LATER[body["type"]] - body.keys():
                raise KeyError(*missing)
            self._dispatch(storable(body))
        except EOFError as error:
            raise ConnectionResetError(str(error)) from error
        except OSError:
            raise
        except Exception as error:  # taste-exempt: a stranger can be wrong in any way
            raise NoSense(repr(error)) from error

    def _dispatch(self, body: dict[str, Any]) -> None:
        if body["type"] == "response":
            future = self._pending.pop(body["request_seq"], None)
            if future and not future.done():
                future.set_result(body)
        elif body["type"] == "event":
            if body["event"] == "initialized":
                self.initialized.set()
            self._on_event(self, body["event"], body.get("body") or {})
        elif body["type"] == "request":
            self._on_request(self, body)

    async def _read(self, reader: asyncio.StreamReader) -> None:
        """Until the connection ends. Whatever ends it, nobody waits for an answer any more."""
        try:
            while True:
                await self._receive(reader)
        except NoSense:
            logger.warning("The debugger stopped making sense", exc_info=True)
        except OSError:
            pass  # Closed, by the debugger or by us.
        finally:
            self.close()
            self._on_close(self)

    def close(self) -> None:
        self.closed = True
        for future in self._pending.values():
            if not future.done():
                future.set_exception(WorkbenchError(_("The debug session has ended.")))
        self._pending.clear()
        if self._writer:
            self._writer.close()


class DebugSession:
    """A program under debug, whatever its language: the adapters all speak the same protocol."""

    adapter = "debugpy"
    exceptions: tuple[str, ...] = ("userUnhandled", "uncaught")

    def __init__(self, task_id: int, root: str, remote_root: str = "") -> None:
        self.task_id, self.root, self.remote_root = task_id, root, remote_root
        self.breakpoints: dict[str, list[int]] = {}
        self.state = "ended"  # "starting" when it takes its place: a refused start never does.
        self.error = ""
        self.reason = ""
        self.container = ""
        self.gives_way = False  # Of an agent: it never takes the place of the person's.
        self.thread: int | None = None
        self.frames: list[dict[str, Any]] = []
        self.variables: list[dict[str, Any]] = []
        self.output: deque[str] = deque(maxlen=400)
        self.channels: list[Channel] = []
        self.current: Channel | None = None
        self._process: asyncio.subprocess.Process | None = None
        self._jobs: set[asyncio.Task[Any]] = set()
        self._opening: asyncio.Task[None] | None = None
        self._ending: asyncio.Task[None] | None = None
        # Whose place it took. It may take long to close, and nobody else can reach it any more.
        self.before: DebugSession | None = None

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
    async def begin(self, opening: Coroutine[Any, Any, None]) -> None:
        """Open the session. Closing it meanwhile gives the opening up: it may last minutes."""
        self._opening = asyncio.create_task(self._in_turn(opening))
        if self.given_up:
            self._opening.cancel()
        try:
            await self._opening
        except asyncio.CancelledError:
            if not self.given_up:
                raise
            raise WorkbenchError(_("The debug session has ended.")) from None
        finally:
            opening.close()  # Given up while it waited, it never started.

    async def _in_turn(self, opening: Coroutine[Any, Any, None]) -> None:
        await self._close_before()
        await opening

    async def _close_before(self) -> None:
        if self.before:
            await self.before.close()
            self.before = None

    async def _start_process(self, command: list[str], env: dict[str, str]) -> None:
        self._process = await start(
            command,
            cwd=self.root,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        self._spawn(self._pump_output(self._process))

    async def launch(
        self, command: list[str], port: int, env: dict[str, str], breakpoints: Any, patience: float
    ) -> None:
        await self._start_process(command, env)
        await self._attach("127.0.0.1", port, breakpoints, patience)

    async def attach(self, host: str, port: int, breakpoints: Any) -> None:
        await self._attach(host, port, breakpoints, patience=0)

    async def _connect(self, host: str, port: int, patience: float) -> Channel:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + patience
        while True:
            channel = Channel(self._event, self._reverse, self._lost)
            try:
                await channel.open(host, port, self.adapter)
                self.channels.append(channel)
                self.current = self.current or channel
                return channel
            except OSError as error:
                if self._process and self._process.returncode is not None:
                    raise WorkbenchError(
                        _("The program exited immediately:\n") + "".join(self.output)[-1500:]
                    ) from error
                if loop.time() >= deadline:
                    raise WorkbenchError(
                        _("No debugger listening on {host}:{port}.").format(host=host, port=port)
                    ) from error
                await asyncio.sleep(0.2)

    async def _attach(self, host: str, port: int, breakpoints: Any, patience: float) -> None:
        arguments: dict[str, Any] = {"justMyCode": True, "subProcess": False}
        if self.remote_root:
            arguments["pathMappings"] = [{"localRoot": self.root, "remoteRoot": self.remote_root}]
        self.breakpoints = {path: list(lines) for path, lines in breakpoints.items()}
        channel = await self._connect(host, port, patience)
        await self._configure(channel, "attach", arguments)

    async def _configure(self, channel: Channel, command: str, arguments: dict[str, Any]) -> None:
        """The opening moves: the adapter answers the first only after the last."""
        started = asyncio.ensure_future(channel.request(command, **arguments))
        ready = asyncio.ensure_future(channel.initialized.wait())
        try:
            await asyncio.wait({started, ready}, timeout=25, return_when=asyncio.FIRST_COMPLETED)
            if started.done() and started.exception():
                await started
            await asyncio.wait_for(ready, 25)
            for path, lines in self.breakpoints.items():
                await self._send_breakpoints(channel, path, lines)
            await channel.request("setExceptionBreakpoints", filters=list(self.exceptions))
            await channel.request("configurationDone")
            await started
        finally:  # Given up halfway, nobody would read what they answer.
            started.cancel()
            ready.cancel()
        if self.state == "starting":
            self.state = "running"
        self._changed()

    @property
    def given_up(self) -> bool:
        """Somebody closed it: what has not started yet never does."""
        return self._ending is not None

    async def close(self) -> None:
        """It goes on when who asked leaves. Asked again later, it tries what did not work."""
        if self._ending is None or self._ending.done():
            self._ending = asyncio.create_task(self._close_all())
        await asyncio.shield(self._ending)

    async def _close_all(self) -> None:
        if self._opening and not self._opening.done():
            self._opening.cancel()
            await asyncio.wait({self._opening}, timeout=5)
        if self.state != "ended":
            for channel in reversed(self.channels):
                await self._say_goodbye(channel)
            self._end()
        if self._process and self._process.returncode is None:
            kill_group(self._process)
            await self._process.wait()
        if self.container:
            # Killing the docker client leaves the container alive. After it, or it may start late.
            command = ["docker", "rm", "-f", self.container]
            failed, _said = await stream(command, self.root, public_env(), timeout=30)
            if not failed:
                self.container = ""
        for job in tuple(self._jobs):
            job.cancel()
        await self._close_before()

    async def _say_goodbye(self, channel: Channel) -> None:
        if channel.closed:
            return
        goodbye = channel.request("disconnect", terminateDebuggee=self._process is not None)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(goodbye, 3)

    def _end(self) -> None:
        self.state, self.frames, self.variables, self.reason = "ended", [], [], ""
        for channel in self.channels:
            channel.close()
        self._changed()

    # --- what the adapter says ---------------------------------------------------
    async def _pump_output(self, process: asyncio.subprocess.Process) -> None:
        def tell(text: str) -> None:
            self.output.append(text)
            self._changed()

        assert process.stdout
        await shell.follow(process.stdout, tell)
        await process.wait()

    def _lost(self, channel: Channel) -> None:
        if self.state != "ended" and all(item.closed for item in self.channels):
            self._end()

    def _reverse(self, channel: Channel, request: dict[str, Any]) -> None:
        """Requests from the adapter to us: only some adapters make them."""

    def _event(self, channel: Channel, name: str, body: dict[str, Any]) -> None:
        if name == "stopped":
            self.current = channel
            self.thread = body.get("threadId", self.thread)
            detail = body.get("text") or body.get("description") or ""
            self.reason = (
                _("Exception: {detail}").format(detail=detail)
                if body.get("reason") == "exception"
                else ""
            )
            self._spawn(self._inspect())
        elif name == "continued":
            if channel is self.current:
                self._running()
        elif name == "terminated":
            self._terminated(channel)

    def _terminated(self, channel: Channel) -> None:
        self._end()

    def _running(self) -> None:
        self.state, self.frames, self.variables, self.reason = "running", [], [], ""
        self._changed()

    async def _request(self, command: str, **arguments: Any) -> dict[str, Any]:
        if self.current is None or self.state == "ended":
            raise WorkbenchError(_("The debugger is not active."))
        return await self.current.request(command, **arguments)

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
        cheap = [item for item in scopes if not item.get("expensive")][:3]
        found: list[dict[str, Any]] = []
        for item in cheap if self.adapter != "debugpy" else cheap[:1]:
            names = {row["name"] for row in found}
            rows = await self.expand(item["variablesReference"])
            found += [row for row in rows if row["name"] not in names]
        return found

    async def expand(self, reference: int) -> list[dict[str, Any]]:
        body = await self._request("variables", variablesReference=reference)
        return [
            {
                "name": item["name"],
                "value": item["value"][:2000],
                "type": item.get("type") or "",
                "ref": item.get("variablesReference", 0),
            }
            for item in body["variables"][:300]
            if not item["name"].startswith("@py_")  # written by pytest inside an assertion
        ]

    async def evaluate(self, expression: str, frame_id: int) -> str:
        body = await self._request(
            "evaluate", expression=expression, frameId=frame_id, context="repl"
        )
        return body.get("result", "")

    async def step(self, action: str) -> None:
        if self.state != "stopped":
            raise WorkbenchError(_("The program is not paused."))
        self._running()
        await self._request(STEPS[action], threadId=self.thread)

    async def pause(self) -> None:
        for channel in reversed(self.channels):
            if channel.closed:
                continue
            if threads := (await channel.request("threads"))["threads"]:
                self.current = channel
                await channel.request("pause", threadId=threads[0]["id"])
                return

    async def set_breakpoints(self, path: str, lines: list[int]) -> None:
        self.breakpoints[path] = lines
        for channel in self.channels:
            if not channel.closed:
                await self._send_breakpoints(channel, path, lines)

    async def _send_breakpoints(self, channel: Channel, path: str, lines: list[int]) -> None:
        source = {"path": str(Path(self.root).resolve() / path)}
        await channel.request(
            "setBreakpoints", source=source, breakpoints=[{"line": line} for line in lines]
        )


class NodeSession(DebugSession):
    """JavaScript and TypeScript, through the debugger of VS Code.

    It opens a new channel for every process: npm, then the tool it runs, then its workers.
    """

    adapter = "pwa-node"
    exceptions = ("uncaught",)

    async def start(self, words: list[str], env: dict[str, str], breakpoints: Any) -> None:
        folder = await in_thread(toolbox.folder)(toolbox.JS_DEBUG)
        node = shutil.which("node", path=env["PATH"])
        if not node:
            raise WorkbenchError(_("Node must be installed."))
        self.breakpoints = {path: list(lines) for path, lines in breakpoints.items()}
        self.port = free_port()
        script = folder / "js-debug/src/dapDebugServer.js"
        await self._start_process([node, str(script), str(self.port), "127.0.0.1"], env)
        self.output.clear()
        channel = await self._connect("127.0.0.1", self.port, 20)
        program, *arguments = words
        await self._configure(
            channel,
            "launch",
            {
                "type": "pwa-node",
                "request": "launch",
                "name": "Banco",
                "cwd": self.root,
                "runtimeExecutable": shutil.which(program, path=env["PATH"]) or program,
                "runtimeArgs": arguments,
                "console": "internalConsole",
                "outputCapture": "std",
                "sourceMaps": True,
                "autoAttachChildProcesses": True,
                "skipFiles": ["<node_internals>/**", "**/node_modules/**"],
                "resolveSourceMapLocations": [f"{self.root}/**", "!**/node_modules/**"],
            },
        )

    def _reverse(self, channel: Channel, request: dict[str, Any]) -> None:
        async def follow() -> None:
            await channel.answer(request)
            if request["command"] != "startDebugging":
                return
            settings = request["arguments"]["configuration"]
            child = await self._connect("127.0.0.1", self.port, 5)
            with contextlib.suppress(WorkbenchError, TimeoutError):
                kind = request["arguments"].get("request", "launch")
                await self._configure(child, kind, settings)

        self._spawn(follow())

    def _event(self, channel: Channel, name: str, body: dict[str, Any]) -> None:
        if name == "output" and body.get("category") != "telemetry":
            # Every channel repeats what its children print: the first one has it all.
            self.output.append(body.get("output", ""))
            self._changed()
            return
        super()._event(channel, name, body)

    async def _inspect(self) -> None:
        if self.reason:
            # The event only says "exception": what happened comes with a second question.
            with contextlib.suppress(WorkbenchError, TimeoutError):
                info = await self._request("exceptionInfo", threadId=self.thread)
                detail = info.get("description") or info.get("exceptionId") or ""
                self.reason = (
                    _("Exception: {detail}").format(detail=detail.splitlines()[0])
                    if detail
                    else self.reason
                )
        await super()._inspect()

    def _terminated(self, channel: Channel) -> None:
        if channel is self.channels[0]:
            self._end()
            if self._process:
                kill_group(self._process)  # the adapter would wait for another client
        elif channel is self.current:
            self.current = self.channels[0]
            self._running()


class JavaSession(DebugSession):
    """Java, through a small adapter of ours built on the debug interface of the JDK.

    The adapter waits and every JVM of the command connects to it: Maven, then the program.
    """

    adapter = "java"
    exceptions = ("uncaught",)
    _adapter: asyncio.subprocess.Process | None = None

    async def start(self, words: list[str], env: dict[str, str], breakpoints: Any) -> None:
        java = shutil.which("java", path=env["PATH"])
        if home := env.get("JAVA_HOME"):
            java = shutil.which("java", path=f"{home}/bin") or java
        if not java:
            raise WorkbenchError(_("A JDK, version 17 or later, must be installed."))
        self.breakpoints = {path: list(lines) for path, lines in breakpoints.items()}
        port, wire = free_port(), free_port()
        source = toolbox.BUNDLED / "JavaDebugAdapter.java"
        self._adapter = await start(
            [
                java,
                "--add-modules",
                "jdk.jdi",
                str(source),
                str(port),
                str(wire),
                self.root,
            ],
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        self._spawn(self._pump_output(self._adapter))
        self._process = self._adapter
        channel = await self._connect("127.0.0.1", port, 40)
        self.output.clear()
        await self._configure(channel, "attach", {})
        agent = f"-agentlib:jdwp=transport=dt_socket,server=n,suspend=y,address=127.0.0.1:{wire}"
        options = f"{env.get('JAVA_TOOL_OPTIONS', '')} {agent}".strip()
        await self._start_process(words, env | {"JAVA_TOOL_OPTIONS": options})
        assert self._process
        self._spawn(self._until_exit(self._process))

    async def _until_exit(self, process: asyncio.subprocess.Process) -> None:
        await process.wait()
        await asyncio.sleep(0.3)
        if self.state != "ended":
            self._end()
        if self._adapter:
            kill_group(self._adapter)

    async def _close_all(self) -> None:
        await super()._close_all()
        if self._adapter and self._adapter.returncode is None:
            kill_group(self._adapter)


NODE_COMMANDS = {"node", "npm", "npx", "yarn", "pnpm", "tsx", "ts-node", "vite", "next", "jest"}
JAVA_COMMANDS = {"java", "mvn", "mvnw", "gradle", "gradlew"}


def language(words: list[str]) -> str:
    """Which debugger a run configuration of type command can use, if any."""
    if any(set(word) <= set("&|;<>") for word in words if word):
        return ""
    name = Path(words[0]).name if words else ""
    return "node" if name in NODE_COMMANDS else "java" if name in JAVA_COMMANDS else ""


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
        fresh = folder / uuid4().hex  # Put in its place at once: two starts may both get here.
        fresh.symlink_to(source)
        fresh.replace(link)
    return str(folder)


def new_session(task: Task, words: list[str]) -> DebugSession:
    """What debugs this command, before it starts: whoever has it can give it up at any point."""
    kinds = {"node": NodeSession, "java": JavaSession}
    return kinds.get(language(words), DebugSession)(task.pk, task.worktree)


def _is_name(host: str) -> bool:
    """Whether it can be looked up: the rest fails there, and not as a connection does."""
    try:
        return bool(host.encode("idna")) and "\0" not in host
    except UnicodeError:
        return False


def _attaching(task: Task, session: DebugSession) -> Opening:
    host, _colon, port = task.project.debug_attach.rpartition(":")
    if not (_is_name(host) and port.isdecimal() and int(port) < 65536):
        raise WorkbenchError(_("Invalid debugger address: use host:port."))
    return session.attach(host, int(port), task.breakpoints), 40


def _launching(task: Task, place: Interpreter, session: DebugSession, command: str) -> Opening:
    program = split_words(command.strip().removeprefix("python3 ").removeprefix("python "))
    if not program:
        raise WorkbenchError(_("The configuration has no Python command."))
    port = free_port()
    env = project_env(task.project.path, task.worktree, {"PYTHONUNBUFFERED": "1"})
    if place.is_container:
        options = _in_container(task, session, port)
        # Run by path, so the PYTHONPATH of the image stays as it is.
        debugpy = [f"{CONTAINER_DEBUGPY}/debugpy"]
        listen, patience = f"0.0.0.0:{CONTAINER_PORT}", 170.0
    else:
        previous = env.get("PYTHONPATH")
        env["PYTHONPATH"] = ":".join([*([previous] if previous else []), bundled_debugpy()])
        env["PYDEVD_DISABLE_FILE_VALIDATION"] = "1"
        options, debugpy = Options(), ["-m", "debugpy"]
        listen, patience = f"127.0.0.1:{port}", 20.0
    debugged = [place.python(), "-Xfrozen_modules=off", *debugpy, "--listen", listen]
    line = place.wrap([*debugged, "--wait-for-client", *program], options)
    return session.launch(line, port, env, task.breakpoints, patience), patience + 40


def _in_container(task: Task, session: DebugSession, port: int) -> Options:
    if not shutil.which("docker"):
        raise WorkbenchError(_("Docker is not installed."))
    # A name of its own: closed late, this session must not remove the container of the next.
    session.container = f"{task.docker_name}-{installation()}-debug-{uuid4().hex[:8]}"
    return Options(
        ports=True,
        publish=[f"127.0.0.1:{port}:{CONTAINER_PORT}"],
        volumes=[f"{debugpy_package()}:{CONTAINER_DEBUGPY}/debugpy:ro"],
        env={"PYDEVD_DISABLE_FILE_VALIDATION": "1"},
        name=session.container,
    )


def _close(session: DebugSession) -> None:
    try:
        runtime.run(session.close(), CLOSE_WAIT)
    except TimeoutError as error:
        raise WorkbenchError(_("The debugger is still closing: try again soon.")) from error


class DebugManager:
    def __init__(self) -> None:
        self._sessions: dict[int, DebugSession] = {}

    def view(self, task_id: int) -> dict[str, Any]:
        session = self._sessions.get(task_id)
        return session.view() if session else {"state": "off", "frames": [], "variables": []}

    def start_other(
        self,
        task: Task,
        command: str,
        interpreter: str = "",
        session: DebugSession | None = None,
    ) -> None:
        """Node and Java programs, on this machine."""
        whole([command])  # Before the session of now is closed, and an adapter starts the program.
        if Interpreter(task, interpreter).is_container and not command.startswith(HOST_PREFIX):
            raise WorkbenchError(
                _(
                    "Node and Java debugging currently runs only on this machine: choose This "
                    "machine in the configuration, or start the command with host:"
                )
            )
        words = split_words(command.removeprefix(HOST_PREFIX).strip())
        if not language(words):
            raise WorkbenchError(
                _(
                    "There is no debugger for this command. For Node, start with node, npm, "
                    "npx, yarn or pnpm; for Java, with java, mvn or gradle. Without && or |."
                )
            )
        session = session or new_session(task, words)
        env = project_env(task.project.path, task.worktree)
        self._open(session, lambda: (session.start(words, env, task.breakpoints), 90))

    def start(
        self,
        task: Task,
        attach: bool,
        command: str = "",
        interpreter: str = "",
        session: DebugSession | None = None,
    ) -> None:
        if not attach:
            whole([command])  # Before the session of now is closed.
        place = Interpreter(task, interpreter)
        if not attach:
            guidance.check(task, place)
        session = session or DebugSession(task.pk, task.worktree)
        if attach or place.is_container:
            session.remote_root = place.remote_root
        if attach:
            self._open(session, lambda: _attaching(task, session))
        else:
            self._open(session, lambda: _launching(task, place, session, command))

    def _open(self, session: DebugSession, prepare: Callable[[], Opening]) -> None:
        """Open a session in the place of the one before. What goes wrong stays written in it."""
        runtime.run(self._take_place(session))
        try:
            opening, patience = prepare()
            runtime.run(session.begin(opening), CLOSE_WAIT + patience)
        except BaseException as error:  # taste-exempt: whatever it is, "starting" would never end
            foreseen = isinstance(error, WorkbenchError | OSError)
            session.error = (foreseen and str(error)) or _("The debugger is not responding.")
            with contextlib.suppress(WorkbenchError):  # It goes on closing: this error says more.
                _close(session)
            if not foreseen:
                raise
            raise WorkbenchError(session.error) from error

    async def _take_place(self, session: DebugSession) -> None:
        """At once, and the one before with it: a stop reaches them both.

        On the loop, where sessions close: one that is already closed never gets here.
        """
        if session.given_up:
            raise WorkbenchError(_("The debug session has ended."))
        before = self._sessions.get(session.task_id)
        if session.gives_way and before and before.state != "ended":
            raise PersonDebugs
        session.before = before
        session.state = "starting"
        self._sessions[session.task_id] = session

    def stop(self, task_id: int) -> None:
        if session := self._sessions.get(task_id):
            _close(session)

    def active(self, task_id: int) -> DebugSession:
        session = self._sessions.get(task_id)
        if session is None or session.state == "ended":
            raise WorkbenchError(_("The debugger is not active."))
        return session

    def sync_breakpoints(self, task_id: int, path: str, lines: list[int]) -> None:
        session = self._sessions.get(task_id)
        if session and session.state in {"running", "stopped"}:
            runtime.run(session.set_breakpoints(path, lines))


debugger = DebugManager()
