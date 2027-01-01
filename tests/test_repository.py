"""Work in the project folder itself, with everyday git."""

import inspect
import re
import shutil
import subprocess
from hashlib import sha1
from itertools import count
from pathlib import Path

import pytest

from tests.conftest import run
from workbench.errors import WorkbenchError
from workbench.models import Project, Task
from workbench.services import git, gitlab, history, repository
from workbench.services.runtime import hub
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


def test_a_removed_project_is_told_to_the_other_windows(api, project, folder, monkeypatch) -> None:
    """They hold its conversations, and read projects and conversations again at this news."""
    told: list[tuple[dict, bool]] = []
    monkeypatch.setattr(
        hub, "publish", lambda event: told.append((event, Project.objects.exists()))
    )
    assert api.delete(f"/api/projects/{project.pk}/").status_code == 204
    assert told[-1] == ({"type": "tasks"}, False)


def test_an_added_project_is_told_to_the_other_windows(api, repo, monkeypatch) -> None:
    """Before its folder is opened, which may fail: they read the projects again at this news."""
    told: list[tuple[dict, bool]] = []
    monkeypatch.setattr(
        hub, "publish", lambda event: told.append((event, Project.objects.exists()))
    )
    assert api.post("/api/projects/", {"path": str(repo)}, format="json").status_code == 201
    assert told == [({"type": "tasks"}, True)]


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


def test_the_branches_of_a_remote_stay_together(api, repo, folder) -> None:
    """Newest first inside each remote: by date alone, those of two remotes are mixed."""
    for name in ("origin", "backup", "team", "team/core"):
        sh(repo, "config", f"remote.{name}.url", "nowhere")
    made = ["origin/old", "backup/main", "origin/new", "team/core/main", "team/main"]
    for day, name in enumerate(made, start=1):
        when = f"GIT_COMMITTER_DATE=2026-01-0{day}T10:00:00+00:00"
        commit = run(repo, "env", when, "git", "commit-tree", "-m", name, "HEAD^{tree}").strip()
        sh(repo, "update-ref", f"refs/remotes/{name}", commit)

    found = api.get(f"/api/tasks/{folder.pk}/git/").json()["remote"]

    assert [item["name"] for item in found] == [
        "backup/main",
        "origin/new",
        "origin/old",
        "team/main",
        "team/core/main",
    ]


@pytest.mark.parametrize(
    "commands, branch, goes, follows",
    [
        (["push -qu fork HEAD:refs/heads/own", "switch -qc own fork/own"], "own", "fork", "fork"),
        (["switch -qc own fork/main"], "own", "origin", "origin"),
        (["config remote.pushDefault fork"], "main", "fork", "origin"),
        (["config branch.main.pushRemote fork"], "main", "fork", "origin"),
        (
            ["config branch.main.pushRemote fork", "config remote.pushDefault origin"],
            "main",
            "fork",
            "origin",
        ),
    ],
    ids=["its own remote", "born from another branch", "asked for all", "asked for one", "both"],
)
def test_push_goes_where_git_would_send_it(
    api, repo, remote, folder, detail, tmp_path, commands, branch, goes, follows
) -> None:
    """A commit sent to another remote may be public before anybody notices."""
    run(tmp_path, "git", "init", "-q", "--bare", "fork.git")
    run(repo, "git", "remote", "add", "fork", str(tmp_path / "fork.git"))
    run(repo, "git", "push", "-q", "fork", "main")
    run(repo, "git", "branch", "-q", "-u", "origin/main", "main")
    for command in commands:
        run(repo, "git", *command.split())
    (repo / "c.txt").write_text("c")
    body = {"message": "feat: c", "tree": detail()["gate"]["tree"]}
    api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json")
    assert detail()["gate"]["can_undo"]
    assert api.post(f"/api/tasks/{folder.pk}/push/").status_code == 200
    for name in ("origin", "fork"):
        found = git.git(repo, "ls-remote", name, f"refs/heads/{branch}")
        assert found.startswith(git.git(repo, "rev-parse", "HEAD").strip()) is (name == goes)
    assert git.git(repo, "config", f"branch.{branch}.remote").strip() == follows
    for name in ("origin", "fork"):
        run(repo, "git", "remote", "set-url", name, f"https://git.example.com/{name}/shop.git")
    folder.refresh_from_db()
    assert git.remote_project(folder) == ("git.example.com", f"{goes}/shop")
    after = detail()["gate"]
    assert (after["can_push"], after["can_undo"]) == (False, False)
    (repo / "c.txt").write_text("again")
    body = {"message": "x", "tree": detail()["gate"]["tree"], "amend": True}
    refused = api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json")
    assert refused.status_code == 409 and "already been pushed" in refused.json()["detail"]


def test_a_request_that_began_before_a_commit_does_not_forget_it(api, repo, folder, detail) -> None:
    """Two requests cross: the first read the task before the commit, and looks at git after it."""
    (repo / "c.txt").write_text("c")
    body = {"message": "feat: c", "tree": detail()["gate"]["tree"]}
    late = Task.objects.get(pk=folder.pk)
    made = api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json").json()["commit_sha"]
    repository.sync(late)
    after = detail()
    assert (after["commit_sha"], after["gate"]["can_undo"]) == (made, True)


def test_a_commit_pushed_to_an_address_is_public(api, repo, remote, folder, detail, tmp_path):
    """Git keeps no record of a remote that has no name: Banco remembers its own push."""
    run(tmp_path, "git", "init", "-q", "--bare", "fork.git")
    run(repo, "git", "config", "remote.pushDefault", str(tmp_path / "fork.git"))
    (repo / "c.txt").write_text("c")
    body = {"message": "feat: c", "tree": detail()["gate"]["tree"]}
    api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json")
    assert api.post(f"/api/tasks/{folder.pk}/push/").status_code == 200
    gate = detail()["gate"]
    assert (gate["can_push"], gate["can_undo"]) == (False, False)
    (repo / "c.txt").write_text("again")
    body = {"message": "x", "tree": detail()["gate"]["tree"], "amend": True}
    assert api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json").status_code == 409
    branch = git.git(repo, "branch", "--show-current").strip()
    for step in (("restore", "c.txt"), ("switch", "-qc", "aside"), ("switch", "-q", branch)):
        run(repo, "git", *step)
        assert not detail()["gate"]["can_undo"]
    assert not detail()["gate"]["can_push"]
    (repo / "c.txt").write_text("again")
    body["tree"] = detail()["gate"]["tree"]
    assert api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json").status_code == 409


