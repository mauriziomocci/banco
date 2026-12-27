"""Work in the project folder itself, with everyday git."""

import re
import subprocess
from hashlib import sha1
from itertools import count
from pathlib import Path

import pytest

from tests.conftest import run
from workbench.models import Project, Task
from workbench.services import git, gitlab, history, repository
from workbench.services.shell import capture

pytestmark = pytest.mark.django_db(transaction=True)


def sh(root, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def folder(api, project, subscription) -> Task:
    data = api.post(f"/api/projects/{project.pk}/open/").json()
    return Task.objects.get(pk=data["id"])


@pytest.fixture
def call(api, folder):
    def send(action: str, expected: int = 200, **data):
        body = {"action": action, **data}
        response = api.post(f"/api/tasks/{folder.pk}/git/", body, format="json")
        assert response.status_code == expected, response.json()
        return response.json()

    return send


@pytest.fixture
def detail(api, folder):
    return lambda: api.get(f"/api/tasks/{folder.pk}/").json()


@pytest.fixture
def remote(repo, tmp_path) -> Path:
    """A bare remote and a colleague's clone."""
    run(tmp_path, "git", "clone", "-q", "--bare", str(repo), "remote.git")
    run(repo, "git", "remote", "add", "origin", str(tmp_path / "remote.git"))
    run(repo, "git", "push", "-qu", "origin", "main")
    run(tmp_path, "git", "clone", "-q", "remote.git", "colleague")
    other = tmp_path / "colleague"
    run(other, "git", "config", "user.email", "ada@example.com")
    run(other, "git", "config", "user.name", "Ada")
    return other


def add(root: Path, name: str, text: str, message: str) -> None:
    (root / name).write_text(text)
    run(root, "git", "add", "-A")
    run(root, "git", "commit", "-qm", message)


def test_opens_the_folder_on_its_current_branch(api, repo, project, folder, detail) -> None:
    run(repo, "git", "switch", "-qc", "feature/x")
    data = detail()
    assert (data["worktree"], data["branch"], data["in_place"]) == (str(repo), "feature/x", True)
    again = api.post(f"/api/projects/{project.pk}/open/").json()
    assert again["id"] == folder.pk


def test_removing_it_never_touches_the_folder(api, repo, project, folder) -> None:
    (repo / "draft.txt").write_text("mine")
    assert api.delete(f"/api/tasks/{folder.pk}/").status_code == 204
    assert (repo / "draft.txt").read_text() == "mine"
    assert sh(repo, "branch", "--show-current") == "main"
    api.post(f"/api/projects/{project.pk}/open/")
    assert api.delete(f"/api/projects/{project.pk}/").status_code == 204
    assert (repo / "draft.txt").exists()
    assert not Project.objects.exists()


def test_create_switch_and_delete_branches(repo, folder, call, detail) -> None:
    assert call("create", name="feature/a")["branch"] == "feature/a"
    add(repo, "a.txt", "a", "feat: a")
    assert call("switch", name="main")["branch"] == "main"
    assert not (repo / "a.txt").exists()
    assert "has commits that are not" in str(call("delete", 409, name="feature/a"))
    call("delete", name="feature/a", force=True)
    call("create", 409, name="bad name")
    call("create", 409, name="-f")
    call("switch", 409, name="--detach")


def test_dirty_files_that_would_be_lost_stop_a_switch(repo, folder, call) -> None:
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "pytest.ini", "[pytest]\n", "test: ini")
    run(repo, "git", "switch", "-q", "main")
    (repo / "pytest.ini").write_text("mine")
    assert "uncommitted changes" in str(call("switch", 409, name="other"))
    assert (repo / "pytest.ini").read_text() == "mine"
    call("stash", name="provvisorio")
    call("switch", name="other")
    call("switch", name="main")
    call("unstash", name="stash@{0}")
    assert (repo / "pytest.ini").read_text() == "mine"


def test_pull_push_and_remote_branches(api, repo, remote, folder, call, detail) -> None:
    add(remote, "b.txt", "b", "feat: b")
    run(remote, "git", "push", "-q")
    run(remote, "git", "switch", "-qc", "feature/remote")
    run(remote, "git", "push", "-qu", "origin", "feature/remote")
    assert call("fetch")["repository"]["behind"] == 1
    call("pull")
    assert (repo / "b.txt").exists()
    names = [b["name"] for b in api.get(f"/api/tasks/{folder.pk}/git/").json()["remote"]]
    assert "origin/feature/remote" in names
    assert call("switch", name="origin/feature/remote")["branch"] == "feature/remote"
    add(repo, "c.txt", "c", "feat: c")
    data = detail()
    assert (data["repository"]["ahead"], data["gate"]["can_push"]) == (1, True)
    assert api.post(f"/api/tasks/{folder.pk}/push/").status_code == 200
    data = detail()
    assert (data["repository"]["ahead"], data["gate"]["can_push"]) == (0, False)


