"""What a Django migration would do to the database, read before it runs."""

import json
import re
from pathlib import Path
from typing import Any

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
BLOCKS_ALL = "Blocca letture e scritture"
BLOCKS_WRITES = "Blocca le scritture"
# pattern, lock, risk, why, what to do. The first that matches decides.
RULES: list[tuple[str, str, str, str, str]] = [
    (
        rf"CREATE (?:UNIQUE )?INDEX CONCURRENTLY .*? ON {NAME}",
        "Non blocca",
        "ok",
        "L'indice si costruisce mentre la tabella resta in uso.",
        "",
    ),
    (
        rf"CREATE (?:UNIQUE )?INDEX .*? ON {NAME}",
        BLOCKS_WRITES,
        "high",
        "Costruire l'indice ferma le scritture finché non è finito.",
        "Usa AddIndexConcurrently da django.contrib.postgres.operations, con atomic = False.",
    ),
    (
        rf"ALTER TABLE {NAME} ALTER COLUMN .* TYPE ",
        BLOCKS_ALL,
        "high",
        "Cambiare tipo di solito riscrive tutta la tabella e i suoi indici.",
        "Aggiungi una colonna nuova, copia i dati a blocchi, poi scambia le due colonne.",
    ),
    (
        rf"ALTER TABLE {NAME} ALTER COLUMN .* SET NOT NULL",
        BLOCKS_ALL,
        "high",
        "Postgres legge tutta la tabella per controllare che non ci siano NULL.",
        "Prima aggiungi un CHECK (colonna IS NOT NULL) NOT VALID e validalo a parte.",
    ),
    (
        rf"ALTER TABLE {NAME} ADD CONSTRAINT .* NOT VALID",
        BLOCKS_ALL,
        "ok",
        "Il vincolo vale solo per le righe nuove: il blocco dura un attimo.",
        "",
    ),
    (
        rf"ALTER TABLE {NAME} VALIDATE CONSTRAINT",
        "Non blocca",
        "ok",
        "Legge la tabella senza fermare le scritture.",
        "",
    ),
    (
        rf"ALTER TABLE {NAME} ADD CONSTRAINT .* (?:FOREIGN KEY|REFERENCES)",
        BLOCKS_WRITES,
        "medium",
        "Controlla tutte le righe esistenti, bloccando le scritture anche sulla tabella collegata.",
        "Su tabelle grandi aggiungi il vincolo NOT VALID e validalo in una seconda migrazione.",
    ),
    (
        rf"ALTER TABLE {NAME} ADD CONSTRAINT .* (?:UNIQUE|PRIMARY KEY|CHECK|EXCLUDE)",
        BLOCKS_ALL,
        "high",
        "Controlla tutte le righe, e per UNIQUE costruisce anche l'indice, a tabella ferma.",
        "Per UNIQUE crea prima l'indice in modo concorrente; per CHECK usa NOT VALID e poi valida.",
    ),
    (
        rf"ALTER TABLE {NAME} ADD COLUMN .*"
        r"(?:gen_random_uuid|uuid_generate|clock_timestamp|random\(|nextval|SERIAL|IDENTITY|STORED)",
        BLOCKS_ALL,
        "high",
        "Il valore cambia per ogni riga: Postgres riscrive tutta la tabella.",
        "Aggiungi la colonna vuota e riempila a blocchi.",
    ),
    (
        rf"ALTER TABLE {NAME} ADD COLUMN .* REFERENCES",
        BLOCKS_ALL,
        "medium",
        "La colonna nasce con un vincolo verso un'altra tabella: blocca per poco tutte e due.",
        "",
    ),
    (
        rf"ALTER TABLE {NAME} ADD COLUMN ",
        BLOCKS_ALL,
        "ok",
        "Da Postgres 11 è immediato, anche con un valore predefinito fisso.",
        "",
    ),
    (
        rf"ALTER TABLE {NAME} DROP COLUMN",
        BLOCKS_ALL,
        "high",
        "I dati si perdono, e i pod ancora con il codice vecchio vanno in errore.",
        "Prima rilascia il codice che non usa più la colonna, poi toglila con un altro rilascio.",
    ),
    (
        rf"ALTER TABLE {NAME} RENAME",
        BLOCKS_ALL,
        "high",
        "Durante il rilascio il codice vecchio cerca ancora il nome di prima.",
        "Se il servizio non si può fermare, aggiungi il nuovo, copia, poi togli il vecchio.",
    ),
    (
        rf"DROP TABLE (?:IF EXISTS )?{NAME}",
        BLOCKS_ALL,
        "high",
        "I dati si perdono.",
        "Controlla che nessun servizio la usi e che ci sia un backup.",
    ),
    (rf"DROP INDEX (?:CONCURRENTLY )?(?:IF EXISTS )?{NAME}", BLOCKS_ALL, "ok", "Immediato.", ""),
    (rf"CREATE TABLE (?:IF NOT EXISTS )?{NAME}", "Tabella nuova", "ok", "Nessuno la usa.", ""),
    (
        rf"(?:UPDATE|DELETE FROM) {NAME}",
        "Blocca le righe toccate",
        "medium",
        "Tiene i blocchi fino alla fine della migrazione.",
        "Con molte righe lavora a blocchi, in una migrazione non atomica.",
    ),
    (
        rf"ALTER TABLE {NAME} ",
        BLOCKS_ALL,
        "ok",
        "Modifica breve, ma deve aspettare le query già in corso.",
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
                if lock == "Tabella nuova":
                    created.add(table)
                elif table in created:
                    risk, lock, why, fix = "ok", "Tabella nuova", "Creata qui: nessuno la usa.", ""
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
    result = capture(command, root, env=project_env(task.project.path), timeout=120)
    line = next((row for row in result.stdout.splitlines() if row.startswith(MARK)), "")
    if not line:
        detail = (result.stderr or result.stdout).strip()[-2000:]
        raise WorkbenchError(detail or "Django non risponde.")
    data = json.loads(line.removeprefix(MARK))
    ranks = {"ok": 0, "medium": 1, "high": 2}
    for item in data["items"]:
        item["statements"] = judge(item.pop("sql"), data["vendor"], data["rows"])
        risks = [row["risk"] for row in item["statements"]]
        item["risk"] = max(risks, key=ranks.__getitem__, default="ok")
    return {"django": True, "vendor": data["vendor"], "items": data["items"]}
