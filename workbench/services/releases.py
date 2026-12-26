"""Guided releases: find the versions written in the manifests and bump them, one commit each."""

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Project, Task
from workbench.services import git
from workbench.services.modules import safe_path
from workbench.services.shell import capture

ENVIRONMENTS = {
    "prod": "prod",
    "production": "prod",
    "stage": "stage",
    "staging": "stage",
    "test": "test",
    "testing": "test",
    "dev": "dev",
    "develop": "dev",
    "development": "dev",
}
ORDER = ["dev", "test", "stage", "prod", ""]
IMAGE = re.compile(
    r"""^(\s*(?:-\s+)?image:\s*["']?)([^\s"'#]+?):([\w][\w.-]*)(["']?\s*(?:#.*)?)$"""
)
KEYED = re.compile(
    r"""^(\s*(?:-\s+)?)(name|newName|repository|newTag|tag):\s*["']?([^\s"'#]+)["']?"""
)
VERSION = re.compile(r"^[\w][\w.-]{0,127}$")
NUMBERS = re.compile(r"\d+")


@dataclass(frozen=True)
class Place:
    """One version written in one line of one file."""

    path: str
    line: int
    service: str
    environment: str
    image: str
    version: str

    @property
    def key(self) -> str:
        return f"{self.environment}|{self.service}|{self.image}"


def words(text: str) -> list[str]:
    return [word for word in re.split(r"[^a-z0-9]+", text.lower()) if word]


def environment_of(*texts: str) -> str:
    """The first text that names an environment decides: object name, namespace, then path."""
    for text in texts:
        for word in words(text):
            if word in ENVIRONMENTS:
                return ENVIRONMENTS[word]
    return ""


def service_of(name: str) -> str:
    """The name without its environment: prod-shopapp-web becomes shopapp-web."""
    first, _, rest = name.partition("-")
    if rest and first in ENVIRONMENTS:
        return rest
    rest, _, last = name.rpartition("-")
    return rest if rest and last in ENVIRONMENTS else name


def scan_text(path: str, text: str) -> list[Place]:
    found = []
    line = 0
    for document in re.split(r"(?m)^---.*$", text):
        lines = document.split("\n")
        meta = re.search(r"(?ms)^metadata:\s*\n((?:[ \t]+.*\n?|\s*\n)+)", document)
        block = meta[1] if meta else ""
        depth = re.match(r"\s*", block)
        own = re.escape(depth[0]) if depth else ""

        def field(name: str, block: str = block, own: str = own) -> str:
            match = re.search(rf"""(?m)^{own}{name}:\s*["']?([^\s"'#]+)""", block)
            return match[1] if match else ""

        name, space = field("name"), field("namespace")
        repository, indent = "", -1
        for offset, row in enumerate(lines):
            if match := IMAGE.match(row):
                image, version = match[2], match[3]
            elif keyed := KEYED.match(row):
                kind, value = keyed[2], keyed[3]
                if kind in {"name", "newName", "repository"}:
                    repository, indent = value, len(keyed[1])
                    continue
                if not repository or len(keyed[1]) != indent:
                    continue
                image, version = repository, value
            else:
                continue
            if "{{" in version or "$" in version:
                continue
            short = image.rsplit("/", 1)[-1]
            found.append(
                Place(
                    path=path,
                    line=line + offset,
                    service=service_of(name) if name else service_of(short),
                    environment=environment_of(name, space, path),
                    image=image,
                    version=version,
                )
            )
        # The separator line sits between two documents.
        line += len(lines) - 1
    return found


def scan(root: str) -> list[Place]:
    raw = git.git(root, "ls-files", "-z", "-co", "--exclude-standard", "*.yaml", "*.yml")
    found = []
    for name in sorted(filter(None, raw.split("\0"))):
        path = Path(root, name)
        if path.is_file() and path.stat().st_size < 1_000_000:
            found += scan_text(name, path.read_text(errors="replace"))
    return found


def newest_first(versions: list[str]) -> list[str]:
    def key(version: str) -> list[int]:
        return [int(part) for part in NUMBERS.findall(version)]

    return sorted(versions, key=key, reverse=True)


