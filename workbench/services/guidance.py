"""Why the code of a project cannot run yet, and what to do about it.

It only explains: nothing is installed, and nobody chooses in the place of who is working. The
words go in the `detail` of an answer, for a dialog and for the windows that show an error as it
is: paragraphs divided by an empty line, and what is to be copied four spaces to the right.
"""

import json
import re
import shlex
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _
from packaging.markers import Marker
from packaging.utils import canonicalize_name

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import interpreters
from workbench.services.interpreters import PYTHONS, Interpreter, NoPython
from workbench.services.requirements import PYPROJECT, WantedPython, declared, wanted_python
from workbench.services.shell import capture, project_env, virtualenv

MARK = "@@banco@@"
# The first line takes the folder of the project away: its own json.py is not the one wanted.
INSTALLED = """
import sys; sys.path[:] = [path for path in sys.path if path]
import json, platform
try:
    from importlib.metadata import distributions
    names = [item.metadata["Name"] or "" for item in distributions()]
except ImportError:
    names = None
print("@@banco@@" + json.dumps({
    "names": names, "python_version": "%d.%d" % sys.version_info[:2],
    "python_full_version": platform.python_version()}))
"""
UNKNOWN = "?"  # there is a Python, and what it is was not asked or not answered
NO_MODULE = re.compile(r"^ModuleNotFoundError: No module named '([\w.]+)'.*$", re.M)


@dataclass(frozen=True)
class Gap:
    """What this machine lacks to run the project."""

    here: str = ""  # its version of Python, empty when there is none
    source: str = ""  # the list of the packages
    missing: tuple[str, ...] = ()
    module: str = ""  # looked for in vain, when no list names it


def start_line(task: Task, config: dict[str, str]) -> str:
    """The line that the terminal runs, unless it can only end in an error of Python."""
    if config.get("type") != "shell":
        check(task, Interpreter(task, config.get("interpreter", "")))
    return interpreters.run_line(task, config)


def check(task: Task, place: Interpreter) -> None:
    """Refuse to start where what the project needs is known to be missing.

    A project with an environment of its own, or in a container, starts as it is.
    """
    if place.is_container or virtualenv(task.project.path):
        return
    gap = _gap(task, place)
    if not gap.here:
        raise WorkbenchError(_explain(task, gap))
    if gap.missing:
        aside = _(
            "If the program does not need them, start it with a configuration of type Command."
        )
        raise WorkbenchError(_explain(task, gap, aside))


def ask(task: Task, arguments: list[str], timeout: float = 120) -> Any:
    """What the project's Python answers in its marked line, or why it does not."""
    place = Interpreter(task)
    env = project_env(task.project.path, task.worktree)
    try:
        command = place.wrap([place.python(), *arguments])
    except NoPython as error:
        raise WorkbenchError(_explain(task, Gap())) from error
    result = capture(command, task.worktree, env=env, timeout=timeout)
    if answer := _marked(result.stdout):
        return json.loads(answer)
    detail = (result.stderr or result.stdout).strip()[-2000:]
    raise WorkbenchError(
        _for_module(task, place, detail) or detail or _("The program ended without an answer.")
    )


def _marked(output: str) -> str:
    line = next((row for row in output.splitlines() if row.startswith(MARK)), "")
    return line.removeprefix(MARK)


def _for_module(task: Task, place: Interpreter, detail: str) -> str:
    """The explanation for a module that is not there, and the line that says so."""
    errors = list(NO_MODULE.finditer(detail))
    if place.is_container or not errors:
        return ""
    module = errors[-1][1]
    gap = _gap(task, place, module)
    root, name = Path(task.worktree), module.partition(".")[0]
    places = [root / folder / end for folder in ("", "src") for end in (name, f"{name}.py")]
    if not gap.missing and any(place.exists() for place in places):  # an error of the project
        return ""
    return f"{_explain(task, gap)}\n\n{errors[-1][0]}"


def _gap(task: Task, place: Interpreter, module: str = "") -> Gap:
    """What is missing. A Python that does not tell what it has is taken to have everything."""
    try:
        python = place.python()
    except NoPython:
        return Gap()
    listed = declared(Path(task.worktree).resolve())
    if not listed.packages and not module:  # nothing to look for
        return Gap(UNKNOWN)
    env = project_env(task.project.path, task.worktree)
    answer = _marked(capture([python, "-c", INSTALLED], task.worktree, env=env).stdout)
    here = json.loads(answer) if answer else {"names": None, "python_version": UNKNOWN}
    if (found := here.pop("names")) is None:
        return Gap(here["python_version"], listed.source, module=module)
    names = {canonicalize_name(name) for name in found}
    missing = [
        package.asked
        for package in listed.packages
        if package.name not in names and _applies(package.marker, here)
    ]
    return Gap(here["python_version"], listed.source, tuple(missing), module)


def _applies(marker: Marker | None, here: dict[str, str]) -> bool:
    return marker is None or marker.evaluate({**here, "extra": ""})


def _explain(task: Task, gap: Gap, aside: str = "") -> str:
    root = Path(task.worktree).resolve()
    own = virtualenv(task.project.path)
    images = "" if own else _docker(task, root)
    parts = [_what(gap, own), images, *_environment(task, root, gap, bool(images)), aside]
    if len(gap.missing) > 1:
        parts += [_("Missing packages:"), _to_copy(gap.missing)]
    return "\n\n".join(filter(None, parts))