def test_a_push_is_remembered_where_git_does_not_follow_it(api, repo, remote, folder, detail):
    """A clone of one branch only: git keeps no trace of the others, not even after a push."""
    run(repo, "git", "config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
    for name in ("deep", "deep/er"):  # the second takes the place of the first, on the remote too
        run(repo, "git", "switch", "-qC", name)
        (repo / "c.txt").write_text(name)
        body = {"message": f"feat: {name}", "tree": detail()["gate"]["tree"]}
        assert api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json").status_code == 200
        assert api.post(f"/api/tasks/{folder.pk}/push/").status_code == 200
        (repo / "c.txt").write_text("again")
        gate = detail()["gate"]
        assert not gate["can_undo"]
        body = {"message": "x", "tree": gate["tree"], "amend": True}
        answer = api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json")
        assert answer.status_code == 409
        run(repo, "git", "restore", "c.txt")
        run(repo, "git", "push", "-q", "origin", "--delete", name)
        assert detail()["gate"]["can_push"]  # gone from there, it can be sent again
        run(repo, "git", "switch", "-q", "main")
        run(repo, "git", "branch", "-qD", name)


def bring_ignored_file(call, repo: Path, action: str) -> None:
    """Somebody has put in the repository a file that is ignored here, and git takes it as it is."""
    sh(repo, "switch", "-qc", "theirs")
    (repo / ".env").write_text("KEY=theirs\n")
    sh(repo, "add", "-f", ".env")
    if action == "unstash":
        sh(repo, "stash", "push", "-q")
        (repo / ".env").write_text("KEY=mine\n")
        call(action, name="stash@{0}")
        return
    sh(repo, "commit", "-qm", "chore: add the settings")
    if action == "revert":
        sh(repo, "rm", "-q", ".env")
        sh(repo, "commit", "-qm", "chore: take the settings away")
    else:
        sh(repo, "switch", "-q", "main")
    if action == "pull":
        sh(repo, "push", "-q", "origin", "theirs:main")
        sh(repo, "branch", "-qD", "theirs")
    if action in {"rebase", "pull again"}:  # the commits of this branch are the ones that bring it
        sh(repo, "switch", "-q", "theirs")
        sh(repo, "rm", "-q", ".env")
        sh(repo, "commit", "-qm", "chore: take the settings away")
        sh(repo, "switch", "-q", "main")
        add(repo, "c.txt", "c", "feat: something else")
        sh(repo, "switch", "-q", "theirs")
    (repo / ".env").write_text("KEY=mine\n")
    if action == "pull again":
        sh(repo, "push", "-q", "origin", "main")
        sh(repo, "branch", "-q", "-u", "origin/main")
        call("pull", mode="rebase")
        return
    target = {"rebase": "main", "revert": "HEAD", "create": "new"}.get(action, "theirs")
    call(action, name=target, **({"base": "theirs"} if action == "create" else {}))


@pytest.mark.parametrize(
    "action",
    [
        "switch",
        "create",
        "merge",
        "pull",
        "rebase",
        "cherry-pick",
        "revert",
        "unstash",
        "pull again",
    ],
)
def test_an_ignored_file_that_git_writes_over_can_be_had_back(
    api, call, folder, repo, remote, action
):
    bring_ignored_file(call, repo, action)
    file = repo / ".env"
    assert not file.exists() or file.read_text() == "KEY=theirs\n"  # git has not asked
    path = f"/api/tasks/{folder.pk}/history/?path=.env"
    kept = [version for version in api.get(path).json() if version["id"] != "current"]
    assert [history.content(folder, ".env", version["id"]) for version in kept] == ["KEY=mine\n"]


@pytest.mark.parametrize("action", ["switch", "merge"])
def test_an_ignored_folder_that_gives_way_to_a_file_can_be_had_back(call, folder, repo, action):
    (repo / ".gitignore").write_text("local\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-qm", "chore: ignore what is local")
    sh(repo, "switch", "-qc", "theirs")
    add(repo, "old-name", "theirs\n" * 9, "feat: a file")
    sh(repo, "switch", "-q", "main")
    sh(repo, "merge", "-q", "theirs")
    sh(repo, "switch", "-q", "theirs")
    sh(repo, "mv", "-f", "old-name", "local")  # git calls it a renamed file, not a new one
    sh(repo, "commit", "-qm", "refactor: rename it")
    sh(repo, "switch", "-q", "main")
    (repo / "local/deep").mkdir(parents=True)
    (repo / "local/deep/notes.txt").write_text("mine\n")
    call(action, name="theirs")
    assert (repo / "local").is_file()  # git has not asked
    [kept] = folder.project.versions.all()
    assert kept.path == "local/deep/notes.txt"
    assert history.content(folder, kept.path, f"v{kept.pk}") == "mine\n"


def test_a_branch_with_a_submodule_can_be_reached_again(call, folder, repo, tmp_path) -> None:
    """Git leaves the folder of the submodule, a repository of its own, when the branch has none."""
    run(tmp_path, "git", "clone", "-q", str(repo), "library")
    sh(repo, "switch", "-qc", "theirs")
    source = str(tmp_path / "library")
    sh(repo, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", source, "library")
    sh(repo, "commit", "-qm", "build: add the library")
    sh(repo, "switch", "-q", "main")
    assert (repo / "library/.git").exists()
    call("switch", name="theirs")
    assert not folder.project.versions.exists()


def test_a_repository_that_gives_way_to_a_file_can_be_had_back(call, folder, repo) -> None:
    """Git deletes it whole, when it is ignored and the other branch has a file with its name."""
    (repo / ".gitignore").write_text("library\n")
    sh(repo, "add", ".gitignore")
    sh(repo, "commit", "-qm", "chore: ignore the library")
    sh(repo, "switch", "-qc", "theirs")
    (repo / "library").write_text("theirs\n")
    sh(repo, "add", "-f", "library")
    sh(repo, "commit", "-qm", "feat: a file")
    sh(repo, "switch", "-q", "main")
    run(repo, "git", "init", "-q", "library")
    (repo / "library/notes.txt").write_text("mine\n")
    call("switch", name="theirs")
    assert (repo / "library").is_file()  # git has not asked
    [kept] = folder.project.versions.all()
    assert history.content(folder, "library/notes.txt", f"v{kept.pk}") == "mine\n"


def test_a_link_in_the_way_is_not_followed(call, folder, repo, tmp_path) -> None:
    """What it leads to stays where it is, and may be anything of this machine."""
    (tmp_path / "secret").write_text("KEY=elsewhere\n")
    sh(repo, "switch", "-qc", "theirs")
    (repo / ".env").write_text("KEY=theirs\n")
    sh(repo, "add", "-f", ".env")
    sh(repo, "commit", "-qm", "chore: add the settings")
    sh(repo, "switch", "-q", "main")
    (repo / ".env").symlink_to(tmp_path / "secret")
    call("switch", name="theirs")
    assert not folder.project.versions.exists()


@pytest.mark.parametrize(
    "started, ended", [("merge", "abort"), ("rebase", "abort"), ("rebase", "continue")]
)
def test_what_was_written_while_git_was_waiting_can_be_had_back(call, folder, repo, started, ended):
    """Going back, or on, brings files as going to a branch does."""
    add(repo, "c.txt", "start", "feat: c")
    sh(repo, "switch", "-qc", "theirs")
    add(repo, "c.txt", "theirs", "feat: theirs")
    if started == "merge":
        sh(repo, "switch", "-q", "main")
    (repo / ".env").write_text("KEY=committed\n")
    sh(repo, "add", "-f", ".env")
    sh(repo, "commit", "-qm", "chore: add the settings")
    if started == "merge":
        sh(repo, "switch", "-q", "theirs")
        add(repo, "d.txt", "d", "feat: d")
        sh(repo, "switch", "-q", "main")
        sh(repo, "switch", "-qc", "mine", "main~1")
        (repo / ".env").write_text("KEY=committed\n")
        sh(repo, "add", "-f", ".env")
        sh(repo, "commit", "-qm", "chore: add the settings")
        add(repo, "c.txt", "mine", "feat: mine")
        sh(repo, "switch", "-q", "theirs")
        sh(repo, "merge", "-q", "--no-edit", "main")
        sh(repo, "rm", "-q", ".env")
        sh(repo, "commit", "-qm", "chore: take the settings away")
        sh(repo, "switch", "-q", "mine")
        sh(repo, "merge", "-q", "--no-edit", "-s", "ours", "main")
        other = "theirs"
    else:
        sh(repo, "switch", "-q", "main")
        add(repo, "c.txt", "mine", "feat: mine")
        sh(repo, "switch", "-q", "theirs")
        other = "main"
    call(started, name=other)
    assert repository.operation(folder) == started and not (repo / ".env").exists()
    (repo / ".env").write_text("KEY=mine\n")
    if ended == "continue":
        (repo / "c.txt").write_text("both\n")
        sh(repo, "add", "c.txt")
    call(ended)
    assert (repo / ".env").read_text() == "KEY=committed\n"  # git has not asked
    [kept] = folder.project.versions.filter(path=".env")
    assert history.content(folder, ".env", f"v{kept.pk}") == "KEY=mine\n"


def test_a_local_branch_is_the_one_that_counts(call, folder, repo, remote) -> None:
    """The name of the remote leads to the local branch, that may have files of its own."""
    sh(repo, "push", "-q", "origin", "main:theirs")
    sh(repo, "fetch", "-q")
    sh(repo, "switch", "-qc", "theirs", "--track", "origin/theirs")
    (repo / ".env").write_text("KEY=theirs\n")
    sh(repo, "add", "-f", ".env")
    sh(repo, "commit", "-qm", "chore: add the settings")
    sh(repo, "switch", "-q", "main")
    (repo / ".env").write_text("KEY=mine\n")
    call("switch", name="origin/theirs")
    assert [version.path for version in folder.project.versions.all()] == [".env"]


def test_putting_aside_brings_back_the_files_of_the_last_commit(call, folder, repo) -> None:
    """Git starts again from there, also for a file that was about to leave the repository."""
    (repo / ".env").write_text("KEY=committed\n")
    sh(repo, "add", "-f", ".env")
    sh(repo, "commit", "-qm", "chore: add the settings")
    sh(repo, "rm", "-q", "--cached", ".env")
    (repo / ".env").write_text("KEY=mine\n")
    call("stash")
    assert (repo / ".env").read_text() == "KEY=committed\n"  # git has not asked
    [kept] = folder.project.versions.filter(path=".env")
    assert history.content(folder, ".env", f"v{kept.pk}") == "KEY=mine\n"


@pytest.mark.parametrize("mode", [[], {}, None, 1])
def test_any_body_for_a_pull_is_answered(call, repo, remote, mode) -> None:
    call("pull", mode=mode)


def test_every_git_operation_says_what_it_brings() -> None:
    """A new one cannot write over the ignored files without anybody having thought of it."""
    source = inspect.getsource(repository._perform)
    actions = {name for line in re.findall(r"case (.+):", source) for name in line.split('"')[1::2]}
    brings = {"switch", "create", "pull", "merge", "rebase", "cherry-pick", "revert", "unstash"}
    brings |= {"continue", "abort", "stash"}
    nothing = {"delete", "fetch", "drop", "rollback"}
    assert actions == brings | nothing
    named = inspect.getsource(repository._brings)
    assert {name for name in actions if f'"{name}"' in named} == brings


@pytest.fixture
def asked(repo) -> Path:
    """One line for each time the remote is asked for what it has."""
    seen = repo.parent / "seen"
    hook = repo.parent / "transport"
    hook.write_text(
        f'#!/bin/sh\necho "[$GIT_TERMINAL_PROMPT]" >> {seen}\nexec git upload-pack "$1"\n'
    )
    hook.chmod(0o755)
    sh(repo, "config", "remote.origin.uploadpack", str(hook))
    return seen


def test_a_pull_never_waits_for_a_password(call, repo, remote, asked, monkeypatch) -> None:
    monkeypatch.delenv("GIT_TERMINAL_PROMPT", raising=False)
    call("pull")
    assert set(asked.read_text().split()) == {"[0]"}


@pytest.mark.parametrize(
    "mode, newest",
    [("", ["feat: b"]), ("merge", ["Merge branch"]), ("rebase", ["feat: c", "feat: b"])],
)
def test_a_pull_asks_the_remote_once_and_takes_what_came(
    call, repo, remote, asked, mode, newest
) -> None:
    add(remote, "b.txt", "b", "feat: b")
    run(remote, "git", "push", "-q")
    if mode:  # both have moved on
        add(repo, "c.txt", "c", "feat: c")
    call("pull", mode=mode)
    assert len(asked.read_text().splitlines()) == 1
    subjects = sh(repo, "log", f"-{len(newest)}", "--topo-order", "--format=%s").splitlines()
    assert [
        subject[: len(wanted)] for subject, wanted in zip(subjects, newest, strict=True)
    ] == newest
    assert (repo / "b.txt").exists()


@pytest.mark.parametrize("mode", ["", "rebase"])
@pytest.mark.parametrize("lost", ["never followed", "deleted on the remote"])
def test_a_pull_with_nothing_to_follow_says_so(call, repo, remote, mode, lost) -> None:
    sh(repo, "switch", "-qc", "own")
    if lost == "deleted on the remote":
        sh(repo, "push", "-qu", "origin", "own")
        run(remote, "git", "push", "-q", "origin", ":own")
    said = str(call("pull", 409, mode=mode))
    assert "no tracking information" in said or "no such ref" in said


def test_a_pull_that_merges_makes_the_commit_the_settings_ask_for(call, repo, remote) -> None:
    sh(repo, "config", "pull.ff", "false")
    add(remote, "b.txt", "b", "feat: b")
    run(remote, "git", "push", "-q")
    call("pull", mode="merge")
    assert len(sh(repo, "log", "-1", "--format=%p").split()) == 2


def graph(root) -> list[str]:
    """The history by its shape: for each commit, how many parents and its subject."""
    lines = sh(root, "log", "--topo-order", "--format=%p|%s").splitlines()
    return [f"{len(line.split('|')[0].split())} {line.split('|')[1][:12]}" for line in lines]


@pytest.mark.parametrize("moved", [False, True], ids=["behind", "diverged"])
@pytest.mark.parametrize(
    "written",
    [
        "",
        "pull.ff=false",
        "pull.ff=no",
        "pull.ff=off",
        "pull.ff=0",
        "pull.ff=",
        "pull.ff=true merge.ff=false",
        "pull.ff=only",
        "pull.ff=only merge.ff=only",
        "merge.ff=false",
    ],
)
def test_a_pull_by_merge_ends_as_the_pull_of_git_does(
    call, repo, remote, tmp_path, written, moved
) -> None:
    add(remote, "b.txt", "b", "feat: b")
    run(remote, "git", "push", "-q")
    if moved:
        add(repo, "c.txt", "c", "feat: c")
    for setting in written.split():
        sh(repo, "config", *setting.split("=", 1))
    twin = tmp_path / "twin"
    shutil.copytree(repo, twin)
    sh(twin, "pull", "-q", "--no-edit", "--no-rebase")
    call("pull", mode="merge")
    assert graph(repo) == graph(twin)


def test_a_pull_refuses_a_setting_that_git_refuses(call, repo, remote) -> None:
    sh(repo, "config", "pull.ff", "olny")
    assert "olny" in str(call("pull", 409, mode="merge"))


@pytest.mark.parametrize("mode", ["merge", "rebase"])
def test_a_pull_with_no_tracking_branch_takes_what_came_and_keeps_the_ignored(
    api, call, folder, repo, remote, mode
) -> None:
    sh(repo, "config", "remote.origin.fetch", "+refs/heads/none/*:refs/remotes/origin/none/*")
    (remote / ".env").write_text("KEY=theirs\n")
    sh(remote, "add", "-f", ".env")
    sh(remote, "commit", "-qm", "chore: add the settings")
    sh(remote, "push", "-q")
    add(repo, "c.txt", "c", "feat: c")
    (repo / ".env").write_text("KEY=mine\n")
    call("pull", mode=mode)
    assert (repo / ".env").read_text() == "KEY=theirs\n"
    path = f"/api/tasks/{folder.pk}/history/?path=.env"
    kept = [version for version in api.get(path).json() if version["id"] != "current"]
    assert [history.content(folder, ".env", version["id"]) for version in kept] == ["KEY=mine\n"]


def test_a_pull_by_rebase_names_no_commit_where_a_branch_is_tracked(
    call, repo, remote, monkeypatch
) -> None:
    """Named a commit, `git rebase` no longer drops what was taken away upstream (git-rebase,
    --fork-point). The command is checked: the effect needs a remote with a rewritten history."""
    said = []
    real = repository.run
    monkeypatch.setattr(
        repository, "run", lambda task, *args, **how: said.append(args) or real(task, *args, **how)
    )
    add(remote, "b.txt", "b", "feat: b")
    run(remote, "git", "push", "-q")
    add(repo, "c.txt", "c", "feat: c")
    call("pull", mode="rebase")
    assert ("rebase",) in said


@pytest.fixture
def library(repo, remote, tmp_path, monkeypatch) -> Path:
    """A submodule of the project, which the colleague has just moved on."""
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    lib = tmp_path / "lib"
    run(tmp_path, "git", "clone", "-q", "remote.git", "lib")
    sh(repo, "submodule", "add", "-q", str(lib), "lib")
    for root in (lib, repo / "lib"):
        sh(root, "config", "user.email", "ada@example.com")
        sh(root, "config", "user.name", "Ada")
    sh(repo, "commit", "-qm", "feat: add the library")
    sh(repo, "push", "-q")
    run(remote, "git", "pull", "-q")
    run(remote, "git", "submodule", "update", "-q", "--init")
    add(lib, "moved.txt", "on", "feat: move on")
    run(remote / "lib", "git", "pull", "-q", "origin", "main")
    add(remote, "pytest.ini", "[pytest]\n", "build: move the library on")
    run(remote, "git", "push", "-q")
    sh(repo, "config", "submodule.recurse", "true")
    return repo / "lib"


@pytest.mark.parametrize("mode", ["", "merge", "rebase"])
def test_a_pull_moves_the_submodules_when_the_settings_ask(call, repo, library, mode) -> None:
    if mode:  # both have moved on
        add(repo, "c.txt", "c", "feat: c")
    call("pull", mode=mode)
    assert (library / "moved.txt").exists()
    assert sh(repo, "status", "--porcelain", "--", "lib") == ""


def test_a_pull_by_rebase_keeps_the_work_of_a_submodule_on_top(call, repo, library) -> None:
    add(library, "mine.txt", "mine", "feat: mine")
    call("pull", mode="rebase")
    assert (library / "mine.txt").exists() and (library / "moved.txt").exists()


def test_a_pull_stopped_by_a_conflict_leaves_the_submodules(call, repo, library) -> None:
    add(repo, "pytest.ini", "[pytest]\nmine = 1\n", "build: mine")
    call("pull", mode="merge")
    assert "UU pytest.ini" in sh(repo, "status", "--porcelain")
    assert not (library / "moved.txt").exists()


def test_a_file_that_git_does_not_touch_is_not_kept(api, call, folder, repo):
    (repo / ".env").write_text("KEY=mine\n")
    sh(repo, "branch", "theirs")
    call("switch", name="theirs")
    assert not folder.project.versions.exists()


def test_without_a_remote_the_push_says_so(folder, repo) -> None:
    run(repo, "git", "config", "remote.pushDefault", "fork")
    with pytest.raises(WorkbenchError, match="no remote configured"):
        git.push(folder)


def test_a_public_commit_is_not_amended_from_a_new_branch(repo, remote, folder, detail) -> None:
    """The new branch is on no remote yet, and its last commit is: it came from there."""
    run(repo, "git", "switch", "-qc", "own", "origin/main")
    (repo / "pytest.ini").write_text("mine")
    detail()
    folder.refresh_from_db()
    with pytest.raises(WorkbenchError, match="already been pushed"):
        repository.commit(folder, "feat: mine", None, amend=True)


def test_the_last_commit_of_main_is_not_amended_from_a_branch_made_here(
    api, repo, remote, folder, call, detail
) -> None:
    """The new branch follows no remote, and its last commit is still the public one of main."""
    call("create", name="own")
    (repo / "pytest.ini").write_text("mine")
    body = {"message": "feat: mine", "tree": detail()["gate"]["tree"], "amend": True}
    answer = api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json")
    assert answer.status_code == 409
    assert "To make a new one" in answer.json()["detail"]
    body["amend"] = False
    assert api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json").status_code == 200
    (repo / "pytest.ini").write_text("mine again")
    body = {"message": "feat: mine", "tree": detail()["gate"]["tree"], "amend": True}
    assert api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json").status_code == 200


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


def test_a_commit_is_called_by_the_branches_here_before_those_of_the_remote(
    api, repo, folder
) -> None:
    """A row has room for one name, and git says the remote ones first."""
    run(repo, "git", "branch", "search")
    run(repo, "git", "branch", "origin/mine")
    run(repo, "git", "tag", "v1.0.0")
    for name in ("search", "main"):
        run(repo, "git", "update-ref", f"refs/remotes/origin/{name}", "HEAD")
    log = f"/api/tasks/{folder.pk}/log/"
    here, there = ["origin/mine", "search"], ["origin/main", "origin/search"]
    refs = api.get(log).json()[0]["refs"]
    assert refs[:2] == ["main", "tag: v1.0.0"]
    assert (sorted(refs[2:4]), sorted(refs[4:])) == (here, there)
    run(repo, "git", "switch", "-q", "--detach")
    assert api.get(log).json()[0]["refs"][0] == "HEAD"


def test_all_the_branches_come_with_the_commits_that_only_a_tag_reaches(api, repo, folder) -> None:
    run(repo, "git", "switch", "-q", "--detach")
    add(repo, "old.txt", "old\n", "feat: released and left")
    run(repo, "git", "tag", "v1.0.0")
    run(repo, "git", "switch", "-q", "main")
    log = f"/api/tasks/{folder.pk}/log/"
    assert [row["refs"] for row in api.get(log, {"ref": "*"}).json()] == [["tag: v1.0.0"], ["main"]]
    assert [row["refs"] for row in api.get(log).json()] == [["main"]]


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


def test_a_file_added_while_banco_looks_is_still_a_conflict(repo, folder, call, monkeypatch):
    """An agent or a terminal may add the file at any moment, its markers still there."""
    two_sides(repo)
    call("merge", name="other")
    git = repository.core.git

    def then_somebody_adds(root, *args: str, **options) -> str:
        found = git(root, *args, **options)
        if args[0] == "ls-files":
            sh(repo, "add", "f.txt")
        return found

    monkeypatch.setattr(repository.core, "git", then_somebody_adds)
    assert repository.conflicts(folder) == ["f.txt"]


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


def test_after_a_squash_one_line_left_alone_is_text(repo, folder, detail) -> None:
    """The limit of the check: the same file with two sides of the conflict is refused."""
    two_sides(repo)
    capture(["git", "merge", "-q", "--squash", "other"], repo)
    for text in ("both\n<<<<<<< mine\n>>>>>>> other\n", "both\n>>>>>>> other\n"):
        (repo / "f.txt").write_text(text)
        sh(repo, "add", "f.txt")
        left = detail()["repository"]["conflicts"]
        assert left == (["f.txt"] if "<<<" in text else [])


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


@pytest.mark.parametrize("odd", ["\f", "\x1c", "\x85", "\u2028"])
def test_a_character_that_only_python_takes_for_a_line_end_hides_no_branch(
    api, folder, repo, odd
) -> None:
    sh(repo, "branch", "one\u2028two")
    (repo / "shop/models.py").write_text("X = 1\n")
    sh(repo, "stash", "push", "-qm", f"a{odd}b")
    found = api.get(f"/api/tasks/{folder.pk}/git/")
    assert found.status_code == 200
    assert "one\u2028two" in [item["name"] for item in found.json()["local"]]
    assert [item["text"] for item in found.json()["stashes"]] == [f"On main: a{odd}b"]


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


def test_empty_commits_in_a_row_are_all_left_out(repo, folder, call, detail) -> None:
    add(repo, "a.txt", "one\n", "feat: one")
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "a.txt", "theirs\n", "feat: theirs")
    add(repo, "b.txt", "b\n", "feat: b")
    add(repo, "c.txt", "c\n", "feat: c")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "a.txt", "ours\n", "feat: ours")
    add(repo, "b.txt", "b\n", "feat: b, here already")
    subprocess.run(["git", "cherry-pick", "other~3..other"], cwd=repo, capture_output=True)
    (repo / "a.txt").write_text("ours\n")
    assert "nothing to bring" in str(call("continue", 409))
    assert sh(repo, "log", "-1", "--format=%s") == "feat: c"
    assert detail()["repository"]["operation"] == ""


