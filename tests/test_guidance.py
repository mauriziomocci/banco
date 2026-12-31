"""A project that cannot run yet: Banco says what is missing instead of the error of Python."""

import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from django.utils.translation import gettext, override

from tests.test_requirements import write
from workbench.errors import WorkbenchError
from workbench.services import databases, django_tools, guidance, interpreters, migrations, queues
from workbench.services.debug import debugger

pytestmark = pytest.mark.django_db(transaction=True)
HERE = f"{sys.version_info[0]}.{sys.version_info[1]}"
MANAGE = """\
import os, sys
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "site_settings")
import nowhere_to_be_found
"""
PYTHON = {"type": "python", "command": "manage.py runserver"}
COMPOSE = "services:\n  web:\n    image: x\n"
FAKE_DOCKER = """\
#!/bin/sh
case "$*" in
  *--services*) printf 'web\\nworker\\n' ;;
  *--no-interpolate*) printf '%s' '{"services": {"web": {"build": {"context": "'"$PWD"'",
    "dockerfile": "docker/Dockerfile"}}, "worker": {"image": "x"}}}' ;;
esac
"""


@pytest.fixture(scope="module")
def bare(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A real Python without packages. Never the one of the system."""
    folder = tmp_path_factory.mktemp("python") / "bare"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", folder], check=True)
    return folder


@pytest.fixture
def machine(bare: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A machine with git and that Python."""
    programs = tmp_path / "bin"
    programs.mkdir()
    for name in ("git", "sh"):
        (programs / name).symlink_to(shutil.which(name) or "")
    launcher = programs / "python"
    launcher.write_text(f'#!/bin/sh\nexec {bare}/bin/python "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("PATH", str(programs))
    return programs


@pytest.fixture
def docker(machine: Path) -> Path:
    program = machine / "docker"
    program.write_text(FAKE_DOCKER)
    program.chmod(0o755)
    return program


@pytest.fixture
def sample(machine: Path, task) -> Callable[..., None]:
    """The project of the task, with these files besides its own: in its folder and in the copy."""

    def written(files: dict[str, str]) -> None:
        for folder in (task.project.path, task.worktree):
            write(Path(folder), files)

    return written


def refusal(action: Callable[[], object]) -> str:
    with pytest.raises(WorkbenchError) as error:
        action()
    return str(error.value)


def start(task, config=PYTHON) -> str:
    return guidance.start_line(task, config)


def test_a_missing_package_stops_the_start_and_says_how_to_go_on(task, sample) -> None:
    sample({"requirements.txt": "celery==5.4.0\nredis>=5\n"})
    said = refusal(lambda: start(task))
    paragraphs = said.split("\n\n")
    assert paragraphs[0] == (
        f"Python {HERE} on this machine does not have 2 packages of the project, listed at the end."
    )
    assert paragraphs[1] == "Create the project's environment, from a terminal:"
    assert paragraphs[2].splitlines() == [
        f"    cd {task.project.path}",
        "    python -m venv .venv",
        "    .venv/bin/pip install -r requirements.txt",
    ]
    assert paragraphs[3:5] == ["**Missing packages**", "    celery==5.4.0\n    redis>=5"]
    assert "does not use what is missing" in paragraphs[5] and "type Command" in paragraphs[5]
    assert "Docker" not in said


def test_one_missing_package_is_named_at_once(task, sample) -> None:
    sample({"requirements.txt": "celery==5.4.0\n"})
    said = refusal(lambda: start(task))
    assert said.startswith(f"Python {HERE} on this machine does not have `celery==5.4.0`")
    assert "Missing packages" not in said


@pytest.mark.parametrize(
    ("files", "commands"),
    [
        ({"uv.lock": ""}, ["uv sync"]),
        ({"poetry.lock": ""}, ["POETRY_VIRTUALENVS_IN_PROJECT=true poetry install"]),
        ({}, ["python -m venv .venv", ".venv/bin/pip install -e ."]),
    ],
)
def test_the_commands_follow_the_tool_of_the_project(task, sample, files, commands) -> None:
    sample({"pyproject.toml": '[project]\ndependencies = ["celery"]\n'} | files)
    said = refusal(lambda: start(task))
    assert "\n".join(f"    {line}" for line in commands) in said


@pytest.mark.parametrize("there", [{}, {"requirements.txt": "celery\n"}])
def test_a_list_that_asks_for_more_in_the_copy_is_named_where_it_is(task, sample, there) -> None:
    """The environment is in the project folder, and its list does not have the new package."""
    sample(there)
    copy = write(Path(task.worktree), {"requirements.txt": "celery\nredis>=5\n"}).resolve()
    paragraphs = refusal(lambda: start(task)).split("\n\n")
    assert paragraphs[1] == "Create the project's environment, from a terminal:"
    commands = paragraphs[2].splitlines()
    assert commands[0] == f"    cd {task.project.path}"
    assert commands[2] == f"    .venv/bin/pip install -r {copy}/requirements.txt"


def test_a_list_that_only_the_copy_has_is_named_where_it_is(task, sample) -> None:
    """Also when nothing of it is missing: the folder of the project has no such file."""
    sample({"manage.py": MANAGE})
    copy = write(Path(task.worktree), {"requirements.txt": "celery; python_version < '3'\n"})
    said = refusal(lambda: django_tools.inspect_project(task))
    assert f"    .venv/bin/pip install -r {copy}/requirements.txt" in said


@pytest.mark.parametrize("lock", [{}, {"uv.lock": ""}])
def test_the_changes_of_a_pyproject_go_in_the_project_folder_first(task, sample, lock) -> None:
    """To install the copy itself would tie the environment of every task to this one."""
    asks = "[project]\ndependencies = [{}]\n"
    sample({"pyproject.toml": asks.format('"celery"')} | lock)
    first = (
        "The copy of this task asks for packages that the project folder does not have: bring "
        "the changes of `pyproject.toml` there first. "
    )
    assert "The copy of this task" not in refusal(lambda: start(task))
    write(Path(task.worktree), {"pyproject.toml": asks.format('"celery", "redis"')})
    paragraphs = refusal(lambda: start(task)).split("\n\n")
    assert paragraphs[1] == f"{first}Create the project's environment, from a terminal:"


BRING = "bring the changes of `pyproject.toml` there first. "


@pytest.mark.parametrize("lock", [{}, {"uv.lock": ""}])
@pytest.mark.parametrize("python", [True, False], ids=["here", "no python"])
def test_a_pyproject_that_only_the_copy_has_goes_in_the_project_folder_first(
    task, sample, machine, python, lock
) -> None:
    """Also when no package is known to be missing: there would be nothing to install there."""
    sample({"manage.py": MANAGE})
    asks = """[project]\ndependencies = ["celery; python_version < '3'"]\n"""
    write(Path(task.worktree), {"pyproject.toml": asks} | lock)
    if not python:
        (machine / "python").unlink()
    assert BRING in refusal(lambda: django_tools.inspect_project(task))


def test_a_copy_without_its_list_has_nothing_to_bring(task, sample) -> None:
    asks = '[project]\ndependencies = ["celery"]\n'
    sample({"manage.py": MANAGE, "pyproject.toml": asks, "uv.lock": ""})
    Path(task.worktree, "pyproject.toml").unlink()
    assert "there first" not in refusal(lambda: django_tools.inspect_project(task))


@pytest.mark.parametrize(
    "files",
    [
        {},  # nothing says what the project needs
        {"requirements.txt": 'celery; sys_platform == "nowhere"\n'},
        {"requirements.txt": 'celery; python_version < "3"\n'},
    ],
)
def test_what_is_not_known_to_be_missing_does_not_stop(task, sample, files) -> None:
    sample(files)
    assert start(task) == "python manage.py runserver"


def test_python_is_not_run_when_there_is_nothing_to_look_for(task, sample, machine) -> None:
    (machine / "python").write_text(f"#!/bin/sh\n: >{machine}/ran\n")
    sample({})
    assert start(task) == "python manage.py runserver"
    assert not (machine / "ran").exists()


def test_a_package_that_is_there_does_not_stop(task, sample, tmp_path, monkeypatch) -> None:
    sample({"requirements.txt": "Zope.Interface>=99\n"})  # its version is not looked at
    write(tmp_path / "found/zope_interface-1.dist-info", {"METADATA": "Name: Zope_Interface\n"})
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "found"))
    assert start(task) == "python manage.py runserver"


