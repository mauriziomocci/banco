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


def specification(root: Path, name: str) -> None:
    (root / "specs" / name).mkdir(parents=True)
    (root / "specs" / name / "spec.md").write_text("# Spec")


def test_a_new_copy_sees_the_only_specification_there_is(api, task: Task, sent) -> None:
    """The kit notes the current one out of git, so a new copy of the project starts without."""
    url, root = f"/api/tasks/{task.pk}/spec/", Path(task.worktree)
    specification(root, "001-group")
    view = api.get(url).json()
    assert view["feature"] == "specs/001-group"
    assert "specs/001-group/spec.md" in view["documents"]
    assert {row["name"]: row["ready"] for row in view["steps"]}["plan"]
    assert api.post(url, {"step": "plan"}, format="json").status_code == 200
    checked = run(root, ".specify/scripts/bash/check-prerequisites.sh", "--json", "--paths-only")
    assert "001-group" in checked


def test_a_specification_that_leads_outside_is_ignored(api, task: Task, tmp_path) -> None:
    specification(tmp_path / "elsewhere", "private")
    (tmp_path / "elsewhere/specs/private/tasks.md").write_text("- [x] T001 Private")
    root = Path(task.worktree)
    (root / "specs").mkdir()
    (root / "specs/001-group").symlink_to(tmp_path / "elsewhere/specs/private")
    url = f"/api/tasks/{task.pk}/spec/"
    view = api.get(url).json()
    assert (view["feature"], view["documents"], view["total"]) == ("", [], 0)
    assert api.post(url, {"step": "plan"}, format="json").status_code == 409
    # Nor is it offered among those to choose from.
    assert view["features"] == []
    chosen = api.post(url, {"feature": "specs/001-group"}, format="json")
    assert chosen.status_code == 409


def test_the_only_specification_is_noted_also_when_the_step_is_too_early(api, task: Task) -> None:
    """The step needed it: a second one that comes later does not take its place."""
    url, root = f"/api/tasks/{task.pk}/spec/", Path(task.worktree)
    specification(root, "001-group")
    assert api.post(url, {"step": "tasks"}, format="json").status_code == 409
    specification(root, "002-refund")
    assert api.get(url).json()["feature"] == "specs/001-group"


def test_a_step_leaves_a_good_record_as_it_is(task: Task) -> None:
    root = Path(task.worktree)
    specification(root, "001-group")
    record = root / ".specify/feature.json"
    speckit.install(root)
    record.write_text('{"feature_directory": "specs/001-group", "mine": true}')
    speckit.prompt(task, "plan", "")
    assert "mine" in record.read_text()


def test_with_more_than_one_specification_the_user_chooses(api, task: Task) -> None:
    root = Path(task.worktree)
    specification(root, "001-group")
    specification(root, "002-refund")
    view = api.get(f"/api/tasks/{task.pk}/spec/").json()
    assert (view["feature"], view["features"]) == ("", ["specs/001-group", "specs/002-refund"])


def test_a_constitution_still_to_write_is_not_there(api, task: Task, sent) -> None:
    url = f"/api/tasks/{task.pk}/spec/"
    assert api.post(url, {"step": "constitution"}, format="json").status_code == 200
    file = Path(task.worktree, speckit.CONSTITUTION)
    assert file.is_file() and api.get(url).json()["constitution"] == ""
    file.write_text("# Ticketing\n\n1. Tests first.\n")
    assert api.get(url).json()["constitution"] == speckit.CONSTITUTION
