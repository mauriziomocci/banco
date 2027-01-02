"""Git: one worktree per task, a diff to review, and the final commit."""

import itertools
import re
import shutil
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any
from urllib.parse import quote

from django.conf import settings
from django.utils.text import slugify
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Project, Task
from workbench.services.shell import capture, capture_bytes, public_env

MAX_LINES_PER_FILE = 3000
READS = 5
PUSHED = "refs/banco/pushed/"
SILENT = (
    *("-c", "core.hooksPath=/dev/null"),
    *("-c", "core.fsmonitor=false"),
    *("-c", "log.showSignature=false"),
)
OWN_BRANCH = "task/"  # followed by the name of the folder of the copy
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$")
UNREAD = re.compile(r'open\("(.+)"\): Permission denied')
CLOSED = re.compile(r"could not open directory '(.+)': Permission denied")
# A line of a restore point: a folder git could not look into, so it is not in the point.
LEFT_OUT = "closed: "


class Unreadable(WorkbenchError):
    """A file git may not read. The message names it and says how to get out."""


def ask(cwd: str | Path, *args: str, **options: Any) -> CompletedProcess[str]:
    """What Banco asks git by itself, whatever git answers.

    It starts no hook file, no file monitor and no verifier of signatures: the settings of the
    repository may name a program of the project, and opening a page would run it. This is not a
    cage. Those settings can still start a program with a filter, a converter (`textconv`), a hook
    declared by name (`hook.<name>.command`, git 2.54) or the transport of a partial clone.
    """
    return _start(cwd, *SILENT, *args, **options)


def ask_bytes(cwd: str | Path, *args: str, env: dict[str, str]) -> CompletedProcess[bytes]:
    """As ask, for the content of a file."""
    return _start(cwd, *SILENT, *args, env=env, as_bytes=True)


def git(cwd: str | Path, *args: str, env: dict[str, str] | None = None, **options: Any) -> str:
    """As ask, but in English, and git has to succeed."""
    return _words(ask(cwd, *args, env=_english(env), **options), args[0])


def act(cwd: str | Path, *args: str, env: dict[str, str] | None = None, **options: Any) -> str:
    """What the person asks for: with the hooks of the project, as from a terminal."""
    return _words(_start(cwd, *args, env=_english(env), **options), args[0])


def _start(
    cwd: str | Path, *args: str, as_bytes: bool = False, **options: Any
) -> CompletedProcess[Any]:
    return (capture_bytes if as_bytes else capture)(["git", *args], cwd, **options)


def _english(env: dict[str, str] | None) -> dict[str, str]:
    """Banco reads the words of git: in English, whatever the machine speaks."""
    env = {**(public_env() if env is None else env), "LC_ALL": "C.UTF-8"}
    env.pop("LANGUAGE", None)
    return env


def _words(result: CompletedProcess[str], command: str) -> str:
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise WorkbenchError(detail[-2000:] or _("git {command} failed").format(command=command))
    return result.stdout


def inspect_repository(path: str) -> tuple[str, str]:
    """Return the repository root and its current branch."""
    folder = Path(path).expanduser()
    if not folder.is_dir():
        raise WorkbenchError(_("The folder does not exist on the machine where Banco runs."))
    try:
        root = git(folder, "rev-parse", "--show-toplevel").strip()
        branch = git(root, "symbolic-ref", "--short", "HEAD").strip()
        git(root, "rev-parse", "HEAD")
    except WorkbenchError as error:
        raise WorkbenchError(
            _("A git repository with at least one commit and an active branch is required.")
        ) from error
    return root, branch


def common_folder(root: str | Path) -> Path:
    """Where the repository is kept, the same for a folder and for all its worktrees."""
    return Path(root, git(root, "rev-parse", "--git-common-dir").strip()).resolve()


def exclude_locally(root: str, pattern: str) -> None:
    """Ignore a path in this clone only, without touching the tracked .gitignore."""
    exclude = common_folder(root) / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    lines = exclude.read_text().splitlines() if exclude.exists() else []
    if pattern not in lines:
        exclude.write_text("\n".join([*lines, pattern]) + "\n")


def create_worktree(project: Project, title: str, key: str) -> dict[str, str]:
    slug = f"{slugify(title)[:40].strip('-') or 'task'}-{key}"
    branch = OWN_BRANCH + slug
    folder = settings.BANCO_HOME / "worktrees" / f"{project.pk}-{slugify(project.name)}" / slug
    folder.parent.mkdir(parents=True, exist_ok=True)
    base = git(project.path, "rev-parse", project.base_branch).strip()
    act(project.path, "worktree", "add", "-b", branch, str(folder), base, timeout=300)
    share_untracked_files(project, folder)
    return {"branch": branch, "worktree": str(folder), "base_commit": base}


