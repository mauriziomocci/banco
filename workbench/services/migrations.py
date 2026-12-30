"""What a Django migration would do to the database, read before it runs."""

import json
import re
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as lazy

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.interpreters import Interpreter
from workbench.services.shell import capture, project_env

MARK = "@@banco@@"
SCRIPT = r"""
import json
from django.db import DEFAULT_DB_ALIAS, connection
from django.db.migrations.executor import MigrationExecutor
executor = MigrationExecutor(connection)
plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
rows = {}
if connection.vendor == "postgresql":
    with connection.cursor() as cursor:
        cursor.execute("select relname, reltuples::bigint, pg_total_relation_size(oid) "
                       "from pg_class where relkind in ('r', 'p')")
        rows = {name: [count, size] for name, count, size in cursor.fetchall()}
found = []
for migration, backwards in plan:
    item = {"app": migration.app_label, "name": migration.name, "atomic": migration.atomic,
            "sql": "", "error": "",
            "python": any(type(op).__name__ == "RunPython" for op in migration.operations),
            "reversible": all(getattr(op, "reversible", True) for op in migration.operations)}
    try:
        with connection.schema_editor(collect_sql=True, atomic=migration.atomic) as editor:
            node = (migration.app_label, migration.name)
            state = executor.loader.project_state(node, at_end=False)
            migration.apply(state, editor, collect_sql=True)
        item["sql"] = "\n".join(editor.collected_sql)
    except Exception as error:
        item["error"] = f"{type(error).__name__}: {error}"
    found.append(item)
print("@@banco@@" + json.dumps({"vendor": connection.vendor, "rows": rows, "items": found}))
"""
NAME = r'(?:"?[\w$]+"?\.)?"?([\w$]+)"?'
BLOCKS_ALL = lazy("Blocks reads and writes")
BLOCKS_WRITES = lazy("Blocks writes")
NEW_TABLE = lazy("New table")
# pattern, lock, risk, why, what to do. The first that matches decides.
RULES: list[tuple[str, str, str, str, str]] = [
    (
        rf"CREATE (?:UNIQUE )?INDEX CONCURRENTLY .*? ON {NAME}",
        lazy("Does not block"),
        "ok",
        lazy("The index is built while the table stays in use."),
        "",
    ),
    (
        rf"CREATE (?:UNIQUE )?INDEX .*? ON {NAME}",
        BLOCKS_WRITES,
        "high",
        lazy("Building the index stops writes until it is finished."),
        lazy(
            "Use AddIndexConcurrently from django.contrib.postgres.operations, with atomic = False."
        ),
    ),
    (
        rf"ALTER TABLE {NAME} ALTER COLUMN .* TYPE ",
        BLOCKS_ALL,
        "high",
        lazy("Changing the type usually rewrites the whole table and its indexes."),
        lazy("Add a new column, copy the data in batches, then swap the two columns."),
    ),
    (
        rf"ALTER TABLE {NAME} ALTER COLUMN .* SET NOT NULL",
        BLOCKS_ALL,
        "high",
        lazy("Postgres reads the whole table to check that there are no NULLs."),
        lazy("First add a CHECK (column IS NOT NULL) NOT VALID and validate it separately."),
    ),
    (
        rf"ALTER TABLE {NAME} ADD CONSTRAINT .* NOT VALID",
        BLOCKS_ALL,
        "ok",
        lazy("The constraint applies only to new rows: the lock lasts a moment."),
        "",
    ),
    (
        rf"ALTER TABLE {NAME} VALIDATE CONSTRAINT",
        lazy("Does not block"),
        "ok",
        lazy("Reads the table without stopping writes."),
        "",
    ),
    (
        rf"ALTER TABLE {NAME} ADD CONSTRAINT .* (?:FOREIGN KEY|REFERENCES)",
        BLOCKS_WRITES,
        "medium",
        lazy("Checks all existing rows, blocking writes on the linked table too."),
        lazy(
            "On large tables, add the constraint as NOT VALID and validate it in a "
            "second migration."
        ),
    ),
    (
        rf"ALTER TABLE {NAME} ADD CONSTRAINT .* (?:UNIQUE|PRIMARY KEY|CHECK|EXCLUDE)",
        BLOCKS_ALL,
        "high",
        lazy("Checks all rows, and for UNIQUE also builds the index, with the table locked."),
        lazy(
            "For UNIQUE, create the index concurrently first; for CHECK, use NOT VALID "
            "and then validate."
        ),
    ),
    (
        rf"ALTER TABLE {NAME} ADD COLUMN .*"
        r"(?:gen_random_uuid|uuid_generate|clock_timestamp|random\(|nextval|SERIAL|IDENTITY|STORED)",
        BLOCKS_ALL,
        "high",
        lazy("The value differs for every row: Postgres rewrites the whole table."),
        lazy("Add the column empty and fill it in batches."),
    ),
    (
        rf"ALTER TABLE {NAME} ADD COLUMN .* REFERENCES",
        BLOCKS_ALL,
        "medium",
        lazy("The column comes with a constraint to another table: it briefly locks both."),
        "",
    ),
    (
        rf"ALTER TABLE {NAME} ADD COLUMN ",
        BLOCKS_ALL,
        "ok",
        lazy("Since Postgres 11 it is instant, even with a fixed default value."),
        "",
    ),
    (
        rf"ALTER TABLE {NAME} DROP COLUMN",
        BLOCKS_ALL,
        "high",
        lazy("The data is lost, and pods still running the old code start failing."),
        lazy(
            "First release the code that no longer uses the column, then drop it in "
            "another release."
        ),
    ),
    (
        rf"ALTER TABLE {NAME} RENAME",
        BLOCKS_ALL,
        "high",
        lazy("During the release, the old code still looks for the previous name."),
        lazy("If the service cannot be stopped, add the new one, copy, then remove the old one."),
    ),
    (
        rf"DROP TABLE (?:IF EXISTS )?{NAME}",
        BLOCKS_ALL,
        "high",
        lazy("The data is lost."),
        lazy("Check that no service uses it and that there is a backup."),
    ),
    (
        rf"DROP INDEX (?:CONCURRENTLY )?(?:IF EXISTS )?{NAME}",
        BLOCKS_ALL,
        "ok",
        lazy("Immediate."),
        "",
    ),
    (
        rf"CREATE TABLE (?:IF NOT EXISTS )?{NAME}",
        NEW_TABLE,
        "ok",
        lazy("Nothing uses it."),
        "",
    ),
    (
        rf"(?:UPDATE|DELETE FROM) {NAME}",
        lazy("Locks the affected rows"),
        "medium",
        lazy("Holds the locks until the end of the migration."),
        lazy("With many rows, work in batches, in a non-atomic migration."),
    ),
    (
        rf"ALTER TABLE {NAME} ",
        BLOCKS_ALL,
        "ok",
        lazy("A short change, but it must wait for the queries already running."),
        "",
    ),
]
COMPILED = [(re.compile(rule[0], re.IGNORECASE | re.DOTALL), *rule[1:]) for rule in RULES]


