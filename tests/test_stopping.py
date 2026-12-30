"""A stop that arrives while a program is being born: nothing of it stays."""

import asyncio
import contextlib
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
from workbench.services import agent_tools, debug, django_tools, sessions, shell, toolbox
from workbench.services.debug import DebugSession, NodeSession, debugger
from workbench.services.interpreters import Interpreter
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


def ask_to_debug(task, program: str = "prog.py") -> object:
    Path(task.worktree, "prog.py").write_text("print('x')\n")
    wanted = {"program": program, "breakpoints": []}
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
        self.asked = 0

    def view(self) -> dict[str, str]:
        return {"state": self.state}

    async def close(self) -> None:
        self.asked += 1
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


def test_the_person_may_start_while_the_agent_closes_its_own(task, nobody_answers) -> None:
    own, of_the_person = Slow(), DebugSession(task.pk, task.worktree)
    agent_tools.workspace(task.pk).debug = debugger._sessions[task.pk] = own
    Path(task.worktree, "prog.py").write_text("print('x')\n")
    wanted = {"program": "prog.py", "breakpoints": []}
    asked = runtime.submit(agent_tools.call(task.pk, "default", "debug_start", wanted))
    wait_for(lambda: own.asked)
    of_the_person.state = "running"
    debugger._sessions[task.pk] = of_the_person
    runtime.loop.call_soon_threadsafe(own.done.set)
    wait_for(lambda: asked.done() or debugger._sessions[task.pk] is not of_the_person)
    runtime.run(agent_tools.release(task.pk))
    with pytest.raises(WorkbenchError, match="The user is debugging right now"):
        asked.result(20)
    assert debugger._sessions.pop(task.pk) is of_the_person and of_the_person.state == "running"


def test_the_person_may_start_while_the_agent_prepares_its_own(task, born, monkeypatch) -> None:
    """The agent has seen the place free, and has not taken it yet."""
    of_the_person = DebugSession(task.pk, task.worktree)

    def meanwhile(*words) -> Interpreter:
        runtime.run(debugger._take_place(of_the_person))
        return Interpreter(*words)

    monkeypatch.setattr(debug, "Interpreter", meanwhile)
    with pytest.raises(WorkbenchError, match="The user is debugging right now"):
        ask_to_debug(task)
    assert debugger._sessions[task.pk] is of_the_person
    assert of_the_person.state == "starting" and not of_the_person.given_up
    assert not born


class Together(dict):
    """The sessions of two threads that look for the one before in the same moment."""

    both = threading.Barrier(2)

    def get(self, *words):
        found = super().get(*words)
        with contextlib.suppress(threading.BrokenBarrierError):
            self.both.wait(0.5)
        return found


def in_thread(work, *words, **options) -> tuple[threading.Thread, list[str]]:
    said: list[str] = []

    def run() -> None:
        try:
            work(*words, **options)
        except WorkbenchError as error:
            said.append(str(error))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, said


def test_of_two_starts_together_none_is_lost(
    task, program, nobody_answers, born, monkeypatch
) -> None:
    """Both wait for the debugger before to close. The stop reaches what is left."""
    before = Slow()
    monkeypatch.setattr(debugger, "_sessions", Together({task.pk: before}))
    starts = [in_thread(debugger.start, task, False, program) for _person in range(2)]
    wait_for(lambda: before.asked)
    runtime.loop.call_soon_threadsafe(before.done.set)
    wait_for(lambda: born and any(said for _thread, said in starts), 5)
    debugger.stop(task.pk)
    for thread, said in starts:
        thread.join(20)
        assert not thread.is_alive() and said == ["The debug session has ended."]
    assert not [process.pid for process in born if alive(process.pid)]


def test_a_stop_reaches_the_start_that_waits(task, program, nobody_answers, born) -> None:
    before = debugger._sessions[task.pk] = Slow()
    starting, said = in_thread(debugger.start, task, False, program)
    wait_for(lambda: before.asked)
    stopping, _said = in_thread(debugger.stop, task.pk)
    runtime.run(asyncio.sleep(0.3))
    assert stopping.is_alive()  # It says that all is over only when the one before is too.
    runtime.loop.call_soon_threadsafe(before.done.set)
    stopping.join(20)
    wait_for(lambda: born or not starting.is_alive())
    debugger.stop(task.pk)
    starting.join(20)
    assert not born and said == ["The debug session has ended."]


