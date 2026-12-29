"""Where the project's code runs: this machine, a Compose service, or a Docker image.

The worktree is mounted in the container, so what runs is always the code of the task.
"""

import json
import os
import shlex
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Project, Task
from workbench.services import ownership
from workbench.services.shell import capture, container_flags, project_env

COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
LOCAL = "local"
HOST_COMMANDS = ("docker ", "kubectl ", "git ")
HOST_PREFIX = "host:"


def compose_file(root: str) -> str:
    return next((name for name in COMPOSE_FILES if Path(root, name).is_file()), "")


def compose_command(task: Task) -> list[str]:
    if not (name := compose_file(task.worktree)):
        raise WorkbenchError(_("There is no Docker Compose file in the worktree."))
    return ["docker", "compose", "-p", task.docker_name, "-f", name]


def available(project: Project) -> list[dict[str, str]]:
    """Interpreters to offer: local, then the services of the Compose file."""
    found = [{"id": LOCAL, "name": _("This machine")}]
    name = compose_file(project.path)
    env = project_env(project.path)
    if name and shutil.which("docker", path=env["PATH"]):
        command = ["docker", "compose", "-f", name, "config", "--services"]
        result = capture(command, project.path, env=env)
        found += [
            {
                "id": f"compose:{service}",
                "name": _("Compose, service {service}").format(service=service),
            }
            for service in sorted(result.stdout.split())
            if result.returncode == 0
        ]
    return found


@dataclass(frozen=True)
class Options:
    ports: bool = False
    publish: list[str] = field(default_factory=list)
    volumes: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    interactive: bool = False
    name: str = ""


NO_OPTIONS = Options()


class NotOurServices(WorkbenchError):
    """The services of the project may be of another Banco: a command there would reach its data."""


class Interpreter:
    def __init__(self, task: Task, choice: str = "") -> None:
        self.task = task
        self.kind, _colon, self.target = (choice or task.project.interpreter or LOCAL).partition(
            ":"
        )
        if self.kind not in {LOCAL, "compose", "image"}:
            raise WorkbenchError(_("Unknown interpreter."))
        if self.kind != LOCAL and (not self.target or self.target.startswith("-")):
            raise WorkbenchError(_("Choose the service or image of the interpreter."))

    @property
    def is_container(self) -> bool:
        return self.kind != LOCAL

    @property
    def remote_root(self) -> str:
        return self.task.project.debug_remote_root or "/app"

    def python(self) -> str:
        if self.is_container:
            return self.task.project.interpreter_python or "python"
        env = project_env(self.task.project.path)
        found = shutil.which("python", path=env["PATH"]) or shutil.which(
            "python3", path=env["PATH"]
        )
        if not found:
            raise WorkbenchError(_("Python not found in the project."))
        return found

    def wrap(self, command: list[str], options: Options = NO_OPTIONS) -> list[str]:
        """The command line that runs this command where the project lives."""
        if not self.is_container:
            return command
        env = project_env(self.task.project.path)
        if self.kind == "compose" and (stranger := ownership.stranger(self.task, env)):
            raise NotOurServices(stranger)
        root = self.remote_root
        flags = ["--rm", "-w", root, "-v", f"{self.task.worktree}:{root}"]
        flags += container_flags()
        if options.name:
            flags += ["--name", options.name]
        environment = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"} | options.env
        if sys.platform == "linux" and os.getuid():
            # Files written by the container must belong to the user, or git cannot remove them.
            flags += ["--user", f"{os.getuid()}:{os.getgid()}"]
            environment.setdefault("HOME", "/tmp")
        for key, value in environment.items():
            flags += ["-e", f"{key}={value}"]
        for volume in options.volumes:
            flags += ["-v", volume]
        for port in [*options.publish, *(self._ports() if options.ports else [])]:
            flags += ["-p", port]
        program, *arguments = command
        if self.kind == "compose":
            flags += [] if options.interactive else ["-T"]
            base = [*compose_command(self.task), "run", *flags, "--entrypoint", program]
            return [*base, self.target, *arguments]
        flags += ["-it"] if options.interactive else []
        return ["docker", "run", *flags, "--entrypoint", program, self.target, *arguments]

    def shell(self, command: str, options: Options = NO_OPTIONS) -> list[str]:
        """Like wrap, for a command written by hand."""
        text = command.strip()
        if text.startswith(HOST_PREFIX):
            return ["/bin/sh", "-c", text.removeprefix(HOST_PREFIX).strip()]
        if text.startswith(HOST_COMMANDS):
            return ["/bin/sh", "-c", text]
        # A login-free shell keeps the image's PATH as it is.
        return self.wrap(["/bin/sh", "-c", text], options)

    def _ports(self) -> list[str]:
        if self.kind != "compose":
            return []
        command = [*compose_command(self.task), "config", "--format", "json"]
        env = project_env(self.task.project.path)
        result = capture(command, self.task.worktree, env=env)
        if result.returncode:
            raise WorkbenchError(result.stderr.strip()[-1500:])
        service: dict[str, Any] = json.loads(result.stdout)["services"].get(self.target, {})
        ports = []
        for port in service.get("ports", []):
            host = f"{port['host_ip']}:" if port.get("host_ip") else ""
            ports.append(f"{host}{port.get('published', '')}:{port['target']}")
        return ports

    def local_path(self, remote: str) -> str:
        """Translate a path seen inside the container to one inside the worktree."""
        if self.is_container and Path(remote).is_relative_to(self.remote_root):
            return str(Path(self.task.worktree, Path(remote).relative_to(self.remote_root)))
        return remote

    def advice(self) -> str:
        """Tell the agents how to run the project's code.

        A line is run where nobody asks whose the services are: where they may be of another
        Banco, the agent gets the tool that asks at every command.
        """
        if not self.is_container:
            return ""
        place = (
            "This project's Python and its dependencies live in a container, not on this machine."
        )
        if self.kind == "compose" and not self.task.docker_mark:
            return (
                f"{place} Run every command that needs them with the tool record_command, which "
                "mounts this worktree there. Do not run docker compose yourself for this, also if "
                "you were given a line for it before: it may reach the data of another project."
            )
        prefix = shlex.join(self.wrap([self.python()]))
        return (
            f"{place} To run Python there, with this worktree mounted, use:\n{prefix} <arguments>"
        )


def split_words(command: str) -> list[str]:
    """What the user typed, divided as a shell would."""
    try:
        return shlex.split(command)
    except ValueError as error:
        raise WorkbenchError(
            _("The command has a quote that is not closed, or a backslash at the end.")
        ) from error


def run_line(task: Task, config: dict[str, str]) -> str:
    """The line that the terminal runs for a run configuration."""
    interpreter = Interpreter(task, config.get("interpreter", ""))
    options = Options(ports=True, interactive=True)
    command = config.get("command", "").strip()
    if not command:
        raise WorkbenchError(_("The configuration has no command."))
    by_hand = config.get("type") == "shell"
    if by_hand and not interpreter.is_container:
        return command.removeprefix(HOST_PREFIX).strip()
    python = interpreter.python() if interpreter.is_container else "python"
    try:
        if by_hand:
            return shlex.join(interpreter.shell(command, options))
        return shlex.join(interpreter.wrap([python, *split_words(command)], options))
    except NotOurServices as error:
        return shlex.join(["echo", str(error)])
