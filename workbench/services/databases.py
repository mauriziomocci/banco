"""Database client: PostgreSQL (PostGIS included) and SQLite.

A connection is read-only unless the user says otherwise, and what it writes stays in an open
transaction until confirmed. Passwords stay on the server: those of Django come from the project's
settings each time, the others from Banco's key file.
"""

import csv
import io
import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import sqlparse
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Database, Project, Task
from workbench.services import ownership, vault
from workbench.services.guidance import MARK, ask
from workbench.services.interpreters import Interpreter, compose_file
from workbench.services.modules import safe_path
from workbench.services.shell import capture, project_env

ROWS, CSV_ROWS, CELL, PENDING_SECONDS = 500, 100_000, 5_000, 300
PRODUCTION = re.compile(r"prod|\.rds\.amazonaws\.com", re.IGNORECASE)
READING = {"SELECT", "EXPLAIN", "SHOW", "VALUES", "TABLE", "PRAGMA", "WITH"}
# These end the transaction that waits for the confirmation, or write outside of it.
ESCAPING = {"BEGIN", "START", "COMMIT", "END", "ROLLBACK", "ABORT", "SAVEPOINT", "RELEASE"}
ESCAPING |= {"PREPARE", "COPY", "ATTACH", "DETACH", "VACUUM"}
SETTINGS = f"""
import json
from django.conf import settings
print("{MARK}" + json.dumps({{name: {{key: str(value.get(key) or "") for key in
    ("ENGINE", "NAME", "USER", "PASSWORD", "HOST", "PORT")}}
    for name, value in settings.DATABASES.items()}}))
"""


@dataclass
class Target:
    key: str
    name: str
    engine: str
    database: str
    host: str = ""
    port: int = 0
    user: str = ""
    password: str = field(default="", repr=False)
    writable: bool = False
    origin: str = "saved"

    @property
    def production(self) -> bool:
        return bool(PRODUCTION.search(f"{self.name} {self.host} {self.database}"))

    @property
    def place(self) -> tuple[str, ...]:
        """Which database this is: writing is allowed there, not wherever the key leads later."""
        return self.name, self.engine, self.database, self.host, str(self.port), self.user

    def view(self) -> dict[str, Any]:
        shown = ("key", "name", "engine", "database", "host", "port", "user", "writable", "origin")
        return {key: getattr(self, key) for key in shown} | {"production": self.production}


# --- connections ----------------------------------------------------------------------------
_django: dict[int, tuple[float, dict[str, dict[str, str]]]] = {}
# Where each task may write with a connection, by the key of the connection.
_writable: dict[tuple[int, str], tuple[str, ...]] = {}


def django_settings(task: Task) -> dict[str, dict[str, str]]:
    """What settings.DATABASES says, read where the project runs. Kept in memory only."""
    if not Path(task.worktree, "manage.py").is_file():
        return {}
    known = _django.get(task.pk)
    if known and time.monotonic() - known[0] < 120:
        return known[1]
    try:
        found = ask(task, ["manage.py", "shell", "-c", SETTINGS])
    except WorkbenchError as error:
        text = _("Cannot read DATABASES:\n{error}").format(error=error)
        raise WorkbenchError(text) from error
    _django[task.pk] = (time.monotonic(), found)
    return found


def vault_key(item: Database) -> str:
    return f"database:{item.pk}"


def published(task: Task, host: str, port: int) -> tuple[str, int]:
    """A Compose service name means nothing on this machine: use the port it publishes here."""
    name = compose_file(task.worktree)
    if not name or host in {"", "localhost", "127.0.0.1"} or "." in host:
        return host, port
    env = project_env(task.project.path, task.worktree)
    base = ["docker", "compose", "-f", name]
    for project in ([], ["-p", task.docker_name]):
        command = [*base[:2], *project, *base[2:], "port", host, str(port)]
        if project:
            ownership.check_services(task, env)
        with suppress(WorkbenchError):
            output = capture(command, task.worktree, env=env).stdout.strip()
            if match := re.fullmatch(r"(\S+):(\d+)", output.splitlines()[0] if output else ""):
                return "127.0.0.1", int(match[2])
    raise WorkbenchError(
        _(
            "{host} is a Docker Compose service and is not reachable from here. Start "
            "it, and check that it publishes port {port} (ports in the Compose file)."
        ).format(host=host, port=port)
    )