@pytest.fixture
def removed(monkeypatch) -> list[str]:
    """The containers that the debugger removes."""
    names: list[str] = []

    async def noted(command, *_words, **_options) -> tuple[int, str]:
        names.append(command[-1])
        return 0, ""

    monkeypatch.setattr(debug, "stream", noted)
    return names


def test_the_agent_does_not_remove_the_container_of_the_person(task, removed, monkeypatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name, **_options: f"/bin/{name}")
    own, of_the_person = (DebugSession(task.pk, task.worktree) for _who in range(2))
    for session in (own, of_the_person):
        debug._in_container(task, session, 1)
    agent_tools.workspace(task.pk).debug = own
    debugger._sessions[task.pk] = of_the_person
    of_the_person.state = "running"
    with pytest.raises(WorkbenchError, match="The user is debugging right now"):
        ask_to_debug(task)
    runtime.run(agent_tools.release(task.pk))
    assert removed and of_the_person.container not in removed


@pytest.mark.filterwarnings(
    "error::pytest.PytestUnraisableExceptionWarning", "error::RuntimeWarning"
)
def test_a_start_closed_while_it_prepares_opens_nothing(task, program, born, monkeypatch) -> None:
    session = DebugSession(task.pk, task.worktree)
    port = debug.free_port

    def closed_meanwhile() -> int:
        runtime.run(session.close())
        return port()

    monkeypatch.setattr(debug, "free_port", closed_meanwhile)
    with pytest.raises(WorkbenchError, match="has ended"):
        debugger.start(task, False, program, session=session)
    assert not born and debugger.view(task.pk)["state"] == "ended"


def test_a_close_goes_on_when_who_asked_for_it_leaves(task, monkeypatch) -> None:
    go_on, removed = asyncio.Event(), []

    async def slow(command, *_words, **_options) -> tuple[int, str]:
        await go_on.wait()
        removed.append(command[-1])
        return 0, ""

    monkeypatch.setattr(debug, "stream", slow)
    session = DebugSession(task.pk, task.worktree)
    session.container = "banco-test-none"
    leaves, stays = runtime.submit(session.close()), runtime.submit(session.close())
    runtime.run(asyncio.sleep(0.1))
    leaves.cancel()
    runtime.run(asyncio.sleep(0.1))
    runtime.loop.call_soon_threadsafe(go_on.set)
    stays.result(10)
    assert removed == ["banco-test-none"]


def test_a_container_that_was_not_removed_is_asked_for_again(task, monkeypatch) -> None:
    """Docker may be stuck for a moment. Once it is gone nobody asks any more."""
    asked, answers = [], iter([(1, "no docker"), (0, "")])

    async def once_broken(command, *_words, **_options) -> tuple[int, str]:
        asked.append(command[-1])
        return next(answers)

    monkeypatch.setattr(debug, "stream", once_broken)
    session = DebugSession(task.pk, task.worktree)
    session.container = "banco-test-none"
    for _stop in range(3):
        runtime.run(session.close())
    assert asked == ["banco-test-none"] * 2


def test_without_docker_the_start_says_it_and_the_next_one_works(
    task, program, nobody_answers, born, tmp_path, monkeypatch
) -> None:
    Project.objects.update(interpreter="image:none")
    task = Task.objects.get(pk=task.pk)
    with monkeypatch.context() as patch:
        patch.setenv("PATH", "/nonexistent")
        with pytest.raises(WorkbenchError, match="Docker is not installed"):
            debugger.start(task, False, program)
    assert debugger.view(task.pk)["state"] == "ended" and not born
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\n[ "$1" = run ] && exec sleep 1000\nexit 0\n')
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    starting, said = in_thread(debugger.start, task, False, program)
    [client] = wait_for(lambda: list(born))
    assert debugger.view(task.pk)["state"] == "starting"
    debugger.stop(task.pk)
    starting.join(20)
    assert said == ["The debug session has ended."] and not alive(client.pid)


