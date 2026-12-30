"""The real debuggers of Node and Java."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import wait_for
from tests.test_tools import write
from workbench.services import toolbox
from workbench.services.debug import debugger, language
from workbench.services.interpreters import split_words

pytestmark = pytest.mark.django_db(transaction=True)
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")
needs_java = pytest.mark.skipif(not shutil.which("javac"), reason="A JDK is not installed")


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("npm run dev", "node"),
        ("node server.js", "node"),
        ("./mvnw spring-boot:run", "java"),
        ("java -jar app.jar", "java"),
        ("celery -A x worker", ""),
        ("npm run build && node x.js", ""),
        ("", ""),
    ],
)
def test_which_debugger(command, expected) -> None:
    assert language(split_words(command)) == expected


@pytest.fixture
def tools(monkeypatch):
    from django.test import override_settings

    original = toolbox.folder

    def folder(tool):
        with override_settings(BANCO_HOME=Path.home() / ".cache" / "banco-tests"):
            return original(tool)

    monkeypatch.setattr(toolbox, "folder", folder)


@pytest.fixture
def debug(api, task):
    url = f"/api/tasks/{task.pk}/debug/"

    class Debug:
        def act(self, expected: int = 200, **data):
            response = api.post(url, data, format="json")
            assert response.status_code == expected, response.json()
            return response.json()

        def points(self, path: str, *lines: int) -> None:
            body = {"path": path, "lines": lines}
            api.put(f"/api/tasks/{task.pk}/breakpoints/", body, format="json")

        def launch(self, command: str, expected: int = 200):
            return self.act(expected, action="launch", type="shell", command=command)

        def until(self, state: str, line: int | None = None):
            def check():
                view = api.get(url).json()
                right = line is None or (view["frames"] and view["frames"][0]["line"] == line)
                return view["state"] == state and right and view

            try:
                return wait_for(check, 45)
            except AssertionError:
                raise AssertionError(api.get(url).json()) from None

    yield Debug()
    api.post(url, {"action": "stop"}, format="json")


SCRIPT = """interface Ticket { code: string; days: number }
function price(ticket: Ticket): number {
  const base = ticket.days * 2;
  return base + 1;
}
const items = [{ code: "T-1", days: 3 }];
console.log("price", price(items[0]));
"""


@needs_node
@pytest.mark.parametrize("command", ["node src/app.ts", "npm start"])
def test_node_stops_steps_and_evaluates(debug, task, tools, command) -> None:
    package = '{"name": "x", "scripts": {"start": "node src/app.ts"}}'
    write(task.worktree, {"src/app.ts": SCRIPT, "package.json": package})
    debug.points("src/app.ts", 3)
    debug.launch(command)
    view = debug.until("stopped", 3)
    top = view["frames"][0]
    assert (top["path"], top["name"].split(".")[-1]) == ("src/app.ts", "price")
    names = {item["name"]: item for item in view["variables"]}
    assert "ticket" in names
    fields = debug.act(action="expand", ref=names["ticket"]["ref"])
    assert {"code": "'T-1'", "days": "3"}.items() <= {f["name"]: f["value"] for f in fields}.items()
    result = debug.act(action="evaluate", expression="ticket.days * 10", frame=top["id"])
    assert result["result"] == "30"
    debug.act(action="next")
    view = debug.until("stopped", 4)
    assert {v["name"]: v["value"] for v in view["variables"]}["base"] == "6"
    debug.act(action="continue")
    assert "price 7" in debug.until("ended")["output"]


@needs_node
def test_nothing_of_the_debugger_outlives_the_program(debug, task, tools) -> None:
    """Its adapter waits for another client for ever: every session left one more process."""
    write(task.worktree, {"short.js": "console.log('done');\n"})
    debug.launch("node short.js")
    debug.until("ended")
    adapter = debugger._sessions[task.pk]._process
    wait_for(lambda: adapter.returncode is not None)


MOOD = """const moods = { ["so \\ud83d"]: "so \\ud83d", whole: "so \\ud83d\\ude00" };
function f(mood) {
  throw new Error(mood);
}
f(moods["so \\ud83d"]);
"""


@needs_node
def test_node_shows_half_an_emoji(debug, task, tools) -> None:
    """JavaScript holds it, and an answer of Banco cannot: the whole window was an error."""
    write(task.worktree, {"mood.js": MOOD})
    debug.launch("node mood.js")
    view = debug.until("stopped", 3)
    half = r"so \ud83d"
    assert half in view["reason"]
    names = {item["name"]: item for item in view["variables"]}
    assert half in names["mood"]["value"]
    top = view["frames"][0]["id"]
    assert names["mood"] in debug.act(action="scope", frame=top)
    assert half in debug.act(action="evaluate", expression="mood", frame=top)["result"]
    script = view["frames"][1]["id"]
    moods = {row["name"]: row for row in debug.act(action="scope", frame=script)}["moods"]
    fields = {row["name"]: row["value"] for row in debug.act(action="expand", ref=moods["ref"])}
    assert half in fields[half] and "so \U0001f600" in fields["whole"]
    assert half in debug.act(409, action="evaluate", expression="throw mood", frame=top)["detail"]


@needs_node
def test_node_errors_and_late_breakpoints(debug, task, tools) -> None:
    write(
        task.worktree,
        {
            "tick.js": "let n = 0;\nsetInterval(() => {\n  n += 1;\n}, 100);\n",
            "boom.js": "function f() {\n  throw new Error('rotto');\n}\nf();\n",
        },
    )
    debug.launch("node tick.js")
    debug.until("running")
    debug.points("tick.js", 3)
    debug.until("stopped", 3)
    debug.act(action="stop")
    debug.launch("node boom.js")
    assert "rotto" in debug.until("stopped", 2)["reason"]


MAIN = """package shop;

