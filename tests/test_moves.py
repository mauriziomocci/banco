"""Where a card falls on the board: the page shows it before the server has written it."""

import json

import pytest

from tests.page import in_node, needs_node
from workbench.models import Project, WorkItem
from workbench.services import board

pytestmark = needs_node


def moved(items: list[dict], moves: list[tuple[int, str, int]]) -> list[dict]:
    """Each move on the same board: what is asked of the server, and what the page shows."""
    sent = f"const items = {json.dumps(items)}, moves = {json.dumps(moves)};"
    return in_node("board.ts", f"{sent} return moves.map((move) => page.moved(items, ...move));")


@pytest.fixture
def items(project: Project) -> list[dict]:
    """Two columns that alternate, and an empty one."""
    for position, state in enumerate(["todo", "doing", "todo", "doing", "todo"]):
        project.work_items.create(title="abcde"[position], state=state, position=position)
    return list(project.work_items.values("id", "title", "state"))


def test_the_page_shows_a_card_where_the_server_puts_it(project, items) -> None:
    """Every card, in every place of every column."""
    held = {state: [i["id"] for i in items if i["state"] == state] for state in ("todo", "doing")}
    moves = [
        (item["id"], state, row)
        for item in items
        for state in ("todo", "doing", "done")
        for row in range(len(set(held.get(state, [])) - {item["id"]}) + 1)
    ]
    assert len(moves) == 3 * (3 + 3 + 1) + 2 * (4 + 2 + 1)
    for (pk, state, row), shown in zip(moves, moved(items, moves), strict=True):
        for position, item in enumerate(items):
            before = {"position": position, "state": item["state"]}
            WorkItem.objects.filter(pk=item["id"]).update(**before)
        after = project.work_items.filter(pk=shown["after"]).first()
        board.change(project.work_items.get(pk=pk), {"state": state, "after": after})
        written = list(project.work_items.values("id", "title", "state"))
        assert shown["items"] == written, (pk, state, row)
        assert [i["id"] for i in written if i["state"] == state].index(pk) == row


def test_during_a_search_a_card_goes_under_the_one_in_sight(items) -> None:
    seen = [item for item in items if item["title"] in "ace"]
    first, middle, last = (item["id"] for item in seen)
    said = moved(seen, [(first, "todo", 1), (last, "todo", 0)])
    assert [one["after"] for one in said] == [middle, None]
