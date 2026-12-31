"""Kubernetes through kubectl. Reading is free; every change names its context explicitly."""

import json
import re
import shutil
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.git import git
from workbench.services.modules import safe_path
from workbench.services.shell import capture, project_env

KINDS = {"deployment", "statefulset", "daemonset", "pod", "service", "job", "cronjob", "ingress"}
RESTARTABLE = {"deployment", "statefulset", "daemonset"}
MANIFEST = re.compile(r"^apiVersion:\s*\S+", re.MULTILINE)
NAME = re.compile(r"^[a-zA-Z0-9][\w.:/@-]*$")


def checked(value: str, what: str) -> str:
    """Names go on a command line: refuse anything that could pass for an option."""
    if not NAME.match(value):
        raise WorkbenchError(_("Invalid value: {what}.").format(what=what))
    return value


def kubectl(task: Task, *args: str, context: str, timeout: float = 30) -> str:
    env = project_env(task.project.path, task.worktree)
    command = [
        "kubectl",
        "--context",
        checked(context, _("context")),
        "--request-timeout=20s",
        *args,
    ]
    result = capture(command, task.worktree, env=env, timeout=timeout)
    # "diff" uses exit code 1 to say that it found differences.
    if result.returncode > (1 if args[0] == "diff" else 0):
        raise WorkbenchError((result.stderr or result.stdout).strip()[-2000:])
    return result.stdout


def contexts(task: Task) -> dict[str, Any]:
    env = project_env(task.project.path, task.worktree)
    if not shutil.which("kubectl", path=env["PATH"]):
        return {"available": False, "contexts": [], "current": "", "manifests": []}
    listed = capture(["kubectl", "config", "get-contexts", "-o", "name"], task.worktree, env=env)
    current = capture(["kubectl", "config", "current-context"], task.worktree, env=env)
    return {
        "available": True,
        "contexts": listed.stdout.split(),
        "current": current.stdout.strip(),
        "manifests": manifests(task),
    }


def manifests(task: Task) -> list[str]:
    """YAML files that hold Kubernetes objects, and folders with a kustomization."""
    raw = git(task.worktree, "ls-files", "-z", "-co", "--exclude-standard", "*.yaml", "*.yml")
    found = []
    for name in sorted(filter(None, raw.split("\0"))):
        path = Path(task.worktree, name)
        if not path.is_file() or path.stat().st_size > 1_000_000:
            continue
        text = path.read_text(errors="replace")
        if Path(name).stem == "kustomization" or (
            MANIFEST.search(text) and "\nkind:" in f"\n{text}"
        ):
            found.append(name)
    return found


def resources(task: Task, context: str, namespace: str) -> dict[str, Any]:
    listed = json.loads(kubectl(task, "get", "namespaces", "-o", "json", context=context))
    namespaces = [item["metadata"]["name"] for item in listed["items"]]
    chosen = namespace if namespace in namespaces else ""
    if not chosen:
        chosen = "default" if "default" in namespaces else (namespaces or [""])[0]
    kinds = "deployments,statefulsets,daemonsets,pods,services,jobs,cronjobs"
    raw = kubectl(task, "get", kinds, "-n", chosen, "-o", "json", context=context)
    items = [describe(item) for item in json.loads(raw)["items"]]
    return {"namespaces": namespaces, "namespace": chosen, "items": items}


def describe(item: dict[str, Any]) -> dict[str, Any]:
    kind = item["kind"].lower()
    status, spec = item.get("status", {}), item.get("spec", {})
    text, healthy, restarts = "", True, 0
    if kind == "pod":
        containers = status.get("containerStatuses", [])
        restarts = sum(entry.get("restartCount", 0) for entry in containers)
        ready = sum(bool(entry.get("ready")) for entry in containers)
        reasons = [
            state["reason"]
            for entry in containers
            if (state := entry.get("state", {}).get("waiting")) and state.get("reason")
        ]
        text = reasons[0] if reasons else status.get("phase", "")
        healthy = text == "Succeeded" or (text == "Running" and ready == len(containers))
        text = f"{text}, {ready}/{len(containers)}"
    elif kind in {"deployment", "statefulset"}:
        wanted, ready = spec.get("replicas", 1), status.get("readyReplicas", 0)
        text, healthy = f"{ready}/{wanted}", ready >= wanted
    elif kind == "daemonset":
        wanted, ready = status.get("desiredNumberScheduled", 0), status.get("numberReady", 0)
        text, healthy = f"{ready}/{wanted}", ready >= wanted
    elif kind == "service":
        ports = ", ".join(str(port["port"]) for port in spec.get("ports", []))
        text = f"{spec.get('type', '')} {ports}".strip()
    elif kind == "job":
        done = status.get("succeeded", 0)
        text = _("{count} succeeded").format(count=done)
        # A failed attempt is not a problem any more when another one made up for it.
        healthy = not status.get("failed") or done >= spec.get("completions", 1)
    elif kind == "cronjob":
        text, spec = spec.get("schedule", ""), spec.get("jobTemplate", {}).get("spec", {})
    template = spec.get("template", {}).get("spec", {}) or spec
    images = [entry.get("image", "") for entry in template.get("containers", [])]
    return {
        "kind": kind,
        "name": item["metadata"]["name"],
        "status": text,
        "healthy": healthy,
        "restarts": restarts,
        "images": images,
    }


def read(task: Task, action: str, context: str, namespace: str, kind: str, name: str) -> str:
    if kind not in KINDS:
        raise WorkbenchError(_("Unknown resource type."))
    target = f"{kind}/{checked(name, _('name'))}"
    scope = ("-n", checked(namespace, "Namespace"))
    if action == "logs":
        arguments = ("logs", target, *scope, "--tail=500", "--all-containers", "--prefix")
    elif action == "describe":
        arguments = ("describe", target, *scope)
    elif action == "yaml":
        arguments = ("get", target, *scope, "-o", "yaml")
    else:
        raise WorkbenchError(_("Unknown Kubernetes action."))
    return kubectl(task, *arguments, context=context, timeout=60)[-300_000:]


def manifest_flags(task: Task, path: str) -> tuple[str, str]:
    target = safe_path(task.worktree, path)
    if not target.is_file():
        raise WorkbenchError(_("The manifest does not exist."))
    if target.stem == "kustomization":
        return "-k", str(target.parent)
    return "-f", str(target)


def diff(task: Task, context: str, namespace: str, path: str) -> str:
    scope = ("-n", checked(namespace, "Namespace"))
    return kubectl(task, "diff", *manifest_flags(task, path), *scope, context=context, timeout=90)


def change(task: Task, context: str, namespace: str, confirm: str, **options: str) -> str:
    """Apply a manifest or restart a workload. The page sends back the context the user saw."""
    if confirm != context:
        raise WorkbenchError(_("Confirm the context to act on."))
    scope = ("-n", checked(namespace, "Namespace"))
    if path := options.get("path"):
        return kubectl(
            task, "apply", *manifest_flags(task, path), *scope, context=context, timeout=120
        )
    kind, name = options.get("kind", ""), options.get("name", "")
    if kind not in RESTARTABLE:
        raise WorkbenchError(_("This resource cannot be restarted."))
    target = f"{kind}/{checked(name, _('name'))}"
    return kubectl(task, "rollout", "restart", target, *scope, context=context, timeout=60)
