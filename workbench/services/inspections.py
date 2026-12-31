"""Problems shown while typing, and formatting."""

import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import refactoring
from workbench.services.modules import safe_path
from workbench.services.shell import capture, project_env
from workbench.services.typing_server import type_servers

# Without the project's packages these only say that a library is missing.
UNRESOLVED = {2307, 2792, 7016, 2688}
# Their programs accept comments and trailing commas, which the format does not have.
WITH_NOTES = re.compile(r"(^|/)([tj]sconfig[^/]*|\.?devcontainer|\.vscode/[^/]+)\.json$")


def _ruff(task: Task) -> list[str]:
    """The project's own ruff when it has one: its version is the one the checks use."""
    env = project_env(task.project.path, task.worktree)
    return [shutil.which("ruff", path=env["PATH"]) or str(Path(sys.executable).parent / "ruff")]


def inspect(task: Task, path: str, text: str) -> list[dict[str, Any]]:
    safe_path(task.worktree, path)
    if path.endswith((".py", ".pyi")):
        found = _python(task, path, text)
        # A broken file has one real problem: the syntax. Types would only add noise.
        broken = any(item["code"] in {"", "invalid-syntax"} for item in found)
        return found if broken else found + type_servers.problems(task, path, text)
    if path.endswith(refactoring.SCRIPTS):
        found = refactoring.scripts(task, "diagnostics", path, 0, 0, {})["diagnostics"]
        return [item for item in found if item["code"] not in UNRESOLVED]
    if path.endswith(".json") and not WITH_NOTES.search(path):
        try:
            json.loads(text or "null")
        except json.JSONDecodeError as error:
            return [_problem(error.lineno, error.colno, error.lineno, error.colno + 1, error.msg)]
    return []


def _problem(
    line: int, column: int, end_line: int, end_column: int, message: str, **more: Any
) -> dict[str, Any]:
    place = {"line": line, "column": column, "end_line": end_line, "end_column": end_column}
    return {**place, "message": message, "code": "", "severity": "error", "fix": None, **more}


def _python(task: Task, path: str, text: str) -> list[dict[str, Any]]:
    command = [*_ruff(task), "check", "--output-format", "json", "--stdin-filename", path]
    command += ["--no-cache", "--quiet", "--force-exclude", "-"]
    env = project_env(task.project.path, task.worktree)
    result = capture(command, task.worktree, env=env, stdin=text, timeout=20)
    if result.returncode > 1 or not result.stdout.strip():
        return []
    problems = []
    for item in json.loads(result.stdout)[:300]:
        start, end, fix = item["location"], item["end_location"], item.get("fix")
        code = item.get("code") or ""
        serious = not code or code.startswith(("E9", "F82", "F81", "F7", "invalid"))
        edits = [
            {
                "line": edit["location"]["row"],
                "column": edit["location"]["column"],
                "end_line": edit["end_location"]["row"],
                "end_column": edit["end_location"]["column"],
                "text": edit["content"],
            }
            for edit in (fix or {}).get("edits", [])
        ]
        problems.append(
            _problem(
                start["row"],
                start["column"],
                end["row"],
                end["column"],
                item["message"],
                code=code,
                severity="error" if serious else "warning",
                fix={"title": fix.get("message") or _("Fix"), "edits": edits} if fix else None,
            )
        )
    return problems


def reformat(task: Task, path: str, text: str) -> str:
    """The same code in the project's style. The editor applies it, so it can be undone."""
    target = safe_path(task.worktree, path)
    env = project_env(task.project.path, task.worktree)
    if path.endswith((".py", ".pyi")):
        command = [*_ruff(task), "format", "--stdin-filename", path, "-"]
    else:
        folders = [Path(task.worktree), *Path(task.worktree).glob("*/")]
        near = [folder for folder in target.parents if folder.is_relative_to(task.worktree)]
        found = (folder / "node_modules/.bin/prettier" for folder in [*near, *folders])
        prettier = next((item for item in found if item.exists()), None)
        if prettier is None:
            raise WorkbenchError(_("This file requires Prettier installed in the project."))
        command = [str(prettier), "--stdin-filepath", str(target)]
    result = capture(command, task.worktree, env=env, stdin=text, timeout=60)
    if result.returncode:
        detail = result.stderr.strip()[-600:]
        raise WorkbenchError(_("The file cannot be formatted:\n{detail}").format(detail=detail))
    return result.stdout