@pytest.mark.parametrize(
    "commands, branch, goes, follows",
    [
        (["push -qu fork HEAD:refs/heads/own", "switch -qc own fork/own"], "own", "fork", "fork"),
        (["switch -qc own fork/main"], "own", "origin", "origin"),
        (["config remote.pushDefault fork"], "main", "fork", "origin"),
        (["config branch.main.pushRemote fork"], "main", "fork", "origin"),
    ],
    ids=["its own remote", "born from another branch", "asked for all", "asked for one"],
)
def test_push_goes_where_git_would_send_it(
    api, repo, remote, folder, tmp_path, commands, branch, goes, follows
) -> None:
    """A commit sent to another remote may be public before anybody notices."""
    run(tmp_path, "git", "init", "-q", "--bare", "fork.git")
    run(repo, "git", "remote", "add", "fork", str(tmp_path / "fork.git"))
    run(repo, "git", "push", "-q", "fork", "main")
    run(repo, "git", "branch", "-q", "-u", "origin/main", "main")
    for command in commands:
        run(repo, "git", *command.split())
    add(repo, "c.txt", "c", "feat: c")
    assert api.post(f"/api/tasks/{folder.pk}/push/").status_code == 200
    for name in ("origin", "fork"):
        found = git.git(repo, "ls-remote", name, f"refs/heads/{branch}")
        assert found.startswith(git.git(repo, "rev-parse", "HEAD").strip()) is (name == goes)
    assert git.git(repo, "config", f"branch.{branch}.remote").strip() == follows


def test_conflicts_are_shown_resolved_and_committed(api, repo, folder, call, detail) -> None:
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    state = call("merge", name="other")["repository"]
    assert (state["operation"], state["conflicts"]) == ("merge", ["pytest.ini"])
    assert "still conflicts to resolve" in str(call("continue", 409))
    body = {"message": "x", "tree": detail()["gate"]["tree"]}
    refused = api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json")
    assert refused.status_code == 409
    call("abort")
    assert (repo / "pytest.ini").read_text() == "main\n"
    call("merge", name="other")
    (repo / "pytest.ini").write_text("<<<<<<< HEAD\nhalf done\n")
    assert detail()["repository"]["conflicts"] == ["pytest.ini"]
    (repo / "pytest.ini").write_text("both\n")
    # Corrected, not yet added to git: the operation waits only to go on.
    state = detail()["repository"]
    assert (state["operation"], state["conflicts"]) == ("merge", [])
    (repo / "private.txt").write_text("not part of the merge")
    state = call("continue")["repository"]
    assert (state["operation"], state["conflicts"]) == ("", [])
    assert sh(repo, "status", "--porcelain") == "?? private.txt"
    assert len(sh(repo, "log", "-1", "--format=%P").split()) == 2
    # What git writes for the editor is not part of the message.
    assert sh(repo, "log", "-1", "--format=%B").strip() == "Merge branch 'other'"


def test_a_conflict_without_markers_waits_for_a_choice(repo, folder, call, detail) -> None:
    """Git leaves one version in the folder and says nothing: going on would drop the other."""
    files = ["logo.bin", "old.txt", "kept.lock"]
    (repo / ".gitattributes").write_text("*.lock -merge\n")
    for name in files:
        (repo / name).write_bytes(b"\0base\n" if name == "logo.bin" else b"base\n")
    run(repo, "git", "add", "-A")
    run(repo, "git", "commit", "-qm", "test: base")
    run(repo, "git", "switch", "-qc", "other")
    (repo / "logo.bin").write_bytes(b"\0other\n")
    (repo / "kept.lock").write_text("other\n")
    (repo / "old.txt").unlink()
    run(repo, "git", "commit", "-qam", "test: other")
    run(repo, "git", "switch", "-q", "main")
    for name in files:
        (repo / name).write_bytes(b"\0main\n" if name == "logo.bin" else b"main\n")
    run(repo, "git", "commit", "-qam", "test: main")

    assert call("merge", name="other")["repository"]["conflicts"] == sorted(files)
    refused = str(call("continue", 409))
    assert all(name in refused for name in files)
    assert "git add" in refused
    # Each way to choose: change it, delete it, or say that this version is the right one.
    (repo / "logo.bin").write_bytes(b"\0both\n")
    (repo / "old.txt").unlink()
    assert detail()["repository"]["conflicts"] == ["kept.lock"]
    refused = str(call("continue", 409))
    assert "kept.lock" in refused
    assert "logo.bin" not in refused
    assert "old.txt" not in refused
    run(repo, "git", "add", "kept.lock")
    state = call("continue")["repository"]
    assert (state["operation"], state["conflicts"]) == ("", [])
    assert sh(repo, "show", "HEAD:kept.lock") == "main"
    assert not (repo / "old.txt").exists()


def test_a_merge_stopped_on_what_git_remembers_still_waits_to_go_on(repo, folder, call) -> None:
    """With rerere git writes the old correction and stops: nothing is left to correct."""
    run(repo, "git", "config", "rerere.enabled", "true")
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    call("merge", name="other")
    (repo / "pytest.ini").write_text("both\n")
    call("continue")
    run(repo, "git", "reset", "-q", "--hard", "HEAD~1")
    state = call("merge", name="other")["repository"]
    assert (state["operation"], state["conflicts"]) == ("merge", [])
    assert call("continue")["repository"]["operation"] == ""
    assert (repo / "pytest.ini").read_text() == "both\n"


