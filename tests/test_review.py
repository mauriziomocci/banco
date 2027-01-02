"""From repository to commit, through the HTTP API."""

import json
import os
import shutil
import stat
import threading
from pathlib import Path

import pytest
from django.db import connection
from django.test import Client

from tests.conftest import run, wait_for
from tests.test_sessions import settled
from workbench.models import Comment, Project, Provider, Task
from workbench.services import checks, git, repository
from workbench.services.containers import containers
from workbench.services.runtime import hub

pytestmark = pytest.mark.django_db(transaction=True)
FIX = "    if ticket.used:\n        return False\n    ticket.used = True\n"


def fix(task: Task) -> None:
    path = Path(task.worktree, "shop/services.py")
    path.write_text(path.read_text().replace("    ticket.used = True\n", FIX))


def detail(api, task: Task) -> dict:
    return api.get(f"/api/tasks/{task.pk}/").json()


def check(api, task: Task) -> dict:
    assert api.post(f"/api/tasks/{task.pk}/checks/run/").status_code == 200
    wait_for(lambda: detail(api, task)["gate"]["checks"]["state"] != "running")
    # Read again: the list of a reply may be a moment older than its gate.
    return detail(api, task)


def test_project_is_detected_from_the_repository(api, repo) -> None:
    body = {"path": str(repo / "shop")}
    created = api.post("/api/projects/", body, format="json").json()
    assert created["path"] == str(repo) and created["base_branch"] == "main"
    assert created["checks"] == ["python -m pytest -q"]
    assert api.post("/api/projects/", body, format="json").status_code == 400
    assert api.post("/api/projects/", {"path": "/nope"}, format="json").status_code == 409


def test_worktree_is_isolated_and_gets_the_ignored_env_file(task, repo) -> None:
    fix(task)
    assert Path(task.worktree, ".env").read_text() == "TOKEN=local\n"
    assert run(repo, "git", "status", "--porcelain") == ""
    assert "return False" not in (repo / "shop/services.py").read_text()


def ignore(repo: Path, committed: str, local: str) -> None:
    """What git ignores in the branch that tasks start from, and in the folder of the project."""
    (repo / ".gitignore").write_text(committed)
    run(repo, "git", "commit", "-qm", "chore: ignore", "--", ".gitignore")
    (repo / ".gitignore").write_text(local)


@pytest.mark.parametrize("branch", ["", "rules"], ids=["in no commit", "in another branch"])
def test_an_env_ignored_only_in_the_project_stays_out_of_the_commit(
    make_task, repo, branch
) -> None:
    ignore(repo, "*.log\n", ".env\n")
    if branch:
        run(repo, "git", "checkout", "-q", "-b", branch)
        run(repo, "git", "commit", "-qm", "chore: ignore the env", "--", ".gitignore")
    task = make_task()
    fix(task)
    git.commit(task, "fix: refuse a used ticket")
    assert Path(task.worktree, ".env").read_text() == "TOKEN=local\n"
    committed = run(Path(task.worktree), "git", "ls-tree", "-r", "--name-only", "HEAD").split()
    assert "shop/services.py" in committed and ".env" not in committed


@pytest.mark.parametrize(
    ("committed", "local"),
    [("!.env\n", ".env\n"), ("*.log\n", "*.log\n")],
    ids=["the branch wants it", "never ignored"],
)
def test_an_env_that_git_would_take_does_not_get_to_the_task(
    make_task, repo, committed, local
) -> None:
    ignore(repo, committed, local)
    task = make_task()
    assert not Path(task.worktree, ".env").exists()


def test_a_rule_of_the_repository_is_not_written_again(task, repo) -> None:
    assert Path(task.worktree, ".env").exists()
    exclude = repo / ".git/info/exclude"
    assert not exclude.exists() or "/.env" not in exclude.read_text()


def test_an_env_already_in_the_copy_is_not_replaced(task) -> None:
    """A hook of the project may have made it when git made the worktree."""
    Path(task.worktree, ".env").write_text("TOKEN=of the copy\n")
    git.share_untracked_files(task.project, Path(task.worktree))
    assert Path(task.worktree, ".env").read_text() == "TOKEN=of the copy\n"


