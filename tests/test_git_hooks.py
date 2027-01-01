"""What Banco asks git by itself runs no hook file of the project: what the person asks for does."""

import ast
from collections.abc import Callable
from pathlib import Path

import pytest
from django.conf import settings

from tests.conftest import run
from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import checks, git, repository
from workbench.services.engines.openai import Toolbox

pytestmark = pytest.mark.django_db(transaction=True)
HOOKS = ("post-index-change", "reference-transaction", "pre-commit", "pre-push", "post-checkout")
LOOKS = (
    "",
    "diff/",
    "files/",
    "git/",
    "log/",
    "log/{sha}/",
    "search/?text=ticket",
    "history/?path=shop/models.py",
    "file/?path=shop/models.py",
    "map/",
    "blame/?path=shop/models.py",
)


def sign(root: Path) -> None:
    """A last commit with a signature: a false one, git calls the verifier all the same."""
    head = run(root, "git", "cat-file", "commit", "HEAD").split("\n\n", 1)[0]
    mark = "-----{} PGP SIGNATURE-----"
    lines = [f"gpgsig {mark.format('BEGIN')}", " ", " false", f" {mark.format('END')}"]
    file = root / ".git-signed"
    file.write_text("\n".join([head, *lines, "", "signed\n"]))
    signed = run(root, "git", "hash-object", "-t", "commit", "-w", str(file)).strip()
    file.unlink()
    run(root, "git", "update-ref", "HEAD", signed)


@pytest.fixture
def ran(task, tmp_path) -> Callable[[], set[str]]:
    """Which programs git has started, in a project with hook files, a monitor and a verifier."""
    seen, root = tmp_path / "ran", Path(task.worktree)
    folder = root / ".husky"
    folder.mkdir()
    for name in HOOKS:
        (folder / name).write_text(f'#!/bin/sh\necho {name} >> "{seen}"\n')
    monitor, verifier = root / "monitor.sh", root / "verify.sh"
    monitor.write_text(f'#!/bin/sh\necho fsmonitor >> "{seen}"\nprintf "x\\0/\\0"\n')
    verifier.write_text(f'#!/bin/sh\necho verifier >> "{seen}"\nexit 1\n')
    for file in (*folder.iterdir(), monitor, verifier):
        file.chmod(0o755)
    sign(root)
    # Whole paths: Banco also asks in the folder of the project, that does not hold these files.
    run(root, "git", "config", "core.hooksPath", str(folder))
    run(root, "git", "config", "core.fsmonitor", str(monitor))
    run(root, "git", "config", "gpg.program", str(verifier))
    run(root, "git", "config", "log.showSignature", "true")
    (root / "shop/models.py").write_text("class Ticket:\n    used = None\n")

    def started() -> set[str]:
        found = set(seen.read_text().split()) if seen.exists() else set()
        seen.unlink(missing_ok=True)
        return found

    return started


@pytest.mark.parametrize("in_place", [False, True])
@pytest.mark.parametrize("look", LOOKS)
def test_looking_at_a_task_starts_nothing_of_the_project(api, task, ran, look, in_place) -> None:
    Task.objects.filter(pk=task.pk).update(in_place=in_place)
    path = f"/api/tasks/{task.pk}/{look.format(sha=git.head(task)[0])}"
    assert api.get(path).status_code == 200
    assert ran() == set()


def test_what_banco_keeps_for_itself_starts_nothing_of_the_project(task, ran) -> None:
    git.checkpoint(task)
    checks.summary(task, git.snapshot(task))
    git.forget_checkpoints(task)
    assert ran() == set()
    env = Path(task.worktree, ".env")
    env.unlink()
    git.share_untracked_files(task.project, Path(task.worktree))
    assert env.exists() and ran() == set()


async def test_the_reads_of_a_local_model_start_nothing_of_the_project(task, ran) -> None:
    tools = Toolbox.__new__(Toolbox)
    tools.root = Path(task.worktree)
    tools.roots = [tools.root]
    assert "shop/models.py" in await tools.list_files()
    assert "shop/models.py" in await tools.search("Ticket")
    assert ran() == set()


def test_what_the_person_asks_for_runs_the_hooks(task, ran, tmp_path) -> None:
    run(tmp_path, "git", "init", "-q", "--bare", "remote.git")
    run(Path(task.worktree), "git", "remote", "add", "origin", str(tmp_path / "remote.git"))
    ran()
    git.commit(task, "feat: one", ["shop/models.py"])
    assert ran() >= {"pre-commit", "post-index-change", "reference-transaction"}
    git.commit(task, "feat: all")
    assert ran() >= {"pre-commit", "post-index-change", "reference-transaction"}
    git.push(task)
    assert "pre-push" in ran()
    repository.act(task, "create", {"name": "another"})
    assert "post-checkout" in ran()


def test_undoing_and_restoring_run_the_hooks(task, ran) -> None:
    saved = git.checkpoint(task)
    task.commit_sha = git.commit(task, "feat: one")
    ran()
    git.undo_commit(task)
    assert "reference-transaction" in ran()
    git.restore(task, saved)
    assert "post-index-change" in ran()


def test_a_task_that_begins_or_goes_away_runs_the_hooks(task, ran, make_task) -> None:
    other = make_task(title="Another")
    assert "post-checkout" in ran()
    git.remove_worktree(other)
    assert "reference-transaction" in ran()


def test_a_branch_open_elsewhere_stays_and_other_failures_are_told(task, tmp_path, monkeypatch):
    root = task.project.path
    run(root, "git", "worktree", "add", "-f", str(tmp_path / "elsewhere"), task.branch)
    git.remove_worktree(task)
    assert task.branch in run(root, "git", "branch")
    start = git.capture

    def late(args, *others, **options):
        if "-D" in args:
            raise WorkbenchError("git did not respond")
        return start(args, *others, **options)

    monkeypatch.setattr(git, "capture", late)
    with pytest.raises(WorkbenchError, match="did not respond"):
        git.remove_worktree(task)


def test_a_hook_that_refuses_still_stops_the_commit(task, ran) -> None:
    Path(task.worktree, ".husky/pre-commit").write_text("#!/bin/sh\necho not today\nexit 1\n")
    with pytest.raises(WorkbenchError, match="not today"):
        git.commit(task, "feat: one")


def test_git_is_started_in_one_place() -> None:
    """Whoever writes the command by hand forgets to silence it.

    It finds the lists and the tuples that begin with "git", not a command in one string.
    """
    root = Path(settings.BASE_DIR, "workbench")
    found = [
        f"{source.relative_to(root)}:{node.lineno}"
        for source in root.rglob("*.py")
        for node in ast.walk(ast.parse(source.read_text()))
        if isinstance(node, ast.List | ast.Tuple)
        and node.elts
        and isinstance(node.elts[0], ast.Constant)
        and node.elts[0].value == "git"
    ]
    assert len(found) == 1, found
    assert found[0].startswith("services/git.py:")