def test_choosing_one_side_of_a_text_is_a_choice(repo, folder, call) -> None:
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    call("merge", name="other")
    (repo / "pytest.ini").write_text("main\n")
    assert call("continue")["repository"]["conflicts"] == []


def test_a_link_changed_on_both_sides_waits_for_a_choice(repo, folder, call) -> None:
    link = repo / "current"
    link.symlink_to("base")
    run(repo, "git", "add", "-A")
    run(repo, "git", "commit", "-qm", "test: base")
    for branch in ("other", "main"):
        run(repo, "git", "switch", "-q", *(["-c"] if branch == "other" else []), branch)
        link.unlink()
        link.symlink_to(branch)
        run(repo, "git", "commit", "-qam", f"test: {branch}")
    call("merge", name="other")
    assert "current" in str(call("continue", 409))
    run(repo, "git", "add", "current")
    assert call("continue")["repository"]["operation"] == ""


def test_a_merge_can_be_closed_from_the_commit_window(api, repo, folder, call, detail) -> None:
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    call("merge", name="other")
    (repo / "pytest.ini").write_text("both\n")
    (repo / "private.txt").write_text("mine")
    commit(api, folder, detail, message="merge: other", paths=["pytest.ini"])
    assert len(sh(repo, "log", "-1", "--format=%P").split()) == 2
    assert sh(repo, "status", "--porcelain") == "?? private.txt"


@pytest.fixture
def merging(repo, folder, call):
    """A merge that stopped on pytest.ini and brings theirs.txt, with work of one's own around."""
    add(repo, "mine.txt", "mine\n", "test: mine")
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "theirs.txt", "theirs\n", "test: theirs")
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    (repo / "mine.txt").write_text("not ready\n")
    call("merge", name="other")
    (repo / "pytest.ini").write_text("both\n")
    (repo / "theirs.txt").write_text("theirs, made to work here\n")
    return repo


def test_a_merge_takes_the_corrections_to_what_it_brings_and_nothing_else(
    api, merging, folder, detail
) -> None:
    commit(api, folder, detail, message="merge: other", paths=["pytest.ini"])
    assert sh(merging, "show", "HEAD:theirs.txt") == "theirs, made to work here"
    assert sh(merging, "status", "--porcelain") == "M mine.txt"


def test_continue_takes_the_corrections_to_what_the_merge_brings(merging, call) -> None:
    call("continue")
    assert sh(merging, "show", "HEAD:theirs.txt") == "theirs, made to work here"
    assert sh(merging, "status", "--porcelain") == "M mine.txt"


def test_no_choice_never_means_every_file(api, merging, folder, detail) -> None:
    """The conflict and what came with it were settled in the terminal: nothing is left to add."""
    run(merging, "git", "checkout", "-q", "HEAD", "--", "pytest.ini", "mine.txt")
    run(merging, "git", "rm", "-qf", "theirs.txt")
    (merging / "private.txt").write_text("mine")
    commit(api, folder, detail, message="merge: other", paths=[])
    assert len(sh(merging, "log", "-1", "--format=%P").split()) == 2
    assert sh(merging, "status", "--porcelain") == "?? private.txt"


def test_a_merge_needs_no_choice_of_files(api, merging, folder, detail) -> None:
    commit(api, folder, detail, message="merge: other", paths=[])
    assert len(sh(merging, "log", "-1", "--format=%P").split()) == 2
    assert sh(merging, "status", "--porcelain") == "M mine.txt"


@pytest.mark.parametrize("change", ["delete", "rename"])
def test_a_merge_that_drops_a_file_is_closed_without_the_private_ones(
    api, repo, folder, call, detail, change
) -> None:
    add(repo, "gone.txt", "same\n" * 20, "test: gone")
    run(repo, "git", "switch", "-qc", "other")
    move = ["mv", "gone.txt", "moved.txt"] if change == "rename" else ["rm", "-q", "gone.txt"]
    run(repo, "git", *move)
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    call("merge", name="other")
    (repo / "pytest.ini").write_text("both\n")
    (repo / "private.txt").write_text("mine")
    chosen = ["pytest.ini", "gone.txt", *(["moved.txt"] if change == "rename" else [])]
    commit(api, folder, detail, message="merge: other", paths=chosen)
    assert not (repo / "gone.txt").exists()
    assert sh(repo, "status", "--porcelain") == "?? private.txt"


def test_rebase_with_a_conflict(repo, folder, call) -> None:
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    call("switch", name="other")
    assert call("rebase", name="main")["repository"]["operation"] == "rebase"
    (repo / "pytest.ini").write_text("both\n")
    data = call("continue")
    assert (data["branch"], data["repository"]["operation"]) == ("other", "")


