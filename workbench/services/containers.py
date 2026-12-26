"""Docker and Docker Compose, isolated per task by project name."""

import asyncio
import json
import os
import shutil
from collections import deque
from pathlib import Path
from typing import Any

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.runtime import hub, runtime
from workbench.services.shell import capture, project_env, stream

COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
SERVICE_ACTIONS = {"start", "stop", "restart"}


class Containers:
    """Long commands run in the background and stream to a per-task log."""

    def __init__(self) -> None:
        self._logs: dict[int, deque[str]] = {}
        self._jobs: dict[int, asyncio.Task[None]] = {}
        self._labels: dict[int, str] = {}

    @staticmethod
    def _name(task: Task) -> str:
        return f"banco-{task.pk}"

    @staticmethod
    def modes(task: Task) -> dict[str, Any]:
        root = Path(task.worktree)
        compose = next((name for name in COMPOSE_FILES if (root / name).is_file()), "")
        return {"compose": compose, "dockerfile": (root / "Dockerfile").is_file()}

    def _compose(self, task: Task) -> list[str]:
        if not (name := self.modes(task)["compose"]):
            raise WorkbenchError("Nel worktree non c'è un file Docker Compose.")
        return ["docker", "compose", "-p", self._name(task), "-f", name]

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
            return view | {"available": False, "error": "Docker non è installato."}
        env = project_env(task.project.path)
        ping = capture(
            ["docker", "version", "--format", "{{.Server.Version}}"], task.worktree, env=env
        )
        if ping.returncode:
            return view | {"available": False, "error": "Docker è installato ma non è avviato."}
        if view["compose"]:
            view["services"], view["error"] = self._services(task, env)
        if view["dockerfile"]:
            found = self._inspect(self._name(task), task, env)
            view["container"] = found
        return view

    def _services(self, task: Task, env: dict[str, str]) -> tuple[list[dict[str, Any]], str]:
        base = self._compose(task)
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

    def act(self, task: Task, action: str, service: str = "") -> None:
        name = self._name(task)
        if service and service.startswith("-"):
            raise WorkbenchError("Servizio non valido.")
        target = [service] if service else []
        if action in {"up", "down", "logs"} | SERVICE_ACTIONS:
            base = self._compose(task)
            commands = {
                "up": [*base, "up", "-d", "--build", *target],
                "down": [*base, "down", "--remove-orphans"],
                "logs": [*base, "logs", "-f", "--tail", "200", "--no-log-prefix", *target],
                "start": [*base, "up", "-d", *target],
            }
            steps = [commands.get(action, [*base, action, *target])]
        elif action == "run":
            steps = [
                ["docker", "build", "--progress", "plain", "-t", name, "."],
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
            raise WorkbenchError("Azione Docker sconosciuta.")
        env = project_env(task.project.path, {"BUILDKIT_PROGRESS": "plain", "NO_COLOR": "1"})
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
                code, _ = await stream(step, cwd, env, emit)
                if code and step[1:3] != ["rm", "-f"]:
                    emit(f"\nUscito con codice {code}\n")
                    break
        except OSError as error:
            emit(f"{error}{os.linesep}")
        finally:
            self._labels.pop(task_id, None)
            hub.publish({"type": "docker", "task": task_id})

    def forget(self, task: Task) -> None:
        """Remove the containers of a deleted task, keeping its volumes."""
        if not shutil.which("docker"):
            return
        self.act(task, "cancel")
        env = project_env(task.project.path)
        capture(["docker", "rm", "-f", self._name(task)], task.worktree, env=env)
        if self.modes(task)["compose"]:
            capture(
                [*self._compose(task), "down", "--remove-orphans"],
                task.worktree,
                env=env,
                timeout=120,
            )


containers = Containers()