@pytest.mark.parametrize("name", [".venv", "venv"])
def test_a_project_with_its_environment_starts_as_before(task, sample, name) -> None:
    sample({"requirements.txt": "celery\n"})
    (Path(task.project.path) / name / "bin").mkdir(parents=True)
    assert start(task) == "python manage.py runserver"


@pytest.mark.parametrize(
    "config",
    [
        {"type": "shell", "command": "python manage.py runserver"},
        PYTHON | {"interpreter": "image:python:3.13-slim"},
    ],
)
def test_a_command_and_a_container_start_as_before(task, sample, config) -> None:
    sample({"requirements.txt": "celery\n"})
    assert "manage.py runserver" in start(task, config)


def test_a_python_that_does_not_answer_does_not_stop(task, sample, machine) -> None:
    sample({"requirements.txt": "celery\n"})
    (machine / "python").write_text("#!/bin/sh\nexit 3\n")
    assert start(task) == "python manage.py runserver"


def test_a_module_of_the_project_does_not_take_the_place_of_one_of_python(task, sample) -> None:
    sample({"requirements.txt": "celery\n", "json.py": "raise SystemExit('mine')\n"})
    assert "celery" in refusal(lambda: start(task))


def test_without_python_nothing_starts(task, sample, machine) -> None:
    (machine / "python").unlink()
    sample({"requirements.txt": "celery\n"})
    said = refusal(lambda: start(task))
    assert said.startswith("There is no Python on this machine.\n\n")
    assert "    python3 -m venv .venv" in said
    assert "type Command" not in said


