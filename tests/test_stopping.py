"""A stop that arrives while a program is being born: nothing of it stays."""

import asyncio
import os
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import reply, wait_for
from tests.test_openai_engine import call, sequence
from tests.test_sessions import settled
from workbench.errors import WorkbenchError
from workbench.models import Approval, Project, Task
from workbench.services import agent_tools, debug, sessions, shell, toolbox
from workbench.services.debug import DebugSession, NodeSession, debugger
from workbench.services.runtime import runtime
from workbench.services.sessions import manager

pytestmark = pytest.mark.django_db(transaction=True)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.fixture
def born(monkeypatch) -> Iterator[list[asyncio.subprocess.Process]]:
    """The programs that Banco starts. What a red test leaves alive is ended here."""
    found: list[asyncio.subprocess.Process] = []
    start = asyncio.create_subprocess_exec

    async def noted(*words, **options) -> asyncio.subprocess.Process:
        found.append(await start(*words, **options))
        return found[-1]

    monkeypatch.setattr("asyncio.create_subprocess_exec", noted)
    yield found
    for process in found:
        shell.kill_group(process)


@pytest.fixture
def nobody_answers(monkeypatch) -> None:
    """The program is there and its debugger does not answer yet: it may take minutes."""

    async def forever(*_arguments) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(DebugSession, "_connect", forever)


@pytest.fixture
def program(task) -> str:
    Path(task.worktree, "prog.py").write_text("print('x')\n")
    return "prog.py"


def test_stopping_the_agent_ends_the_debugger_that_starts(
    api, make_task, local, endpoint, nobody_answers, born
) -> None:
    endpoint.script = sequence(
        reply("", call("debug_start", program="manage.py check", breakpoints=[])), reply("ok")
    )
    task = make_task(provider=local)
    manager.send(task, "go")
    approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
    born.clear()
    api.post(f"/api/approvals/{approval.pk}/", {"allow": True}, format="json")
    [process] = wait_for(lambda: list(born))
    assert api.post(f"/api/tasks/{task.pk}/stop/").status_code == 200
    assert not alive(process.pid) and debugger.view(task.pk)["state"] == "ended"
    settled(task)


def test_stopping_the_debugger_that_starts_ends_it(
    api, task, program, nobody_answers, born
) -> None:
    said: list[str] = []

    def start() -> None:
        try:
            debugger.start(task, False, program)
        except WorkbenchError as error:
            said.append(str(error))

    starting = threading.Thread(target=start)
    starting.start()
    [process] = wait_for(lambda: list(born))
    assert (
        api.post(f"/api/tasks/{task.pk}/debug/", {"action": "stop"}, format="json").status_code
        == 200
    )
    starting.join(10)
    assert said == ["The debug session has ended."] and not alive(process.pid)


def test_the_program_is_not_started_after_the_stop(task, program, born, monkeypatch) -> None:
    """The thread that starts it may still be preparing the command."""
    preparing, ready = threading.Event(), threading.Event()

    def slow() -> int:
        preparing.set()
        ready.wait(20)
        return 1

    monkeypatch.setattr(debug, "free_port", slow)
    started = runtime.submit(
        agent_tools.call(task.pk, "default", "debug_start", {"program": program, "breakpoints": []})
    )
    preparing.wait(20)
    release = runtime.submit(agent_tools.release(task.pk))
    wait_for(lambda: debugger.view(task.pk)["state"] == "ended" or release.done())
    ready.set()
    release.result(20)
    with pytest.raises(WorkbenchError, match="has ended"):
        started.result(20)
    assert not born


def test_a_download_that_ends_after_the_stop_starts_nothing(task, born, monkeypatch) -> None:
    """A thread cannot be interrupted, but what follows it is given up."""
    asked, ready = threading.Event(), threading.Event()

    def slow(_tool) -> Path:
        asked.set()
        ready.wait(20)
        return Path(task.worktree)

    monkeypatch.setattr(toolbox, "folder", slow)
    monkeypatch.setattr("shutil.which", lambda name, path=None: "/bin/sleep")
    session = NodeSession(task.pk, task.worktree)
    starting = runtime.submit(session.begin(session.start(["node", "x.js"], {"PATH": ""}, {})))
    asked.wait(20)
    closing = runtime.submit(session.close())
    ready.set()
    closing.result(20)
    with pytest.raises(WorkbenchError, match="has ended"):
        starting.result(20)
    assert not born


