"""Pieces of the editor that decide something, run in Node with the packages of the page."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from workbench.services import modules

FRONTEND = Path(__file__).parent.parent / "frontend"
PACKAGES = FRONTEND / "node_modules/@codemirror"

pytestmark = pytest.mark.skipif(
    not shutil.which("node") or not PACKAGES.is_dir(),
    reason="Needs Node and the packages of the page: npm ci in frontend",
)


def in_node(code: str) -> Any:
    done = subprocess.run(
        ["node", "--no-warnings", "--input-type=module", "-e", code],
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_comparison_of_a_long_file_marks_only_the_lines_that_changed() -> None:
    """It gave up over 16,000 characters: one block from the first change to the last."""
    code = f"""
import {{ PRECISION }} from {json.dumps((FRONTEND / "src/compare.ts").as_uri())};
import {{ Chunk }} from "@codemirror/merge";
import {{ Text }} from "@codemirror/state";
const line = (_, n) => `    total_${{n}} = compute(${{n * 7}}, "row")`;
const before = Array.from({{ length: 1200 }}, line);
const after = before.map((line, n) => n % 60 === 30 ? `    changed(${{n}})` : line);
const chunks = Chunk.build(Text.of(before), Text.of(after), PRECISION);
const doc = Text.of(after);
const number = (at) => doc.lineAt(at).number;
console.log(JSON.stringify(chunks.map((chunk) => [number(chunk.fromB), number(chunk.endB)])));
"""
    assert in_node(code) == [[n, n] for n in range(31, 1201, 60)]


@pytest.mark.parametrize(
    ("counts", "all_cut", "files"),
    [
        ([3, 2], False, []),
        ([50, 2], True, ["f0"]),
        ([49], False, []),
        ([50] * 6, True, [f"f{n}" for n in range(6)]),
        ([40] * 7 + [20], True, []),
    ],
)
def test_the_search_says_when_it_stopped(
    counts: list[int], all_cut: bool, files: list[str]
) -> None:
    """The server gives 50 lines of a file and 300 in all: who reads must know there may be more."""
    code = f"""
import {{ stoppedAt }} from {json.dumps((FRONTEND / "src/hits.ts").as_uri())};
const hits = {json.dumps(counts)}.flatMap((count, n) => Array(count).fill({{ path: `f${{n}}` }}));
const {{ any, files }} = stoppedAt(hits);
console.log(JSON.stringify([any, [...files]]));
"""
    assert in_node(code) == [all_cut, files]


def test_the_page_knows_where_the_server_stops_searching(repo: Path) -> None:
    code = f"""
import {{ IN_A_FILE, IN_ALL }} from {json.dumps((FRONTEND / "src/hits.ts").as_uri())};
console.log(JSON.stringify([IN_A_FILE, IN_ALL]));
"""
    in_a_file, in_all = in_node(code)
    (repo / "many0.txt").write_text("needle\n" * (in_a_file + 1))
    assert len(modules.search(str(repo), "needle")) == in_a_file
    for n in range(1, in_all // in_a_file + 1):
        (repo / f"many{n}.txt").write_text("needle\n" * in_a_file)
    assert len(modules.search(str(repo), "needle")) == in_all