def test_a_rebase_goes_on_with_the_corrections_to_what_it_brings(repo, folder, call) -> None:
    run(repo, "git", "switch", "-qc", "other")
    (repo / "theirs.txt").write_text("theirs\n")
    run(repo, "git", "add", "theirs.txt")
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    call("switch", name="other")
    call("rebase", name="main")
    (repo / "pytest.ini").write_text("both\n")
    (repo / "theirs.txt").write_text("made to work here\n")
    (repo / "private.txt").write_text("mine")
    call("continue")
    assert sh(repo, "show", "HEAD:theirs.txt") == "made to work here"
    assert sh(repo, "status", "--porcelain") == "?? private.txt"


def commit(api, folder, detail, expected=200, **data):
    body = {"tree": detail()["gate"]["tree"], **data}
    response = api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json")
    assert response.status_code == expected, response.json()
    return response.json()


def test_commit_some_files_and_amend(api, repo, remote, folder, detail) -> None:
    (repo / "one.txt").write_text("1")
    (repo / "two [x].txt").write_text("2")
    (repo / "shop/models.py").unlink()
    run(repo, "git", "add", "one.txt")
    data = commit(api, folder, detail, message="feat: two", paths=["two [x].txt", "shop/models.py"])
    assert set(sh(repo, "show", "--format=", "--name-only").split("\n")) == {
        "two [x].txt",
        "shop/models.py",
    }
    assert sh(repo, "status", "--porcelain") == "A  one.txt"
    assert data["gate"]["changed"]
    commit(api, folder, detail, message="feat: both", amend=True)
    assert sh(repo, "log", "--format=%s", "-2").split("\n") == ["feat: both", "chore: start"]
    api.post(f"/api/tasks/{folder.pk}/push/")
    (repo / "three.txt").write_text("3")
    commit(api, folder, detail, 409, message="x", amend=True)


def test_a_commit_of_no_file_is_refused(api, repo, folder, detail) -> None:
    (repo / "private.txt").write_text("mine")
    answer = commit(api, folder, detail, 409, message="feat: nothing", paths=[], amend=True)
    assert answer["detail"] == "Select at least one file."
    assert sh(repo, "log", "--format=%s") == "chore: start"


def test_checks_warn_but_do_not_block_here(api, repo, folder, detail) -> None:
    (repo / "x.txt").write_text("x")
    data = detail()
    assert data["gate"]["checks"]["state"] != "passed"
    assert data["gate"]["ready"]


def test_rollback_one_file(repo, folder, call) -> None:
    (repo / "pytest.ini").write_text("oops")
    (repo / "new.txt").write_text("new")
    (repo / "keep.txt").write_text("keep")
    call("rollback", paths=["pytest.ini", "new.txt"])
    assert "pythonpath" in (repo / "pytest.ini").read_text()
    assert not (repo / "new.txt").exists()
    assert (repo / "keep.txt").exists()
    call("rollback", 409, paths=["../outside"])


def test_the_history_shows_only_the_first_line_of_a_message(api, task) -> None:
    Path(task.worktree, "note.txt").write_text("x\n")
    git.git(task.worktree, "add", "-A")
    git.git(task.worktree, "commit", "-qm", "feat: note\nCHANGE: right under the subject.")
    row = api.get(f"/api/tasks/{task.pk}/log/").json()[0]
    assert row["subject"] == "feat: note"
    shown = api.get(f"/api/tasks/{task.pk}/log/{row['sha']}/").json()
    assert shown["message"] == "feat: note\nCHANGE: right under the subject."


def test_history_and_blame(api, repo, folder) -> None:
    add(repo, "shop/services.py", "def validate(ticket):\n    return None\n", "fix: né sì né no")
    (repo / "shop/services.py").write_text("import os\ndef validate(ticket):\n    return None\n")
    base = f"/api/tasks/{folder.pk}"
    rows = api.get(f"{base}/log/").json()
    assert [row["subject"] for row in rows] == ["fix: né sì né no", "chore: start"]
    assert rows[0]["refs"] == ["main"]
    assert len(api.get(f"{base}/log/", {"text": "START"}).json()) == 1
    assert len(api.get(f"{base}/log/", {"path": "pytest.ini"}).json()) == 1
    assert api.get(f"{base}/log/", {"ref": "--output=/tmp/x"}).status_code == 409
    shown = api.get(f"{base}/log/{rows[0]['sha']}/").json()
    assert (shown["message"], shown["files"][0]["path"]) == ("fix: né sì né no", "shop/services.py")
    lines = api.get(f"{base}/blame/", {"path": "shop/services.py"}).json()
    assert len(lines) == 3
    assert (lines[0]["sha"], lines[1]["author"]) == ("", "Dev")


def test_task_worktrees_keep_their_branch(api, task) -> None:
    body = {"action": "switch", "name": "main"}
    assert api.post(f"/api/tasks/{task.pk}/git/", body, format="json").status_code == 409
    assert api.get(f"/api/tasks/{task.pk}/log/").status_code == 200


def diverge(repo) -> None:
    """The same file changed on main and on other."""
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "pytest.ini", "other\n", "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")