def share_untracked_files(project: Project, folder: Path) -> None:
    """A new worktree lacks ignored files: link dependencies and copy the local .env.

    An .env that leads out of the project stays a link: a copy would be in reach of the agent.
    One that git would take in the new worktree does not get there: a commit would publish it.
    """
    modules = Path(project.path) / "node_modules"
    if modules.is_dir() and not (folder / "node_modules").exists():
        exclude_locally(project.path, "/node_modules")
        (folder / "node_modules").symlink_to(modules)
    dotenv = Path(project.path) / ".env"
    missing = dotenv.is_file() and not (folder / ".env").exists()
    if missing and _env_ignored(project.path) and _env_kept_out(project.path, folder):
        real = dotenv.resolve()
        if real.is_relative_to(Path(project.path).resolve()):
            shutil.copy2(real, folder / ".env")
        else:
            (folder / ".env").symlink_to(real)


def _env_ignored(root: str | Path) -> bool:
    return ask(root, "check-ignore", "-q", ".env").returncode == 0


def _env_kept_out(root: str, folder: Path) -> bool:
    """Whether git ignores the .env in the new worktree too, once Banco has done what it can.

    The rule of the project may be in no commit yet, or only in another branch: the list of this
    clone holds for every worktree. A `!.env` in the commit it starts from wins over that list.
    """
    if not _env_ignored(folder):
        exclude_locally(root, "/.env")
    return _env_ignored(folder)


def remove_worktree(task: Task) -> None:
    """Remove the folder and the branch made with it, unless it holds commits.

    The copy may be on another branch by now: that one is not Banco's to delete. Or on none: what
    was committed there gets a branch first.
    """
    root = task.project.path
    if _is_users_folder(task):
        # The user's own folder and branch: only Banco's private refs go away.
        forget_checkpoints(task)
        return
    keep_commits(task)
    if Path(task.worktree).exists():
        act(root, "worktree", "remove", "--force", task.worktree, timeout=300)
    ask(root, "worktree", "prune")
    forget_checkpoints(task)
    own = OWN_BRANCH + Path(task.worktree).name
    tip = ask(root, "rev-parse", "--verify", "-q", f"refs/heads/{own}")
    if tip.stdout.strip() == task.base_commit:
        # As act, but git may refuse: another worktree may have it open.
        _start(root, "branch", "-D", own)


def _is_users_folder(task: Task) -> bool:
    """The task works in the folder of the project, which is not Banco's to close."""
    return task.in_place or Path(task.worktree).resolve() == Path(task.project.path).resolve()


def keep_commits(task: Task) -> None:
    """Give a new branch to the commits of the copy, when nothing else in the repository names them.

    The copy is on no branch after `git checkout <commit>`, or halfway through a rebase: its commits
    would go with the folder. No branch that is already there moves. It refuses when git cannot: who
    closes a task calls it before taking anything away.
    """
    root, folder = task.project.path, Path(task.worktree).resolve()
    if _is_users_folder(task) or not (folder.exists() or Path(root, ".git").exists()):
        return  # With the copy and the repository both gone there is nothing to keep.
    own = OWN_BRANCH + folder.name
    # Asked from the project, git answers also for a folder that was deleted by hand.
    copies = (
        dict(line.partition(" ")[::2] for line in block.splitlines())
        for block in git(root, "worktree", "list", "--porcelain").split("\n\n")
    )
    here = (one for one in copies if Path(one.get("worktree", "")).resolve() == folder)
    found = next(here, {})
    if "detached" not in found:
        return
    commit, names = found["HEAD"], ("refs/heads", "refs/tags", "refs/remotes")
    if git(root, "for-each-ref", "--count=1", f"--contains={commit}", *names):
        return
    try:
        act(root, "branch", "--no-track", _free(root, f"{own}-{commit[:8]}"), commit)
    except WorkbenchError as error:
        raise WorkbenchError(
            _(
                "The commits of the copy are on no branch, and git could not give them one. "
                "The task has not been deleted.\n{detail}"
            ).format(detail=error)
        ) from error


def _free(root: str, name: str) -> str:
    """The name for a new branch, with a number after it when it is taken."""
    names = itertools.chain([name], (f"{name}-{number}" for number in itertools.count(2)))
    return next(one for one in names if not git(root, "for-each-ref", f"refs/heads/{one}"))