@pytest.mark.parametrize("action", ["cherry-pick", "revert"])
def test_a_commit_that_brings_nothing_leaves_a_rebase_as_it_is(
    repo, folder, call, detail, action
) -> None:
    """A rebase that waits is another operation: only what was asked for is given up."""
    add(repo, "a.txt", "one\n", "feat: one")
    made = sh(repo, "rev-parse", "HEAD")
    if action == "revert":
        run(repo, "git", "revert", "--no-edit", made)
    add(repo, "b.txt", "two\n", "feat: two")
    stop = ["git", "rebase", "-q", "-x", "test -e go.txt", "HEAD~1"]
    subprocess.run(stop, cwd=repo, capture_output=True)
    assert detail()["repository"]["operation"] == "rebase"
    assert "nothing to bring" in str(call(action, 409, name=made))
    assert not (repo / ".git/CHERRY_PICK_HEAD").exists()
    (repo / "go.txt").write_text("go")
    assert call("continue")["repository"]["operation"] == ""


def test_a_revert_that_brings_nothing_does_not_stop_the_ones_after_it(
    repo, folder, call, detail
) -> None:
    """Git keeps no commit halfway then, only the list of the next ones."""
    add(repo, "a.txt", "one\n", "feat: one")
    add(repo, "b.txt", "b\n", "feat: b")
    run(repo, "git", "revert", "--no-edit", "HEAD")
    add(repo, "c.txt", "c\n", "feat: c")
    add(repo, "a.txt", "two\n", "feat: two")
    add(repo, "a.txt", "three\n", "feat: three")
    several = ["git", "revert", "--no-edit", "HEAD~1", "HEAD~4", "HEAD~2"]
    subprocess.run(several, cwd=repo, capture_output=True)
    assert detail()["repository"]["conflicts"] == ["a.txt"]
    (repo / "a.txt").write_text("both\n")
    assert "nothing to bring" in str(call("continue", 409))
    assert sh(repo, "log", "-1", "--format=%s") == 'Revert "feat: c"'
    assert not (repo / ".git/sequencer").exists()