import java.util.*;

public class Main {
    private int calls = 0;

    int price(String code, int days) {
        List<String> seen = new ArrayList<>(List.of("a", code));
        int base = days * 2;
        calls++;
        return base + calls;
    }

    public static void main(String[] args) {
        System.out.println("price " + new Main().price("T-1", 3));
        if (args.length > 0) throw new IllegalStateException("rotto");
    }
}
"""
PARENT = """import java.util.*;
public class Parent {
    public static void main(String[] args) throws Exception {
        var command = new ArrayList<>(List.of("java", "-cp", "out", "shop.Main"));
        System.exit(new ProcessBuilder(command).inheritIO().start().waitFor());
    }
}
"""


@pytest.fixture
def java(task):
    files = {"src/main/java/shop/Main.java": MAIN, "tool/Parent.java": PARENT}
    # Like Maven and Gradle: a first JVM that starts the program in a second one.
    files["gradlew"] = "#!/bin/sh\nexec java -cp out Parent\n"
    write(task.worktree, files)
    root = Path(task.worktree)
    (root / "gradlew").chmod(0o755)
    sources = [str(root / name) for name in files if name.endswith(".java")]
    subprocess.run(["javac", "-g", "-d", str(root / "out"), *sources], check=True)
    return task


@needs_java
@pytest.mark.parametrize("command", ["java -cp out shop.Main", "./gradlew run"])
def test_java_stops_steps_and_evaluates(debug, java, command) -> None:
    file = "src/main/java/shop/Main.java"
    debug.points(file, 10)
    debug.launch(command)
    view = debug.until("stopped", 10)
    top = view["frames"][0]
    assert (top["path"], top["name"]) == (file, "Main.price")
    names = {item["name"]: item for item in view["variables"]}
    assert (names["code"]["value"], names["days"]["value"]) == ('"T-1"', "3")
    elements = debug.act(action="expand", ref=names["seen"]["ref"])
    assert [item["value"] for item in elements] == ['"a"', '"T-1"']

    def value(expression: str) -> str:
        return debug.act(action="evaluate", expression=expression, frame=top["id"])["result"]

    assert value("days * 10") == "30"
    assert value("seen.get(1).length()") == "3"
    assert value('code == "x"') == "false"
    assert value("this.calls") == "0"
    debug.act(409, action="evaluate", expression="missing", frame=top["id"])
    debug.act(action="next")
    assert "base" in {item["name"] for item in debug.until("stopped", 11)["variables"]}
    debug.act(action="continue")
    assert "price 7" in debug.until("ended")["output"]


@needs_java
def test_java_uncaught_exception(debug, java) -> None:
    debug.launch("java -cp out shop.Main x")
    view = debug.until("stopped", 17)
    assert "IllegalStateException" in view["reason"]


def test_containers_are_refused_for_now(debug, task) -> None:
    from workbench.models import Project

    Project.objects.update(interpreter="image:node:22")
    data = debug.launch("npm start", 409)
    assert "only on this machine" in str(data)