def test_only_python3_is_called_by_its_name(task, sample, machine) -> None:
    (machine / "python").rename(machine / "python3")
    sample({})
    assert start(task) == "python3 manage.py runserver"


def test_compose_comes_first_with_its_services(task, sample, docker) -> None:
    sample({"requirements.txt": "celery\n", "docker-compose.local.yml": COMPOSE})
    paragraphs = refusal(lambda: start(task)).split("\n\n")
    assert paragraphs[1] == (
        "**With Docker**\nThe project has `docker-compose.local.yml`. Choose in which service it "
        "runs: `web`, `worker`."
    )
    assert paragraphs[2] == (
        "**Without Docker**\nCreate the project's environment, from a terminal:"
    )


def test_the_advice_lists_the_services_as_the_settings_do(task, sample, docker) -> None:
    """`ToContainer` in run.tsx offers its button only when the two lists are the same."""
    sample({"requirements.txt": "celery\n", "docker-compose.local.yml": COMPOSE})
    _local, *offered = [item["id"] for item in interpreters.available(task.project)]
    listed = ", ".join(f"`{name.removeprefix('compose:')}`" for name in offered)
    assert offered and f": {listed}." in refusal(lambda: start(task))


def test_compose_without_docker(task, sample) -> None:
    sample({"requirements.txt": "celery\n", "compose.yaml": COMPOSE})
    said = refusal(lambda: start(task))
    assert "The project has `compose.yaml`, but Docker does not tell its services" in said


def test_a_docker_that_fails_leaves_the_rest_of_the_explanation(task, sample, docker) -> None:
    docker.write_text("#!/bin/sh\necho broken\nexit 1\n")
    files = {"compose.yaml": COMPOSE, ".python-version": "3.4\n"}
    sample({"requirements.txt": "celery\n"} | files)
    said = refusal(lambda: start(task))
    assert "The project has `compose.yaml`, but Docker does not tell its services" in said
    assert "The project asks for Python 3.4 (`.python-version`)" in said


def test_two_compose_files_are_named_and_none_is_chosen(task, sample, docker) -> None:
    files = {"docker-compose.local.yml": COMPOSE, "docker-compose.dev.yml": COMPOSE}
    sample({"requirements.txt": "celery\n"} | files)
    said = refusal(lambda: start(task))
    assert "`docker-compose.dev.yml`, `docker-compose.local.yml`" in said
    assert "To use one with Banco, call it compose.yaml." in said
    assert "`web`" not in said


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        (["docker-compose.local.yml"], "docker-compose.local.yml"),
        (["docker-compose.dev.yaml"], "docker-compose.dev.yaml"),
        (["compose.development.yml"], "compose.development.yml"),
        (["docker-compose.local.yml", "docker-compose.yml"], "docker-compose.yml"),
        (["docker-compose.local.yml", "docker-compose.dev.yml"], ""),
        (["docker-compose.prod.yml"], ""),
        (["docker-compose.production.yml", "docker-compose.local.yml"], "docker-compose.local.yml"),
    ],
)
def test_the_compose_file_of_a_project(tmp_path, names, expected) -> None:
    write(tmp_path, dict.fromkeys(names, COMPOSE))
    assert interpreters.compose_file(str(tmp_path)) == expected


