"""A command runs as it was shown and approved, or it does not run."""

import os
from pathlib import Path

import pytest

from tests.conftest import reply
from tests.test_openai_engine import call, sequence
from tests.test_review import check
from tests.test_sessions import settled
from workbench.errors import WorkbenchError
from workbench.models import Approval, Evidence
from workbench.services import agent_tools, shell
from workbench.services.debug import debugger
from workbench.services.interpreters import Interpreter
from workbench.services.runtime import runtime
from workbench.services.sessions import manager

pytestmark = pytest.mark.django_db(transaction=True)

LINE = "echo A\0 B"
REFUSED = "null character"


def test_words_stay_as_they_are_beside_the_label() -> None:
    label = shell.container_flags()
    words, own = shell._with_own_label(["docker", "run", *label, "image", LINE])
    assert words == ["docker", "run", *label, "--label", own, "image", LINE]
    assert shell._with_own_label(["echo", LINE]) == (["echo", LINE], "")


@pytest.mark.parametrize("command", [LINE, ["/bin/echo", "A\0 B"]], ids=["line", "words"])
def test_a_command_with_a_null_does_not_start(tmp_path, command) -> None:
    with pytest.raises(WorkbenchError, match=REFUSED):
        runtime.run(shell.stream(command, tmp_path, dict(os.environ)))


def test_a_program_of_banco_is_not_given_a_null_either(tmp_path) -> None:
    with pytest.raises(WorkbenchError, match=REFUSED):
        shell.capture(["/bin/echo", "A\0 B"], tmp_path)


def test_a_command_that_did_not_run_leaves_no_evidence(task) -> None:
    arguments = {"command": LINE, "title": "Says A and B"}
    with pytest.raises(WorkbenchError, match=REFUSED):
        runtime.run(agent_tools.call(task.pk, "acceptEdits", "record_command", arguments))
    assert not Evidence.objects.filter(task=task).exists()


def test_a_check_with_a_null_fails_and_says_why(api, task) -> None:
    task.project.checks = [LINE]
    task.project.save()
    (run,) = check(api, task)["checks"]
    assert run["status"] == "failed" and REFUSED in run["output"]


@pytest.mark.parametrize("command", ["prog.py A\0 B", "node prog.js A\0 B"])
def test_the_debugger_refuses_it_too(task, command) -> None:
    Path(task.worktree, "prog.py").write_text("print('A')\n")
    begin = debugger.start_other if command.startswith("node") else debugger.start
    with pytest.raises(WorkbenchError, match=REFUSED):
        begin(task, *([] if command.startswith("node") else [False]), command)


def test_a_command_for_a_container_is_refused_before_docker(task, tmp_path, monkeypatch) -> None:
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\n")
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    line = Interpreter(task, "image:python").shell(LINE)
    assert LINE in line
    with pytest.raises(WorkbenchError, match=REFUSED):
        runtime.run(shell.stream(line, tmp_path, dict(os.environ)))


@pytest.mark.parametrize(
    "wrong",
    [
        call("run_command", command=LINE),
        call("search", pattern="A\0B"),
        call("search", pattern="x", path="A\0B"),
        call("read_file", path="A\0B"),
        call("read_file", path="shop/services.py", start="first"),
    ],
    ids=["command", "pattern", "place", "path", "number"],
)
def test_the_own_engine_hears_why_and_goes_on(make_task, local, endpoint, wrong) -> None:
    endpoint.script = sequence(reply("", wrong), reply("I write it again."))
    task = make_task(provider=local)
    manager.send(task, "go")
    settled(task)
    answer = endpoint.requests[1]["messages"][-1]["content"]
    assert answer.startswith("Error: ") and ("a null" in answer or "$.start" in answer)
    assert not Approval.objects.filter(task=task).exists()  # refused before the card


def test_a_file_that_is_not_text_is_told_as_that(make_task, local, endpoint) -> None:
    task = make_task(provider=local)
    Path(task.worktree, "old.txt").write_bytes(b"caff\xe8\n")
    edit = call("edit_file", path="old.txt", old_text="caff", new_text="cafe")
    endpoint.script = sequence(reply("", edit), reply("Seen."))
    manager.send(task, "go")
    settled(task)
    assert endpoint.requests[1]["messages"][-1]["content"] == "Error: The file is not UTF-8 text."


def test_the_line_for_the_terminal_is_only_written(api, task) -> None:
    """Nothing runs here: the terminal of the user gets the words as they were typed."""
    config = {"type": "python", "command": "prog.py A\0 B"}
    answer = api.post(f"/api/tasks/{task.pk}/run-line/", config, format="json")
    assert (answer.status_code, answer.data) == (200, {"text": "python prog.py 'A\0' B"})
