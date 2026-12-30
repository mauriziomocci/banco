"""Jira, GitLab, releases, migrations, queues, maps and Word documents."""

import contextlib
import io
import json
import os
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

import httpx
import pytest
from docx import Document

from tests.conftest import run, serving
from workbench.errors import WorkbenchError
from workbench.models import Integration, Project, Task
from workbench.services import (
    documents,
    evidence,
    git,
    gitlab,
    integrations,
    jira,
    maps,
    migrations,
    queues,
    releases,
)

pytestmark = pytest.mark.django_db(transaction=True)
POSTGRES = os.environ.get("BANCO_TEST_POSTGRES", "")


@pytest.fixture
def service():
    """A server that answers from a table and remembers what it was asked."""

    class Handler(BaseHTTPRequestHandler):
        def reply(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(size)) if size else None
            state.seen.append((self.command, self.path, body, dict(self.headers)))
            status, data = 404, {"errorMessages": ["no"]}
            for (method, part), answer in state.answers.items():
                if method == self.command and part in self.path:
                    status, data = answer
            if status is None:  # no answer: silent for so many seconds, then it hangs up
                time.sleep(data)
                return
            payload = b"" if data is None else json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_DELETE = reply

        def log_message(self, *args: object) -> None: ...

    state = type("State", (), {"answers": {}, "seen": []})()
    with serving(Handler) as port:
        state.url = f"http://127.0.0.1:{port}"
        yield state


def test_tokens_stay_with_their_host(api, project) -> None:
    url = f"/api/projects/{project.pk}/integrations/"
    body = {"kind": "jira", "url": "https://a.example/", "user": "me@x.it", "token": "s3cret-t"}
    saved = api.post(url, body, format="json")
    assert saved.json()[0]["has_token"] and "s3cret-t" not in saved.content.decode()
    kept = api.post(url, body | {"token": ""}, format="json").json()[0]
    assert kept["has_token"]
    moved = api.post(url, body | {"token": "", "url": "https://b.example"}, format="json").json()
    assert not moved[0]["has_token"]
    for wrong in ("http://a.example", "https://[a.example", "https://a.example]"):
        assert api.post(url, body | {"url": wrong}, format="json").status_code == 409


@pytest.fixture
def ticketed(project, subscription, service) -> Task:
    """A task born from a ticket of the fake Jira."""
    integrations.save(
        project, {"kind": "jira", "url": service.url, "user": "me@x.it", "token": "t"}
    )
    return Task.objects.create(
        project=project,
        provider=subscription,
        title="x",
        ticket={"key": "POL-1"},
        **git.create_worktree(project, "x", "aa"),
    )


def test_a_ticket_becomes_a_task_and_gets_an_answer(api, ticketed, service) -> None:
    fields = {
        "summary": "Doppia validazione",
        "status": {"name": "To Do"},
        "description": "h2. Problema\n* uno\n** due\n{code:python}\nx = 1\n{code}\n{{a}}",
        "comment": {
            "comments": [{"author": {"displayName": "Ada"}, "body": "ok", "created": "2026"}]
        },
    }
    service.answers = {
        ("GET", "/search/jql"): (200, {"issues": [{"key": "POL-1", "fields": fields}]}),
        ("GET", "/issue/POL-1"): (200, {"key": "POL-1", "fields": fields}),
        ("GET", "/transitions"): (200, {"transitions": [{"id": "5", "name": "Done"}]}),
        ("POST", "/comment"): (201, {"id": "1"}),
        ("POST", "/transitions"): (204, None),
    }
    assert api.get("/api/projects/tickets/?text=").json()[0]["key"] == "POL-1"
    issue = api.get("/api/projects/tickets/?key=pol-1").json()
    assert issue["description"] == "## Problema\n- uno\n  - due\n```python\nx = 1\n```\n`a`"
    body = {"text": "## Fatto\n- **uno** `b`\n[mr](https://g.it/1)", "transition": "5"}
    assert api.post(f"/api/tasks/{ticketed.pk}/ticket/", body, format="json").status_code == 204
    sent = [row[2] for row in service.seen if row[0] == "POST"]
    assert sent[0] == {"transition": {"id": "5"}}
    assert sent[1]["body"] == "h2. Fatto\n* *uno* {{b}}\n[mr|https://g.it/1]"
    with pytest.raises(WorkbenchError, match="Invalid"):
        jira.issue("../x")


