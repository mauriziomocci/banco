"""A model never gets what is in an .env or in a key because Banco put it in a message."""

import json
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import SECRET, reply, run, wait_for
from tests.test_openai_engine import sequence
from tests.test_tools import write
from workbench.models import Comment, Message, Task
from workbench.services import git, handoff, modules
from workbench.services.review import reviews
from workbench.services.runtime import hub
from workbench.services.sessions import comments_prompt

pytestmark = pytest.mark.django_db(transaction=True)
KEY = f"KEY={SECRET}\n"
CODE = {"shop/services.py": "def validate(ticket):\n    return True\n"}


@pytest.fixture
def task(task: Task) -> Task:
    """In a project where git does not ignore an .env, and that has none yet."""
    root = Path(task.worktree)
    (root / ".env").unlink()
    (root / ".gitignore").write_text("*.log\n")
    run(root, "git", "commit", "-qam", "test: ignore no env")
    task.base_commit = git.head(task)[0]
    task.save()
    return task


@pytest.fixture
def reviewed(api, task, local, endpoint):
    """Ask for a review as the button does: what the model got, and what the person reads."""

    def ask(answer: str = "```review\n[]\n```") -> tuple[str, str]:
        endpoint.script = sequence(reply(answer))
        url = f"/api/tasks/{task.pk}"
        answered = api.post(f"{url}/review/", {"provider": local.pk}, format="json")
        assert answered.status_code == 200, answered.json()
        wait_for(lambda: task.pk not in reviews.running)
        data = api.get(f"{url}/").json()
        assert not data["reviewing"]
        return json.dumps(endpoint.requests), data["messages"][-1]["text"]

    return ask


def test_the_reviewer_does_not_get_an_env_that_git_does_not_ignore(task, reviewed) -> None:
    names = ".env", "shop/.env.local", 'we"ird.env', "sh[o]p.env"
    write(task.worktree, CODE | dict.fromkeys(names, KEY))
    got, said = reviewed()
    assert "+def validate(ticket):" in got
    assert SECRET not in got
    assert said.startswith("No problems found.")
    for name in names:
        assert f"- `{name}`" in said
    assert "shop/services.py" not in said


def _changed(root: Path) -> None:
    (root / ".env").write_text("KEY=other\n")


def _deleted(root: Path) -> None:
    (root / ".env").unlink()


def _renamed(root: Path) -> None:
    (root / ".env").rename(root / "notes.txt")
    (root / "notes.txt").write_text(f"{(root / 'notes.txt').read_text()}more\n")


def _became(root: Path) -> None:
    (root / "plain.txt").rename(root / "prod.env")
    (root / "prod.env").write_text(f"{(root / 'prod.env').read_text()}more\n")


@pytest.mark.parametrize(
    ("change", "name"),
    [(_changed, ".env"), (_deleted, ".env"), (_renamed, "notes.txt"), (_became, "prod.env")],
)
def test_nor_one_that_git_knows(task, reviewed, change, name) -> None:
    """A diff has the lines around the change too, and the ones that went away."""
    root = Path(task.worktree)
    lines = "".join(f"NAME_{number}=x\n" for number in range(9))
    write(task.worktree, {".env": lines + KEY, "plain.txt": f"{lines}# \n{KEY}"})
    run(root, "git", "add", "-Af")
    run(root, "git", "commit", "-qm", "test: env")
    Task.objects.filter(pk=task.pk).update(base_commit=git.head(task)[0])
    change(root)
    write(task.worktree, CODE)
    got, said = reviewed()
    assert "+def validate(ticket):" in got
    assert SECRET not in got
    assert f"- `{name}`" in said


def test_the_reviewer_is_told_not_to_open_them(task, reviewed) -> None:
    write(task.worktree, CODE | {"prod.env": KEY})
    got, _said = reviewed()
    assert "Do not open or search them: prod.env." in got


def test_an_example_is_given_and_nothing_is_said(task, reviewed) -> None:
    write(task.worktree, {".env.example": "KEY=change-me\n"})
    got, said = reviewed()
    assert "+KEY=change-me" in got and "Do not open" not in got
    assert said == "No problems found."


def test_the_name_of_one_is_not_a_pattern(task, reviewed) -> None:
    write(task.worktree, {"*.env": KEY, "example.env": "KEY=change-me\n"})
    got, said = reviewed()
    assert "+KEY=change-me" in got
    assert SECRET not in got and "- `*.env`" in said


def test_with_nothing_else_to_read_no_model_is_asked(task, reviewed, monkeypatch) -> None:
    told: list[int] = []
    monkeypatch.setattr(hub, "task_changed", told.append)
    write(task.worktree, {".env": KEY})
    got, said = reviewed()
    assert got == "[]"
    assert told == [task.pk]
    assert said.startswith("I did not give these files") and "- `.env`" in said


def test_a_review_that_fails_says_it_too(task, reviewed) -> None:
    write(task.worktree, CODE | {".env": KEY})
    _got, said = reviewed("I like it.")
    assert said.startswith("Review failed") and "- `.env`" in said


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        ".env.production",
        ".env-local",
        ".envrc",
        ".ENV",
        "deep/down/prod.env",
        "deep/.netrc",
        "redistribution.env",
        ".npmrc",
        ".pgpass",
        ".pypirc",
        "credentials.json",
        "id_rsa",
        "id_ed25519",
        "server.key",
        "server.pem",
        "store.p12",
        "store.pfx",
        "store.jks",
        "release.keystore",
        "example.pem",
    ],
)
def test_these_hold_secrets(name) -> None:
    assert modules.holds_secrets(name)


@pytest.mark.parametrize(
    "name",
    [
        ".env.example",
        ".env-sample",
        ".env.template",
        ".env.dist",
        "example.env",
        ".envoy.yaml",
        "environment.py",
        "id_rsa.pub",
        "shop/keys.py",
        ".env/readme.md",
    ],
)
def test_these_do_not(name) -> None:
    assert not modules.holds_secrets(name)


# --- the other texts that Banco writes for a model ------------------------------------------
def _comment(path: str) -> Comment:
    return Comment(path=path, line=1, line_text=KEY, body="Not in git, please.")


def test_a_comment_on_one_of_them_goes_without_the_line() -> None:
    """The reviewer may have read its name, and the page puts beside it the line it is on."""
    said = comments_prompt([_comment(".env"), _comment("shop/a.py")])
    assert said.count(SECRET) == 1
    assert "- .env:1\n  Not in git, please." in said
    assert f"- shop/a.py:1\n  Code: `KEY={SECRET}`\n  Not in git, please." in said


def test_the_summary_of_a_conversation_has_only_their_names(task) -> None:
    write(task.worktree, {".env": KEY})
    values: dict[str, Any] = {"task": task, "checkpoint": "a"}
    Message.objects.create(role=Message.Role.USER, text="Add the settings", **values)
    said = handoff.write(task, 60_000)
    assert "- .env: added" in said and SECRET not in said
