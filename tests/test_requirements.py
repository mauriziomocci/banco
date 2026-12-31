"""What a project says it needs: its packages and its version of Python."""

from pathlib import Path

import pytest

from workbench.services.requirements import WantedPython, declared, wanted_python

NO_DOCKER: list[tuple[str, str]] = []


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root.resolve()


def asked(root: Path) -> list[str]:
    return [package.asked for package in declared(root).packages]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("celery==5.4.0\nredis\n", ["celery==5.4.0", "redis"]),
        ("# a comment\n\ncelery  # why\n", ["celery"]),
        ("celery==5.4.0 \\\n    --hash=sha256:aa \\\n    --hash=sha256:bb\nredis\n", 2),
        ("--index-url https://example.com\n-e .\n./lib\nredis\n", ["redis"]),
        ("celery>=5,<6\n<<<<<<< HEAD\nredis\n", ["celery<6,>=5", "redis"]),
        ("django[argon2]>=5\n", ["django>=5"]),
        ("shop @ https://example.com/shop.zip\n", ["shop"]),
        ("redis\nredis\n", ["redis"]),
    ],
)
def test_the_packages_of_a_requirements_file(tmp_path, text, expected) -> None:
    root = write(tmp_path, {"requirements.txt": text})
    if expected == 2:
        expected = ["celery==5.4.0", "redis"]
    assert asked(root) == expected
    assert declared(root).source == "requirements.txt"


def test_a_file_that_includes_others(tmp_path) -> None:
    root = write(
        tmp_path,
        {
            "requirements.txt": "-r requirements/base.txt\n--requirement=more.txt\ncelery\n",
            "requirements/base.txt": "-r ../requirements.txt\ndjango\n",
            "more.txt": "redis\n",
        },
    )
    assert asked(root) == ["django", "redis", "celery"]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("Dockerfile", "FROM python:3.4\n"),
        (".python-version", "3.4\n"),
        ("pyproject.toml", '[project]\nrequires-python = "==3.4"\ndependencies = ["celery"]\n'),
    ],
)
def test_a_link_that_leaves_the_project_tells_nothing(tmp_path, name, text) -> None:
    write(tmp_path / "other", {name: text})
    root = write(tmp_path / "shop", {"README.md": ""})
    (root / name).symlink_to(tmp_path / "other" / name)
    dockerfiles = [(name, "")] if name == "Dockerfile" else []
    assert wanted_python(root, "3.9", dockerfiles).version == ""
    assert asked(root) == []


def test_a_list_that_cannot_be_read_tells_nothing(tmp_path) -> None:
    root = write(tmp_path, {"requirements.txt": "celery\n"})
    (root / "requirements.txt").chmod(0)
    assert asked(root) == []


def test_a_file_outside_the_project_is_not_read(tmp_path) -> None:
    (tmp_path / "private.txt").write_text("secretname\n")
    root = write(tmp_path / "shop", {"requirements.txt": "-r ../private.txt\ncelery\n"})
    (root / "link.txt").symlink_to(tmp_path / "private.txt")
    write(root, {"requirements.txt": "-r ../private.txt\n-r link.txt\ncelery\n"})
    assert asked(root) == ["celery"]


@pytest.mark.parametrize(
    ("files", "source"),
    [
        ({"requirements/base.txt": "a\n", "requirements/local.txt": "b\n"}, "local"),
        ({"requirements/base.txt": "a\n", "requirements/dev.txt": "b\n"}, "dev"),
        ({"requirements/base.txt": "a\n", "requirements/production.txt": "b\n"}, "base"),
    ],
)
def test_the_list_for_this_machine_comes_first(tmp_path, files, source) -> None:
    assert declared(write(tmp_path, files)).source == f"requirements/{source}.txt"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('[project]\ndependencies = ["celery>=5", "redis"]\n', ["celery>=5", "redis"]),
        ('[tool.poetry.dependencies]\npython = "^3.12"\ncelery = "^5.4"\n', ["celery ^5.4"]),
        ('[tool.poetry.dependencies]\ncelery = {version = "^5", extras = ["x"]}\n', ["celery ^5"]),
        ('[tool.poetry.dependencies]\ncelery = {git = "https://example.com"}\n', ["celery"]),
        ('[tool.poetry.dependencies]\na = {version = "1", optional = true}\nb = "*"\n', ["b *"]),
        ('[tool.poetry.dependencies]\na = {version = "1", python = "<3.8"}\n', []),
        ("[tool.ruff]\nline-length = 100\n", []),
        ("[project\n", []),
        ('project = "x"\n', []),
        ('[project]\ndependencies = "celery"\n', []),
        ('tool = {poetry = {dependencies = ["celery"]}}\n', []),
    ],
)
def test_the_packages_of_pyproject(tmp_path, text, expected) -> None:
    root = write(tmp_path, {"pyproject.toml": text})
    assert asked(root) == expected
    assert declared(root).source == ("pyproject.toml" if expected else "")


