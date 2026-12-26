"""Independent review, restore points, Django endpoints and merge request links."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import run, wait_for
from tests.test_openai_engine import endpoint, local, reply, sequence  # noqa: F401
from tests.test_sessions import settled
from tests.test_tools import write
from workbench.services import git
from workbench.services.review import parse_report
from workbench.services.sessions import manager

pytestmark = pytest.mark.django_db(transaction=True)


def test_reviewer_leaves_draft_comments(api, task, local, endpoint) -> None:  # noqa: F811
    write(task.worktree, {"shop/services.py": "def validate(ticket):\n    return True\n"})
    items = [
        {"path": "shop/services.py", "line": 2, "body": "Accetta sempre."},
        {"path": "../../etc/passwd", "line": 1, "body": "x"},
    ]
    endpoint.script = sequence(reply(f"Ecco.\n```review\n{json.dumps(items)}\n```"))
    body = {"provider": local.pk}
    assert api.post(f"/api/tasks/{task.pk}/review/", body, format="json").status_code == 200
    wait_for(lambda: not api.get(f"/api/tasks/{task.pk}/").json()["reviewing"])
    data = api.get(f"/api/tasks/{task.pk}/").json()
    [comment] = data["comments"]
    assert (comment["author"], comment["state"]) == ("Reviewer", "draft")
    assert comment["line_text"] == "    return True"
    assert "1 comment in the diff" in data["messages"][-1]["text"]
    prompt = endpoint.requests[0]["messages"][-1]["content"]
    assert "+def validate(ticket):" in prompt


def test_review_needs_changes(api, task, local) -> None:  # noqa: F811
    response = api.post(f"/api/tasks/{task.pk}/review/", {"provider": local.pk}, format="json")
    assert response.status_code == 409


def test_unreadable_report_is_reported() -> None:
    assert parse_report("```review\n[]\n```") == []
    for text in ("nothing", "```review\n{broken\n```", '```review\n[{"path": 1}]\n```'):
        with pytest.raises(Exception, match="reviewer"):
            parse_report(text)


def test_restore_undoes_a_turn_and_can_be_undone(api, task, fake_claude) -> None:
    services = Path(task.worktree, "shop/services.py")
    before = services.read_text()
    write(task.worktree, {"mine.txt": "keep\n"})
    manager.send(task, "Fix the bug")
    settled(task)
    write(task.worktree, {"later.txt": "x\n"})
    after = services.read_text()
    assert after != before
    message = task.messages.filter(role="user").get()
    assert api.post(f"/api/tasks/{task.pk}/messages/{message.pk}/restore/").status_code == 200
    assert services.read_text() == before
    assert (
        Path(task.worktree, "mine.txt").exists() and not Path(task.worktree, "later.txt").exists()
    )
    assert Path(task.worktree, ".env").exists()
    undo = task.messages.last()
    api.post(f"/api/tasks/{task.pk}/messages/{undo.pk}/restore/")
    assert services.read_text() == after and Path(task.worktree, "later.txt").exists()
    git.remove_worktree(task)
    assert "refs/banco" not in run(Path(task.project.path), "git", "for-each-ref")


@pytest.mark.parametrize(
    ("remote", "expected"),
    [
        ("git@github.com:me/app.git", "https://github.com/me/app/compare/main...task%2F"),
        (
            "https://user@gitlab.example.com/a/b/app.git",
            "https://gitlab.example.com/a/b/app/-/merge_requests/new?merge_request[source_branch]=task",
        ),
        ("/tmp/local.git", ""),
    ],
)
def test_merge_request_link(task, remote, expected) -> None:
    run(Path(task.worktree), "git", "remote", "add", "origin", remote)
    url = git.merge_request_url(task)
    assert url.startswith(expected) if expected else url == ""


def test_django_endpoints_and_http_client(api, task) -> None:
    assert api.get(f"/api/tasks/{task.pk}/django/").json()["django"] is False
    Path(task.project.path, ".venv").symlink_to(sys.prefix)
    subprocess.run(
        [sys.executable, "-m", "django", "startproject", "site_config", "."],
        cwd=task.worktree,
        check=True,
    )
    write(
        task.worktree,
        {
            "shop/views.py": "from django.http import JsonResponse\n"
            "from django.views import View\n\n\n"
            "class TicketView(View):\n    def get(self, request, pk):\n"
            "        return JsonResponse({'pk': pk})\n",
            "site_config/urls.py": "from django.urls import path\n"
            "from shop.views import TicketView\n"
            "urlpatterns = [path('tickets/<int:pk>/', TicketView.as_view(), "
            "name='ticket')]\n",
        },
    )
    data = api.get(f"/api/tasks/{task.pk}/django/").json()
    assert "endpoints" in data, data
    assert data["endpoints"] == [
        {
            "route": "/tickets/<int:pk>/",
            "name": "ticket",
            "view": "TicketView",
            "line": 5,
            "methods": ["GET"],
            "path": "shop/views.py",
        }
    ]
    assert "migrate" in [item["name"] for item in data["commands"]]


def test_http_client(api, task, endpoint) -> None:  # noqa: F811
    url = f"/api/tasks/{task.pk}/http/"
    body = {"method": "GET", "url": f"{endpoint.url}/models"}
    answer = api.post(url, body, format="json").json()
    assert answer["status"] == 200 and '"gemma"' in answer["body"]
    down = api.post(url, body | {"url": "http://127.0.0.1:9/"}, format="json")
    assert down.status_code == 409


@pytest.fixture
def cluster(tmp_path, monkeypatch) -> Path:
    folder, log = tmp_path / "bin", tmp_path / "kubectl.log"
    folder.mkdir()
    (folder / "kubectl").symlink_to(Path(__file__).parent / "fake_kubectl.py")
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_KUBECTL_LOG", str(log))
    return log


def test_kubernetes_reads_the_cluster_and_finds_manifests(api, task, cluster) -> None:
    write(
        task.worktree,
        {
            "k8s/web.yaml": "apiVersion: apps/v1\nkind: Deployment\n",
            "k8s/kustomization.yaml": "resources: [web.yaml]\n",
            "compose.yaml": "services: {}\n",
        },
    )
    url = f"/api/tasks/{task.pk}/kubernetes/"
    found = api.get(url).json()
    assert found["contexts"] == ["dev", "prod-eks"] and found["current"] == "prod-eks"
    assert found["manifests"] == ["k8s/kustomization.yaml", "k8s/web.yaml"]
    body = {"action": "list", "context": "dev", "namespace": "stage"}
    listed = api.post(url, body, format="json").json()
    assert listed["namespace"] == "stage"
    deployment, pod, service = listed["items"]
    assert (deployment["status"], deployment["healthy"]) == ("1/2", False)
    assert (pod["status"], pod["restarts"]) == ("CrashLoopBackOff, 0/1", 7)
    assert service["status"] == "ClusterIP 80"
    assert deployment["images"] == ["web:1.2"]


def test_cluster_changes_need_the_context_confirmed(api, task, cluster) -> None:
    write(task.worktree, {"k8s/web.yaml": "apiVersion: apps/v1\nkind: Deployment\n"})
    url = f"/api/tasks/{task.pk}/kubernetes/"
    base = {"context": "prod-eks", "namespace": "default", "path": "k8s/web.yaml"}

    def act(**body):
        return api.post(url, base | body, format="json")

    assert "web:1.3" in act(action="diff").json()["text"]
    before = cluster.read_text()
    assert act(action="apply").status_code == 409
    assert act(action="apply", confirm="dev").status_code == 409
    assert act(action="logs", kind="pod", name="--all").status_code == 409
    assert act(action="diff", context="--kubeconfig=/x").status_code == 409
    assert act(action="diff", path="../../../etc/passwd").status_code == 409
    assert cluster.read_text() == before
    assert "done: apply" in act(action="apply", confirm="prod-eks").json()["text"]
    last = json.loads(cluster.read_text().splitlines()[-1])
    assert last[:2] == ["--context", "prod-eks"] and last[-2:] == ["-n", "default"]


def test_previews_are_served_without_the_right_to_run(api, task) -> None:
    write(task.worktree, {"docs/a.svg": "<svg xmlns='http://www.w3.org/2000/svg'/>"})
    url = f"/api/tasks/{task.pk}/media/"
    response = api.get(url, {"path": "docs/a.svg"})
    assert response["Content-Type"] == "image/svg+xml"
    assert "sandbox" in response["Content-Security-Policy"]
    for path in ("shop/models.py", "../a.pdf", "docs/none.pdf"):
        assert api.get(url, {"path": path}).status_code == 409