def test_the_file_of_production_is_never_proposed(task, sample, docker) -> None:
    sample({"requirements.txt": "celery\n", "docker-compose.prod.yml": COMPOSE})
    assert "Docker" not in refusal(lambda: start(task))
    assert [item["id"] for item in interpreters.available(task.project)] == ["local"]


def test_a_compose_file_that_only_the_copy_has_is_not_offered(task, sample, docker) -> None:
    """The settings choose among the services of the project folder: these are not there."""
    sample({"requirements.txt": "celery\n"})
    write(Path(task.worktree), {"compose.yaml": COMPOSE})
    assert "Docker" not in refusal(lambda: start(task))


def test_a_compose_file_that_the_copy_lacks_is_not_offered(task, sample, docker) -> None:
    """The program runs in the copy: a service of a file that is not there would not start."""
    sample({"requirements.txt": "celery\n", "docker-compose.local.yml": COMPOSE})
    Path(task.worktree, "docker-compose.local.yml").unlink()
    assert "Docker" not in refusal(lambda: start(task))


def test_a_compose_file_of_the_project_alone_is_not_offered(task, sample, docker) -> None:
    """The copy has one too, but another: the settings would show the services of the wrong one."""
    sample({"requirements.txt": "celery\n", "docker-compose.dev.yml": COMPOSE})
    Path(task.project.path, "compose.yaml").write_text(COMPOSE)
    assert "Docker" not in refusal(lambda: start(task))


def test_the_advice_tells_which_services_the_copy_lacks(task, sample, docker) -> None:
    """The file is in both, but a service may have been added only in the project folder."""
    names = "/usr/bin/sed -n 's/^  \\([a-z]*\\):$/\\1/p' compose.yaml"
    docker.write_text(FAKE_DOCKER.replace("printf 'web\\nworker\\n'", names))
    sample({"requirements.txt": "celery\n", "compose.yaml": COMPOSE})
    lacks = "The copy of this task does not have"
    task.project.base_branch = "trunk"
    assert lacks not in refusal(lambda: start(task))
    write(Path(task.project.path), {"compose.yaml": f"{COMPOSE}  worker:\n    image: x\n"})
    assert (
        "in which service it runs: `web`, `worker`.\nThe copy of this task does not have `worker`: "
        "commit `compose.yaml` on the branch `trunk` and create a new task.\n"
    ) in refusal(lambda: start(task))
    # What Docker does not read there is not said to be missing.
    write(Path(task.worktree), {"compose.yaml": "services: [\n"})
    said = refusal(lambda: start(task))
    assert "it runs: `web`, `worker`.\n" in said and lacks not in said


@pytest.mark.parametrize(
    ("in_place", "expected"),
    [
        (
            False,
            "The copy of this task has no Docker Compose file. Commit it on the branch “main” and "
            "create a new task, or choose “This machine” as the interpreter.",
        ),
        (
            True,
            "The project has no Docker Compose file. Choose “This machine” as the interpreter.",
        ),
    ],
)
def test_a_container_without_its_file_says_the_way_out(task, in_place, expected) -> None:
    task.in_place = in_place
    assert refusal(lambda: interpreters.compose_command(task)) == expected


@pytest.mark.parametrize("language", ["en", "it", "fr", "es", "de"])
def test_the_page_finds_the_services_in_the_advice(language: str) -> None:
    """`ToContainer` in run.tsx looks for them after the colon, up to the full stop."""
    with override(language):
        said = gettext("The project has {file}. Choose in which service it runs: {services}.")
    assert said.endswith(": {services}.")


def test_the_services_of_a_local_file_are_offered(task, docker) -> None:
    write(Path(task.project.path), {"docker-compose.local.yml": COMPOSE})
    found = [item["id"] for item in interpreters.available(task.project)]
    assert found == ["local", "compose:web", "compose:worker"]


