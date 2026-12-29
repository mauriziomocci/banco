"""Whose the things in Docker with the name of a task are.

The name is not enough: another Banco on this machine counts its tasks from one too.
"""

import os

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.shell import IMAGE_LABEL, capture, installation

# Seconds to wait for Docker to answer. Removing what a deleted task has there may take twice.
PATIENCE = 60
# Compose writes on every container the folder it was started from.
FOLDER_LABEL = "com.docker.compose.project.working_dir"


def ask(task: Task, env: dict[str, str], *args: str) -> list[str]:
    """Fails when Docker does not answer: silence does not make anything ours."""
    answer = capture(["docker", *args], task.worktree, env=env, timeout=PATIENCE)
    if answer.returncode:
        reason = answer.stderr.strip()[-1500:]
        raise WorkbenchError(reason or _("Docker is installed but not running."))
    return answer.stdout.splitlines()


def _labelled(task: Task, env: dict[str, str], which: str, label: str) -> list[tuple[str, str]]:
    """The containers that a filter finds, and what a label says on each."""
    shown = "{{.ID}} {{.Label " + f'"{label}"' + "}}"
    rows = ask(task, env, "ps", "-a", "--filter", which, "--format", shown)
    return [(row.partition(" ")[0], row.partition(" ")[2]) for row in rows]


def container(task: Task, env: dict[str, str]) -> tuple[str, str]:
    """The container of the Dockerfile, if there is one, or why it is not of the task.

    It has the label of its image: none, when the image is older than the label. The label comes
    from the home of Banco, which may move: a name that nobody else has is enough by itself.
    """
    name = task.docker_name
    for identifier, owner in _labelled(task, env, f"name=^{name}$", IMAGE_LABEL):
        if task.docker_mark or owner in ("", installation()):
            return identifier, ""
        taken = _("The container {name} belongs to another Banco on this machine.")
        return "", taken.format(name=name)
    return "", ""


def stranger(task: Task, env: dict[str, str]) -> str:
    """Why the services with the name of the task may not be its own, or nothing.

    Only a name from before can be of two: the task with the same number in another Banco.
    """
    if task.docker_mark:
        return ""
    name, mine = task.docker_name, os.path.realpath(task.worktree)
    project = f"label=com.docker.compose.project={name}"
    try:
        found = _labelled(task, env, project, FOLDER_LABEL)
    except WorkbenchError as error:
        return str(error)
    others = {folder for _id, folder in found if folder and os.path.realpath(folder) != mine}
    if not others:
        return ""
    return _(
        "The services with the name {name} were started from {folder}, not from this task. "
        "Stop them from there, or work in a new task: it has a name of its own."
    ).format(name=name, folder=min(others))
