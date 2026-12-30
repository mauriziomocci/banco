"""Docker and Docker Compose, isolated per task by project name."""

import asyncio
import json
import logging
import os
import shutil
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import ownership
from workbench.services.interpreters import compose_command, compose_file
from workbench.services.runtime import hub, in_thread, runtime
from workbench.services.shell import capture, image_label, project_env, stream

logger = logging.getLogger(__name__)
ON_SERVICES = {"up", "start", "stop", "restart", "down", "logs"}
ON_CONTAINER = {"run", "stop_container", "container_logs"}
Steps = Iterator[list[str]]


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
        env = project_env(task.project.path, task.worktree)
        ping = capture(
            ["docker", "version", "--format", "{{.Server.Version}}"], task.worktree, env=env
        )
        if ping.returncode:
            return view | {"available": False, "error": _("Docker is installed but not running.")}
        if view["compose"]:
            view["services"], view["error"] = self._services(task, env)
        if view["dockerfile"]:
            try:
                if identifier := ownership.container(task, env):
                    view["container"] = self._inspect(identifier, task, env)
            except WorkbenchError as error:
                reasons = [view["error"], str(error)]
                view["error"] = "\n".join(dict.fromkeys(filter(None, reasons)))
        return view

    def _services(self, task: Task, env: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
        try:
            ownership.check_services(task, env)  # the window has a shell for each
        except WorkbenchError as error:
            return [], str(error)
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
    def _inspect(identifier: str, task: Task, env: dict[str, str]) -> dict[str, Any] | None:
        result = capture(["docker", "container", "inspect", identifier], task.worktree, env=env)
        if result.returncode:
            return None
        data = json.loads(result.stdout)[0]
        bindings = (data["NetworkSettings"].get("Ports") or {}).values()
        ports = {int(item["HostPort"]) for group in bindings for item in group or []}
        return {"name": task.docker_name, "state": data["State"]["Status"], "ports": sorted(ports)}

    def act(self, task: Task, action: str, service: str = "") -> None:
        """Start what a button asks for. What is not ours is left alone, and the log says why."""
        if service.startswith("-"):
            raise WorkbenchError(_("Invalid service."))
        env = project_env(
            task.project.path, task.worktree, {"BUILDKIT_PROGRESS": "plain", "NO_COLOR": "1"}
        )
        steps = None
        if action in ON_SERVICES:
            steps = self._on_services(task, env, self._commands(task, action, service))
        elif action in ON_CONTAINER:
            steps = self._on_container(task, env, action)
        elif action != "cancel":
            raise WorkbenchError(_("Unknown Docker action."))
        runtime.run(self._start(task.pk, task.worktree, action, steps, env))

    @staticmethod
    def _commands(task: Task, action: str, service: str) -> list[list[str]]:
        base, target = compose_command(task), [service] if service else []
        needed = ["--with-dependencies", service] if service else []
        commands = {
            "up": [[*base, "build", *needed], [*base, "up", "-d", *target]],
            "down": [[*base, "down", "--remove-orphans"]],
            "logs": [[*base, "logs", "-f", "--tail", "200", "--no-log-prefix", *target]],
            "start": [[*base, "up", "-d", *target]],
        }
        return commands.get(action, [[*base, action, *target]])

    # A build may last minutes, and meanwhile another Banco may take the name: what follows makes
    # each command only when the one before has ended, and asks again whose the things are.
    @staticmethod
    def _on_services(task: Task, env: dict[str, str], commands: list[list[str]]) -> Steps:
        for command in commands:
            ownership.check_services(task, env)
            yield command

    @staticmethod
    def _on_container(task: Task, env: dict[str, str], action: str) -> Steps:
        name, identifier = task.docker_name, ownership.container(task, env)
        if action == "container_logs":
            if identifier:
                yield ["docker", "logs", "-f", "--tail", "200", identifier]
            return
        if action == "run":
            label = ["--label", image_label()]
            yield ["docker", "build", "--progress", "plain", *label, "-t", name, "."]
            identifier = ownership.container(task, env)
        if identifier:
            yield ["docker", "rm", "-f", identifier]
        if action == "run":
            yield ["docker", "run", "-d", "-P", "--name", name, name]

    async def _halt(self, task_id: int) -> None:
        if job := self._jobs.get(task_id):
            job.cancel()
            await asyncio.wait([job])

    async def _start(
        self, task_id: int, cwd: str, action: str, steps: Steps | None, env: dict[str, str]
    ) -> None:
        await self._halt(task_id)
        self._logs[task_id] = deque(maxlen=3000)
        if steps is not None:  # to cancel is only to stop what was going on
            self._labels[task_id] = action
            self._jobs[task_id] = asyncio.create_task(self._follow(task_id, cwd, steps, env))

    async def _follow(self, task_id: int, cwd: str, steps: Steps, env: dict[str, str]) -> None:
        log = self._logs[task_id]

        def emit(text: str) -> None:
            log.append(text)
            hub.publish({"type": "docker_log", "task": task_id, "text": text})

        try:
            while step := await in_thread(next)(steps, None):
                emit(f"$ {' '.join(step)}\n")
                code = (await stream(step, cwd, env, emit))[0]
                if code and step[1:3] != ["rm", "-f"]:
                    emit(_("\nExited with code {code}\n").format(code=code))
                    break
        except (OSError, WorkbenchError) as error:
            emit(f"{error}{os.linesep}")
        finally:
            self._labels.pop(task_id, None)
            hub.publish({"type": "docker", "task": task_id})

    def forget(self, task: Task) -> None:
        """Remove the containers and built images of a deleted task, keeping its volumes.

        The task goes also when Docker does not answer: only the log says what may be left.
        A container without our label goes, because those of an older Banco have none. An image
        without it stays: it may be of the user, and it costs only space.
        """
        if not shutil.which("docker"):
            return
        self.act(task, "cancel")
        try:
            self._remove(task)
        except WorkbenchError as error:
            self._warn_left(task, str(error))

    def _warn_left(self, task: Task, reason: str) -> None:
        name = task.docker_name
        logger.warning("Docker may still hold what %s built or ran: %s", name, reason)

    def _remove(self, task: Task) -> None:
        env = project_env(task.project.path, task.worktree)
        for line in self._leftovers(task, env):
            done = capture(line, task.worktree, env=env, timeout=2 * ownership.PATIENCE)
            if done.returncode:
                self._warn_left(task, done.stderr.strip())

    def _leftovers(self, task: Task, env: dict[str, str]) -> Steps:
        """The commands that remove what the task has in Docker, each to run before the next.

        The name is not enough: another Banco on this machine counts its tasks from one too.
        """
        name = task.docker_name
        try:
            if identifier := ownership.container(task, env):
                yield ["docker", "rm", "-f", identifier]
        except ownership.NotOurs as error:
            self._warn_left(task, str(error))
        built = ("--filter", f"label={image_label()}", "--filter", f"reference={name}:latest")
        if ownership.ask(task, env, "images", "-q", *built):
            yield ["docker", "rmi", name]  # without -f an image in use stays
        if self.modes(task)["compose"]:
            ownership.check_services(task, env)
            yield [*compose_command(task), "down", "--remove-orphans", "--rmi", "local"]


containers = Containers()
