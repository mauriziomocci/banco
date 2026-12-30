"""Celery and RabbitMQ: what waits, who works, what failed."""

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Integration, Project, Task
from workbench.services import integrations
from workbench.services.git import git
from workbench.services.interpreters import Interpreter
from workbench.services.shell import capture, project_env

MARK = "@@banco@@"
APP = re.compile(r"^(\w+)\s*(?::[^=]+)?=\s*(?:celery\.)?Celery\(", re.MULTILINE)
SCRIPT = r"""
import ast, importlib, json, sys
request = json.loads(sys.argv[1])
if request["django"]:
    import django
    django.setup()
app = getattr(importlib.import_module(request["module"]), request["name"])
answer = {}

def results():
    try:
        from django.apps import apps
        return apps.get_model("django_celery_results", "TaskResult")
    except Exception:
        return None

def literal(text, empty):
    # django-celery-results keeps arguments as text, sometimes quoted twice.
    value = text
    for _ in range(3):
        if not isinstance(value, str):
            break
        if not value.strip():
            return empty
        try:
            value = json.loads(value)
        except ValueError:
            value = ast.literal_eval(value)
    return empty if value is None else value

action = request["action"]
if action == "view":
    inspect = app.control.inspect(timeout=2)
    stats = inspect.stats() or {}
    active, reserved, scheduled = {}, {}, {}
    if stats:
        active, reserved = inspect.active() or {}, inspect.reserved() or {}
        scheduled = inspect.scheduled() or {}
    row = lambda item, state: {"id": item.get("id"), "name": item.get("name"), "state": state,
                               "args": str(item.get("args"))[:300],
                               "kwargs": str(item.get("kwargs"))[:300],
                               "started": item.get("time_start")}
    answer["workers"] = [
        {"name": name, "processes": (data.get("pool") or {}).get("max-concurrency"),
         "done": sum((data.get("total") or {}).values()),
         "tasks": [row(i, "active") for i in active.get(name, [])]
                + [row(i, "reserved") for i in reserved.get(name, [])]
                + [row(i.get("request", {}), "scheduled") for i in scheduled.get(name, [])]}
        for name, data in sorted(stats.items())]
    app.loader.import_default_modules()
    answer["registered"] = sorted(name for name in app.tasks if not name.startswith("celery."))
    model = results()
    answer["results"] = model is not None
    answer["failed"] = []
    if model is not None:
        try:
            answer["failed"] = [
                {"id": r.task_id, "name": r.task_name or "", "args": (r.task_args or "")[:500],
                 "kwargs": (r.task_kwargs or "")[:500], "date": r.date_done.isoformat(),
                 "traceback": (r.traceback or r.result or "")[-6000:]}
                for r in model.objects.filter(status="FAILURE").order_by("-date_done")[:50]]
        except Exception as error:
            answer["results"], answer["problem"] = False, str(error)[:500]
elif action == "retry":
    row = results().objects.get(task_id=request["id"])
    try:
        args, kwargs = literal(row.task_args, []), literal(row.task_kwargs, {})
        assert isinstance(args, (list, tuple)) and isinstance(kwargs, dict)
    except Exception:
        answer["error"] = "arguments"
    else:
        answer["id"] = app.send_task(row.task_name, args=args, kwargs=kwargs).id
elif action == "revoke":
    app.control.revoke(request["id"], terminate=request["terminate"])
print("@@banco@@" + json.dumps(answer, default=str))
"""


def find_app(task: Task) -> tuple[str, str] | None:
    """Module and name of the Celery application."""
    raw = git(task.worktree, "ls-files", "-z", "-co", "--exclude-standard", "*.py")
    names = sorted(filter(None, raw.split("\0")), key=lambda n: (Path(n).name != "celery.py", n))
    for name in names[:5000]:
        path = Path(task.worktree, name)
        if path.is_file() and (match := APP.search(path.read_text(errors="replace"))):
            module = name.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
            return module.removeprefix("src."), match[1]
    return None


