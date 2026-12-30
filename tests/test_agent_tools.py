"""The tools Banco gives to agents: evidence, debugger, requests, browser, plan."""

import os
import shlex
import socket
from functools import partial
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import serving, wait_for
from tests.test_sessions import settled
from workbench.errors import WorkbenchError
from workbench.models import Evidence, Task
from workbench.services import agent_tools, browser, evidence, git, plans
from workbench.services.engines.base import describe_tool
from workbench.services.runtime import runtime

pytestmark = pytest.mark.django_db(transaction=True)


def installed_browser() -> str:
    """The browser an agent would find here, or the one asked for."""
    if chosen := os.environ.get("BANCO_TEST_BROWSER"):
        return chosen
    try:
        return browser.executable()
    except WorkbenchError:
        return ""


CHROME = installed_browser()
PAGE = b"""<!doctype html><title>Shop</title><h1>Biglietti</h1>
<label for=code>Codice</label><input id=code>
<button onclick="document.querySelector('h1').textContent='Codice '+code.value;
console.error('boom')">Valida</button>
<img src="https://example.com/x.png">"""


def call(task: Task, name: str, **arguments) -> agent_tools.Answer:
    return runtime.run(agent_tools.call(task.pk, "acceptEdits", name, arguments), 90)


@pytest.fixture
def site():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(PAGE)))
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *args: object) -> None: ...

    with serving(Handler) as port:
        yield f"http://localhost:{port}/"


def test_evidence_knows_which_code_it_refers_to(task) -> None:
    file = Path(task.worktree, "note.txt")
    call(task, "record_command", command="test -f note.txt", title="Il file esiste")
    file.write_text("x")
    answer = call(task, "record_command", command="test -f note.txt", title="Il file esiste")
    assert "exit code 0" in answer.text
    rows = evidence.listing(task)
    assert [(row["passed"], row["moment"]) for row in rows] == [(False, "before"), (True, "now")]
    file.write_text("y")
    assert evidence.listing(task)[1]["moment"] == "between"
    assert "before the change" in evidence.summary(task)


def test_the_agent_uses_the_real_debugger(task) -> None:
    Path(task.worktree, "prog.py").write_text(
        "def total(items):\n    result = 0\n    for item in items:\n        result += item\n"
        "    return result\n\nprint(total([1, 2, 3]))\n"
    )
    task.breakpoints = {"shop/services.py": [1]}
    task.save()
    try:
        points = [{"path": "prog.py", "line": 5}]
        answer = call(task, "debug_start", program="prog.py", breakpoints=points)
        assert "Stopped at prog.py:5 in total" in answer.text and "result = 6" in answer.text
        assert call(task, "debug_evaluate", expression="result * 7").text == "42"
        call(task, "debug_evidence", title="Totale")
        assert "result = 6" in Evidence.objects.get(task=task).text
        assert "ended" in call(task, "debug_step", action="continue").text
        with pytest.raises(WorkbenchError, match="No such file"):
            call(task, "debug_start", program="prog.py", breakpoints=[{"path": "../x", "line": 1}])
        with pytest.raises(WorkbenchError, match="a quote that is not closed"):
            call(task, "debug_start", program="node 'my app.js", breakpoints=[])
    finally:
        runtime.run(agent_tools.release(task.pk))
    task.refresh_from_db()
    assert task.breakpoints == {"shop/services.py": [1]}


def test_a_request_that_reaches_a_breakpoint(task) -> None:
    with socket.create_server(("127.0.0.1", 0)) as free:  # another suite may be running
        port = free.getsockname()[1]
    Path(task.worktree, "server.py").write_text(
        "from http.server import *\nfrom socketserver import TCPServer\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def do_GET(self):\n"
        "        code = self.path.strip('/')\n"
        "        self.send_response(200); self.end_headers(); self.wfile.write(code.encode())\n"
        f"TCPServer(('127.0.0.1', {port}), H).serve_forever()\n"
    )
    try:
        points = [{"path": "server.py", "line": 6}]
        started = call(task, "debug_start", program="server.py", breakpoints=points, wait=2)
        assert "running" in started.text
        url = f"http://localhost:{port}/T1"

        def answered():  # a busy machine takes its time to start the program
            answer = call(task, "http_request", method="GET", url=url)
            return None if "refused" in answer.text else answer

        answer = wait_for(answered)
        assert "code = 'T1'" in answer.text and "still waiting" in answer.text
        answer = call(task, "debug_step", action="continue")
        assert "answered the request" in answer.text and "200 OK" in answer.text
    finally:
        runtime.run(agent_tools.release(task.pk))


