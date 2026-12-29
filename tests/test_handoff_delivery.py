"""When the handoff reaches the model: a new connection, a lost memory, a turn that died."""

import asyncio
import json
import shutil
import threading
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest

from tests.conftest import reply, wait_for
from tests.test_openai_engine import call, sequence
from tests.test_sessions import settled
from workbench.models import Message, Provider, Task
from workbench.services import handoff
from workbench.services.engines.base import (
    CHARS_PER_TOKEN,
    HANDOFF,
    PLANNING,
    RESTORED,
    EngineError,
)
from workbench.services.engines.claude import ClaudeEngine
from workbench.services.engines.openai import OpenAIEngine
from workbench.services.review import ReviewSink
from workbench.services.runtime import runtime
from workbench.services.sessions import TaskSink, manager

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


def test_a_folder_that_is_gone_does_not_stop_the_change(api, task, local, prompts) -> None:
    prompts("Decided.")
    ask(task, "Which error?")
    shutil.rmtree(task.worktree)
    # The page of a task without its folder is refused, and the change is made all the same.
    answer = api.patch(f"/api/tasks/{task.pk}/", {"provider": local.pk}, format="json")
    assert answer.status_code == 409
    task.refresh_from_db()
    assert task.provider == local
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
    told = sent(endpoint.requests[-1])
    assert told.count("Handoff of the conversation") == 1
    assert [told.count(text) for text in ("One", "Two", "Three", "Four")] == [1, 1, 1, 1]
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
    # Not for every conversation at once: git would read the folder of each of them.
    assert not rows(task)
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


# --- a conversation that is longer than the model can hold ---------------------------
COMPACTED = "The conversation was long and Claude Code summarized it to make room."
CUT = "The conversation is long: the model gets the recent part in full"


@pytest.mark.parametrize(
    ("text", "status"),
    [("compact", "idle"), ("compact not-logged-in", "failed"), ("compact slow job", "stopped")],
)
def test_after_a_compaction_the_next_message_brings_the_handoff(
    task, fake_claude, claude_home, text, status
) -> None:
    manager.send(task, text)
    if status == "stopped":
        wait_for(lambda: task.messages.filter(text="Working").exists())
        manager.stop(task.pk)
    settled(task, "failed" if status == "failed" else "idle")
    [row] = rows(task)
    assert row.text.startswith(COMPACTED)
    ask(task, "Again")
    ask(task, "Last")
    [session] = claude_home.rglob("*.jsonl")
    *_, again, last = [json.loads(line)["content"] for line in session.read_text().splitlines()]
    assert again.startswith(handoff.read(rows(task)[0]))
    assert last == "Last"
    assert len(rows(task)) == 1


def test_a_compaction_inside_an_agent_says_nothing(task, fake_claude) -> None:
    ask(task, "compact inside")
    assert not rows(task)


def test_a_compaction_of_a_conversation_deleted_meanwhile(task) -> None:
    pk = task.pk
    task.delete()
    handoff.compacted(pk)
    assert not Message.objects.exists()


def test_after_a_compaction_what_waits_is_not_told_as_done(task) -> None:
    for text in ("First", "Second"):
        Message.objects.create(task=task, role="user", text=text, checkpoint="a")
    Task.objects.filter(pk=task.pk).update(queue=["Second"])
    handoff.compacted(task.pk)
    [row] = rows(task)
    assert "First" in row.text and "Second" not in row.text


def test_a_review_that_compacts_says_nothing(task, fake_claude) -> None:
    sink = ReviewSink()
    runtime.run(sink.compacted())
    assert runtime.run(sink.overflow([])) == ""
    assert not rows(task)


