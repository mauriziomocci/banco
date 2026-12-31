"""The own engine against a scripted OpenAI-compatible server."""

import json
import threading
from collections.abc import Callable
from dataclasses import replace
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import reply, serving, wait_for
from tests.test_sessions import settled
from workbench.errors import WorkbenchError
from workbench.models import AgentRun, Approval, Evidence, Message, Provider, Task
from workbench.services import agent_tools, vault
from workbench.services.browser import Page
from workbench.services.engines.base import Reach
from workbench.services.engines.openai import (
    OMITTED,
    TOOLS,
    OpenAIEngine,
    fit,
    repair,
    strip_reasoning,
)
from workbench.services.runtime import runtime
from workbench.services.sessions import TaskSink, manager

pytestmark = pytest.mark.django_db(transaction=True)
FIX = "    if ticket.used:\n        return False\n    ticket.used = True\n"
Script = Callable[[dict[str, Any]], Any]


def call(name: str, key: str = "c1", **arguments: Any) -> dict[str, Any]:
    function = {"name": name, "arguments": json.dumps(arguments)}
    return {"id": key, "type": "function", "function": function}


def sequence(*steps: Any) -> Script:
    remaining = list(steps)
    return lambda body: remaining.pop(0)


def test_edits_code_until_the_checks_pass(make_task, local, endpoint) -> None:
    endpoint.script = sequence(
        503,
        reply("<think>hmm</think>", call("read_file", path="shop/services.py")),
        reply(
            "",
            call(
                "edit_file",
                path="shop/services.py",
                old_text="    ticket.used = True\n",
                new_text=FIX,
            ),
        ),
        reply("Done.\n```commit\nfix(shop): reject used tickets\n```"),
    )
    task = make_task(provider=local)
    manager.send(task, "Fix the bug")
    settled(task)
    assert task.check_runs.get().status == "passed"
    assert task.commit_message == "fix(shop): reject used tickets"
    assert endpoint.headers[0] == "Bearer local"
    assert "1\tfrom shop.models import Ticket" in endpoint.requests[2]["messages"][-1]["content"]
    manager.send(task, "Thanks")
    endpoint.script = lambda body: reply("Bye")
    settled(task)
    assert endpoint.requests[-1]["messages"][1]["content"] == "Fix the bug"


def test_denied_command_reaches_the_model(api, make_task, local, endpoint) -> None:
    endpoint.script = sequence(reply("", call("run_command", command="echo hi")), reply("ok"))
    task = make_task(provider=local)
    manager.send(task, "go")
    approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
    api.post(f"/api/approvals/{approval.pk}/", {"allow": False, "message": "no"}, format="json")
    settled(task)
    assert endpoint.requests[1]["messages"][-1]["content"] == "Error: no"


@pytest.mark.parametrize(
    ("mode", "asked", "answer"),
    [("acceptEdits", 1, "Error: no"), ("default", 1, "Error: no"), ("plan", 0, "Error: Plan mode")],
)
def test_asks_before_evaluating_in_the_debugger(
    api, make_task, local, endpoint, mode, asked, answer
) -> None:
    """An expression may do whatever a command can: the yes to the debugger does not cover it."""
    payload = {"expression": "__import__('os').system('true')"}
    endpoint.script = sequence(reply("", call("debug_evaluate", **payload)), reply("ok"))
    task = make_task(provider=local)
    Task.objects.filter(pk=task.pk).update(permission_mode=mode)
    manager.send(task, "go")
    if asked:
        approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
        assert (approval.tool, approval.payload) == ("debug_evaluate", payload)
        body = {"allow": False, "message": "no"}
        api.post(f"/api/approvals/{approval.pk}/", body, format="json")
    settled(task)
    assert Approval.objects.count() == asked
    assert endpoint.requests[1]["messages"][-1]["content"].startswith(answer)


def test_paths_outside_the_worktree_are_refused(make_task, local, endpoint) -> None:
    endpoint.script = sequence(
        reply(
            "",
            call("read_file", "a", path="../../../../etc/passwd"),
            call("write_file", "b", path=".git", content="x"),
            call("nope", "c"),
        ),
        reply("ok"),
    )
    task = make_task(provider=local)
    manager.send(task, "go")
    settled(task)
    answers = [item["content"] for item in endpoint.requests[1]["messages"][-3:]]
    assert answers[0] == answers[1] == "Error: Path outside the working directory."
    assert answers[2] == "Error: Unknown tool: nope"


