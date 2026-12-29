"""The API as it was delivered: who uses it is never surprised by a change of shape.

`contract.json` holds the routes and the fields of the last delivery. A route may be added, after
its approval, by naming it here: nothing that is there changes. To deliver a new one:
`python -m tests.test_contract > tests/contract.json`.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from django.urls import URLPattern, URLResolver
from rest_framework import serializers

DELIVERED = Path(__file__).with_name("contract.json")
BACKLOG = r"projects/(?P<project>\d+)/backlog/"
# The routes approved after the last delivery.
ADDED = {
    BACKLOG: ["get", "post"],
    BACKLOG + r"(?P<pk>\d+)/": ["delete", "patch"],
    BACKLOG + r"(?P<pk>\d+)/comments/": ["get", "post"],
    BACKLOG + r"(?P<pk>\d+)/comments/(?P<comment>\d+)/": ["delete"],
    "tasks/(?P<pk>[^/.]+)/backlog/": ["post"],
}
ADDED_SHAPES = {
    "EpicItemsSerializer",
    "LineSerializer",
    "WorkCommentSerializer",
    "WorkItemSerializer",
}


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
    said = {"kind": type(value).__name__, "required": value.required, "read_only": value.read_only}
    if isinstance(value, serializers.ChoiceField):
        said["choices"] = sorted(map(str, value.choices))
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
    assert shape()["routes"] == delivered["routes"] | ADDED


def test_the_fields_of_what_was_delivered_are_the_same(delivered) -> None:
    now = shape()["fields"]
    assert {name: now[name] for name in delivered["fields"]} == delivered["fields"]
    assert now.keys() - delivered["fields"].keys() == ADDED_SHAPES


if __name__ == "__main__":
    import django

    django.setup()
    print(json.dumps(shape(), indent=1, sort_keys=True))
