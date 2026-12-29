"""What Banco learns by asking the Django project itself: endpoints and commands."""

import contextlib
import json
from pathlib import Path
from typing import Any

import httpx
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.interpreters import Interpreter
from workbench.services.shell import capture, project_env

MARK = "@@banco@@"
SCRIPT = r"""
import inspect, json
from django.core.management import get_commands
from django.urls import get_resolver

rows = []
def place(callback):
    target = getattr(callback, "cls", None) or getattr(callback, "view_class", None) or callback
    target = inspect.unwrap(target)
    try:
        return inspect.getsourcefile(target), inspect.getsourcelines(target)[1], target.__qualname__
    except (TypeError, OSError):
        return "", 0, getattr(target, "__qualname__", str(target))
def methods(callback):
    if getattr(callback, "actions", None):
        return sorted(name.upper() for name in callback.actions)
    cls = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
    names = ("get", "post", "put", "patch", "delete")
    return [name.upper() for name in names if hasattr(cls, name)] if cls else []
def walk(patterns, prefix):
    for item in patterns:
        route = prefix + str(item.pattern)
        if hasattr(item, "url_patterns"):
            walk(item.url_patterns, route)
        else:
            file, line, view = place(item.callback)
            rows.append({"route": "/" + route.replace("^", "").replace("$", "").lstrip("/"),
                         "name": item.name or "", "view": view, "file": file or "", "line": line,
                         "methods": methods(item.callback)})
walk(get_resolver().url_patterns, "")
commands = [{"name": name, "app": app if isinstance(app, str) else app.name}
            for name, app in sorted(get_commands().items())]
print("@@banco@@" + json.dumps({"endpoints": rows, "commands": commands}))
"""


def inspect_project(task: Task) -> dict[str, Any]:
    root = Path(task.worktree).resolve()
    if not (root / "manage.py").is_file():
        return {"django": False, "endpoints": [], "commands": []}
    env = project_env(task.project.path)
    interpreter = Interpreter(task)
    command = interpreter.wrap([interpreter.python(), "manage.py", "shell", "-c", SCRIPT])
    result = capture(command, root, env=env, timeout=120)
    line = next((row for row in result.stdout.splitlines() if row.startswith(MARK)), "")
    if not line:
        raise WorkbenchError(
            (result.stderr or result.stdout).strip()[-2000:] or _("Django is not responding.")
        )
    data = json.loads(line.removeprefix(MARK))
    for row in data["endpoints"]:
        path = Path(interpreter.local_path(row.pop("file")))
        row["path"] = str(path.relative_to(root)) if path.is_relative_to(root) else ""
    return {"django": True, **data}


def send_request(method: str, url: str, headers: dict[str, str], body: str) -> dict[str, Any]:
    """The HTTP client: runs on the server, so no CORS and the same network as the project."""
    try:
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.request(method, url, headers=headers, content=body.encode() or None)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
        raise WorkbenchError(_("Request failed: {error}").format(error=error)) from error
    text = response.text[:500_000]
    if "json" in response.headers.get("content-type", ""):
        with contextlib.suppress(ValueError):
            text = json.dumps(response.json(), indent=2, ensure_ascii=False)[:500_000]
            # Half an emoji is valid JSON, but nothing can save it or send it.
            text = text.encode(errors="replace").decode()
    return {
        "status": response.status_code,
        "reason": response.reason_phrase,
        "ms": round(response.elapsed.total_seconds() * 1000),
        "headers": dict(response.headers),
        "body": text,
    }
