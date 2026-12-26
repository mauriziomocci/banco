"""The own engine against a scripted OpenAI-compatible server."""

import json
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from tests.conftest import wait_for
from tests.test_sessions import settled
from workbench.models import Approval, Provider, Task
from workbench.services.engines.openai import OMITTED, fit, repair, strip_reasoning
from workbench.services.sessions import manager

pytestmark = pytest.mark.django_db(transaction=True)
FIX = "    if ticket.used:\n        return False\n    ticket.used = True\n"
Script = Callable[[dict[str, Any]], Any]


def call(name: str, key: str = "c1", **arguments: Any) -> dict[str, Any]:
    function = {"name": name, "arguments": json.dumps(arguments)}
    return {"id": key, "type": "function", "function": function}


def reply(text: str = "", *calls: dict[str, Any]) -> dict[str, Any]:
    return {"role": "assistant", "content": text} | ({"tool_calls": list(calls)} if calls else {})


class Endpoint:
    def __init__(self) -> None:
        self.script: Script = lambda body: reply("done")
        self.requests: list[dict[str, Any]] = []
        self.headers: list[str] = []


@pytest.fixture
def endpoint() -> Iterator[Endpoint]:
    state = Endpoint()

    class Handler(BaseHTTPRequestHandler):
        def answer(self, code: int, data: Any) -> None:
            payload = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            self.answer(200, {"data": [{"id": "qwen3-coder"}, {"id": "gemma"}]})

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.requests.append(body)
            state.headers.append(self.headers["Authorization"])
            result = state.script(body)
            if isinstance(result, int):
                self.answer(result, {"error": "busy"})
            else:
                self.answer(200, {"choices": [{"message": result}]})

        def log_message(self, *args: Any) -> None: ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state.url = f"http://127.0.0.1:{server.server_port}/v1"  # type: ignore[attr-defined]
    yield state
    server.shutdown()


@pytest.fixture
def local(transactional_db: None, endpoint: Endpoint) -> Provider:
    return Provider.objects.create(
        name="Local test", kind="openai", base_url=endpoint.url, model="qwen3-coder"
    )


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
    assert api.get(f"/api/providers/{local.pk}/models/").json() == ["gemma", "qwen3-coder"]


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
    assert strip_reasoning("<think>a</think>b") == "b" and strip_reasoning("<think>a") == ""