@pytest.mark.parametrize("action", ["cherry-pick", "revert"])
def test_a_commit_that_brings_nothing_leaves_the_ones_of_the_terminal(
    repo, folder, call, action
) -> None:
    """Several wait there: one asked for here is not theirs, and skips none of them."""
    add(repo, "a.txt", "one\n", "feat: one")
    made = sh(repo, "rev-parse", "HEAD")
    if action == "revert":
        run(repo, "git", "revert", "--no-edit", made)
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "b.txt", "two\n", "feat: two")
    if action == "cherry-pick":
        run(repo, "git", "switch", "-q", "main")
    before = sh(repo, "rev-parse", "HEAD")
    subprocess.run(["git", action, made, "other"], cwd=repo, capture_output=True)
    call(action, 409, name=made)
    assert sh(repo, "rev-parse", "HEAD") == before
    assert len((repo / ".git/sequencer/todo").read_text().splitlines()) == 2


def test_an_empty_commit_is_left_out_also_when_the_next_one_conflicts(
    repo, folder, call, detail
) -> None:
    """What was left out is told, and the page shows the new conflict: it can be resolved."""
    add(repo, "a.txt", "one\n", "feat: one")
    add(repo, "b.txt", "one\n", "feat: b")
    run(repo, "git", "switch", "-qc", "other")
    add(repo, "a.txt", "theirs\n", "feat: theirs")
    add(repo, "b.txt", "theirs\n", "feat: theirs too")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "a.txt", "ours\n", "feat: ours")
    add(repo, "b.txt", "ours\n", "feat: ours too")
    subprocess.run(["git", "cherry-pick", "other~2..other"], cwd=repo, capture_output=True)
    (repo / "a.txt").write_text("ours\n")
    assert "nothing to bring" in str(call("continue", 409))
    state = detail()["repository"]
    assert (state["operation"], state["conflicts"]) == ("cherry-pick", ["b.txt"])
    (repo / "b.txt").write_text("both\n")
    assert call("continue")["repository"]["operation"] == ""
    assert sh(repo, "log", "-1", "--format=%s") == "feat: theirs too"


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
    # Banco adds nothing of its own to what the hook has written.
    answer = str(call("continue", 409)["detail"])
    assert said in answer and answer.count("nothing to bring") == said.count("nothing to bring")
    assert detail()["repository"]["operation"] == action
    assert (repo / "a.txt").read_text() == "both\n"


