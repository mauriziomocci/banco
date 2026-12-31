"""Local history: what a file was before each change, committed or not.

Banco keeps a copy whenever it overwrites or removes a file. For what an agent does there are
already the restore points, one for each turn: here they show up as versions too.
"""

import zlib
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop as noop

from workbench.errors import WorkbenchError
from workbench.models import FileVersion, Message, Task
from workbench.services import git
from workbench.services.modules import MAX_FILE_BYTES, bytes_of, own_path, read_file, safe_path
from workbench.services.shell import public_env

KEEP_DAYS, KEEP_VERSIONS = 60, 150
# Autosave writes every second: one version per minute of typing is enough.
QUIET = timedelta(minutes=1)
# What git left when it stopped. Its versions are named m and not v: whoever reads a conflict again
# goes back to the last one, and not to the conflicts of other times.
CONFLICT = noop("resolving the conflicts")


def remember(task: Task, path: str, label: str, *, always: bool = True) -> None:
    """Keep the file as it is now, before something changes it.

    The label is kept in English, and translated for who reads the history. What is written
    through a link changes the file it leads to: the version belongs to that file.
    """
    target = safe_path(task.worktree, path)
    path = str(target.relative_to(Path(task.worktree).resolve()))
    if not target.is_file() or target.stat().st_size > MAX_FILE_BYTES:
        return
    versions = FileVersion.objects.filter(project=task.project, root=task.worktree, path=path)
    last = versions.first()
    now = timezone.now()
    if last and not always and last.label == label and now - last.created_at < QUIET:
        return
    content = zlib.compress(bytes_of(target))
    if last and bytes(last.content) == content and (label != CONFLICT or last.label == CONFLICT):
        return
    FileVersion.objects.create(
        project=task.project, root=task.worktree, path=path, label=label, content=content
    )
    extra = versions.values_list("pk", flat=True)[KEEP_VERSIONS:]
    FileVersion.objects.filter(pk__in=list(extra)).delete()
    FileVersion.objects.filter(created_at__lt=now - timedelta(days=KEEP_DAYS)).delete()


def remember_itself(task: Task, path: str, label: str) -> None:
    """Before the path is removed, moved or replaced: a link takes nothing away with it."""
    if not own_path(task.worktree, path).is_symlink():
        remember(task, path, label)


def _kept_as(task: Task, path: str) -> str:
    """The name under which `remember` and git know a file: the folders are the real ones."""
    return str(own_path(task.worktree, path).relative_to(Path(task.worktree).resolve()))


def versions(task: Task, path: str) -> list[dict[str, Any]]:
    path = _kept_as(task, path)
    rows = [
        {
            "id": f"{'m' if item.label == CONFLICT else 'v'}{item.pk}",
            "date": item.created_at,
            "label": _("Before: {label}").format(label=_(item.label)),
        }
        for item in FileVersion.objects.filter(
            project=task.project, root=task.worktree, path=path
        ).defer("content")
    ]
    seen = ""
    turns = Message.objects.filter(task=task).exclude(checkpoint="").order_by("-id")[:60]
    for message in turns:
        blob = _blob(task, message.checkpoint, path)
        if blob and blob != seen:
            label = (
                _("Before: {text}").format(text=message.text.strip().splitlines()[0][:80])
                if message.text
                else ""
            )
            rows.append(
                {"id": f"c{message.checkpoint}", "date": message.created_at, "label": label}
            )
        seen = blob
    return sorted(rows, key=lambda item: item["date"], reverse=True)


def _blob(task: Task, commit: str, path: str) -> str:
    """The object that holds a file. Of a link git keeps where it leads: it is not a version."""
    command = "--literal-pathspecs", "ls-tree", "--full-tree", commit, "--", path
    mode, _kind, blob = (git.ask(task.worktree, *command).stdout.split() or ["", "", ""])[:3]
    return blob if mode.startswith("100") else ""


def deleted(task: Task) -> list[dict[str, Any]]:
    """Files that have a version but are gone, the most recent first."""
    rows: dict[str, dict[str, Any]] = {}
    kept = FileVersion.objects.filter(project=task.project, root=task.worktree).defer("content")
    for item in kept[:3000]:
        if item.path not in rows and not Path(task.worktree, item.path).exists():
            rows[item.path] = {"path": item.path, "date": item.created_at, "label": item.label}
    return list(rows.values())[:200]


def content(task: Task, path: str, version: str) -> str:
    """To be read by a person: only `raw` can go back to the disk."""
    return raw(task, path, version).decode(errors="replace")


def raw(task: Task, path: str, version: str) -> bytes:
    path = _kept_as(task, path)
    if version[:1] in {"m", "v"} and version[1:].isdigit():
        item = FileVersion.objects.filter(
            pk=int(version[1:]), project=task.project, root=task.worktree, path=path
        ).first()
        if item:
            return zlib.decompress(bytes(item.content))
    elif Message.objects.filter(task=task, checkpoint=version[1:]).exclude(checkpoint="").exists():
        if blob := _blob(task, version[1:], path):
            # With the rules of then, as git writes the file. Line ends that git itself put in
            # order when it kept the file, for example a mix of the two, do not come back.
            rules = public_env({"GIT_ATTR_SOURCE": version[1:]})
            command = "cat-file", "--filters", f"--path={path}", blob
            result = git.ask_bytes(task.worktree, *command, env=rules)
            if not result.returncode:
                return result.stdout
    raise WorkbenchError(_("This version is gone."))


def compare(task: Task, path: str, version: str) -> list[dict[str, Any]]:
    """What changed from that version to now."""
    import difflib

    from workbench.services.git import parse_diff

    old = content(task, path, version).replace("\r\n", "\n")
    place = own_path(task.worktree, path)
    exists = place.is_file() and not place.is_symlink()
    new = read_file(task.worktree, path).replace("\r\n", "\n") if exists else ""
    lines = difflib.unified_diff(old.split("\n"), new.split("\n"), "a", "b", lineterm="")
    return parse_diff("\n".join([f"diff --git a/{path} b/{path}", *list(lines)[2:]]))


def restore(task: Task, path: str, version: str) -> None:
    """Put back the file. A link that took its place is not replaced: links have no versions."""
    before = raw(task, path, version)
    target = own_path(task.worktree, path)
    if target.is_symlink():
        # Both come from the project: they must not add lines to what Banco says.
        name, leads = (" ".join(str(item).split()) for item in (path, target.readlink()))
        text = _(
            "“{path}” is now a link to “{target}”. Delete the link, then restore this version."
        ).format(path=name, target=leads)
        raise WorkbenchError(text)
    remember(task, path, noop("restoring a version"))
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(before)
