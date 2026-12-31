"""Kubernetes: what the window says of each object, and which command each action runs."""

import json
from pathlib import Path

import pytest

from workbench.errors import WorkbenchError
from workbench.services import kubernetes
from workbench.services.kubernetes import describe

pytestmark = pytest.mark.django_db(transaction=True)
IMAGES = {"template": {"spec": {"containers": [{"image": "web:1"}]}}}


@pytest.fixture
def cluster(tmp_path, monkeypatch):
    """A cluster that gives these answers, by a word of the command, and tells what was asked."""
    folder, log = tmp_path / "bin", tmp_path / "asked"
    folder.mkdir()

    def answers(**texts: object) -> None:
        for word, text in texts.items():
            (folder / word).write_text(text if isinstance(text, str) else json.dumps(text))
        program = folder / "kubectl"
        program.write_text(
            f'#!/bin/sh\necho "$*" >>{log}\n'
            f'for word in "$@"; do [ ! -f "{folder}/$word" ] || exec cat "{folder}/$word"; done\n'
            f"[ ! -f {folder}/refused ] || {{ cat {folder}/refused >&2; exit 1; }}\n"
        )
        program.chmod(0o755)

    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    answers()
    return answers, lambda: log.read_text().splitlines()


def item(kind: str, spec: dict | None = None, status: dict | None = None) -> dict:
    return {"kind": kind, "metadata": {"name": "x"}, "spec": spec or {}, "status": status or {}}


def pod(phase: str, *containers: dict) -> dict:
    return item(
        "Pod",
        {"containers": [{"image": "a"}]},
        {"phase": phase} | {"containerStatuses": list(containers)},
    )


READY = {"ready": True, "restartCount": 1}
STARTING = {"ready": False, "restartCount": 2, "state": {"waiting": {"reason": "ErrImagePull"}}}


@pytest.mark.parametrize(
    ("found", "status", "healthy"),
    [
        (pod("Running", READY, READY), "Running, 2/2", True),
        (pod("Running", READY, READY | {"ready": False}), "Running, 1/2", False),
        (pod("Pending", STARTING), "ErrImagePull, 0/1", False),
        (pod("Succeeded", READY | {"ready": False}), "Succeeded, 0/1", True),
        (pod("Failed", READY | {"ready": False}), "Failed, 0/1", False),
        (item("Deployment", IMAGES, {"readyReplicas": 1}), "1/1", True),
        (item("Deployment", {"replicas": 2}), "0/2", False),
        (item("StatefulSet", {"replicas": 0}), "0/0", True),
        (item("DaemonSet", {}, {"desiredNumberScheduled": 3, "numberReady": 2}), "2/3", False),
        (item("DaemonSet", {}, {"desiredNumberScheduled": 3, "numberReady": 3}), "3/3", True),
        (
            item("Service", {"type": "NodePort", "ports": [{"port": 80}, {"port": 443}]}),
            "NodePort 80, 443",
            True,
        ),
        (item("Job", {}, {"succeeded": 1}), "1 succeeded", True),
        (item("Job", {}, {"failed": 1}), "0 succeeded", False),
        (item("Job", {}, {"succeeded": 1, "failed": 2}), "1 succeeded", True),  # tried again
        (item("Job", {"completions": 3}, {"succeeded": 1, "failed": 2}), "1 succeeded", False),
        (item("CronJob", {"schedule": "0 4 * * *"}), "0 4 * * *", True),
    ],
)
def test_the_state_of_an_object(found, status, healthy) -> None:
    said = describe(found)
    assert (said["status"], said["healthy"]) == (status, healthy)


def test_the_restarts_and_the_images() -> None:
    assert describe(pod("Running", READY, STARTING))["restarts"] == 3
    assert describe(pod("Running"))["images"] == ["a"]
    assert describe(item("Deployment", IMAGES))["images"] == ["web:1"]
    nightly = {"schedule": "0 4 * * *", "jobTemplate": {"spec": IMAGES}}
    assert describe(item("CronJob", nightly))["images"] == ["web:1"]
    assert describe(item("Service"))["images"] == []