def _to_copy(lines: tuple[str, ...] | list[str]) -> str:
    return "\n".join(f"    {line}" for line in lines)


def _what(gap: Gap, own: Path | None) -> str:
    if not gap.here:
        return _("There is no Python on this machine.")
    if own:
        texts = (
            _("The project's environment does not have the module {module}."),
            _("The project's environment does not have {first}, which the project asks for."),
            _(
                "The project's environment does not have {count} of its packages, listed at the "
                "end."
            ),
        )
    else:
        texts = (
            _("Python {version} on this machine does not have the module {module}."),
            _(
                "Python {version} on this machine does not have {first}, which the project "
                "asks for."
            ),
            _(
                "Python {version} on this machine does not have {count} packages of the project, "
                "listed at the end."
            ),
        )
    count = len(gap.missing)
    first = gap.missing[0] if gap.missing else ""
    text = texts[min(count, 2)]
    return text.format(version=gap.here, module=gap.module, first=first, count=count)


def _docker(task: Task, root: Path) -> str:
    files = interpreters.compose_files(str(root))
    if len(files) > 1:
        return interpreters.which_file(files)
    if not files:
        return ""
    env = project_env(task.project.path, task.worktree)
    if services := interpreters.services(str(root), files[0], env):
        text = _(
            "With Docker: the project has {file}. In the project settings, under Interpreter, "
            "choose where it runs: {services}."
        )
    else:
        text = _(
            "With Docker: the project has {file}, but Docker does not tell its services: check "
            "that it is installed."
        )
    return text.format(file=files[0], services=", ".join(services))


def _environment(task: Task, root: Path, gap: Gap, docker: bool) -> Iterator[str]:
    """The environment to make, or the one to complete, and the commands for it."""
    own = virtualenv(task.project.path)
    if own and not gap.missing:  # to install the list again would change nothing
        yield _("Install there the package that it comes from.")
        return
    if own:
        first, pip = [], _pip(own)
        yield _("Install them there, from a terminal:")
    else:
        env = project_env(task.project.path, task.worktree)
        wanted = wanted_python(root, gap.here, _dockerfiles(root, env))
        python = _python(wanted, gap.here, env["PATH"])
        first, pip = [f"{python} -m venv .venv"], ".venv/bin/pip install"
        yield _version(wanted, gap.here, env["PATH"])
        yield (
            _("Without Docker: create the project's environment, from a terminal:")
            if docker
            else _("Create the project's environment, from a terminal:")
        )
    steps = _install(root, gap.source, first, pip)
    yield _to_copy([f"cd {shlex.quote(task.project.path)}", *steps])
    if not gap.source:
        yield _("Then install there the packages it needs: Banco finds no list of them.")


def _pip(own: Path) -> str:
    """The command that installs in an environment: one made by uv has no pip."""
    if (own / "bin/pip").exists():
        return f"{own.name}/bin/pip install"
    return f"uv pip install --python {own.name}"


def _install(root: Path, source: str, first: list[str], pip: str) -> list[str]:
    """The tools that keep a lock file make the environment too, and it must be in the project."""
    if (root / "uv.lock").is_file():
        return ["uv sync"]
    if (root / "poetry.lock").is_file():
        return ["POETRY_VIRTUALENVS_IN_PROJECT=true poetry install"]
    if not source:
        return first
    what = "-e ." if source == PYPROJECT else f"-r {source}"
    return [*first, f"{pip} {what}"]


def _python(wanted: WantedPython, here: str, path: str) -> str:
    if wanted.version not in {"", here}:
        return f"python{wanted.version}"
    return next((name for name in PYTHONS if shutil.which(name, path=path)), PYTHONS[-1])


def _version(wanted: WantedPython, here: str, path: str) -> str:
    if not wanted.source or wanted.version == here:
        return ""
    if not wanted.version:
        text = _(
            "{source} does not say which version of Python the project uses: check it before you "
            "create the environment."
        )
    elif shutil.which(f"python{wanted.version}", path=path):
        text = _("The project asks for Python {version} ({source}).")
    else:
        text = _(
            "The project asks for Python {version} ({source}), which is not on this machine: "
            "install it first."
        )
    return text.format(version=wanted.version, source=wanted.source)


def _dockerfiles(root: Path, env: dict[str, str]) -> Iterator[tuple[str, str]]:
    """The file at the root, then those of the Compose services. Compose only reads its text."""
    if (root / "Dockerfile").is_file():
        yield "Dockerfile", ""
    name = interpreters.compose_file(str(root))
    if not name or not shutil.which("docker", path=env["PATH"]):
        return
    command = ["docker", "compose", "-f", name, "config", "--format", "json"]
    result = capture([*command, "--no-env-resolution", "--no-interpolate"], root, env=env)
    services = json.loads(result.stdout).get("services", {}) if not result.returncode else {}
    for service in services.values():
        if build := service.get("build"):
            path = Path(build["context"], build.get("dockerfile", "Dockerfile")).resolve()
            if path.is_file() and path.is_relative_to(root):
                yield str(path.relative_to(root)), build.get("target", "")