@pytest.fixture
def of_the_person(task, monkeypatch) -> DebugSession:
    """The agent tries to debug and fails. Then the person starts a debugger of their own."""

    async def refused(*_arguments) -> None:
        raise WorkbenchError("No debugger here.")

    with monkeypatch.context() as patch:
        patch.setattr(DebugSession, "_connect", refused)
        with pytest.raises(WorkbenchError, match="No debugger here"):
            ask_to_debug(task)
    session = debugger._sessions[task.pk] = DebugSession(task.pk, task.worktree)
    runtime.run(session._start_process(["/bin/sleep", "1000"], {}))
    session.state = "running"
    return session


def ask_to_debug(task) -> object:
    Path(task.worktree, "prog.py").write_text("print('x')\n")
    wanted = {"program": "prog.py", "breakpoints": []}
    return runtime.run(agent_tools.call(task.pk, "default", "debug_start", wanted))


def test_the_end_of_the_turn_leaves_the_debugger_of_the_person(task, of_the_person, born) -> None:
    runtime.run(agent_tools.call(task.pk, "default", "debug_stop", {}))
    runtime.run(agent_tools.release(task.pk))
    assert alive(of_the_person._process.pid) and of_the_person.state == "running"
    runtime.run(of_the_person.close())


def test_the_agent_does_not_take_the_debugger_of_the_person(task, of_the_person, born) -> None:
    """Also when it has debugged before, in the same turn."""
    over = agent_tools.workspace(task.pk).debug = DebugSession(task.pk, task.worktree)
    over.state = "ended"
    with pytest.raises(WorkbenchError, match="The user is debugging right now"):
        ask_to_debug(task)
    assert alive(of_the_person._process.pid)
    runtime.run(of_the_person.close())


def test_a_container_is_removed_when_nobody_can_start_it_any_more(task, monkeypatch) -> None:
    """Docker may still be asked for it by a client that lives."""
    seen: list[bool] = []
    session = DebugSession(task.pk, task.worktree)
    session.container = "banco-test-none"

    async def removed(*_arguments, **_options) -> tuple[int, str]:
        seen.append(session._process.returncode is None)
        return 0, ""

    monkeypatch.setattr(debug, "stream", removed)
    runtime.run(session._start_process(["/bin/sleep", "1000"], {}))
    runtime.run(session.close())
    assert seen == [False]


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


class Slow:
    """A debugger that takes long to close, and a page that is closed after it."""

    def __init__(self) -> None:
        self.done, self.closed, self.state = asyncio.Event(), [], "running"
        self.asked = False

    async def close(self) -> None:
        self.asked = True
        await self.done.wait()
        self.closed.append("debugger")

    async def shut(self) -> None:
        self.closed.append("page")


def test_a_second_stop_waits_for_the_first(api, task, monkeypatch) -> None:
    class Endless:
        async def run(self, job, sink) -> str:
            return await asyncio.Event().wait()

    kept: list[int] = []
    monkeypatch.setattr(sessions, "engine_for", lambda kind: Endless())
    monkeypatch.setattr(sessions, "STOP_WAIT", 0.1)
    monkeypatch.setattr(manager, "_keep", kept.append)
    manager.send(task, "go")
    wait_for(lambda: Task.objects.get(pk=task.pk).status == "working" and manager._engines)
    slow, space = Slow(), agent_tools.workspace(task.pk)
    space.debug, space.page = slow, SimpleNamespace(close=slow.shut)
    for _click in range(3):
        answer = api.post(f"/api/tasks/{task.pk}/stop/")
        assert (answer.status_code, answer.json()["detail"][:14]) == (409, "Still stopping")
    runtime.loop.call_soon_threadsafe(slow.done.set)
    settled(task)
    assert slow.closed == ["debugger", "page"] and kept == [task.pk]


def test_a_start_given_up_while_it_waits_does_not_take_the_place(task) -> None:
    """It waits for the debugger before to close, and meanwhile the person starts another."""
    before, of_the_person = Slow(), DebugSession(task.pk, task.worktree)
    debugger._sessions[task.pk] = before
    given_up = debug.new_session(task, ["prog.py"])
    failures: list[Exception] = []

    def start() -> None:
        try:
            debugger.start(task, False, "prog.py", session=given_up)
        except WorkbenchError as error:
            failures.append(error)

    starting = threading.Thread(target=start)
    starting.start()
    wait_for(lambda: before.asked)
    runtime.run(given_up.close())
    debugger._sessions[task.pk] = of_the_person
    runtime.loop.call_soon_threadsafe(before.done.set)
    starting.join(10)
    assert debugger._sessions[task.pk] is of_the_person and "has ended" in str(failures)