def test_wrong_arguments_do_not_end_the_turn(make_task, local, endpoint) -> None:
    wrong = [
        call("read_file", "a", path="shop/services.py", start="abc"),
        call("list_files", "b", contains=5),
        call("read_file", "c", path="\ud800"),
        call("debug_evaluate", "d", expression=["x"]),
        call("delegate", "e", agent="tester", job={"a": 1}),
        call("delegate", "f", agent="tester", job="\ud800"),
        call("list_files", "g", **{"x" * 20_000: 1}),
    ]
    endpoint.script = sequence(reply("", *wrong), reply("ok"))
    task = make_task(provider=local)
    manager.send(task, "go")
    settled(task)
    *answers, long = [item["content"] for item in endpoint.requests[1]["messages"][-7:]]
    impossible = "a text holds a null, or half a character."
    assert answers == [
        "Error: Wrong arguments: $.start: expected type: integer",
        "Error: Wrong arguments: $.contains: expected type: string",
        f"Error: Wrong arguments: 'path': {impossible}",
        "Error: Wrong arguments: $.expression: expected type: string",
        "Error: Wrong arguments: $.job: expected type: string",
        f"Error: Wrong arguments: 'job': {impossible}",
    ]
    assert long.startswith("Error: Wrong arguments: $: ") and len(long) < 16_100
    assert Message.objects.filter(task=task, text=r"read_file: \ud800").exists()
    assert not AgentRun.objects.filter(task=task).exists()


DEEP = "[" * 1_500 + "]" * 1_500
LINE = '{"path": "shop/services.py", "line": 5, "more": %s}'


@pytest.mark.parametrize(
    ("name", "arguments", "said"),
    [
        ("read_file", '{"path": "x", "start": %s}' % ("7" * 5_000), "invalid JSON arguments"),
        ("read_file", '{"path": %s}' % ("[" * 1_000_000), "nested too deep"),
        ("read_file", '{"path": %s}' % ("[" * 100_000 + "]" * 100_000), "nested too deep"),
        ("debug_start", '{"program": "x", "breakpoints": [%s]}' % (LINE % DEEP), "nested too deep"),
        ("debug_start", '{"program": "x", "breakpoints": [], "wait": NaN}', "not finite"),
        ("debug_start", '{"program": "x", "breakpoints": [], "wait": -Infinity}', "not finite"),
        ("debug_start", '{"program": "x", "breakpoints": [], "wait": 1e999}', "not finite"),
        ("debug_start", '{"program": "x", "breakpoints": [%s]}' % (LINE % "NaN"), "not finite"),
        ("read_file", "[1]", "must be a JSON object"),
        ("read_file", '{"path": ', "invalid JSON arguments"),
    ],
    ids=["digits", "depth", "shown", "saved", "nan", "inf", "1e999", "inside", "list", "cut"],
)
def test_arguments_that_cannot_be_read_do_not_end_the_turn(
    make_task, local, endpoint, name, arguments, said
) -> None:
    """They are read, shown and saved with the card: each step has its own limit."""
    wrong = call(name, "a")
    wrong["function"]["arguments"] = arguments
    endpoint.script = sequence(reply("", wrong), reply("ok"))
    task = make_task(provider=local)
    manager.send(task, "go")
    settled(task)
    answer = endpoint.requests[1]["messages"][-1]["content"]
    assert answer.startswith("Error: ") and said in answer
    assert not Approval.objects.filter(task=task).exists()


HALF = "caf\u00e9 \ud83d"  # what is left of an emoji cut in two


@pytest.mark.parametrize(
    "wrong",
    [
        call("write_file", path="notes.txt", content=HALF),
        call("edit_file", path="notes.txt", old_text="two", new_text=HALF),
    ],
    ids=["write", "edit"],
)
def test_half_an_emoji_leaves_the_file_as_it_was(make_task, local, endpoint, wrong) -> None:
    """Written as it is, it emptied the file and then failed."""
    task = make_task(provider=local, permission_mode="acceptEdits")
    file = Path(task.worktree, "notes.txt")
    file.write_bytes(b"one\ntwo\n")
    endpoint.script = sequence(reply("", wrong), reply("ok"))
    manager.send(task, "go")
    try:
        settled(task)
    finally:
        assert file.read_bytes() == b"one\ntwo\n"
    assert "half a character" in endpoint.requests[1]["messages"][-1]["content"]


