"""The API as it was delivered: who uses it is never surprised by a change of shape.

`contract.json` holds the routes and the fields of the last delivery. A route may be added, after
its approval, by naming it here: nothing that is there changes. To deliver a new one:

    python -m tests.test_contract > contract.new && mv contract.new tests/contract.json

then empty `ADDED` and `ADDED_SHAPES`: what they name is delivered.

Not held here: the status of an answer, that the tests of each route hold; the lengths and the
rules a value is checked with; which serializer a route answers with; what is written by hand, in a
view or in a method field, except the state of a task and the names of the conditions of its
commit; what goes through the WebSocket, `/ws/`.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from django.urls import URLPattern, URLResolver
from rest_framework import serializers

DELIVERED = Path(__file__).with_name("contract.json")
# The routes approved after the last delivery, with their methods, and the serializers they bring.
BACKLOG = r"projects/(?P<project>\d+)/backlog/"
ADDED: dict[str, list[str]] = {
    BACKLOG: ["get", "post"],
    BACKLOG + r"(?P<pk>\d+)/": ["delete", "patch"],
}
ADDED_SHAPES = {"WorkItemSerializer"}


def routes(patterns: list[URLPattern | URLResolver], before: str = "") -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for pattern in patterns:
        here = before + str(pattern.pattern).removeprefix("^").removesuffix("$")
        if isinstance(pattern, URLResolver):
            found |= routes(pattern.url_patterns, here)
            continue
        view = pattern.callback
        methods = getattr(view, "actions", None) or [
            name for name in view.view_class.http_method_names if hasattr(view.view_class, name)
        ]
        found[here] = sorted({*found.get(here, []), *methods} - {"head", "options"})
    return found


def field(value: serializers.Field) -> dict[str, Any]:
    asked = ("required", "read_only", "write_only", "allow_null")
    said = {"kind": type(value).__name__} | {name: getattr(value, name) for name in asked}
    if isinstance(value, serializers.ChoiceField):
        said["choices"] = sorted(map(str, value.choices))
    if child := getattr(value, "child", None):
        said["child"] = field(child)
    return said


def shape() -> dict[str, Any]:
    from workbench import serializers as ours
    from workbench import urls

    kinds = [
        kind
        for kind in vars(ours).values()
        if isinstance(kind, type)
        and issubclass(kind, serializers.BaseSerializer)
        and kind.__module__ == ours.__name__
    ]
    return {
        "routes": routes(urls.urlpatterns),
        "fields": {
            kind.__name__: {name: field(value) for name, value in kind().get_fields().items()}
            for kind in kinds
        },
    }


@pytest.fixture
def delivered() -> dict[str, Any]:
    return json.loads(DELIVERED.read_text())


def test_the_routes_are_the_delivered_ones_and_the_approved_ones(delivered) -> None:
    now = shape()["routes"]
    # Naming a delivered route in `ADDED` gives it a method, and never takes one away.
    held = [(name, method) for name in delivered["routes"] for method in delivered["routes"][name]]
    assert [(name, method) for name, method in held if method not in now.get(name, [])] == []
    assert now == delivered["routes"] | ADDED


def test_the_fields_of_what_was_delivered_are_the_same(delivered) -> None:
    now = shape()["fields"]
    assert {name: now[name] for name in delivered["fields"]} == delivered["fields"]
    assert now.keys() - delivered["fields"].keys() == ADDED_SHAPES


CHANGED = {"note.txt": "x"}
FAILED = {"check_runs": {"command": "pytest", "status": "failed"}}
RUNNING = {"check_runs": {"command": "pytest", "status": "running"}}
WORKED = {"messages": {"role": "assistant", "text": "Done."}}
COMMENT = {"comments": {"path": "note.txt", "line": 1, "side": "new", "body": "Why?"}}


@pytest.mark.parametrize(
    ("state", "values", "rows", "files"),
    [
        ("approval", {}, {"approvals": {"tool": "Bash"}}, {}),
        ("queued", {"status": "queued"}, {}, {}),
        ("working", {"status": "working"}, {}, {}),
        ("failed", {"status": "failed"}, {}, {}),
        ("plan", {"plan_state": "draft"}, {}, {}),
        ("checking", {}, RUNNING, {}),
        ("missing", {"worktree": "/nowhere"}, {}, {}),
        ("empty", {}, {}, {}),
        ("committed", {"commit_sha": "abc"}, {}, {}),
        ("checks_failed", {}, FAILED, CHANGED),
        ("comments", {}, COMMENT, CHANGED),
        ("review", {}, WORKED, CHANGED),
    ],
)
def test_the_state_of_a_task_has_the_delivered_name(api, task, state, values, rows, files) -> None:
    for name, text in files.items():
        Path(task.worktree, name).write_text(text)
    for name, row in rows.items():
        getattr(task, name).create(**row)
    type(task).objects.filter(pk=task.pk).update(**values)
    assert api.get("/api/tasks/").json()[0]["state"] == state


@pytest.mark.parametrize("in_place", [False, True])
def test_the_conditions_of_a_commit_have_the_delivered_names(api, make_task, in_place) -> None:
    found = api.get(f"/api/tasks/{make_task(in_place=in_place).pk}/").json()["gate"]
    names = "can_push can_undo changed checks committed open_comments ready tree"
    assert (sorted(found), sorted(found["checks"])) == (names.split(), ["failed", "state", "total"])


def test_a_new_delivery_is_written_by_a_command() -> None:
    """In a shell of its own: there nobody has set anything for it."""
    env = {name: value for name, value in os.environ.items() if name != "DJANGO_SETTINGS_MODULE"}
    root = Path(__file__).parent.parent
    command = [sys.executable, "-m", "tests.test_contract"]
    done = subprocess.run(command, cwd=root, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == shape()


if __name__ == "__main__":
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.settings")
    django.setup()
    print(json.dumps(shape(), indent=1, sort_keys=True))
