"""Project checks: detection, execution, and whether a result still matches the code."""

import asyncio
import contextlib
import json
import re
import time
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from weakref import WeakKeyDictionary

from django.conf import settings
from django.db import transaction
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import CheckRun, Project, Task
from workbench.services import git
from workbench.services.interpreters import Interpreter
from workbench.services.runtime import hub, in_thread, runtime
from workbench.services.shell import project_env, stream

ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


class Busy(WorkbenchError):
    """The task is taken, by its agent or by checks that are already running."""


def detect(root: str) -> list[str]:
    """Commands that match the tools this project already uses."""
    folder = Path(root)
    found: list[str] = []

    def text(*names: str) -> str:
        return "\n".join(
            (folder / name).read_text(errors="replace")
            for name in names
            if (folder / name).is_file()
        )

    try:
        tools = tomllib.loads(text("pyproject.toml")).get("tool", {})
    except tomllib.TOMLDecodeError:
        tools = {}
    requirements = [path.name for path in folder.glob("requirements*.txt")]
    declared = text("pyproject.toml", "setup.cfg", *requirements).lower()
    if "ruff" in tools or (folder / "ruff.toml").exists():
        found.append("ruff check .")
    if "mypy" in tools or (folder / "mypy.ini").exists():
        found.append("mypy .")
    if (folder / "manage.py").exists():
        found.append("python manage.py makemigrations --check --dry-run")
    if "pytest" in tools or (folder / "pytest.ini").exists() or "pytest" in declared:
        found.append("python -m pytest -q")
    elif (folder / "manage.py").exists():
        found.append("python manage.py test")
    if (folder / "package.json").exists():
        try:
            scripts = json.loads(text("package.json")).get("scripts", {})
        except json.JSONDecodeError:
            scripts = {}
        for name in ("lint", "typecheck", "test", "build"):
            if name in scripts and "no test specified" not in scripts[name]:
                found.append(f"CI=1 npm run --silent {name}")
    if (folder / "pom.xml").exists():
        found.append("./mvnw -q test" if (folder / "mvnw").exists() else "mvn -q test")
    elif (folder / "gradlew").exists():
        found.append("./gradlew test")
    return found


def detect_run_configs(root: str) -> list[dict[str, str]]:
    folder = Path(root)
    found = []

    def add(name: str, kind: str, command: str) -> None:
        found.append({"name": name, "type": kind, "command": command, "interpreter": ""})

    if (folder / "manage.py").exists():
        add(_("Django server"), "python", "manage.py runserver --noreload 0.0.0.0:8000")
    if list(folder.glob("*.py")) or (folder / "pyproject.toml").exists():
        add("Test", "python", "-m pytest -q")
    if (folder / "package.json").exists():
        try:
            scripts = json.loads((folder / "package.json").read_text()).get("scripts", {})
        except ValueError:
            scripts = {}
        for name in ("dev", "start"):
            if name in scripts:
                add(f"npm {name}", "shell", f"npm run {name}")
    if (folder / "pom.xml").exists():
        maven = "./mvnw" if (folder / "mvnw").exists() else "mvn"
        spring = "spring-boot" in (folder / "pom.xml").read_text(errors="replace")
        add("Java", "shell", f"{maven} {'spring-boot:run' if spring else 'compile exec:java'}")
    elif (folder / "gradlew").exists():
        add("Java", "shell", "./gradlew run")
    return found


def place_command(task: Task, command: str) -> list[str]:
    return Interpreter(task).shell(command)


# Which task each run is for. A new one may start while the last takes its snapshot: two for a task.
_working: WeakKeyDictionary[Any, int] = WeakKeyDictionary()
# Those that the end of a turn is about to start, in a thread: it reads the copy until its end.
_starting: WeakKeyDictionary[Any, int] = WeakKeyDictionary()
# The tasks that are going away, once for each window that asked: none of their checks begins.
_leaving: list[int] = []


def start(task: Task) -> None:
    commands = task.project.checks
    if not commands:
        raise WorkbenchError(_("The project has no checks: add them in the settings."))
    with transaction.atomic():
        locked = Task.objects.select_for_update().get(pk=task.pk)
        if locked.is_busy or locked.check_runs.filter(status=CheckRun.Status.RUNNING).exists():
            raise Busy(_("The task is already running."))
        locked.check_runs.all().delete()
        runs = [
            CheckRun.objects.create(task=locked, position=position, command=command)
            for position, command in enumerate(commands)
        ]
    hub.task_changed(task.pk)
    runtime.spawn(_execute(task, task.project, [run.pk for run in runs]))