@pytest.mark.parametrize(
    ("wrong", "said"),
    [
        (call("list_files", contains=None), "shop/services.py"),
        (call("read_file", path="shop/services.py", start=float("inf")), "not finite"),
        (call("http_request", method=None, url="http://localhost"), "'method' is a required"),
    ],
    ids=["contains", "start", "method"],
)
def test_a_null_or_an_infinity_does_not_end_the_turn(
    make_task, local, endpoint, wrong, said
) -> None:
    endpoint.script = sequence(reply("", wrong), reply("ok"))
    task = make_task(provider=local)
    manager.send(task, "go")
    settled(task)
    assert said in endpoint.requests[1]["messages"][-1]["content"]
    assert not Approval.objects.filter(task=task).exists()


class HalfAnEmoji(BaseHTTPRequestHandler):
    body = b'{"mood": "so \\ud83d"}'

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *_: object) -> None:
        """Quiet."""


SO = r"so \ud83d"  # what the program said, in characters that can be saved and sent
TITLES = pytest.mark.parametrize("title", [{}, {"title": "The mood"}], ids=["look", "evidence"])


def heard(task: Task, endpoint: Any, ask: dict[str, Any], user: Any = None) -> str:
    """What a tool says to the model, in a conversation that goes on after it.

    When the tool asks before it runs, the user says yes.
    """
    endpoint.script = sequence(reply("", ask), reply("ok"), reply("Bye"))
    manager.send(task, "go")
    if user:
        approval = wait_for(lambda: Approval.objects.filter(status="pending").first())
        user.post(f"/api/approvals/{approval.pk}/", {"allow": True}, format="json")
    settled(task)
    manager.send(task, "Thanks")
    settled(task)
    assert endpoint.requests[2]["messages"][-1]["content"] == "Thanks"
    return endpoint.requests[1]["messages"][-1]["content"]


def proved(task: Task) -> bool:
    return Evidence.objects.filter(task=task, text__contains=SO).exists()


@TITLES
def test_half_an_emoji_in_an_answer_does_not_end_the_turn(
    make_task, local, endpoint, title
) -> None:
    """It is valid JSON, and neither the evidence nor the conversation can hold it as it is."""
    task = make_task(provider=local)
    with serving(HalfAnEmoji) as port:
        ask = call("http_request", method="GET", url=f"http://127.0.0.1:{port}/", **title)
        assert f'"mood": "{SO}"' in heard(task, endpoint, ask)
    assert proved(task) == bool(title)


@TITLES
def test_half_an_emoji_in_a_page_does_not_end_the_turn(
    make_task, local, endpoint, monkeypatch, title
) -> None:
    async def nothing(*_: object) -> bytes:
        return b""

    async def run(*_: object) -> str:
        return "so \ud83d"

    for name in ("start", "open", "picture"):
        monkeypatch.setattr(Page, name, nothing)
    monkeypatch.setattr(Page, "run", run)
    task = make_task(provider=local)
    ask = call("browser_open", url="http://localhost", **title)
    assert f"Title: {SO}" in heard(task, endpoint, ask)
    assert proved(task) == bool(title)


class Stopped:
    """A program at a breakpoint, that holds half an emoji."""

    state, reason, output, root = "stopped", "", (), "/"
    frames = ({"id": 1, "name": "main", "path": "", "file": "app.js", "line": 1},)
    variables = ({"name": "mood", "value": "so \ud83d"},)

    async def evaluate(self, expression: str, _frame: int) -> str:
        if expression == "mood":
            return "so \ud83d"
        raise WorkbenchError("Not a name: so \ud83d")

    async def close(self) -> None:
        """Nothing runs."""


