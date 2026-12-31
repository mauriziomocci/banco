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
import {{ BY_LINES }} from {json.dumps((FRONTEND / "src/compare.ts").as_uri())};
import {{ getChunks, getOriginalDoc, presentableDiff, unifiedMergeView }} from "@codemirror/merge";
import {{ EditorState }} from "@codemirror/state";
const many = (count, line) => Array.from({{ length: count }}, (_, n) => line(n));
const order = many(180, (n) => n).sort((a, b) => a * 7919 % 181 - b * 7919 % 181);
const row = (n) => `    total_${{n}} = compute(${{n * 7}}, "row")`;
const before = {before}, after = {after};
const view = unifiedMergeView({{ original: before.join("\\n"), diffConfig: BY_LINES }});
const extensions = [view];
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
BUT_BRACES = "before.map((line, n) => n % 10 ? `const v${n} = 0;` : line)"
MANY = "many(56400, row)"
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
    """Lines are compared as numbers: the line 65,537 is not the first one again."""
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
    ("before", "after", "blocks"),
    [
        ("many(1800, row)", SPARSE, 30),
        # All is new: one block is the truth.
        ("many(1800, row)", REWRITTEN, 1),
        # A file written again, but for the lines that close a call or a function.
        *(
            (
                f"many({count} * 3, (n) => n % 3 ? row(n) : '{closing}')",
                "before.map((line, n) => n % 3 ? `const v${n} = 0;` : line)",
                count,
            )
            for count in (19, 20, 600)
            for closing in ("}", "    });", "    return total")
        ),
        # The same, with fewer of those lines than before.
        (
            "many(1800, (n) => n % 3 ? row(n) : '    });')",
            "many(1500, (n) => n % 3 ? `const v${n} = 0;` : '    });')",
            500,
        ),
        # Two functions that changed places: one goes, one comes.
        ("many(61, row)", "[...before.slice(30, 60), ...before.slice(0, 30), before[60]]", 2),
        (TWICE, HALF, 2500),
        ("many(600, (n) => row(n % 300))", HALF, 300),
        ("many(70000, row)", SPARSE, 1167),
        # For the package a line is a character. Over 65,536 different lines the characters
        # start again, and new lines look like old ones.
        ("many(15000, row)", "many(60000, (n) => `const v${n} = 0;`)", 1),
        # Over 55,296 a character is half of another, and the package never ends: here one line
        # comes back between two halves.
        (f"[...{MANY}, ...{MANY}.toSpliced(0xdbff, 1)]", f"[...{MANY}, ...{MANY}]", 1),
    ],
)
def test_a_block_holds_only_lines_that_changed(before: str, after: str, blocks: int) -> None:
    """A block goes back as a whole: with other lines inside, more goes back than it shows."""
    code = """
const { chunks } = getChunks(state), old = getOriginalDoc(state);
const wrong = chunks.filter((chunk) => {
  const was = new Set(old.sliceString(chunk.fromA, chunk.endA).split("\\n"));
  return state.sliceDoc(chunk.fromB, chunk.endB).split("\\n").some((line) => line && was.has(line));
});
console.log(JSON.stringify([chunks.length, wrong.length]));
"""
    assert compared(before, after, code) == [blocks, 0]


def test_the_comparison_never_loses_a_character() -> None:
    """Between two changes the texts are the same, at the first line and at the last one too."""
    code = f"""
import {{ BY_LINES }} from {json.dumps((FRONTEND / "src/compare.ts").as_uri())};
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
  for (const change of presentableDiff(a, b, BY_LINES)) {{
    rebuilt += a.slice(at, change.fromA) + b.slice(change.fromB, change.toB);
    at = change.toA;
  }}
  if (rebuilt + a.slice(at) !== b) wrong.push([a, b]);
}}
console.log(JSON.stringify(wrong.slice(0, 3)));
"""
    assert in_node(code) == []


