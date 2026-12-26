"""Spec Kit, carried by Banco into any project."""

import json
from pathlib import Path

import pytest

from tests.conftest import run
from workbench.models import Task
from workbench.services import git, speckit

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def sent(monkeypatch) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    monkeypatch.setattr(
        "workbench.views.manager.send", lambda task, text, shown="": found.append((text, shown))
    )
    return found


def test_the_steps_follow_the_documents(api, task: Task, sent) -> None:
    url, root = f"/api/tasks/{task.pk}/spec/", Path(task.worktree)
    before = git.snapshot(task)
    ready = {row["name"]: row["ready"] for row in api.get(url).json()["steps"]}
    assert ready["specify"] and not ready["plan"] and not ready["implement"]
    assert api.post(url, {"step": "specify"}, format="json").status_code == 409
    body = {"step": "specify", "text": "Biglietti di gruppo"}
    assert api.post(url, body, format="json").status_code == 200
    text, shown = sent[-1]
    assert shown == "/speckit-specify Biglietti di gruppo"
    assert "Biglietti di gruppo" in text and "$ARGUMENTS" not in text and "name:" not in text[:200]
    # Tools stay out of the diff, documents are part of it.
    assert git.snapshot(task) == before
    assert api.post(url, {"step": "plan"}, format="json").status_code == 409

    folder = root / "specs/001-group"
    folder.mkdir(parents=True)
    (folder / "spec.md").write_text("# Spec")
    (root / ".specify/feature.json").write_text(
        json.dumps({"feature_directory": "specs/001-group"})
    )
    checked = run(root, ".specify/scripts/bash/check-prerequisites.sh", "--json", "--paths-only")
    assert "001-group" in checked
    assert api.post(url, {"step": "plan"}, format="json").status_code == 200
    (folder / "tasks.md").write_text("- [x] T001 a\n- [ ] T002 b\n- [X] T003 c\n")
    view = api.get(url).json()
    assert (view["done"], view["total"], view["feature"]) == (2, 3, "specs/001-group")
    assert "specs/001-group/spec.md" in view["documents"]
    assert api.post(url, {"step": "constitution"}, format="json").status_code == 200
    names = {row["path"] for row in api.get(f"/api/tasks/{task.pk}/diff/").json()}
    assert ".specify/memory/constitution.md" in names
    assert not any("scripts" in name for name in names)


def test_a_project_keeps_its_own_kit(task: Task) -> None:
    root = Path(task.worktree)
    (root / ".specify").mkdir()
    (root / ".claude/commands").mkdir(parents=True)
    (root / ".claude/commands/speckit.specify.md").write_text("---\na: b\n---\nMine: $ARGUMENTS")
    text, _ = speckit.prompt(task, "specify", "Rimborsi")
    assert text.endswith("Mine: Rimborsi") and not (root / ".specify/scripts").exists()


def test_a_folder_outside_the_project_is_ignored(task: Task) -> None:
    speckit.install(Path(task.worktree))
    Path(task.worktree, ".specify/feature.json").write_text('{"feature_directory": "../../.."}')
    assert speckit.view(task)["feature"] == ""