@contextlib.contextmanager
def ended(task_id: int) -> Iterator[None]:
    """End the checks of a task that goes away, and let none begin meanwhile."""

    def of_it(works: WeakKeyDictionary[Any, int]) -> list[Any]:
        return [work for work, of in works.items() if of == task_id]

    async def end() -> None:
        await asyncio.gather(*of_it(_starting), return_exceptions=True)
        if task_id not in _leaving:  # It took too long, and who asked was told that the task stays.
            return
        for work in (works := of_it(_working)):
            if not work.cancelling():  # Again it would stop what is ending the command.
                work.cancel()
        await asyncio.gather(*works, return_exceptions=True)

    _leaving.append(task_id)
    try:
        try:
            runtime.run(end())
        except TimeoutError as error:
            raise WorkbenchError(
                _("Still stopping: what the agent started takes long to end. Try again soon.")
            ) from error
        yield
    finally:
        _leaving.remove(task_id)


async def run_after_turn(task_id: int) -> None:
    """Run the checks when the agent changed something and the project wants it."""

    def begin(pk: int) -> None:
        task = Task.objects.select_related("project", "lead").get(pk=pk)
        if pk in _leaving:
            return
        tree = git.snapshot(task)
        if not (task.project.auto_checks and task.project.checks) or tree == git.head(task)[1]:
            return
        if summary(task, tree)["state"] != "passed":
            # A new message or a click may have come first: a new turn runs them at its end.
            with contextlib.suppress(Busy):
                start(task)

    companions = in_thread(lambda: list(Task.objects.filter(lead=task_id).values_list("pk")))
    for pk in [task_id, *(row[0] for row in await companions())]:
        # Deleted meanwhile: nothing to check, and the turn went well.
        with contextlib.suppress(Task.DoesNotExist):
            work = asyncio.ensure_future(in_thread(begin)(pk))
            _starting[work] = pk
            await asyncio.shield(work)


async def _execute(task: Task, project: Project, run_ids: list[int]) -> None:
    """Run the checks one after the other. Those that do not reach the end leave no result."""
    _working[asyncio.current_task()] = task.pk
    try:
        if task.pk not in _leaving:
            await _run_all(task, project, run_ids)
    finally:
        await in_thread(CheckRun.objects.filter(pk__in=run_ids, tree="").delete)()
        hub.task_changed(task.pk)


async def _run_all(task: Task, project: Project, run_ids: list[int]) -> None:
    env = project_env(project.path, task.worktree, {"PYTHONUNBUFFERED": "1", "NO_COLOR": "1"})
    save = in_thread(lambda pk, **values: CheckRun.objects.filter(pk=pk).update(**values))
    commands = await in_thread(
        lambda: dict(CheckRun.objects.filter(pk__in=run_ids).values_list("pk", "command"))
    )()
    for pk in run_ids:
        started = time.monotonic()
        try:
            command = await in_thread(place_command)(task, commands[pk])
            code, output = await stream(
                command, task.worktree, env, timeout=settings.BANCO_CHECK_TIMEOUT
            )
        except (OSError, WorkbenchError) as error:
            code, output = 126, str(error)
        await save(
            pk,
            exit_code=code,
            output=ANSI.sub("", output)[-60_000:],
            status=CheckRun.Status.PASSED if code == 0 else CheckRun.Status.FAILED,
            seconds=round(time.monotonic() - started, 2),
        )
        hub.task_changed(task.pk)
    # The snapshot comes last, so files that the checks themselves write do not void the result.
    try:
        tree = await in_thread(git.snapshot)(task)
    except git.Unreadable as refusal:
        # What they looked at cannot be told: the result stays, failed, with the reason.
        tree = await in_thread(git.snapshot)(task, looking=True)
        said = f"{ANSI.sub('', output)[-60_000:]}\n{refusal}"
        await save(pk, status=CheckRun.Status.FAILED, exit_code=126, output=said)
    await in_thread(CheckRun.objects.filter(pk__in=run_ids).update)(tree=tree)
    hub.task_changed(task.pk)


def summary(task: Task, tree: str) -> dict[str, Any]:
    runs = list(task.check_runs.all())
    failed = sum(run.status == CheckRun.Status.FAILED for run in runs)
    if not task.project.checks:
        state = "none"
    elif not runs:
        state = "missing"
    elif any(run.status == CheckRun.Status.RUNNING or not run.tree for run in runs):
        state = "running"
    elif any(run.tree != tree for run in runs):
        state = "stale"
    else:
        state = "failed" if failed else "passed"
    return {"state": state, "failed": failed, "total": len(runs)}


def failure_prompt(run: CheckRun) -> str:
    return (
        f"This check fails:\n\n$ {run.command}\n(exit code {run.exit_code})\n\n"
        f"{run.output[-8000:]}\n\nFind the root cause and fix it in the code. Do not weaken, skip "
        "or delete the check to make it pass."
    )
