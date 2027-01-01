"""What "for the whole turn" grants: the same thing again, and nothing after the turn."""

import asyncio
import threading
from collections import deque
from pathlib import Path

import pytest
from django.db import DatabaseError

from workbench.models import Approval, Task
from workbench.services import agent_tools
from workbench.services.engines import claude
from workbench.services.engines.base import Decision
from workbench.services.engines.claude import ClaudeEngine
from workbench.services.engines.openai import Toolbox
from workbench.services.runtime import runtime
from workbench.services.sessions import TaskSink, manager

from .conftest import wait_for
from .test_sessions import settled

RUN = {"command": "make deploy"}
EVALUATE = {"expression": "total * 2"}
FILE = {"file_path": "/work/app.py", "content": "x"}


class Answers(dict[int, asyncio.Future[Decision]]):
    """Whoever answers says yes at once, and for the whole turn when asked to."""

    def __init__(self, *, always: bool) -> None:
        self.always = always

    def __setitem__(self, key: int, value: asyncio.Future[Decision]) -> None:
        value.set_result(Decision(True, always=self.always))
        super().__setitem__(key, value)


def asked(sink: TaskSink, *requests: tuple[str, dict]) -> int:
    """How many of the requests reach the user."""
    for tool, payload in requests:
        assert runtime.run(sink.ask(tool, payload)).allowed
    return Approval.objects.count()


@pytest.mark.parametrize(
    ("first", "then"),
    [
        (("Bash", RUN), ("Bash", RUN)),
        (("Bash", RUN | {"description": "Deploy"}), ("Bash", RUN | {"description": "Again"})),
        (("run_command", RUN), ("run_command", RUN)),
        (("debug_evaluate", EVALUATE), ("debug_evaluate", EVALUATE)),
        (("Write", FILE), ("Edit", {"file_path": "/work/app.py", "old_string": "x"})),
        (("write_file", {"path": "app.py"}), ("edit_file", {"path": "app.py", "old_text": "x"})),
    ],
)
def test_the_same_thing_is_not_asked_twice(task, first, then) -> None:
    assert asked(TaskSink(task.pk, Answers(always=True)), first, then) == 1


@pytest.mark.parametrize(
    ("first", "then"),
    [
        (("Bash", RUN), ("Bash", {"command": "rm -rf ."})),
        (("Bash", RUN), ("Bash", RUN | {"dangerouslyDisableSandbox": True})),
        (("run_command", RUN), ("run_command", {"command": "make deploy-production"})),
        (("Write", FILE), ("Write", FILE | {"file_path": "/etc/hosts"})),
        (("debug_start", {"program": "a.py"}), ("debug_evaluate", EVALUATE)),
        (("debug_evaluate", EVALUATE), ("debug_evaluate", {"expression": "os.remove('x')"})),
        (("debug_evaluate", EVALUATE), ("debug_evaluate", EVALUATE | {"frame": 2})),
        (("WebFetch", {"url": "https://a.example"}), ("WebFetch", {"url": "https://b.example"})),
        (("mcp__log__add", {"description": "A"}), ("mcp__log__add", {"description": "B"})),
    ],
)
def test_another_thing_is_asked(task, first, then) -> None:
    assert asked(TaskSink(task.pk, Answers(always=True)), first, then) == 2


def test_a_plain_yes_is_for_once(task) -> None:
    assert asked(TaskSink(task.pk, Answers(always=False)), ("Bash", RUN), ("Bash", RUN)) == 2


def test_the_next_turn_asks_again(api, task, fake_claude) -> None:
    for turn in range(1, 3):
        manager.send(task, "run the command")
        approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
        api.post(f"/api/approvals/{approval.pk}/", {"allow": True, "always": True}, format="json")
        settled(task)
        assert Approval.objects.count() == turn


def test_the_other_models_ask_for_every_command(task) -> None:
    """One yes to a command used to open the way to all of them."""
    task.queue = ["x"]
    task.save()
    box = Toolbox(manager._next_job(task.pk), TaskSink(task.pk, Answers(always=True)), set())
    for command in ("true", "true", "echo other"):
        runtime.run(box.run_command(command))
    assert Approval.objects.count() == 2


@pytest.mark.parametrize("mode", ["acceptEdits", "default"])
def test_claude_asks_before_evaluating_in_the_debugger(api, task, fake_claude, mode) -> None:
    """An expression may do whatever a command can: the yes to the debugger does not cover it."""
    Task.objects.filter(pk=task.pk).update(permission_mode=mode)
    manager.send(task, "evaluate")
    approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
    assert approval.tool == "mcp__banco__debug_evaluate"
    assert approval.payload == {"expression": "open('x', 'w')\n", "frame": 2}
    api.post(f"/api/approvals/{approval.pk}/", {"allow": False}, format="json")
    assert wait_for(lambda: task.messages.filter(text="Decision: deny").first())
    settled(task)