def test_the_browser_of_the_agents_leaves_the_keychain_alone(tmp_path, settings) -> None:
    """On a Mac Chrome keeps there the key of its cookies, beside the passwords of the user."""
    told = tmp_path / "told"
    program = tmp_path / "browser"
    program.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > {shlex.quote(str(told))}\n')
    program.chmod(0o755)
    settings.BANCO_BROWSER = str(program)
    with pytest.raises(WorkbenchError, match="closed as soon as it started"):
        runtime.run(browser.Page().start())
    assert "--use-mock-keychain" in told.read_text().splitlines()


@pytest.mark.skipif(not CHROME, reason="needs a browser")
def test_the_agent_looks_at_a_page(task, site, settings) -> None:
    settings.BANCO_BROWSER, settings.BANCO_BROWSER_FLAGS = CHROME, ["--no-sandbox"]
    try:
        answer = call(task, "browser_open", url=site)
        assert "Biglietti" in answer.text and answer.image.startswith(b"\x89PNG")
        assert "ERR_NAME_NOT_RESOLVED" in answer.text  # nothing outside is reachable
        call(task, "browser_fill", target="Codice", text="T9")
        answer = call(task, "browser_click", target="Valida", title="Validazione")
        assert "Codice T9" in answer.text and "boom" in answer.text
        assert bytes(Evidence.objects.get(task=task).image).startswith(b"\x89PNG")
        with pytest.raises(WorkbenchError, match="localhost"):
            call(task, "browser_open", url="https://example.com")
    finally:
        runtime.run(agent_tools.release(task.pk))


@pytest.mark.parametrize("odd", ["\f", "\x1c", "\u2028"])
def test_the_debugger_points_at_the_line_where_the_program_is(tmp_path, odd) -> None:
    Path(tmp_path, "prog.py").write_text(f"# a{odd}b\nprice = 1\nprint(price)\n")
    frame = {"id": 1, "name": "main", "path": "prog.py", "file": "prog.py", "line": 2}
    session = SimpleNamespace(
        state="stopped", reason="", output=[], root=tmp_path, frames=[frame], variables=[]
    )
    told = agent_tools.describe(session)
    assert f"   1\t# a{odd}b\n-> 2\tprice = 1\n   3\tprint(price)\n\nVariables" in told


@pytest.mark.parametrize("defect", [TypeError, KeyError, ValueError])
def test_a_defect_of_banco_is_not_told_as_a_mistake_of_the_agent(task, monkeypatch, defect) -> None:
    async def broken(*_: object) -> None:
        raise defect("ours")

    monkeypatch.setattr(agent_tools, "stopped", lambda _: SimpleNamespace(step=broken))
    with pytest.raises(defect, match="ours"):
        call(task, "debug_step", action="next")


def test_an_address_that_cannot_be_read_is_refused(task) -> None:
    with pytest.raises(WorkbenchError, match="Only requests to localhost"):
        call(task, "http_request", method="GET", url="http://[localhost")


@pytest.mark.parametrize(
    "url", ["file://localhost/etc/hosts", "http://localhost.example", "http://[localhost"]
)
def test_only_a_web_page_of_this_machine_is_opened(url) -> None:
    with pytest.raises(WorkbenchError, match="Only pages on localhost"):
        browser.local_url(url)