@pytest.mark.parametrize("end", ["abort", "continue"])
def test_a_stopped_merge_comes_with_the_message_of_git(repo, folder, call, end) -> None:
    diverge(repo)
    assert call("merge", name="other")["commit_message"] == "Merge branch 'other'"
    (repo / "pytest.ini").write_text("both\n")
    assert call(end)["commit_message"] == ""


@pytest.mark.parametrize("end", ["abort", "continue"])
def test_a_message_already_proposed_is_left_alone(repo, folder, call, end) -> None:
    diverge(repo)
    Task.objects.filter(pk=folder.pk).update(commit_message="feat: mine")
    assert call("merge", name="other")["commit_message"] == "feat: mine"
    (repo / "pytest.ini").write_text("both\n")
    assert call(end)["commit_message"] == "feat: mine"


def test_each_stop_of_a_rebase_brings_its_own_message(repo, folder, call) -> None:
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "pytest.ini", "other\n", "test: first\n\nWhy it changes.")
    add(repo, "pytest.ini", "again\n", "test: second")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "pytest.ini", "main\n", "test: main")
    call("switch", name="other")
    assert call("rebase", name="main")["commit_message"] == "test: first\n\nWhy it changes."
    (repo / "pytest.ini").write_text("both\n")
    assert call("continue")["commit_message"] == "test: second"
    (repo / "pytest.ini").write_text("all\n")
    assert call("continue")["commit_message"] == ""


def test_a_message_left_by_the_terminal_is_not_proposed(repo, folder, call) -> None:
    """``cherry-pick -n`` leaves its message behind, with nothing under way."""
    diverge(repo)
    run(repo, "git", "cherry-pick", "-n", "-Xtheirs", "other")
    assert call("fetch")["commit_message"] == ""


def test_a_stop_told_as_an_error_brings_the_message_too(repo, folder, call, detail) -> None:
    """With rerere also adding its correction, git stops with nothing left in conflict."""
    run(repo, "git", "config", "rerere.enabled", "true")
    run(repo, "git", "config", "rerere.autoupdate", "true")
    diverge(repo)
    call("merge", name="other")
    (repo / "pytest.ini").write_text("both\n")
    call("continue")
    run(repo, "git", "reset", "-q", "--hard", "HEAD~1")
    call("merge", 409, name="other")
    assert detail()["repository"]["operation"] == "merge"
    assert detail()["commit_message"] == "Merge branch 'other'"


SIDES = {"other": "one\ntwo\nthree\n", "main": "uno\ntwo\ntre\n"}


def two_sides(repo, sides=SIDES, name: str = "f.txt") -> None:
    add(repo, name, "1\ntwo\n3\n", "test: base")
    run(repo, "git", "switch", "-qc", "other")
    add(repo, name, sides["other"], "test: other")
    run(repo, "git", "switch", "-q", "main")
    add(repo, name, sides["main"], "test: main")


@pytest.mark.parametrize("action", ["merge", "rebase", "cherry-pick"])
def test_markers_already_added_to_git_are_still_conflicts(
    repo, folder, call, detail, action
) -> None:
    """Whoever resolves a conflict adds the file: nothing but its text says it was not finished."""
    two_sides(repo)
    call(action, name="other")
    marked = (repo / "f.txt").read_text()
    assert "<<<<<<<" in marked
    run(repo, "git", "add", "f.txt")
    assert detail()["repository"]["conflicts"] == ["f.txt"]
    assert "still conflicts to resolve" in str(call("continue", 409))
    (repo / "f.txt").write_text("both\n")
    run(repo, "git", "add", "f.txt")
    assert detail()["repository"]["conflicts"] == []
    # Undo in the editor brings the markers back.
    (repo / "f.txt").write_text(marked)
    assert detail()["repository"]["conflicts"] == ["f.txt"]
    (repo / "f.txt").write_text("both\n")
    call("continue")
    assert sh(repo, "show", "HEAD:f.txt") == "both"


@pytest.mark.parametrize("closed_by", ["banco", "terminal"])
@pytest.mark.parametrize("staged", [False, True])
@pytest.mark.parametrize("result", ["both\n", SIDES["main"]])
def test_a_line_like_a_marker_is_text_after_the_merge(
    api, repo, folder, call, detail, result, staged, closed_by
) -> None:
    """Git remembers the conflicts it had after the commit too, until the branch changes."""
    two_sides(repo)
    call("merge", name="other")
    (repo / "f.txt").write_text(result)
    if closed_by == "banco":
        call("continue")
    else:
        run(repo, "git", "commit", "-qam", "test: merge")
    (repo / "f.txt").write_text(result + "<<<<<<< this is how git marks a conflict\n")
    if staged:
        run(repo, "git", "add", "f.txt")
    assert detail()["repository"]["conflicts"] == []
    commit(api, folder, detail, message="docs: explain the markers", paths=["f.txt"])
    assert sh(repo, "status", "--porcelain", "--", "f.txt") == ""