def test_diff_includes_new_files_and_leaves_the_index_alone(api, task) -> None:
    fix(task)
    Path(task.worktree, "shop/città nuova.py").write_text("X = 1\n")
    before = run(Path(task.worktree), "git", "status", "--porcelain")
    files = {item["path"]: item for item in api.get(f"/api/tasks/{task.pk}/diff/").json()}
    assert files["shop/città nuova.py"]["status"] == "added"
    changed = [line for line in files["shop/services.py"]["lines"] if line["kind"] == "add"]
    assert [line["new"] for line in changed] == [5, 6]
    assert run(Path(task.worktree), "git", "status", "--porcelain") == before


def test_failed_check_blocks_the_commit(api, task) -> None:
    Path(task.worktree, "note.txt").write_text("x\n")
    data = check(api, task)
    assert data["gate"]["checks"]["state"] == "failed" and not data["gate"]["ready"]
    assert "assert not validate(ticket)" in data["checks"][0]["output"]
    body = {"message": "feat: x", "tree": data["gate"]["tree"]}
    assert api.post(f"/api/tasks/{task.pk}/commit/", body, format="json").status_code == 409


def test_commit_undo_and_push(api, task, repo, tmp_path) -> None:
    fix(task)
    data = check(api, task)
    assert data["gate"]["ready"]
    url = f"/api/tasks/{task.pk}"
    stale = api.post(f"{url}/commit/", {"message": "fix: x", "tree": "old"}, format="json")
    assert stale.status_code == 409
    body = {"message": "fix(shop): reject\n\nCHANGE: Used.", "tree": data["gate"]["tree"]}
    data = api.post(f"{url}/commit/", body, format="json").json()
    assert data["gate"]["committed"] and data["gate"]["can_undo"]
    assert run(Path(task.worktree), "git", "log", "-1", "--format=%B").strip() == body["message"]
    data = api.post(f"{url}/uncommit/").json()
    assert data["gate"]["changed"] and data["gate"]["checks"]["state"] == "passed"
    api.post(f"{url}/commit/", body, format="json")
    assert "remote" in api.post(f"{url}/push/").json()["detail"]
    run(tmp_path, "git", "init", "-q", "--bare", "remote.git")
    run(repo, "git", "remote", "add", "origin", str(tmp_path / "remote.git"))
    data = api.post(f"{url}/push/").json()
    assert not data["gate"]["can_push"] and not data["gate"]["can_undo"]
    assert task.branch in run(tmp_path / "remote.git", "git", "branch")


def committed(api, task) -> dict:
    """The task with its fix committed, as the button of the page does."""
    fix(task)
    body = {"message": "fix(shop): reject", "tree": check(api, task)["gate"]["tree"]}
    answer = api.post(f"/api/tasks/{task.pk}/commit/", body, format="json")
    assert answer.status_code == 200, answer.json()
    return answer.json()["gate"]


def test_a_task_is_pushed_only_where_there_is_a_remote(api, task, repo, tmp_path) -> None:
    assert not committed(api, task)["can_push"]
    run(tmp_path, "git", "init", "-q", "--bare", "remote.git")
    run(repo, "git", "remote", "add", "origin", str(tmp_path / "remote.git"))
    assert detail(api, task)["gate"]["can_push"]


@pytest.mark.parametrize("moved", [False, True], ids=["branch follows", "merge commit"])
def test_a_merged_commit_is_not_offered_to_undo(api, task, repo, moved) -> None:
    """Undone in the copy, it would stay in the branch it was merged into, whatever its name."""
    run(repo, "git", "switch", "-qc", "develop")
    if moved:
        (repo / "other.txt").write_text("x\n")
        run(repo, "git", "add", "other.txt")
        run(repo, "git", "commit", "-qm", "docs: other")
    assert committed(api, task)["can_undo"]
    folder = api.post(f"/api/projects/{task.project_id}/open/").json()["id"]
    body = {"action": "merge", "name": task.branch}
    assert api.post(f"/api/tasks/{folder}/git/", body, format="json").status_code == 200
    assert not detail(api, task)["gate"]["can_undo"]
    run(repo, "git", "switch", "-q", "main")  # it is still in develop
    assert not detail(api, task)["gate"]["can_undo"]
    # A page opened before the merge still has the button.
    refused = api.post(f"/api/tasks/{task.pk}/uncommit/")
    assert (refused.status_code, "in another branch" in refused.json()["detail"]) == (409, True)
    kept = run(Path(task.worktree), "git", "log", "-1", "--format=%s").strip()
    assert kept == "fix(shop): reject"