def test_a_move_that_fails_leaves_no_comment(api, ticketed, service) -> None:
    refused = {"errorMessages": [], "errors": {"resolution": "Resolution is required."}}
    service.answers = {
        ("POST", "/comment"): (201, {"id": "1"}),
        ("POST", "/transitions"): (400, refused),
    }
    url, body = f"/api/tasks/{ticketed.pk}/ticket/", {"text": "Done", "transition": "5"}
    failed = api.post(url, body, format="json")
    assert failed.status_code == 409 and "Resolution is required." in failed.json()["detail"]
    service.answers["POST", "/transitions"] = (204, None)
    assert api.post(url, body, format="json").status_code == 204
    sent = [path for _, path, _, _ in service.seen]
    assert len([path for path in sent if path.endswith("/comment")]) == 1


def test_a_comment_that_fails_after_the_move_says_so(api, ticketed, service) -> None:
    service.answers = {
        ("POST", "/comment"): (400, {"errorMessages": ["Too long."]}),
        ("POST", "/transitions"): (204, None),
    }
    url = f"/api/tasks/{ticketed.pk}/ticket/"
    detail = api.post(url, {"text": "Done", "transition": "5"}, format="json").json()["detail"]
    assert "was moved" in detail and "Too long." in detail
    # Nothing was moved here: only the reason.
    detail = api.post(url, {"text": "Done"}, format="json").json()["detail"]
    assert "was moved" not in detail and "Too long." in detail


@pytest.mark.parametrize(
    "instead",
    [(None, 1), (None, 0), (502, None), (504, None)],
    ids=["silent", "hangs up", "bad gateway", "gateway timeout"],
)
@pytest.mark.parametrize("lost", ["/transitions", "/comment"])
def test_an_answer_of_jira_that_is_lost_does_not_ask_to_send_again(
    api, ticketed, service, monkeypatch, lost, instead
) -> None:
    """What was asked may be done already: a second time would leave the comment twice."""
    monkeypatch.setattr(integrations, "WAIT", 0.2)
    done = {("POST", "/transitions"): (204, None), ("POST", "/comment"): (201, {"id": "1"})}
    service.answers = done | {("POST", lost): instead}
    url = f"/api/tasks/{ticketed.pk}/ticket/"
    failed = api.post(url, {"text": "Done", "transition": "5"}, format="json")
    detail = failed.json()["detail"]
    assert failed.status_code == 409 and "Look at the ticket before" in detail
    assert "again:" not in detail
    assert service.seen[-1][1].endswith(lost)


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout, httpx.InvalidURL])
def test_a_jira_that_was_not_reached_was_asked_nothing(api, ticketed, monkeypatch, error) -> None:
    def fail(*args: object, **options: object) -> None:
        raise error("no way there")

    monkeypatch.setattr(httpx.Client, "request", fail)
    url = f"/api/tasks/{ticketed.pk}/ticket/"
    detail = api.post(url, {"text": "Done", "transition": "5"}, format="json").json()["detail"]
    assert "not responding" in detail and "Look at the ticket" not in detail


@pytest.mark.parametrize("status", [500, 503])
def test_an_error_of_jira_itself_is_told_as_a_refusal(api, ticketed, service, status) -> None:
    service.answers = {("POST", "/comment"): (status, None)}
    url = f"/api/tasks/{ticketed.pk}/ticket/"
    detail = api.post(url, {"text": "Done"}, format="json").json()["detail"]
    assert f"replied {status}" in detail and "Look at the ticket" not in detail


def test_a_gateway_in_front_of_jira_that_fails_a_read_is_told_as_it_is(
    api, ticketed, service
) -> None:
    """Nothing was asked to change, so there is no ticket to look at."""
    service.answers = {("GET", "/issue/POL-1"): (504, None)}
    failed = api.get("/api/projects/tickets/?key=POL-1")
    assert failed.status_code == 409
    assert failed.json()["detail"] == "Jira replied 504: Gateway Timeout"