def test_a_cut_brings_the_handoff_and_says_it_once(make_task, local, endpoint) -> None:
    local.context_tokens = 4_000
    local.save()
    task = make_task(provider=local)
    endpoint.script = lambda body: reply("Decided. " + "word " * 3_000)
    ask(task, "Request 0")
    endpoint.script = lambda body: reply("Done.")
    for number in range(1, 6):
        ask(task, f"Request {number}")
    [row] = rows(task)
    assert row.text.startswith(CUT)
    body = endpoint.requests[-1]["messages"]
    assert body[1]["content"].startswith("Handoff of the conversation")
    assert "Request 0" in body[1]["content"] and "Decided. word" in body[1]["content"]
    assert "Request 5" not in body[1]["content"]
    assert len(json.dumps(body)) < 4_000 * CHARS_PER_TOKEN * 0.75
    assert sum("Handoff of" in str(item["content"]) for item in body[1:]) == 1
    assert body[-1]["content"] == "Request 5"
    assert all(item.keys() <= {"role", "content", "tool_calls", "tool_call_id"} for item in body)
    assert not any(HANDOFF in item for item in task.history)
    # With more room the whole story is sent again, and nothing else.
    Provider.objects.filter(pk=local.pk).update(context_tokens=200_000)
    ask(task, "Request 6")
    body = endpoint.requests[-1]["messages"]
    assert body[1]["content"] == "Request 0"
    assert "Handoff of" not in sent(endpoint.requests[-1])


def test_the_handoff_of_a_cut_tells_what_was_cut(make_task, local, endpoint) -> None:
    """In a conversation longer than its handoff, nobody is told twice and nothing is missing."""
    local.context_tokens = 8_000
    local.save()
    task = make_task(provider=local)
    for number in range(12):
        endpoint.script = lambda body, number=number: reply(f"Answer {number}. " + "word " * 420)
        ask(task, f"Request {number}")
        messages = endpoint.requests[-1]["messages"]
        if not messages[1]["content"].startswith("Handoff of"):
            continue
        handed = messages[1]["content"]
        kept = [item["content"] for item in messages[2:] if item["role"] == "user"]
        first = number + 1 - len(kept)
        assert kept == [f"Request {item}" for item in range(first, number + 1)]
        assert not any(text in handed for text in kept)
        # The newest of the part that was cut is the last to be left out.
        assert f"Request {first - 1}\n" in handed
        assert f"Answer {first - 1}." in handed
    assert first > 1


def split(body: dict[str, Any]) -> tuple[str, list[str], list[str]]:
    """The handoff of a cut, then the requests and the answers the model still has in full."""
    _system, first, *rest = body["messages"]
    if not first["content"].startswith("Handoff of"):
        return "", [], []
    said = {
        role: [x["content"] for x in rest if x["role"] == role] for role in ("user", "assistant")
    }
    return first["content"], said["user"], [text.split(" word")[0] for text in said["assistant"]]


def around(task: Task, words: str) -> str:
    """Put the task where Banco adds words of its own to a request: what it writes before them."""
    if words == "plan":
        Task.objects.filter(pk=task.pk).update(plan_state="writing")
        return f"{PLANNING}\n"
    if words == "restored":
        task.messages.create(role="system", author="Banco", text="Restored.", checkpoint="abc")
        return f"{RESTORED}\n\n"
    return ""


WORDS = pytest.mark.parametrize("words", ["", "plan", "restored"])


@WORDS
def test_nothing_is_missing_after_a_turn_resumed(make_task, local, endpoint, words) -> None:
    """A turn resumed after a shutdown repeats its request, which the user wrote once."""
    local.context_tokens = 8_000
    local.save()
    task = make_task(provider=local)
    for number in range(9):
        endpoint.script = lambda body, number=number: reply(f"Answer {number}. " + "word " * 420)
        ask(task, f"Request {number}")
    # The server stops while the agent works on the last request.
    task.messages.create(role="user", text="Request 9", checkpoint="abc")
    before = around(task, words)
    said = {"role": "user", "content": f"{before}Request 9"}
    history = [*Task.objects.get(pk=task.pk).history, said]
    Task.objects.filter(pk=task.pk).update(
        history=history, status="working", active_prompt="Request 9"
    )
    endpoint.requests.clear()
    manager.recover()
    settled(task)
    handed, asked, _answers = split(endpoint.requests[-1])
    assert asked[-1].endswith("Request 9") and asked[-2] == f"{before}Request 9"
    last = int(asked[0].split()[1]) - 1
    assert f"Request {last}\n" in handed
    assert f"Answer {last}." in handed