@pytest.mark.parametrize("changed", ["", "mine.txt", "pytest.ini"])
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
    if changed:
        (repo / changed).write_text("mine")
    assert "nothing to bring" in str(call(action, 409, name=made))
    assert detail()["repository"]["operation"] == ""
    assert sh(repo, "rev-parse", "HEAD") == before
    assert not changed or (repo / changed).read_text() == "mine"


def test_a_check_that_fails_in_a_rebase_is_not_passed_over(repo, folder, call, detail) -> None:
    """Asked for in the terminal. What it writes may look like the words of git."""
    add(repo, "a.txt", "one", "feat: one")
    add(repo, "b.txt", "two", "feat: two")
    check = ["git", "rebase", "-q", "-x", "echo nothing to commit; exit 1", "HEAD~2"]
    subprocess.run(check, cwd=repo, capture_output=True)
    assert "nothing to bring" not in str(call("continue", 409))
    assert detail()["repository"]["operation"] == "rebase"


def test_a_commit_is_found_by_its_hash(api, repo, folder) -> None:
    add(repo, "a.txt", "one", "feat: one")
    made, start = sh(repo, "rev-parse", "HEAD"), sh(repo, "rev-parse", "HEAD~1")
    add(repo, "b.txt", "two", f"revert: what {made[:8]} did")

    def find(**data):
        return [row["sha"] for row in api.get(f"/api/tasks/{folder.pk}/log/", data).json()]

    assert find(text=made) == find(text=made[:10].upper()) == [made]
    # On any branch, and once: there is no second page.
    run(repo, "git", "branch", "old", start)
    assert find(text=made, ref="old") == [made]
    assert find(text=made, skip=100) == []
    # In the history of a file too, when the commit is there.
    assert (find(text=made, path="a.txt"), find(text=made, path="b.txt")) == ([made], [])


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

    def find(text):
        rows = api.get(f"/api/tasks/{folder.pk}/log/", {"text": text}).json()
        return [row["sha"] for row in rows]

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