@pytest.mark.parametrize(
    ("before", "after", "starts"),
    [
        # The package puts an empty change on the lines that stayed, the two "b".
        ("['a', 'a', 'b', 'b']", "['b', 'b', 'c']", [[0, 0], [6, 2]]),
        # Between the new line and the one that changed there is only a brace.
        ("['}', 'x = one']", "['open()', '}', 'x = two']", [[0, 0], [2, 9]]),
    ],
)
def test_without_time_two_changes_stay_two_blocks(before: str, after: str, starts: list) -> None:
    blocks = """
let now = 0;
Date.now = () => now += 1000;
state = EditorState.create({ doc: after.join("\\n"), extensions });
console.log(JSON.stringify(getChunks(state).chunks.map(({ fromA, fromB }) => [fromA, fromB])));
"""
    assert compared(before, after, blocks) == starts


def test_the_time_that_ends_to_the_millisecond_is_no_time() -> None:
    """For the package 0 milliseconds are no limit: a long line would take all the time it wants."""
    asked = """
let now = 0, asked = 0;
Date.now = () => { asked++; return now += 50; };
BY_LINES.override("one line", "another text");
console.log(asked);
"""
    # Twice to know how much is left, then the package: when it starts, and when it looks.
    assert compared("['']", "['']", asked) == 4


@pytest.mark.parametrize("step", [1000, 10])
def test_without_time_for_the_words_no_change_is_lost(step: int) -> None:
    """The first clock stands still. The second is late at once, or in the middle of the work."""
    code = f"""
import {{ BY_LINES }} from {json.dumps((FRONTEND / "src/compare.ts").as_uri())};
import {{ getChunks, presentableDiff, unifiedMergeView }} from "@codemirror/merge";
import {{ EditorState }} from "@codemirror/state";
let seed = 7, now = 0;
const pick = (count) => (seed = seed * 48271 % 2147483647) % count;
const code = ["bb cc", "return a + b", "return c + b", "x = one", "x = two", "y = one", "}});"];
const lines = ["", "}}", "a", ...code];
const any = () => Array.from({{ length: pick(12) }}, () => lines[pick(lines.length)]);
// The package makes a block larger next to a line that is repeated, or of one character.
const apart = () => {{
  const some = code.filter(() => pick(3)), at = pick(code.length);
  return [...some.slice(at), ...some.slice(0, at)];
}};
const blocks = (original, doc) => {{
  const extensions = [unifiedMergeView({{ original, diffConfig: BY_LINES }})];
  const {{ chunks }} = getChunks(EditorState.create({{ doc, extensions }}));
  return JSON.stringify(chunks.map(({{ fromA, endA, fromB, endB }}) => [fromA, endA, fromB, endB]));
}};
const wrong = [];
let cut = 0;
for (let n = 0; n < 20000; n++) {{
  const text = n % 2 ? any : apart, a = text().join("\\n"), b = text().join("\\n");
  Date.now = () => 0;
  const all = blocks(a, b), words = JSON.stringify(presentableDiff(a, b, BY_LINES));
  Date.now = () => now += {step};
  now = 0;
  const marked = presentableDiff(a, b, BY_LINES);
  if (JSON.stringify(marked) !== words) cut++;
  let rebuilt = "", at = 0;
  for (const change of marked) {{
    rebuilt += a.slice(at, change.fromA) + b.slice(change.fromB, change.toB);
    at = change.toA;
  }}
  if ((text === apart && blocks(a, b) !== all) || rebuilt + a.slice(at) !== b) wrong.push([a, b]);
}}
console.log(JSON.stringify([wrong.slice(0, 1), cut > 0]));
"""
    assert in_node(code) == [[], True]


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


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # Pieces of 200 lines in another order, always the same one.
        (
            "many(36000, row)",
            "order.flatMap((piece) => before.slice(piece * 200, piece * 200 + 200))",
        ),
        # All is new but the braces: 3,300 blocks, with other words in every line.
        ("many(33000, (n) => n % 10 ? row(n) : '}')", BUT_BRACES),
    ],
)
def test_a_whole_new_text_does_not_stop_the_editor(before: str, after: str) -> None:
    """The file opens, or the agent writes it again: all of it is compared, once."""
    opening = """
const times = [0, 1, 2].map(() => {
  const start = work();
  EditorState.create({ doc: state.doc, extensions });
  return work() - start;
});
console.log(Math.min(...times));
"""
    assert compared(before, after, opening) < 250