def test_merge_request(task, service) -> None:
    integrations.save(task.project, {"kind": "gitlab", "url": service.url, "token": "t"})
    service.answers = {("POST", "/merge_requests"): (201, {"web_url": "https://g.it/mr/1"})}
    Path(task.worktree, "a.txt").write_text("x")
    evidence.record(task, "command", "Test", "ok", passed=True)
    git.commit(task, "fix(shop): stop double use\nCHANGE: One use only.")
    run(Path(task.worktree), "git", "remote", "add", "origin", "https://other.example/a/b.git")
    assert not gitlab.available(task)
    run(Path(task.worktree), "git", "remote", "set-url", "origin", "git@127.0.0.1:team/shop.git")
    draft = gitlab.draft(task)
    assert draft["title"] == "fix(shop): stop double use" and "Test: passed" in draft["description"]
    with pytest.raises(WorkbenchError, match="Push"):
        gitlab.open_request(task, draft)
    task.pushed_sha = git.head(task)[0]
    run(Path(task.worktree), "git", "remote", "add", "fork", "https://127.0.0.1/me/app.git")
    run(Path(task.worktree), "git", "config", "remote.pushDefault", "fork")
    assert not gitlab.available(task)
    with pytest.raises(WorkbenchError, match="another remote"):
        gitlab.open_request(task, draft)
    run(Path(task.worktree), "git", "remote", "set-url", "origin", "https://other.example/a/b.git")
    assert gitlab.available(task)  # two servers are not a project and its fork
    run(Path(task.worktree), "git", "remote", "set-url", "origin", "git@127.0.0.1:team/shop.git")
    address = "https://127.0.0.1/you/app.git"
    run(Path(task.worktree), "git", "config", "remote.pushDefault", address)
    assert git.remote_project(task) == ("127.0.0.1", "you/app")
    run(Path(task.worktree), "git", "config", "--unset", "remote.pushDefault")
    assert gitlab.open_request(task, draft) == "https://g.it/mr/1"
    _, path, body, headers = service.seen[-1]
    assert path == "/api/v4/projects/team%2Fshop/merge_requests"
    assert body["source_branch"] == task.branch and headers["PRIVATE-TOKEN"] == "t"


DEPLOY = """\
apiVersion: v1
kind: Service
metadata:
  name: {env}-smart-boat-backend
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {env}-smart-boat-backend
  namespace: boats
spec:
  template:
    spec:
      containers:
        - name: web
          image: "registry.example/boats/backend:v0.57.0"  # keep
        - name: proxy
          image: nginx:1.27
"""


def test_a_release_is_one_commit_for_each_environment(project, repo, make_task) -> None:
    for env in ("prod", "stage"):
        (repo / env).mkdir()
        (repo / env / "app.yaml").write_text(DEPLOY.format(env=env))
    (repo / "k").mkdir()
    (repo / "k/kustomization.yaml").write_text("images:\n  - name: x/api\n    newTag: v1.0.0\n")
    run(repo, "git", "add", "-A")
    run(repo, "git", "commit", "-qm", "chore: manifests")
    task = make_task()
    rows = {(row["service"], row["image"]): row for row in releases.overview(task)}
    boat = rows["smart-boat-backend", "registry.example/boats/backend"]
    assert [spot["environment"] for spot in boat["places"]] == ["stage", "prod"]
    assert rows["api", "x/api"]["places"][0]["versions"] == ["v1.0.0"]
    keys = [spot["key"] for spot in boat["places"]]
    shown = releases.preview(task, keys, "v0.57.1")
    assert shown[0]["message"] == "stage(smart-boat-backend): bump version to v0.57.1"
    release = releases.prepare(task, keys, "v0.57.1")
    log = run(Path(release.worktree), "git", "log", "--format=%s", "main..HEAD").splitlines()
    assert log == [
        "prod(smart-boat-backend): bump version to v0.57.1",
        "stage(smart-boat-backend): bump version to v0.57.1",
    ]
    text = Path(release.worktree, "prod/app.yaml").read_text()
    assert text == DEPLOY.format(env="prod").replace("v0.57.0", "v0.57.1")
    with pytest.raises(WorkbenchError, match="Invalid version"):
        releases.preview(task, keys, "v1 ; rm")