def test_markers_added_to_git_after_a_stash_are_still_conflicts(repo, call, detail) -> None:
    """Git calls no operation what a stash leaves halfway."""
    add(repo, "f.txt", "1\n", "test: base")
    (repo / "f.txt").write_text("mine\n")
    call("stash", name="mine")
    add(repo, "f.txt", "theirs\n", "test: theirs")
    state = call("unstash", name="stash@{0}")["repository"]
    assert (state["operation"], state["conflicts"]) == ("", ["f.txt"])
    run(repo, "git", "add", "f.txt")
    assert detail()["repository"]["conflicts"] == ["f.txt"]


@pytest.mark.parametrize("command", [("merge", "--squash"), ("cherry-pick", "-n")])
@pytest.mark.parametrize(
    "left", ["all", "<<<<<<< HEAD\n1\n", "<<<<<<< ours\n1\n=======\n2\n>>>>>>> theirs\n"]
)
def test_markers_that_git_leaves_without_an_operation_are_not_committed(
    api, repo, folder, detail, command, left
) -> None:
    """Git forgets at once what it was doing, and whoever adds the file hides the conflict."""
    two_sides(repo)
    assert capture(["git", *command, "other"], str(repo)).returncode
    if left != "all":
        (repo / "f.txt").write_text(left)
    run(repo, "git", "add", "f.txt")
    state = detail()["repository"]
    assert (state["operation"], state["conflicts"]) == ("", ["f.txt"])
    answer = commit(api, folder, detail, 409, message="feat: both", paths=["f.txt"])
    assert "still conflicts to resolve" in str(answer)


@pytest.mark.parametrize("line", ["<<<<<<< ", ">>>>>>> other"])
def test_one_line_that_git_did_not_name_is_text(repo, call, detail, line) -> None:
    """Out of an operation nothing tells it from the text of a page about conflicts."""
    two_sides(repo)
    call("merge", name="other")
    (repo / "f.txt").write_text("both\n")
    call("continue")
    (repo / "f.txt").write_text(f"both\n{line}\n")
    assert detail()["repository"]["conflicts"] == []


def test_markers_of_another_size_are_conflicts(repo, folder, call) -> None:
    add(repo, ".gitattributes", "f.txt conflict-marker-size=9\n", "test: longer markers")
    two_sides(repo)
    assert call("merge", name="other")["repository"]["conflicts"] == ["f.txt"]
    assert "still conflicts to resolve" in str(call("continue", 409))


def test_a_file_about_markers_can_be_resolved(repo, folder, call) -> None:
    """Its text had them before the merge, on both sides."""
    page = "{}\n<<<<<<< HEAD\nyours\n=======\ntheirs\n>>>>>>> branch\n"
    two_sides(repo, {side: page.format(side) for side in ("other", "main")})
    assert call("merge", name="other")["repository"]["conflicts"] == ["f.txt"]
    (repo / "f.txt").write_text(page.format("both"))
    assert call("continue")["repository"]["conflicts"] == []


@pytest.mark.parametrize("added", [False, True])
def test_a_conflict_is_in_the_local_history(api, repo, folder, call, added) -> None:
    """Both versions can be read again once the file is resolved or the merge is given up."""
    two_sides(repo)
    call("merge", name="other")
    url = f"/api/tasks/{folder.pk}/history/"
    [stopped] = api.get(url, {"path": "f.txt"}).json()
    (repo / "f.txt").write_text("hours of work\n")
    if added:
        run(repo, "git", "add", "f.txt")
    call("abort")
    kept = api.get(url, {"path": "f.txt"}).json()
    assert kept[1:] == [stopped]
    restore = {"path": "f.txt", "version": kept[0]["id"]}
    assert api.post(url, restore, format="json").status_code < 300
    assert (repo / "f.txt").read_text() == "hours of work\n"


def test_the_history_tells_where_each_conflict_starts(api, repo, folder, call) -> None:
    """Who reads a conflict again stops there: before it, there are the conflicts of other times."""
    add(repo, "f.txt", "a\n", "chore: f")
    run(repo, "git", "switch", "-qc", "other")
    run(repo, "git", "rm", "-q", "f.txt")
    run(repo, "git", "commit", "-qm", "feat: gone")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "f.txt", "mine\n", "feat: mine")
    history.remember(folder, "f.txt", "editing in the editor")
    call("merge", name="other")
    url = f"/api/tasks/{folder.pk}/history/"
    ids = [row["id"] for row in api.get(url, {"path": "f.txt"}).json()]
    assert [name[0] for name in ids] == ["m", "v"]
    assert api.get(url, {"path": "f.txt", "version": ids[0]}).status_code == 200


def test_a_branch_named_like_a_folder_has_its_log(api, repo, folder) -> None:
    (repo / "docs").mkdir()
    add(repo, "docs/a.md", "a", "docs: a page")
    run(repo, "git", "branch", "docs")
    answer = api.get(f"/api/tasks/{folder.pk}/log/", {"ref": "docs"})
    assert answer.status_code == 200, answer.json()
    assert "docs: a page" in str(answer.json())