ENGINES = {
    "postgresql": "postgres",
    "postgis": "postgres",
    "sqlite3": "sqlite",
    "spatialite": "sqlite",
}


def _django_targets(task: Task) -> list[Target]:
    found = []
    for name, value in django_settings(task).items():
        engine = ENGINES.get(value["ENGINE"].rsplit(".", 1)[-1])
        if engine is None:
            continue
        database = value["NAME"]
        if engine == "sqlite":
            database = Interpreter(task).local_path(database)
        found.append(
            Target(
                f"django:{name}",
                f"Django, {name}",
                engine,
                database,
                value["HOST"],
                int(value["PORT"] or 5432) if engine == "postgres" else 0,
                value["USER"],
                value["PASSWORD"],
                origin="django",
            )
        )
    return found


def _saved_target(item: Database) -> Target:
    return Target(
        str(item.pk),
        item.name,
        item.engine,
        item.database,
        item.host,
        item.port or 5432,
        item.user,
        vault.get(vault_key(item)),
    )


def targets(task: Task) -> tuple[list[Target], str]:
    found, problem = [], ""
    try:
        found = _django_targets(task)
    except WorkbenchError as error:
        problem = str(error)
    found += [_saved_target(item) for item in task.project.databases.all()]
    for item in found:
        item.writable = _writes_or_forgets(task, item)
    return found, problem


def _writes_or_forgets(task: Task, item: Target) -> bool:
    """Whether the task may write there. If the connection leads elsewhere the permission ends.

    It ends for good: when the connection comes back, it has to be asked again.
    """
    known = task.pk, item.key
    if _writable.get(known) == item.place:
        return True
    _writable.pop(known, None)
    return False


def target(task: Task, key: str) -> Target:
    items, problem = targets(task)
    found = next((item for item in items if item.key == key), None)
    if not found:
        reason = problem if key.startswith("django:") else ""
        raise WorkbenchError(reason or _("Connection not found."))
    return found


def set_writable(task: Task, key: str, writable: bool, confirm: str) -> None:
    """Valid until Banco restarts: a connection always comes back read-only."""
    item = target(task, key)
    if writable and item.production and confirm != item.name:
        raise WorkbenchError(
            _("This looks like a production database: to write to it, confirm its name.")
        )
    if writable:
        _writable[task.pk, key] = item.place
    else:
        _writable.pop((task.pk, key), None)


def _read_only_again(item: Database) -> None:
    """In every task that could write with this connection, not only in the one that changes it."""
    for known in [known for known in list(_writable) if known[1] == str(item.pk)]:
        _writable.pop(known, None)


def save(task: Task, data: dict[str, Any]) -> None:
    engine = str(data.get("engine", ""))
    if engine not in {"postgres", "sqlite"}:
        raise WorkbenchError(_("Unknown database type."))
    values = {
        "name": str(data.get("name", "")).strip()[:80],
        "engine": engine,
        "database": str(data.get("database", "")).strip(),
        "host": str(data.get("host", "")).strip(),
        "port": int(data.get("port") or 0),
        "user": str(data.get("user", "")).strip(),
    }
    if not values["name"] or not values["database"]:
        raise WorkbenchError(_("A name and a database are required."))
    password = str(data.get("password", ""))
    if key := str(data.get("connection", "")):
        item = task.project.databases.get(pk=int(key))
        # A password belongs to its server: it does not follow the connection elsewhere.
        moved = (item.host, item.port, item.user) != (
            values["host"],
            values["port"],
            values["user"],
        )
        for name, value in values.items():
            setattr(item, name, value)
        item.save()
        _read_only_again(item)
        if password or moved:
            vault.put(vault_key(item), password)
    else:
        item = Database.objects.create(project=task.project, **values)
        vault.put(vault_key(item), password)


