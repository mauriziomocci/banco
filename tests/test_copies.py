"""What a task runs is the code of its own copy, and it ends with the task."""

import asyncio
import contextlib
import os
import shutil
import time
import venv
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Timer

import pytest

from tests.conftest import reply, wait_for
from tests.test_openai_engine import call, sequence
from tests.test_review import check, detail
from tests.test_sessions import settled
from workbench.errors import WorkbenchError
from workbench.models import Approval, Task
from workbench.services import checks, git
from workbench.services.engines.claude import ClaudeEngine
from workbench.services.runtime import runtime
from workbench.services.sessions import TaskSink, manager
from workbench.services.shell import capture, end, project_env
from workbench.services.terminal import terminals

pytestmark = pytest.mark.django_db(transaction=True)
# The one that setuptools writes, without what it does for namespaces.
FINDER = """\
from __future__ import annotations
import sys
from importlib.machinery import PathFinder
MAPPING: dict[str, str] = {mapping!r}
class _EditableFinder:
    @classmethod
    def find_spec(cls, fullname, _path=None, _target=None):
        parent = MAPPING.get(fullname)
        return PathFinder.find_spec(fullname, [parent.rpartition("/")[0]]) if parent else None
def install():
    sys.meta_path.append(_EditableFinder)
"""
WHERE = 'python -c "import wares; print(wares.WHERE)"'


def by_path(packages: Path, source: Path) -> None:
    """As uv, Hatch and Poetry do, and setuptools when the code is in a folder of its own."""
    (packages / "_editable_impl_wares.pth").write_text(str(source))


def by_finder(packages: Path, source: Path) -> None:
    """As setuptools does when the code is next to pyproject.toml."""
    name = "__editable___wares_1_0_finder"
    (packages / f"{name}.py").write_text(FINDER.format(mapping={"wares": str(source / "wares")}))
    (packages / "__editable__.wares-1.0.pth").write_text(f"import {name}; {name}.install()")


def put(root: Path, folder: str, where: str) -> None:
    (root / folder / "wares").mkdir(parents=True)
    (root / folder / "wares" / "__init__.py").write_text(f"WHERE = {where!r}\n")


