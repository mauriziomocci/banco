"""The commands of manage.py that start Banco and sign in to Claude."""

import io
import os
import sys

import pytest
from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command

pytestmark = pytest.mark.django_db
USER = "workbench.management.commands.ensure_user"


@pytest.fixture
def first_run(monkeypatch) -> pytest.MonkeyPatch:
    for name in ("BANCO_USER", "BANCO_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    return monkeypatch


def ensure() -> str:
    out = io.StringIO()
    call_command("ensure_user", stdout=out)
    return out.getvalue()


def test_the_first_user_comes_from_the_environment(first_run) -> None:
    first_run.setenv("BANCO_USER", "dev")
    first_run.setenv("BANCO_PASSWORD", "correct-horse-9")
    assert ensure() == ""
    user = get_user_model().objects.get()
    assert user.username == "dev" and user.is_superuser and user.check_password("correct-horse-9")
    first_run.setenv("BANCO_USER", "other")
    ensure()
    assert get_user_model().objects.get() == user  # only the first time


def test_a_weak_password_makes_no_user(first_run) -> None:
    first_run.setenv("BANCO_USER", "dev")
    first_run.setenv("BANCO_PASSWORD", "123")
    with pytest.raises(CommandError, match="too short"):
        ensure()
    assert not get_user_model().objects.exists()


def test_with_sign_up_open_the_page_makes_the_user(first_run, settings) -> None:
    settings.BANCO_SIGNUP = True
    assert "on the page of Banco" in ensure()
    assert not get_user_model().objects.exists()


def test_with_sign_up_closed_somebody_must_say_who(first_run, settings) -> None:
    settings.BANCO_SIGNUP = False
    with pytest.raises(CommandError, match="set BANCO_USER and BANCO_PASSWORD"):
        ensure()
    asked = []
    first_run.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    first_run.setattr(f"{USER}.call_command", lambda *name, **values: asked.append((name, values)))
    assert "create your user" in ensure()
    assert asked == [(("createsuperuser",), {"email": ""})]


def test_the_sign_in_to_claude_uses_the_cli_of_banco(monkeypatch) -> None:
    started = []
    monkeypatch.setattr(os, "execvp", lambda *words: started.append(words))
    monkeypatch.setattr("workbench.management.commands.claude_login.claude_cli", lambda: "/its/cli")
    call_command("claude_login")
    assert started == [("/its/cli", ["/its/cli", "auth", "login"])]
