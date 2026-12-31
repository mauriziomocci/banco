"""What would be lost by leaving the commits made on no branch, run in Node."""

import json

import pytest

from tests.test_editor import FRONTEND, in_node, pytestmark  # noqa: F401  # it needs Node too

SOURCE = json.dumps((FRONTEND / "src/leave.ts").as_uri())


@pytest.mark.parametrize(
    ("branch", "ahead", "only"),
    [("HEAD 1a2b3c4d", 2, 2), ("HEAD 1a2b3c4d", 0, 0), ("main", 2, 0), ("HEAD/x", 2, 0)],
)
def test_only_the_commits_on_no_branch_are_left_behind(branch, ahead, only) -> None:
    """Those of a branch stay on it, sent or not."""
    task = json.dumps({"branch": branch, "repository": {"ahead": ahead}})
    script = f"console.log(JSON.stringify((await import({SOURCE})).leftBehind({task})));"
    assert in_node(script) == only
