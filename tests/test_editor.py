"""Pieces of the editor that decide something, run in Node with the packages of the page."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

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
