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


def compared(before: str, after: str, then: str) -> Any:
    """`then` runs on the state of an editor that compares two lists of lines. All in JavaScript."""
    return in_node(f"""
import {{ PRECISION, unsafe }} from {json.dumps((FRONTEND / "src/compare.ts").as_uri())};
import {{ getChunks, getOriginalDoc, unifiedMergeView }} from "@codemirror/merge";
import {{ EditorState }} from "@codemirror/state";
const many = (count, line) => Array.from({{ length: count }}, (_, n) => line(n));
const order = many(180, (n) => n).sort((a, b) => a * 7919 % 181 - b * 7919 % 181);
const row = (n) => `    total_${{n}} = compute(${{n * 7}}, "row")`;
const before = {before}, after = {after};
const view = unifiedMergeView({{ original: before.join("\\n"), diffConfig: PRECISION }});
const extensions = [view, unsafe];
let state = EditorState.create({{ doc: after.join("\\n"), extensions }});
const number = (at) => state.doc.lineAt(at).number;
// The work done, in milliseconds: the clock counts the other programs too.
const work = () => Object.values(process.cpuUsage()).reduce((a, b) => a + b) / 1000;
{then}
""")


SPARSE = "before.map((line, n) => n % 60 === 30 ? `    changed(${n})` : line)"
# Every line is there twice, so none tells where it was: nothing to hold on to.
TWICE = "many(5000, (n) => row(n % 2500))"
HALF = "before.map((line, n) => n % 2 ? `changed(${n})` : line)"
REWRITTEN = "before.map((_, n) => `const v${n * 7919 % before.length} = other(${n});`)"


@pytest.mark.parametrize("lines", [1200, 1800, 36000])
def test_the_comparison_of_a_long_file_marks_only_the_lines_that_changed(lines: int) -> None:
    """It gave up over 16,000 characters, then over 64,000: one block for all the changes."""
    blocks = "getChunks(state).chunks.map((chunk) => [number(chunk.fromB), number(chunk.endB)])"
    marked = compared(f"many({lines}, row)", SPARSE, f"console.log(JSON.stringify({blocks}));")
    assert marked == [[n, n] for n in range(31, lines + 1, 60)]


def test_the_comparison_is_the_same_on_a_busy_computer() -> None:
    """It looked for 10 ms: with the agents at work it gave up on files like any other."""
    blocks = """
let now = 0;
Date.now = performance.now = () => now += 1000;
state = EditorState.create({ doc: after.join("\\n"), extensions });
console.log(getChunks(state).chunks.length);
"""
    assert compared("many(1800, row)", SPARSE, blocks) == 30


def test_half_of_the_lines_changed_and_each_can_go_back() -> None:
    count = "console.log(getChunks(state).chunks.length);"
    assert compared("many(5000, row)", HALF, count) == 2500


def test_a_line_that_moved_far_does_not_hide_the_others() -> None:
    after = f"[...{SPARSE}.slice(1), before[0]]"
    count = "console.log(getChunks(state).chunks.length);"
    assert compared("many(36000, row)", after, count) == 600 + 2


def test_the_comparison_does_not_take_a_new_line_for_an_old_one() -> None:
    """A line is one character, and there are 65,536: the next would look like the first."""
    after = "['changed', ...before.slice(1)]"
    lines = (
        "console.log(JSON.stringify(getChunks(state).chunks.map((chunk) => number(chunk.fromB))));"
    )
    assert compared("many(65536, row)", after, lines) == [1]


def test_a_changed_line_still_shows_which_words_changed() -> None:
    words = """
const [chunk] = getChunks(state).chunks, start = chunk.fromB;
const text = (change) => state.sliceDoc(start + change.fromB, start + change.toB);
console.log(JSON.stringify(chunk.changes.map(text)));
"""
    after = "before.map((line, n) => n === 900 ? line.replace('compute', 'measure') : line)"
    assert compared("many(1800, row)", after, words) == ["measure"]


@pytest.mark.parametrize(
    ("before", "after", "given_up"),
    [
        ("many(1800, row)", SPARSE, False),
        # All is new: one block is the truth, and it can go back.
        ("many(1800, row)", REWRITTEN, False),
        # The blank lines between the paragraphs stay.
        (
            "many(300, (n) => n % 3 ? row(n) : '')",
            "before.map((line, n) => line && `const v${n} = 0;`)",
            False,
        ),
        # And so do the brackets, in a file written again.
        (
            "many(1800, (n) => n % 3 ? row(n) : '    }')",
            "before.map((line, n) => n % 3 ? `const v${n} = 0;` : line)",
            False,
        ),
        # Two functions that changed places.
        ("many(60, row)", "[...before.slice(30), ...before.slice(0, 30)]", False),
        (TWICE, HALF, True),
        ("many(600, (n) => row(n % 300))", HALF, True),
        # More different lines than the comparison can number.
        ("many(70000, row)", SPARSE, True),
    ],
)
def test_the_comparison_knows_when_it_gave_up(before: str, after: str, given_up: bool) -> None:
    """A block that also holds lines that did not change must not offer to take them all back."""
    assert compared(before, after, "console.log(state.field(unsafe));") is given_up