def test_an_interpreter_in_compose_with_two_files_says_which(task, docker) -> None:
    files = {"docker-compose.local.yml": COMPOSE, "docker-compose.dev.yml": COMPOSE}
    write(Path(task.worktree), files)
    said = refusal(lambda: interpreters.compose_command(task))
    assert "docker-compose.dev.yml, docker-compose.local.yml" in said


@pytest.mark.parametrize("folder", ["", "docker/"])
def test_the_python_of_the_dockerfile_is_the_one_of_the_commands(
    task, sample, docker, folder
) -> None:
    files = {f"{folder}Dockerfile": "FROM python:3.4-slim\n", "compose.yaml": COMPOSE}
    sample({"requirements.txt": "celery\n"} | files)
    said = refusal(lambda: start(task))
    assert (
        "**Without Docker**\n"
        f"The project asks for Python 3.4 (`{folder}Dockerfile`), which is not on this machine: "
        "install it first. Create the project's environment, from a terminal:"
    ) in said
    assert "    python3.4 -m venv .venv" in said


def test_a_dockerfile_out_of_the_project_is_not_read(task, sample, docker) -> None:
    write(Path(task.worktree).parent, {"other/Dockerfile": "FROM python:3.4-slim\n"})
    docker.write_text(FAKE_DOCKER.replace("docker/Dockerfile", "../other/Dockerfile"))
    sample({"requirements.txt": "celery\n", "compose.yaml": COMPOSE})
    assert "3.4" not in refusal(lambda: start(task))


def test_the_python_asked_for_is_already_here(task, sample, machine) -> None:
    (machine / "python3.4").symlink_to(machine / "python")
    sample({"requirements.txt": "celery\n", "Dockerfile": "FROM python:3.4\n"})
    said = refusal(lambda: start(task))
    assert "The project asks for Python 3.4 (`Dockerfile`). Create" in said


def test_the_same_python_is_not_worth_a_word(task, sample) -> None:
    sample({"requirements.txt": "celery\n", "Dockerfile": f"FROM python:{HERE}-slim\n"})
    said = refusal(lambda: start(task))
    assert "asks for Python" not in said and "    python -m venv .venv" in said


def test_a_dockerfile_that_does_not_tell_its_python(task, sample) -> None:
    sample({"requirements.txt": "celery\n", "Dockerfile": "FROM ubuntu:24.04\n"})
    said = refusal(lambda: start(task))
    assert "`Dockerfile` does not say which version of Python the project uses" in said


def test_the_debugger_stops_too_and_leaves_no_session(task, sample) -> None:
    sample({"requirements.txt": "celery\n"})
    assert "celery" in refusal(lambda: debugger.start(task, attach=False, command="x.py"))
    assert debugger.view(task.pk)["state"] == "off"


def test_to_join_a_program_that_runs_needs_no_packages_here(task, sample) -> None:
    sample({"requirements.txt": "celery\n"})
    task.project.debug_attach = "nowhere"
    said = refusal(lambda: debugger.start(task, attach=True))
    assert said == "Invalid debugger address: use host:port."


WINDOWS = {
    "endpoints": django_tools.inspect_project,
    "migrations": migrations.pending,
    "database": databases.django_settings,
    "celery": lambda task: queues.celery(task, "status"),
}


@pytest.mark.parametrize("window", WINDOWS)
def test_the_windows_explain_before_the_error(task, sample, window) -> None:
    app = "from celery import Celery\napp = Celery('shop')\n"
    sample({"requirements.txt": "celery\n", "manage.py": MANAGE, "shop/celery.py": app})
    said = refusal(lambda: WINDOWS[window](task))
    assert f"Python {HERE} on this machine does not have `celery`" in said
    assert "Traceback" not in said
    missing = "django" if window == "celery" else "nowhere_to_be_found"
    assert said.splitlines()[-1].startswith(f"ModuleNotFoundError: No module named '{missing}'")
    assert "type Command" not in said


def test_a_window_on_a_machine_without_python(task, sample, machine) -> None:
    (machine / "python").unlink()
    sample({"requirements.txt": "celery\n", "manage.py": MANAGE})
    said = refusal(lambda: django_tools.inspect_project(task))
    assert said.startswith("There is no Python on this machine.\n\n")
    assert "    .venv/bin/pip install -r requirements.txt" in said