def test_claude_does_not_ask_what_a_plan_refuses(api, task, fake_claude) -> None:
    """A yes would be useless: nothing runs until the plan is approved."""
    Task.objects.filter(pk=task.pk).update(permission_mode="plan")
    manager.send(task, "evaluate")
    wait_for(lambda: Approval.objects.exists() or task.messages.filter(text__startswith="Decision"))
    assert not Approval.objects.exists()
    settled(task)


@pytest.mark.parametrize("name", [item.name for item in agent_tools.TOOLS.values() if item.asks])
def test_no_tool_of_banco_is_asked_for_during_a_plan(task, name) -> None:
    schema = agent_tools.TOOLS[name].schema
    kinds = {key: schema["properties"][key]["type"] for key in schema["required"]}
    given = {key: [] if kind == "array" else "x" for key, kind in kinds.items()}
    Task.objects.filter(pk=task.pk).update(permission_mode="plan", queue=["x"])
    sink = TaskSink(task.pk, Answers(always=False))
    options = ClaudeEngine()._options(manager._next_job(task.pk), sink, "", deque())
    answer = runtime.run(options.can_use_tool(agent_tools.PREFIX + name, given, None))
    assert answer.behavior == "allow" and not Approval.objects.exists()


def test_the_tools_given_to_claude_refuse_during_a_plan(task, monkeypatch) -> None:
    """Nobody is asked: this answer is the only thing between a plan and a command."""
    Task.objects.filter(pk=task.pk).update(permission_mode="plan", queue=["x"])
    monkeypatch.setattr(claude, "create_sdk_mcp_server", lambda name, tools: tools)
    served = {item.name: item.handler for item in claude.banco_server(manager._next_job(task.pk))}
    run = {"title": "Made", "command": "touch made"}
    answer = runtime.run(served["record_command"](run))
    assert answer["is_error"] and "Plan mode" in answer["content"][0]["text"]
    assert not Path(task.worktree, "made").exists()


def test_a_request_can_be_answered_as_soon_as_it_is_seen(api, task, monkeypatch) -> None:
    """It was shown first and awaited later: a quick answer was refused, and the agent stayed."""
    write, seen = TaskSink._write, []

    async def shown(self, operation, *args, **kwargs):
        result = await write(self, operation, *args, **kwargs)
        if isinstance(result, Approval):
            url = f"/api/approvals/{result.pk}/"
            answer = await asyncio.to_thread(api.post, url, {"allow": True}, format="json")
            seen.append(answer.status_code)
        return result

    monkeypatch.setattr(TaskSink, "_write", shown)
    asking = runtime.submit(TaskSink(task.pk, manager._waiting).ask("Bash", RUN))
    try:
        wait_for(lambda: seen)
        assert seen == [204] and asking.result(5).allowed
    finally:
        asking.cancel()


def test_a_request_that_cannot_be_written_leaves_nothing(task) -> None:
    class Broken(dict):
        def __setitem__(self, key, value) -> None:
            super().__setitem__(key, value)
            raise DatabaseError("the disk is full")

    waiting = Broken()
    with pytest.raises(DatabaseError):
        runtime.run(TaskSink(task.pk, waiting).ask("Bash", RUN))
    assert not waiting and not Approval.objects.exists()


def test_a_request_written_after_the_stop_is_not_shown(task, monkeypatch) -> None:
    """The database may be busy when the agent is stopped: nobody would hear the answer."""
    writing, go_on, done = threading.Event(), threading.Event(), threading.Event()
    create = Approval.objects.create

    def slow(**values) -> Approval:
        writing.set()
        go_on.wait(20)
        try:
            return create(**values)
        finally:
            done.set()

    monkeypatch.setattr(Approval.objects, "create", slow)
    waiting: dict = {}
    asking = runtime.submit(TaskSink(task.pk, waiting).ask("Bash", RUN))
    writing.wait(20)
    asking.cancel()
    runtime.run(asyncio.sleep(0))
    go_on.set()
    done.wait(20)
    # The thread of the request writes and closes after this: the next write waits for it.
    Task.objects.filter(pk=task.pk).update(title="Next")
    assert not Approval.objects.exists() and not waiting


def test_claude_code_is_given_no_rule_to_keep(api, task, fake_claude) -> None:
    """It proposes rules for its settings, where they would last after the turn."""
    manager.send(task, "run the command")
    approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
    api.post(f"/api/approvals/{approval.pk}/", {"allow": True, "always": True}, format="json")
    told = wait_for(lambda: task.messages.filter(text__startswith="Rules to keep").first())
    assert told.text == "Rules to keep: none"
    settled(task)
