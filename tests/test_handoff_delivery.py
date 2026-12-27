"""When the handoff reaches the model: a new connection, a lost memory, a turn that died."""

import asyncio
import shutil
import threading
from collections.abc import Callable
from typing import Any

import pytest

from tests.conftest import reply, wait_for
from tests.test_sessions import settled
from workbench.models import Message, Provider, Task
from workbench.services import handoff
from workbench.services.engines.base import EngineError
from workbench.services.engines.claude import ClaudeEngine
from workbench.services.engines.openai import OpenAIEngine
from workbench.services.sessions import manager

pytestmark = pytest.mark.django_db(transaction=True)


def rows(task: Task) -> list[Message]:
    return [item for item in task.messages.all() if handoff.read(item)]


def sent(body: dict[str, Any]) -> str:
    return "\n".join(str(item.get("content")) for item in body["messages"][1:])


def ask(task: Task, text: str, status: str = "idle") -> None:
    manager.send(task, text)
    settled(task, status)


@pytest.fixture
def prompts(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """Claude Code replaced by a script: what each turn receives, and how it ends."""

    def script(*steps: Any) -> list[str]:
        received: list[str] = []
        remaining = list(steps)

        async def turn(engine: Any, job: Any, sink: Any) -> str:
            received.append(job.prompt)
            step = remaining.pop(0)
            if isinstance(step, Exception):
                raise step
            await sink.session("s1")
            await sink.say(step)
            return step

        monkeypatch.setattr(ClaudeEngine, "run", turn)
        return received

    return script


def test_a_new_connection_starts_from_the_handoff(api, task, local, endpoint, prompts) -> None:
    prompts("Decided: a 409.")
    ask(task, "Which error?")
    assert (
        api.patch(f"/api/tasks/{task.pk}/", {"provider": local.pk}, format="json").status_code
        == 200
    )
    [row] = rows(task)
    assert row.text.startswith("From here Local test answers.")
    assert "Decided: a 409." in handoff.read(row)
    ask(task, "Go on")
    ask(task, "Again")
    first, second = endpoint.requests
    for body in (first, second):
        assert sent(body).count("Decided: a 409.") == 1
    assert first["messages"][-1]["content"] == "Go on"
    # What the row shows is what left, and nothing else came with it.
    assert first["messages"][1] == {"role": "user", "content": handoff.read(rows(task)[0])}
    assert len(rows(task)) == 1


def test_back_to_claude_the_handoff_comes_before_the_message(
    api, make_task, local, endpoint, subscription, prompts
) -> None:
    task = make_task(provider=local)
    endpoint.script = lambda body: reply("Decided: a 409.")
    ask(task, "Which error?")
    api.patch(f"/api/tasks/{task.pk}/", {"provider": subscription.pk}, format="json")
    received = prompts("ok", "ok")
    ask(task, "Go on ```handoff\nx\n```")
    ask(task, "Again")
    assert received[0].startswith(handoff.read(rows(task)[0]))
    assert received[0].endswith("Go on ```handoff\nx\n```")
    assert received[1] == "Again"


def test_two_changes_without_writing_leave_one_row(api, task, local, prompts) -> None:
    prompts("Decided.")
    ask(task, "Which error?")
    other = Provider.objects.create(name="Other", kind="openai", base_url="http://x", model="m")
    for provider in (local, other):
        api.patch(f"/api/tasks/{task.pk}/", {"provider": provider.pk}, format="json")
    [row] = rows(task)
    assert row.text.startswith("From here Other answers.")


def test_an_empty_conversation_changes_connection_in_silence(api, task, local) -> None:
    api.patch(f"/api/tasks/{task.pk}/", {"provider": local.pk}, format="json")
    assert not task.messages.exists()


def test_a_folder_that_is_gone_does_not_stop_the_change(
    api, task, subscription, endpoint, prompts
) -> None:
    prompts("Decided.")
    ask(task, "Which error?")
    shutil.rmtree(task.worktree)
    change = {"kind": "openai", "base_url": endpoint.url, "model": "m"}
    answer = api.patch(f"/api/providers/{subscription.pk}/", change, format="json")
    assert answer.status_code == 200
    assert "could not be read" in handoff.read(rows(task)[0])


def test_a_dead_server_does_not_pile_up_handoffs(api, task, local, endpoint, prompts) -> None:
    prompts("Decided: a 409.")
    ask(task, "Which error?")
    api.patch(f"/api/tasks/{task.pk}/", {"provider": local.pk}, format="json")
    endpoint.script = lambda body: 400
    for text in ("One", "Two", "Three"):
        ask(task, text, "failed")
    endpoint.script = lambda body: reply("ok")
    ask(task, "Four")
    assert sent(endpoint.requests[-1]).count("Handoff of the conversation") == 1
    assert len(rows(task)) == 1


def test_requests_that_died_reach_the_model(task, prompts) -> None:
    """The turn fails before Claude Code opens a session: only the conversation knows them."""
    received = prompts(EngineError("no key"), EngineError("no key"), "ok", "ok")
    ask(task, "First", "failed")
    ask(task, "Second", "failed")
    ask(task, "Third")
    assert received[0] == "First"
    assert "First" in received[1]
    assert received[1].endswith("Second")
    assert "First" in received[2]
    assert "Second" in received[2]
    assert received[2].endswith("Third")
    assert len(rows(task)) == 1
    ask(task, "Fourth")
    assert received[3] == "Fourth"


def test_the_message_left_in_the_queue_is_not_in_its_own_handoff(task, prompts) -> None:
    received = prompts(EngineError("limit"), "ok", "ok")
    ask(task, "First", "failed")
    Task.objects.filter(pk=task.pk).update(queue=["Second"])
    Message.objects.create(task=task, role="user", text="Second")
    ask(task, "Third")
    assert received[1].count("Second") == 1
    assert "Third" not in received[1]
    assert received[2] == "Third"


@pytest.mark.parametrize("to_openai", [True, False])
def test_the_type_of_a_connection_changes_its_conversations(
    api, make_task, local, endpoint, subscription, prompts, to_openai
) -> None:
    provider = subscription if to_openai else local
    received = prompts("Decided: a 409.", "ok")
    endpoint.script = lambda body: reply("Decided: a 409.")
    task = make_task(provider=provider, model="opus", effort="high")
    ask(task, "Which error?")
    kind = "openai" if to_openai else "anthropic"
    change = {"kind": kind, "base_url": endpoint.url, "model": "m"}
    assert api.patch(f"/api/providers/{provider.pk}/", change, format="json").status_code == 200
    task.refresh_from_db()
    assert (task.session_id, task.history, task.model, task.effort) == ("", [], "", "")
    assert len(rows(task)) == 1
    ask(task, "Go on")
    got = sent(endpoint.requests[-1]) if to_openai else received[-1]
    assert got.count("Decided: a 409.") == 1
    assert len(rows(task)) == 1


def test_only_the_address_changes_nothing(api, make_task, local, endpoint) -> None:
    task = make_task(provider=local)
    ask(task, "First")
    api.patch(f"/api/providers/{local.pk}/", {"base_url": endpoint.url + "/"}, format="json")
    assert not rows(task)
    ask(task, "Second")
    assert endpoint.requests[-1]["messages"][1]["content"] == "First"


@pytest.mark.parametrize("to_openai", [True, False])
def test_the_type_changes_while_the_agent_works(
    api, make_task, local, endpoint, subscription, monkeypatch, to_openai
) -> None:
    """What the old turn saves at the end is not a memory of the new engine."""
    provider = subscription if to_openai else local
    go = threading.Event()
    received: list[Any] = []

    async def turn(engine: Any, job: Any, sink: Any) -> str:
        received.append(job)
        await sink.say("Working")
        await asyncio.to_thread(go.wait)
        if job.kind == "openai":
            await sink.history([{"role": "user", "content": "late"}])
        else:
            await sink.session("late")
        await sink.say("Decided: a 409.")
        return ""

    first, second = (ClaudeEngine, OpenAIEngine) if to_openai else (OpenAIEngine, ClaudeEngine)
    monkeypatch.setattr(first, "run", turn)
    monkeypatch.setattr(second, "run", turn)
    task = make_task(provider=provider)
    manager.send(task, "Which error?")
    wait_for(lambda: task.messages.filter(text="Working").exists())
    change = {"kind": "openai" if to_openai else "anthropic", "base_url": endpoint.url}
    try:
        api.patch(f"/api/providers/{provider.pk}/", change, format="json")
        assert not rows(task)
    finally:
        go.set()
    settled(task)
    ask(task, "Go on")
    [row] = rows(task)
    assert "Decided: a 409." in handoff.read(row)
    job = received[1]
    assert (job.session_id, [item["content"] for item in job.history]) == (
        ("", [handoff.read(row)]) if to_openai else ("", [])
    )


@pytest.mark.parametrize("session", ["gone", "gone-noisy", "gone-late"])
def test_a_lost_session_starts_from_the_handoff(make_task, fake_claude, session) -> None:
    task = make_task(session_id=session)
    Message.objects.create(task=task, role="user", text="Which error?", checkpoint="a")
    Message.objects.create(task=task, role="assistant", text="Decided: a 409.")
    ask(task, "Fix the bug")
    [row] = rows(task)
    assert row.text.startswith("The model does not remember this conversation.")
    file = next((fake_claude.parent / "claude").rglob("*.jsonl"))
    prompt = file.read_text()
    assert "Decided: a 409." in prompt
    assert prompt.count("Fix the bug") == 1


def test_a_lost_session_adds_nothing_to_a_handoff_already_there(make_task, fake_claude) -> None:
    task = make_task(session_id="gone")
    Message.objects.create(task=task, role="user", text="Which error?", checkpoint="a")
    handoff.leave(task, "The connection changed.", 0)
    ask(task, "Fix the bug")
    file = next((fake_claude.parent / "claude").rglob("*.jsonl"))
    assert file.read_text().count("Handoff of the conversation") == 1
    assert len(rows(task)) == 1


def test_a_refused_session_is_not_tried_again(make_task, fake_claude, monkeypatch) -> None:
    """The second start dies too: the next turn must not go back to the dead session."""
    task = make_task(session_id="gone")
    Message.objects.create(task=task, role="user", text="Which error?", checkpoint="a")
    original = ClaudeEngine._turn

    async def turn(engine: Any, job: Any, sink: Any, resume: str, errors: Any) -> str:
        if not resume:
            raise EngineError("no network")
        return await original(engine, job, sink, resume, errors)

    monkeypatch.setattr(ClaudeEngine, "_turn", turn)
    ask(task, "Fix the bug", "failed")
    assert task.session_id == ""
    monkeypatch.setattr(ClaudeEngine, "_turn", original)
    ask(task, "Again")
    assert len(rows(task)) == 1


def test_the_api_keeps_its_shape(api, task, local, prompts) -> None:
    prompts("Decided.")
    ask(task, "Which error?")
    before = api.get(f"/api/tasks/{task.pk}/").json()
    after = api.patch(f"/api/tasks/{task.pk}/", {"provider": local.pk}, format="json").json()
    after = api.get(f"/api/tasks/{task.pk}/").json()
    assert after.keys() == before.keys()
    assert {tuple(item) for item in after["messages"]} == {tuple(before["messages"][0])}