def remove(task: Task, key: str) -> None:
    item = task.project.databases.get(pk=int(key))
    vault.put(vault_key(item), "")
    _read_only_again(item)
    item.delete()


def forget(project: Project) -> None:
    """The project is being removed: its passwords go with it."""
    for item in project.databases.all():
        vault.put(vault_key(item), "")


def _file(task: Task, item: Target) -> Path:
    path = Path(item.database)
    return path if path.is_absolute() else safe_path(task.worktree, item.database)


def connect(task: Task, item: Target) -> Any:
    if item.engine == "sqlite":
        path = _file(task, item)
        if not path.is_file():
            raise WorkbenchError(_("The file {path} does not exist yet.").format(path=path))
        mode = "rw" if item.writable else "ro"
        uri = f"{path.resolve().as_uri()}?mode={mode}"
        connection = sqlite3.connect(uri, uri=True, check_same_thread=False, isolation_level=None)
        connection.create_function("REGEXP", 2, lambda a, b: bool(re.search(a, str(b))))
        return connection
    host, port = published(task, item.host, item.port)
    options = "-c statement_timeout=60000 -c lock_timeout=10000"
    if not item.writable:
        options += " -c default_transaction_read_only=on"
    try:
        connection = psycopg.connect(
            host=host or None,
            port=port,
            user=item.user or None,
            password=item.password or None,
            dbname=item.database,
            connect_timeout=8,
            options=options,
            application_name="Banco",
        )
        # After the first query Postgres does not let the transaction become a writing one.
        connection.execute("select 1")
        return connection
    except psycopg.Error as error:
        raise WorkbenchError(
            _("Connection failed: {error}").format(error=str(error).strip())
        ) from error


# --- structure -----------------------------------------------------------------------------------
TABLES = """
select n.nspname, c.relname,
  case c.relkind when 'v' then 'view' when 'm' then 'view' else 'table' end,
  greatest(c.reltuples, 0)::bigint
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where c.relkind in ('r', 'p', 'v', 'm', 'f') and not c.relispartition
  and n.nspname not in ('pg_catalog', 'information_schema') and n.nspname !~ '^pg_(toast|temp)'
order by 1, 2
"""
COLUMNS = """
select n.nspname, c.relname, a.attname, format_type(a.atttypid, a.atttypmod), not a.attnotnull,
  coalesce((select true from pg_index i
    where i.indrelid = c.oid and i.indisprimary and a.attnum = any(i.indkey)), false),
  (select fn.nspname || '.' || fc.relname || '.' || fa.attname from pg_constraint k
    join pg_class fc on fc.oid = k.confrelid join pg_namespace fn on fn.oid = fc.relnamespace
    join pg_attribute fa on fa.attrelid = k.confrelid and fa.attnum = k.confkey[1]
    where k.conrelid = c.oid and k.contype = 'f' and k.conkey[1] = a.attnum limit 1)
from pg_attribute a join pg_class c on c.oid = a.attrelid
join pg_namespace n on n.oid = c.relnamespace
where a.attnum > 0 and not a.attisdropped and c.relkind in ('r', 'p', 'v', 'm', 'f')
  and n.nspname not in ('pg_catalog', 'information_schema') and n.nspname !~ '^pg_(toast|temp)'
order by 1, 2, a.attnum
"""
INDEXES = """
select schemaname, tablename, indexname, indexdef from pg_indexes
where schemaname not in ('pg_catalog', 'information_schema') order by 1, 2, 3
"""


def schema(task: Task, key: str) -> list[dict[str, Any]]:
    item = target(task, key)
    if item.origin == "django" and item.engine == "sqlite" and not _file(task, item).is_file():
        return []  # Its file is born with the first migration.
    connection = connect(task, item)
    try:
        return _sqlite_schema(connection) if item.engine == "sqlite" else _pg_schema(connection)
    except (psycopg.Error, sqlite3.Error) as error:
        raise WorkbenchError(str(error).strip()) from error
    finally:
        connection.close()


