"""Docker and Docker Compose, isolated per task by project name."""

import asyncio
import json
import logging
import os
import shutil
from collections import deque
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.interpreters import compose_command, compose_file
from workbench.services.runtime import hub, runtime
from workbench.services.shell import capture, image_label, project_env, stream

logger = logging.getLogger(__name__)
SERVICE_ACTIONS = {"start", "stop", "restart"}
# Seconds a Docker that does not answer may hold up the deletion of a task.
PATIENCE = 60
# Compose writes on every container the folder it was started from.
FOLDER_LABEL = "com.docker.compose.project.working_dir"


class Containers:
    """Long commands run in the background and stream to a per-task log."""

    def __init__(self) -> None:
        self._logs: dict[int, deque[str]] = {}
        self._jobs: dict[int, asyncio.Task[None]] = {}
        self._labels: dict[int, str] = {}

    @staticmethod
    def modes(task: Task) -> dict[str, Any]:
        root = Path(task.worktree)
        return {
            "compose": compose_file(task.worktree),
            "dockerfile": (root / "Dockerfile").is_file(),
        }

    def view(self, task: Task) -> dict[str, Any]:
        view = self.modes(task) | {
            "available": True,
            "error": "",
            "services": [],
            "container": None,
            "log": "".join(self._logs.get(task.pk, [])),
            "running": self._labels.get(task.pk, ""),
        }
        if not shutil.which("docker"):
            return view | {"available": False, "error": _("Docker is not installed.")}
        env = project_env(task.project.path)
        ping = capture(
            ["docker", "version", "--format", "{{.Server.Version}}"], task.worktree, env=env
        )
        if ping.returncode:
            return view | {"available": False, "error": _("Docker is installed but not running.")}
        if view["compose"]:
            view["services"], view["error"] = self._services(task, env)
        if view["dockerfile"]:
            found = self._inspect(task.docker_name, task, env)
            view["container"] = found
        return view

    def _services(self, task: Task, env: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
        base = compose_command(task)
        names = capture([*base, "config", "--services"], task.worktree, env=env)
        if names.returncode:
            return [], names.stderr.strip()[-1500:]
        listed = capture([*base, "ps", "-a", "--format", "json"], task.worktree, env=env).stdout
        rows = [json.loads(line) for line in listed.splitlines() if line.startswith("{")]
        if listed.startswith("["):
            rows = json.loads(listed)
        by_service = {row["Service"]: row for row in rows}
        services = []
        for name in sorted(names.stdout.split()):
            row = by_service.get(name, {})
            published = {
                item["PublishedPort"]
                for item in row.get("Publishers") or []
                if item.get("PublishedPort")
            }
            services.append(
                {
                    "name": name,
                    "state": row.get("State", "absent"),
                    "health": row.get("Health", ""),
                    "status": row.get("Status", ""),
                    "ports": sorted(published),
                }
            )
        return services, ""

    @staticmethod
    def _inspect(name: str, task: Task, env: dict[str, str]) -> dict[str, Any] | None:
        result = capture(["docker", "container", "inspect", name], task.worktree, env=env)
        if result.returncode:
            return None
        data = json.loads(result.stdout)[0]
        bindings = (data["NetworkSettings"].get("Ports") or {}).values()
        ports = {int(item["HostPort"]) for group in bindings for item in group or []}
        return {"name": name, "state": data["State"]["Status"], "ports": sorted(ports)}

    @staticmethod
    def _said_on(task: Task, env: dict[str, str], which: str, label: str) -> set[str]:
        """What a label says on the containers that have the name of the task.

        Only for a name from before: the task with the same number in another Banco may have it
        too. Fails when Docker does not answer, because silence does not make them ours.
        """
        if task.docker_mark:
            return set()
        line = ["docker", "ps", "-a", "--filter", which, "--format", f'{{{{.Label "{label}"}}}}']
        listed = capture(line, task.worktree, env=env, timeout=PATIENCE)
        if listed.returncode:
            reason = listed.stderr.strip()[-1500:]
            raise WorkbenchError(reason or _("Docker is installed but not running."))
        return set(listed.stdout.splitlines()) - {""}

    def _strange_container(self, task: Task, env: dict[str, str]) -> str:
        """Why the container of the Dockerfile is not of this task, or nothing."""
        name, (label, own) = task.docker_name, image_label().split("=")
        if not self._said_on(task, env, f"name=^{name}$", label) - {own}:
            return ""
        taken = _("The container {name} belongs to another Banco on this machine.")
        return taken.format(name=name)

    def _strange_services(self, task: Task, env: dict[str, str]) -> str:
        """Why the services of Compose are not of this task, or nothing."""
        name, mine = task.docker_name, os.path.realpath(task.worktree)
        folders = self._said_on(task, env, f"label=com.docker.compose.project={name}", FOLDER_LABEL)
        others = sorted(folder for folder in folders if os.path.realpath(folder) != mine)
        if not others:
            return ""
        return _(
            "The services with the name {name} were started from {folder}, not from this task. "
            "Stop them from there, or work in a new task: it has a name of its own."
        ).format(name=name, folder=others[0])

    def act(self, task: Task, action: str, service: str = "") -> None:
        name = task.docker_name
        if service and service.startswith("-"):
            raise WorkbenchError(_("Invalid service."))
        target = [service] if service else []
        if action in {"up", "down", "logs"} | SERVICE_ACTIONS:
            base = compose_command(task)
            commands = {
                "up": [*base, "up", "-d", "--build", *target],
                "down": [*base, "down", "--remove-orphans"],
                "logs": [*base, "logs", "-f", "--tail", "200", "--no-log-prefix", *target],
                "start": [*base, "up", "-d", *target],
            }
            steps = [commands.get(action, [*base, action, *target])]
        elif action == "run":
            build = ["docker", "build", "--progress", "plain", "--label", image_label()]
            steps = [
                [*build, "-t", name, "."],
                ["docker", "rm", "-f", name],
                ["docker", "run", "-d", "-P", "--name", name, name],
            ]
        elif action == "stop_container":
            steps = [["docker", "rm", "-f", name]]
        elif action == "container_logs":
            steps = [["docker", "logs", "-f", "--tail", "200", name]]
        elif action == "cancel":
            steps = []
        else:
            raise WorkbenchError(_("Unknown Docker action."))
        env = project_env(task.project.path, {"BUILDKIT_PROGRESS": "plain", "NO_COLOR": "1"})
        if action in {"run", "stop_container"}:
            problem = self._strange_container(task, env)
        elif action in {"up", "down"} | SERVICE_ACTIONS:
            problem = self._strange_services(task, env)
        else:
            problem = ""  # reading a log, or stopping to read it, harms nobody
        if problem:
            raise WorkbenchError(problem)
        runtime.run(self._start(task.pk, task.worktree, action, steps, env))

    async def _start(
        self, task_id: int, cwd: str, action: str, steps: list[list[str]], env: dict[str, str]
    ) -> None:
        if job := self._jobs.get(task_id):
            job.cancel()
            await asyncio.wait([job])
        self._logs[task_id] = deque(maxlen=3000)
        if steps:
            self._labels[task_id] = action
            self._jobs[task_id] = asyncio.create_task(self._follow(task_id, cwd, steps, env))

    async def _follow(
        self, task_id: int, cwd: str, steps: list[list[str]], env: dict[str, str]
    ) -> None:
        log = self._logs[task_id]

        def emit(text: str) -> None:
            log.append(text)
            hub.publish({"type": "docker_log", "task": task_id, "text": text})

        try:
            for step in steps:
                emit(f"$ {' '.join(step)}\n")
                code = (await stream(step, cwd, env, emit))[0]
                if code and step[1:3] != ["rm", "-f"]:
                    emit(_("\nExited with code {code}\n").format(code=code))
                    break
        except OSError as error:
            emit(f"{error}{os.linesep}")
        finally:
            self._labels.pop(task_id, None)
            hub.publish({"type": "docker", "task": task_id})

    def forget(self, task: Task) -> None:
        """Remove the containers and built images of a deleted task, keeping its volumes.

        The task goes also when Docker does not answer: only the log says what may be left.
        """
        if not shutil.which("docker"):
            return
        self.act(task, "cancel")
        try:
            self._remove(task)
        except WorkbenchError as error:
            logger.warning(
                "Docker may still hold what %s built or ran: %s", task.docker_name, error
            )

    def _remove(self, task: Task) -> None:
        env, name = project_env(task.project.path), task.docker_name

        def docker(*args: str) -> str:
            line = ["docker", *args]
            return capture(line, task.worktree, env=env, timeout=PATIENCE).stdout.strip()

        def keeps(problem: str) -> str:
            if problem:
                logger.warning("Docker keeps what it has with the name %s: %s", name, problem)
            return problem

        if not keeps(self._strange_container(task, env)):
            docker("rm", "-f", name)
        # The name is not enough: another Banco or the user may have given it to an image of theirs.
        ours = ("--filter", f"label={image_label()}", "--filter", f"reference={name}:latest")
        if docker("images", "-q", *ours):
            docker("rmi", name)  # without -f Docker keeps an image that a container uses
        if self.modes(task)["compose"] and not keeps(self._strange_services(task, env)):
            capture(
                [*compose_command(task), "down", "--remove-orphans", "--rmi", "local"],
                task.worktree,
                env=env,
                timeout=120,
            )


containers = Containers()
