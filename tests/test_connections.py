"""Which connection the page proposes for a new piece of work, and for a review."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).parent.parent / "frontend/src/connections.ts"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")

SUBSCRIPTION = {"id": 1, "kind": "subscription", "is_default": True, "has_key": False}
CONSOLE = {"id": 2, "kind": "anthropic", "is_default": False, "has_key": False}
STUDIO = {"id": 3, "kind": "openai", "is_default": False, "has_key": False}


def ask(expression: str, *values: object, source: Path = SOURCE) -> object:
    """Asks a module of the page, read by node: `m` is the module, `a` to `d` the values."""
    code = f"""import * as m from {json.dumps(source.as_uri())};
const [a, b, c, d] = {json.dumps(values)};
console.log(JSON.stringify({expression}));"""
    command = ["node", "--no-warnings", "--input-type=module", "-e", code]
    done = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    assert not done.returncode, done.stderr
    return json.loads(done.stdout)


def seen(logged_in: bool) -> list[dict[str, object]]:
    """The three connections as the page holds them."""
    items = [SUBSCRIPTION, CONSOLE, STUDIO]
    return [item | {"connected": ask("m.connected(a, b)", item, logged_in)} for item in items]


@pytest.mark.parametrize(
    ("item", "logged_in", "expected"),
    [
        (SUBSCRIPTION, True, True),
        (SUBSCRIPTION, False, False),
        (CONSOLE, True, False),
        (CONSOLE | {"has_key": True}, False, True),
        # A local server asks for no key: only calling it would tell more.
        (STUDIO, False, True),
    ],
)
def test_what_the_page_can_tell_of_a_connection(item, logged_in, expected) -> None:
    assert ask("m.connected(a, b)", item, logged_in) is expected


def test_the_subscription_is_not_called_missing_before_banco_has_looked() -> None:
    assert ask("m.connected(a)", SUBSCRIPTION) is True


def kept(provider: int, model: str = "", usual: int = 1) -> dict[str, object]:
    """A choice as the browser keeps it: `usual` was the default connection at that moment."""
    return {"provider": provider, "model": model, "usual": usual}


@pytest.mark.parametrize(
    ("logged_in", "last", "expected"),
    [
        (True, kept(0, usual=0), {"provider": 1, "model": ""}),
        (True, kept(3, "qwen"), {"provider": 3, "model": "qwen"}),
        # The default one is not logged in: the first that can answer.
        (False, kept(0, usual=0), {"provider": 3, "model": ""}),
        # The one chosen last has lost its key: its model does not move to another.
        (True, kept(2, "opus"), {"provider": 1, "model": ""}),
        # Another default has been set since: that is the choice made last.
        (True, kept(3, "qwen", usual=2), {"provider": 1, "model": ""}),
    ],
)
def test_a_new_task_starts_from_what_was_chosen_last(logged_in, last, expected) -> None:
    assert ask("m.startFrom(a, b)", seen(logged_in), last) == expected


def test_with_nothing_connected_the_default_one_is_still_there_to_choose() -> None:
    items = [item | {"connected": False} for item in (CONSOLE, SUBSCRIPTION)]
    assert ask("m.startFrom(a, b)", items, {"provider": 0, "model": ""}) == {
        "provider": 1,
        "model": "",
    }


@pytest.mark.parametrize(
    ("logged_in", "author", "last", "expected"),
    [
        # The key of the second one is missing: it is skipped.
        (True, 1, 0, 3),
        (True, 3, 0, 1),
        # The one asked last, when somebody else wrote the task.
        (True, 2, 3, 3),
        # From memory never the author: a model would read its own work again.
        (True, 3, 3, 1),
        (False, 3, 1, 3),
        (False, 3, 0, 3),
    ],
)
def test_the_review_starts_from_who_reviewed_last(logged_in, author, last, expected) -> None:
    assert ask("m.reviewerFor(a, b, c)", seen(logged_in), author, last) == expected


@pytest.mark.parametrize(
    ("logged_in", "picked", "expected"),
    [
        # The author, picked on purpose.
        (True, 3, 3),
        # It has no key any more, or it is no longer there: not what "Request review" may send.
        (True, 2, 1),
        (True, 9, 1),
        (False, 1, 3),
    ],
    ids=["author", "key gone", "removed", "logged out"],
)
def test_who_was_picked_holds_while_it_can_answer(logged_in, picked, expected) -> None:
    assert ask("m.reviewerFor(a, b, c, d)", seen(logged_in), 3, 0, picked) == expected