def test_the_button_is_not_there_when_the_server_would_refuse(api, task) -> None:
    """A task pushed by a Banco that left no mark, whose branch the remote has deleted."""
    assert committed(api, task)["can_undo"]
    task.refresh_from_db()
    Task.objects.filter(pk=task.pk).update(pushed_sha=task.commit_sha)
    assert not detail(api, task)["gate"]["can_undo"]
    refused = api.post(f"/api/tasks/{task.pk}/uncommit/")
    assert (refused.status_code, "been pushed" in refused.json()["detail"]) == (409, True)


def test_a_commit_of_the_project_folder_is_undone_also_with_a_branch_on_it(api, task, repo) -> None:
    """There it is left to the user, as in any IDE."""
    folder = api.post(f"/api/projects/{task.project_id}/open/").json()["id"]
    (repo / "note.txt").write_text("x\n")
    tree = api.get(f"/api/tasks/{folder}/").json()["gate"]["tree"]
    body = {"message": "docs: note", "paths": ["note.txt"], "tree": tree}
    made = api.post(f"/api/tasks/{folder}/commit/", body, format="json")
    assert made.status_code == 200, made.json()
    run(repo, "git", "branch", "backup")
    assert api.post(f"/api/tasks/{folder}/uncommit/").status_code == 200
    assert run(repo, "git", "log", "-1", "--format=%s").strip() != "docs: note"


def test_a_commit_on_another_branch_of_the_copy_is_not_merged(api, task) -> None:
    """The agent may change branch in the copy: the one of the task then lacks the commit."""
    run(Path(task.worktree), "git", "switch", "-qc", "aside")
    assert committed(api, task)["can_undo"]
    run(Path(task.worktree), "git", "branch", "-m", "elsewhere")
    assert detail(api, task)["gate"]["can_undo"]
    run(Path(task.worktree), "git", "branch", "-qf", task.branch, "elsewhere")
    assert not detail(api, task)["gate"]["can_undo"]  # now that one has it too


@pytest.mark.parametrize("first", [True, False], ids=["first commit", "with one before"])
def test_a_commit_of_a_copy_on_no_branch(api, task, first) -> None:
    """The agent has deleted the branch. With no commit before it there is nowhere to go back to:
    git would take HEAD away, and no longer read the copy."""
    copy = Path(task.worktree)
    before = run(copy, "git", "rev-parse", "HEAD").strip()
    if first:
        run(copy, "git", "switch", "-q", "--orphan", "empty")
    else:
        run(copy, "git", "switch", "-qc", "empty")
    (copy / "first.txt").write_text("one\n")
    made = git.commit(task, "feat: one")
    Task.objects.filter(pk=task.pk).update(commit_sha=made)
    run(copy, "git", "switch", "-q", "--detach")
    run(copy, "git", "branch", "-qD", "empty")

    offered = detail(api, task)["gate"]["can_undo"]
    answer = api.post(f"/api/tasks/{task.pk}/uncommit/")

    assert run(copy, "git", "rev-parse", "HEAD").strip() == (made if first else before)
    assert (offered, answer.status_code) == ((False, 409) if first else (True, 200))
    assert not first or answer.json()["detail"].startswith("You are not on a branch")
    assert (copy / "first.txt").read_text() == "one\n"


