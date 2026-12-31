"""Who waits for an answer: one rule for the number on the icon, the strip and the list."""

import shutil
from pathlib import Path

import pytest

from tests.test_connections import ask

SOURCE = Path(__file__).parent.parent / "frontend/src/waiting.ts"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")


def task(number: int, state: str, archived: bool = False) -> dict[str, object]:
    return {"id": number, "state": state, "archived": archived}


def waiting(tasks: list[dict[str, object]], open_one: int | None = None) -> object:
    return ask("m.waitingTasks(a, b).map((item) => item.id)", tasks, open_one, source=SOURCE)


def test_a_plan_to_approve_waits_like_a_permission() -> None:
    tasks = [task(1, "approval"), task(2, "plan"), task(3, "review"), task(4, "working")]
    assert waiting(tasks) == [1, 2]


def test_the_conversation_one_looks_at_is_not_counted() -> None:
    assert waiting([task(1, "approval"), task(2, "plan")], 1) == [2]


def test_what_can_be_answered_from_the_list_comes_first() -> None:
    assert waiting([task(1, "plan"), task(2, "approval")]) == [2, 1]


def test_a_plan_put_away_asks_nothing() -> None:
    """A task with a plan can be archived, one that waits for a permission cannot."""
    assert waiting([task(1, "plan", archived=True)]) == []
