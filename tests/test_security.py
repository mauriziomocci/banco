"""Who can come in and what a project can reach. The defences of the databases are in their file."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.conf import settings as configuration
from django.core.cache import cache
from django.db import connection
from django.test import Client

from workbench.errors import WorkbenchError
from workbench.services.engines.openai import Toolbox, ToolError
from workbench.services.modules import safe_path
from workbench.services.shell import project_env
from workbench.views import can_sign_up

pytestmark = pytest.mark.django_db(transaction=True)
SIGN_UP = "/api/auth/signup/"
ACCOUNT = {"username": "other", "password": "correct-horse-9"}


# --- who can come in -----------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("origin", "host", "enters"),
    [
        ("http://localhost:8765", "localhost:8765", True),
        ("https://banco.example", "localhost:8765", True),
        ("http://localhost:3000", "localhost:8765", False),
        ("http://127.0.0.1:8765", "localhost:8765", False),
        ("http://evil.example", "localhost:8765", False),
        ("null", "localhost:8765", False),
        ("", "localhost:8765", False),
        # A name that answers with the address of this machine.
        ("http://evil.example:8765", "evil.example:8765", False),
    ],
)
async def test_only_the_pages_of_banco_open_the_live_connection(
    client, django_user_model, settings, origin, host, enters
) -> None:
    """Cookies do not know ports: any page served by this machine carries the one of Banco."""
    from config.asgi import application

    settings.CSRF_TRUSTED_ORIGINS = ["https://banco.example"]
    user = await sync_to_async(django_user_model.objects.create_user)("t", password="x")
    await sync_to_async(client.force_login)(user)
    cookie = f"{settings.SESSION_COOKIE_NAME}={client.cookies[settings.SESSION_COOKIE_NAME].value}"
    headers = {"host": host, "cookie": cookie, "origin": origin}
    socket = WebsocketCommunicator(
        application, "/ws/", [(k.encode(), v.encode()) for k, v in headers.items() if v]
    )
    assert (await socket.connect())[0] is enters
    await socket.disconnect()


def test_sign_up_closes_after_the_first_account(settings, django_user_model) -> None:
    django_user_model.objects.all().delete()
    settings.BANCO_SIGNUP, settings.BANCO_FIRST_SIGNUP = False, True
    assert Client().get("/api/auth/").json()["signup"] is True
    first = Client().post(SIGN_UP, ACCOUNT | {"username": "owner"}, "application/json")
    assert first.status_code == 200
    assert Client().post(SIGN_UP, ACCOUNT, "application/json").status_code == 409
    assert Client().get("/api/auth/").json()["signup"] is False
    assert django_user_model.objects.count() == 1


def test_two_first_accounts_do_not_pass_together(monkeypatch, settings, django_user_model) -> None:
    """The question and the answer are one transaction: a second request waits for the first."""
    settings.BANCO_SIGNUP, settings.BANCO_FIRST_SIGNUP = False, True
    together = []

    def looked(request) -> bool:
        together.append(connection.in_atomic_block)
        return can_sign_up(request)

    monkeypatch.setattr("workbench.views.can_sign_up", looked)
    assert Client().post(SIGN_UP, ACCOUNT, "application/json").status_code == 200
    assert together == [True]
    # The transaction takes the turn when it begins, not at its first write.
    assert configuration.DATABASES["default"]["OPTIONS"]["transaction_mode"] == "IMMEDIATE"


@pytest.mark.parametrize(
    ("variables", "expected"),
    [
        ({}, "False True"),
        ({"BANCO_SIGNUP": "1"}, "True True"),
        ({"BANCO_SIGNUP": "0"}, "False False"),
        ({"BANCO_HOST": "0.0.0.0"}, "False False"),
        ({"BANCO_HTTPS": "1"}, "False False"),
    ],
)
def test_who_starts_banco_decides_on_sign_up(tmp_path, variables, expected) -> None:
    code = "from config import settings; print(settings.BANCO_SIGNUP, settings.BANCO_FIRST_SIGNUP)"
    kept = {name: value for name, value in os.environ.items() if not name.startswith("BANCO_")}
    done = subprocess.run(
        [sys.executable, "-c", code],
        env=kept | {"BANCO_HOME": str(tmp_path)} | variables,
        cwd=configuration.BASE_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.stdout.strip() == expected, done.stderr


def test_a_header_does_not_reset_the_login_limit(django_user_model) -> None:
    cache.clear()
    wrong = {"username": "owner", "password": "wrong"}
    answers = [
        Client()
        .post("/api/auth/", wrong, "application/json", HTTP_X_FORWARDED_FOR=f"10.0.0.{number}")
        .status_code
        for number in range(12)
    ]
    cache.clear()
    assert answers[-1] == 429


def test_the_home_of_banco_is_private(tmp_path) -> None:
    """The launcher used to create it first, readable by the other users of the machine."""
    home = tmp_path / "shared"
    home.mkdir(mode=0o755)
    home.chmod(0o755)
    code = "import django; django.setup()"
    env = os.environ | {"BANCO_HOME": str(home), "DJANGO_SETTINGS_MODULE": "config.settings"}
    subprocess.run([sys.executable, "-c", code], env=env, cwd=configuration.BASE_DIR, check=True)
    assert home.stat().st_mode & 0o777 == 0o700


# --- files and commands --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "path", [".git/config", ".GIT/config", ".Git/hooks/pre-commit", ".git./config", "a/.GIT /x"]
)
def test_the_folder_of_git_is_closed_however_it_is_written(task, path) -> None:
    """On a Mac and on Windows .GIT opens .git, whose hooks run at the next command."""
    with pytest.raises(WorkbenchError):
        safe_path(task.worktree, path)
    box = Toolbox.__new__(Toolbox)
    box.root = Path(task.worktree).resolve()
    box.roots = [box.root]
    with pytest.raises(ToolError):
        box.path(path)


def test_project_commands_do_not_see_the_secrets_of_banco(tmp_path, monkeypatch) -> None:
    for name in ("BANCO_USER", "BANCO_PASSWORD", "BANCO_SECRET_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.setenv(name, "private")
    assert "private" not in project_env(str(tmp_path)).values()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
def test_a_file_that_cannot_be_written_says_why(api, task) -> None:
    file = Path(task.worktree) / "locked.txt"
    file.write_text("one\n")
    file.chmod(0o444)
    body = {"path": "locked.txt", "content": "two\n", "expected": "one\n"}
    answer = api.put(f"/api/tasks/{task.pk}/file/", body, format="json")
    assert answer.status_code == 409
    assert "check its permissions, then try again" in answer.json()["detail"]