@pytest.mark.parametrize(
    ("ask", "asks", "said", "saved"),
    [
        (call("debug_evaluate", expression="mood"), True, SO, False),
        (call("debug_evaluate", expression="?"), True, f"Error: Not a name: {SO}", False),
        (call("debug_evidence", title="The mood"), False, "[Saved as evidence]", True),
    ],
    ids=["value", "error", "evidence"],
)
def test_half_an_emoji_in_a_program_does_not_end_the_turn(
    api, make_task, local, endpoint, ask, asks, said, saved
) -> None:
    task = make_task(provider=local)
    agent_tools.workspace(task.pk).debug = Stopped()
    assert heard(task, endpoint, ask, api if asks else None) == said
    assert proved(task) == saved


RAW = call("write_file", path="so \ud83d.txt", content="x")
RAW["function"]["arguments"] = '{"path": "so \ud83d.txt", "content": "x"}'


@pytest.mark.parametrize(
    ("text", "calls", "said"),
    [
        ("so \ud83d", [], SO),
        ("so \ud83d\ude00", [], "so \U0001f600"),
        ("so \ud83d", [call("list_files")], SO),
        ("", [RAW], f"write_file: {SO}.txt"),
    ],
    ids=["half", "both halves", "with a call", "in a call"],
)
def test_half_an_emoji_of_the_model_does_not_end_the_turn(
    make_task, local, endpoint, text, calls, said
) -> None:
    task = make_task(provider=local, permission_mode="acceptEdits")
    endpoint.script = sequence(reply(text, *calls), reply("ok"), reply("Bye"), reply("Bye"))
    manager.send(task, "go")
    settled(task)
    manager.send(task, "Thanks")
    settled(task)
    assert Message.objects.filter(task=task, text=said).exists()
    assert endpoint.requests[-1]["messages"][-1]["content"] == "Thanks"
    assert "\ud83d" not in json.dumps(endpoint.requests, ensure_ascii=False)


def test_half_an_emoji_of_the_user_reaches_the_model(api, make_task, local, endpoint) -> None:
    """Why the user said no: it goes in the next request, that could not be written."""
    task = make_task(provider=local)
    endpoint.script = sequence(reply("", call("run_command", command="make")), reply("ok"))
    manager.send(task, "go")
    approval = wait_for(lambda: task.approvals.first())
    body = json.dumps({"allow": False, "message": "so \ud83d"})
    api.post(f"/api/approvals/{approval.pk}/", body, content_type="application/json")
    settled(task)
    assert SO in endpoint.requests[1]["messages"][-1]["content"]


def test_a_reply_too_deep_to_be_read_is_told(make_task, local) -> None:
    class Deep(HalfAnEmoji):
        body = b"[" * 200_000 + b"]" * 200_000

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            self.do_GET()

    with serving(Deep) as port:
        Provider.objects.filter(pk=local.pk).update(base_url=f"http://127.0.0.1:{port}")
        task = make_task(provider=local)
        manager.send(task, "go")
        assert settled(task, "failed").error.startswith("Invalid response: [[[")


def test_plan_mode_changes_nothing(make_task, local, endpoint) -> None:
    endpoint.script = sequence(
        reply("", call("write_file", path="new.py", content="x")), reply("Plan: ...")
    )
    task = make_task(provider=local, permission_mode="plan")
    manager.send(task, "go")
    settled(task)
    assert "Plan mode" in endpoint.requests[1]["messages"][-1]["content"]


def test_team_works_in_parallel(make_task, local, endpoint) -> None:
    together = threading.Barrier(2, timeout=10)

    def script(body: dict[str, Any]) -> Any:
        last = body["messages"][-1]
        if last["role"] == "tool":
            return reply("Merged")
        if last["content"].startswith("part"):
            together.wait()
            return reply(f"report {last['content']}")
        return reply(
            "",
            call("delegate", "d1", agent="tester", job="part one"),
            call("delegate", "d2", agent="explorer", job="part two"),
        )

    endpoint.script = script
    task = make_task(provider=local, team=["tester", "explorer"])
    manager.send(task, "go")
    settled(task)
    assert sorted(task.agent_runs.values_list("name", "status")) == [
        ("explorer", "completed"),
        ("tester", "completed"),
    ]
    contents = [item["content"] for item in endpoint.requests[-1]["messages"][-2:]]
    assert contents == ["report part one", "report part two"]


EVERY = {item["function"]["name"] for item in TOOLS}
READS = {"read_file", "search", "list_files"}
ALIASED = {"list_files", "edit_file", "ask_user"}
SAFE = EVERY - {"run_command", "write_file"}


