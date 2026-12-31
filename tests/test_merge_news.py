"""What the page says after a merge, run in Node: only the answers of the server are made up."""

import json
from pathlib import Path
from typing import Any

import pytest

from tests.test_editor import FRONTEND, in_node, pytestmark  # noqa: F401  # it needs Node too

SOURCE = json.dumps((FRONTEND / "src/merge.ts").as_uri())


def row(sha: str, *refs: str) -> dict[str, Any]:
    return {"sha": sha, "refs": list(refs)}


def told(
    copy: list[dict],
    folder: list[dict],
    *,
    name: str = "task/x",
    moved: bool = True,
    others: int = 0,
    worktree: str = "/w/x",
    fails: str = "",
) -> dict[str, Any]:
    """The notice, and what was read for it. Task 1 is the folder, 2 the copy, the others newer."""
    world = {
        "logs": {1: folder, 2: copy},
        "tasks": {2: {"id": 2, "base_commit": "base", "worktree": worktree}}
        | {
            n: {"id": n, "base_commit": "base", "worktree": f"/w/{n}"} for n in range(3, 3 + others)
        },
    }
    listed = [{"id": 1, "in_place": True, "state": "idle"}] + [
        {"id": n, "in_place": False, "state": "idle"} for n in world["tasks"]
    ]
    listed.append({"id": 99, "in_place": False, "state": "missing"})
    before = {"id": 1, "branch": "develop", "base_commit": "old"}
    after = before | {"base_commit": "new" if moved else "old"}
    return in_node(f"""
import {{ registerHooks }} from "node:module";
const world = {json.dumps(world)}, fails = {json.dumps(fails)};
const given = {json.dumps([before, after, name, listed])};
globalThis.asked = [];
globalThis.answer = async (url) => {{
  asked.push(url);
  if (fails && url.includes(fails)) throw new Error("the server is gone");
  const [, id, log, skip] = url.match(/^tasks\\/(\\d+)\\/(log\\/)?(?:\\?skip=(\\d+))?$/);
  if (!log) return world.tasks[id];
  return world.logs[id].slice(Number(skip ?? 0), Number(skip ?? 0) + 100);
}};
globalThis.words = (text, ...more) => text.replace(/\\{{(\\d)\\}}/g, (_, n) => more[n]);
const made = {{ "./api": "export const api = answer", "./i18n": "export const t = words" }};
registerHooks({{ resolve: (name, context, next) => name in made
  ? {{ url: `data:text/javascript,${{encodeURIComponent(made[name])}}`, shortCircuit: true }}
  : next(name, context) }});
const {{ mergeNews }} = await import({SOURCE});
const said = await mergeNews(...given);
console.log(JSON.stringify({{ ...said, asked }}));
""")


OWN = [row("c2", "task/x"), row("base", "main")]
ASIDE = [row("c2", "aside"), row("base", "task/x")]
LEFT = "The last commit of the task is not in develop. It is here: aside."


def many(count: int) -> list[dict[str, Any]]:
    return [row(f"n{n}") for n in range(count)]


@pytest.mark.parametrize(
    ("moved", "text"),
    [
        (True, "Merged into develop."),
        (False, "Nothing to merge: develop already has these commits."),
    ],
)
def test_a_copy_on_its_branch_is_merged_without_reading_the_history(moved, text) -> None:
    said = told(OWN, [], moved=moved)
    assert (said["text"], said["stays"]) == (text, False)
    assert said["asked"] == ["tasks/2/", "tasks/2/log/"]


def test_a_commit_on_another_branch_is_named_and_the_notice_stays() -> None:
    said = told(ASIDE, [row("new"), row("base"), row("c2")])
    assert (said["text"], said["stays"]) == (LEFT, True)
    said = told([row("c2c2c2c2c2c2", "HEAD"), row("base", "task/x")], [row("base")])
    assert said["text"].endswith("It is here: c2c2c2c2.")


def test_a_commit_that_arrived_by_another_way_is_merged() -> None:
    assert told(ASIDE, [*many(250), row("c2"), row("base")])["text"] == "Merged into develop."


def test_a_copy_that_left_its_start_behind() -> None:
    """The commit the task started from ends the search only where it is under the last one."""
    older = [row("c2", "aside"), row("root")]
    assert told(older, [row("base"), row("c2"), row("root")])["text"] == "Merged into develop."
    assert told(older, [row("base"), row("root")])["text"] == LEFT


def test_a_long_history_is_not_read_to_the_end() -> None:
    said = told([row("c2", "aside"), *many(150)], many(5000))
    assert (said["text"], said["stays"]) == ("The branch task/x is in develop.", False)
    assert len([url for url in said["asked"] if "skip" in url]) == 5


def test_not_every_copy_is_read() -> None:
    assert told(OWN, [], others=19)["text"] == "Merged into develop."
    said = told(OWN, [], others=60)
    assert said["text"] == "The branch task/x is in develop."
    assert len(said["asked"]) == 20


@pytest.mark.parametrize("fails", ["tasks/2/", "log/", "skip"])
def test_a_read_that_fails_does_not_make_the_merge_fail(fails) -> None:
    said = told(ASIDE, [], fails=fails)
    assert (said["text"], said["stays"]) == ("The branch task/x is in develop.", False)


@pytest.mark.parametrize("name", ["feature/x", "task/of-a-deleted-task", ""])
def test_a_branch_of_no_copy_is_simply_merged(name) -> None:
    assert told(OWN, [], name=name)["text"] == "Merged into develop."


@pytest.mark.django_db(transaction=True)
def test_the_copy_is_known_by_the_name_the_server_gives(task) -> None:
    """The branch is built on the server and taken apart on the page: the same rule, twice."""
    assert Path(task.worktree).name in task.branch
    log = [row("c2", "aside"), row("base", task.branch)]
    assert told(log, [row("base")], name=task.branch, worktree=task.worktree)["text"] == LEFT