def test_a_start_closed_before_its_turn_leaves_the_debugger_of_the_person(task, program) -> None:
    """The turn of the agent ended while its start was still on the way."""
    of_the_person = debugger._sessions[task.pk] = Slow()
    late = debug.new_session(task, ["prog.py"])
    runtime.run(late.close())
    with pytest.raises(WorkbenchError, match="has ended"):
        debugger.start(task, False, program, session=late)
    assert debugger._sessions.pop(task.pk) is of_the_person and not of_the_person.asked
    assert late.state == "ended"


@pytest.mark.parametrize("second", ["debug_stop", "debug_start"])
def test_two_requests_of_the_agent_together_lose_nothing(
    task, program, nobody_answers, born, second
) -> None:
    own, wanted = Slow(), {"program": program, "breakpoints": []}
    agent_tools.workspace(task.pk).debug = debugger._sessions[task.pk] = own
    asked = []
    for name in ("debug_start", second):
        words = wanted if name == "debug_start" else {}
        asked.append(runtime.submit(agent_tools.call(task.pk, "default", name, words)))
        wait_for(lambda: own.asked == len(asked))
    own.state = "ended"
    runtime.loop.call_soon_threadsafe(own.done.set)
    wait_for(lambda: born or all(one.done() for one in asked))
    runtime.run(asyncio.sleep(0.5))
    runtime.run(agent_tools.release(task.pk))
    said = [str(one.exception(20) or one.result().text) for one in asked]
    ended = "The debug session has ended."
    assert said == [ended, ended if second == "debug_start" else "Stopped."]
    assert len(born) == (second == "debug_start")
    assert not [process.pid for process in born if alive(process.pid)]


def test_a_refused_start_does_not_hold_the_requests_of_the_agent(task, monkeypatch) -> None:
    answer = {"status": 200, "reason": "OK", "ms": 1, "body": "whole"}
    monkeypatch.setattr(django_tools, "send_request", lambda *_words: answer)
    Project.objects.update(interpreter="image:node:22")
    with pytest.raises(WorkbenchError, match="only on this machine"):
        ask_to_debug(Task.objects.get(pk=task.pk), "node app.js")
    said = runtime.run(agent_tools.http_request(task, "GET", "http://localhost:1/"))
    assert said.text == "GET http://localhost:1/\n200 OK (1 ms)\nwhole"


def test_a_refused_start_does_not_lose_the_debugger_of_the_agent(task, born) -> None:
    """Without a debugger of the agent in sight, the end of the turn would leave it there."""
    session = DebugSession(task.pk, task.worktree)
    runtime.run(session._start_process(["/bin/sleep", "1000"], {}))
    session.state = "running"
    agent_tools.workspace(task.pk).debug = debugger._sessions[task.pk] = session
    Project.objects.update(interpreter="image:node:22")
    with pytest.raises(WorkbenchError, match="only on this machine"):
        ask_to_debug(Task.objects.get(pk=task.pk), "node app.js")
    runtime.run(agent_tools.release(task.pk))
    assert not alive(session._process.pid)


def test_a_command_cut_by_a_null_does_not_close_the_debugger_of_the_agent(task) -> None:
    """Claude Code asks nothing here for a tool that the settings of the user allow."""
    own = agent_tools.workspace(task.pk).debug = debugger._sessions[task.pk] = Slow()
    own.done.set()
    with pytest.raises(WorkbenchError, match="Nothing ran: the command has a null"):
        ask_to_debug(task, "prog.py A\0 B")
    assert agent_tools.workspace(task.pk).debug is own and not own.asked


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


def framed(body: bytes) -> bytes:
    return b"Content-Length: %d\r\n\r\n%s" % (len(body), body)


@contextlib.contextmanager
def listening(said: bytes, then: bytes | None = None) -> Iterator[int]:
    """A program that says always the same, to whoever connects, and no more. Gives its port.

    What it says `then` waits for a request, that is left without its answer.
    """

    async def answer(reader, writer) -> None:
        writer.write(said)
        with contextlib.suppress(ConnectionError):  # Who does not understand it goes away.
            if then is not None:
                await reader.readuntil(b'"threads"')
                writer.write(then)
            await writer.drain()
            writer.write_eof()
            await reader.read()

    server = runtime.run(asyncio.start_server(answer, "127.0.0.1", 0))
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        runtime.loop.call_soon_threadsafe(server.close)