@pytest.fixture(scope="module")
def virtualenv(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("bare") / ".venv"
    venv.create(folder, symlinks=True)
    return folder


@pytest.fixture
def installed(repo, task, virtualenv) -> Callable[..., Path]:
    """The project installed to be edited, with its code in a folder that the copy has too."""

    def install(how: Callable[[Path, Path], None] = by_path, folder: str = "src") -> Path:
        shutil.copytree(virtualenv, repo / ".venv", symlinks=True)
        (packages,) = (repo / ".venv").glob("lib/python3*/site-packages")
        how(packages, repo / folder)
        put(repo, folder, "project")
        put(Path(task.worktree), folder, "copy")
        return packages

    return install


def imported(env: dict[str, str], cwd: Path) -> str:
    return capture(["/bin/sh", "-c", WHERE], str(cwd), env=env).stdout.strip()


@pytest.mark.parametrize(
    ("how", "folder"), [(by_path, "src"), (by_path, "."), (by_finder, "."), (by_finder, "lib")]
)
def test_a_command_imports_the_code_of_the_copy(repo, task, installed, tmp_path, how, folder):
    installed(how, folder)
    # From another folder too: the one of a command is often not the first of the project.
    assert imported(project_env(str(repo), task.worktree), tmp_path) == "copy"
    assert imported(project_env(str(repo), str(repo)), tmp_path) == "project"


def test_only_the_code_of_the_project_moves(repo, task, installed, monkeypatch, tmp_path):
    packages = installed()
    (tmp_path / "library").mkdir()
    lines = [str(tmp_path / "library"), str(repo / "gone"), "# note", "", "import sys"]
    (packages / "more.pth").write_text("\n".join(lines))
    for name, mapping in (("broken", "{(}"), ("computed", "{'a': found()}")):
        (packages / f"__editable___{name}_finder.py").write_text(f"MAPPING: dict = {mapping}\n")
    # The copy may have a virtualenv too: its packages are not for the Python of the project.
    Path(task.worktree, packages.relative_to(repo)).mkdir(parents=True)
    places = {name: str(repo / "src" / name) for name in ("one", "two")}
    (packages / "__editable___other_finder.py").write_text(f"MAPPING: dict = {places!r}\n")
    monkeypatch.setenv("PYTHONPATH", "/mine")
    env = project_env(str(repo), task.worktree)
    assert env["PYTHONPATH"].split(":") == [str(Path(task.worktree, "src")), "/mine"]
    assert project_env(str(repo), str(repo))["PYTHONPATH"] == "/mine"


def test_a_green_check_has_tried_the_copy(api, task, installed) -> None:
    installed()
    task.project.checks = ["python -c \"import wares; assert wares.WHERE == 'copy'\""]
    task.project.save()
    assert check(api, task)["gate"]["checks"]["state"] == "passed"


def test_claude_code_runs_the_copy(task, installed) -> None:
    installed()
    Task.objects.filter(pk=task.pk).update(queue=["x"])
    options = ClaudeEngine()._options(
        manager._next_job(task.pk), TaskSink(task.pk, {}), "", deque()
    )
    assert imported(options.env, Path("/")) == "copy"


def test_the_agent_of_banco_runs_the_copy(api, task, local, endpoint, installed) -> None:
    installed()
    Task.objects.filter(pk=task.pk).update(provider=local)
    endpoint.script = sequence(reply("", call("run_command", command=WHERE)), reply("ok"))
    task.refresh_from_db()
    manager.send(task, "go")
    approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
    api.post(f"/api/approvals/{approval.pk}/", {"allow": True}, format="json")
    settled(task)
    assert endpoint.requests[-1]["messages"][-1]["content"] == "Exit code 0\ncopy\n"


def test_the_terminal_opens_on_the_copy(repo, task, installed, monkeypatch) -> None:
    installed()
    monkeypatch.setenv("SHELL", "/bin/sh")
    place = (task.pk, "one", task.worktree, str(repo), "")
    shell = runtime.run(terminals.open(*place))
    runtime.run(shell.write(f"cd / && {WHERE} | tr a-z A-Z\n".encode()))
    wait_for(lambda: b"COPY" in shell.buffer or b"PROJECT" in shell.buffer)
    assert b"COPY" in shell.buffer
    terminals.close(task.pk)


@pytest.mark.parametrize(
    ("program", "source"),
    [
        ({"command": "run.py"}, "import wares; print('from', wares.WHERE)"),
        (
            {"command": "node run.js", "type": "shell"},
            f"const {{ execSync }} = require('child_process');\n"
            f"console.log('from', execSync({WHERE!r}).toString());",
        ),
    ],
)
def test_the_debugger_runs_the_copy(api, task, installed, program, source) -> None:
    if "type" in program and not shutil.which("node"):
        pytest.skip("Node is not installed")
    installed()
    Path(task.worktree, program["command"].split()[-1]).write_text(source)
    url = f"/api/tasks/{task.pk}/debug/"
    started = api.post(url, {"action": "launch", **program}, "json")
    assert started.status_code == 200, started.json()
    ended = wait_for(lambda: (view := api.get(url).json())["state"] == "ended" and view, 45)
    assert "from copy" in ended["output"]


@pytest.fixture
def leaving(api, task, monkeypatch) -> Callable[..., int]:
    """Delete the task, and do something in the moment in which its folder goes away."""

    def delete(meanwhile: Callable[[], None], error: Exception | None = None) -> int:
        remove = git.remove_worktree

        def slow(asked: Task) -> None:
            meanwhile()
            time.sleep(0.5)  # enough for a program to begin
            if error:
                raise error
            remove(asked)

        monkeypatch.setattr("workbench.views.git.remove_worktree", slow)
        return api.delete(f"/api/tasks/{task.pk}/").status_code

    return delete


@pytest.fixture
def begun(task, tmp_path) -> Path:
    """Written by the check of the project when it begins."""
    task.project.checks = [f"echo $$ > {tmp_path}/begun; sleep 60"]
    task.project.auto_checks = True
    task.project.save()
    Path(task.worktree, "a.txt").write_text("changed\n")
    return tmp_path / "begun"


def test_no_checks_begin_while_the_task_goes_away(api, task, leaving, begun, caplog) -> None:
    """A click on «Run» from another window."""
    ran = []
    url = f"/api/tasks/{task.pk}/checks/run/"
    assert leaving(lambda: ran.append(api.post(url).status_code)) == 204
    assert ran == [200] and not begun.exists() and not caplog.records


def test_the_checks_of_a_companion_do_not_begin_while_it_goes_away(
    task, make_task, leaving, begun, monkeypatch, caplog
) -> None:
    """The turn is of the lead: nobody stops it when the companion is deleted."""
    snapshot, looked = git.snapshot, []
    monkeypatch.setattr(checks.git, "snapshot", lambda of: looked.append(of.pk) or snapshot(of))
    lead = make_task(title="Lead")
    Task.objects.filter(pk=task.pk).update(lead=lead)
    turn = lambda: runtime.run(checks.run_after_turn(lead.pk))  # noqa: E731
    assert leaving(turn) == 204
    assert looked == [lead.pk]  # git would fail in a folder that goes away, and the turn with it
    assert not begun.exists() and not caplog.records


def test_a_companion_deleted_meanwhile_does_not_fail_the_turn(task, make_task, monkeypatch):
    lead = make_task(title="Lead")
    Task.objects.filter(pk=task.pk).update(lead=lead)
    snapshot = git.snapshot

    def then_delete(asked: Task) -> str:
        Task.objects.filter(pk=task.pk).delete()
        return snapshot(asked)

    monkeypatch.setattr(checks.git, "snapshot", then_delete)
    runtime.run(checks.run_after_turn(lead.pk))


def test_a_task_that_could_not_be_deleted_can_run_its_checks_again(api, task, leaving, begun):
    task.project.checks = ["true", *task.project.checks]
    task.project.save()
    api.post(f"/api/tasks/{task.pk}/checks/run/")
    wait_for(begun.exists)
    assert leaving(lambda: None, WorkbenchError("The folder is in use.")) == 409
    # Also the first, that had passed: without the end it says nothing of the code.
    assert detail(api, task)["gate"]["checks"]["state"] == "missing"
    begun.unlink()
    assert api.post(f"/api/tasks/{task.pk}/checks/run/").status_code == 200
    wait_for(begun.exists)


def test_a_companion_deleted_while_it_is_read_does_not_fail_the_turn(
    api, task, make_task, begun, monkeypatch
) -> None:
    lead = make_task(title="Lead")
    Task.objects.filter(pk=task.pk).update(lead=lead)
    snapshot, entered, may_go = git.snapshot, Event(), Event()

    def held(asked: Task) -> str:
        if asked.pk == task.pk:
            entered.set()
            may_go.wait(20)
        return snapshot(asked)

    monkeypatch.setattr(checks.git, "snapshot", held)
    turn = runtime.submit(checks.run_after_turn(lead.pk))
    assert entered.wait(20)
    Timer(0.5, may_go.set).start()
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    turn.result(20)
    assert not begun.exists()


def test_the_folder_goes_after_the_last_who_reads_it(api, task, begun, monkeypatch) -> None:
    """Deleting stops the turn, and not the thread that was about to start the checks."""
    snapshot, remove, order = git.snapshot, git.remove_worktree, []
    entered, removed = Event(), Event()

    def slow(asked: Task) -> str:
        entered.set()
        removed.wait(3)  # who deletes has the time to be the first
        order.append("read")
        return snapshot(asked)

    def noted(asked: Task) -> None:
        order.append("removed")
        removed.set()
        remove(asked)

    monkeypatch.setattr(checks.git, "snapshot", slow)
    monkeypatch.setattr("workbench.views.git.remove_worktree", noted)
    turn = runtime.submit(checks.run_after_turn(task.pk))
    assert entered.wait(20)
    turn.cancel()
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    assert order == ["read", "removed"] and not begun.exists()


def test_checks_without_a_last_reading_do_not_stay_at_work(api, task, monkeypatch) -> None:
    def broken(_task: Task) -> str:
        raise WorkbenchError("The folder is in use.")

    task.project.checks = ["true"]
    task.project.save()
    monkeypatch.setattr(checks.git, "snapshot", broken)
    told = []
    monkeypatch.setattr(checks.hub, "task_changed", told.append)
    checks.start(task)
    wait_for(lambda: not task.check_runs.exists())
    # The start, the result, and that it is gone: the page reads again only when it is told.
    wait_for(lambda: told == [task.pk] * 3, 5)


def test_a_deletion_that_gave_up_does_not_cut_the_checks_of_a_task_that_stays(
    task, begun, monkeypatch
) -> None:
    snapshot, entered, may_go = git.snapshot, Event(), Event()

    def held(asked: Task) -> str:
        entered.set()
        may_go.wait(20)
        return snapshot(asked)

    monkeypatch.setattr(checks.git, "snapshot", held)
    turn = runtime.submit(checks.run_after_turn(task.pk))
    assert entered.wait(20)
    with monkeypatch.context() as hurry:
        hurry.setattr(checks.runtime, "run", lambda work: runtime.submit(work).result(0.2))
        with pytest.raises(WorkbenchError, match="Still stopping"), checks.ended(task.pk):
            pass
    may_go.set()
    turn.result(20)
    wait_for(begun.exists)
    time.sleep(0.5)
    assert task.check_runs.filter(status="running").exists()


def test_who_deletes_a_task_for_the_second_time_waits_too(task, monkeypatch) -> None:
    """Two windows, or one that tries again: the folder never goes before the program."""
    begins, ending, over = Event(), Event(), Event()

    async def program(*_line, **_options) -> tuple[int, str]:
        begins.set()
        try:
            await asyncio.sleep(60)
        finally:
            ending.set()
            await asyncio.sleep(1)
            over.set()
        return 0, ""

    monkeypatch.setattr(checks, "stream", program)
    task.project.checks = ["x"]
    checks.start(task)
    assert begins.wait(20)

    def delete() -> bool:
        with checks.ended(task.pk):
            return over.is_set()

    with ThreadPoolExecutor(2) as windows:
        first = windows.submit(delete)
        assert ending.wait(20)
        assert delete() and first.result(20)


def test_the_second_window_that_fails_does_not_let_checks_begin(task, begun) -> None:
    with checks.ended(task.pk):
        with contextlib.suppress(WorkbenchError), checks.ended(task.pk):
            raise WorkbenchError("The folder is in use.")
        checks.start(task)
        time.sleep(0.5)
        assert not begun.exists()
        # The task may stay: a row that nobody runs would be taken for one at work.
        assert not task.check_runs.exists()


def test_checks_that_take_too_long_to_end_are_told(task, monkeypatch) -> None:
    def late(work, *wait) -> None:
        work.close()
        raise TimeoutError

    monkeypatch.setattr(checks.runtime, "run", late)
    with pytest.raises(WorkbenchError, match="Still stopping"), checks.ended(task.pk):
        pass


def test_the_checks_end_with_their_task(api, make_task, tmp_path, monkeypatch, caplog) -> None:
    def slow(process) -> None:
        time.sleep(1)
        end(process)

    gone, other = make_task(), make_task(title="Another")
    gone.project.checks = [f"echo $$ > {tmp_path}/$(basename $PWD); sleep 60"]
    gone.project.save()
    pids = {}
    for task in (gone, other):
        api.post(f"/api/tasks/{task.pk}/checks/run/")
        written = tmp_path / Path(task.worktree).name
        pids[task.pk] = int(wait_for(lambda file=written: file.is_file() and file.read_text()))
    assert api.delete(f"/api/tasks/{gone.pk}/").status_code == 204
    with pytest.raises(ProcessLookupError):
        os.kill(pids[gone.pk], 0)
    os.kill(pids[other.pk], 0)
    assert detail(api, other)["gate"]["checks"]["state"] == "running"
    # Also when they take their time: the folder goes only after them.
    monkeypatch.setattr("workbench.services.shell.end", slow)
    with checks.ended(other.pk):
        pass
    with pytest.raises(ProcessLookupError):
        os.kill(pids[other.pk], 0)
    assert not caplog.records