def snapshot(task: Task, looking: bool = False) -> str:
    """Hash of the working tree, untracked files included, without touching the user's index.

    For who only looks, a file that may not be read is left out. Everywhere else it is refused: a
    point saved without it would delete it on the way back, and a review would not have seen it.
    """
    return _tree(task, looking)[0]


def _tree(task: Task, looking: bool) -> tuple[str, str]:
    """The tree of the folder, and what git warned of while it read it."""
    with tempfile.TemporaryDirectory() as folder:
        env = public_env({"GIT_INDEX_FILE": str(Path(folder) / "index")})
        git(task.worktree, "read-tree", head(task)[1], env=env)
        try:
            said = _add_all(ask, task.worktree, env)
        except Unreadable:
            if not looking:
                raise
            # It ends with an error all the same: what it could add is in the index.
            again = ("add", "-A", "--ignore-errors")
            said = ask(task.worktree, *again, env=_english(env), timeout=120).stderr
        return git(task.worktree, "write-tree", env=env).strip(), said


def _add_all(
    start: Callable[..., CompletedProcess[str]], folder: str, env: dict[str, str] | None
) -> str:
    """Git gives up when a file it has listed is gone before it reads it: then it lists again.

    `start` is `ask`, or `_start` for what the person asks for, with the hooks of the project.
    """
    for left in reversed(range(READS)):
        done = start(folder, "add", "-A", env=_english(env), timeout=120)
        try:
            _words(done, "add")
            return done.stderr
        except WorkbenchError as error:
            if unread := UNREAD.search(str(error)):
                way_out = _(
                    "Check its permissions, then try again: "
                    "a file that git does not follow can also go in .gitignore."
                )
                said = _("Cannot read {path}. {error}").format(path=unread[1], error=way_out)
                raise Unreadable(said) from error
            if not left or "No such file or directory" not in str(error):
                raise


def checkpoint(task: Task) -> str:
    """Keep the current files under a private ref and return the commit that holds them."""
    tree, said = _tree(task, looking=False)
    identity = {
        f"GIT_{role}_{field}": value
        for role in ("AUTHOR", "COMMITTER")
        for field, value in (("NAME", "Banco"), ("EMAIL", "banco@localhost"))
    }
    env = public_env(identity)
    # From the same reading as the tree: a folder opened since was left out all the same.
    closed = [LEFT_OUT + name for name in CLOSED.findall(said)]
    message = "\n".join(["checkpoint", "", *closed])
    last, _files = head(task)
    parent = ["-p", last] if last else []
    commit = git(task.worktree, "commit-tree", tree, *parent, "-m", message, env=env).strip()
    git(task.worktree, "update-ref", f"refs/banco/{task.pk}/{commit}", commit)
    return commit


def restore(task: Task, commit: str) -> None:
    """Put the files back as they were at a checkpoint. Commits and ignored files stay."""
    current = snapshot(task)
    raw = git(
        task.worktree,
        "diff",
        "--name-only",
        "--no-renames",
        "--diff-filter=D",
        "-z",
        current,
        commit,
    )
    said = git(task.worktree, "show", "-s", "--format=%B", commit).split("\n")
    closed = tuple(line.removeprefix(LEFT_OUT) for line in said if line.startswith(LEFT_OUT))
    for name in filter(None, raw.split("\0")):
        # Git did not look into that folder then: nothing says that the file is a new one.
        if not name.startswith(closed):
            Path(task.worktree, name).unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        env = public_env({"GIT_INDEX_FILE": str(Path(folder) / "index")})
        act(task.worktree, "read-tree", commit, env=env)
        act(task.worktree, "checkout-index", "-a", "-f", env=env, timeout=120)


def forget_checkpoints(task: Task) -> None:
    refs = f"refs/banco/{task.pk}/"
    listed = ask(task.project.path, "for-each-ref", "--format=delete %(refname)", refs).stdout
    if listed:
        ask(task.project.path, "update-ref", "--stdin", stdin=listed)


def remote_project(task: Task) -> tuple[str, str]:
    """Host and path of the repository on its server, or two empty strings."""
    return _project_at(task, _target(task))


def _project_at(task: Task, remote: str) -> tuple[str, str]:
    result = ask(task.worktree, "ls-remote", "--get-url", remote)
    match = re.match(
        r"(?:https?://(?:[^@/]+@)?|(?:ssh://)?git@)([^:/]+)(?::\d+)?[:/](.+?)(?:\.git)?/?$",
        result.stdout.strip(),
    )
    return ("", "") if result.returncode or not match else (match[1], match[2])


