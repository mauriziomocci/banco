"""How the editor reads the marks git leaves in a file, and what is left after a choice."""

import difflib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from workbench.services.git import parse_diff

SOURCE = Path(__file__).parent.parent / "frontend/src/conflicts.ts"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")


def ask(expression: str, *values: object) -> object:
    code = f"""import * as m from {json.dumps(SOURCE.as_uri())};
const [a, b] = {json.dumps(values)};
console.log(JSON.stringify({expression}));"""
    command = ["node", "--no-warnings", "--input-type=module", "-e", code]
    done = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    assert not done.returncode, done.stderr
    return json.loads(done.stdout)


def git(folder: Path, *args: str, stops: bool = False) -> None:
    identity = ["-c", "user.name=T", "-c", "user.email=t@example.com"]
    done = subprocess.run(["git", *identity, *args], cwd=folder, capture_output=True, check=False)
    assert bool(done.returncode) == stops, done.stderr


def merged(folder: Path, base: str, ours: str, theirs: str, *options: str) -> list[str]:
    """The lines git leaves after a merge of the two versions."""
    file = folder / "f.txt"
    git(folder, "init", "-b", "main")
    file.write_text(base)
    git(folder, "add", ".")
    git(folder, "commit", "-m", "base")
    git(folder, "switch", "-c", "other")
    file.write_text(theirs)
    git(folder, "commit", "-am", "theirs")
    git(folder, "switch", "main")
    file.write_text(ours)
    git(folder, "commit", "-am", "ours")
    git(folder, *options, "merge", "other", stops=True)
    return file.read_text().split("\n")


def resolved(lines: list[str], choice: str) -> list[str]:
    """Every conflict resolved the same way, from the last one."""
    for found in reversed(ask("m.readConflicts(a)", lines)):
        lines[found["from"] - 1 : found["to"]] = ask(f"m.chosen(a, b, '{choice}')", lines, found)
    return lines


def test_the_two_versions_are_read_and_chosen(tmp_path):
    lines = merged(tmp_path, "a\nb\nc\n", "a\nmine\nc\n", "a\nyours\nc\n")
    [found] = ask("m.readConflicts(a)", lines)
    assert (found["ours"]["name"], found["theirs"]["name"]) == ("HEAD", "other")
    assert resolved([*lines], "ours") == ["a", "mine", "c", ""]
    assert resolved([*lines], "theirs") == ["a", "yours", "c", ""]
    assert resolved([*lines], "both") == ["a", "mine", "yours", "c", ""]


@pytest.mark.parametrize("style", ["diff3", "zdiff3"])
def test_the_common_version_is_no_part_of_a_choice(tmp_path, style):
    options = ("-c", f"merge.conflictStyle={style}")
    lines = merged(tmp_path, "a\nb\nc\n", "a\nmine\nc\n", "a\nyours\nc\n", *options)
    assert any(line.startswith("|||||||") for line in lines)
    assert resolved([*lines], "both") == ["a", "mine", "yours", "c", ""]
    [found] = ask("m.readConflicts(a)", lines)
    assert lines[found["base"]["from"] : found["base"]["to"]] == ["b"]


def test_a_side_may_be_empty(tmp_path):
    lines = merged(tmp_path, "a\nb\nc\n", "a\nc\n", "a\nyours\nc\n")
    assert resolved([*lines], "ours") == ["a", "c", ""]


def test_a_block_that_can_be_read_in_two_ways_is_left_as_text(tmp_path):
    lines = merged(tmp_path, "x\n", "Testing\n=======\nmine\n", "Usage\nyours\n")
    assert lines.count("=======") == 2
    assert ask("m.readConflicts(a)", lines) == []


def test_two_conflicts_one_after_the_other(tmp_path):
    first = merged(tmp_path, "b\n", "mine\n", "yours\n")[:-1]
    assert [item["from"] for item in ask("m.readConflicts(a)", first * 2)] == [1, 6]


def test_longer_marks_and_what_only_looks_like_one():
    lines = ["<<<<<<<<< HEAD", "=======", "mine", "=========", "yours", ">>>>>>>>> other"]
    [found] = ask("m.readConflicts(a)", lines)
    assert ask("m.chosen(a, b, 'ours')", lines, found) == ["=======", "mine"]
    assert ask("m.readConflicts(a)", ["<<<<<<< HEAD", "mine", "=======", "yours"]) == []
    assert ask("m.readConflicts(a)", ["<<<<<<<HEAD", "=======", ">>>>>>> x"]) == []


def test_an_open_mark_does_not_hide_the_conflict_after_it():
    lines = ["<<<<<<< old", "text", "<<<<<<< HEAD", "mine", "=======", "yours", ">>>>>>> x"]
    assert [item["from"] for item in ask("m.readConflicts(a)", lines)] == [3]


def reread(before: list[str], after: list[str]) -> list[dict]:
    """What the window that reads a resolved file again gets from the server."""
    lines = difflib.unified_diff(before, after, "a", "b", lineterm="")
    file = parse_diff("\n".join(["diff --git a/f b/f", *list(lines)[2:]]))[0]
    return ask("m.reread(a, b)", file["lines"], after)


def test_a_resolved_file_shows_the_versions_and_what_came_out(tmp_path):
    lines = merged(tmp_path, "a\nb\nc\n", "a\nmine\nc\n", "a\nyours\nc\n")
    sides = {"ours": ["mine"], "theirs": ["yours"], "name": "other"}
    for text, came in (
        (["mine"], "ours"),
        (["yours"], "theirs"),
        (["mine", "yours"], "both"),
        (["by hand", "in two lines"], ""),
        ([], ""),
    ):
        found = reread(lines, ["a", *text, "c", ""])
        assert found == [{**sides, "now": text, "came": came}]


def test_long_versions_are_read_to_the_end(tmp_path):
    """The server leaves out the unchanged lines far from a change."""
    long = [f"line {n}" for n in range(30)]
    lines = merged(tmp_path, "a\nb\nc\n", "\n".join(["a", *long, "c", ""]), "a\nyours\nc\n")
    [found] = reread(lines, ["a", *long, "c", ""])
    assert (found["ours"], found["now"], found["came"]) == (long, long, "ours")


def test_every_conflict_keeps_its_own_result(tmp_path):
    middle = "\n".join(str(n) for n in range(12))
    text = "{}\n" + middle + "\n{}\n"
    lines = merged(tmp_path, text.format(1, 2), text.format("x", "y"), text.format("p", "q"))
    found = reread(lines, text.format("x", "q").split("\n"))
    assert [(one["now"], one["came"]) for one in found] == [(["x"], "ours"), (["q"], "theirs")]


def test_a_line_that_was_already_there_is_not_part_of_the_result():
    """Equal lines inside and after the conflict: the comparison may match the wrong one."""
    before = ["{", "<<<<<<< HEAD", "x", "}", "=======", "y", "}", ">>>>>>> other", "}", ""]
    for text, came in ((["x", "}"], "ours"), (["y", "}"], "theirs"), (["z"], "")):
        [found] = reread(before, ["{", *text, "}", ""])
        assert (found["now"], found["came"]) == (text, came)