def test_push_sends_the_branch_the_copy_is_on(api, task, repo, tmp_path) -> None:
    """The agent, or the terminal, may change branch in the copy: "sent" is said of that one."""
    remote = tmp_path / "remote.git"
    run(tmp_path, "git", "init", "-q", "--bare", "remote.git")
    run(repo, "git", "remote", "add", "origin", str(remote))
    copy, url = Path(task.worktree), f"/api/tasks/{task.pk}/push/"

    def sent(branch: str) -> bool:
        there = run(remote, "git", "for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}")
        return there == run(copy, "git", "rev-parse", "HEAD")

    run(copy, "git", "switch", "-qc", "aside")
    committed(api, task)
    assert api.post(url).status_code == 200 and sent("aside")
    assert detail(api, task)["branch"] == "aside"
    gate = detail(api, task)["gate"]
    assert (gate["can_push"], gate["can_undo"]) == (False, False)
    run(copy, "git", "branch", "-m", "renamed")  # not there yet under this name, but public
    gate = detail(api, task)["gate"]
    assert (gate["can_push"], gate["can_undo"]) == (True, False)
    run(copy, "git", "switch", "-q", "--detach")
    run(copy, "git", "commit", "-q", "--allow-empty", "-m", "test: on no branch")
    assert detail(api, task)["branch"] == "renamed"  # the last one it was seen on
    assert api.post(url).status_code == 200 and sent("renamed")


def test_code_edited_after_the_checks_makes_them_stale(api, task) -> None:
    fix(task)
    check(api, task)
    url = f"/api/tasks/{task.pk}/file/"
    opened = api.get(url, {"path": "shop/models.py"}).json()["content"]
    body = {"path": "shop/models.py", "content": opened + "# note\n", "expected": opened}
    assert api.put(url, body, format="json").status_code == 200
    assert detail(api, task)["gate"]["checks"]["state"] == "stale"
    assert api.put(url, body, format="json").status_code == 409


@pytest.mark.parametrize("field", ["path", "content", "expected"])
def test_a_text_that_cannot_be_saved_is_refused(api, task, field) -> None:
    """Half a character is valid JSON, and the file stays as it was."""
    url, path = f"/api/tasks/{task.pk}/file/", "shop/models.py"
    opened = api.get(url, {"path": path}).json()["content"]
    body = {"path": path, "content": "x = 1\n", "expected": opened} | {field: "\ud800"}
    answer = api.put(url, json.dumps(body), content_type="application/json")
    assert answer.status_code == 409 and set(answer.json()) == {"detail"}
    assert api.get(url, {"path": path}).json()["content"] == opened


def test_comments_block_until_resolved(api, task, fake_claude) -> None:
    fix(task)
    check(api, task)
    url = f"/api/tasks/{task.pk}"
    comment = {"path": "shop/services.py", "line": 5, "line_text": "    if x", "body": "Why?"}
    created = api.post(f"{url}/comments/", comment, format="json").json()
    pk = created["id"]
    assert created["line_text"] == "    if x"
    assert not detail(api, task)["gate"]["ready"]
    api.post(f"{url}/comments/send/")
    settled(task)
    prompt = task.messages.filter(role="user").last().text
    assert "shop/services.py:5" in prompt and "Why?" in prompt
    data = detail(api, task)
    assert data["comments"][0]["state"] == "sent" and not data["gate"]["ready"]
    api.patch(f"{url}/comments/{pk}/")
    assert detail(api, task)["gate"]["ready"]


def test_comments_that_the_agent_did_not_get_are_still_to_send(api, task) -> None:
    said = task.comments.create(path="shop/services.py", line=5, body="Why?")
    running = task.check_runs.create(command="sleep 9", status="running")
    refused = api.post(f"/api/tasks/{task.pk}/comments/send/")
    assert refused.status_code == 409 and "checks" in refused.json()["detail"]
    said.refresh_from_db()
    assert said.state == "draft" and not task.messages.exists()
    running.delete()


def test_comments_leave_once_whoever_else_sends_them(api, task, fake_claude, monkeypatch) -> None:
    """A second click, or a second window, comes while the first is still sending."""
    task.comments.create(path="shop/services.py", line=5, body="Why?")
    answers, others = [], []
    checkpoint = git.checkpoint

    def send() -> None:
        try:
            answers.append(api.post(f"/api/tasks/{task.pk}/comments/send/").status_code)
        finally:
            connection.close()

    def slow(of: Task) -> str:
        if not others:
            others.append(threading.Thread(target=send))
            others[0].start()
            others[0].join(1)  # it has read what is to send, or it waits for its turn
        return checkpoint(of)

    monkeypatch.setattr(git, "checkpoint", slow)
    answers.append(api.post(f"/api/tasks/{task.pk}/comments/send/").status_code)
    others[0].join()
    settled(task)
    assert sorted(answers) == [200, 409]
    assert task.messages.filter(role="user").count() == 1


