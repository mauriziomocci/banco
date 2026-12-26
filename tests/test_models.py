"""The models one can choose: their version, their levels of effort, and the level of a task."""

import json

import pytest

from workbench.models import Provider, Task
from workbench.services import vault
from workbench.services.engines import claude
from workbench.services.sessions import manager

from .test_sessions import settled

pytestmark = pytest.mark.django_db(transaction=True)
LEVELS = ["low", "medium", "high", "xhigh", "max"]


@pytest.fixture(autouse=True)
def forget_the_list():
    claude.forget_models()
    yield
    claude.forget_models()


def models(api, provider: Provider):
    return api.get(f"/api/providers/{provider.pk}/models/")


def starts(log) -> list[list[str]]:
    return [json.loads(line)["args"] for line in log.read_text().splitlines()]


def test_claude_says_its_versions_and_levels(api, subscription) -> None:
    """They come from the CLI in use: written here they would be false at its next release.

    The first is nobody's choice: the settings of Claude Code may name a model, so it has no name.
    """
    assert models(api, subscription).json() == [
        {"id": "", "name": "", "efforts": LEVELS},
        {"id": "opus", "name": "Opus 5.6", "efforts": LEVELS},
        {"id": "old", "name": "Haiku 4.5", "efforts": []},
        {"id": "odd", "name": "Something else", "efforts": ["low"]},
    ]


def test_the_list_of_claude_is_asked_once(api, subscription, fake_claude) -> None:
    assert models(api, subscription).json() == models(api, subscription).json()
    assert len(starts(fake_claude)) == 1


def test_a_cli_that_does_not_answer_is_told(api, subscription, settings) -> None:
    settings.BANCO_CLAUDE_CLI = "/nowhere/claude"
    answer = models(api, subscription)
    assert (answer.status_code, "Cannot read the models" in answer.json()["detail"]) == (409, True)


def test_a_cli_that_refuses_to_start_is_told(api, subscription, monkeypatch) -> None:
    """The SDK raises a bare Exception when the CLI answers with an error."""
    monkeypatch.setenv("FAKE_CLAUDE_REFUSES", "1")
    answer = models(api, subscription)
    assert (answer.status_code, "not today" in answer.json()["detail"]) == (409, True)


def test_a_cli_that_says_nothing_is_told(api, subscription, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_SILENT", "1")
    monkeypatch.setattr(claude, "MODELS_WAIT", 0.5)
    answer = models(api, subscription)
    assert (answer.status_code, "no answer" in answer.json()["detail"]) == (409, True)


def test_the_key_of_a_connection_asks_for_its_models(api, fake_claude) -> None:
    """Without one, Claude Code would answer for the login of this machine."""
    provider = Provider.objects.create(name="API", kind="anthropic")
    answer = models(api, provider)
    assert (answer.status_code, "API key is missing" in answer.json()["detail"]) == (409, True)
    assert not fake_claude.exists()
    vault.put(provider.pk, "test-key")
    assert models(api, provider).status_code == 200
    [start] = [json.loads(line) for line in fake_claude.read_text().splitlines()]
    assert start["env"]["ANTHROPIC_API_KEY"] == "test-key"


def test_the_level_reaches_claude(api, make_task, subscription, fake_claude) -> None:
    task = make_task(provider=subscription)
    assert api.get(f"/api/tasks/{task.pk}/").json()["effort"] == ""
    manager.send(task, "Say hello")
    settled(task, "idle")
    assert "--effort" not in " ".join(starts(fake_claude)[-1])
    saved = api.patch(f"/api/tasks/{task.pk}/", {"effort": "xhigh"}, format="json")
    assert saved.json()["effort"] == "xhigh"
    task.refresh_from_db()
    manager.send(task, "Say hello")
    settled(task, "idle")
    assert "--effort xhigh" in " ".join(starts(fake_claude)[-1]).replace("=", " ")


def test_only_the_levels_that_exist(api, task) -> None:
    answer = api.patch(f"/api/tasks/{task.pk}/", {"effort": "huge"}, format="json")
    assert answer.status_code == 400


def test_a_connection_without_levels_takes_none(api, make_task) -> None:
    """A local server may refuse a request that carries a level."""
    local = Provider.objects.create(name="Local", kind="openai", base_url="http://127.0.0.1:9/v1")
    task = make_task(provider=local)
    answer = api.patch(f"/api/tasks/{task.pk}/", {"effort": "high"}, format="json")
    assert answer.status_code == 409
    assert answer.json()["detail"] == "This connection does not say which levels it accepts."
    assert Task.objects.get(pk=task.pk).effort == ""


def test_another_connection_starts_without_level(api, make_task, subscription) -> None:
    task = make_task(provider=subscription, effort="max")
    local = Provider.objects.create(name="Local", kind="openai", base_url="http://127.0.0.1:9/v1")
    api.patch(f"/api/tasks/{task.pk}/", {"provider": local.pk, "model": ""}, format="json")
    task.refresh_from_db()
    assert (task.provider_id, task.effort) == (local.pk, "")