def known_versions(service: str, image: str) -> list[str]:
    """Tags of the project that builds the service, when Banco knows that project."""
    wanted = {service, image.rsplit("/", 1)[-1]}
    for project in Project.objects.all():
        names = {project.name.lower(), Path(project.path).name.lower()}
        if names & {name.lower() for name in wanted} and Path(project.path).is_dir():
            tags = capture(["git", "tag", "--sort=-creatordate"], project.path).stdout.split()
            return newest_first([tag for tag in tags[:200] if NUMBERS.search(tag)])[:20]
    return []


def overview(task: Task) -> list[dict[str, Any]]:
    """Services with their version in every environment."""
    services: dict[tuple[str, str], dict[str, Any]] = {}
    for place in scan(task.worktree):
        row = services.setdefault(
            (place.service, place.image.rsplit("/", 1)[-1]),
            {"service": place.service, "image": place.image, "places": {}},
        )
        spot = row["places"].setdefault(
            place.key,
            {
                "key": place.key,
                "environment": place.environment,
                "versions": [],
                "paths": [],
                "count": 0,
            },
        )
        spot["count"] += 1
        spot["versions"] = sorted({*spot["versions"], place.version})
        spot["paths"] = sorted({*spot["paths"], place.path})
    rows = []
    for row in services.values():
        spots = sorted(row["places"].values(), key=lambda s: ORDER.index(s["environment"]))
        tags = known_versions(row["service"], row["image"])
        rows.append({**row, "places": spots, "tags": tags})
    return sorted(rows, key=lambda row: row["service"])


def message(environment: str, service: str, version: str) -> str:
    return f"{environment or 'chore'}({service}): bump version to {version}"


def rewrite(root: str, keys: list[str], version: str) -> dict[str, tuple[str, str]]:
    """New content of the files, touching nothing but the version itself."""
    if not VERSION.match(version):
        raise WorkbenchError(_("Invalid version."))
    changed: dict[str, tuple[str, str]] = {}
    for place in scan(root):
        if place.key not in keys or place.version == version:
            continue
        before, now = changed.get(place.path) or ((text := read(root, place.path)), text)
        lines = now.split("\n")
        row = lines[place.line]
        at = row.rindex(place.version)
        lines[place.line] = row[:at] + version + row[at + len(place.version) :]
        changed[place.path] = before, "\n".join(lines)
    return changed


def read(root: str, path: str) -> str:
    with safe_path(root, path).open(newline="") as handle:
        return handle.read()


def steps(root: str, keys: list[str], version: str) -> list[dict[str, Any]]:
    """One commit for each environment, from the safest to production."""
    places = {place.key: place for place in scan(root)}
    if not keys or any(key not in places for key in keys):
        raise WorkbenchError(_("The manifests have changed: refresh the list."))
    found = []
    for key in sorted(keys, key=lambda key: ORDER.index(places[key].environment)):
        files = rewrite(root, [key], version)
        if files:
            place = places[key]
            text = message(place.environment, place.service, version)
            found.append({"message": text, "environment": place.environment, "files": files})
    if not found:
        raise WorkbenchError(_("The selected environments already have this version."))
    return found


def preview(task: Task, keys: list[str], version: str) -> list[dict[str, Any]]:
    result = []
    for step in steps(task.worktree, keys, version):
        diff = [
            line
            for path, (old, new) in step["files"].items()
            for line in difflib.unified_diff(
                old.split("\n"), new.split("\n"), path, path, lineterm="", n=2
            )
        ]
        result.append(
            {
                "message": step["message"],
                "environment": step["environment"],
                "diff": "\n".join(diff),
            }
        )
    return result


def prepare(task: Task, keys: list[str], version: str) -> Task:
    """Do the commits on a branch of their own. Nothing leaves this machine."""
    todo = steps(task.worktree, keys, version)
    services = sorted({key.split("|")[1] for key in keys})
    title = f"Release {', '.join(services)} {version}"
    location = git.create_worktree(task.project, title, uuid4().hex[:5])
    release = Task.objects.create(
        project=task.project, provider=task.provider, title=title[:200], **location
    )
    try:
        # The branch starts from the base branch: read the manifests there, not in the open folder.
        for step in steps(release.worktree, keys, version):
            for path, (_old, new) in step["files"].items():
                with safe_path(release.worktree, path).open("w", newline="") as handle:
                    handle.write(new)
            sha = git.commit(release, step["message"])
        release.commit_sha = sha
        release.commit_message = todo[-1]["message"]
        release.save(update_fields=["commit_sha", "commit_message"])
    except BaseException:
        git.remove_worktree(release)
        release.delete()
        raise
    return release
