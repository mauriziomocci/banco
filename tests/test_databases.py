"""Database client: read-only by default, writes confirmed, passwords never shown."""

import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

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
        ("select 1; select 2", "requires a single query"),
        ("pragma cache_size = 100", "returns no rows"),
        ("select * from missing", "no such table"),
        ("insert into line values (3, 'LC') returning id", "read-only"),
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


def test_production_needs_its_name(do, sqlite) -> None:
    body = {"name": "shop-prod", "engine": "sqlite", "database": "app.db", "connection": sqlite}
    do("save", **body)
    do("write", 409, connection=sqlite, writable=True)
    data = do("write", connection=sqlite, writable=True, confirm="shop-prod")
    assert data["connections"][0]["writable"]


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
