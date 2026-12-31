"""Migrations and Celery, asked to a real project: Django runs, only the workers are pretended."""

import shutil
import sys
from pathlib import Path

import pytest

from tests.test_requirements import write
from workbench.errors import WorkbenchError
from workbench.services import migrations, queues
from workbench.services.shell import capture, project_env

pytestmark = pytest.mark.django_db(transaction=True)
MANAGE = """\
import os, sys
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "conf")
from django.core.management import execute_from_command_line
execute_from_command_line(sys.argv)
"""
CONF = """\
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": "db.sqlite3"}}
INSTALLED_APPS = ["orders"]
USE_TZ = True
"""
FIRST = """\
from django.db import migrations, models
def fill(apps, editor): pass
class Migration(migrations.Migration):
    operations = [
        migrations.CreateModel("Order", [("id", models.AutoField(primary_key=True))]),
        migrations.RunPython(fill),
    ]
"""
BROKEN = """\
from django.db import migrations, models
class Migration(migrations.Migration):
    atomic = False
    dependencies = [("orders", "0001_first")]
    operations = [migrations.AddField("missing", "n", models.IntegerField(null=True))]
"""
CELERY = """\
class Inspect:
    def stats(self):
        done = {"a.b": 3, "a.c": 2}
        return {"w2": {}, "w1": {"pool": {"max-concurrency": 4}, "total": done}}
    def active(self): return {"w1": [{"id": "1", "name": "a.b", "args": [1], "time_start": 5}]}
    def reserved(self): return {"w1": [{"id": "2", "name": "a.b"}]}
    def scheduled(self): return {"w1": [{"request": {"id": "3", "name": "a.c"}}]}
class Control:
    def inspect(self, timeout): return Inspect()
    def revoke(self, key, terminate): open("revoked", "w").write(f"{key} {terminate}")
class Loader:
    def import_default_modules(self): pass
class Sent:
    id = "new"
class Celery:
    def __init__(self, name):
        self.tasks, self.control = {"celery.chord": 1, "a.b": 1}, Control()
        self.loader = Loader()
    def send_task(self, name, args, kwargs):
        open("sent", "w").write(repr((name, args, kwargs)))
        return Sent()
"""
RESULTS = """\
from django.db import models
class TaskResult(models.Model):
    task_id = models.TextField(); task_name = models.TextField(null=True)
    task_args = models.TextField(null=True); task_kwargs = models.TextField(null=True)
    status = models.TextField(); date_done = models.DateTimeField()
    traceback = models.TextField(null=True); result = models.TextField(null=True)
"""
ROWS = """\
from datetime import datetime, timezone
from django_celery_results.models import TaskResult as Row
def add(key, day, **more):
    date = datetime(2026, 1, day, tzinfo=timezone.utc)
    Row.objects.create(task_id=key, status="FAILURE", date_done=date, **more)
add("twice", 1, task_name="a.b", task_args='"[1, 2]"', task_kwargs="{'x': 'y'}", traceback="Boom")
add("odd", 2, task_name="a.b", task_args="<Order 1>", result="No")
add("empty", 3, task_name="a.c")
Row.objects.create(task_id="fine", status="SUCCESS", date_done=datetime.now(timezone.utc))
"""


@pytest.fixture
def root(task, tmp_path, monkeypatch) -> Path:
    """The folder of the task, with the Python of Banco: it has Django, as a project would."""
    programs = tmp_path / "bin"
    programs.mkdir()
    (programs / "python").write_text(f'#!/bin/sh\nexec {sys.executable} "$@"\n')
    (programs / "python").chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:/usr/bin:/bin")
    return Path(task.worktree)


@pytest.fixture
def worker(root, tmp_path, monkeypatch) -> Path:
    write(tmp_path / "packages", {"celery/__init__.py": CELERY})
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "packages"))
    return root


def manage(task, *words: str) -> None:
    env = project_env(task.project.path, task.worktree)
    result = capture(["python", "manage.py", *words], task.worktree, env=env)
    assert result.returncode == 0, result.stderr