@WORDS
def test_a_resumed_request_that_the_memory_has_is_one_of_the_past(
    api, task, local, endpoint, prompts, words
) -> None:
    prompts("First is done.", "Second is done.")
    ask(task, "First")
    ask(task, "Second")
    api.patch(f"/api/tasks/{task.pk}/", {"provider": local.pk}, format="json")
    [note] = rows(task)
    task.messages.create(role="user", text="Third", checkpoint="abc")
    said = f"{around(task, words)}Third"
    memory = [
        {"role": "user", "content": handoff.read(note), HANDOFF: note.pk},
        {"role": "user", "content": said},
    ]
    Task.objects.filter(pk=task.pk).update(history=memory, status="working", active_prompt="Third")
    endpoint.requests.clear()
    manager.recover()
    settled(task)
    told = [item["content"] for item in endpoint.requests[-1]["messages"][1:]]
    assert "First is done." in told[0] and "Second is done." in told[0]
    assert "Third" not in told[0] and told[1] == said and told[2].endswith("Third")


@WORDS
@pytest.mark.parametrize("claude", [True, False])
def test_a_request_that_died_at_once_is_asked_once(
    make_task, local, subscription, prompts, endpoint, claude, words
) -> None:
    """The server stopped before the engine gave a sign: the memory is empty, and the request that
    the resumed turn repeats is not one of the past."""
    received = prompts("Done.") if claude else []
    task = make_task(provider=subscription if claude else local)
    task.messages.create(role="user", text="First")
    task.messages.create(role="assistant", text="First is done.")
    task.messages.create(role="user", text="Second", checkpoint="abc")
    around(task, words)
    Task.objects.filter(pk=task.pk).update(status="working", active_prompt="Second")
    manager.recover()
    settled(task)
    sent = received or [item["content"] for item in endpoint.requests[-1]["messages"][1:]]
    text = "\n".join(sent)
    assert "First is done." in text
    assert text.count("Second") == 1


def test_what_the_model_keeps_of_a_queue_is_not_told_again(make_task, local, endpoint) -> None:
    """The room of the handoff is for what was cut, also when the requests waited in a queue."""
    local.context_tokens = 8_000
    local.save()
    task = make_task(provider=local)
    numbers = iter(range(12))

    def answer(body: dict[str, Any]) -> dict[str, Any]:
        number = next(numbers)
        if number % 2 == 0:
            manager.send(task, f"Request {number + 1}")
        return reply(f"Answer {number}. " + "word " * 420)

    endpoint.script = answer
    for number in range(0, 12, 2):
        ask(task, f"Request {number}")
    handoffs = [cut for body in endpoint.requests if (cut := split(body))[0]]
    assert handoffs
    for handed, asked, answers in handoffs:
        assert not [text for text in answers if text in handed]
        before = int(asked[0].split()[1]) - 1
        assert f"Request {before}\n" in handed
        assert f"Answer {before}." in handed


def test_a_cut_that_grows_in_the_turn_is_told_again(
    make_task, local, endpoint, monkeypatch
) -> None:
    """The steps of a long turn push out a request that was still there at its start."""
    local.context_tokens = 8_000
    local.save()
    task = make_task(provider=local)
    endpoint.script = lambda body: reply("word " * 300)
    for number in range(4):
        ask(task, f"Request {number}")
    steps = [reply("word " * 500, call("list_files", str(n), path=".")) for n in range(8)]
    endpoint.requests.clear()
    endpoint.script = sequence(*steps, reply("Done."))
    ask(task, "Request 4")
    for body in endpoint.requests:
        everything = sent(body)
        assert all(f"Request {number}" in everything for number in range(5))


