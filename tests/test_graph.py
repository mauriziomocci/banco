"""The lines next to the history (frontend/src/graph.ts), followed as an eye does."""

import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

GRAPH = Path(__file__).parent.parent / "frontend/src/graph.ts"


def why_not() -> str:
    """Node reads a TypeScript file by itself from 22.18 and from 23.6: an older one says so."""
    if not (node := shutil.which("node")):
        return "Node is not installed"
    asked = [node, "-p", "[process.version, process.features.typescript || ''].join(' ')"]
    version, _, reads = subprocess.run(asked, capture_output=True, text=True).stdout.partition(" ")
    return "" if reads.strip() else f"Node {version.strip()} does not read TypeScript: 22.18 does"


pytestmark = pytest.mark.skipif(bool(why_not()), reason=why_not() or "Node reads TypeScript")


def draw(histories: list[dict]) -> list[list[dict]]:
    code = f"""import {{ graphOf }} from {json.dumps(GRAPH.as_uri())};
let text = ""; for await (const part of process.stdin) text += part;
console.log(JSON.stringify(JSON.parse(text).map(({{ rows, branch }}) => graphOf(rows, branch))));"""
    done = subprocess.run(
        ["node", "--no-warnings", "--input-type=module", "-e", code],
        input=json.dumps(histories),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def row(sha: str, *parents: str, refs: tuple[str, ...] = ()) -> dict:
    return {"sha": sha, "parents": list(parents), "refs": list(refs)}


def any_history(seed: int) -> dict:
    """Children before their parents, as git gives them, with branches and merges at random."""
    luck = random.Random(seed)
    size = luck.randint(1, 40)
    rows = []
    for at in range(size):
        older = range(at + 1, min(size, at + 1 + luck.choice([1, 3, 12])))
        count = min(len(older), luck.choice([0, 1, 1, 1, 1, 2, 2, 3]))
        rows.append(row(str(at), *map(str, luck.sample(older, count))))
    rows[luck.randrange(size)]["refs"] = ["main"]
    # The last page may end before the parents of its commits.
    return {"rows": rows[: luck.randint(1, size)], "branch": "main"}


def follow(cells: list[dict], at: int, line: dict) -> tuple[int | None, list[dict]]:
    """Where a line that leaves a commit arrives, and the pieces it is made of."""
    lane, pieces = line["to"], [line]
    for below in range(at + 1, len(cells)):
        (piece,) = [
            one for one in cells[below]["lines"] if one["part"] != "bottom" and one["from"] == lane
        ]
        pieces.append(piece)
        if piece["part"] == "top":
            assert piece["to"] == cells[below]["lane"]
            return below, pieces
        lane = piece["to"]
    return None, pieces


def reached(rows: list[dict], start: str) -> set[str]:
    parents = {item["sha"]: item["parents"] for item in rows}
    found, left = set(), [start]
    while left:
        if (sha := left.pop()) not in found and sha in parents:
            found.add(sha)
            left += parents[sha]
    return found


def test_the_lines_go_from_every_commit_to_its_parents() -> None:
    histories = [any_history(seed) for seed in range(400)]
    for history, cells in zip(histories, draw(histories), strict=True):
        rows = history["rows"]
        shown = [item["sha"] for item in rows]
        head = next((item["sha"] for item in rows if item["refs"]), None)
        mine = reached(rows, head) if head else set()
        followed = []
        for at, (item, cell) in enumerate(zip(rows, cells, strict=True)):
            assert cell["mine"] == (item["sha"] in mine)
            leaving = [one for one in cell["lines"] if one["part"] == "bottom"]
            ends = [follow(cells, at, line) for line in leaving]
            assert sorted(shown[end] for end, _ in ends if end is not None) == sorted(
                parent for parent in item["parents"] if parent in shown
            )
            assert len(ends) == len(item["parents"])
            followed += [piece for _, pieces in ends for piece in pieces[1:]]
            # What is in the branch is one line without breaks down to its first commit.
            if cell["mine"]:
                assert all(piece["mine"] for _, pieces in ends for piece in pieces)
            # No line crosses a commit that is not its own.
            passing = {one["from"] for one in cell["lines"] if one["part"] == "whole"}
            assert cell["lane"] not in passing
        # And no line is left that comes from nowhere.
        arriving = [one for cell in cells for one in cell["lines"] if one["part"] != "bottom"]
        assert all(any(one is piece for piece in followed) for one in arriving)


def test_the_branch_one_is_on_is_the_first_line() -> None:
    rows = [
        row("remote", "tip", refs=("origin/main",)),
        row("side", "old", refs=("feature",)),
        row("tip", "old", "gone", refs=("main",)),
        row("gone", "old"),
        row("old"),
    ]
    (cells, detached) = draw(
        [
            {"rows": rows, "branch": "main"},
            {"rows": [{**one, "refs": ["HEAD"] * (one["sha"] == "side")} for one in rows]}
            | {"branch": "main"},
        ]
    )
    # What waits for that commit keeps its own line down to it.
    assert [cell["lane"] for cell in cells] == [1, 2, 0, 1, 0]
    assert [cell["mine"] for cell in cells] == [False, False, True, True, True]
    assert [cell["mine"] for cell in detached] == [False, True, False, False, True]
    assert detached[1]["lane"] == 0


def test_one_branch_alone_is_told_from_its_first_commit() -> None:
    """What it shares with the branch one is on is in both: the first row says whose they are."""
    rows = [row("other", "shared", refs=("feature",)), row("shared", refs=("main",))]
    ((one, both),) = draw([{"rows": rows, "branch": ""}])
    assert [(cell["lane"], cell["mine"]) for cell in (one, both)] == [(0, True), (0, True)]


@pytest.mark.parametrize(
    ("rows", "lanes"),
    [
        # Its commit is not read yet: its place is kept, or all the lines would move when it comes.
        ([row("a", "b"), row("b")], [1, 1]),
        ([row("tip", refs=("main",)), row("a", "b"), row("b")], [0, 0, 0]),
        # A merge from a branch that is already drawn: that one stays where it is.
        ([row("a", "b"), row("tip", "c", "b", refs=("main",)), row("b"), row("c")], [1, 0, 1, 0]),
        # Its own line ends in the one of the branch: the place is free for the other parent.
        (
            [
                row("tip", "old", refs=("main",)),
                row("a", "b"),
                row("b", "old", "c"),
                row("c", "old"),
                row("old"),
            ],
            [0, 1, 1, 1, 0],
        ),
    ],
)
def test_no_place_is_left_empty_and_no_line_moves_without_a_reason(rows, lanes) -> None:
    (cells,) = draw([{"rows": rows, "branch": "main"}])
    assert [cell["lane"] for cell in cells] == lanes


@pytest.mark.parametrize("last", [0, 50, 101, 150])
def test_the_lines_stay_where_they_are_when_older_commits_come(last) -> None:
    """Also when the branch one is on is so far behind that its last commit is on another page."""
    rows = [row(str(at), str(at + 1), *[str(at + 5)] * (at % 4 == 0)) for at in range(300)]
    rows[last]["refs"] = ["main"]
    (first, both) = draw([{"rows": rows[:100], "branch": "main"}, {"rows": rows, "branch": "main"}])
    assert both[:100] == first