def test_the_draft_in_the_folder_tells_the_commits_of_the_branch(repo, folder) -> None:
    run(repo, "git", "switch", "-qc", "feature/x")
    add(repo, "a.txt", "a", "feat: a\n\nCHANGE: Why a.")
    repository.sync(folder)
    draft = gitlab.draft(folder)
    assert (draft["title"], draft["description"].split("\n")[0]) == ("feat: a", "CHANGE: Why a.")


def test_the_draft_starts_from_the_remote_base(repo, remote, folder) -> None:
    """The local copy of the base may be behind: what is already on the remote is not told again."""
    run(repo, "git", "switch", "-qc", "feature/x")
    add(repo, "a.txt", "a", "feat: already there")
    run(repo, "git", "push", "-q", "origin", "HEAD:main")
    add(repo, "b.txt", "b", "feat: mine")
    repository.sync(folder)
    assert gitlab.draft(folder)["title"] == "feat: mine"


def test_commits_on_no_branch_are_counted(repo, folder, detail) -> None:
    ahead = lambda: detail()["repository"]["ahead"]  # noqa: E731
    run(repo, "git", "switch", "-q", "--detach")
    assert ahead() == 0
    for n in range(2):
        add(repo, f"{n}.txt", "mine", f"feat: {n}")
    assert (detail()["branch"][:5], ahead(), detail()["gate"]["can_push"]) == ("HEAD ", 2, False)
    # A name keeps them: a tag as well as a branch.
    run(repo, "git", "tag", "kept", "HEAD~1")
    assert ahead() == 1


@pytest.mark.parametrize("action", ["cherry-pick", "revert"])
def test_resolving_with_what_is_here_closes_the_operation(
    repo, folder, call, detail, action
) -> None:
    """Git stops again when nothing is left to bring: there would be no going on."""
    add(repo, "a.txt", "one\n", "feat: one")
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "a.txt", "theirs\n", "feat: theirs")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "a.txt", "two\n", "feat: two")
    add(repo, "a.txt", "ours\n", "feat: ours")
    before = sh(repo, "rev-parse", "HEAD")
    commit = "other" if action == "cherry-pick" else "HEAD~1"
    assert call(action, name=commit)["repository"]["conflicts"] == ["a.txt"]
    (repo / "a.txt").write_text("ours\n")
    (repo / "mine.txt").write_text("mine")
    assert "nothing to bring" in str(call("continue", 409))
    assert detail()["repository"]["operation"] == ""
    assert (sh(repo, "rev-parse", "HEAD"), (repo / "a.txt").read_text()) == (before, "ours\n")
    assert sh(repo, "status", "--porcelain") == "?? mine.txt"


def test_an_empty_commit_does_not_stop_the_ones_after_it(repo, folder, call, detail) -> None:
    """More than one at a time is asked for in the terminal, and continued here."""
    add(repo, "a.txt", "one\n", "feat: one")
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "a.txt", "theirs\n", "feat: theirs")
    add(repo, "b.txt", "b\n", "feat: b")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "a.txt", "ours\n", "feat: ours")
    subprocess.run(["git", "cherry-pick", "other~2..other"], cwd=repo, capture_output=True)
    assert detail()["repository"]["conflicts"] == ["a.txt"]
    (repo / "a.txt").write_text("ours\n")
    call("continue", 409)
    assert (sh(repo, "log", "-1", "--format=%s"), (repo / "b.txt").exists()) == ("feat: b", True)
    assert detail()["repository"]["operation"] == ""


@pytest.mark.parametrize("said", ["nothing to commit", str(repository.NOTHING)])
@pytest.mark.parametrize("action", ["cherry-pick", "rebase"])
def test_a_hook_that_refuses_leaves_out_no_commit(repo, folder, call, detail, action, said) -> None:
    """What a hook writes may look like the words of git: the commit is still to be made."""
    add(repo, "a.txt", "one\n", "feat: one")
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "a.txt", "theirs\n", "feat: theirs")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "a.txt", "ours\n", "feat: ours")
    call(action, name="other")
    (repo / "a.txt").write_text("both\n")
    hook = repo / ".git/hooks/prepare-commit-msg"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\necho '{said}' >&2\nexit 1\n")
    hook.chmod(0o755)
    call("continue", 409)
    assert detail()["repository"]["operation"] == action
    assert (repo / "a.txt").read_text() == "both\n"


def test_a_new_branch_keeps_the_commits_made_on_none(repo, folder, call, detail) -> None:
    run(repo, "git", "switch", "-q", "--detach")
    add(repo, "mine.txt", "mine", "feat: on no branch")
    made = run(repo, "git", "rev-parse", "HEAD").strip()
    call("create", name="kept", base="")
    call("switch", name="main")
    assert run(repo, "git", "rev-parse", "kept").strip() == made
    assert detail()["repository"]["ahead"] == 0


