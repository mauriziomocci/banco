"""Everyday git on the project's own folder: branches, sync, merge, stash, history and blame."""

import re
import shlex
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as lazy
from django.utils.translation import gettext_noop as noop

from workbench.errors import WorkbenchError
from workbench.models import Project, Provider, Task
from workbench.services import git as core
from workbench.services import history
from workbench.services.modules import inside_git, own_path, safe_path
from workbench.services.shell import public_env

FIELD, RECORD = "\x1f", "\x1e"
SHA = re.compile(r"[0-9a-f]{7,64}")
# How git calls a side of a conflict that no operation explains: the branch, or a stash.
SIDES = {b"HEAD", b"Updated upstream", b"Stashed changes"}
OPERATIONS = {
    "MERGE_HEAD": "merge",
    "rebase-merge": "rebase",
    "rebase-apply": "rebase",
    "CHERRY_PICK_HEAD": "cherry-pick",
    "REVERT_HEAD": "revert",
}
DIRTY = lazy(
    "You have uncommitted changes: commit them or put them aside with Stash, then try again"
)
NOTHING = lazy("What this commit changes is already here: there is nothing to bring")
HINTS = (
    (
        "would be overwritten",
        lazy(
            "You have uncommitted changes to files that would change: commit them or put them "
            "aside with Stash, then try again"
        ),
    ),
    ("commit or stash", DIRTY),
    ("unstaged changes", DIRTY),
    (
        "Not possible to fast-forward",
        lazy("The local and remote branches have both moved on"),
    ),
    (
        "already used by worktree",
        lazy("This branch is already open in a task or in another worktree"),
    ),
    ("already checked out", lazy("This branch is already open in a task or in another worktree")),
    ("cherry-pick is now empty", NOTHING),
    ("not fully merged", lazy("The branch has commits that are not in the current one")),
    ("Could not read from remote", lazy("The remote is not responding or rejects the credentials")),
    (
        "could not read Username",
        lazy("The remote asks for credentials: run a pull from the Terminal once"),
    ),
)


# What git says of a commit that changes nothing. A hook may write it too: only `_bring` reads it.
EMPTY = (
    "cherry-pick is now empty",
    "nothing to commit",
    "nothing added to commit",
    "no changes added to commit",
)


def run(task: Task, *args: str, timeout: float = 60) -> str:
    """Run git without ever waiting for a password or an editor."""
    env = public_env({"GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true"})
    try:
        return core.act(task.worktree, *args, env=env, timeout=timeout)
    except WorkbenchError as error:
        text = str(error)
        hint = next((message for needle, message in HINTS if needle in text), "")
        raise WorkbenchError(f"{hint}.\n{text}" if hint else text) from error


# --- the project's own folder ------------------------------------------------------------
def open_folder(project: Project) -> Task:
    """The session that works directly in the project folder, on whatever branch it is on."""
    if task := project.tasks.filter(in_place=True).first():
        return task
    provider = Provider.objects.order_by("-is_default", "pk").first()
    if not provider:
        raise WorkbenchError(_("Add a model connection first."))
    root, branch = core.inspect_repository(project.path)
    return Task.objects.create(
        project=project,
        provider=provider,
        title="Project folder",
        in_place=True,
        worktree=root,
        branch=branch,
        base_commit=core.git(root, "rev-parse", "HEAD").strip(),
    )


FOLLOWED = ("branch", "base_commit", "commit_sha", "pushed_sha")