def test_a_debugger_that_takes_too_long_to_close_is_said(api, task, monkeypatch) -> None:
    slow = debugger._sessions[task.pk] = Slow()
    monkeypatch.setattr(debug, "CLOSE_WAIT", 0.1)
    answer = api.post(f"/api/tasks/{task.pk}/debug/", {"action": "stop"}, format="json")
    runtime.loop.call_soon_threadsafe(slow.done.set)
    del debugger._sessions[task.pk]
    assert (answer.status_code, answer.json()["detail"][:29]) == (
        409,
        "The debugger is still closing",
    )


def test_a_container_stopped_at_its_birth_is_removed(tmp_path, monkeypatch) -> None:
    """Its client may have asked Docker for it already: ending the client is not enough."""
    go_on, removed = asyncio.Event(), []
    start = asyncio.create_subprocess_exec

    async def slow(*_words, **options) -> asyncio.subprocess.Process:
        process = await start("/bin/sleep", "1000", **options)
        await go_on.wait()
        return process

    monkeypatch.setattr("asyncio.create_subprocess_exec", slow)
    monkeypatch.setattr(shell, "_remove_containers", removed.append)
    command = ["docker", "run", *shell.container_flags(), "none"]
    running = runtime.submit(shell.stream(command, tmp_path, dict(os.environ)))
    runtime.run(asyncio.sleep(0.3))
    running.cancel()
    runtime.loop.call_soon_threadsafe(go_on.set)
    wait_for(lambda: removed, 5)
    assert removed[0].startswith("banco.run=")


def test_a_start_that_is_given_up_leaves_no_job_behind(task) -> None:
    async def forever(*_arguments, **_options) -> None:
        await asyncio.Event().wait()

    async def given_up() -> set[asyncio.Task]:
        session, before = DebugSession(task.pk, task.worktree), asyncio.all_tasks()
        channel = SimpleNamespace(request=forever, initialized=asyncio.Event())
        opening = asyncio.create_task(session._configure(channel, "launch", {}))
        await asyncio.sleep(0.05)
        opening.cancel()
        await asyncio.wait({opening})
        await asyncio.sleep(0)
        return {job for job in asyncio.all_tasks() - before if not job.done()}

    assert runtime.run(given_up()) == set()


def test_a_stop_that_takes_too_long_is_said(api, task, monkeypatch) -> None:
    done = asyncio.Event()

    class Stubborn:
        async def run(self, job, sink) -> str:
            try:
                await asyncio.Event().wait()
            finally:
                await done.wait()
            return ""

    monkeypatch.setattr(sessions, "engine_for", lambda kind: Stubborn())
    monkeypatch.setattr(sessions, "STOP_WAIT", 0.1)
    manager.send(task, "go")
    wait_for(lambda: Task.objects.get(pk=task.pk).status == "working" and manager._engines)
    answer = api.post(f"/api/tasks/{task.pk}/stop/")
    runtime.loop.call_soon_threadsafe(done.set)
    assert (answer.status_code, answer.json()["detail"][:14]) == (409, "Still stopping")
    settled(task)


def test_two_starts_make_the_link_to_the_debugger_together(settings, tmp_path, monkeypatch) -> None:
    settings.BANCO_HOME = tmp_path
    link, make = tmp_path / "debugpy" / "debugpy", Path.symlink_to

    def after_another(path, target) -> None:
        if not link.is_symlink():
            make(link, target)
        make(path, target)

    monkeypatch.setattr(Path, "symlink_to", after_another)
    assert debug.bundled_debugpy() == str(link.parent)
    assert link.resolve() == debug.debugpy_package() and list(link.parent.iterdir()) == [link]


def test_a_port_that_is_not_of_a_debugger_is_said(task) -> None:
    """An HTTP server, for example: the start ends, and the person reads why."""

    async def answer(_reader, writer) -> None:
        writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()

    server = runtime.run(asyncio.start_server(answer, "127.0.0.1", 0))
    port = server.sockets[0].getsockname()[1]
    Project.objects.update(debug_attach=f"127.0.0.1:{port}")
    try:
        with pytest.raises(WorkbenchError, match=f"No debugger listening on 127.0.0.1:{port}"):
            debugger.start(Task.objects.get(pk=task.pk), True)
    finally:
        runtime.loop.call_soon_threadsafe(server.close)
    assert debugger.view(task.pk)["state"] == "ended"


def test_a_port_that_does_not_exist_is_refused(task) -> None:
    Project.objects.update(debug_attach="127.0.0.1:99999")
    with pytest.raises(WorkbenchError, match="Invalid debugger address"):
        debugger.start(Task.objects.get(pk=task.pk), True)
    assert debugger.view(task.pk)["state"] == "ended"