def test_commits_on_no_branch_are_counted(repo, folder, detail) -> None:
    def ahead():
        return detail()["repository"]["ahead"]

    run(repo, "git", "switch", "-q", "--detach")
    assert ahead() == 0
    for n in range(2):
        add(repo, f"{n}.txt", "mine", f"feat: {n}")
    assert (detail()["branch"][:5], ahead(), detail()["gate"]["can_push"]) == ("HEAD ", 2, False)
    # There is nothing to pull, and no number next to a push that cannot be made.
    assert detail()["repository"]["upstream"] is False
    # A name keeps them: a tag as well as a branch, here or on the remote.
    run(repo, "git", "tag", "kept", "HEAD~1")
    assert ahead() == 1
    run(repo, "git", "update-ref", "refs/remotes/origin/kept", "HEAD")
    assert ahead() == 0


@pytest.mark.parametrize("follows", ["", "origin/other"])
def test_a_namesake_is_not_the_copy_of_a_remote_branch(repo, remote, folder, call, follows) -> None:
    """The page may not know it yet: a branch made in the terminal is not in its list."""
    run(repo, "git", "push", "-q", "origin", "HEAD:release", "HEAD:other")
    run(repo, "git", "branch", "release")
    if follows:
        run(repo, "git", "branch", "-q", "-u", follows, "release")
    before = sh(repo, "branch", "--show-current")
    said = call("switch", 409, name="origin/release")["detail"]
    assert "release" in said and (follows or "origin/release") in said
    assert said.endswith("To work on origin/release, create a branch with another name.")
    assert sh(repo, "branch", "--show-current") == before
    # The one that follows it is its copy, whoever made it.
    run(repo, "git", "branch", "-q", "-u", "origin/release", "release")
    assert call("switch", name="origin/release")["branch"] == "release"