HELLO = framed(b'{"type": "response", "request_seq": 1, "success": true}')
# The names are right, and what they hold is not.
ODD_NUMBER = framed(b'{"type": "response", "request_seq": [1], "success": true}')
ODD_BODY = framed(b'{"type": "event", "event": "stopped", "body": "x"}')


@pytest.mark.parametrize(
    "said",
    [
        b"",
        b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n",
        b"Key: value\r\n\r\n",
        b"x" * 70_000,
        framed(b'{"jsonrpc": "2.0", "id": 1, "result": null}'),
        framed(b"[]"),
        framed(b"[" * 200_000),
        framed(b'{"type": "hello"}'),
        framed(b'{"type": "event"}'),
        framed(b'{"type": "response", "success": true}'),
        framed(b'{"type": "response", "request_seq": 1}'),
        framed(b'{"type": "request", "command": "x"}'),
        framed(b'{"type": "request", "seq": 1}'),
        ODD_NUMBER,
        ODD_BODY,
    ],
    ids=[
        "silent",
        "web",
        "no length",
        "no end",
        "language server",
        "list",
        "deep",
        "unknown",
        "event of no name",
        "response to nothing",
        "response of no outcome",
        "request of no number",
        "request of nothing",
        "odd number",
        "odd body",
    ],
)
def test_a_port_that_is_not_of_a_debugger_is_said(task, said) -> None:
    """An HTTP server, for example: the start ends, and the person reads why."""
    with listening(said) as port:
        Project.objects.update(debug_attach=f"127.0.0.1:{port}")
        with pytest.raises(WorkbenchError, match=f"No debugger listening on 127.0.0.1:{port}"):
            debugger.start(Task.objects.get(pk=task.pk), True)
    assert debugger.view(task.pk)["state"] == "ended"


@pytest.mark.parametrize(
    ("then", "why"),
    [
        (b"", ""),
        (framed(b"{}"), "KeyError: 'type'"),
        (ODD_NUMBER, "TypeError: "),
        (ODD_BODY, "AttributeError: 'str' object has no attribute 'get'"),
    ],
    ids=["nothing", "nonsense", "odd number", "odd body"],
)
def test_a_debugger_that_stops_making_sense_is_over(task, caplog, then, why) -> None:
    """Nobody reads it any more: what waits for it would wait for ever. The log says why."""
    session = DebugSession(task.pk, task.worktree)
    session.state = "running"
    with listening(HELLO, then) as port:
        channel = runtime.run(session._connect("127.0.0.1", port, 0))
        with pytest.raises(WorkbenchError, match="The debug session has ended"):
            runtime.run(channel.request("threads"), 3)
    assert channel.closed and session.state == "ended"
    assert ("stopped making sense" in caplog.text, why in caplog.text) == (bool(why), True)


def test_a_connection_that_breaks_is_over_and_nothing_more(caplog) -> None:
    """It happens whenever a program ends: the log is for what should not happen."""
    lost = []

    async def broken() -> None:
        reader = asyncio.StreamReader()
        reader.set_exception(ConnectionResetError("reset by the program"))
        await debug.Channel(None, None, lost.append)._read(reader)

    runtime.run(broken())
    assert lost[0].closed and not caplog.text


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1:99999",
        "127.0.0.1:\N{SUPERSCRIPT TWO}",
        ":5678",
        "a..b:5678",
        f"{'a' * 64}:5678",
        "a\0b:5678",
    ],
    ids=["high", "not a number", "no host", "empty label", "long label", "null"],
)
def test_an_address_that_cannot_exist_is_refused(task, address) -> None:
    Project.objects.update(debug_attach=address)
    with pytest.raises(WorkbenchError, match="Invalid debugger address"):
        debugger.start(Task.objects.get(pk=task.pk), True)
    assert debugger.view(task.pk)["state"] == "ended"


def test_a_start_that_breaks_does_not_stay_starting(task, program, monkeypatch) -> None:
    """Whatever breaks it. The agent would hear that the person is debugging."""

    def broken() -> int:
        raise LookupError("of Banco, not of the program")

    monkeypatch.setattr(debug, "free_port", broken)
    with pytest.raises(LookupError):
        debugger.start(task, False, program)
    seen = debugger.view(task.pk)
    assert (seen["state"], seen["error"]) == ("ended", "The debugger is not responding.")