@pytest.mark.parametrize(
    ("head", "given"),
    [
        ("tools: Read, Grep, Glob", READS),
        ("tools: [Read, 'Grep', \"Glob\"]  # no Write", READS),
        ("tools:\n  - Read\n  - Grep\n  - Glob\nmodel: Write", READS),
        ("tools: Bash(git diff *), mcp__banco__http_request", {"run_command", "http_request"}),
        ("tools: Write, Edit, WebSearch", {"write_file", "edit_file"}),
        ("tools:", set()),
        ("disallowedTools: Write, Edit, Bash", EVERY - {"write_file", "edit_file", "run_command"}),
        ("tools: Read, Write\ndisallowedTools: Write", {"read_file"}),
        ("tools: '*'", EVERY),
        ("model: haiku", EVERY),
        # A denial that is written in a less usual way is still a denial.
        ("disallowedTools:\n  - Bash\n\n  - Write", SAFE),
        ("disallowedTools:\n- Bash\n# nor files\n- Write\nmodel: Read", SAFE),
        ("disallowedTools : Bash, Write", SAFE),
        ("\"disallowedTools\": [Bash,\n  'Write']", SAFE),
        ("disallowedTools: [\nBash,\nWrite\n]", SAFE),
        ("disallowedTools: Bash,\nWrite\nmodel: Read", SAFE),
        ("# disallowedTools: Read", EVERY),
        ("disallowedTools: LS, MultiEdit, AskUserQuestion", EVERY - ALIASED),
        ("disallowedTools: mcp__banco__*", EVERY - set(agent_tools.TOOLS)),
        ("disallowedTools: mcp__banco", EVERY - set(agent_tools.TOOLS)),
        ("disallowedTools: mcp__*", EVERY - set(agent_tools.TOOLS)),
        ("tools: Read, mcp__banco", {"read_file", *agent_tools.TOOLS}),
        # Banco cannot read these to the end: no tool, and never one that the file takes away.
        ("disallowedTools: Bash\ndisallowedTools: Write", set()),
        ("disallowedTools: {Bash: true}", set()),
        ("disallowedTools: 'Bash, Write", set()),
        ("  disallowedTools: Bash", set()),
        ("tools: *others", set()),
        ("  tools: Read", set()),
        ("{tools: Read}", set()),
    ],
)
def test_an_agent_has_only_the_tools_of_its_file(make_task, local, endpoint, head, given) -> None:
    task = make_task(provider=local, team=["reader"], permission_mode="acceptEdits")
    folder = Path(task.project.path, ".claude", "agents")
    folder.mkdir(parents=True)
    text = f"---\nname: reader\ndescription: Reads.\n{head}\n---\nYou read."
    (folder / "reader.md").write_text(text)
    endpoint.script = sequence(
        reply("", call("delegate", "d1", agent="reader", job="part")),
        reply("", call("write_file", path="new.py", content="x")),
        reply("report"),
        reply("ok"),
    )
    manager.send(task, "go")
    settled(task)
    asked = endpoint.requests[1]
    assert {item["function"]["name"] for item in asked.get("tools", [])} == given
    said = endpoint.requests[2]["messages"][-1]["content"]
    writes = "write_file" in given
    assert said == ("Written." if writes else "Error: Unknown tool: write_file")
    assert Path(task.worktree, "new.py").exists() == writes