def test_a_report_in_the_shape_of_a_handoff_is_not_one(task) -> None:
    text = handoff.row("Look at this.", "Handoff of the conversation")
    message = Message.objects.create(
        task=task, role=Message.Role.SYSTEM, author="Reviewer (x)", text=text
    )
    assert handoff.read(message) == ""
    assert handoff.pending(task) is None


def test_the_handoff_of_a_cut_is_written_once_in_a_turn(
    make_task, local, endpoint, monkeypatch
) -> None:
    local.context_tokens = 4_000
    local.save()
    task = make_task(provider=local)
    endpoint.script = lambda body: reply("word " * 3_000)
    ask(task, "Request 0")
    written = []
    original = handoff.cut
    monkeypatch.setattr(handoff, "cut", lambda *of: (written.append(of), original(*of))[1])
    endpoint.script = sequence(
        reply("", call("list_files", "a", path=".")),
        reply("", call("list_files", "b", path=".")),
        reply("Done."),
    )
    ask(task, "Look around")
    assert len(endpoint.requests) == 4
    assert written == [(task.pk, [{"role": "user", "content": "Look around"}])]


def test_a_cut_followed_by_an_error_leaves_one_copy(make_task, local, endpoint) -> None:
    local.context_tokens = 4_000
    local.save()
    task = make_task(provider=local)
    endpoint.script = lambda body: reply("word " * 3_000)
    ask(task, "Request 0")
    endpoint.script = lambda body: 400
    ask(task, "Dies", "failed")  # the first cut, and nothing happens after it
    assert len(rows(task)) == 1
    endpoint.script = lambda body: reply("ok")
    ask(task, "Again")
    body = endpoint.requests[-1]["messages"]
    assert sum("Handoff of" in str(item["content"]) for item in body[1:]) == 1
    assert len(rows(task)) == 1
    Provider.objects.filter(pk=local.pk).update(context_tokens=200_000)
    ask(task, "Last")
    assert "Handoff of" not in sent(endpoint.requests[-1])


def test_the_handoff_of_a_change_stays_after_a_cut(api, task, local, endpoint, prompts) -> None:
    prompts("Decided: a 409.")
    ask(task, "Which error?")
    local.context_tokens = 4_000
    local.save()
    api.patch(f"/api/tasks/{task.pk}/", {"provider": local.pk}, format="json")
    long = "word " * 700
    endpoint.script = lambda body: reply(long)
    for number in range(5):
        ask(task, f"Request {number}")
    changed, cut = rows(task)
    assert changed.text.startswith("From here")
    assert cut.text.startswith(CUT)
    assert sent(endpoint.requests[-1]).count("Handoff of") == 1
    Provider.objects.filter(pk=local.pk).update(context_tokens=200_000)
    ask(task, "Last")
    body = endpoint.requests[-1]["messages"]
    assert body[1]["content"] == handoff.read(changed)
    assert body[2]["content"] == "Request 0"


def test_an_agent_that_is_cut_says_nothing(make_task, local, endpoint, monkeypatch) -> None:
    task = make_task(provider=local)
    ask(task, "Request 0")
    ask(task, "Request 1")
    long = [{"role": "user", "content": "word " * 700} for _ in range(12)]
    job = manager_job(task, context_tokens=4_000)
    runtime.run(loop(job, TaskSink(task.pk, {}), long, agent="reviewer"))
    assert not rows(task)
    assert "Handoff of" not in sent(endpoint.requests[-1])


def manager_job(task: Task, **change: Any) -> Any:
    Task.objects.filter(pk=task.pk).update(queue=["x"])
    return replace(manager._next_job(task.pk), **change)


async def loop(job: Any, sink: Any, history: list[dict[str, Any]], agent: str) -> str:
    async with httpx.AsyncClient() as client:
        return await OpenAIEngine()._loop(client, job, sink, "System", history, 1, agent, "call")