def _pg_schema(connection: Any) -> list[dict[str, Any]]:
    tables: dict[tuple[str, str], dict[str, Any]] = {}
    for space, name, kind, rows in connection.execute(TABLES):
        tables[space, name] = {
            "schema": space,
            "name": name,
            "kind": kind,
            "rows": rows,
            "columns": [],
            "indexes": [],
        }
    for space, name, column, kind, null, primary, foreign in connection.execute(COLUMNS):
        if (space, name) in tables:
            tables[space, name]["columns"].append(
                {"name": column, "type": kind, "null": null, "pk": primary, "fk": foreign or ""}
            )
    for space, name, index, text in connection.execute(INDEXES):
        if (space, name) in tables:
            tables[space, name]["indexes"].append({"name": index, "text": text})
    return list(tables.values())


def _sqlite_schema(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    names = connection.execute(
        "select name, type from sqlite_master where type in ('table', 'view')"
        " and name not like 'sqlite_%' order by name"
    ).fetchall()
    tables = []
    for name, kind in names:
        quoted = '"' + name.replace('"', '""') + '"'
        foreign = {
            row[3]: f"main.{row[2]}.{row[4] or 'id'}"
            for row in connection.execute(f"pragma foreign_key_list({quoted})")
        }
        columns = [
            {
                "name": row[1],
                "type": row[2].lower(),
                "null": not row[3] and not row[5],
                "pk": bool(row[5]),
                "fk": foreign.get(row[1], ""),
            }
            for row in connection.execute(f"pragma table_info({quoted})")
        ]
        indexes = [
            {"name": row[0], "text": row[1] or ""}
            for row in connection.execute(
                "select name, sql from sqlite_master where type = 'index' and tbl_name = ?", (name,)
            )
        ]
        tables.append(
            {
                "schema": "main",
                "name": name,
                "kind": kind,
                "rows": -1,
                "columns": columns,
                "indexes": indexes,
            }
        )
    return tables


# --- queries --------------------------------------------------------------------------------------
@dataclass
class Running:
    """A connection busy with a query, or waiting for the user to confirm what it wrote."""

    task_id: int
    connection: Any
    engine: str
    timer: threading.Timer | None = None
    ended: threading.Event = field(default_factory=threading.Event)


_running: dict[str, Running] = {}
_lock = threading.Lock()


def show(value: Any) -> Any:
    if value is None or isinstance(value, bool | int):
        return value if not isinstance(value, int) or abs(value) < 2**53 else str(value)
    if isinstance(value, bytes | memoryview):
        raw = bytes(value)
        return f"\\x{raw[:200].hex()}{'…' if len(raw) > 200 else ''}"
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, dict | list) else str(value)
    return text if len(text) <= CELL else f"{text[:CELL]}…"


def statements(text: str) -> list[str]:
    found = [sqlparse.format(item, strip_comments=True).strip() for item in sqlparse.split(text)]
    return [item.rstrip(";").strip() for item in found if item.rstrip(";").strip()]


def refuse_escapes(todo: list[str]) -> None:
    """Every statement stays in one transaction: Banco opens it and the user closes it."""
    for statement in todo:
        first = re.match(r"\w+|\(", statement)
        if not first or first[0].upper() in ESCAPING:
            raise WorkbenchError(
                _(
                    "You cannot use “{statement}” here: Banco opens the transaction itself, "
                    "and you commit or roll it back at the end."
                ).format(statement=statement[:40])
            )


def _run(connection: Any, item: Target, statement: str) -> Any:
    if item.engine == "sqlite":
        return connection.execute(statement)
    # Prepared: Postgres refuses two commands in one text, so nothing hides behind the first word.
    return connection.execute(statement, prepare=True)