def test_only_the_comments_that_left_are_sent(api, task, fake_claude, monkeypatch) -> None:
    said = [task.comments.create(path="README.md", line=1, body=body) for body in ("Why?", "How?")]
    checkpoint = git.checkpoint

    def meanwhile(of: Task) -> str:
        task.comments.filter(pk=said[1].pk).update(state="resolved")
        task.comments.create(path="README.md", line=1, body="And this?")
        return checkpoint(of)

    monkeypatch.setattr(git, "checkpoint", meanwhile)
    assert api.post(f"/api/tasks/{task.pk}/comments/send/").status_code == 200
    settled(task)
    states = list(task.comments.order_by("pk").values_list("state", flat=True))
    assert states == ["sent", "resolved", "draft"]


def test_who_watches_is_told_when_the_comments_are_sent(
    api, task, fake_claude, monkeypatch
) -> None:
    said = task.comments.create(path="shop/services.py", line=5, body="Why?")
    here, seen = threading.current_thread(), []

    def told(pk: int) -> None:
        if threading.current_thread() is here:  # the agent tells its own from the loop
            seen.append(Comment.objects.get(pk=said.pk).state)

    monkeypatch.setattr(hub, "task_changed", told)
    assert api.post(f"/api/tasks/{task.pk}/comments/send/").status_code == 200
    settled(task)
    assert seen and set(seen) == {"sent"}


def test_failure_can_be_passed_to_the_agent(api, task, fake_claude) -> None:
    Path(task.worktree, "note.txt").write_text("x\n")
    failed = check(api, task)["checks"][0]["id"]
    api.post(f"/api/tasks/{task.pk}/checks/{failed}/fix/")
    settled(task)
    assert detail(api, task)["gate"]["ready"]


def test_create_and_delete_a_task(api, project, subscription, repo, fake_claude) -> None:
    body = {"project": project.pk, "provider": subscription.pk, "prompt": "Fix the bug\nplease"}
    pk = api.post("/api/tasks/", body, format="json").json()["id"]
    task = settled(Task.objects.get(pk=pk))
    assert task.title == "Fix the bug"
    assert api.get("/api/tasks/").json()[0]["state"] == "review"
    assert api.delete(f"/api/tasks/{pk}/").status_code == 204
    assert not Path(task.worktree).exists()
    assert "task/" not in run(repo, "git", "branch")


@pytest.mark.parametrize("in_place", [False, True])
def test_a_branch_left_and_taken_again_is_still_sent(api, task, repo, tmp_path, in_place) -> None:
    """What was sent belongs to the branch: with it the link of the merge request comes back."""
    run(tmp_path, "git", "init", "-q", "--bare", "remote.git")
    run(repo, "git", "remote", "add", "origin", str(tmp_path / "remote.git"))
    if in_place:
        task = repository.open_folder(task.project)
        run(repo, "git", "switch", "-qc", "feature")
        run(repo, "git", "commit", "-q", "--allow-empty", "-m", "test: feature")
    else:
        committed(api, task)
    url, folder, born = f"/api/tasks/{task.pk}/push/", task.worktree, detail(api, task)["branch"]
    sent = api.post(url).json()["pushed_sha"]
    assert sent
    run(Path(folder), "git", "switch", "-qc", "aside")
    assert detail(api, task)["pushed_sha"] == ""  # this one never left
    run(Path(folder), "git", "switch", "-q", born)
    back = detail(api, task)
    assert (back["pushed_sha"], back["gate"]["can_push"]) == (sent, False)