def test_what_a_migration_locks() -> None:
    sql = (
        'CREATE TABLE "a_new" ("id" bigint);\nCREATE INDEX "i1" ON "a_new" ("id");\n'
        'CREATE INDEX "i2" ON "tickets" ("code");\nALTER TABLE "tickets" ADD COLUMN "n" integer;\n'
        'ALTER TABLE "tickets" ALTER COLUMN "n" SET NOT NULL;\n'
        'CREATE INDEX CONCURRENTLY "i3" ON "tickets" ("n");'
    )
    rows = migrations.judge(sql, "postgresql", {"tickets": [5_000_000, 1]})
    assert [row["risk"] for row in rows] == ["ok", "ok", "high", "ok", "high", "ok"]
    assert rows[2]["table"] == "tickets" and rows[2]["rows"] == 5_000_000


def test_broker(project, service) -> None:
    queue = {"vhost": "/", "name": "celery", "messages_ready": 3, "consumers": 1}
    own = {"vhost": "/", "name": "w@x.celery.pidbox"}
    message = {"payload": "[]", "properties": {"headers": {"task": "a.b", "argsrepr": "(1,)"}}}
    service.answers = {
        ("GET", "/api/queues"): (200, [queue, own]),
        ("POST", "/get"): (200, [message]),
        ("DELETE", "/contents"): (204, None),
    }
    data = {"kind": "rabbitmq", "name": "locale", "url": service.url, "user": "guest", "token": "g"}
    item = integrations.save(project, data)
    assert [row["name"] for row in queues.queues(project, item.pk)] == ["celery"]
    assert queues.peek(project, item.pk, "/", "celery")[0]["task"] == "a.b"
    with pytest.raises(WorkbenchError, match="type its name"):
        queues.purge(project, item.pk, "/", "celery", "x")
    queues.purge(project, item.pk, "/", "celery", "celery")
    assert service.seen[-1][1] == "/api/queues/%2F/celery/contents"
    assert Integration.objects.get().project == project


def test_celery_application_is_found(task) -> None:
    assert queues.celery(task, "view") == {"celery": False}
    Path(task.worktree, "shop/celery.py").write_text(
        'from celery import Celery\napp = Celery("x")\n'
    )
    assert queues.find_app(task) == ("shop.celery", "app")


GTFS = {
    "stops.txt": "\ufeffstop_id,stop_name,stop_lat,stop_lon\nA,Sinnai,39.3,9.2\nB,Zero,0,0\n"
    "C,Boh,,\n",
    "routes.txt": "route_id,route_short_name,route_color\nR,PQ,FF0000\n",
    "trips.txt": "route_id,trip_id,shape_id\nR,T1,S1\nX,T2,S9\n",
    "shapes.txt": "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
    "S1,39.2,9.1,10\nS1,39.3,9.2,9\n",
}


def test_gtfs_and_its_problems(task) -> None:
    root = Path(task.worktree)
    with zipfile.ZipFile(root / "feed.zip", "w") as archive:
        for name, text in GTFS.items():
            archive.writestr(name, text)
    assert "feed.zip" in maps.sources(task)["files"]
    shapes, stops = maps.read_file(task, "feed.zip")
    assert shapes["features"][0]["geometry"]["coordinates"] == [[9.2, 39.3], [9.1, 39.2]]
    assert shapes["features"][0]["properties"]["color"] == "#FF0000"
    assert stops["total"] == 1 and stops["problem_count"] == 4


SIRI = (
    '<s:Siri xmlns:s="http://www.siri.org.uk/siri"><s:VehicleActivity>'
    "<s:MonitoredVehicleJourney><s:LineRef>7</s:LineRef><s:VehicleRef>B12</s:VehicleRef>"
    "<s:VehicleLocation><s:Longitude>9.1</s:Longitude><s:Latitude>39.2</s:Latitude>"
    "</s:VehicleLocation></s:MonitoredVehicleJourney></s:VehicleActivity></s:Siri>"
)