def celery(task: Task, action: str, **values: Any) -> dict[str, Any]:
    found = find_app(task)
    if found is None:
        return {"celery": False}
    module, name = found
    request = {"module": module, "name": name, "action": action, "id": "", "terminate": False}
    request |= {"django": (Path(task.worktree) / "manage.py").is_file(), **values}
    env = project_env(task.project.path, task.worktree)
    settings = ""
    if request["django"]:
        text = (Path(task.worktree) / "manage.py").read_text(errors="replace")
        match = re.search(r"""DJANGO_SETTINGS_MODULE["'],\s*["']([\w.]+)""", text)
        settings = match[1] if match else ""
    # The container has its own environment, and what it sets wins over manage.py.
    start = (
        "import os, sys; sys.path.insert(0, os.getcwd()); "
        f"os.environ.setdefault('DJANGO_SETTINGS_MODULE', {settings!r})\n"
        if settings
        else "import os, sys; sys.path.insert(0, os.getcwd())\n"
    )
    interpreter = Interpreter(task)
    line = [interpreter.python(), "-c", start + SCRIPT, json.dumps(request)]
    result = capture(interpreter.wrap(line), task.worktree, env=env, timeout=60)
    row = next((row for row in result.stdout.splitlines() if row.startswith(MARK)), "")
    if not row:
        detail = (result.stderr or result.stdout).strip()[-1500:]
        raise WorkbenchError(_("Celery is not responding:\n{detail}").format(detail=detail))
    data = json.loads(row.removeprefix(MARK))
    if data.get("error") == "arguments":
        raise WorkbenchError(
            _("The saved arguments are not simple values: the task cannot be repeated.")
        )
    return {"celery": True, "app": f"{module}:{name}", **data}


# --- RabbitMQ ------------------------------------------------------------------------------
def broker(project: Project, key: int) -> Integration:
    item = project.integrations.filter(kind=Integration.Kind.RABBITMQ, pk=key).first()
    if item is None:
        raise WorkbenchError(_("Broker not found."))
    return item


def queues(project: Project, key: int) -> list[dict[str, Any]]:
    rows = integrations.call(broker(project, key), "GET", "/api/queues")
    return [
        {
            "vhost": row["vhost"],
            "name": row["name"],
            "ready": row.get("messages_ready", 0),
            "unacked": row.get("messages_unacknowledged", 0),
            "consumers": row.get("consumers", 0),
            "rate": ((row.get("message_stats") or {}).get("deliver_get_details") or {}).get(
                "rate", 0
            ),
            "dead_letter": (row.get("arguments") or {}).get("x-dead-letter-exchange", ""),
        }
        for row in rows
        # Celery keeps one private queue for each worker: they are not work to do.
        if not re.search(r"\.pidbox$|^celeryev\.", row["name"])
    ]


def place(vhost: str, name: str) -> str:
    return f"/api/queues/{quote(vhost, safe='')}/{quote(name, safe='')}"


def peek(project: Project, key: int, vhost: str, name: str) -> list[dict[str, Any]]:
    """Look at the first messages. RabbitMQ marks them as redelivered, and keeps their order."""
    body = {"count": 20, "ackmode": "ack_requeue_true", "encoding": "auto", "truncate": 20_000}
    rows = integrations.call(broker(project, key), "POST", f"{place(vhost, name)}/get", json=body)
    found = []
    for row in rows:
        headers = (row.get("properties") or {}).get("headers") or {}
        found.append(
            {
                "task": headers.get("task", ""),
                "id": headers.get("id", ""),
                "args": headers.get("argsrepr", ""),
                "kwargs": headers.get("kwargsrepr", ""),
                "retries": headers.get("retries", 0),
                "payload": row.get("payload", "")[:5000],
            }
        )
    return found


def purge(project: Project, key: int, vhost: str, name: str, confirm: str) -> None:
    if confirm != name:
        raise WorkbenchError(_("To empty the queue, type its name."))
    integrations.call(broker(project, key), "DELETE", f"{place(vhost, name)}/contents")
