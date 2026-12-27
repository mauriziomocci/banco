"""Fixtures: a throwaway home, a real git repository, and stand-ins for the model endpoints."""

import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from typing import Any

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from workbench.models import Project, Provider, Task
from workbench.services import git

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
