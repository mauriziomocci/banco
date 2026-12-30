"""Local and container interpreters, run configurations and debugging inside a container."""

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import wait_for
from tests.test_tools import write
from workbench.errors import WorkbenchError
from workbench.models import Project
from workbench.services.checks import detect_run_configs
from workbench.services.containers import containers
from workbench.services.debug import debugger
from workbench.services.interpreters import Interpreter, Options, run_line
from workbench.services.runtime import runtime
from workbench.services.shell import stream

pytestmark = pytest.mark.django_db(transaction=True)
IMAGE = os.environ.get("BANCO_TEST_IMAGE", "python:3.13-slim")
image_ready = (
    shutil.which("docker")
    and not subprocess.run(
        ["docker", "image", "inspect", IMAGE], capture_output=True, check=False
    ).returncode
)
needs_image = pytest.mark.skipif(not image_ready, reason=f"{IMAGE} is not on this machine")
# An older Node answers "undefined" or "false".
reads_typescript = shutil.which("node") and subprocess.run(
    ["node", "-p", "process.features.typescript"], capture_output=True, text=True, check=False
).stdout.strip() in {"strip", "transform"}
needs_typescript = pytest.mark.skipif(
    not reads_typescript, reason="Node 22.18, 23.6 or later is needed to read TypeScript"
)
PROGRAM = "import os\nvalue = 40 + 2\nprint('value', value, os.getcwd(), flush=True)\n"


def test_local_commands_are_left_alone(task) -> None:
    place = Interpreter(task)
    assert place.wrap(["python", "x.py"]) == ["python", "x.py"]
    assert place.advice() == ""
    config = {"type": "python", "command": "manage.py check --tag 'a b'"}
    assert run_line(task, config) == "python manage.py check --tag 'a b'"


@needs_typescript
@pytest.mark.parametrize("folder", ["tests", "my tests", "l'altro", 'the "old"', "$HOME", "a\\b"])
def test_a_single_test_runs_from_a_folder_with_any_name(task, folder) -> None:
    """The page writes the command. The terminal and the debugger both divide it into words."""
    source = Path(__file__).parent.parent / "frontend/src/testline.ts"
    code = f"""import {{ testCommand }} from {json.dumps(source.as_uri())};
console.log(testCommand({json.dumps(folder)} + "/test_a.py", "TestCart::test_total"));"""
    node = ["node", "--no-warnings", "--input-type=module", "-e", code]
    command = subprocess.run(node, capture_output=True, text=True, timeout=30, check=True).stdout
    words = ["-m", "pytest", f"{folder}/test_a.py::TestCart::test_total"]
    assert shlex.split(command) == words
    line = run_line(task, {"type": "python", "command": command})
    assert shlex.split(line) == ["python", *words]


@pytest.mark.parametrize("rest", ["'my file", 'app "', "app \\"])
@pytest.mark.parametrize(
    ("route", "extra", "program", "state"),
    [
        ("run-line", {"type": "python"}, "-m pytest", "off"),
        ("debug", {"action": "launch"}, "-m pytest", "ended"),
        ("debug", {"action": "launch", "type": "shell"}, "node", "off"),
        ("debug", {"action": "launch", "type": "shell"}, "mvn", "off"),
    ],
)
def test_a_command_with_an_open_quote_says_so(
    api, task, rest, route, extra, program, state
) -> None:
    api.raise_request_exception = False
    data = {"command": f"{program} {rest}", **extra}
    answer = api.post(f"/api/tasks/{task.pk}/{route}/", data, format="json")
    assert answer.status_code == 409
    assert answer.json() == {
        "detail": "The command has a quote that is not closed, or a backslash at the end."
    }
    assert debugger.view(task.pk)["state"] == state


def test_image_interpreter_mounts_the_worktree(task) -> None:
    place = Interpreter(task, "image:shop:dev")
    line = place.wrap(["python", "x.py"], Options(publish=["127.0.0.1:9:5678"]))
    assert line[:3] == ["docker", "run", "--rm"]
    assert f"{task.worktree}:/app" in line
    assert line[line.index("-p") + 1] == "127.0.0.1:9:5678"
    assert line[-4:] == ["--entrypoint", "python", "shop:dev", "x.py"]
    assert place.local_path("/app/shop/a.py") == f"{task.worktree}/shop/a.py"
    assert place.local_path("/application/a.py") == "/application/a.py"