def test_the_package_is_given_no_small_changes_to_join() -> None:
    """It joins them one at a time and moves all the others: 122,860 stopped it for 8 seconds."""
    before = "many(1100, (n) => n % 10 ? row(n) : '}')"
    count = """
Date.now = () => 0;
const old = getOriginalDoc(state).toString(), now = state.doc.toString();
const given = BY_LINES.override(old, now).length;
console.log(JSON.stringify([given, presentableDiff(old, now, BY_LINES).length]));
"""
    given, shown = compared(before, BUT_BRACES, count)
    assert given == shown


@pytest.mark.parametrize(
    ("counts", "shown", "more", "files"),
    [
        ([3, 2], 5, False, []),
        # Exactly as many as fit is all there is.
        ([50, 2], 52, False, []),
        ([51, 2], 52, True, ["f0"]),
        ([50] * 6, 300, False, []),
        ([50] * 6 + [1], 300, True, []),
        ([51] * 5 + [46], 296, True, [f"f{n}" for n in range(5)]),
    ],
)
def test_the_search_says_what_it_left_out(
    counts: list[int], shown: int, more: bool, files: list[str]
) -> None:
    """Who reads must know there is more, and only when there is."""
    code = f"""
import {{ firstOf }} from {json.dumps((FRONTEND / "src/hits.ts").as_uri())};
const hits = {json.dumps(counts)}.flatMap((count, n) => Array(count).fill({{ path: `f${{n}}` }}));
const {{ shown, more, cut }} = firstOf(hits);
console.log(JSON.stringify([shown.length, more, [...cut]]));
"""
    assert in_node(code) == [shown, more, files]


def test_the_server_gives_one_more_than_the_page_shows(repo: Path) -> None:
    code = f"""
import {{ IN_A_FILE, IN_ALL }} from {json.dumps((FRONTEND / "src/hits.ts").as_uri())};
console.log(JSON.stringify([IN_A_FILE, IN_ALL]));
"""
    in_a_file, in_all = in_node(code)
    (repo / "many0.txt").write_text("needle\n" * (in_a_file + 2))
    assert len(modules.search(str(repo), "needle")) == in_a_file + 1
    for n in range(1, in_all // in_a_file + 1):
        (repo / f"many{n}.txt").write_text("needle\n" * in_a_file)
    assert len(modules.search(str(repo), "needle")) == in_all + 1


@pytest.mark.parametrize("script", ["anchor_cases.mjs", "anchor_random.mjs"])
def test_a_comment_stays_on_its_line_or_on_none(script: str) -> None:
    """Never on an equal one: the cases by hand, then 8,000 files changed at random."""
    assert in_node((Path(__file__).parent / script).read_text()) == []


def test_a_text_written_in_another_style_is_never_lost() -> None:
    """The formatter writes over what is on the page: the changes must make its text."""
    code = f"""
import {{ changesBetween, inAnyStyle }} from {json.dumps((FRONTEND / "src/compare.ts").as_uri())};
import {{ Text, ChangeSet }} from "@codemirror/state";
let seed = 7;
const pick = (count) => (seed = seed * 48271 % 2147483647) % count;
const lines = ["", " ", "}}", "a", " a", "a ", "'a'", '"a"', "b;", "b", "f(a, b)", "f(a,b,)"];
const text = () => Array.from({{ length: pick(9) }}, () => lines[pick(lines.length)]).join("\\n");
const wrong = [];
for (let n = 0; n < 20000; n++) {{
  const a = text(), b = text(), changes = changesBetween(a, b, inAnyStyle);
  const made = ChangeSet.of(changes, a.length).apply(Text.of(a.split("\\n")));
  if (made.toString() !== b) wrong.push([a, b]);
}}
console.log(JSON.stringify(wrong.slice(0, 3)));
"""
    assert in_node(code) == []