def test_a_new_branch_keeps_the_commits_made_on_none(repo, folder, call, detail) -> None:
    run(repo, "git", "switch", "-q", "--detach")
    add(repo, "mine.txt", "mine", "feat: on no branch")
    made = run(repo, "git", "rev-parse", "HEAD").strip()
    call("create", name="kept", base="")
    call("switch", name="main")
    assert run(repo, "git", "rev-parse", "kept").strip() == made
    assert detail()["repository"]["ahead"] == 0


def test_a_row_of_the_history_says_its_parents(api, repo, folder) -> None:
    start = capture(["git", "rev-parse", "HEAD"], repo).stdout.strip()
    run(repo, "git", "switch", "-qc", "side")
    add(repo, "side.txt", "side\n", "feat: side")
    run(repo, "git", "switch", "-q", "main")
    add(repo, "own.txt", "own\n", "feat: own")
    run(repo, "git", "merge", "-q", "--no-edit", "side")
    rows = api.get(f"/api/tasks/{folder.pk}/log/").json()
    # The shape is a contract: a field more, or less, is decided by who owns it.
    assert set(rows[0]) == {"sha", "merge", "parents", "author", "date", "refs", "subject"}
    found = {row["subject"]: row for row in rows}
    own, side = found["feat: own"], found["feat: side"]
    assert (rows[0]["merge"], rows[0]["parents"]) == (True, [own["sha"], side["sha"]])
    assert (own["merge"], own["parents"], side["parents"]) == (False, [start], [start])
    assert found["chore: start"]["parents"] == []