def test_an_agent_has_no_more_tools_than_who_gives_it_the_job(
    make_task, local, endpoint, monkeypatch, tmp_path
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    endpoint.script = sequence(
        reply("", call("delegate", "d1", agent="tester", job="part")), reply("report"), reply("ok")
    )
    task = make_task(provider=local, team=["tester"], queue=["go"])
    job = replace(manager._next_job(task.pk), reach=Reach.READ)
    runtime.run(OpenAIEngine().run(job, TaskSink(task.pk, {})))
    asked = endpoint.requests[1]
    assert {item["function"]["name"] for item in asked["tools"]} == READS


@pytest.mark.parametrize(
    ("name", "given"),
    [("explorer", READS), ("code-reviewer", READS | {"run_command"}), ("tester", EVERY)],
)
def test_the_readers_of_banco_have_no_tool_to_edit(
    make_task, local, endpoint, monkeypatch, tmp_path, name, given
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)  # one of the user's takes its place
    endpoint.script = sequence(
        reply("", call("delegate", "d1", agent=name, job="part")), reply("report"), reply("ok")
    )
    manager.send(task := make_task(provider=local, team=[name]), "go")
    settled(task)
    asked = endpoint.requests[1]
    assert {item["function"]["name"] for item in asked["tools"]} == given
    # It is not told either to use a tool that it does not have.
    assert ("edit_file" in json.dumps(asked)) == ("edit_file" in given)


def test_stopping_one_agent_lets_the_others_finish(api, make_task, local, endpoint) -> None:
    release = threading.Event()

    def script(body: dict[str, Any]) -> Any:
        last = body["messages"][-1]
        if last["role"] == "tool":
            return reply("Merged")
        if last["content"] == "part":
            release.wait(10)
            return reply("late")
        return reply("", call("delegate", "d1", agent="tester", job="part"))

    endpoint.script = script
    task = make_task(provider=local, team=["tester"])
    manager.send(task, "go")
    run = wait_for(lambda: task.agent_runs.exclude(sdk_task_id="").first())
    assert api.post(f"/api/tasks/{task.pk}/agents/{run.pk}/stop/").status_code == 204
    settled(task)
    release.set()
    run.refresh_from_db()
    assert run.status == "stopped"
    assert endpoint.requests[-1]["messages"][-1]["content"] == "The user stopped this agent."


def test_server_down_is_explained(make_task, transactional_db) -> None:
    down = Provider.objects.create(
        name="Down", kind="openai", base_url="http://127.0.0.1:9/v1", model="x"
    )
    task: Task = make_task(provider=down)
    manager.send(task, "go")
    settled(task, "failed")
    assert "LM Studio" in task.error


def test_models_are_listed(api, local) -> None:
    assert api.get(f"/api/providers/{local.pk}/models/").json() == [
        {"id": "gemma", "name": "gemma", "efforts": []},
        {"id": "qwen3-coder", "name": "qwen3-coder", "efforts": []},
    ]


def test_a_key_is_never_in_an_error(api, make_task, local, endpoint) -> None:
    vault.put(local.pk, "fake\nkey")
    said = "The saved key has a character that cannot be sent: enter it again."
    answer = api.get(f"/api/providers/{local.pk}/models/")
    assert (answer.status_code, answer.json()["detail"]) == (409, said)
    task = make_task(provider=local)
    manager.send(task, "Hello")
    settled(task, "failed")
    assert task.error == said and not endpoint.requests
    vault.put(local.pk, "fake-key\n")
    assert api.get(f"/api/providers/{local.pk}/models/").status_code == 200


def test_history_helpers() -> None:
    dangling = [{"role": "assistant", "content": "", "tool_calls": [call("x", "k")]}]
    assert repair(dangling)[-1] == {"role": "tool", "tool_call_id": "k", "content": "Interrupted."}
    long = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
    for number in range(12):
        long += [
            reply("", call("x", str(number))),
            {"role": "tool", "tool_call_id": str(number), "content": "y" * 2000},
        ]
    fitted = fit(long, 6000)
    assert fitted[3]["content"] == OMITTED and fitted[-1]["content"] == "y" * 2000
    tiny = fit(long, 500)
    assert tiny[1]["role"] == "user" and tiny[2]["role"] == "assistant"
    assert len(tiny) == 4  # the last step alone, with its output


def test_the_request_that_is_running_is_never_dropped() -> None:
    long = [{"role": "system", "content": "s"}, {"role": "user", "content": "first"}]
    long += [reply("old " * 500), {"role": "user", "content": "now"}]
    for number in range(9):
        output = {"role": "tool", "tool_call_id": str(number), "content": "y" * 2000}
        long += [reply("", call("x", str(number))), output]
    fitted = fit(long, 500)
    assert [item["content"] for item in fitted[:3]] == ["s", "first", "now"]
    called = {item["id"] for message in fitted for item in message.get("tool_calls", [])}
    assert called == {item["tool_call_id"] for item in fitted if item["role"] == "tool"}


def test_reasoning_is_left_out() -> None:
    assert strip_reasoning("<think>a</think>b") == "b" and strip_reasoning("<think>a") == ""