def test_an_empty_requirements_file_leaves_the_word_to_pyproject(tmp_path) -> None:
    text = '[project]\ndependencies = ["celery"]\n'
    root = write(tmp_path, {"requirements.txt": "# see pyproject\n", "pyproject.toml": text})
    assert declared(root).source == "pyproject.toml"


@pytest.mark.parametrize(
    ("text", "stage", "version"),
    [
        ("FROM python:3.12-slim\n", "", "3.12"),
        ("FROM python:3.12.4-slim-bookworm AS base\n", "", "3.12"),
        ("FROM docker.io/library/python:3.11\n", "", "3.11"),
        ("from --platform=linux/amd64 python:3.13\nRUN x\n", "", "3.13"),
        ("FROM python:3.12 AS base\nFROM base AS run\n", "", "3.12"),
        ("FROM python:3.12 AS app\nFROM nginx:1.27 AS web\n", "", ""),
        ("FROM python:3.12 AS app\nFROM nginx:1.27 AS web\n", "app", "3.12"),
        ("FROM python:3.11 AS old\nFROM python:3.12\n", "", "3.12"),
        ("ARG V=3.12\nFROM python:${V}-slim\n", "", ""),
        ("FROM python:3-slim\n", "", ""),
        ("FROM ubuntu:24.04\n", "", ""),
        ("FROM mypython:3.12\n", "", ""),
        ("# FROM python:3.12\n", "", ""),
    ],
)
def test_the_python_of_a_dockerfile(tmp_path, text, stage, version) -> None:
    root = write(tmp_path, {"docker/Dockerfile": text, ".python-version": "3.9\n"})
    found = wanted_python(root, "3.9", [("docker/Dockerfile", stage)])
    assert found == WantedPython(version, "docker/Dockerfile")


def test_the_first_dockerfile_that_tells_the_version(tmp_path) -> None:
    root = write(
        tmp_path, {"db/Dockerfile": "FROM postgres:17\n", "web/Dockerfile": "FROM python:3.12\n"}
    )
    found = wanted_python(root, "3.9", [("db/Dockerfile", ""), ("web/Dockerfile", "")])
    assert found == WantedPython("3.12", "web/Dockerfile")


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({".python-version": "3.12.4\n"}, WantedPython("3.12", ".python-version")),
        ({".python-version": "shop-env\n"}, WantedPython()),
        ({}, WantedPython()),
        (
            {
                ".python-version": "3.12\n",
                "pyproject.toml": '[project]\nrequires-python = ">=3.13"',
            },
            WantedPython("3.12", ".python-version"),
        ),
        (
            {"pyproject.toml": '[project]\nrequires-python = ">=3.11"'},
            WantedPython("3.11", "pyproject.toml"),
        ),
        ({"pyproject.toml": '[project]\nrequires-python = ">=3.8"'}, WantedPython()),
        ({"pyproject.toml": '[project]\nrequires-python = "<3.8"'}, WantedPython()),
        ({"pyproject.toml": '[project]\nrequires-python = "new"'}, WantedPython()),
        ({"pyproject.toml": "[project]\nrequires-python = 3"}, WantedPython()),
    ],
)
def test_the_python_of_a_project_without_a_dockerfile(tmp_path, files, expected) -> None:
    assert wanted_python(write(tmp_path, files), "3.9", NO_DOCKER) == expected
