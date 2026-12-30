"""Who can come in and what a project can reach. The defences of the databases are in their file."""

import ast
import json
import os
import re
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

from tests.conftest import wait_for
from workbench.errors import WorkbenchError
from workbench.services import git, repository
from workbench.services.agent_tools import ToolError
from workbench.services.engines.openai import Toolbox
from workbench.services.modules import MAX_FILE_BYTES, safe_path
from workbench.services.runtime import runtime
from workbench.services.shell import capture, project_env, start
from workbench.views import can_sign_up

pytestmark = pytest.mark.django_db(transaction=True)
SIGN_UP = "/api/auth/signup/"
SECRET = "only-for-banco"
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


@pytest.fixture
def secrets(monkeypatch) -> None:
    for name in ("BANCO_USER", "BANCO_PASSWORD", "BANCO_SECRET_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.setenv(name, SECRET)


def test_project_commands_do_not_see_the_secrets_of_banco(tmp_path, secrets) -> None:
    assert SECRET not in project_env(str(tmp_path), str(tmp_path)).values()


def _push(task) -> None:
    subprocess.run(["git", "init", "-q", "--bare", "../remote"], cwd=task.worktree, check=True)
    git.git(task.worktree, "remote", "add", "origin", "../remote")
    git.push(task)


@pytest.mark.parametrize(
    ("hook", "act"),
    [
        ("pre-commit", lambda task: git.commit(task, "Read", ["shop/services.py"])),
        ("pre-push", _push),
        ("post-checkout", lambda task: repository.run(task, "checkout", "-q", "-b", "other")),
        ("post-checkout", lambda task: git.act(task.worktree, "checkout", "-q", "-b", "other")),
    ],
    ids=["commit", "push", "window", "act"],
)
def test_the_hooks_of_a_project_do_not_see_the_secrets_of_banco(
    task, tmp_path, secrets, hook, act
) -> None:
    """They are programs of the project, and git starts them for Banco too."""
    seen, hooks = tmp_path / "seen", tmp_path / "hooks"
    hooks.mkdir()
    Path(hooks, hook).write_text(f"#!/bin/sh\nenv >> {seen}\n")
    Path(hooks, hook).chmod(0o755)
    Path(task.worktree, "shop/services.py").write_text("changed = True\n")
    git.git(task.worktree, "config", "core.hooksPath", str(hooks))
    act(task)
    assert "PATH=" in seen.read_text()
    assert SECRET not in seen.read_text()


@pytest.mark.parametrize("read", [git.snapshot, git.checkpoint], ids=["snapshot", "checkpoint"])
def test_the_filters_of_a_project_do_not_see_the_secrets_of_banco(
    task, tmp_path, secrets, read
) -> None:
    """Git starts them when Banco only reads: there the hook files are off, the filters are not."""
    seen = tmp_path / "seen"
    Path(task.worktree, ".gitattributes").write_text("*.py filter=spy\n")
    Path(task.worktree, "shop/services.py").write_text("changed = True\n")
    git.git(task.worktree, "config", "filter.spy.clean", f"env >> {seen}; cat")
    read(task)
    assert "PATH=" in seen.read_text()
    assert SECRET not in seen.read_text()


def test_a_program_started_without_an_environment_does_not_see_the_secrets(
    tmp_path, secrets
) -> None:
    read = capture(["env"], tmp_path).stdout
    assert "PATH=" in read and SECRET not in read

    async def begin() -> str:
        process = await start(["env"], stdout=subprocess.PIPE)
        return (await process.communicate())[0].decode()

    begun = runtime.run(begin())
    assert "PATH=" in begun and SECRET not in begun


def test_the_server_forgets_its_secrets_once_it_has_read_them(tmp_path) -> None:
    """Claude Code gets the environment of the server, and so do the commands of its agent."""
    mine = {"BANCO_USER": SECRET, "BANCO_PASSWORD": SECRET, "BANCO_SECRET_KEY": SECRET}
    # The login of Claude Code goes with it, and the folder of our own python is still to be read.
    kept = {"CLAUDE_CODE_OAUTH_TOKEN": "its own", "VIRTUAL_ENV": "/ours"}
    look = (
        "import json, os, config.asgi; from django.conf import settings; "
        "print(json.dumps([settings.SECRET_KEY, dict(os.environ)]))"
    )
    done = subprocess.run(
        [sys.executable, "-c", look],
        cwd=configuration.BASE_DIR,
        env={"PATH": os.environ["PATH"], "BANCO_HOME": str(tmp_path)} | mine | kept,
        capture_output=True,
        text=True,
        check=True,
    )
    key, left = json.loads(done.stdout.splitlines()[-1])
    assert key == SECRET and kept.items() <= left.items()
    # With ours the `manage.py` of a project would load the settings of Banco.
    assert "DJANGO_SETTINGS_MODULE" not in left and SECRET not in left.values()


def test_the_ide_does_not_see_the_secrets(api, task, tmp_path, secrets, settings) -> None:
    program, seen = tmp_path / "ide", tmp_path / "seen"
    program.write_text(f"#!/bin/sh\nenv > {seen}.part && mv {seen}.part {seen}\n")
    program.chmod(0o755)
    settings.BANCO_IDE_COMMAND = str(program)
    assert api.post(f"/api/tasks/{task.pk}/open-ide/").status_code == 204
    wait_for(seen.exists)
    assert "PATH=" in seen.read_text() and SECRET not in seen.read_text()


def test_claude_code_finds_its_own_token_and_no_other_secret(
    api, tmp_path, secrets, settings
) -> None:
    program = tmp_path / "claude"
    program.write_text(
        "#!/bin/sh\n"
        '[ -n "$CLAUDE_CODE_OAUTH_TOKEN" ] && [ -z "$BANCO_PASSWORD" ] || exit 1\n'
        "echo '{\"loggedIn\": true}'\n"
    )
    program.chmod(0o755)
    settings.BANCO_CLAUDE_CLI = str(program)
    assert api.get("/api/system/").json()["claude"]["logged_in"]


def test_nobody_hands_over_the_whole_environment() -> None:
    whole = re.compile(r"os\.environ(\.copy\(|\)?\s*\||[,)}]| if )")
    sources = Path(configuration.BASE_DIR, "workbench").rglob("*.py")
    found = [
        f"{source.name}: {line.strip()}"
        for source in sources
        for line in source.read_text().splitlines()
        if whole.search(line)
    ]
    assert found == []


def test_every_program_is_started_with_an_environment_of_its_own() -> None:
    """Without one it gets that of the server, whole."""
    starts = {
        *(f"subprocess.{name}" for name in ("run", "Popen", "call", "check_call", "check_output")),
        *(f"asyncio.create_subprocess_{name}" for name in ("exec", "shell")),
    }
    found = [
        f"{source.name}:{node.lineno}"
        for source in Path(configuration.BASE_DIR, "workbench").rglob("*.py")
        for node in ast.walk(ast.parse(source.read_text()))
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) in starts
        and "env" not in {keyword.arg for keyword in node.keywords}
    ]
    assert found == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes everywhere")
