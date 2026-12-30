"""What would be lost by leaving the commits made on no branch, run in Node."""

import json

import pytest

from tests.test_editor import FRONTEND, in_node, pytestmark  # noqa: F401  # it needs Node too

SOURCE = json.dumps((FRONTEND / "src/leave.ts").as_uri())


def left(branch: str, ahead: int) -> dict:
    task = {"id": 7, "branch": branch, "repository": {"ahead": ahead}}
    return in_node(f"""
import {{ registerHooks }} from "node:module";
globalThis.asked = [];
globalThis.answer = async (url) => {{ asked.push(url); return {json.dumps(task)}; }};
const made = "data:text/javascript," + encodeURIComponent("export const api = answer");
registerHooks({{ resolve: (name, context, next) =>
  name === "./api" ? {{ url: made, shortCircuit: true }} : next(name, context) }});
const {{ leftBehind }} = await import({SOURCE});
console.log(JSON.stringify({{ only: await leftBehind(7), asked }}));
""")


@pytest.mark.parametrize(
    ("branch", "ahead", "only"),
    [("HEAD 1a2b3c4d", 2, 2), ("HEAD 1a2b3c4d", 0, 0), ("main", 2, 0), ("HEAD/x", 2, 0)],
)
def test_only_the_commits_on_no_branch_are_left_behind(branch, ahead, only) -> None:
    """Those of a branch stay on it, sent or not. The folder is read now: the page may be late."""
    assert left(branch, ahead) == {"only": only, "asked": ["tasks/7/"]}