def test_host_commands_stay_on_the_host(task) -> None:
    place = Interpreter(task, "image:shop:dev")
    assert place.shell("docker compose ps") == ["/bin/sh", "-c", "docker compose ps"]
    assert place.shell("host: npm test") == ["/bin/sh", "-c", "npm test"]
    assert place.shell("pytest -q")[0] == "docker"


@pytest.mark.parametrize("choice", ["image:", "image:--privileged", "compose:-v", "ssh:box"])
def test_invalid_interpreters_are_refused(task, choice) -> None:
    with pytest.raises(WorkbenchError):
        Interpreter(task, choice)


def test_run_configs_are_detected_and_saved(api, task, tmp_path) -> None:
    write(tmp_path, {"manage.py": "", "package.json": '{"scripts": {"dev": "vite"}}'})
    names = [item["name"] for item in detect_run_configs(str(tmp_path))]
    assert names == ["Django server", "Test", "npm dev"]
    url = f"/api/projects/{task.project_id}/"
    config = {"name": "Coda", "type": "shell", "command": "celery -A config worker"}
    assert api.patch(url, {"run_configs": [config]}, format="json").status_code == 200
    assert Project.objects.get().run_configs == [config | {"interpreter": ""}]
    bad = config | {"type": "magic"}
    assert api.patch(url, {"run_configs": [bad]}, format="json").status_code == 400


@needs_image
@pytest.mark.parametrize("kind", ["image", "compose"])
def test_debugger_stops_inside_the_container(api, task, kind, request) -> None:
    request.addfinalizer(lambda: containers.forget(task))  # the network of the project
    write(
        task.worktree,
        {"job.py": PROGRAM, "compose.yaml": f"services:\n  web:\n    image: {IMAGE}\n"},
    )
    interpreter = f"image:{IMAGE}" if kind == "image" else "compose:web"
    Project.objects.update(interpreter=interpreter)
    points = {"path": "job.py", "lines": [3]}
    assert api.put(f"/api/tasks/{task.pk}/breakpoints/", points, format="json").status_code < 300
    url = f"/api/tasks/{task.pk}/debug/"
    body = {"action": "launch", "command": "job.py"}
    response = api.post(url, body, format="json")
    assert response.status_code < 300, response.json()
    view = wait_for(lambda: (v := api.get(url).json())["state"] == "stopped" and v, 60)
    listing = ["docker", "ps", "-aq", "--filter", f"name=^{task.docker_name}-"]
    assert subprocess.check_output(listing, text=True).strip()
    top = view["frames"][0]
    assert (top["path"], top["line"]) == ("job.py", 3)
    assert {"value": "42"}.items() <= {v["name"]: v["value"] for v in view["variables"]}.items()
    api.post(url, {"action": "continue"}, format="json")
    ended = wait_for(lambda: (v := api.get(url).json())["state"] == "ended" and v, 60)
    assert "value 42 /app" in ended["output"]
    wait_for(lambda: not subprocess.check_output(listing, text=True).strip())


@needs_image
def test_checks_run_in_the_container(api, task) -> None:
    Project.objects.update(
        interpreter=f"image:{IMAGE}", checks=["pwd; exit 3", "host: test -d .git -o -f .git"]
    )
    response = api.post(f"/api/tasks/{task.pk}/checks/run/")
    assert response.status_code < 300, response.content
    done = lambda: (  # noqa: E731
        (c := api.get(f"/api/tasks/{task.pk}/").json()["checks"])
        and all(item["status"] != "running" for item in c)
        and c
    )
    first, second = wait_for(done, 60)
    assert (first["status"], first["exit_code"], first["output"].strip()) == ("failed", 3, "/app")
    assert second["status"] == "passed"


@needs_image
def test_a_stopped_command_leaves_no_container(task) -> None:
    """Written by Banco or by an agent, that gets the same line as text."""
    command = Interpreter(task, f"image:{IMAGE}").shell("echo up; sleep 300")
    for line in (command, shlex.join(command)):
        code, output = runtime.run(stream(line, task.worktree, dict(os.environ), timeout=3))
        assert (code, output.split()[0]) == (124, "up")
    label = command[command.index("--label") + 1]
    found = ["docker", "ps", "-aq", "--filter", f"label={label}"]
    assert subprocess.run(found, capture_output=True, text=True, check=True).stdout == ""