def merge_request_url(task: Task) -> str:
    """The page that opens a pull or merge request for the pushed branch."""
    host, name = remote_project(task)
    if not host:
        return ""
    base, branch = quote(task.project.base_branch, safe=""), quote(task.branch, safe="")
    if "github" in host:
        return f"https://{host}/{name}/compare/{base}...{branch}?expand=1"
    if "bitbucket" in host:
        return f"https://{host}/{name}/pull-requests/new?source={branch}&dest={base}"
    query = f"merge_request[source_branch]={branch}&merge_request[target_branch]={base}"
    return f"https://{host}/{name}/-/merge_requests/new?{query}"


def head(task: Task) -> tuple[str, str]:
    """The last commit of the branch and its files: before the first one, no commit and no files."""
    if is_unborn(task):
        return "", git(task.worktree, "hash-object", "-t", "tree", "--stdin", stdin="").strip()
    commit, tree = git(task.worktree, "rev-parse", "HEAD", "HEAD^{tree}").split()
    return commit, tree


def is_unborn(task: Task) -> bool:
    """Whether the branch waits for its first commit, as after `git switch --orphan`."""
    if ask(task.worktree, "rev-parse", "--verify", "-q", "HEAD").returncode == 0:
        return False
    return bool(_branch(task))


def _branch(task: Task) -> str:
    """The full name of the branch the folder is on, or nothing when it is on none."""
    return ask(task.worktree, "symbolic-ref", "-q", "HEAD").stdout.strip()


def _is_first(task: Task) -> bool:
    return not git(task.worktree, "log", "-1", "--format=%P").strip()


def changed_names(task: Task, tree: str) -> list[set[str]]:
    """The names of each changed file: two for one that was given another name."""
    command = "diff", "--name-status", "-z", "--find-renames", task.base_commit, tree
    fields = iter(git(task.worktree, *command, timeout=120).split("\0"))
    return [
        {next(fields), next(fields)} if status.startswith("R") else {next(fields)}
        for status in fields
        if status
    ]


def raw_diff(task: Task, tree: str, without: Iterable[str] = ()) -> str:
    return git(
        task.worktree,
        "-c",
        "core.quotepath=off",
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--find-renames",
        task.base_commit,
        tree,
        "--",
        *(f":(exclude,literal){name}" for name in without),
        timeout=120,
    )


def diff(task: Task, tree: str) -> list[dict[str, Any]]:
    return parse_diff(raw_diff(task, tree))


def content(folder: str, version: str, path: str) -> str | None:
    """A file as that commit or tree holds it, or None if there is no such file there."""
    result = ask(folder, "cat-file", "blob", f"{version}:{path}")
    return result.stdout if result.returncode == 0 else None


def original(task: Task, path: str) -> str:
    """The file as it was when the task started, or nothing if it is new."""
    return content(task.worktree, task.base_commit, path) or ""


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


def stage(task: Task, paths: list[str] | None) -> None:
    """Bring the index to what is on disk, for these files or for all of them.

    A file that a merge deleted is neither on disk nor in the index: git refuses its name.
    """
    if paths is None:
        _add_all(_start, task.worktree, None)
        return
    literal = ("--literal-pathspecs",)
    listed = git(task.worktree, *literal, "ls-files", "-zco", "--", *paths) if paths else ""
    if known := sorted({*listed.split("\0")} - {""}):
        act(task.worktree, *literal, "add", "-A", "--", *known)


def commit(
    task: Task,
    message: str,
    paths: list[str] | None = None,
    *,
    amend: bool = False,
    unfinished: bool = False,
) -> str:
    """Commit everything, or only some files, leaving the others as they are.

    An unfinished merge already has its files in the index, and git closes it from there.
    """
    options = ["--amend"] if amend else []
    if paths is None or unfinished:
        stage(task, paths)
        act(task.worktree, "commit", *options, "-F", "-", stdin=message, timeout=300)
        return head(task)[0]
    with tempfile.TemporaryDirectory() as folder:
        env = public_env({"GIT_INDEX_FILE": str(Path(folder) / "index")})
        act(task.worktree, "read-tree", head(task)[1], env=env)
        act(task.worktree, "--literal-pathspecs", "add", "-A", "--", *paths, env=env)
        act(task.worktree, "commit", *options, "-F", "-", env=env, stdin=message, timeout=300)
    act(task.worktree, "--literal-pathspecs", "reset", "-q", "--", *paths)
    return head(task)[0]


def is_pushed(task: Task) -> bool:
    """Whether the last commit is public: nobody may write it again.

    It is, on whatever branch of a remote: a branch made here begins with the commits of another.
    Git does not follow every place a push goes to, as a bare address: Banco marks its own pushes.
    """
    if _is_in(task, _mark(task)):
        return True
    return not git(task.worktree, "rev-list", "-1", "HEAD", "--not", "--remotes")


