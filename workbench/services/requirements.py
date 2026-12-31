"""What a project says it needs: its packages and its version of Python.

Its files are only read, and nothing of the project runs. One that cannot be understood says
nothing: who asks goes on as if it were not there.
"""

import re
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.markers import Marker
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name

# How a file meant for the machine of who writes the code is called, the likeliest first.
FOR_THIS_MACHINE = ("local", "dev", "development")
PYPROJECT = "pyproject.toml"
LISTS = ("requirements.txt", *(f"requirements/{kind}.txt" for kind in (*FOR_THIS_MACHINE, "base")))
INCLUDE = re.compile(r"(?:-r|--requirement)[ =]*(.+)")
CONDITIONS = {"optional", "markers", "python", "platform"}
FROM = re.compile(r"^\s*FROM\s+(?:--\S+\s+)*(\S+)(?:\s+AS\s+(\S+))?\s*$", re.I | re.M)
PYTHON_IMAGE = re.compile(r"(?:\S*/)?python:(\d+\.\d+)\S*")
VERSION = re.compile(r"\d+\.\d+")


@dataclass(frozen=True)
class Package:
    name: str
    asked: str  # as the project writes it, to be shown
    marker: Marker | None = None


@dataclass(frozen=True)
class Declared:
    source: str = ""
    packages: tuple[Package, ...] = ()


@dataclass(frozen=True)
class WantedPython:
    """No version: the source does not tell it. No source: nothing asks for another Python."""

    version: str = ""
    source: str = ""


def declared(root: Path) -> Declared:
    """The packages of the first list that has some, with those of the files it includes."""
    for name in LISTS:
        if packages := tuple(dict.fromkeys(_listed(root / name, root, set()))):
            return Declared(name, packages)
    packages = tuple(_in_pyproject(root))
    return Declared(PYPROJECT, packages) if packages else Declared()


def wanted_python(root: Path, here: str, dockerfiles: Iterable[tuple[str, str]]) -> WantedPython:
    """The Python to use instead of this one: of the images first, each a file and its stage."""
    unknown = WantedPython()
    for name, stage in dockerfiles:
        if version := _image_python(_text(root / name, root), stage):
            return WantedPython(version, name)
        unknown = unknown if unknown.source else WantedPython(source=name)
    if unknown.source:
        return unknown
    if match := VERSION.match(_text(root / ".python-version", root)):
        return WantedPython(match[0], ".python-version")
    return _least_python(root, here)


def _text(path: Path, root: Path) -> str:
    """Nothing for a file that a link, or a ".." of a list, takes out of the project."""
    path = path.resolve()
    try:
        return path.read_text(errors="replace") if path.is_relative_to(root) else ""
    except OSError:
        return ""


def _listed(path: Path, root: Path, seen: set[Path]) -> Iterator[Package]:
    path = path.resolve()
    if path in seen:
        return
    seen.add(path)
    for line in _text(path, root).replace("\\\n", " ").splitlines():
        text = re.split(r"(?:^|\s)#", line)[0].strip()
        if match := INCLUDE.fullmatch(text):
            yield from _listed(path.parent / match[1], root, seen)
        elif package := _package(re.split(r"\s--", text)[0]):
            yield package


def _package(text: str) -> Package | None:
    """None for an option of pip, a folder, an address without a name, a broken line."""
    try:
        found = Requirement(text)
    except InvalidRequirement:
        return None
    return Package(canonicalize_name(found.name), f"{found.name}{found.specifier}", found.marker)


def _table(value: Any, *names: str) -> dict[str, Any]:
    for name in names:
        value = value.get(name) if isinstance(value, dict) else None
    return value if isinstance(value, dict) else {}


def _pyproject(root: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(_text(root / PYPROJECT, root))
    except tomllib.TOMLDecodeError:
        return {}


def _in_pyproject(root: Path) -> Iterator[Package]:
    data = _pyproject(root)
    listed = _table(data, "project").get("dependencies")
    for text in listed if isinstance(listed, list) else []:
        if package := _package(str(text)):
            yield package
    for name, value in _table(data, "tool", "poetry", "dependencies").items():
        details = value if isinstance(value, dict) else {"version": value}
        if name != "python" and not CONDITIONS & details.keys():
            asked = f"{name} {details.get('version', '')}".strip()
            yield Package(canonicalize_name(name), asked)


def _image_python(dockerfile: str, stage: str) -> str:
    """The version of a stage, or of the last one, which is what Docker builds."""
    stages: dict[str, str] = {}
    version = ""
    for image, name in FROM.findall(dockerfile):
        match = PYTHON_IMAGE.fullmatch(image)
        version = match[1] if match else stages.get(image.lower(), "")
        stages[name.lower()] = version
    return stages.get(stage.lower(), "") if stage else version


def _least_python(root: Path, here: str) -> WantedPython:
    text = str(_table(_pyproject(root), "project").get("requires-python", ""))
    try:
        fits = SpecifierSet(text).contains(here)
    except InvalidSpecifier:
        return WantedPython()
    match = re.search(r"(?:>=|~=|==)\s*(\d+\.\d+)", text)
    return WantedPython(match[1], PYPROJECT) if match and not fits else WantedPython()