def sync(task: Task) -> None:
    """Follow the branch the folder is on, and in the user's one the commit: both change outside.

    In the copy of a task the commit it started from stays. On no branch, as halfway through a
    rebase, it keeps the last one.
    """
    if not Path(task.worktree).is_dir():
        return
    head = core.ask(task.worktree, "rev-parse", "HEAD")
    if head.returncode and not core.is_unborn(task):
        return
    # Before the first commit every file is new: the branch starts from no files.
    commit = core.head(task)[1] if head.returncode else head.stdout.strip()
    name = core.ask(task.worktree, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    before = {field: getattr(task, field) for field in FOLLOWED}
    if task.in_place:
        task.branch, task.base_commit = name or f"HEAD {commit[:8]}", commit
    else:
        task.branch = name or task.branch
    if task.branch != before["branch"]:
        # What was sent belongs to the branch: one that is taken again was sent already.
        task.pushed_sha = core.last_sent(task)
        task.commit_sha = "" if task.in_place else task.commit_sha
    now = {field: getattr(task, field) for field in FOLLOWED}
    # Only what changed: a commit made since the task was read has written the rest.
    if changed := {field: value for field, value in now.items() if value != before[field]}:
        Task.objects.filter(pk=task.pk).update(**changed)


def _git_folder(task: Task) -> Path:
    return Path(task.worktree, core.git(task.worktree, "rev-parse", "--git-dir").strip())


def _halfway(task: Task) -> list[str]:
    """What waits to be finished: a cherry-pick may wait inside a rebase."""
    folder = _git_folder(task)
    return [name for file, name in OPERATIONS.items() if (folder / file).exists()]


def operation(task: Task) -> str:
    """The merge, rebase, cherry-pick or revert left halfway, if any."""
    return next(iter(_halfway(task)), "")


def prepared_message(task: Task) -> str:
    """The message git has ready for the operation under way, without its notes."""
    file = _git_folder(task) / "MERGE_MSG"
    if not operation(task) or not file.is_file():
        return ""
    text = file.read_text(errors="replace")
    return core.git(task.worktree, "stripspace", "--strip-comments", stdin=text).strip()


def _propose_message(task: Task, before: str) -> None:
    """Propose the message of git where there is none, and take it back once it is of no use."""
    if task.commit_message not in ("", before):
        return
    if (message := prepared_message(task)) != task.commit_message:
        task.commit_message = message
        task.save(update_fields=["commit_message", "updated_at"])


def conflicts(task: Task) -> list[str]:
    """The files still to correct or to choose, added to git or not."""
    left, waiting = _unresolved(task)
    return sorted(left + waiting)


def brought(task: Task) -> list[str]:
    """The files of the operation under way: in conflict, or already in the index.

    Whoever corrects one of them does it for the merge, the rebase, the cherry-pick or the
    revert. Other changes in the folder are not part of it.
    """
    raw = core.git(task.worktree, "diff", "--cached", "--name-only", "--no-renames", "-z", "HEAD")
    # A file still in conflict is listed too.
    return sorted(filter(None, raw.split("\0")))


def commit(task: Task, message: str, paths: list[str] | None, *, amend: bool) -> str:
    """Commit in the folder of the project: every file, or only the chosen ones.

    An operation under way is closed with what it brought, chosen or not.
    """
    refuse_markers(task)
    if operation(task):
        chosen = None if paths is None else sorted({*paths, *brought(task)})
        return core.commit(task, message, chosen, unfinished=True)
    if paths == []:
        raise WorkbenchError(_("Select at least one file."))
    if amend and core.is_pushed(task):
        raise WorkbenchError(
            _(
                "The last commit has already been pushed to a remote. "
                "To make a new one, untick “Amend last commit”."
            )
        )
    return core.commit(task, message, paths, amend=amend)


def upstream(task: Task) -> dict[str, Any]:
    """How far the branch is from its remote. On no branch, how many commits are only here.

    So `ahead` has two meanings, and `upstream` says which: true, the commits the remote lacks;
    false, the ones that no branch, remote or tag has, and none on a branch that follows nothing.
    What the page sends to a remote is counted only with `upstream`; the question before leaving
    reads it only on no branch.
    """
    if task.branch.startswith("HEAD "):
        only = ("--not", "--branches", "--remotes", "--tags")
        count = core.git(task.worktree, "rev-list", "--count", "HEAD", *only)
        return {"upstream": False, "ahead": int(count), "behind": 0}
    sides = "--left-right", "--count", "HEAD...@{upstream}"
    counts = core.ask(task.worktree, "rev-list", *sides)
    if counts.returncode:
        return {"upstream": False, "ahead": 0, "behind": 0}
    ahead, behind = map(int, counts.stdout.split())
    return {"upstream": True, "ahead": ahead, "behind": behind}


def state(task: Task) -> dict[str, Any]:
    return {
        "operation": operation(task),
        "conflicts": conflicts(task),
        "remote": core.has_remote(task),
        **upstream(task),
    }


# --- branches --------------------------------------------------------------------------------
def branches(task: Task) -> dict[str, Any]:
    form = FIELD.join(
        [
            "%(refname)",
            "%(upstream:short)",
            "%(upstream:track,nobracket)",
            "%(committerdate:iso-strict)",
        ]
    )
    raw = core.git(
        task.worktree,
        "for-each-ref",
        "--sort=-committerdate",
        f"--format={form}",
        "refs/heads",
        "refs/remotes",
    )
    local, remote = [], []
    for line in filter(None, raw.split("\n")):
        ref, follows, track, date = line.split(FIELD)
        item = {"upstream": follows, "track": track, "date": date}
        if ref.startswith("refs/heads/"):
            local.append(item | {"name": ref.removeprefix("refs/heads/")})
        elif not ref.endswith("/HEAD"):
            remote.append(item | {"name": ref.removeprefix("refs/remotes/")})
    # Remote after remote, each with its newest branch first. The name of one may hold a slash.
    places = sorted(core.git(task.worktree, "remote").split(), key=len, reverse=True)
    remote.sort(key=lambda item: next((p for p in places if item["name"].startswith(f"{p}/")), ""))
    stashes = []
    listed = core.git(task.worktree, "stash", "list", f"--format=%gd{FIELD}%gs{FIELD}%cI")
    for line in filter(None, listed.split("\n")):
        ref, text, date = line.split(FIELD)
        stashes.append({"ref": ref, "text": text, "date": date})
    return {"current": task.branch, "local": local, "remote": remote, "stashes": stashes}


def valid_name(task: Task, name: str) -> str:
    check = core.ask(task.worktree, "check-ref-format", "--branch", name)
    if not name or name.startswith("-") or check.returncode:
        raise WorkbenchError(_("The branch name is not valid."))
    return name


def valid_revision(task: Task, name: str) -> str:
    """A branch or a commit that exists, never an option."""
    if name.startswith("-") or not name.strip():
        raise WorkbenchError(_("Invalid branch or commit."))
    found = core.ask(task.worktree, "rev-parse", "--verify", "-q", f"{name}^{{commit}}")
    if found.returncode:
        raise WorkbenchError(_("{name} does not exist in this repository.").format(name=name))
    return name


def _brings(task: Task, action: str, data: dict[str, Any]) -> str:
    """The commit that an operation takes the files of. Nothing for one that brings no file."""
    name = str(data.get("name", "")).strip()
    match action:
        case "switch":
            return _local_name(task, name) or name
        case "merge" | "rebase" | "cherry-pick" | "unstash":
            return name
        case "revert":
            return f"{name}^"
        case "create":
            return str(data.get("base", "")).strip()
        case "pull":
            return "FETCH_HEAD"
        case "continue" | "abort" | "stash":
            # A rebase keeps aside where the branch was: it goes back there, or takes what is left.
            started = (_git_folder(task) / name / "orig-head" for name in OPERATIONS)
            return next((file.read_text().strip() for file in started if file.is_file()), "HEAD")
    return ""


def _keep_ignored(task: Task, revision: str, *, replayed: bool) -> None:
    """Git writes over the files that it ignores without a word: the local history has them first.

    A rebase also writes again, one by one, the commits of the branch (`replayed`): they may bring
    files that the last one no longer has. A submodule brings no file: git leaves its folder there.
    """
    known = ["rev-parse", "-q", "--verify", "--end-of-options", f"{revision}^{{commit}}"]
    if not revision or core.ask(task.worktree, *known).returncode:
        return
    rows = core.git(task.worktree, "ls-tree", "-r", "-z", revision).split("\0")
    brought = {row.partition("\t")[2] for row in rows if not row.startswith("160000 ")}
    if replayed:
        own = "--format=", "--name-only", "--no-renames", "--relative", "--ignore-submodules", "-z"
        brought |= set(core.git(task.worktree, "log", *own, f"{revision}...HEAD").split("\0"))
    tracked = set(core.git(task.worktree, "ls-files", "-z").split("\0"))
    root = Path(task.worktree).resolve()
    for name in sorted(brought - tracked - {""}):
        for file in _in_the_way(root, root / name):
            path = str(file.relative_to(root))
            if path not in tracked:
                history.remember(task, path, noop("a git operation"))


def _in_the_way(root: Path, target: Path) -> list[Path]:
    """What goes away to make room: a file, the whole folder that has its name, or a file that
    has the name of one of its folders. Of a link only the link is lost."""
    if target.is_dir():
        found = [file for file in target.rglob("*") if not inside_git(file.relative_to(root))]
    else:
        found = [target, *(folder for folder in target.parents if folder != root)]
    return [file for file in found if file.is_file() and file.resolve() == file]


def _local_name(task: Task, name: str) -> str:
    """The local branch for a name, that may be the one of its copy on a remote."""
    for local in (name, name.partition("/")[2]):
        known = "show-ref", "--verify", "-q", f"refs/heads/{local}"
        if local and core.ask(task.worktree, *known).returncode == 0:
            return local
    return ""


def _follows(task: Task, local: str) -> str:
    """The branch of the remote that a local one is the copy of, or nothing."""
    form = "--format=%(upstream:short)"
    return core.git(task.worktree, "for-each-ref", form, f"refs/heads/{local}").strip()


def switch(task: Task, name: str) -> None:
    """Go to a local branch, or to the local copy of a remote one, which may have to be made.

    Another branch with the name of the copy is not the copy: going there would be a mistake.
    """
    valid_revision(task, name)
    local = _local_name(task, name)
    if not local:
        run(task, "switch", "--track", name, timeout=180)
        return
    follows = "" if local == name else _follows(task, local)
    if name in (local, follows):
        run(task, "switch", local, timeout=180)
        return
    if follows:
        said = _(
            "There is already a branch {copy}, which follows {other} and not {name}. "
            "Nothing has changed. To work on {name}, create a branch with another name."
        )
    else:
        said = _(
            "There is already a branch {copy}, which does not follow {name}. "
            "Nothing has changed. To work on {name}, create a branch with another name."
        )
    raise WorkbenchError(said.format(copy=local, other=follows, name=name))


def _interruptible(task: Task, *args: str) -> None:
    """Run a command that may stop on conflicts: then the page shows them, it is no error."""
    try:
        run(task, *args, timeout=300)
    except WorkbenchError:
        still, _added = _stages(task)
        if not still:
            raise
        # The two versions can be read again after somebody has resolved the conflict.
        for path in still:
            history.remember_itself(task, path, history.CONFLICT)


def _bring(task: Task, action: str, *args: str) -> None:
    """Start a cherry-pick or a revert, or go on with one.

    Git may stop halfway on a commit that changes nothing, and there is no going on: it is left
    out. Never one with something prepared: a hook may refuse it with the same words as git.
    """
    try:
        _interruptible(task, action, *args)
    except WorkbenchError as error:
        prepared = core.ask(task.worktree, "diff", "--cached", "--quiet").returncode
        if prepared or not any(words in str(error) for words in EMPTY):
            raise
        # Of several, the next ones wait in a list. A commit asked for now is not one of them.
        going_on = args[0] in ("--continue", "--skip")
        listed = (_git_folder(task) / "sequencer").exists()
        if going_on if listed else action in _halfway(task):
            _bring(task, action, "--skip")
        raise WorkbenchError(f"{NOTHING}.") from error


def _resume(task: Task) -> None:
    refuse_markers(task)
    current = operation(task)
    if not current:
        raise WorkbenchError(_("There is nothing to continue."))
    core.stage(task, brought(task))
    if current == "merge":
        # Without an editor git would keep its own notes on the conflicts in the message.
        run(task, "commit", "--no-edit", "--cleanup=strip", timeout=300)
    elif current == "rebase":
        # Git itself leaves out a commit that has become empty.
        _interruptible(task, "rebase", "--continue")
    else:
        _bring(task, current, "--continue")


def refuse_markers(task: Task) -> None:
    """Committing a file with conflict markers inside is never what one wants.

    Nor is dropping one of two versions without a word.
    """
    left, waiting = _unresolved(task)
    if left:
        raise WorkbenchError(_("There are still conflicts to resolve in: ") + ", ".join(left))
    if waiting:
        names = shlex.join(waiting)
        raise WorkbenchError(
            _(
                "git left only one version of these files: {files}. If that is fine, or "
                "after fixing it, type “git add -- {names}” in the terminal. If the file "
                "is no longer needed, delete it."
            ).format(files=", ".join(waiting), names=names)
        )


def _unresolved(task: Task) -> tuple[list[str], list[str]]:
    """The files with conflict markers, and the ones where nobody has chosen yet.

    Where git cannot write markers, it leaves one version in the folder and the user has to choose.
    """
    # A file added to git may still have its markers: an agent adds too early, an undo brings them.
    still, added = _stages(task)
    # Git keeps these records after the commit too, when the same signs may be text.
    over = not operation(task)
    left = [path for path, stages in added.items() if _has_markers(task, path, stages, over)]
    waiting = []
    for path, stages in still.items():
        file = Path(task.worktree, path)
        if _has_markers(task, path, stages):
            left.append(path)
        elif (file.exists() or file.is_symlink()) and _untouched(task, path, stages):
            waiting.append(path)
    return left, waiting


def _has_markers(task: Task, path: str, stages: dict[str, str], over: bool = False) -> bool:
    """Whether git wrote markers in the file: one that was in a version already is its text.

    With the operation `over`, or never there as after `merge --squash`, one line alone may be text
    too: it takes both sides of a conflict, or a name that git gives. So after `merge --squash` a
    line that names a branch, left alone, is committed: git keeps no record that tells it from text.
    """
    file = Path(task.worktree, path)
    found = _markers(file.read_bytes()) if file.is_file() else set()
    for blob in stages.values() if found else ():
        found -= _markers(core.git(task.worktree, "cat-file", "blob", blob).encode())
    if over and len({line[:1] for line in found}) < 2:
        return any(line.partition(b" ")[2] in SIDES for line in found)
    return bool(found)


def _markers(content: bytes) -> set[bytes]:
    return {line.strip() for line in re.findall(rb"^(?:<{7,}|>{7,}) .*", content, re.MULTILINE)}


def _stages(task: Task) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """The versions of each file in conflict: 1 is the common one, 2 and 3 are the two sides.

    First the files still in conflict, then the ones closed with `git add`. Git is asked once:
    between two questions somebody may add a file, and it would be in neither answer.
    """
    still: dict[str, dict[str, str]] = {}
    added: dict[str, dict[str, str]] = {}
    for row in core.git(task.worktree, "ls-files", "-t", "-u", "--resolve-undo", "-z").split("\0"):
        if row:
            meta, path = row.split("\t", 1)
            tag, _, blob, stage = meta.split()
            (added if tag == "U" else still).setdefault(path, {})[stage] = blob
    return still, added


def _untouched(task: Task, path: str, stages: dict[str, str]) -> bool:
    """Git could not merge this file, and what it left there is still as it was."""
    file = Path(task.worktree, path)
    if file.is_dir() or file.is_symlink():
        return True  # A submodule or a link: only the user knows where it should point.
    ours, theirs = stages.get("2"), stages.get("3")
    if ours and theirs and _mergeable(task, path, ours, theirs):
        return False
    return core.git(task.worktree, "hash-object", "--", path).strip() in {ours, theirs}


def _mergeable(task: Task, path: str, ours: str, theirs: str) -> bool:
    """Whether git writes markers in this file: not in a binary, nor where it was told not to."""
    if core.git(task.worktree, "diff", "--numstat", ours, theirs).startswith("-"):
        return False
    rule = core.git(task.worktree, "check-attr", "-z", "merge", "--", path).split("\0")[2]
    return rule not in {"unset", "binary"}


def rollback(task: Task, path: str) -> None:
    """Throw away the uncommitted changes of one file."""
    target = own_path(task.worktree, path)
    history.remember_itself(task, path, noop("undone changes"))
    known = core.ask(task.worktree, "cat-file", "-e", f"HEAD:{path}")
    literal = ("--literal-pathspecs",)
    if known.returncode == 0:
        run(task, *literal, "checkout", "HEAD", "--", path)
    else:
        run(task, *literal, "rm", "-q", "--cached", "--ignore-unmatch", "--", path)
        target.unlink(missing_ok=True)


def act(task: Task, action: str, data: dict[str, Any]) -> None:
    before = prepared_message(task)
    if action == "pull":
        run(task, "fetch", timeout=180)  # What comes has to be here, to say which files it brings.
    replayed = "rebase" in (action, data.get("mode"), operation(task))
    _keep_ignored(task, _brings(task, action, data), replayed=replayed)
    try:
        _perform(task, action, data)
    finally:
        _propose_message(task, before)


def _abort(task: Task) -> None:
    if not (current := operation(task)):
        raise WorkbenchError(_("There is nothing to abort."))
    still, added = _stages(task)
    for path in still | added:
        history.remember_itself(task, path, noop("giving up the operation"))
    run(task, current, "--abort", timeout=180)


def _setting(task: Task, name: str, *options: str, unset: str = "") -> str:
    """A setting of git; `unset` when nobody has written it."""
    return run(task, "config", *options, f"--default={unset}", "--get", name).strip()


def _asked_of_the_merge(task: Task) -> list[str]:
    """The option that `git pull` hands to its merge for `pull.ff`.

    Written nowhere: none, and `merge.ff` decides. `only` gives way to a mode that was picked.
    """
    written = _setting(task, "pull.ff", unset="unset")
    if written == "unset":
        return []
    if written == "only":
        return ["--ff"]
    # Git reads the other spellings, and refuses here what its pull would refuse.
    return ["--ff" if _setting(task, "pull.ff", "--type=bool") == "true" else "--no-ff"]


def _take(task: Task, mode: str) -> None:
    """The second half of a pull: `act` has fetched, and only what it has looked at comes in.

    That is FETCH_HEAD. A rebase is given the tracking branch instead, where there is one.
    `git pull` follows two settings that merge and rebase alone do not: they are followed here.
    """
    heads = (_git_folder(task) / "FETCH_HEAD").read_text(errors="replace").splitlines()
    if all("\tnot-for-merge\t" in line for line in heads):
        # Nothing came for this branch: `git pull` is the one that says why.
        run(task, "pull", "--ff-only", timeout=300)
        return
    if mode == "rebase":
        # Given no name, git reads in the past of the tracking branch what was taken away
        # upstream, and leaves it out. FETCH_HEAD has no past: only where there is no such branch.
        tracked = core.ask(task.worktree, "rev-parse", "-q", "--verify", "@{upstream}")
        _interruptible(task, "rebase", *([] if tracked.returncode == 0 else ["FETCH_HEAD"]))
    else:
        flags = ["--ff-only"]
        if mode == "merge":
            flags = ["--no-edit", *_asked_of_the_merge(task)]
        _interruptible(task, "merge", *flags, "FETCH_HEAD")
    # A pull stopped by a conflict leaves the submodules as they are.
    if _setting(task, "submodule.recurse", "--type=bool") == "true" and not operation(task):
        how = "--rebase" if mode == "rebase" else "--checkout"
        run(task, "submodule", "update", "--recursive", how, timeout=300)


def _perform(task: Task, action: str, data: dict[str, Any]) -> None:
    name = str(data.get("name", "")).strip()
    match action:
        case "switch":
            switch(task, name)
        case "create":
            base = str(data.get("base", "")).strip()
            start = [valid_revision(task, base)] if base else []
            run(task, "switch", "--no-track", "-c", valid_name(task, name), *start, timeout=180)
        case "delete":
            force = "-D" if data.get("force") is True else "-d"
            run(task, "branch", force, valid_name(task, name))
        case "fetch":
            run(task, "fetch", "--all", "--prune", timeout=180)
        case "pull":
            _take(task, str(data.get("mode", "")))
        case "merge":
            _interruptible(task, "merge", "--no-edit", valid_revision(task, name))
        case "rebase":
            _interruptible(task, "rebase", valid_revision(task, name))
        case "cherry-pick":
            _bring(task, "cherry-pick", valid_revision(task, name))
        case "revert":
            _bring(task, "revert", "--no-edit", valid_revision(task, name))
        case "continue":
            _resume(task)
        case "abort":
            _abort(task)
        case "stash":
            run(task, "stash", "push", "-u", "-m", name or "Banco", timeout=180)
        case "unstash" | "drop":
            if not re.fullmatch(r"stash@\{\d+\}", name):
                raise WorkbenchError(_("Invalid stash."))
            if action == "drop":
                run(task, "stash", "drop", name)
            else:
                _interruptible(task, "stash", "pop", name)
        case "rollback":
            for path in data.get("paths", []):
                rollback(task, str(path))
        case _:
            raise WorkbenchError(_("Unknown git operation."))


# --- history -----------------------------------------------------------------------------------
def log(
    task: Task, *, ref: str = "", path: str = "", text: str = "", skip: int = 0, limit: int = 100
) -> list[dict[str, Any]]:
    # Not %s: without a blank line under it, git joins the subject and the body.
    form = FIELD.join(["%H", "%P", "%an", "%aI", "%D", "%B"]) + RECORD
    args = ["log", f"-n{limit}", f"--skip={skip}", f"--format={form}", "--date-order"]
    args.append("--decorate=full")
    if commit := _by_hash(task, text):
        args.append("--no-walk")
        ref = commit
    elif text:
        args += ["-i", "-F", f"--grep={text}"]
    if ref == "*":
        args += ["--branches", "--remotes", "--tags", *([] if core.is_unborn(task) else ["HEAD"])]
    elif ref:
        args.append(valid_revision(task, ref))
    elif core.is_unborn(task):
        return []
    if ref.startswith("stash@{"):
        # Its commit alone: what comes after it is the history of the branch.
        args.append("--no-walk")
    if path:
        safe_path(task.worktree, path)
        args.append("--follow")
    # Always: a branch may have the name of a folder.
    args += ["--", path] if path else ["--"]
    rows = []
    for record in core.git(task.worktree, *args, timeout=120).split(RECORD):
        if not record.strip():
            continue
        sha, parents, author, date, refs, message = record.strip("\n").split(FIELD, 5)
        rows.append(
            {
                "sha": sha,
                "merge": " " in parents,
                "parents": parents.split(),
                "author": author,
                "date": date,
                "refs": _names(refs),
                "subject": message.partition("\n")[0],
            }
        )
    return rows


def _names(refs: str) -> list[str]:
    """What a commit is called: the branches here come before those of the remotes.

    git says the remote ones first, and a row of the history has room for one name.
    """
    names = [item.removeprefix("HEAD -> ") for item in refs.split(", ") if item]
    names.sort(key=lambda name: name.startswith("refs/remotes/"))
    return [re.sub(r"^(tag: )?refs/(?:heads|remotes|tags)/", r"\1", name) for name in names]


def _by_hash(task: Task, text: str) -> str:
    """The commit whose hash starts like this, from the seven characters git writes.

    A shorter one may be a year or a ticket.
    """
    if not re.fullmatch(r"[0-9a-f]{7,}", text, re.IGNORECASE):
        return ""
    name = f"{text}^{{commit}}"
    found = core.ask(task.worktree, "rev-parse", "--verify", "-q", name).stdout.strip()
    # A branch may have such a name too.
    return found if found.startswith(text.lower()) else ""


def _new_files(task: Task, sha: str) -> list[str]:
    """The commit where git keeps the new files of a stash, when this is one that has them."""
    for line in core.git(task.worktree, "stash", "list", "--format=%H %P").splitlines():
        commit, *parents = line.split()
        if commit.startswith(sha):
            return parents[2:]
    return []


def show(task: Task, sha: str) -> dict[str, Any]:
    """Message and changes of a commit. For a merge, what it brought to the first parent.

    For a stash, its new files too.
    """
    if not SHA.fullmatch(sha):
        raise WorkbenchError(_("Invalid commit."))
    message = core.git(task.worktree, "show", "-s", "--format=%B", sha)
    options = ("--format=", "--no-color", "--no-ext-diff", "-M", "-m", "--first-parent")
    commits = [sha, *_new_files(task, sha)]
    command = ("-c", "core.quotepath=off", "show", *options, *commits)
    raw = core.git(task.worktree, *command, timeout=120)
    return {"message": message.strip(), "files": core.parse_diff(raw)}


def blame(task: Task, path: str) -> list[dict[str, str]]:
    """Author, date and commit of every line. Lines not committed yet have no commit."""
    safe_path(task.worktree, path)
    raw = core.git(task.worktree, "blame", "--line-porcelain", "--", path, timeout=120)
    rows: list[dict[str, str]] = []
    current: dict[str, str] = {}
    for line in raw.split("\n"):
        if line.startswith("\t"):
            fresh = set(current["sha"]) == {"0"}
            rows.append({"sha": "", "author": "", "time": "", "summary": ""} if fresh else current)
            current = {}
        elif not current:
            current = {"sha": line.split(" ", 1)[0]} if line else {}
        elif line.startswith("author "):
            current["author"] = line[7:]
        elif line.startswith("author-time "):
            current["time"] = line[12:]
        elif line.startswith("summary "):
            current["summary"] = line[8:]
    return rows