def is_merged(task: Task) -> bool:
    """Whether another branch here has the last commit too: undoing it would leave it there.

    The star is on the branch the folder is on, which the agent may have changed.
    """
    form = "--format=%(HEAD)%(refname)"
    found = git(task.worktree, "for-each-ref", form, "--contains=HEAD", "refs/heads")
    return any(not line.startswith("*") for line in found.splitlines())


def has_remote(task: Task) -> bool:
    return bool(_home(task))


def is_sent(task: Task) -> bool:
    """Whether there is nothing to push. A branch deleted on the remote can be sent again."""
    target = _target(task)
    if target not in git(task.worktree, "remote").split() and _is_in(task, _mark(task)):
        return True
    places = "@{upstream}", f"refs/remotes/{target}/{task.branch}"
    return any(_is_in(task, place) for place in places)


def _is_in(task: Task, place: str) -> bool:
    return ask(task.worktree, "merge-base", "--is-ancestor", "HEAD", place).returncode == 0


def last_sent(task: Task) -> str:
    """The last commit Banco sent from the branch of the task, or nothing."""
    return ask(task.worktree, "rev-parse", "--verify", "-q", _mark(task)).stdout.strip()


def _mark(task: Task) -> str:
    """In one word: git has no room for "a" beside "a/b"."""
    return PUSHED + quote(task.branch, safe="")


def why_not_undo(task: Task, commit: str) -> str:
    """Why `commit`, the last one, cannot be undone, or nothing. The page asks before it offers."""
    if not task.commit_sha or commit != task.commit_sha:
        return _("The last commit of the branch is not the one created by Banco.")
    if commit == task.pushed_sha or is_pushed(task):
        return _("The commit has already been pushed to the remote: undo it with a revert.")
    # In the folder of the project a branch may be a bookmark: there it is left to the user.
    if not task.in_place and is_merged(task):
        return _("The commit is in another branch too: undo it with a revert.")
    if not _branch(task) and _is_first(task):
        return _("You are not on a branch: create one before undoing its first commit.")
    return ""


def undo_commit(task: Task) -> None:
    commit = head(task)[0]
    if why := why_not_undo(task, commit):
        raise WorkbenchError(why)
    if _is_first(task):
        # Nothing comes before it: the branch waits for it again, with the same files. The branch by
        # name, never HEAD: on no branch git deletes HEAD itself, and the folder can't be read.
        act(task.worktree, "update-ref", "-d", _branch(task), commit)
    else:
        act(task.worktree, "reset", "--soft", "HEAD~1")


def push(task: Task) -> str:
    remote = _target(task)
    if not remote:
        raise WorkbenchError(_("The repository has no remote configured."))
    if task.branch.startswith("HEAD "):
        raise WorkbenchError(_("You are not on a branch: create one before pushing."))
    env = public_env({"GIT_TERMINAL_PROMPT": "0"})
    follow = [] if _followed(task) else ["-u"]
    # What is on the disk, not what a name says: a copy may be on no branch.
    place = f"HEAD:refs/heads/{task.branch}"
    act(task.worktree, "push", *follow, remote, place, env=env, timeout=180)
    git(task.worktree, "update-ref", _mark(task), "HEAD")
    return remote


def _target(task: Task) -> str:
    """The remote where this branch goes, or already is: the one answer for the whole of Banco."""
    home = _home(task)
    return home and (
        _setting(task, f"branch.{task.branch}.pushRemote")
        or _setting(task, "remote.pushDefault")
        or _followed(task)
        or home
    )


def _home(task: Task) -> str:
    """The remote of the project itself, or nothing when the repository has none."""
    remotes = git(task.worktree, "remote").split()
    return next(iter(["origin"] if "origin" in remotes else remotes), "")


def goes_to_a_fork(task: Task) -> bool:
    """Whether the branch goes to another project of the same server. Two servers are no fork.

    When the remote of the project is itself the fork, nothing tells them apart: the request is
    born in the fork.
    """
    (host, name), (home, own) = remote_project(task), _project_at(task, _home(task))
    return host == home and name != own


def _followed(task: Task) -> str:
    """The remote where this branch already lives under its own name.

    A branch born from another one follows that one: pushing there would send it to a project that
    may not be the user's.
    """
    remote = _setting(task, f"branch.{task.branch}.remote")
    same = _setting(task, f"branch.{task.branch}.merge") == f"refs/heads/{task.branch}"
    return remote if same else ""


def _setting(task: Task, name: str) -> str:
    """What the user wrote in the settings of git, or nothing."""
    return ask(task.worktree, "config", "--get", name).stdout.strip()
