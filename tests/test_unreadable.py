"""A file that may not be read, as the data a container writes as root, in the folder of a task."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from workbench.errors import WorkbenchError
from workbench.services import git

from .test_review import check
from .test_tools import write


@contextmanager
def closed(path: Path) -> Iterator[None]:
    mode = path.stat().st_mode
    path.chmod(0)
    try:
        yield
    finally:
        path.chmod(mode)


@pytest.mark.parametrize("name", ["data/dump", "shop/models.py"], ids=["new", "followed"])
def test_a_file_that_may_not_be_read_does_not_close_the_project(api, task, name) -> None:
    write(task.worktree, {name: "written by a container\n"})
    with closed(Path(task.worktree, name)):
        assert api.get(f"/api/tasks/{task.pk}/").status_code == 200


def test_the_review_names_the_file_that_may_not_be_read(api, task) -> None:
    """A diff without it would say it has shown everything."""
    write(task.worktree, {"data/dump": "x\n"})
    with closed(Path(task.worktree, "data/dump")):
        answer = api.get(f"/api/tasks/{task.pk}/diff/")
    assert answer.status_code == 409
    assert answer.json()["detail"].startswith("Cannot read data/dump. Check its permissions")


def test_no_point_is_saved_without_a_file(task) -> None:
    """Going back to such a point would delete the file as one made later."""
    write(task.worktree, {"data/dump": "x\n"})
    with (
        closed(Path(task.worktree, "data/dump")),
        pytest.raises(WorkbenchError, match=r"Cannot read data/dump\. Check its permissions"),
    ):
        git.checkpoint(task)


def test_going_back_deletes_nothing_while_a_file_may_not_be_read(task) -> None:
    saved = git.checkpoint(task)
    write(task.worktree, {"later.txt": "x\n", "data/dump": "precious\n"})
    with closed(Path(task.worktree, "data/dump")), pytest.raises(WorkbenchError):
        git.restore(task, saved)
    assert Path(task.worktree, "later.txt").exists()
    assert Path(task.worktree, "data/dump").read_text() == "precious\n"


def test_a_folder_closed_at_the_point_is_not_emptied_by_going_back_to_it(task) -> None:
    """Git leaves such a folder out with a warning only: its files are not new ones."""
    write(task.worktree, {"data/dump": "precious\n"})
    with closed(Path(task.worktree, "data")):
        saved = git.checkpoint(task)
    write(task.worktree, {"later.txt": "x\n"})
    git.restore(task, saved)
    assert Path(task.worktree, "data/dump").read_text() == "precious\n"
    assert not Path(task.worktree, "later.txt").exists()


def test_a_folder_opened_while_the_point_is_saved_is_not_emptied(task, monkeypatch) -> None:
    """What the point left out is what the reading of its files found closed, not a later one."""
    write(task.worktree, {"data/dump": "precious\n"})
    folder = Path(task.worktree, "data")
    mode = folder.stat().st_mode
    run = git.git

    def opening(cwd, *args, **options):
        if args[0] == "write-tree":  # the files have just been read, without the folder
            folder.chmod(mode)
        return run(cwd, *args, **options)

    with closed(folder):
        monkeypatch.setattr(git, "git", opening)
        saved = git.checkpoint(task)
    write(task.worktree, {"later.txt": "x\n"})
    git.restore(task, saved)
    assert Path(task.worktree, "data/dump").read_text() == "precious\n"
    assert not Path(task.worktree, "later.txt").exists()


def test_in_the_folder_of_the_project_only_a_commit_of_everything_is_refused(
    api, project, subscription
) -> None:
    """As git does: what was chosen is committed beside a file that may not be read."""
    task = api.post(f"/api/projects/{project.pk}/open/").json()
    write(project.path, {"chosen.txt": "x\n", "data/dump": "y\n"})
    commit = f"/api/tasks/{task['id']}/commit/"
    with closed(Path(project.path, "data/dump")):
        tree = api.get(f"/api/tasks/{task['id']}/").json()["gate"]["tree"]
        of_all = api.post(commit, {"message": "all", "tree": tree}, format="json")
        of_one = {"message": "one", "tree": tree, "paths": ["chosen.txt"]}
        assert api.post(commit, of_one, format="json").status_code == 200
    assert of_all.status_code == 409
    assert of_all.json()["detail"].startswith("Cannot read data/dump.")
    assert git.git(project.path, "show", "--name-only", "--format=%s").split() == [
        "one",
        "chosen.txt",
    ]


@pytest.mark.django_db(transaction=True)
def test_checks_beside_a_file_that_may_not_be_read_say_why(api, task) -> None:
    """What they looked at is told at their end, in the background: the result must not vanish."""
    task.project.checks = ["true"]
    task.project.save(update_fields=["checks"])
    write(task.worktree, {"data/dump": "x\n"})
    with closed(Path(task.worktree, "data/dump")):
        result = check(api, task)
    assert result["gate"]["checks"]["state"] == "failed"
    assert "Cannot read data/dump. Check its permissions" in result["checks"][-1]["output"]