def test_a_window_of_a_project_in_a_container_gives_the_words_of_the_container(
    task, sample, docker
) -> None:
    said_there = "ModuleNotFoundError: No module named 'celery'"
    docker.write_text(f'#!/bin/sh\necho "{said_there}" >&2\nexit 1\n')
    sample({"requirements.txt": "celery\n", "manage.py": MANAGE})
    task.project.interpreter = "image:python:3.13-slim"
    task.project.save()
    assert refusal(lambda: django_tools.inspect_project(task)) == said_there


def test_a_window_explains_the_packages_also_when_the_module_is_in_the_project(
    task, sample
) -> None:
    module = {"src/nowhere_to_be_found/__init__.py": ""}  # there only after an installation
    sample({"requirements.txt": "celery\n", "manage.py": MANAGE} | module)
    said = refusal(lambda: django_tools.inspect_project(task))
    assert said.startswith(f"Python {HERE} on this machine does not have `celery`")


def test_a_window_of_a_project_with_no_list_names_the_module(task, sample) -> None:
    sample({"manage.py": MANAGE})
    said = refusal(lambda: django_tools.inspect_project(task))
    assert said.startswith(
        f"Python {HERE} on this machine does not have the module nowhere_to_be_found.\n\n"
    )
    assert "Banco finds no list of them" in said and "pip install" not in said


@pytest.mark.parametrize(
    ("pip", "command"),
    [
        (True, ".venv/bin/pip install -r requirements.txt"),
        (False, "uv pip install --python .venv -r requirements.txt"),  # as uv makes it
    ],
)
def test_the_packages_go_in_the_environment_that_is_there(
    task, sample, tmp_path, bare, pip, command
) -> None:
    environment = tmp_path / "made"
    shutil.copytree(bare, environment, symlinks=True)
    if pip:
        (environment / "bin/pip").touch()
    sample({"requirements.txt": "celery\n", "manage.py": MANAGE})
    (Path(task.project.path) / ".venv").symlink_to(environment)
    said = refusal(lambda: django_tools.inspect_project(task))
    assert said.split("\n\n")[2].splitlines()[1:] == [f"    {command}"]


def test_a_window_of_a_project_with_an_incomplete_environment(task, sample, bare) -> None:
    sample({"requirements.txt": "celery\nredis\n", "manage.py": MANAGE, "compose.yaml": COMPOSE})
    (Path(task.project.path) / ".venv").symlink_to(bare)
    said = refusal(lambda: django_tools.inspect_project(task))
    assert said.startswith("The project's environment does not have 2 of its packages")
    assert "Install them there, from a terminal:" in said
    assert "-m venv" not in said and "Docker" not in said


def test_a_window_of_a_project_whose_list_does_not_name_a_module(task, sample, bare) -> None:
    sample({"requirements.txt": "celery; python_version < '3'\n", "manage.py": MANAGE})
    (Path(task.project.path) / ".venv").symlink_to(bare)
    said = refusal(lambda: django_tools.inspect_project(task))
    assert said.split("\n\n")[:2] == [
        "The project's environment does not have the module nowhere_to_be_found.",
        "Install there the package that it comes from.",
    ]
    assert "requirements.txt" not in said  # to install the list again would change nothing


@pytest.mark.parametrize(
    "manage",
    ["import shop.nowhere\n", "raise RuntimeError('not a module')\n"],
)
def test_an_error_of_the_project_stays_its_own(task, sample, manage) -> None:
    sample({"manage.py": manage})
    assert refusal(lambda: django_tools.inspect_project(task)).startswith("Traceback")


def test_a_silent_program_says_so(task, sample) -> None:
    sample({"manage.py": ""})
    said = refusal(lambda: django_tools.inspect_project(task))
    assert said == "The program ended without an answer."


@pytest.mark.parametrize(
    ("route", "body"),
    [("run-line", PYTHON), ("debug", {"action": "launch", "type": "python", "command": "x.py"})],
)
def test_the_answer_of_the_api_keeps_its_shape(api, task, sample, route, body) -> None:
    sample({"requirements.txt": "celery\n"})
    answer = api.post(f"/api/tasks/{task.pk}/{route}/", body, format="json")
    assert answer.status_code == 409
    assert list(answer.json()) == ["detail"]
    assert "celery" in answer.json()["detail"]
