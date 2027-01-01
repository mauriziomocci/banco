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
from workbench.services.requirements import FOR_THIS_MACHINE
from workbench.services.shell import capture, container_flags, project_env

COMPOSE_FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
LOCAL_COMPOSE_FILES = tuple(
    f"{stem}.{kind}.{end}"
    for stem in ("compose", "docker-compose")
    for kind in FOR_THIS_MACHINE
    for end in ("yaml", "yml")
)
PYTHONS = ("python", "python3")
LOCAL = "local"
HOST_COMMANDS = ("docker ", "kubectl ", "git ")
HOST_PREFIX = "host:"


class NoPython(WorkbenchError):
    """This machine has no Python for the project."""


def compose_files(root: str) -> list[str]:
    """The Compose file that Banco uses, or those among which it does not choose.

    One with the usual name wins. Without it, those meant for this machine: never another, which
    may start the services of production.
    """
    usual = [name for name in COMPOSE_FILES if Path(root, name).is_file()]
    return usual[:1] or sorted(name for name in LOCAL_COMPOSE_FILES if Path(root, name).is_file())


def compose_file(root: str) -> str:
    found = compose_files(root)
    return found[0] if len(found) == 1 else ""


def which_file(files: list[str]) -> str:
    return _(
        "The project has more than one Docker Compose file: {files}. To use one with Banco, call "
        "it compose.yaml."
    ).format(files=", ".join(files))


def compose_command(task: Task) -> list[str]:
    found = compose_files(task.worktree)
    if not found:
        if task.in_place:
            text = _(
                "The project has no Docker Compose file. Choose “{machine}” as the interpreter."
            )
        else:
            text = _(
                "The copy of this task has no Docker Compose file. Commit it on the branch "
                "“{branch}” and create a new task, or choose “{machine}” as the interpreter."
            )
        raise WorkbenchError(
            text.format(machine=_("This machine"), branch=task.project.base_branch)
        )
    if len(found) > 1:
        raise WorkbenchError(which_file(found))
    return ["docker", "compose", "-p", task.docker_name, "-f", found[0]]


def services(root: str, name: str, env: dict[str, str]) -> list[str]:
    """Those of a Compose file; none when Docker is not there or does not understand it."""
    if not shutil.which("docker", path=env["PATH"]):
        return []
    result = capture(["docker", "compose", "-f", name, "config", "--services"], root, env=env)
    return [] if result.returncode else sorted(result.stdout.split())


def available(project: Project) -> list[dict[str, str]]:
    """Interpreters to offer: local, then the services of the Compose file."""
    found = [{"id": LOCAL, "name": _("This machine")}]
    if name := compose_file(project.path):
        env = project_env(project.path, project.path)
        found += [
            {
                "id": f"compose:{service}",
                "name": _("Compose, service {service}").format(service=service),
            }
            for service in services(project.path, name, env)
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
        env = project_env(self.task.project.path, self.task.worktree)
        for name in PYTHONS:
            if found := shutil.which(name, path=env["PATH"]):
                return found
        raise NoPython(_("Python not found in the project."))

    def wrap(self, command: list[str], options: Options = NO_OPTIONS) -> list[str]:
        """The command line that runs this command where the project lives."""
        if not self.is_container:
            return command
        env = project_env(self.task.project.path, self.task.worktree)
        if self.kind == "compose":  # a command there would reach the data of another Banco
            ownership.check_services(self.task, env)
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
        env = project_env(self.task.project.path, self.task.worktree)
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
    python = interpreter.python()
    if not interpreter.is_container:  # by name: who reads the line may start it again by hand
        python = Path(python).name
    try:
        if by_hand:
            return shlex.join(interpreter.shell(command, options))
        return shlex.join(interpreter.wrap([python, *split_words(command)], options))
    except (ownership.NotOurs, ownership.DockerSilent) as error:
        return shlex.join(["echo", str(error)])