def test_the_reason_leaves_with_its_cause_and_the_cursor_does_not_ask_again() -> None:
    """Reading a long file again at every move of the cursor would make the cursor late."""
    code = """
const said = [state.field(unsafe)];
getOriginalDoc(state).sliceString = () => { throw new Error("read again"); };
state = state.update({ selection: { anchor: 9 } }).state;
said.push(state.field(unsafe));
delete getOriginalDoc(state).sliceString;
state = state.update({ changes: { from: 0, to: state.doc.length, insert: "short" } }).state;
console.log(JSON.stringify([...said, state.field(unsafe)]));
"""
    assert compared(TWICE, HALF, code) == [True, True, False]


def test_the_comparison_never_loses_a_character() -> None:
    """Between two changes the texts are the same, at the first line and at the last one too."""
    code = f"""
import {{ PRECISION, unsafe }} from {json.dumps((FRONTEND / "src/compare.ts").as_uri())};
import {{ presentableDiff, unifiedMergeView }} from "@codemirror/merge";
import {{ EditorState }} from "@codemirror/state";
let seed = 7;
const pick = (count) => (seed = seed * 48271 % 2147483647) % count;
const lines = ["", "}}", "a", "bb cc", "return total", "\U0001f600 x", "\U0001f601 x"];
const text = () => Array.from({{ length: pick(9) }}, () => lines[pick(lines.length)]).join("\\n");
const wrong = [];
for (let n = 0; n < 20000; n++) {{
  const a = text(), b = text();
  let rebuilt = "", at = 0;
  for (const change of presentableDiff(a, b, PRECISION)) {{
    rebuilt += a.slice(at, change.fromA) + b.slice(change.fromB, change.toB);
    at = change.toA;
  }}
  const extensions = [unifiedMergeView({{ original: a, diffConfig: PRECISION }}), unsafe];
  const state = EditorState.create({{ doc: b, extensions }});
  if (rebuilt + a.slice(at) !== b || state.field(unsafe)) wrong.push([a, b]);
}}
console.log(JSON.stringify(wrong.slice(0, 3)));
"""
    assert in_node(code) == []


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("many(1500, row)", REWRITTEN),
        ("many(5000, row)", REWRITTEN),
        ("many(5000, row)", HALF),
        (TWICE, HALF),
        ("many(5000, row)", "[...before].reverse()"),
        ("many(5000, (n) => `${n % 3}`)", "many(5000, (n) => `${n * n % 7 % 3}`)"),
        ("many(20000, row)", SPARSE),
        # Pieces of 60 lines that changed places: every one is a comparison of its own.
        (
            "many(15000, row)",
            "before.map((_, n) => before[(n - n % 60) * 77 % 15000 + n % 60])",
        ),
        ("[many(9000, row).join(' ')]", "[many(9000, (n) => `x${n * 7919 % 9000}`).join(' ')]"),
    ],
)
def test_a_key_does_not_wait_for_the_comparison(before: str, after: str) -> None:
    """Every key inside a block compares it again: over 50 ms the letters come late."""
    keys = """
const size = (chunk) => chunk.toB - chunk.fromB, times = [];
const largest = getChunks(state).chunks.reduce((a, b) => size(b) > size(a) ? b : a);
const middle = (largest.fromB + largest.endB) >> 1;
for (let n = 0; n < 15; n++) {
  const start = work();
  state = state.update({ changes: { from: middle + n, insert: "x" } }).state;
  times.push(work() - start);
}
console.log(times.sort((a, b) => a - b)[7]);
"""
    assert compared(before, after, keys) < 50


def test_a_whole_new_text_does_not_stop_the_editor() -> None:
    """The file opens, or the agent writes it again: all of it is compared, once."""
    opening = """
const times = [0, 1, 2].map(() => {
  const start = work();
  EditorState.create({ doc: state.doc, extensions });
  return work() - start;
});
console.log(Math.min(...times));
"""
    # Pieces of 200 lines in another order, always the same one.
    after = "order.flatMap((piece) => before.slice(piece * 200, piece * 200 + 200))"
    assert compared("many(36000, row)", after, opening) < 250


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