def execute(
    task: Task,
    key: str,
    text: str,
    token: str = "",
    *,
    limit: int = ROWS,
    types: bool = False,
    whole: bool = False,
) -> dict[str, Any]:
    """Run the statements in one transaction and return what each gives back."""
    item = target(task, key)
    todo = statements(text)
    if not todo:
        raise WorkbenchError(_("Write a query."))
    refuse_escapes(todo)
    connection = connect(task, item)
    running = Running(task.pk, connection, item.engine)
    with _lock:
        # Two with one name would hide each other: who waits for the first would never see its end.
        if not token or token in _running:
            token = uuid.uuid4().hex
        _running[token] = running
    results, wrote = [], False
    try:
        if item.engine == "sqlite":
            connection.execute("begin")
        for statement in todo:
            started = time.monotonic()
            cursor = _run(connection, item, statement)
            result = {"statement": statement[:300]} | _read(cursor, item, limit, whole)
            if types and cursor.description:
                result["types"] = _type_names(connection, cursor)
            first = re.match(r"\w+", statement)
            wrote = wrote or not first or first[0].upper() not in READING or not cursor.description
            result["ms"] = round((time.monotonic() - started) * 1000)
            results.append(result)
        pending = item.writable and _has_written(running, wrote)
        if pending:
            _wait(token, running)
        else:
            _finish(token, commit=False)
        return {"results": results, "pending": token if pending else ""}
    except (psycopg.Error, sqlite3.Error) as error:
        _finish(token, commit=False)
        raise WorkbenchError(_explain(error, item)) from error
    except BaseException:
        _finish(token, commit=False)
        raise


def _read(cursor: Any, item: Target, limit: int, whole: bool) -> dict[str, Any]:
    """What a statement gives back: its first rows, or how many it touched."""
    if not cursor.description:
        return {"columns": [], "rows": [], "count": cursor.rowcount}
    rows = cursor.fetchmany(limit + 1)
    return {
        "columns": [column[0] for column in cursor.description],
        "rows": [[value if whole else show(value) for value in row] for row in rows[:limit]],
        "more": len(rows) > limit,
        "total": cursor.rowcount if item.engine == "postgres" else -1,
    }


def _type_names(connection: Any, cursor: Any) -> list[tuple[str, str]]:
    """Column names with the names Postgres gives to their types, extensions included."""
    found = []
    for column in cursor.description:
        query = "select format_type(%s, null)"
        kind = connection.execute(query, [column.type_code]).fetchone()[0]
        found.append((column.name, kind))
    return found


def _has_written(running: Running, wrote: bool) -> bool:
    if running.engine == "sqlite":
        return wrote and running.connection.in_transaction
    if running.connection.info.transaction_status == psycopg.pq.TransactionStatus.IDLE:
        return False
    # Postgres knows for sure, functions with side effects included.
    query = "select pg_current_xact_id_if_assigned() is not null"
    return running.connection.execute(query).fetchone()[0]


def _is_refused_write(error: Exception) -> bool:
    """By its kind: the words may be in the name of a table, or in another language."""
    if isinstance(error, sqlite3.Error):
        code = getattr(error, "sqlite_errorcode", 0)  # The low byte is the kind, the rest the case.
        return code & 0xFF == sqlite3.SQLITE_READONLY
    return isinstance(error, psycopg.errors.ReadOnlySqlTransaction)


def _explain(error: Exception, item: Target) -> str:
    text = str(error).strip()
    if _is_refused_write(error):
        return _("The connection is read-only: to write, turn on writing.\n{text}").format(
            text=text
        )
    if isinstance(error, psycopg.errors.QueryCanceled):
        return _("Query stopped.\n{text}").format(text=text)
    return text


def _wait(token: str, running: Running) -> None:
    """Locks must not stay open forever because somebody went to lunch."""
    running.timer = threading.Timer(PENDING_SECONDS, _finish, [token], {"commit": False})
    running.timer.daemon = True
    running.timer.start()
    running.ended.set()


def _finish(token: str, commit: bool) -> bool:
    with _lock:
        running = _running.pop(token, None)
    if running is None:
        return False
    if running.timer:
        running.timer.cancel()
    try:
        if commit:
            running.connection.execute("commit")
        else:
            with suppress(psycopg.Error, sqlite3.Error):
                running.connection.execute("rollback")
    finally:
        running.connection.close()
        running.ended.set()
    return True


