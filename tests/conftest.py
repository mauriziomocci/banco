"""Fixtures: a throwaway home, a real git repository, and stand-ins for the model endpoints."""

import json
import random
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from workbench.models import Project, Provider, Task
from workbench.services import git

# What is written in a file of the user that a model must not get.
SECRET = "PRIVATE-7b1e"
SERVICES = """\
from shop.models import Ticket


def validate(ticket: Ticket) -> bool:
    ticket.used = True
    return True
"""
MODELS = "class Ticket:\n    used = False\n"
TEST = """\
from shop.models import Ticket
from shop.services import validate


def test_second_validation_is_rejected():
    ticket = Ticket()
    assert validate(ticket)
    assert not validate(ticket)
"""


def run(cwd: Path, *args: str) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout


def wait_for(condition: Callable[[], Any], timeout: float = 30) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if result := condition():
            return result
        time.sleep(0.05)
    raise AssertionError("Condition not met in time")


@contextmanager
def serving(handler: type[BaseRequestHandler]) -> Iterator[int]:
    """Answer on a free port of this machine, and give its number.

    Not an HTTPServer: it asks the DNS for the name of this machine, which may take half a minute.
    """
    with ThreadingTCPServer(("127.0.0.1", 0), handler) as server:
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server.server_address[1]
        server.shutdown()


@pytest.fixture(autouse=True)
def home(settings: Any, tmp_path: Path) -> Path:
    settings.BANCO_HOME = tmp_path / "home"
    settings.BANCO_HOME.mkdir()
    return settings.BANCO_HOME


@pytest.fixture(autouse=True)
def claude_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where Claude Code keeps its sessions: never the folder of who runs the tests."""
    path = tmp_path / "claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(path))
    return path


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "shop-api"
    (root / "shop").mkdir(parents=True)
    (root / "tests").mkdir()
    for name, content in {
        "shop/__init__.py": "",
        "shop/services.py": SERVICES,
        "shop/models.py": MODELS,
        "tests/test_services.py": TEST,
        ".gitignore": ".env\n__pycache__/\n.pytest_cache/\n",
        "pytest.ini": "[pytest]\npythonpath = .\n",
    }.items():
        (root / name).write_text(content)
    (root / ".env").write_text("TOKEN=local\n")
    run(root, "git", "init", "-q", "-b", "main")
    run(root, "git", "config", "user.email", "dev@example.com")
    run(root, "git", "config", "user.name", "Dev")
    run(root, "git", "add", "-A")
    run(root, "git", "commit", "-qm", "chore: start")
    return root


@pytest.fixture
def project(transactional_db: None, repo: Path) -> Project:
    return Project.objects.create(
        name="shop", path=str(repo), base_branch="main", checks=["python -m pytest -q"]
    )


@pytest.fixture
def subscription(transactional_db: None) -> Provider:
    provider, _ = Provider.objects.get_or_create(
        kind="subscription", defaults={"name": "Abbonamento Claude", "is_default": True}
    )
    return provider


@pytest.fixture
def make_task(project: Project, subscription: Provider) -> Callable[..., Task]:
    def make(**values: Any) -> Task:
        location = git.create_worktree(project, values.get("title", "Fix validation"), "abc12")
        fields = {"project": project, "provider": subscription, "title": "Fix validation"}
        return Task.objects.create(**(fields | values | location))

    return make


@pytest.fixture
def task(make_task: Callable[..., Task]) -> Task:
    return make_task()


@pytest.fixture
def docker_task(make_task: Callable[..., Task]) -> Task:
    """Names in Docker come from the number of a task: no Banco here ever gets to this one."""
    return make_task(pk=random.randint(10**12, 10**13))


@pytest.fixture
def service():
    """A server that answers from a table and remembers what it was asked."""

    class Handler(BaseHTTPRequestHandler):
        def reply(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size)) if size else None
            state.seen.append((self.command, self.path, body, dict(self.headers)))
            status, data = 404, {"errorMessages": ["no"]}
            for (method, part), answer in state.answers.items():
                if method == self.command and part in self.path:
                    status, data = answer
            if status is None:  # no answer: silent for so many seconds, then it hangs up
                time.sleep(data)
                return
            payload = b"" if data is None else json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_DELETE = reply

        def log_message(self, *args: object) -> None: ...

    state = type("State", (), {"answers": {}, "seen": []})()
    with serving(Handler) as port:
        state.url = f"http://127.0.0.1:{port}"
        yield state


@pytest.fixture
def api(transactional_db: None) -> APIClient:
    client = APIClient()
    client.force_authenticate(get_user_model().objects.create_user("dev", password="correct-horse"))
    return client


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The scripted CLI logs every start here: arguments, folder and credentials."""
    log = tmp_path / "claude.log"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    return log


def reply(text: str = "", *calls: dict[str, Any]) -> dict[str, Any]:
    return {"role": "assistant", "content": text} | ({"tool_calls": list(calls)} if calls else {})


class Endpoint:
    def __init__(self) -> None:
        self.script: Callable[[dict[str, Any]], Any] = lambda body: reply("done")
        self.requests: list[dict[str, Any]] = []
        self.headers: list[str] = []


@pytest.fixture
def endpoint() -> Iterator[Endpoint]:
    state = Endpoint()

    class Handler(BaseHTTPRequestHandler):
        def answer(self, code: int, data: Any) -> None:
            payload = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            self.answer(200, {"data": [{"id": "qwen3-coder"}, {"id": "gemma"}]})

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append(body)
            state.headers.append(self.headers["Authorization"])
            result = state.script(body)
            if isinstance(result, int):
                self.answer(result, {"error": "busy"})
            else:
                self.answer(200, {"choices": [{"message": result}]})

        def log_message(self, *args: Any) -> None: ...

    with serving(Handler) as port:
        state.url = f"http://127.0.0.1:{port}/v1"  # type: ignore[attr-defined]
        yield state


@pytest.fixture
def local(transactional_db: None, endpoint: Endpoint) -> Provider:
    return Provider.objects.create(
        name="Local test", kind="openai", base_url=endpoint.url, model="qwen3-coder"
    )


@pytest.fixture
def link(tmp_path: Path) -> Callable[..., Path]:
    """Puts in a project a link to a file that is not in it."""

    def make(root: str | Path, name: str, text: str = SECRET) -> Path:
        private, place = tmp_path / "private" / Path(name).name, Path(root, name)
        private.parent.mkdir(exist_ok=True)
        private.write_text(text)
        place.parent.mkdir(parents=True, exist_ok=True)
        place.symlink_to(private)
        return place

    return make
