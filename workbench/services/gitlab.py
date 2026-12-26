"""Merge requests on GitLab, opened from Banco."""

from typing import Any
from urllib.parse import quote, urlsplit

from django.utils import translation
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Integration, Task
from workbench.services import evidence, git, integrations
from workbench.services.runtime import hub


def connection(task: Task) -> tuple[Integration, str]:
    """The saved connection, only if this repository lives on that very server."""
    item = integrations.shared(Integration.Kind.GITLAB)
    if item is None:
        raise WorkbenchError(_("GitLab is not connected: add it from the integrations."))
    host, name = git.remote_project(task)
    if not host or host != urlsplit(item.url).hostname:
        raise WorkbenchError(
            _("This repository is not hosted on {host}.").format(host=urlsplit(item.url).hostname)
        )
    return item, quote(name, safe="")


def available(task: Task) -> bool:
    try:
        connection(task)
    except WorkbenchError:
        return False
    return True


def draft(task: Task) -> dict[str, Any]:
    """Title and description, taken from the commits and the evidence."""
    # The whole text: the subject line of git would swallow a CHANGE line right below it.
    raw = git.git(task.worktree, "log", "--reverse", "--format=%B%x00", f"{task.base_commit}..HEAD")
    commits = [text.strip().partition("\n") for text in raw.split("\0") if text.strip()]
    subjects = [subject for subject, _, _ in commits]
    single = len(commits) == 1
    parts = [commits[0][2].strip() if single else "\n".join(f"- {line}" for line in subjects)]
    if task.ticket:
        parts.append(f"Ticket: [{task.ticket['key']}]({task.ticket['url']})")
    with translation.override("en"):  # like the commits it comes from
        proof = evidence.summary(task)
    if proof:
        parts.append(f"Evidence:\n{proof}")
    title = subjects[0] if single else task.title
    text = "\n\n".join(filter(None, parts))
    return {"title": title, "description": text, "target": task.project.base_branch}


def open_request(task: Task, data: dict[str, Any]) -> str:
    item, name = connection(task)
    if not task.pushed_sha or task.pushed_sha != git.head(task)[0]:
        raise WorkbenchError(_("First push the branch with Push."))
    if not str(data.get("title", "")).strip():
        raise WorkbenchError(_("Enter the merge request title."))
    body = {
        "source_branch": task.branch,
        "target_branch": str(data.get("target") or task.project.base_branch),
        "title": str(data["title"]).strip(),
        "description": str(data.get("description", "")),
        "remove_source_branch": True,
    }
    created = integrations.call(item, "POST", f"/api/v4/projects/{name}/merge_requests", json=body)
    task.request_url = created["web_url"]
    task.save(update_fields=["request_url", "updated_at"])
    hub.task_changed(task.pk)
    return task.request_url