def _own(task: Task, token: str) -> Running:
    running = _running.get(token)
    if running is None or running.task_id != task.pk:
        raise WorkbenchError(
            _("The transaction is no longer open: after 5 minutes it is rolled back automatically.")
        )
    return running


def close(task: Task, token: str, commit: bool) -> None:
    """Save or discard a change: whole, so what is still running ends before, or is stopped.

    A page that was read again meanwhile knows the token, and not whether there was an answer.
    Saving waits as long as the query runs: SQLite sets no limit, and discarding is what stops it.
    """
    running = _own(task, token)
    while not commit and not running.ended.wait(0.2):
        cancel(task, token)  # Again: between two statements there is nothing to stop.
    running.ended.wait()
    if commit:
        _own(task, token)  # It has failed, or it changed nothing: nothing can be saved.
    try:
        _finish(token, commit)
    except (psycopg.Error, sqlite3.Error) as error:
        raise WorkbenchError(
            _("Commit of the transaction failed: {error}").format(error=str(error).strip())
        ) from error


def cancel(task: Task, token: str) -> None:
    running = _running.get(token)
    if running and running.task_id == task.pk and running.timer is None:
        stop = "interrupt" if running.engine == "sqlite" else "cancel"
        with suppress(psycopg.Error, sqlite3.Error):  # It has just ended by itself.
            getattr(running.connection, stop)()


def table_query(task: Task, key: str, data: dict[str, Any]) -> str:
    """The query behind a table view. Names are quoted, the filter is the user's own SQL."""
    item = target(task, key)
    space, name = str(data.get("schema", "")), str(data.get("table", ""))
    known = next((t for t in schema(task, key) if t["schema"] == space and t["name"] == name), None)
    if known is None:
        raise WorkbenchError(_("The table no longer exists: refresh the schema."))

    def quote(text: str) -> str:
        return '"' + text.replace('"', '""') + '"'

    columns = [
        f"ST_AsEWKT({quote(c['name'])}) AS {quote(c['name'])}"
        if re.match(r"(public\.)?(geometry|geography)", c["type"])
        else quote(c["name"])
        for c in known["columns"]
    ]
    source = quote(name) if item.engine == "sqlite" else f"{quote(space)}.{quote(name)}"
    query = f"SELECT {', '.join(columns)}\nFROM {source}"
    if where := str(data.get("where", "")).strip():
        query += f"\nWHERE {where}"
    names = {c["name"] for c in known["columns"]}
    if (order := str(data.get("order", ""))) in names:
        query += f"\nORDER BY {quote(order)}{' DESC' if data.get('descending') is True else ''}"
    elif primary := [quote(c["name"]) for c in known["columns"] if c["pk"]]:
        query += f"\nORDER BY {', '.join(primary)}"
    return f"{query}\nLIMIT 200 OFFSET {max(int(data.get('offset') or 0), 0)}"


def export(task: Task, key: str, text: str) -> str:
    """The rows of the last query as CSV. Those before it run too: they may decide what it reads."""
    todo = statements(text)
    if not todo:
        raise WorkbenchError(_("Write a query."))
    refuse_escapes(todo)
    item = target(task, key)
    item.writable = False
    connection = connect(task, item)
    try:
        for statement in todo:
            cursor = _run(connection, item, statement)
        if not cursor.description:
            raise WorkbenchError(_("This query returns no rows."))
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([column[0] for column in cursor.description])
        for row in cursor.fetchmany(CSV_ROWS):
            # A cell that starts like a formula would run in a spreadsheet.
            writer.writerow(
                [f"'{v}" if isinstance(v, str) and v[:1] in "=+-@\t" and v[:1] else v for v in row]
            )
        return output.getvalue()
    except (psycopg.Error, sqlite3.Error) as error:
        if _is_refused_write(error):
            why = _(
                "The CSV runs the text again, without writing: leave out what changes the data."
                "\n{text}"
            )
            raise WorkbenchError(why.format(text=str(error).strip())) from error
        raise WorkbenchError(_explain(error, item)) from error
    finally:
        connection.close()
