"""Module links, the real debugger, the terminal and the socket."""

import asyncio
import json
import shutil
import subprocess
from importlib.metadata import metadata
from pathlib import Path

import pytest
from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings
from django.contrib.sessions.backends.db import SessionStore
from django.db import OperationalError
from django.test import Client
from packaging.specifiers import SpecifierSet

from tests.conftest import wait_for
from workbench.consumers import WorkbenchConsumer
from workbench.services import modules
from workbench.services.containers import containers
from workbench.services.debug import debugger
from workbench.services.shell import project_env

pytestmark = pytest.mark.django_db(transaction=True)


def write(root: str, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = Path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def test_python_links_both_ways(task) -> None:
    write(
        task.worktree,
        {
            "shop/api/__init__.py": "",
            "shop/api/views.py": "from ..services import validate\nfrom .. import models\n",
        },
    )
    assert modules.links(task.worktree, "shop/api/views.py")["uses"] == [
        {"line": 1, "path": "shop/services.py"},
        {"line": 2, "path": "shop/models.py"},
    ]
    assert modules.links(task.worktree, "shop/services.py")["used_by"] == [
        "shop/api/views.py",
        "tests/test_services.py",
    ]


@pytest.mark.parametrize("step", ["list_files", "_links"])
def test_a_file_deleted_while_the_links_are_read_is_skipped(task, monkeypatch, step) -> None:
    """It goes right after the list of the files, or between its size and its text."""
    write(task.worktree, {"shop/gone.py": "from shop import services\n"})
    gone, list_files, links = (
        Path(task.worktree, "shop/gone.py"),
        modules.list_files,
        modules._links,
    )

    def listed(root):
        names = list_files(root)
        gone.unlink()
        return names

    def read(root, path, *rest):
        if path == "shop/gone.py":
            gone.unlink()
        return links(root, path, *rest)

    monkeypatch.setattr(modules, step, {"list_files": listed, "_links": read}[step])
    found = modules.links(task.worktree, "shop/services.py")
    assert not gone.exists()
    assert found["used_by"] == ["tests/test_services.py"]


def test_script_and_java_links(task) -> None:
    write(
        task.worktree,
        {
            "web/src/App.tsx": 'import { Button } from "./ui";\nimport api from "@/api.js";\n'
            'import React from "react";\n<Button />\n',
            "web/src/ui/index.ts": "export function Button() {}\n",
            "web/src/api.ts": "export default {}\n",
            "src/main/java/it/shop/App.java": "package it.shop;\nimport it.shop.model.Ticket;\n"
            "import java.util.List;\n",
            "src/main/java/it/shop/model/Ticket.java": "package it.shop.model;\n",
        },
    )
    assert modules.links(task.worktree, "web/src/App.tsx")["uses"] == [
        {"line": 1, "path": "web/src/ui/index.ts"},
        {"line": 2, "path": "web/src/api.ts"},
    ]
    java = "src/main/java/it/shop/"
    assert modules.links(task.worktree, f"{java}App.java")["uses"] == [
        {"line": 2, "path": f"{java}model/Ticket.java"}
    ]
    found = modules.definition(task.worktree, "web/src/App.tsx", 4, 3)
    assert found == {"path": "web/src/ui/index.ts", "line": 1}


@pytest.mark.parametrize("first", ["gone", "not text"])
def test_a_definition_is_found_past_a_module_that_cannot_be_read(task, monkeypatch, first) -> None:
    app = 'import { other } from "./a";\nimport { price } from "./b";\nprice();\n'
    write(task.worktree, {"web/app.ts": app, "web/a.ts": "", "web/b.ts": "const price = 1;\n"})
    linked, links = Path(task.worktree, "web/a.ts"), modules.links

    def then_gone(root, path):
        found = links(root, path)
        linked.unlink()
        return found

    if first == "gone":
        monkeypatch.setattr(modules, "links", then_gone)
    else:
        linked.write_bytes(b"\xff\xfe")
    found = modules.definition(task.worktree, "web/app.ts", 3, 2)
    assert found == {"path": "web/b.ts", "line": 1}


def test_a_definition_not_found_names_the_module_that_was_not_read(api, task) -> None:
    write(task.worktree, {"web/app.ts": 'import { price } from "./a";\nprice();\n'})
    Path(task.worktree, "web/a.ts").write_bytes(b"\xff\xfe")
    answer = api.get(f"/api/tasks/{task.pk}/definition/?path=web/app.ts&line=2&column=2")
    assert answer.status_code == 409
    assert answer.json()["detail"] == (
        "Definition not found, but some files could not be read. web/a.ts: The file is not UTF-8."
    )


def refused(*_args: object, **_more: object) -> bytes:
    raise PermissionError(13, "Permission denied")


def test_a_file_that_may_not_be_read_says_so(api, task) -> None:
    write(task.worktree, {"web/app.ts": "price();\n"})
    Path(task.worktree, "web/app.ts").chmod(0)
    answer = api.get(f"/api/tasks/{task.pk}/file/?path=web/app.ts")
    assert answer.status_code == 409
    assert answer.json()["detail"] == (
        "You may not read this file: check its permissions, then try again."
    )


@pytest.mark.parametrize("name", ["rename", "delete"])
def test_a_file_that_may_not_be_read_is_not_moved_or_deleted(api, task, name) -> None:
    """Its history could not keep it."""
    write(task.worktree, {"web/app.ts": "price();\n"})
    locked = Path(task.worktree, "web/app.ts")
    locked.chmod(0)
    body = {"action": name, "path": "web/app.ts", "to": "web/b.ts"}
    answer = api.post(f"/api/tasks/{task.pk}/files/", body, format="json")
    assert (answer.status_code, locked.exists()) == (409, True)
    assert "You may not read this file" in answer.json()["detail"]


@pytest.mark.parametrize("other", ["a folder that is now a file", "not allowed"])
def test_the_links_of_a_file_pass_one_that_cannot_be_read(task, monkeypatch, other) -> None:
    app = 'import { price } from "./b";\n'
    write(task.worktree, {"web/app.ts": app, "web/b.ts": "", "web/old/a.ts": app})
    names, read_text = modules.list_files(task.worktree), Path.read_text
    if other == "not allowed":

        def read(path, *args, **more):
            return refused() if path.name == "a.ts" else read_text(path, *args, **more)

        monkeypatch.setattr(Path, "read_text", read)
    else:
        monkeypatch.setattr(modules, "list_files", lambda _root: names)
        Path(task.worktree, "web/old/a.ts").unlink()
        Path(task.worktree, "web/old").rmdir()
        write(task.worktree, {"web/old": ""})
    found = modules.links(task.worktree, "web/b.ts")
    assert found["used_by"] == ["web/app.ts"]


@pytest.mark.parametrize("odd", ["\f", "\v", "\x1c", "\x85", "\u2028"])
def test_a_definition_is_on_the_line_of_the_editor(task, odd) -> None:
    """Python ends a line at these characters too, and the editor does not."""
    app = f"// a{odd}b\nconst price = 1;\r\nprice();\n"
    write(task.worktree, {"web/app.ts": app})
    assert modules.definition(task.worktree, "web/app.ts", 3, 2) == {
        "path": "web/app.ts",
        "line": 2,
    }


@pytest.mark.parametrize(
    ("end", "line"), [("\n", 2), ("", 2), ("", 0)], ids=["empty", "past", "zero"]
)
def test_a_line_without_words_has_no_definition(api, task, end, line) -> None:
    write(task.worktree, {"web/app.ts": f"const price = 1;{end}"})
    url = f"/api/tasks/{task.pk}/definition/?path=web/app.ts&line={line}&column=6"
    assert api.get(url).status_code == 409


def test_python_definition(task) -> None:
    found = modules.definition(task.worktree, "tests/test_services.py", 7, 12)
    assert found == {"path": "shop/services.py", "line": 4}


@pytest.mark.parametrize("path", ["../../etc/passwd", "/etc/passwd", ".git"])
def test_files_outside_the_worktree_are_refused(api, task, path) -> None:
    assert api.get(f"/api/tasks/{task.pk}/file/", {"path": path}).status_code == 409


def test_what_the_disk_refuses_while_moving_a_file_is_said(api, task) -> None:
    body = {"action": "rename", "path": "shop/models.py", "to": "shop/models.py/b.py"}
    answer = api.post(f"/api/tasks/{task.pk}/files/", body, format="json")
    assert answer.status_code == 409 and "Cannot write it" in answer.json()["detail"]


def test_files_can_be_created_renamed_and_deleted(api, task) -> None:
    url = f"/api/tasks/{task.pk}/files/"

    def act(**body):
        return api.post(url, body, format="json")

    assert "shop/new/a.py" in act(action="create", path="shop/new/a.py").json()
    assert act(action="create", path="shop/new/a.py").status_code == 409
    renamed = act(action="rename", path="shop/new/a.py", to="shop/b.py").json()
    assert "shop/b.py" in renamed and "shop/new/a.py" not in renamed
    assert act(action="rename", path="shop/b.py", to="shop/models.py").status_code == 409
    assert act(action="rename", path="shop", to="store").status_code == 409  # a folder
    assert "shop/b.py" not in act(action="delete", path="shop/b.py").json()
    for path in ("../out.py", ".git/hooks/x", "", "shop"):
        assert act(action="create", path=path).status_code == 409
    task.status = "working"
    task.save()
    assert act(action="create", path="c.py").status_code == 409


def test_search_original_and_completion(api, task) -> None:
    url = f"/api/tasks/{task.pk}"
    write(task.worktree, {"shop/models.py": "class Ticket:\n    used = True\n"})
    assert (
        api.get(f"{url}/original/", {"path": "shop/models.py"})
        .json()["content"]
        .endswith("used = False\n")
    )
    assert api.get(f"{url}/original/", {"path": "nope.py"}).json() == {"content": ""}
    found = api.get(f"{url}/search/", {"text": "USED = true"}).json()
    assert found == [
        {"path": "shop/models.py", "line": 2, "text": "    used = True"},
        {"path": "shop/services.py", "line": 5, "text": "    ticket.used = True"},
    ]
    assert api.get(f"{url}/search/", {"text": "-e"}).status_code == 200
    source = "from shop.models import Ticket\nTicket().us"
    body = {"path": "shop/x.py", "content": source, "line": 2, "column": 11}
    labels = [item["label"] for item in api.post(f"{url}/complete/", body, format="json").json()]
    assert "used" in labels


def completions(api, task, source: str) -> list[str]:
    lines = source.split("\n")
    body = {"path": "shop/x.py", "content": source, "line": len(lines), "column": len(lines[-1])}
    found = api.post(f"/api/tasks/{task.pk}/complete/", body, format="json").json()
    return [item["label"] for item in found]


def test_completion_offers_the_packages_of_the_project_not_those_of_banco(api, task) -> None:
    # An older Python than that of Banco: its folders are read, it is never run.
    packages = Path(task.project.path, ".venv/lib/python3.9/site-packages")
    packages.mkdir(parents=True)
    (packages / "only_here.py").write_text("X = 1\n")
    assert "only_here" in completions(api, task, "import only_")
    assert "rest_framework" not in completions(api, task, "import rest_fra")


def test_completion_without_a_virtualenv_has_the_standard_library_only(api, task) -> None:
    assert "rest_framework" not in completions(api, task, "import rest_fra")
    assert "json" in completions(api, task, "import js")
    assert "math" in completions(api, task, "import mat")  # a compiled module


def test_debugger_stops_steps_and_evaluates(api, task) -> None:
    url = f"/api/tasks/{task.pk}"
    api.put(f"{url}/breakpoints/", {"path": "shop/services.py", "lines": [5]}, format="json")

    def act(**body):
        return api.post(f"{url}/debug/", body, format="json")

    def stopped(line: int):
        def ready():
            view = api.get(f"{url}/debug/").json()
            return view["state"] == "stopped" and view["frames"][0]["line"] == line and view

        return wait_for(ready)

    response = act(action="launch", command="-m pytest -q -p no:cacheprovider")
    assert response.status_code == 200, response.json()
    view = stopped(5)
    assert view["frames"][0]["path"] == "shop/services.py"
    assert view["frames"][1]["path"] == "tests/test_services.py"
    [ticket] = [item for item in view["variables"] if item["name"] == "ticket"]
    children = act(action="expand", ref=ticket["ref"]).json()
    assert any(item["name"] == "used" and item["value"] == "False" for item in children)
    frame = view["frames"][0]["id"]
    assert act(action="evaluate", expression="1 + 1", frame=frame).json() == {"result": "2"}
    act(action="next")
    stopped(6)
    api.put(f"{url}/breakpoints/", {"path": "shop/services.py", "lines": []}, format="json")
    act(action="continue")
    view = wait_for(
        lambda: (data := api.get(f"{url}/debug/").json())["state"] in {"ended", "stopped"} and data
    )
    act(action="stop")
    assert act(action="next").status_code == 409


def test_the_debugger_hides_what_pytest_writes_for_itself(api, task) -> None:
    """An assertion that pytest rewrote leaves names such as @py_assert2 among the variables."""
    source = "def test_sum():\n    total = 1 + 1\n    assert total == 2\n    assert total\n"
    write(task.worktree, {"tests/test_sum.py": source})
    url = f"/api/tasks/{task.pk}"
    api.put(f"{url}/breakpoints/", {"path": "tests/test_sum.py", "lines": [4]}, format="json")
    task.refresh_from_db()
    debugger.start(task, attach=False, command="-m pytest -q -p no:cacheprovider tests/test_sum.py")
    view = wait_for(lambda: (v := debugger.view(task.pk))["state"] in {"stopped", "ended"} and v)
    assert view["state"] == "stopped", view["output"]
    names = [item["name"] for item in view["variables"]]
    debugger.stop(task.pk)
    assert "total" in names and not [name for name in names if name.startswith("@py_")]


def test_debugger_shows_why_a_program_did_not_start(task) -> None:
    debugger.start(task, attach=False, command="missing.py")
    view = wait_for(lambda: (v := debugger.view(task.pk))["state"] == "ended" and v)
    assert "missing.py" in view["output"]


def test_the_debugger_covers_the_older_projects() -> None:
    """debugpy runs with the Python of the project, which may be older than the one of Banco."""
    supported = SpecifierSet(metadata("debugpy")["Requires-Python"])
    assert [version for version in ("3.8", "3.9", "3.14") if version not in supported] == []


def test_project_virtualenv_comes_first(tmp_path) -> None:
    (tmp_path / ".venv" / "bin").mkdir(parents=True)
    env = project_env(str(tmp_path), str(tmp_path))
    assert env["PATH"].split(":")[0] == str(tmp_path / ".venv" / "bin")
    assert "BANCO_SECRET_KEY" not in env and "DJANGO_SETTINGS_MODULE" not in env


def live(client) -> WebsocketCommunicator:
    """The connection that a window opens, with the session of its browser."""
    socket = WebsocketCommunicator(WorkbenchConsumer.as_asgi(), "/ws/")
    cookie = client.cookies.get(settings.SESSION_COOKIE_NAME)
    socket.scope["session"] = SessionStore(cookie and cookie.value)
    return socket


@pytest.fixture(autouse=True)
def plain_shell(monkeypatch) -> None:
    """The shell of who runs the tests may take many seconds to read its own settings."""
    monkeypatch.setenv("SHELL", "/bin/sh")


@pytest.fixture
def browser(client, django_user_model):
    client.force_login(django_user_model.objects.create_user("t", password="x"))
    return client


async def test_terminal_survives_a_closed_tab(task, browser) -> None:
    async def connect():
        socket = live(browser)
        assert (await socket.connect())[0]
        await socket.send_json_to({"type": "terminal.open", "task": task.pk, "name": "Terminale 1"})
        return socket

    async def read_until(socket, text: str) -> str:
        seen = ""
        while text not in seen:
            seen += (await socket.receive_json_from(timeout=30)).get("data", "")
        return seen

    first = await connect()
    shell = {"task": task.pk, "name": "Terminale 1"}
    command = shell | {"type": "terminal.input", "data": "echo $((40+2))-$PWD\n"}
    await first.send_json_to(command)
    await read_until(first, f"42-{task.worktree}")
    await first.disconnect()
    second = await connect()
    assert f"42-{task.worktree}" in await read_until(second, "42-")
    await second.disconnect()


async def test_the_terminal_knows_the_name_of_the_task_in_docker(task, browser) -> None:
    """The button of the Docker window opens a shell in a service with it."""
    socket, shell = live(browser), {"task": task.pk, "name": "1"}
    assert (await socket.connect())[0]
    await socket.send_json_to(shell | {"type": "terminal.open"})
    await socket.send_json_to(shell | {"type": "terminal.input", "data": "echo [$BANCO_DOCKER]\n"})
    seen = ""
    while f"[{task.docker_name}]" not in seen:
        seen += (await socket.receive_json_from(timeout=30)).get("data", "")
    await socket.send_json_to(shell | {"type": "terminal.close"})
    await socket.disconnect()


async def test_several_terminals_are_independent(task, browser) -> None:
    socket = live(browser)
    assert (await socket.connect())[0]

    async def send(kind: str, name: str = "", **values) -> None:
        await socket.send_json_to(
            {"type": f"terminal.{kind}", "task": task.pk, "name": name, **values}
        )

    async def until(check) -> dict:
        while not check(event := await socket.receive_json_from(timeout=30)):
            pass
        return event

    await send("open", "Server")
    await send("open", "Test")
    await send("input", "Test", data="echo only-$((1+1))\n")
    event = await until(lambda e: "only-2" in e.get("data", ""))
    assert event["name"] == "Test"
    await send("close", "Server")
    await until(lambda e: e["type"] == "terminals" and e["names"] == ["Test"])
    await send("input", "Test", data="exit\n")
    await until(lambda e: e["type"] == "terminals" and e["names"] == [])
    await socket.disconnect()


async def test_socket_needs_a_login(client) -> None:
    assert not (await live(client).connect())[0]


@pytest.mark.parametrize("way", ["logout", "password"])
async def test_the_end_of_a_session_closes_its_shells(
    task, browser, django_user_model, monkeypatch, way
) -> None:
    """After "log out" in one window, another one could still run commands."""
    if way == "password":
        monkeypatch.setattr("workbench.consumers.RECHECK_SECONDS", 0.2)
    socket = live(browser)
    assert (await socket.connect())[0]
    shell = {"task": task.pk, "name": "Terminale 1"}
    await socket.send_json_to(shell | {"type": "terminal.open"})
    while (await socket.receive_json_from(timeout=30))["type"] != "terminal_replay":
        pass
    if way == "logout":
        assert (await sync_to_async(browser.delete)("/api/auth/")).status_code == 204
    else:
        user = await django_user_model.objects.aget()
        user.set_password("another")
        await user.asave()
    while (event := await socket.receive_output(timeout=5))["type"] != "websocket.close":
        pass
    assert event["code"] == 4401
    await socket.send_json_to(shell | {"type": "terminal.input", "data": "touch ran-after\n"})
    await asyncio.sleep(0.5)
    assert not Path(task.worktree, "ran-after").exists()
    await socket.disconnect()


@pytest.mark.parametrize("problem", [OperationalError("database is locked"), OSError("no")])
async def test_a_check_that_fails_closes_the_shell_too(task, browser, monkeypatch, problem) -> None:
    """Nobody would look at the session again, and the shell would stay open."""

    def locked(session_key: str | None) -> bool:
        raise problem

    monkeypatch.setattr("workbench.consumers.RECHECK_SECONDS", 0.2)
    socket = live(browser)
    assert (await socket.connect())[0]
    shell = {"task": task.pk, "name": "Terminale 1"}
    await socket.send_json_to(shell | {"type": "terminal.open"})
    while (await socket.receive_json_from(timeout=30))["type"] != "terminal_replay":
        pass
    monkeypatch.setattr("workbench.consumers.signed_in", locked)
    while (event := await socket.receive_output(timeout=5))["type"] != "websocket.close":
        pass
    # Not 4401: the window comes back on its own, and is checked again.
    assert event["code"] == 1011
    await socket.send_json_to(shell | {"type": "terminal.input", "data": "touch ran-after\n"})
    await asyncio.sleep(0.5)
    assert not Path(task.worktree, "ran-after").exists()


async def test_another_session_goes_on(task, browser, django_user_model) -> None:
    other = Client()
    await sync_to_async(other.force_login)(await django_user_model.objects.aget())
    socket = live(browser)
    assert (await socket.connect())[0]
    assert (await sync_to_async(other.delete)("/api/auth/")).status_code == 204
    await socket.send_json_to({"type": "terminal.list", "task": task.pk})
    # The shells of other tasks may speak first.
    while (await socket.receive_json_from(timeout=5))["type"] != "terminals":
        pass
    await socket.disconnect()


docker_ready = (
    shutil.which("docker")
    and not subprocess.run(["docker", "info"], capture_output=True, check=False).returncode
)


@pytest.mark.skipif(not docker_ready, reason="Docker is not running")
def test_compose_and_dockerfile_run_for_real(api, docker_task) -> None:
    task = docker_task
    write(
        task.worktree,
        {
            # A shell as first process ignores the polite signal: stopping would take 10 seconds.
            "Dockerfile": "FROM busybox\nEXPOSE 8000\nSTOPSIGNAL SIGKILL\n"
            "CMD echo ready; sleep 600\n",
            "compose.yaml": "services:\n  web:\n    build: .\n    ports: ['127.0.0.1::8000']\n",
        },
    )
    url = f"/api/tasks/{task.pk}/docker/"

    def act(action: str, **body: str) -> None:
        assert api.post(url, {"action": action, **body}, format="json").status_code == 200

    def view(condition):
        return wait_for(lambda: (data := api.get(url).json()) and condition(data) and data, 60)

    assert api.get(url).json()["services"][0]["state"] == "absent"
    try:
        act("up")
        data = view(lambda item: item["services"][0]["state"] == "running" and not item["running"])
        assert len(data["services"][0]["ports"]) == 1, json.dumps(data)
        act("logs", service="web")
        view(lambda item: "ready" in item["log"])
        act("stop", service="web")
        view(lambda item: item["services"][0]["state"] == "exited")
        act("run")
        data = view(lambda item: item["container"] and not item["running"])
        assert data["container"]["state"] == "running" and data["container"]["ports"]
        act("stop_container")
        view(lambda item: item["container"] is None)
    finally:
        try:
            act("down")
            view(lambda item: item["services"][0]["state"] == "absent")
        finally:
            containers.forget(task)
    left = ["docker", "images", "-q", "--filter", f"reference={task.docker_name}*"]
    assert not subprocess.run(left, capture_output=True, check=True).stdout
