"""Git: one worktree per task, a diff to review, and the final commit."""

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from django.conf import settings
from django.utils.text import slugify

from workbench.errors import WorkbenchError
from workbench.models import Project, Task
from workbench.services.shell import capture

MAX_LINES_PER_FILE = 3000
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$")


def git(
    cwd: str | Path,
    *args: str,
    env: dict[str, str] | None = None,
    stdin: str | None = None,
    timeout: float = 60,
) -> str:
    result = capture(["git", *args], cwd, env=env, stdin=stdin, timeout=timeout)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise WorkbenchError(detail[-2000:] or f"git {args[0]} non riuscito")
    return result.stdout


def inspect_repository(path: str) -> tuple[str, str]:
    """Return the repository root and its current branch."""
    folder = Path(path).expanduser()
    if not folder.is_dir():
        raise WorkbenchError("La cartella non esiste sulla macchina dove gira Banco.")
    try:
        root = git(folder, "rev-parse", "--show-toplevel").strip()
        branch = git(root, "symbolic-ref", "--short", "HEAD").strip()
        git(root, "rev-parse", "HEAD")
    except WorkbenchError as error:
        raise WorkbenchError(
            "Serve un repository git con almeno un commit e un branch attivo."
        ) from error
    return root, branch


def exclude_locally(root: str, pattern: str) -> None:
    """Ignore a path in this clone only, without touching the tracked .gitignore."""
    common = Path(root, git(root, "rev-parse", "--git-common-dir").strip())
    exclude = common / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    lines = exclude.read_text().splitlines() if exclude.exists() else []
    if pattern not in lines:
        exclude.write_text("\n".join([*lines, pattern]) + "\n")


def create_worktree(project: Project, title: str, key: str) -> dict[str, str]:
    slug = f"{slugify(title)[:40].strip('-') or 'task'}-{key}"
    branch = f"task/{slug}"
    folder = settings.BANCO_HOME / "worktrees" / f"{project.pk}-{slugify(project.name)}" / slug
    folder.parent.mkdir(parents=True, exist_ok=True)
    base = git(project.path, "rev-parse", project.base_branch).strip()
    git(project.path, "worktree", "add", "-b", branch, str(folder), base, timeout=300)
    share_untracked_files(project, folder)
    return {"branch": branch, "worktree": str(folder), "base_commit": base}


def share_untracked_files(project: Project, folder: Path) -> None:
    """A new worktree lacks ignored files: link dependencies and copy the local .env."""
    modules = Path(project.path) / "node_modules"
    if modules.is_dir() and not (folder / "node_modules").exists():
        exclude_locally(project.path, "/node_modules")
        (folder / "node_modules").symlink_to(modules)
    dotenv = Path(project.path) / ".env"
    if dotenv.is_file() and not (folder / ".env").exists():
        ignored = capture(["git", "check-ignore", "-q", ".env"], project.path)
        if ignored.returncode == 0:
            shutil.copy2(dotenv, folder / ".env")


def remove_worktree(task: Task) -> None:
    """Remove the folder. The branch stays when it holds commits."""
    root = task.project.path
    if Path(task.worktree).exists():
        git(root, "worktree", "remove", "--force", task.worktree, timeout=300)
    capture(["git", "worktree", "prune"], root)
    tip = capture(["git", "rev-parse", "--verify", "-q", f"refs/heads/{task.branch}"], root)
    if tip.stdout.strip() == task.base_commit:
        capture(["git", "branch", "-D", task.branch], root)


def snapshot(task: Task) -> str:
    """Hash of the working tree, untracked files included, without touching the user's index."""
    with tempfile.TemporaryDirectory() as folder:
        env = os.environ | {"GIT_INDEX_FILE": str(Path(folder) / "index")}
        git(task.worktree, "read-tree", "HEAD", env=env)
        git(task.worktree, "add", "-A", env=env, timeout=120)
        return git(task.worktree, "write-tree", env=env).strip()


def head(task: Task) -> tuple[str, str]:
    commit, tree = git(task.worktree, "rev-parse", "HEAD", "HEAD^{tree}").split()
    return commit, tree


def diff(task: Task, tree: str) -> list[dict[str, Any]]:
    raw = git(
        task.worktree,
        "-c",
        "core.quotepath=off",
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--find-renames",
        task.base_commit,
        tree,
        timeout=120,
    )
    return parse_diff(raw)


def parse_diff(raw: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    old = new = 0
    in_hunk = False
    for line in raw.split("\n"):
        if line.startswith("diff --git "):
            path = line.rsplit(" b/", 1)[-1]
            current = {
                "path": path,
                "old_path": path,
                "status": "modified",
                "binary": False,
                "added": 0,
                "removed": 0,
                "truncated": False,
                "lines": [],
            }
            files.append(current)
            in_hunk = False
        elif not files:
            continue
        elif match := HUNK.match(line):
            old, new, in_hunk = int(match[1]), int(match[2]), True
            current["lines"].append({"kind": "hunk", "old": None, "new": None, "text": match[3]})
        elif in_hunk and line[:1] in {"+", "-", " "}:
            kind = {"+": "add", "-": "del", " ": "ctx"}[line[0]]
            entry = {"kind": kind, "old": None, "new": None, "text": line[1:]}
            if kind != "add":
                entry["old"], old = old, old + 1
            if kind != "del":
                entry["new"], new = new, new + 1
            current["added"] += kind == "add"
            current["removed"] += kind == "del"
            if len(current["lines"]) < MAX_LINES_PER_FILE:
                current["lines"].append(entry)
            else:
                current["truncated"] = True
        elif line.startswith("new file"):
            current["status"] = "added"
        elif line.startswith("deleted file"):
            current["status"] = "deleted"
        elif line.startswith("rename from "):
            current["status"], current["old_path"] = "renamed", line[12:]
        elif line.startswith("rename to "):
            current["path"] = line[10:]
        elif line.startswith("Binary files"):
            current["binary"] = True
        elif line.startswith("+++ b/"):
            current["path"] = line[6:].rstrip("\t")
    return files


def commit(task: Task, message: str) -> str:
    git(task.worktree, "add", "-A")
    git(task.worktree, "commit", "-F", "-", stdin=message, timeout=300)
    return head(task)[0]


def undo_commit(task: Task) -> None:
    current, _ = head(task)
    if not task.commit_sha or current != task.commit_sha:
        raise WorkbenchError("L'ultimo commit del branch non è quello creato da Banco.")
    if task.pushed_sha == current:
        raise WorkbenchError("Il commit è già stato inviato al remoto: annullalo con un revert.")
    git(task.worktree, "reset", "--soft", "HEAD~1")


def push(task: Task) -> str:
    remotes = git(task.worktree, "remote").split()
    if not remotes:
        raise WorkbenchError("Il repository non ha un remoto configurato.")
    remote = "origin" if "origin" in remotes else remotes[0]
    env = os.environ | {"GIT_TERMINAL_PROMPT": "0"}
    git(task.worktree, "push", "-u", remote, task.branch, env=env, timeout=180)
    return remote