def test_siri_positions(task) -> None:
    Path(task.worktree, "vm.xml").write_text(SIRI)
    bus = maps.read_file(task, "vm.xml")[0]["features"][0]
    assert bus["properties"] == {"name": "B12", "LineRef": "7"}
    bomb = '<!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'
    Path(task.worktree, "vm.xml").write_text(bomb)
    with pytest.raises(WorkbenchError, match="cannot be read"):
        maps.read_file(task, "vm.xml")


def test_a_map_from_an_address_has_a_limit(api, task, monkeypatch) -> None:
    place = {"type": "Point", "coordinates": [9.1, 39.2]}
    stop = {"type": "Feature", "geometry": place, "properties": {"name": "Città"}}
    whole = json.dumps(stop, ensure_ascii=False).encode("latin-1")
    left = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=latin-1")
            self.end_headers()
            self.wfile.write(whole)
            try:
                while self.path == "/endless":
                    self.wfile.write(b" " * 1000)
            except OSError:
                left.set()

        def log_message(self, *args: object) -> None: ...

    url = f"/api/tasks/{task.pk}/map/"
    with serving(Handler) as port:
        monkeypatch.setattr(maps, "MAX_BYTES", len(whole))
        shown = api.post(url, {"url": f"http://127.0.0.1:{port}/whole"}, format="json")
        assert shown.json()[0]["features"] == [stop]
        monkeypatch.setattr(maps, "MAX_BYTES", len(whole) - 1)
        refused = api.post(url, {"url": f"http://127.0.0.1:{port}/whole"}, format="json")
        assert refused.status_code == 409 and "too large" in refused.json()["detail"]
        monkeypatch.setattr(maps, "MAX_BYTES", 100_000)
        refused = api.post(url, {"url": f"http://127.0.0.1:{port}/endless"}, format="json")
        assert refused.status_code == 409 and "too large" in refused.json()["detail"]
        assert left.wait(5)  # the connection is closed, not left to run