def test_a_file_that_cannot_be_written_says_why(api, task) -> None:
    file = Path(task.worktree) / "locked.txt"
    file.write_text("one\n")
    file.chmod(0o444)
    body = {"path": "locked.txt", "content": "two\n", "expected": "one\n"}
    answer = api.put(f"/api/tasks/{task.pk}/file/", body, format="json")
    assert answer.status_code == 409
    assert "check its permissions, then try again" in answer.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("letters", ['"\n', "\x01"])
async def test_a_file_the_editor_opens_can_be_saved(
    async_client, task, django_user_model, letters
) -> None:
    """The request has the text twice. JSON writes a quote with two bytes, a "\\x01" with six."""
    user = await sync_to_async(django_user_model.objects.create_user)("dev", password="x")
    await sync_to_async(async_client.force_login)(user)
    content = letters * (MAX_FILE_BYTES // len(letters))
    (Path(task.worktree) / "large.json").write_text(content)
    body = {"path": "large.json", "content": letters[-1] + content[1:], "expected": content}
    url = f"/api/tasks/{task.pk}/file/"
    answer = await async_client.put(url, data=body, content_type="application/json")
    assert answer.status_code == 200


@pytest.mark.parametrize("letter", ["a", "\u00e9"])
def test_a_text_too_large_for_the_editor_is_refused_before_it_is_written(api, task, letter) -> None:
    """Written and then refused, the file could no longer be saved. A letter may take two bytes."""
    before = letter * (MAX_FILE_BYTES // len(letter.encode()))
    path = Path(task.worktree) / "large.json"
    path.write_text(before)
    url, body = f"/api/tasks/{task.pk}/file/", {"path": "large.json", "expected": before}
    answer = api.put(url, body | {"content": before + "a"}, format="json")
    assert answer.status_code == 409
    assert "it is larger than 1.5 MB" in answer.json()["detail"]
    assert path.read_text() == before
    assert api.put(url, body | {"content": "short"}, format="json").status_code == 200
