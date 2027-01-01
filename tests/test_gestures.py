"""Why something cannot be done on a branch, run in Node: one rule for all who offer it."""

import json
from urllib.parse import quote

import pytest

from tests.test_editor import FRONTEND, in_node, pytestmark  # noqa: F401  # it needs Node too

SOURCES = FRONTEND / "src"
BORN, NO_FILES = "1a2b3c4d", "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
MAIN = {"name": "main", "upstream": "origin/main"}
OWN = {"name": "own", "upstream": ""}
LATE = {"name": "late", "upstream": "origin/late"}


def why(gesture: str, name: str = "", *, branch: str = "main", base: str = BORN) -> str:
    place = {"task": {"branch": branch, "base_commit": base}, "local": [MAIN, OWN, LATE]}
    made = {
        "./i18n": "data:text/javascript," + quote("export const t = words"),
        "./leave": (SOURCES / "leave.ts").as_uri(),
    }
    return in_node(f"""
import {{ registerHooks }} from "node:module";
const made = {json.dumps(made)};
globalThis.words = (text, ...more) => text.replace(/\\{{(\\d)\\}}/g, (_, n) => more[n]);
registerHooks({{ resolve: (name, context, next) => name in made
  ? {{ url: made[name], shortCircuit: true }} : next(name, context) }});
const {{ whyNot }} = await import({json.dumps((SOURCES / "gestures.ts").as_uri())});
console.log(JSON.stringify(whyNot(...{json.dumps([gesture, place, name])})));
""")


@pytest.mark.parametrize("name", ["own", "late", "origin/late", "origin/new", "team/core/new"])
def test_one_goes_to_a_branch_or_to_the_copy_of_a_remote_one(name: str) -> None:
    assert why("switch", name) == ""


def test_from_a_branch_one_does_not_go_to_what_it_is_the_copy_of() -> None:
    assert why("switch", "origin/main") == "You are already here: main is its local copy."
    assert why("switch", "origin/main", branch="own") == ""


def test_another_branch_with_that_name_is_not_the_copy() -> None:
    for name, already in (
        ("team/main", "main, which follows origin/main"),
        ("team/own", "own, which does not follow team/own"),
    ):
        assert why("switch", name) == (
            f"There is already a branch {already}. To work on {name}, "
            "create a branch with another name: New branch from here."
        )


@pytest.mark.parametrize("branch", ["main", "own"])
def test_nothing_chosen_has_no_reason(branch: str) -> None:
    """A branch that follows nothing is the copy of nothing."""
    assert why("switch", "", branch=branch) == ""


@pytest.mark.parametrize(
    ("gesture", "said"),
    [
        ("rebase", "fresh has no commits to move yet."),
        ("revert", "fresh has no commits yet: make the first one."),
        ("stash", "fresh has no commits yet: make the first one."),
        ("push", "fresh has no commits yet: make the first one."),
    ],
)
def test_before_the_first_commit_there_is_nothing_to_work_on(gesture: str, said: str) -> None:
    sha256 = "6ef19b41225c5369f1c104d45d8d85efa9b057b53b14b4b9b939dd74decc5321"
    for base in (NO_FILES, sha256):
        assert why(gesture, branch="fresh", base=base) == said
        assert why("switch", "own", branch="fresh", base=base) == ""
    assert why(gesture) == ""