def test_deleting_a_task_takes_only_the_branch_made_for_it(api, task, repo) -> None:
    """The copy may be on a branch of the user, as new as its own: that one is not Banco's."""
    run(repo, "git", "branch", "develop")
    run(Path(task.worktree), "git", "switch", "-q", "develop")
    assert detail(api, task)["id"] == task.pk
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    left = run(repo, "git", "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
    assert left == ["develop", "main"]


def holders(repo, commit: str) -> list[str]:
    listed = ("for-each-ref", "--format=%(refname:short)", f"--contains={commit}", "refs/heads")
    return run(repo, "git", *listed).split()


@pytest.mark.parametrize("how", ["checkout", "rebase", "folder gone"])
def test_deleting_a_task_keeps_the_commits_on_no_branch(api, task, repo, how) -> None:
    """The folder goes, and with it the only name of what was committed there."""
    folder, own = Path(task.worktree), task.branch
    if how == "rebase":  # It stops at the second commit: the first has already been written again.
        for name in ("first", "second"):
            (folder / f"{name}.txt").write_text("task\n")
            git.commit(task, f"feat: {name}")
        (repo / "second.txt").write_text("main\n")
        run(repo, "git", "add", "second.txt")
        run(repo, "git", "commit", "-qm", "feat: the same file")
        assert git.ask(folder, "rebase", "main").returncode
    else:
        run(folder, "git", "checkout", "-q", "--detach")
        run(folder, "git", "commit", "-q", "--allow-empty", "-m", "feat: on no branch")
    commit = run(folder, "git", "rev-parse", "HEAD").strip()
    before = run(repo, "git", "for-each-ref", f"refs/heads/{own}")
    assert not holders(repo, commit)
    if how == "folder gone":
        shutil.rmtree(folder)
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    assert holders(repo, commit) == [f"{own}-{commit[:8]}"]
    # The branch of the task does not move: with no commits of its own it goes, as always.
    after = run(repo, "git", "for-each-ref", f"refs/heads/{own}")
    assert after == (before if how == "rebase" else "")


@pytest.mark.parametrize("ref", ["refs/heads/mine", "refs/tags/v1", "refs/remotes/origin/mine"])
def test_deleting_a_task_adds_no_branch_to_commits_that_have_a_name(api, task, repo, ref) -> None:
    folder = Path(task.worktree)
    run(folder, "git", "checkout", "-q", "--detach")
    run(folder, "git", "commit", "-q", "--allow-empty", "-m", "feat: on no branch")
    run(folder, "git", "update-ref", ref, "HEAD")
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    heads = run(repo, "git", "for-each-ref", "--format=%(refname)", "refs/heads").split()
    assert sorted({*heads, ref}) == sorted({"refs/heads/main", ref})


def test_a_name_that_is_taken_gets_a_number(api, task, repo) -> None:
    folder = Path(task.worktree)
    run(folder, "git", "checkout", "-q", "--detach")
    run(folder, "git", "commit", "-q", "--allow-empty", "-m", "feat: on no branch")
    commit = run(folder, "git", "rev-parse", "HEAD").strip()
    name = f"{task.branch}-{commit[:8]}"
    for taken in (name, f"{name}-2"):
        run(repo, "git", "branch", taken, "main")
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
    assert holders(repo, commit) == [f"{name}-3"]
    assert commit not in run(repo, "git", "rev-parse", name, f"{name}-2")


@pytest.fixture(params=["deleted", "another attempt kept"])
def close(request, api, task, make_task):
    """The two requests that take a task away: its own, and the choice of another attempt."""
    if request.param == "deleted":
        return lambda: api.delete(f"/api/tasks/{task.pk}/")
    kept = make_task(title="Another attempt")
    Task.objects.filter(pk__in=[task.pk, kept.pk]).update(group="same job")
    return lambda: api.post(f"/api/tasks/{kept.pk}/attempts/")


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_a_task_whose_commits_cannot_be_kept_is_not_deleted(
    close, task, repo, monkeypatch, make_task
) -> None:
    """Nothing of it is closed, and no other attempt goes before the refusal."""
    folder, branches = Path(task.worktree), repo / ".git/refs/heads/task"
    Task.objects.filter(pk=make_task(title="A third attempt").pk).update(group="same job")
    before, closed = set(Task.objects.values_list("pk", "group")), []
    monkeypatch.setattr(containers, "forget", lambda task: closed.append(task.pk))
    run(folder, "git", "checkout", "-q", "--detach")
    run(folder, "git", "commit", "-q", "--allow-empty", "-m", "feat: on no branch")
    commit = run(folder, "git", "rev-parse", "HEAD").strip()
    branches.chmod(0o500)
    try:
        response = close()
    finally:
        branches.chmod(0o700)
    assert response.status_code == 409
    assert "The task has not been deleted" in response.json()["detail"]
    assert "Permission denied" in response.json()["detail"]
    assert set(Task.objects.values_list("pk", "group")) == before
    assert closed == []
    assert run(folder, "git", "rev-parse", "HEAD").strip() == commit


@pytest.mark.parametrize("unread", ["the names", "the copies", "the copies, folder gone"])
def test_a_copy_git_cannot_tell_about_is_not_deleted(
    close, task, repo, monkeypatch, unread
) -> None:
    """Whether its commits have a name is not known: silence is not a yes."""
    folder, head, packed = Path(task.worktree), repo / ".git/HEAD", repo / ".git/packed-refs"
    run(folder, "git", "checkout", "-q", "--detach")
    run(folder, "git", "commit", "-q", "--allow-empty", "-m", "feat: on no branch")
    commit, start = run(folder, "git", "rev-parse", "HEAD").strip(), git.capture

    def while_it_is_broken(args, *others, **options):
        """Git itself answers, in a project that is broken for as long as this command lasts."""
        if "list" not in args:
            return start(args, *others, **options)
        whole = head.read_text()
        head.write_text("junk")
        try:
            return start(args, *others, **options)
        finally:
            head.write_text(whole)

    if unread == "the names":  # Git lists the copies and removes them, but reads no branch.
        packed.write_text("junk")
    else:
        monkeypatch.setattr(git, "capture", while_it_is_broken)
    if unread == "the copies, folder gone":
        shutil.rmtree(folder)
    response = close()
    packed.unlink(missing_ok=True)
    assert response.status_code == 409
    said = "packed-refs" if unread == "the names" else "not a git repository"
    assert said in response.json()["detail"]
    assert Task.objects.filter(pk=task.pk).exists()
    assert f"HEAD {commit}" in run(repo, "git", "worktree", "list", "--porcelain")


def test_closing_a_conversation_in_the_project_makes_no_branch(api, make_task, repo) -> None:
    """The folder is of who uses it, and it stays: so do its commits, on no branch as they are."""
    here = make_task(title="In the project")
    Task.objects.filter(pk=here.pk).update(in_place=True, worktree=str(repo), branch="")
    run(repo, "git", "checkout", "-q", "--detach")
    run(repo, "git", "commit", "-q", "--allow-empty", "-m", "feat: on no branch")
    before = run(repo, "git", "for-each-ref")
    assert api.delete(f"/api/tasks/{here.pk}/").status_code == 204
    assert run(repo, "git", "for-each-ref") == before


def test_a_copy_before_its_first_commit_can_be_deleted(api, task) -> None:
    """It is on a branch, and there is nothing to keep."""
    run(Path(task.worktree), "git", "switch", "-q", "--orphan", "fresh")
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204


def test_a_task_whose_repository_is_gone_too_can_be_deleted(api, task, repo) -> None:
    shutil.rmtree(task.worktree)
    shutil.rmtree(repo / ".git")
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204


def test_a_task_whose_copy_is_gone_can_be_deleted(api, task) -> None:
    git.git(task.project.path, "worktree", "remove", "--force", task.worktree)
    assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204


def test_task_without_a_prompt_is_a_plain_worktree(api, project, subscription) -> None:
    body = {"project": project.pk, "provider": subscription.pk, "prompt": ""}
    task = Task.objects.get(pk=api.post("/api/tasks/", body, format="json").json()["id"])
    assert (task.title, task.status, task.messages.count()) == ("Manual work", "idle", 0)


def test_setup_failure_leaves_nothing_behind(api, project, subscription, repo) -> None:
    Project.objects.update(setup_command="echo broken >&2; exit 3")
    body = {"project": project.pk, "provider": subscription.pk, "prompt": "x"}
    response = api.post("/api/tasks/", body, format="json")
    assert response.status_code == 409 and "broken" in response.json()["detail"]
    assert not Task.objects.exists() and "task/" not in run(repo, "git", "branch")


def test_changing_provider_starts_a_clean_session(api, make_task) -> None:
    other = Provider.objects.create(name="Other", kind="anthropic")
    task = make_task(session_id="s", history=[{"role": "user", "content": "x"}], model="opus")
    api.patch(f"/api/tasks/{task.pk}/", {"provider": other.pk}, format="json")
    task.refresh_from_db()
    assert (task.session_id, task.history, task.model) == ("", [], "")


def test_api_keys_are_private_and_do_not_follow_a_new_address(api, home) -> None:
    body = {"name": "X", "kind": "openai", "base_url": "https://a.example/v1", "api_key": "sk-1"}
    created = api.post("/api/providers/", body, format="json").json()
    assert created["has_key"] and "sk-1" not in str(created)
    assert stat.S_IMODE((home / "keys.json").stat().st_mode) == 0o600
    url = f"/api/providers/{created['id']}/"
    assert api.patch(url, {"name": "Y"}, format="json").json()["has_key"]
    moved = api.patch(url, {"base_url": "https://b.example/v1"}, format="json").json()
    assert not moved["has_key"]


def test_everything_needs_a_login(transactional_db, django_user_model) -> None:
    django_user_model.objects.create_user("dev", password="correct-horse")
    client = Client(enforce_csrf_checks=True)
    for path in ("tasks", "projects", "providers", "system"):
        assert client.get(f"/api/{path}/").status_code == 403
    credentials = {"username": "dev", "password": "correct-horse"}
    json = "application/json"
    assert client.post("/api/auth/", credentials, json).status_code == 403
    token = client.get("/api/auth/").json()["csrf"]
    headers = {"X-CSRFToken": token}
    assert client.post("/api/auth/", credentials, json, headers=headers).status_code == 200
    assert client.get("/api/tasks/").status_code == 200


@pytest.mark.django_db
def test_sign_up_is_only_for_this_machine(settings, django_user_model) -> None:
    client, url, users = Client(), "/api/auth/signup/", django_user_model.objects
    users.all().delete()
    settings.BANCO_SIGNUP = True
    assert client.get("/api/auth/").json()["first"] is True
    body = {"username": "maurizio", "password": "correct-horse-9"}
    for extra in ({"REMOTE_ADDR": "192.168.1.9"}, {"HTTP_X_FORWARDED_FOR": "1.2.3.4"}):
        assert client.post(url, body, "application/json", **extra).status_code == 409
        assert client.get("/api/auth/", **extra).json()["signup"] is False
    weak = client.post(url, body | {"password": "123"}, "application/json")
    assert weak.status_code == 409 and not users.exists()
    assert client.post(url, body, "application/json").status_code == 200
    assert client.get("/api/tasks/").status_code == 200
    again = Client().post(url, body | {"username": "Maurizio"}, "application/json")
    assert again.status_code == 409 and users.count() == 1
    settings.BANCO_SIGNUP = False
    assert Client().post(url, body | {"username": "other"}, "application/json").status_code == 409


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        (
            {"pyproject.toml": "[tool.ruff]\n[tool.mypy]\n", "manage.py": ""},
            [
                "ruff check .",
                "mypy .",
                "python manage.py makemigrations --check --dry-run",
                "python manage.py test",
            ],
        ),
        (
            {"package.json": '{"scripts": {"test": "vitest", "build": "vite build"}}'},
            ["CI=1 npm run --silent test", "CI=1 npm run --silent build"],
        ),
        ({"pom.xml": "", "mvnw": ""}, ["./mvnw -q test"]),
        ({"package.json": "{broken", "pyproject.toml": "= broken"}, []),
    ],
)
def test_checks_follow_the_stack(tmp_path, files, expected) -> None:
    for name, content in files.items():
        (tmp_path / name).write_text(content)
    assert checks.detect(str(tmp_path)) == expected


def test_diff_parser_keeps_lines_that_look_like_headers() -> None:
    raw = (
        "diff --git a/a.sql b/a.sql\n--- a/a.sql\n+++ b/a.sql\n@@ -1,2 +1,2 @@\n"
        "--- old comment\n+++ new comment\n ctx\n\\ No newline at end of file\n"
    )
    [file] = git.parse_diff(raw)
    assert file["path"] == "a.sql"
    assert [line["text"] for line in file["lines"][1:]] == [
        "-- old comment",
        "++ new comment",
        "ctx",
    ]