@pytest.mark.parametrize("slow", ["head", "body"])
def test_a_map_from_an_address_has_a_time(api, task, monkeypatch, slow) -> None:
    """Each byte comes well before the thirty seconds of a wait, the whole takes too long."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            end = b"" if slow == "body" else b"x\r\n\r\n"
            self.wfile.write(b"HTTP/1.0 200 OK\r\n" + (b"X-Slow: " if end else b"\r\n"))
            with contextlib.suppress(OSError):
                for _ in range(30):
                    time.sleep(0.1)
                    self.wfile.write(b" ")
                self.wfile.write(end + b'{"type": "Point", "coordinates": [9.1, 39.2]}')

        def log_message(self, *args: object) -> None: ...

    monkeypatch.setattr(maps, "MAX_SECONDS", 0.5)
    with serving(Handler) as port:
        started = time.monotonic()
        body = {"url": f"http://127.0.0.1:{port}/"}
        refused = api.post(f"/api/tasks/{task.pk}/map/", body, format="json")
        assert refused.status_code == 409 and "in time" in refused.json()["detail"]
        assert time.monotonic() - started < 2


def test_a_map_from_an_address_tells_how_it_went(api, task, monkeypatch) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/silent":
                time.sleep(1)
                return
            self.send_response(200 if self.path == "/siri" else 404)
            self.end_headers()
            self.wfile.write(SIRI.encode())

        def log_message(self, *args: object) -> None: ...

    def shown(address: str) -> Any:
        return api.post(f"/api/tasks/{task.pk}/map/", {"url": address}, format="json")

    monkeypatch.setattr(maps, "WAIT", 0.2)
    with serving(Handler) as port:
        bus = shown(f"http://127.0.0.1:{port}/siri").json()[0]["features"][0]
        assert bus["properties"] == {"name": "B12", "LineRef": "7"}
        silent, missing = (shown(f"http://127.0.0.1:{port}/{path}") for path in ("silent", "no"))
    assert silent.status_code == 409 and "in time" in silent.json()["detail"]
    assert missing.status_code == 409 and "404" in missing.json()["detail"]
    wrong = shown("http://[::1")
    assert wrong.status_code == 409 and "not responding" in wrong.json()["detail"]


@pytest.mark.skipif(not POSTGRES, reason="needs PostGIS")
def test_postgis_query_on_the_map(task) -> None:
    from workbench.services import databases

    host, port, user, password = POSTGRES.split(":")[0:4]
    databases.save(
        task,
        dict(name="t", engine="postgres", host=host, port=port, user=user, password=password)
        | {"database": "postgis"},
    )
    key = databases.targets(task)[0][0].key
    sql = "select 7 as id, 'x' as name, ST_Transform(ST_SetSRID(ST_MakePoint(9,39),4326),3003) as g"
    found = maps.query(task, key, sql)[0]["features"][0]
    assert found["properties"] == {"id": 7, "name": "x"}
    assert [round(value, 3) for value in found["geometry"]["coordinates"]] == [9, 39]


def test_word(task) -> None:
    text = (
        "---\na: b\n---\n# Titolo\n\nTesto **forte** e `codice`, [link](https://x.it).\n\n"
        "1. uno\n2. due\n\nPoi:\n\n1. tre\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
        "```python\nx = 1\n```\n\n![manca](no.png)\n"
    )
    document = Document(io.BytesIO(documents.word(task, "docs/a.md", text, [])))
    lines = [paragraph.text for paragraph in document.paragraphs]
    assert "Titolo" in lines and "x = 1" in lines and "[manca]" in lines and "a: b" not in lines
    assert document.tables[0].cell(1, 1).text == "2"
    numbered = [p for p in document.paragraphs if p.style.name == "List Number"]
    ids = [p._p.pPr.numPr.numId.val for p in numbered]
    assert ids[0] == ids[1] != ids[2]


def test_several_attempts_and_several_repositories(
    api, project, subscription, tmp_path, monkeypatch
):
    monkeypatch.setattr("workbench.views.manager.send", lambda *args: None)
    other = tmp_path / "other"
    other.mkdir()
    run(other, "git", "init", "-q", "-b", "main")
    run(
        other,
        "git",
        "-c",
        "user.name=a",
        "-c",
        "user.email=a@b",
        "commit",
        "-qm",
        "x",
        "--allow-empty",
    )
    second = Project.objects.create(name="other", path=str(other), base_branch="main")
    body = {"project": project.pk, "provider": subscription.pk, "prompt": "Fai"}
    first = api.post("/api/tasks/", body | {"attempts": [{"model": "haiku"}]}, format="json").json()
    rows = api.get(f"/api/tasks/{first['id']}/attempts/").json()
    assert len(rows) == 2 and "haiku" in {row["model"] for row in rows}
    assert api.post(f"/api/tasks/{first['id']}/attempts/").json() == []
    assert Task.objects.count() == 1
    lead = api.post("/api/tasks/", body | {"projects": [second.pk]}, format="json").json()["id"]
    follower = Task.objects.get(lead=lead)
    assert follower.project == second
    Task.objects.filter(pk=lead).update(status="working")
    assert Task.objects.get(pk=follower.pk).is_busy


def test_a_file_that_vanishes_while_git_reads_does_not_fail_the_page(api, task) -> None:
    """A check that runs, or the editor, writes and deletes files of its own at any moment."""
    folder = Path(task.worktree)
    git.git(folder, "config", "filter.gone.clean", "cat; rm -f z-gone.txt")
    (folder / ".gitattributes").write_text("a.txt filter=gone\n")
    (folder / "a.txt").write_text("kept\n")
    (folder / "z-gone.txt").write_text("for a moment\n")
    answer = api.get(f"/api/tasks/{task.pk}/")
    assert answer.status_code == 200, answer.json()
    assert git.git(folder, "show", f"{git.snapshot(task)}:a.txt") == "kept\n"
    (folder / "a.txt").write_text("staged\n")
    (folder / "z-gone.txt").write_text("for a moment\n")
    git.stage(task, None)
    assert git.git(folder, "show", ":a.txt") == "staged\n"


def test_a_file_that_git_cannot_read_is_still_said(task) -> None:
    """A copy of the files without one of them would lose it at the first restore."""
    closed = Path(task.worktree, "closed.txt")
    closed.write_text("mine\n")
    closed.chmod(0)
    with pytest.raises(WorkbenchError, match="Permission denied"):
        git.snapshot(task)