@pytest.mark.parametrize("changed", ["mine.txt", "pytest.ini"])
@pytest.mark.parametrize("action", ["cherry-pick", "revert"])
def test_a_commit_that_brings_nothing_leaves_nothing_halfway(
    repo, folder, call, detail, action, changed
) -> None:
    """Git has other words when a file it knows is changed too."""
    add(repo, "pytest.ini", "[pytest]\n", "test: ini")
    add(repo, "a.txt", "one", "feat: one")
    made = sh(repo, "rev-parse", "HEAD")
    if action == "revert":
        run(repo, "git", "revert", "--no-edit", made)
    before = sh(repo, "rev-parse", "HEAD")
    (repo / changed).write_text("mine")
    assert "nothing to bring" in str(call(action, 409, name=made))
    assert detail()["repository"]["operation"] == ""
    assert (sh(repo, "rev-parse", "HEAD"), (repo / changed).read_text()) == (before, "mine")


def test_a_commit_is_found_by_its_hash(api, repo, folder) -> None:
    add(repo, "a.txt", "one", "feat: one")
    made, start = sh(repo, "rev-parse", "HEAD"), sh(repo, "rev-parse", "HEAD~1")
    add(repo, "b.txt", "two", f"revert: what {made[:8]} did")
    find = lambda **data: [  # noqa: E731
        row["sha"] for row in api.get(f"/api/tasks/{folder.pk}/log/", data).json()
    ]
    assert find(text=made) == find(text=made[:10].upper()) == [made]
    # On any branch, and once: there is no second page.
    run(repo, "git", "branch", "old", start)
    assert find(text=made, ref="old") == [made]
    assert find(text=made, skip=100) == []


def test_what_is_in_a_stash_is_read_without_taking_it_back(api, repo, folder, call) -> None:
    """Git keeps the new files in a commit of their own, the third parent: one that cannot be
    read is an error, never a stash without new files."""
    add(repo, "old.txt", "one\n", "feat: one")
    (repo / "old.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")
    call("stash", name="half done")
    third = sh(repo, "rev-parse", "stash@{0}^3^{tree}")
    log = f"/api/tasks/{folder.pk}/log/"

    def look():
        return api.get(f"{log}{api.get(log, {'ref': 'stash@{0}'}).json()[0]['sha']}/")

    assert [file["path"] for file in look().json()["files"]] == ["old.txt", "new.txt"]
    assert not (repo / "new.txt").exists()
    (repo / ".git/objects" / third[:2] / third[2:]).unlink()
    assert (look().status_code, list(look().json())) == (409, ["detail"])
    (repo / "old.txt").write_text("three\n")
    run(repo, "git", "stash", "push", "-q")
    assert [file["path"] for file in look().json()["files"]] == ["old.txt"]


def commit_called(repo, pattern: str) -> str:
    """A commit on top of the others whose hash starts like this: only its second changes."""
    tree, parent = sh(repo, "rev-parse", "HEAD^{tree}"), sh(repo, "rev-parse", "HEAD")
    for second in count(1_700_000_000):
        who = f"Dev One <dev@example.com> {second} +0000"
        text = f"tree {tree}\nparent {parent}\nauthor {who}\ncommitter {who}\n\ntest: made\n"
        if re.match(pattern, sha1(f"commit {len(text)}\0{text}".encode()).hexdigest()):
            break
    write = ["git", "hash-object", "-t", "commit", "-w", "--stdin"]
    made = subprocess.check_output(write, cwd=repo, input=text, text=True).strip()
    run(repo, "git", "reset", "-q", "--hard", made)
    return made


def test_a_hash_may_have_no_digit(api, repo, folder) -> None:
    made = commit_called(repo, "[a-f]{7}")
    rows = api.get(f"/api/tasks/{folder.pk}/log/", {"text": made[:7]}).json()
    assert [row["sha"] for row in rows] == [made]


def test_a_short_number_is_searched_in_the_messages(api, repo, folder) -> None:
    """A year or a ticket may be how a hash starts: it must not hide who has it in the message."""
    made = commit_called(repo, r"\d{6}")
    number = made[:6]
    add(repo, "a.txt", "one", f"fix: ticket {number}")
    ticket = sh(repo, "rev-parse", "HEAD")
    find = lambda text: [  # noqa: E731
        row["sha"] for row in api.get(f"/api/tasks/{folder.pk}/log/", {"text": text}).json()
    ]
    assert find(number[:4]) == find(number) == [ticket]
    assert find(made[:7]) == [made]


def test_a_word_that_is_no_hash_is_searched_in_the_messages(api, repo, folder) -> None:
    add(repo, "a.txt", "one", "feat: added c0ffee1 to the menu")
    made = sh(repo, "rev-parse", "HEAD")
    # A branch may be called like a hash, and a short word may be made of its letters.
    run(repo, "git", "branch", "added", "HEAD~1")
    run(repo, "git", "branch", "c0ffee1", "HEAD~1")
    for text in ("added", "c0ffee1", "menu"):
        rows = api.get(f"/api/tasks/{folder.pk}/log/", {"text": text}).json()
        assert [row["sha"] for row in rows] == [made], text
    assert api.get(f"/api/tasks/{folder.pk}/log/", {"text": "0" * 40}).json() == []
