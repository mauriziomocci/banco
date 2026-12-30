"""Whose the things in Docker with the name of a task are.

The name is not enough: another Banco on this machine counts its tasks from one too. The answer
is true only when it is given: ask right before the command that needs it.

Only the tasks from before may share a name. For them, this is not covered, and both READMEs say it:
- the same folder opened by two Bancos, and containers without the label we look for;
- volumes and images that `docker compose down --rmi local` finds without a container;
- a Banco not yet updated, which asks nothing before it touches what is ours;
- another Banco that takes the name while one `docker compose up` downloads its images;
- the commands that the user or an agent writes by hand.

For every task, the Database window asks first for the port of the services that the user started
by hand with `docker compose`, whatever their folder.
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


class NotOurs(WorkbenchError):
    """Another Banco has what goes by the name of the task."""


class DockerSilent(WorkbenchError):
    """Docker did not say whose it is: silence does not make anything ours."""


def ask(task: Task, env: dict[str, str], *args: str) -> list[str]:
    try:
        answer = capture(["docker", *args], task.worktree, env=env, timeout=PATIENCE)
    except WorkbenchError as error:
        raise DockerSilent(str(error)) from error
    if answer.returncode:
        reason = answer.stderr.strip()[-1500:]
        raise DockerSilent(reason or _("Docker is installed but not running."))
    return answer.stdout.splitlines()


def _labelled(task: Task, env: dict[str, str], which: str, label: str) -> list[tuple[str, str]]:
    """The containers that a filter finds, and what a label says on each."""
    shown = "{{.ID}} {{.Label " + f'"{label}"' + "}}"
    rows = ask(task, env, "ps", "-a", "--filter", which, "--format", shown)
    return [(row.partition(" ")[0], row.partition(" ")[2]) for row in rows]


def container(task: Task, env: dict[str, str]) -> str:
    """The container of the Dockerfile, if there is one. Fails when it is not of the task.

    It has the label of its image: none, when the image is older than the label. The label comes
    from the home of Banco, which may move: a name that nobody else has is enough by itself.
    """
    name = task.docker_name
    found = _labelled(task, env, f"name=^{name}$", IMAGE_LABEL)
    identifier, owner = found[0] if found else ("", "")
    if not task.docker_mark and owner not in ("", installation()):
        taken = _("The container {name} belongs to another Banco on this machine.")
        raise NotOurs(taken.format(name=name))
    return identifier


def check_services(task: Task, env: dict[str, str]) -> None:
    """Fails when the services with the name of the task may not be its own.

    Only a name from before can be of two: the task with the same number in another Banco.
    """
    if task.docker_mark:
        return
    name, mine = task.docker_name, os.path.realpath(task.worktree)
    found = _labelled(task, env, f"label=com.docker.compose.project={name}", FOLDER_LABEL)
    others = {folder for _id, folder in found if folder and os.path.realpath(folder) != mine}
    if others:
        reason = _(
            "The services with the name {name} were started from {folder}, not from this task. "
            "Remove them from there, with “Stop all” or with docker compose down, or work in a "
            "new task: it has a name of its own."
        )
        raise NotOurs(reason.format(name=name, folder=min(others)))