def test_limits(task) -> None:
    with pytest.raises(WorkbenchError, match="localhost"):
        call(task, "http_request", method="GET", url="http://169.254.169.254/latest")
    with pytest.raises(WorkbenchError, match="not asked for a plan"):
        call(task, "save_plan", markdown="x")
    with pytest.raises(WorkbenchError, match="Plan mode"):
        arguments = {"command": "ls", "title": "x"}
        runtime.run(agent_tools.call(task.pk, "plan", "record_command", arguments))
    needs = agent_tools.needs_approval
    assert not needs("http_request", {"method": "get"}) and needs("http_request", {"method": "PUT"})
    assert needs("debug_start", {}) and not needs("debug_step", {})


def test_a_tool_that_does_not_ask_was_chosen_so() -> None:
    """The list is a choice made one tool at a time: whoever adds one has to make it too."""
    silent = {name for name in agent_tools.TOOLS if not agent_tools.needs_approval(name, {})}
    assert silent == {
        "debug_step",
        "debug_evidence",
        "debug_stop",
        "browser_open",
        "browser_fill",
        "save_plan",
    }


def test_plan_first_then_work(api, subscription, project, monkeypatch) -> None:
    seen = []

    class Engine:
        async def run(self, job, sink) -> str:
            seen.append(job)
            if job.planning:
                await agent_tools.call(job.task_id, "plan", "save_plan", {"markdown": "# Piano"})
            return "ok"

        async def stop_agent(self, key: str) -> bool:
            return False

    monkeypatch.setattr("workbench.services.sessions.engine_for", lambda kind: Engine())
    body = {"project": project.pk, "provider": subscription.pk, "prompt": "Fai", "planning": True}
    pk = api.post("/api/tasks/", body, format="json").json()["id"]
    task = settled(Task.objects.get(pk=pk))
    assert (task.plan, task.plan_state) == ("# Piano", "draft") and seen[
        0
    ].permission_mode == "plan"
    assert api.get("/api/tasks/").json()[0]["state"] == "plan"
    url = f"/api/tasks/{pk}/plan/"
    assert api.put(url, {"plan": "# Piano mio"}, format="json").status_code == 200
    assert api.post(url).status_code == 200
    task = settled(Task.objects.get(pk=pk))
    assert task.plan_state == "approved" and "# Piano mio" in seen[-1].prompt
    assert seen[-1].permission_mode == "acceptEdits" and api.post(url).status_code == 409


def test_a_plan_written_in_the_answer_is_kept(task) -> None:
    Task.objects.filter(pk=task.pk).update(plan_state="writing")
    job = partial(type, "Job", ())
    plans.settle(job({"planning": True, "task_id": task.pk}), "Il piano")
    task.refresh_from_db()
    assert task.plan == "Il piano" and git.head(task)[0] == task.base_commit


def test_a_file_is_named_from_the_folder_also_when_it_is_reached_by_another_name(tmp_path) -> None:
    """On macOS /tmp is a link to /private/tmp: the agent may use either."""
    folder, link = tmp_path / "real", tmp_path / "link"
    folder.mkdir()
    link.symlink_to(folder)
    for root, other in ((folder, link), (link, folder)):
        payload = {"file_path": f"{other}/validations/services.py"}
        assert describe_tool("Edit", payload, str(root)) == "Edit: validations/services.py"
    # Another folder keeps the name the agent used, a link included.
    (tmp_path / "realistic").mkdir()
    (tmp_path / "other").symlink_to(tmp_path / "realistic")
    for path in (f"{tmp_path}/realistic/notes.md", f"{tmp_path}/other/notes.md"):
        assert describe_tool("Read", {"file_path": path}, str(folder)) == f"Read: {path}"
    assert describe_tool("Read", {"path": "src/a.py"}, str(folder)) == "Read: src/a.py"


@pytest.mark.parametrize(
    ("command", "line"),
    [
        ("ls -la", "ls -la"),
        ("ls -la\n", "ls -la"),
        ("cd api\nrm -r build", "cd api …"),
        ("\n  cd api\n", "cd api"),
        ("x" * 240, "x" * 240),
        ("x" * 241, "x" * 240 + " …"),
        (" \n ", ""),
    ],
)
def test_a_command_that_goes_on_says_so(command, line) -> None:
    assert describe_tool("Bash", {"command": command}) == f"Bash: {line}".rstrip()