@pytest.mark.parametrize(
    ("there", "wanted", "chosen"),
    [
        (["default", "stage"], "stage", "stage"),
        (["default", "stage"], "gone", "default"),
        (["stage", "test"], "", "stage"),
    ],
)
def test_the_namespace_that_is_read(task, cluster, there, wanted, chosen) -> None:
    answers, asked = cluster
    spaces = {"items": [{"metadata": {"name": name}} for name in there]}
    kinds = "deployments,statefulsets,daemonsets,pods,services,jobs,cronjobs"
    answers(namespaces=spaces, **{kinds: {"items": [item("Service")]}})
    found = kubernetes.resources(task, "dev", wanted)
    assert (found["namespaces"], found["namespace"]) == (there, chosen)
    assert [row["name"] for row in found["items"]] == ["x"]
    assert asked()[-1].endswith(f"-n {chosen} -o json")


def test_every_reading_names_its_context_and_its_object(task, cluster) -> None:
    _answers, asked = cluster
    for action in ("logs", "describe", "yaml"):
        kubernetes.read(task, action, "dev", "shop", "pod", "web-1")
    start = "--context dev --request-timeout=20s"
    assert asked() == [
        f"{start} logs pod/web-1 -n shop --tail=500 --all-containers --prefix",
        f"{start} describe pod/web-1 -n shop",
        f"{start} get pod/web-1 -n shop -o yaml",
    ]


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        (("logs", "dev", "shop", "secret", "x"), "Unknown resource type"),
        (("delete", "dev", "shop", "pod", "x"), "Unknown Kubernetes action"),
        (("logs", "dev", "shop", "pod", "--all"), "Invalid value: name"),
        (("logs", "dev", "-A", "pod", "x"), "Invalid value: Namespace"),
        (("logs", "--kubeconfig=x", "shop", "pod", "x"), "Invalid value: context"),
    ],
)
def test_what_is_never_asked_to_the_cluster(task, cluster, values, reason) -> None:
    with pytest.raises(WorkbenchError, match=reason):
        kubernetes.read(task, *values)
    with pytest.raises(FileNotFoundError):
        cluster[1]()


def test_a_change_names_the_context_that_was_seen(task, cluster) -> None:
    _answers, asked = cluster
    folder = Path(task.worktree, "deploy")
    folder.mkdir()
    for name in ("web.yaml", "kustomization.yaml"):
        (folder / name).write_text("kind: x\n")
    for path in ("deploy/web.yaml", "deploy/kustomization.yaml"):
        kubernetes.change(task, "dev", "shop", "dev", path=path)
    kubernetes.change(task, "dev", "shop", "dev", kind="deployment", name="web")
    root = folder.resolve()
    assert [line.partition("20s ")[2] for line in asked()] == [
        f"apply -f {root}/web.yaml -n shop",
        f"apply -k {root} -n shop",
        "rollout restart deployment/web -n shop",
    ]
    for options, reason in (
        ({"kind": "pod", "name": "web"}, "cannot be restarted"),
        ({"path": "deploy/gone.yaml"}, "does not exist"),
    ):
        with pytest.raises(WorkbenchError, match=reason):
            kubernetes.change(task, "dev", "shop", "dev", **options)
    with pytest.raises(WorkbenchError, match="Confirm the context"):
        kubernetes.change(task, "production", "shop", "dev", kind="deployment", name="web")
    assert len(asked()) == 3


def test_what_the_cluster_refuses_is_said(task, cluster) -> None:
    cluster[0](refused="Unauthorized\n")
    with pytest.raises(WorkbenchError, match="^Unauthorized$"):
        kubernetes.read(task, "logs", "dev", "shop", "pod", "x")


def test_the_manifests_of_the_project(task, cluster, monkeypatch) -> None:
    cluster[0](**{"get-contexts": "dev\nstage\n", "current-context": "dev\n"})
    root = Path(task.worktree)
    texts = {
        "web.yaml": "# the web\napiVersion: v1\nkind: Service\n",
        "values.yaml": "image: web\n",
        "half.yml": "apiVersion: v1\n",
        "base/kustomization.yaml": "resources: []\n",
        "large.yaml": "apiVersion: v1\nkind: List\n" + "#" * 1_000_000,
    }
    for name, text in texts.items():
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text(text)
    assert kubernetes.contexts(task) == {
        "available": True,
        "contexts": ["dev", "stage"],
        "current": "dev",
        "manifests": ["base/kustomization.yaml", "web.yaml"],
    }
    monkeypatch.setattr("workbench.services.kubernetes.shutil.which", lambda *a, **k: None)
    assert kubernetes.contexts(task)["available"] is False