def test_the_migrations_that_wait(task, root) -> None:
    assert migrations.pending(task) == {"django": False, "vendor": "", "items": []}
    write(root, {"manage.py": MANAGE, "conf.py": CONF, "orders/__init__.py": ""})
    write(root / "orders/migrations", {"0001_first.py": FIRST, "__init__.py": ""})
    found = migrations.pending(task)
    assert (found["django"], found["vendor"]) == (True, "sqlite")
    (first,) = found["items"]
    assert (first["app"], first["name"], first["error"]) == ("orders", "0001_first", "")
    assert (first["python"], first["reversible"], first["atomic"]) == (True, False, True)
    assert first["statements"][0]["sql"].startswith('CREATE TABLE "orders_order"')
    assert first["risk"] == "ok"
    manage(task, "migrate", "--fake")
    assert migrations.pending(task)["items"] == []
    write(root / "orders/migrations", {"0002_broken.py": BROKEN})
    (broken,) = migrations.pending(task)["items"]
    assert "missing" in broken["error"] and broken["statements"] == []
    assert (broken["reversible"], broken["atomic"], broken["python"]) == (True, False, False)


def test_the_worst_statement_gives_the_risk(task, root, monkeypatch) -> None:
    write(root, {"manage.py": MANAGE})
    sql = (
        'BEGIN;\n-- a note\nALTER TABLE "a" ADD COLUMN "n" integer;\n'
        'UPDATE "a" SET "n" = 1;\nDROP TABLE "b";\nSELECT 1;\nCOMMIT;'
    )
    item = {"app": "x", "name": "0001", "sql": sql}
    answer = {"vendor": "postgresql", "rows": {"a": [7, 8]}, "items": [item]}
    monkeypatch.setattr(migrations, "ask", lambda *args: answer)
    (found,) = migrations.pending(task)["items"]
    assert [row["risk"] for row in found["statements"]] == ["ok", "medium", "high", "ok"]
    assert found["risk"] == "high"
    assert [row.get("rows") for row in found["statements"]] == [7, 7, -1, None]


@pytest.mark.parametrize("folder", ["shop", "src/shop"])
def test_the_workers_and_their_tasks(task, worker, folder) -> None:
    app = "from celery import Celery\nqueue: Celery = Celery('x')\n"
    write(worker / folder, {"__init__.py": "", "celery.py": app})
    if folder == "src/shop":  # the one of the sample project comes first, without src
        shutil.rmtree(worker / "shop")
    found = queues.celery(task, "view")
    assert (found["celery"], found["app"]) == (True, "shop.celery:queue")
    first, second = found["workers"]
    assert (first["name"], first["processes"], first["done"]) == ("w1", 4, 5)
    assert [(row["id"], row["state"]) for row in first["tasks"]] == [
        ("1", "active"),
        ("2", "reserved"),
        ("3", "scheduled"),
    ]
    assert second == {"name": "w2", "processes": None, "done": 0, "tasks": []}
    assert found["registered"] == ["a.b"]
    assert (found["results"], found["failed"]) == (False, [])
    queues.celery(task, "revoke", id="1", terminate=True)
    assert (worker / "revoked").read_text() == "1 True"


def test_a_task_that_failed_is_sent_again(task, worker, tmp_path) -> None:
    write(tmp_path / "packages/django_celery_results", {"__init__.py": "", "models.py": RESULTS})
    write(
        worker,
        {
            "manage.py": MANAGE,
            "conf.py": CONF.replace("orders", "django_celery_results"),
            "shop/celery.py": "from celery import Celery\napp = Celery('x')\n",
        },
    )
    before = queues.celery(task, "view")  # the table is not there yet
    assert before["results"] is False and "no such table" in before["problem"]
    manage(task, "migrate", "--run-syncdb")
    manage(task, "shell", "-c", ROWS)
    found = queues.celery(task, "view")
    assert found["results"] is True
    assert [row["id"] for row in found["failed"]] == ["empty", "odd", "twice"]
    assert [row["traceback"] for row in found["failed"]] == ["", "No", "Boom"]
    assert queues.celery(task, "retry", id="twice")["id"] == "new"
    assert (worker / "sent").read_text() == "('a.b', [1, 2], {'x': 'y'})"
    queues.celery(task, "retry", id="empty")
    assert (worker / "sent").read_text() == "('a.c', [], {})"
    with pytest.raises(WorkbenchError, match="are not simple values"):
        queues.celery(task, "retry", id="odd")
    assert (worker / "sent").read_text() == "('a.c', [], {})"