def judge(sql: str, vendor: str, rows: dict[str, list[int]]) -> list[dict[str, Any]]:
    """What each statement locks and why it matters."""
    created: set[str] = set()
    found = []
    for raw in re.split(r";\s*(?:\n|$)", sql):
        statement = "\n".join(
            line for line in raw.split("\n") if not line.strip().startswith("--")
        ).strip()
        if not statement or statement.upper() in {"BEGIN", "COMMIT"}:
            continue
        row = {"sql": statement, "lock": "", "risk": "ok", "why": "", "fix": "", "table": ""}
        if vendor == "postgresql":
            for pattern, lock, risk, why, fix in COMPILED:
                if not (match := pattern.search(statement)):
                    continue
                table = match[1]
                count, size = rows.get(table, [-1, 0])
                if lock is NEW_TABLE:
                    created.add(table)
                elif table in created:
                    risk, lock, why, fix = (
                        "ok",
                        NEW_TABLE,
                        _("Created here: nothing uses it."),
                        "",
                    )
                row |= {"lock": lock, "risk": risk, "why": why, "fix": fix, "table": table}
                row |= {"rows": count, "size": size}
                break
        found.append(row)
    return found


def pending(task: Task) -> dict[str, Any]:
    root = Path(task.worktree)
    if not (root / "manage.py").is_file():
        return {"django": False, "vendor": "", "items": []}
    interpreter = Interpreter(task)
    command = interpreter.wrap([interpreter.python(), "manage.py", "shell", "-c", SCRIPT])
    result = capture(command, root, env=project_env(task.project.path, task.worktree), timeout=120)
    line = next((row for row in result.stdout.splitlines() if row.startswith(MARK)), "")
    if not line:
        detail = (result.stderr or result.stdout).strip()[-2000:]
        raise WorkbenchError(detail or _("Django is not responding."))
    data = json.loads(line.removeprefix(MARK))
    ranks = {"ok": 0, "medium": 1, "high": 2}
    for item in data["items"]:
        item["statements"] = judge(item.pop("sql"), data["vendor"], data["rows"])
        risks = [row["risk"] for row in item["statements"]]
        item["risk"] = max(risks, key=ranks.__getitem__, default="ok")
    return {"django": True, "vendor": data["vendor"], "items": data["items"]}