def test_what_is_in_a_stash_is_read_without_taking_it_back(api, repo, folder, call) -> None:
    """Git keeps the new files in a commit of their own, the third parent: one that cannot be
    read is an error, never a stash without new files. Another commit does not show them."""
    add(repo, "old.txt", "one\n", "feat: one")
    (repo / "old.txt").write_text("two\n")
    (repo / "new.txt").write_text("new\n")
    call("stash", name="half done")
    third = sh(repo, "rev-parse", "stash@{0}^3^{tree}")
    log = f"/api/tasks/{folder.pk}/log/"

    def look(ref="stash@{0}"):
        return api.get(f"{log}{api.get(log, {'ref': ref}).json()[0]['sha']}/")

    # Its commit alone: the history of the branch is not read to find it.
    assert len(api.get(log, {"ref": "stash@{0}"}).json()) == 1

    assert [file["path"] for file in look().json()["files"]] == ["old.txt", "new.txt"]
    short = api.get(f"{log}{sh(repo, 'rev-parse', 'stash@{0}')[:7]}/").json()
    assert [file["path"] for file in short["files"]] == ["old.txt", "new.txt"]
    assert [file["path"] for file in look("main").json()["files"]] == ["old.txt"]
    assert not (repo / "new.txt").exists()
    (repo / ".git/objects" / third[:2] / third[2:]).unlink()
    assert (look().status_code, list(look().json())) == (409, ["detail"])
    (repo / "old.txt").write_text("three\n")
    run(repo, "git", "stash", "push", "-q")
    assert [file["path"] for file in look().json()["files"]] == ["old.txt"]


# --- a branch before its first commit -----------------------------------------------------------
def start_again(repo) -> None:
    sh(repo, "switch", "-q", "--orphan", "empty")
    # Private in the project: the list that says so has gone with the other files.
    (repo / ".env").unlink()


def test_a_branch_without_commits_opens(api, repo, folder, detail) -> None:
    """All its files are new, and the last commit of the branch before is not its own."""
    start_again(repo)
    (repo / "first.txt").write_text("one\n")

    data = detail()

    assert data["branch"] == "empty"
    assert data["gate"]["changed"] and data["gate"]["ready"]
    assert not data["gate"]["committed"]
    assert not data["gate"]["can_undo"]
    assert not data["gate"]["can_push"]
    found = api.get(f"/api/tasks/{folder.pk}/diff/").json()
    assert [(item["path"], item["status"]) for item in found] == [("first.txt", "added")]


def test_without_files_it_has_nothing_to_commit_or_to_send(repo, remote, detail) -> None:
    start_again(repo)

    gate = detail()["gate"]

    assert not any(gate[name] for name in ("changed", "committed", "can_undo", "can_push", "ready"))


def test_its_history_is_the_one_of_the_others(api, repo, folder) -> None:
    subject = sh(repo, "log", "-1", "--format=%s")
    start_again(repo)
    log = f"/api/tasks/{folder.pk}/log/"

    assert api.get(log).json() == []
    assert [row["subject"] for row in api.get(log, {"ref": "*"}).json()] == [subject]


@pytest.mark.parametrize("paths", [None, ["first.txt"]])
def test_its_first_commit_is_made_here(repo, folder, detail, paths) -> None:
    start_again(repo)
    (repo / "first.txt").write_text("one\n")
    (repo / "later.txt").write_text("two\n")
    folder.refresh_from_db()

    sha = repository.commit(folder, "feat: start again", paths, amend=False)

    assert sh(repo, "rev-parse", "empty") == sha
    assert sh(repo, "rev-list", "--count", "empty") == "1"
    assert sh(repo, "ls-tree", "--name-only", "empty").split() == (
        paths or ["first.txt", "later.txt"]
    )
    assert detail()["base_commit"] == sha


def test_its_first_commit_is_undone_and_the_files_stay(api, repo, folder, detail) -> None:
    """There is no commit before it to go back to: the branch waits for its first one again."""
    start_again(repo)
    (repo / "first.txt").write_text("one\n")
    body = {"message": "feat: start again", "tree": detail()["gate"]["tree"]}
    made = api.post(f"/api/tasks/{folder.pk}/commit/", body, format="json")
    assert made.status_code == 200, made.json()
    assert made.json()["gate"]["can_undo"]

    undone = api.post(f"/api/tasks/{folder.pk}/uncommit/")

    assert undone.status_code == 200, undone.json()
    data = undone.json()
    assert (data["branch"], data["gate"]["changed"], data["gate"]["can_undo"]) == (
        "empty",
        True,
        False,
    )
    assert (repo / "first.txt").read_text() == "one\n"
    assert sh(repo, "branch", "--list", "empty") == ""
    assert sh(repo, "branch", "--show-current") == "empty"


def test_its_first_commit_stays_when_the_terminal_leaves_the_branch_meanwhile(repo, folder) -> None:
    """After the page was answered and before git is called: the folder can still be read."""
    start_again(repo)
    (repo / "first.txt").write_text("one\n")
    folder.refresh_from_db()
    folder.commit_sha = repository.commit(folder, "feat: start again", None, amend=False)
    sh(repo, "switch", "-q", "--detach")

    with pytest.raises(WorkbenchError, match="You are not on a branch"):
        git.undo_commit(folder)

    assert sh(repo, "rev-parse", "HEAD") == folder.commit_sha


def test_an_agent_can_start_there(repo, folder) -> None:
    """What was in the folder before its turn is kept, also with no commit to put it after."""
    start_again(repo)
    (repo / "first.txt").write_text("one\n")

    kept = git.checkpoint(folder)

    assert sh(repo, "show", f"{kept}:first.txt") == "one"


def test_the_copy_of_a_task_may_be_on_one_too(api, repo, task) -> None:
    sh(task.worktree, "switch", "-q", "--orphan", "empty")

    data = api.get(f"/api/tasks/{task.pk}/").json()

    assert data["branch"] == "empty"
    assert not data["gate"]["committed"] and not data["gate"]["can_push"]
