"""What "for the whole turn" grants: the same thing again, and nothing after the turn."""

import asyncio
from collections import deque

import pytest

from workbench.models import Approval, Task
from workbench.services import agent_tools
from workbench.services.engines.base import Decision
from workbench.services.engines.claude import ClaudeEngine
from workbench.services.engines.openai import Toolbox
from workbench.services.runtime import runtime
from workbench.services.sessions import TaskSink, manager

from .conftest import wait_for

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
        wait_for(lambda: Task.objects.get(pk=task.pk).status == "idle")
        assert Approval.objects.count() == turn


def test_the_other_models_ask_for_every_command(task) -> None:
    """One yes to a command used to open the way to all of them."""
    task.queue = ["x"]
    task.save()
    box = Toolbox(manager._next_job(task.pk), TaskSink(task.pk, Answers(always=True)))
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


def test_claude_does_not_ask_what_a_plan_refuses(api, task, fake_claude) -> None:
    """A yes would be useless: nothing runs until the plan is approved."""
    Task.objects.filter(pk=task.pk).update(permission_mode="plan")
    manager.send(task, "evaluate")
    wait_for(lambda: Approval.objects.exists() or task.messages.filter(text__startswith="Decision"))
    assert not Approval.objects.exists()


@pytest.mark.parametrize("name", [item.name for item in agent_tools.TOOLS.values() if item.asks])
def test_no_tool_of_banco_is_asked_for_during_a_plan(task, name) -> None:
    Task.objects.filter(pk=task.pk).update(permission_mode="plan", queue=["x"])
    sink = TaskSink(task.pk, Answers(always=False))
    options = ClaudeEngine()._options(manager._next_job(task.pk), sink, "", deque())
    runtime.run(options.can_use_tool(agent_tools.PREFIX + name, {}, None))
    assert not Approval.objects.exists()


def test_claude_code_is_given_no_rule_to_keep(api, task, fake_claude) -> None:
    """It proposes rules for its settings, where they would last after the turn."""
    manager.send(task, "run the command")
    approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
    api.post(f"/api/approvals/{approval.pk}/", {"allow": True, "always": True}, format="json")
    told = wait_for(lambda: task.messages.filter(text__startswith="Rules to keep").first())
    assert told.text == "Rules to keep: none"
