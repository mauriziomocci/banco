"""Database client: read-only by default, writes confirmed, passwords never shown."""

import json
import os
import sqlite3
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

import psycopg
import pytest

from tests.test_editor import FRONTEND, in_node
from tests.test_editor import pytestmark as needs_page
from workbench.errors import WorkbenchError
from workbench.models import Database, Integration, Project
from workbench.services import databases, integrations, vault

pytestmark = pytest.mark.django_db(transaction=True)
# For example BANCO_TEST_POSTGRES=127.0.0.1:5544:banco:secret:postgres
POSTGRES = os.environ.get("BANCO_TEST_POSTGRES", "")
needs_postgres = pytest.mark.skipif(not POSTGRES, reason="BANCO_TEST_POSTGRES is not set")


@pytest.fixture
def do(api, task):
    def call(action: str, expected: int = 200, **data):
        body = {"action": action, **data}
        response = api.post(f"/api/tasks/{task.pk}/databases/", body, format="json")
        assert response.status_code == expected, response.json()
        return response.json()

    return call


@pytest.fixture
def sqlite(do, task):
    path = f"{task.worktree}/app.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """create table line (id integer primary key, name text not null);
            create table ticket (id integer primary key, code text, line_id integer
                references line (id));
            create index ticket_code on ticket (code);
            insert into line values (1, 'LA'), (2, 'LB');
            insert into ticket values (1, 'T-1', 1), (2, null, 2);"""
        )
    found = do("save", name="Locale", engine="sqlite", database="app.db")["connections"]
    return found[0]["key"]


def test_schema_and_reading(do, sqlite) -> None:
    line, ticket = do("schema", connection=sqlite)
    assert line["columns"][0] == {
        "name": "id",
        "type": "integer",
        "null": False,
        "pk": True,
        "fk": "",
    }
    assert ticket["columns"][2]["fk"] == "main.line.id"
    assert ticket["indexes"][0]["name"] == "ticket_code"
    data = do("run", connection=sqlite, sql="select * from ticket; -- note\nselect 1 as one;")
    assert data["results"][0]["rows"] == [[1, "T-1", 1], [2, None, 2]]
    assert data["results"][1]["columns"] == ["one"]
    assert not data["pending"]


def test_read_only_until_asked_then_confirmed(do, sqlite, task) -> None:
    change = "update line set name = 'X' where id = 1"
    assert "read-only: to write" in str(do("run", 409, connection=sqlite, sql=change))
    do("write", connection=sqlite, writable=True)

    def names() -> list:
        with sqlite3.connect(f"{task.worktree}/app.db") as connection:
            return [row[0] for row in connection.execute("select name from line order by id")]

    data = do("run", connection=sqlite, sql=change)
    assert data["results"][0]["count"] == 1
    assert data["pending"] and names() == ["LA", "LB"]
    do("rollback", token=data["pending"])
    assert names() == ["LA", "LB"]
    token = do("run", connection=sqlite, sql=change)["pending"]
    do("commit", token=token)
    assert names() == ["X", "LB"]
    do("commit", 409, token=token)
    assert not do("run", connection=sqlite, sql="select 1")["pending"]


def test_a_failed_statement_undoes_the_others(do, sqlite) -> None:
    do("write", connection=sqlite, writable=True)
    do("run", 409, connection=sqlite, sql="delete from ticket; select * from missing")
    rows = do("run", connection=sqlite, sql="select count(*) from ticket")["results"][0]["rows"]
    assert rows == [[2]]


def test_table_view_and_export(do, sqlite) -> None:
    view = do(
        "table",
        connection=sqlite,
        schema="main",
        table="ticket",
        where="id > 0",
        order="id",
        descending=True,
    )
    assert view["results"][0]["rows"][0][0] == 2
    do("table", 409, connection=sqlite, schema="main", table='ticket"; drop table line; --')
    text = do("csv", connection=sqlite, sql="select 1 as a, '=1+1' as b")["csv"]
    assert text == "a,b\r\n1,'=1+1\r\n"


def test_what_cannot_be_exported(do, sqlite) -> None:
    for sql, reason in (
        ("pragma cache_size = 100", "returns no rows"),
        ("select * from missing", "no such table"),
        ("insert into line values (3, 'LC') returning id", "leave out what changes the data"),
    ):
        assert reason in do("csv", 409, connection=sqlite, sql=sql)["detail"]
    assert "refresh the schema" in do("table", 409, connection=sqlite, table="gone")["detail"]


def test_values_as_they_are_shown() -> None:
    long = "x" * (databases.CELL + 1)
    for value, shown in (
        (None, None),
        (True, True),
        (2**53, str(2**53)),  # a page would round it
        (2**53 - 1, 2**53 - 1),
        (b"\x00\xff", "\\x00ff"),
        (b"a" * 201, f"\\x{'61' * 200}…"),
        ({"à": [1]}, '{"à": [1]}'),
        (long, f"{long[:-1]}…"),
        (long[:-1], long[:-1]),
    ):
        assert databases.show(value) == shown


def in_page(name: str, *values: object) -> Any:
    """What a function of the page that writes queries answers."""
    source = json.dumps((FRONTEND / "src/sql.ts").as_uri())
    call = f"{name}({', '.join(json.dumps(value) for value in values)})"
    return in_node(f"import {{ {name} }} from {source}; console.log(JSON.stringify({call}));")


def query_of(row: list, index: int, engine: str = "postgres") -> str | None:
    """The query that the page prepares for a cell of the table `note`."""
    columns = [{"name": name, "type": "", "pk": name == "id"} for name in ("id", "body", "other")]
    schema = "main" if engine == "sqlite" else "public"
    table = {"schema": schema, "name": "note", "columns": columns}
    return in_page("changeOf", table, row, index, engine)


@needs_page
@pytest.mark.parametrize("engine", ["postgres", "sqlite"])
@pytest.mark.parametrize("value", ["a" * 5001, "\U0001f68b" * 5001, b"a" * 201, ["a" * 5000]])
def test_a_value_shown_in_part_does_not_go_into_a_query(value, engine) -> None:
    cut = databases.show(value)
    assert query_of([1, cut, "x"], 1, engine) is None
    assert query_of([cut, "x", "x"], 1, engine) is None
    assert (
        query_of([1, cut, "it's"], 2, engine) == "UPDATE note\nSET other = 'it''s'\nWHERE id = 1;"
    )


@needs_page
@pytest.mark.parametrize("engine", ["postgres", "sqlite"])
@pytest.mark.parametrize(
    "value", ["a" * 5000, "\U0001f68b" * 5000, "a" * 4999 + "\u2026", b"a" * 200]
)
def test_a_value_shown_whole_does(value, engine) -> None:
    shown = databases.show(value)
    query = f"UPDATE note\nSET body = '{shown}'\nWHERE id = 1;"
    unclear = engine == "sqlite" and isinstance(value, bytes)
    assert query_of([1, shown, "x"], 1, engine) == (None if unclear else query)
    # As the key of the row, to change another cell.
    by_key = f"UPDATE note\nSET body = 'x'\nWHERE id = '{shown}';"
    assert query_of([shown, "x", "x"], 1, engine) == (None if unclear else by_key)


def queries_of_first_row(do, key: str, engine: str, schema: str) -> dict[str, str | None]:
    """For each column of the table `odd`, the query that the page prepares."""
    table = next(t for t in do("schema", connection=key) if t["name"] == "odd")
    row = do("table", connection=key, schema=schema, table="odd")["results"][0]["rows"][0]
    names = [column["name"] for column in table["columns"]]
    return {name: in_page("changeOf", table, row, at, engine) for at, name in enumerate(names)}


@needs_page
def test_a_prepared_query_keeps_the_value_and_its_kind_in_sqlite(do, sqlite, task) -> None:
    """Run as it is, it changes nothing: SQLite keeps bytes, text and numbers apart."""
    values = {
        "id integer primary key": 1,
        "word": "it's",
        "body text": "plain",
        "price real": 0.1,
        "large integer": 2**60,
        # The page sees the same text for these and for something else: it writes no query.
        "raw blob": b"ab",
        "none_at_all blob": b"",
        "bare": b"cd",
        "text_in_blob blob": "\\x6162",
        "text_in_bare": "\\x6162",
        "text_in_number integer": "\\x6162",
        "endless real": float("-inf"),
        "word_in_real real": "inf",
        "untyped": 0.1,
        "digits blob": "12",
        "bytes_in_text varchar(9)": b"ef",
        "looks_like_bytes text": "\\x6162",
    }
    names = [column.split()[0] for column in values]
    everything = ", ".join(f"{name}, typeof({name})" for name in names)
    with sqlite3.connect(f"{task.worktree}/app.db") as connection:
        connection.execute(f"create table odd ({', '.join(values)})")
        marks = ", ".join("?" * len(values))
        connection.execute(f"insert into odd values ({marks})", list(values.values()))
        connection.commit()
        before = connection.execute(f"select {everything} from odd").fetchall()
        queries = queries_of_first_row(do, sqlite, "sqlite", "main")
        assert [name for name, query in queries.items() if query is None] == names[5:]
        for query in filter(None, queries.values()):
            assert connection.execute(query).rowcount == 1, query
        assert connection.execute(f"select {everything} from odd").fetchall() == before


@needs_page
@needs_postgres
def test_a_prepared_query_keeps_the_value_and_its_kind_in_postgres(do, postgres) -> None:
    do("write", connection=postgres, writable=True)
    make = """create table shop.odd (id bytea primary key, raw bytea, body text, price float8);
        insert into shop.odd values ('\\x0102', '\\x6162', '\\x6162', 0.1)"""
    do("commit", token=do("run", connection=postgres, sql=make)["pending"])

    def stored() -> list:
        return do("run", connection=postgres, sql="select * from shop.odd")["results"][0]["rows"]

    before = stored()
    for query in queries_of_first_row(do, postgres, "postgres", "shop").values():
        changed = do("run", connection=postgres, sql=query)
        assert changed["results"][0]["count"] == 1
        do("commit", token=changed["pending"])
    assert stored() == before


@needs_page
def test_the_csv_is_that_of_the_rows_on_screen(do, sqlite) -> None:
    """The server gives back the start of each statement: the query is the one that was sent."""

    def exported(query: str) -> str:
        sql = in_page("rowsOf", query, False)
        return do("csv", connection=sqlite, sql=sql)["csv"]

    # Its first 300 characters are a query too, with another result.
    short, long = "select 1 as a", f"select 2 as b where 1 = 1{' or 1 = 1' * 40}"
    assert exported(short) == exported(f"{long}; {short}") == "a\r\n1\r\n"
    assert exported(long) == exported(f"{short}; {long};") == "b\r\n2\r\n"
    assert exported("select 1 as a limit 10 offset 0") == "a\r\n1\r\n"
    view = do("table", connection=sqlite, schema="main", table="line")["sql"]
    assert in_page("rowsOf", view, True) == view.removesuffix("\nLIMIT 200 OFFSET 0")


def test_a_missing_table_is_not_taken_for_a_refused_write(do, sqlite) -> None:
    """What was refused is told by the kind of the error, and not by its words."""
    for action in ("run", "csv"):
        told = do(action, 409, connection=sqlite, sql='select * from "read-only"')["detail"]
        assert told == "no such table: read-only"
    other_language = psycopg.errors.ReadOnlySqlTransaction("transazione in sola lettura")
    assert databases._is_refused_write(other_language)


def test_the_csv_runs_all_the_text_and_writes_nothing(do, sqlite, task) -> None:
    do("write", connection=sqlite, writable=True)
    change = "update line set name = 'X'; select name from line"
    told = do("csv", 409, connection=sqlite, sql=change)["detail"]
    assert "without writing" in told and "attempt to write a readonly database" in told
    pragma = "select 1; pragma user_version = 1"
    assert "without writing" in str(do("csv", 409, connection=sqlite, sql=pragma))
    without_rows = "select 1; create temp table other (id integer)"
    assert "no rows" in str(do("csv", 409, connection=sqlite, sql=without_rows))
    assert "Write a query" in str(do("csv", 409, connection=sqlite, sql=" -- nothing"))
    do("csv", 409, connection=sqlite, sql="select 1; commit")
    with sqlite3.connect(f"{task.worktree}/app.db") as connection:
        assert connection.execute("select name from line").fetchall() == [("LA",), ("LB",)]
        assert connection.execute("pragma user_version").fetchone() == (0,)
    assert may_write(task, sqlite)


@needs_postgres
def test_the_csv_has_the_rows_of_the_schema_on_screen(do, postgres) -> None:
    do("write", connection=postgres, writable=True)
    text = "set search_path to shop; select name from line"
    assert do("csv", connection=postgres, sql=text)["csv"] == "name\r\nLA\r\n"
    hidden = "set default_transaction_read_only = off; select shop.touch()"
    assert "without writing" in str(do("csv", 409, connection=postgres, sql=hidden))
    count = do("run", connection=postgres, sql="select count(*) from shop.line")
    assert count["results"][0]["rows"] == [[1]]


def test_production_needs_its_name(do, sqlite) -> None:
    body = {"name": "shop-prod", "engine": "sqlite", "database": "app.db", "connection": sqlite}
    do("save", **body)
    do("write", 409, connection=sqlite, writable=True)
    data = do("write", connection=sqlite, writable=True, confirm="shop-prod")
    assert data["connections"][0]["writable"]


@needs_page
def test_the_page_forgets_a_change_when_the_server_does() -> None:
    source = json.dumps((FRONTEND / "src/sql.ts").as_uri())
    kept = in_node(f"import {{ PENDING_MS }} from {source}; console.log(PENDING_MS);")
    assert kept == databases.PENDING_SECONDS * 1000


def may_write(task, key: str) -> bool:
    return databases.target(task, key).writable


def test_writing_does_not_follow_a_connection_to_another_database(do, sqlite, task, make_task):
    """Production needs its name typed also when a connection that may write is moved there."""
    second = make_task(title="Second")
    do("write", connection=sqlite, writable=True)
    assert not may_write(second, sqlite)
    databases.set_writable(second, sqlite, True, "")
    body = {"name": "Locale", "engine": "sqlite", "database": "app.db", "connection": sqlite}
    data = do("save", **(body | {"database": "production.db"}))
    assert [item["writable"] for item in data["connections"]] == [False]
    assert not may_write(second, sqlite)
    do("write", 409, connection=sqlite, writable=True)
    # Nobody turned it on again.
    do("save", **body)
    assert not may_write(task, sqlite) and not may_write(second, sqlite)


def test_writing_can_be_turned_off(do, sqlite) -> None:
    do("write", connection=sqlite, writable=True)
    data = do("write", connection=sqlite, writable=False)
    assert [item["writable"] for item in data["connections"]] == [False]
    do("run", 409, connection=sqlite, sql="delete from ticket")


@pytest.mark.parametrize(
    "change",
    [
        {"name": "shop-prod"},
        {"database": "other"},
        {"host": "db.example.com"},
        {"port": 5433},
        {"user": "admin"},
        {"engine": "sqlite"},
    ],
)
def test_writing_was_allowed_there_and_nowhere_else(do, task, change) -> None:
    body = {"name": "A", "engine": "postgres", "database": "d", "host": "h", "user": "u"}
    key = do("save", **body)["connections"][0]["key"]
    do("write", connection=key, writable=True)
    assert may_write(task, key)
    do("save", **(body | change | {"connection": key}))
    assert not may_write(task, key)


def test_a_new_connection_with_the_number_of_a_removed_one_is_read_only(do, sqlite, task) -> None:
    do("write", connection=sqlite, writable=True)
    do("remove", connection=sqlite)
    values = {"name": "New", "engine": "sqlite", "database": "new.db"}
    Database.objects.create(pk=int(sqlite), project=task.project, **values)
    assert not may_write(task, sqlite)


def test_writing_does_not_follow_the_settings_of_django(do, task, monkeypatch) -> None:
    value = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "shop",
        "USER": "u",
        "PASSWORD": "",
        "HOST": "localhost",
        "PORT": "",
    }
    monkeypatch.setattr(databases, "django_settings", lambda task: {"default": value})
    do("write", connection="django:default", writable=True)
    assert may_write(task, "django:default")
    value["HOST"] = "prod.example.com"
    assert not may_write(task, "django:default")
    value["HOST"] = "localhost"
    assert not may_write(task, "django:default")


def test_passwords_stay_on_the_server(do, home) -> None:
    body = {"name": "A", "engine": "postgres", "database": "d", "host": "h", "password": "s3cret"}
    data = do("save", **body)
    key = data["connections"][0]["key"]
    assert "s3cret" not in str(data)
    assert vault.get(f"database:{key}") == "s3cret"
    assert (home / "keys.json").stat().st_mode & 0o077 == 0
    do("save", **(body | {"password": "", "name": "B", "connection": key}))
    assert vault.get(f"database:{key}") == "s3cret"
    do("save", **(body | {"password": "", "host": "elsewhere", "connection": key}))
    assert vault.get(f"database:{key}") == ""
    do("remove", connection=key)
    assert not Database.objects.exists()


def test_django_databases_are_found(do, api, task, monkeypatch) -> None:
    value = {
        "ENGINE": "django.contrib.gis.db.backends.postgis",
        "NAME": "shop",
        "USER": "u",
        "PASSWORD": "hidden",
        "HOST": "db.example.com",
        "PORT": "",
    }
    monkeypatch.setattr(databases, "django_settings", lambda task: {"default": value})
    data = api.get(f"/api/tasks/{task.pk}/databases/").json()
    found = data["connections"][0]
    assert (found["key"], found["engine"], found["port"]) == ("django:default", "postgres", 5432)
    assert "hidden" not in str(data)


def test_the_server_of_a_compose_file_is_reached_where_it_publishes(
    task, tmp_path, monkeypatch
) -> None:
    place = ("db", 5432)
    assert databases.published(task, *place) == place  # no Compose file: the name is a real one
    Path(task.worktree, "compose.yaml").write_text("services: {db: {image: postgres}}\n")
    for host in ("", "localhost", "127.0.0.1", "db.example.com"):
        assert databases.published(task, host, 5432) == (host, 5432)
    program, told = tmp_path / "docker", tmp_path / "told"
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    asked = f"-f compose.yaml port db 5432\ncompose -p {task.docker_name} -f compose.yaml port db"

    def answering(body: str) -> None:
        program.write_text(f'#!/bin/sh\necho "$@" >> "{told}"\n{body}\n')
        program.chmod(0o755)

    answering('case "$*" in *" -p "*) echo 0.0.0.0:49153; echo "[::]:49153" ;; esac')
    assert databases.published(task, *place) == ("127.0.0.1", 49153)
    assert asked in told.read_text()  # started by hand first, then by Banco
    for silent in ("exit 1", "echo no container; exit 1", "true"):
        answering(silent)
        with pytest.raises(WorkbenchError, match=r"db is a Docker Compose .* publishes port 5432"):
            databases.published(task, *place)


def test_settings_that_cannot_be_read_are_told(do, api, task) -> None:
    Path(task.worktree, "manage.py").write_text("raise SystemExit('no such settings')\n")
    shown = api.get(f"/api/tasks/{task.pk}/databases/").json()
    assert shown["connections"] == []
    assert shown["problem"].startswith("Cannot read DATABASES:") and "no such" in shown["problem"]
    failed = do("schema", 409, connection="django:default")
    assert "no such settings" in failed["detail"]
    assert do("schema", 409, connection="77")["detail"] == "Connection not found."


def test_a_new_django_project_has_no_tables_and_no_error(do, task, monkeypatch) -> None:
    """Its SQLite file is born with the first migration. A saved path that is wrong is an error."""
    empty = dict.fromkeys(("USER", "PASSWORD", "HOST", "PORT"), "")
    name = f"{task.worktree}/db.sqlite3"
    value = {"ENGINE": "django.db.backends.sqlite3", "NAME": name, **empty}
    monkeypatch.setattr(databases, "django_settings", lambda task: {"default": value})
    assert do("schema", connection="django:default") == []
    [saved] = do("save", name="Wrong", engine="sqlite", database="gone.db")["connections"][1:]
    assert "gone.db" in do("schema", 409, connection=saved["key"])["detail"]


# --- PostgreSQL ------------------------------------------------------------------------------
@pytest.fixture
def postgres(do):
    host, port, user, password, database = POSTGRES.split(":")
    body = {"host": host, "port": int(port), "user": user, "password": password}
    key = do("save", name="PG", engine="postgres", database=database, **body)["connections"][0]
    do("write", connection=key["key"], writable=True)
    setup = """drop schema if exists shop cascade; create schema shop;
        create table shop.line (id serial primary key, name text not null, meta jsonb);
        create table shop.ticket (id bigserial primary key, price numeric(8, 2),
            line_id int references shop.line (id), at timestamptz default now());
        create function shop.touch() returns int language plpgsql as $$
            begin insert into shop.line (name) values ('f;x'); return 1; end; $$;
        insert into shop.line (name, meta) values ('LA', '{"a": "è"}');"""
    do("commit", token=do("run", connection=key["key"], sql=setup)["pending"])
    do("write", connection=key["key"], writable=False)
    return key["key"]


@needs_postgres
def test_postgres_schema_and_values(do, postgres) -> None:
    tables = {t["name"]: t for t in do("schema", connection=postgres) if t["schema"] == "shop"}
    columns = {c["name"]: c for c in tables["ticket"]["columns"]}
    assert columns["price"]["type"] == "numeric(8,2)"
    assert columns["line_id"]["fk"] == "shop.line.id"
    assert tables["line"]["columns"][0]["pk"]
    row = do("table", connection=postgres, schema="shop", table="line")["results"][0]["rows"][0]
    assert row == [1, "LA", '{"a": "è"}']


@needs_postgres
def test_postgres_guards_writes_hidden_in_functions(do, postgres) -> None:
    call = "select shop.touch()"
    assert "read-only: to write" in str(do("run", 409, connection=postgres, sql=call))
    do("write", connection=postgres, writable=True)
    data = do("run", connection=postgres, sql=call)
    assert data["pending"]
    do("rollback", token=data["pending"])
    count = do("run", connection=postgres, sql="select count(*) from shop.line")
    assert count["results"][0]["rows"] == [[1]]
    assert not count["pending"]


@needs_postgres
def test_postgres_query_can_be_stopped(do, postgres, task) -> None:
    answers = []

    def run() -> None:
        try:
            databases.execute(task, postgres, "select pg_sleep(20)", "tok")
        except Exception as error:
            answers.append(str(error))

    thread = threading.Thread(target=run)
    started = time.monotonic()
    thread.start()
    time.sleep(1)
    databases.cancel(task, "tok")
    thread.join(10)
    assert "stopped" in answers[0]
    assert time.monotonic() - started < 8


SLOW = """with recursive c (n) as (select 1 union all select n + 1 from c where n < {0})
    select max(n) from c"""


@pytest.fixture
def asked(do, task, sqlite):
    """A change that still runs, asked by a page that is gone: its thread, and what it answers."""
    do("write", connection=sqlite, writable=True)
    threads = []

    def ask(
        size: int, change: str = "update line set name = 'new'"
    ) -> tuple[threading.Thread, list]:
        text = f"{change} where id = 1; {SLOW.format(size)}; {change} where id = 2"
        answers = []

        def run() -> None:
            try:
                answers.append(databases.execute(task, sqlite, text, "tok"))
            except Exception as error:
                answers.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        threads.append(thread)
        while thread.is_alive() and "tok" not in databases._running:
            time.sleep(0.01)
        time.sleep(0.2)
        return thread, answers

    yield ask
    for thread in threads:
        thread.join(30)


def test_two_queries_do_not_share_a_name(task, asked, sqlite) -> None:
    """The second hid the first, and who asked to discard it waited for ever."""
    thread, _answers = asked(40_000_000, "select name from line")
    first = databases._running["tok"]
    text = "update line set name = 'new' where id = 1"
    own = databases.execute(task, sqlite, text, "tok")["pending"]
    assert own not in {"", "tok"} and databases._running.get("tok") is first
    databases.close(task, "tok", commit=False)
    thread.join(20)
    assert not thread.is_alive() and "tok" not in databases._running
    databases.close(task, own, commit=True)
    assert _lines(task)[0] == "new"


def _lines(task) -> list[str]:
    with sqlite3.connect(f"{task.worktree}/app.db") as connection:
        return [row[0] for row in connection.execute("select name from line order by id")]


def test_a_change_that_still_runs_is_saved_whole_when_it_ends(do, task, asked, monkeypatch) -> None:
    read = databases._read
    monkeypatch.setattr(databases, "_read", lambda *args: (time.sleep(0.5), read(*args))[1])
    thread, answers = asked(1)  # The page asks to save between one statement and the next.
    do("commit", token="tok")
    thread.join(20)
    assert _lines(task) == ["new", "new"], answers


def test_a_change_that_still_runs_is_stopped_when_it_is_discarded(do, task, asked) -> None:
    started = time.monotonic()
    thread, answers = asked(40_000_000)
    do("rollback", token="tok")
    thread.join(20)
    assert time.monotonic() - started < 5
    assert "stopped" in str(answers[0]) or "interrupted" in str(answers[0])
    assert _lines(task) == ["LA", "LB"]


def test_a_query_that_changes_nothing_is_not_said_to_be_saved(do, task, asked) -> None:
    thread, answers = asked(6_000_000, "select name from line")
    assert "no longer open" in do("commit", 409, token="tok")["detail"]
    thread.join(20)
    assert not answers[0]["pending"]


@needs_postgres
def test_postgres_waits_for_a_change_that_still_runs_and_stops_a_discarded_one(
    do, postgres, task
) -> None:
    do("write", connection=postgres, writable=True)
    made = do("run", connection=postgres, sql="create table shop.slow (n int)")
    do("commit", token=made["pending"])

    def ask(text: str) -> None:
        with suppress(WorkbenchError):  # The one that is stopped.
            databases.execute(task, postgres, text, "tok")

    for action, seconds, kept in (("rollback", 20, 0), ("commit", 1, 1)):
        text = f"insert into shop.slow values (1); select pg_sleep({seconds})"
        thread = threading.Thread(target=ask, args=(text,))
        thread.start()
        time.sleep(0.5)
        started = time.monotonic()
        do(action, token="tok")
        thread.join(5)
        assert time.monotonic() - started < 10
        found = do("run", connection=postgres, sql="select count(*) from shop.slow")["results"]
        assert found[0]["rows"] == [[kept]]


@needs_postgres
def test_postgres_explains_a_wrong_password(do) -> None:
    host, port, user, _, database = POSTGRES.split(":")
    body = {"host": host, "port": int(port), "user": user, "password": "wrong"}
    found = do("save", name="Bad", engine="postgres", database=database, **body)["connections"]
    assert "Connection failed" in str(do("schema", 409, connection=found[-1]["key"]))


@needs_postgres
@pytest.mark.parametrize("writable", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        "commit; begin read write; insert into guard values (2); commit",
        "set default_transaction_read_only = off; commit; insert into guard values (2); commit",
        "/* note */ end; insert into guard values (2)",
        "rollback; begin read write; insert into guard values (2); commit",
        "do $$ begin insert into guard values (2); commit; end $$",
        "prepare transaction 'later'",
        "copy (select 2) to program 'cat > /tmp/banco-guard'",
    ],
)
def test_no_text_writes_in_postgres_before_the_confirmation(do, postgres, writable, text) -> None:
    do("write", connection=postgres, writable=True)
    made = do(
        "run",
        connection=postgres,
        sql="drop table if exists guard; create table guard (n int); insert into guard values (1)",
    )
    do("commit", token=made["pending"])
    do("write", connection=postgres, writable=writable)
    do("run", 409, connection=postgres, sql=text)
    do("csv", 409, connection=postgres, sql=text.split(";")[0])
    rows = do("run", connection=postgres, sql="select n from guard")["results"][0]["rows"]
    assert rows == [[1]]


@needs_postgres
@pytest.mark.parametrize(
    "way", ["set transaction read write", "select set_config('transaction_read_only', 'off', true)"]
)
def test_postgres_stays_read_only_until_the_end(do, postgres, way) -> None:
    problem = do("run", 409, connection=postgres, sql=f"{way}; create table guard2 (n int)")
    assert "read" in problem["detail"]


@needs_postgres
def test_a_commit_that_fails_changes_nothing(do, postgres) -> None:
    do("write", connection=postgres, writable=True)
    late = (
        "drop table if exists seat; create table seat (id int primary key, "
        "beside int references seat (id) deferrable initially deferred);"
    )
    do("commit", token=do("run", connection=postgres, sql=late)["pending"])
    done = do("run", connection=postgres, sql="insert into seat values (1, 77)")
    failed = do("commit", 409, token=done["pending"])["detail"]
    assert failed.startswith("Commit of the transaction failed: ") and "beside" in failed
    rows = do("run", connection=postgres, sql="select count(*) from seat")["results"][0]["rows"]
    assert rows == [[0]]
    do("commit", 409, token=done["pending"])  # it is over: there is nothing to confirm again


@needs_postgres
def test_two_commands_do_not_pass_as_one(do, postgres, monkeypatch) -> None:
    """The text is cut by a library: Postgres itself must refuse what the library did not see."""
    monkeypatch.setattr("workbench.services.databases.statements", lambda text: [text])
    do("run", 409, connection=postgres, sql="select 1; commit; select 2")


@pytest.mark.parametrize("writable", [False, True])
@pytest.mark.parametrize(
    "text",
    [
        "attach database 'file:{path}?mode=rwc' as e; create table e.t (n int)",
        "commit; insert into line values (9, 'X')",
        "end; vacuum into '{path}'",
        "vacuum into '{path}'",
        "savepoint a; release a",
    ],
)
def test_no_text_writes_in_sqlite_before_the_confirmation(
    do,
    sqlite,
    task,
    tmp_path,
    writable,
    text,
) -> None:
    other = tmp_path / "other.db"
    do("write", connection=sqlite, writable=writable)
    do("run", 409, connection=sqlite, sql=text.format(path=other))
    assert not other.exists()
    with sqlite3.connect(f"{task.worktree}/app.db") as connection:
        assert connection.execute("select count(*) from line").fetchone() == (2,)


def test_a_removed_project_leaves_no_secret(do, api, project, task) -> None:
    body = {"name": "A", "engine": "postgres", "database": "d", "host": "h", "password": "s3cret"}
    kept = do("save", **body)["connections"][0]["key"]
    broker = "http://localhost:15672"
    data = {"kind": "rabbitmq", "url": broker, "user": "guest", "token": "t0ken"}
    api.post(f"/api/projects/{project.pk}/integrations/", data, format="json")
    owners = [f"database:{kept}", integrations.vault_key(project.integrations.get())]
    assert [vault.get(owner) for owner in owners] == ["s3cret", "t0ken"]
    api.delete(f"/api/tasks/{task.pk}/")
    assert api.delete(f"/api/projects/{project.pk}/").status_code == 204
    assert [vault.get(owner) for owner in owners] == ["", ""]


def test_the_secrets_of_the_others_stay_when_a_project_is_removed(api, project, task) -> None:
    other = Project.objects.create(name="other", path="/other")
    base = Database.objects.create(project=other, name="A", engine="postgres")
    local = Integration.objects.create(project=other, kind="rabbitmq", url="http://localhost:1")
    shared = Integration.objects.create(project=None, kind="jira", url="https://jira.example")
    owners = [databases.vault_key(base), *map(integrations.vault_key, [local, shared])]
    for owner in owners:
        vault.put(owner, "kept")
    api.delete(f"/api/tasks/{task.pk}/")
    assert api.delete(f"/api/projects/{project.pk}/").status_code == 204
    assert [vault.get(owner) for owner in owners] == ["kept"] * 3
