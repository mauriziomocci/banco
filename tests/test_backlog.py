"""The list of work: what Banco reads in the tasks.md of Spec Kit."""

import re
import time
from pathlib import Path

import pytest

from tests.conftest import run
from workbench.models import Project, Task
from workbench.services import backlog, repository, speckit

TASKS = """\
# Attività: rimborsi

- [ ] T001 Senza sezione

## Fase 1: Preparazione

- [x] T002 Creare la cartella
- [ ] T003 [P] Aggiungere il modello, dipende da T002

## Fase 2: Storia utente 1 - Chiedere il rimborso (Priorità: P1) 🎯 MVP

**Obiettivo**: il cliente riceve il rimborso

### Prove

- [ ] T004 [P] [US1] Rifiutare un biglietto usato in shop/services.py
* [X] T005 [US1] Provare `POST /refunds/`, dopo T003 e T004

## Note

Nessuna voce qui.
"""


def test_the_groups_follow_the_sections_of_the_file() -> None:
    groups = backlog.read(TASKS)
    assert [(group.line, group.title, group.story, group.priority) for group in groups] == [
        (0, "", "", ""),
        (5, "Fase 1: Preparazione", "", ""),
        (10, "Chiedere il rimborso", "US1", "P1"),
    ]
    assert [[item.id for item in group.items] for group in groups] == [
        ["T001"],
        ["T002", "T003"],
        ["T004", "T005"],
    ]


def test_an_item_keeps_its_line_and_loses_its_marks() -> None:
    item = backlog.read(TASKS)[2].items[0]
    assert item.line == 16 and item.raw == TASKS.split("\n")[15]
    assert item.text == "Rifiutare un biglietto usato in shop/services.py"
    assert [item.done for group in backlog.read(TASKS) for item in group.items] == [
        False,
        True,
        False,
        False,
        True,
    ]


def test_an_item_waits_for_the_open_ones_it_names() -> None:
    """Whatever the language of the document: the number is what counts."""
    waits = {item.id: item.waits for group in backlog.read(TASKS) for item in group.items}
    assert waits["T003"] == []  # T002 is done
    assert waits["T005"] == []  # it is done itself
    after = backlog.read("- [ ] T001 a\n- [ ] T002 b\n- [ ] T003 after T001 and T002\n")
    assert after[0].items[2].waits == ["T001", "T002"]
    alone = backlog.read("- [ ] T001a Resto\n- [ ] T001 Dividere T001, poi T001a e T0012\n")
    assert alone[0].items[1].waits == ["T001a"]
    twice = backlog.read("- [ ] T001 a\n- [ ] T002 dopo T001, sempre T001\n")
    assert twice[0].items[1].waits == ["T001"]


def test_an_item_never_waits_for_one_below_it() -> None:
    """The order of the lines is the order of the work: two that name each other must not stop."""
    first, second = backlog.read("- [ ] T001 con T002\n- [ ] T002 con T001\n")[0].items
    assert (first.waits, second.waits) == ([], ["T001"])


def test_the_title_of_a_story_is_what_people_wrote() -> None:
    text = "## Pagare in contanti (P2)\n- [ ] T001 [US3] a\n## Rete - P3\n- [ ] T002 b\n"
    first, second = backlog.read(text)
    assert (first.title, first.story, first.priority) == ("Pagare in contanti", "US3", "P2")
    assert (second.title, second.story, second.priority) == ("Rete - P3", "", "")
    long = backlog.read("## Fase 3 — Storia 1 (P1)\n- [ ] T001 [US1] a\n")
    assert long[0].title == "Storia 1"


def test_a_link_at_the_start_is_not_a_mark() -> None:
    item = backlog.read("- [ ] T001 [US1] [guida](docs/x.md) da scrivere\n")[0].items[0]
    assert (item.story, item.text) == ("US1", "[guida](docs/x.md) da scrivere")


def test_a_file_written_badly_loses_nothing_that_can_be_read() -> None:
    text = (
        "- [] rotta\n- [ ] senza numero\n"
        "- [ ]T003 attaccata\n  - [x] T004\n- [-] T005 a\n[ ] T006\n"
    )
    items = backlog.read(text)[0].items
    assert [(item.line, item.id, item.text, item.done) for item in items] == [
        (2, "", "senza numero", False),
        (3, "T003", "attaccata", False),
        (4, "T004", "", True),
    ]
    assert backlog.read("") == [] and backlog.read("## Solo un titolo\n") == []


def test_both_sides_of_a_conflict_are_read() -> None:
    text = "## A\n<<<<<<< HEAD\n- [X] T001 a\n=======\n- [ ] T001 a\n>>>>>>> altro\n- [ ] T002 b\n"
    items = backlog.read(text)[0].items
    assert [(item.line, item.id, item.done) for item in items] == [
        (3, "T001", True),
        (5, "T001", False),
        (7, "T002", False),
    ]


def test_the_template_of_spec_kit_is_read_whole() -> None:
    text = (speckit.KIT / "project/templates/tasks-template.md").read_text()
    groups = backlog.read(text)
    items = [item for group in groups for item in group.items]
    assert len(items) == 34 == len(re.findall(r"^- \[ \] T", text, re.MULTILINE))
    assert [group.story for group in groups] == ["", "", "US1", "US2", "US3", ""]
    assert [group.priority for group in groups] == ["", "", "P1", "P2", "P3", ""]
    assert next(item for item in items if item.id == "T014").waits == ["T012", "T013"]


# --- which copy an epic is read from ---------------------------------------------------------
@pytest.fixture
def specs(project: Project) -> Path:
    """Two epics, committed: every copy made from now on has them."""
    for name in ("001-refunds", "002-offline"):
        write_epic(Path(project.path), name, "- [ ] T001 a\n- [ ] T002 b\n- [ ] T003 c\n")
    save(project.path, "docs: specs")
    return Path(project.path)


def write_epic(root: Path, name: str, tasks: str) -> None:
    folder = root / "specs" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "spec.md").write_text(f"# Feature Specification: {name}\n")
    (folder / "tasks.md").write_text(tasks)


def save(root: Path | str, message: str) -> None:
    run(Path(root), "git", "add", "-A")
    run(Path(root), "git", "commit", "-qm", message)


def tick(root: Path | str, number: str, name: str = "001-refunds") -> None:
    file = Path(root, "specs", name, "tasks.md")
    text = file.read_text()
    assert f"- [ ] {number} " in text
    file.write_text(text.replace(f"- [ ] {number} ", f"- [x] {number} "))


def shown(project: Project) -> list[tuple[str, str]]:
    return [
        (epic.path.removeprefix("specs/"), epic.task.title if epic.task else "")
        for epic in backlog.epics(project)
    ]


FOLDER = [("001-refunds", ""), ("002-offline", "")]


def test_epics_are_read_from_the_folder_until_a_copy_changes_them(project, specs, make_task):
    copy = make_task(title="Refunds")
    assert shown(project) == FOLDER
    tick(copy.worktree, "T001")
    assert shown(project) == [("001-refunds", "Refunds"), ("002-offline", "")]
    save(copy.worktree, "feat: first")
    assert shown(project) == [("001-refunds", "Refunds"), ("002-offline", "")]


def test_a_copy_left_behind_does_not_show_its_old_file(project, specs, make_task) -> None:
    make_task(title="Old")
    tick(specs, "T001")
    assert shown(project) == FOLDER
    save(specs, "feat: first")
    assert shown(project) == FOLDER


def test_an_epic_changed_in_two_places_has_two_rows(project, specs, make_task) -> None:
    first, second = make_task(title="First"), make_task(title="Second")
    tick(first.worktree, "T001")
    tick(second.worktree, "T003")
    rows = [("001-refunds", "First"), ("001-refunds", "Second")]
    assert sorted(shown(project)[:-1]) == rows
    tick(specs, "T002")
    assert shown(project)[0] == ("001-refunds", "") and len(shown(project)) == 4


def test_the_row_of_a_copy_goes_away_once_it_is_merged(project, specs, make_task) -> None:
    copy = make_task(title="Refunds")
    tick(copy.worktree, "T001")
    save(copy.worktree, "feat: first")
    run(specs, "git", "merge", "-q", "--no-edit", copy.branch)
    assert shown(project) == FOLDER
    tick(specs, "T002")
    assert shown(project) == FOLDER


def test_after_a_squash_the_row_stays_until_the_conversation_is_put_away(
    project, specs, make_task
) -> None:
    """Git does not know that the two are the same work: nothing is hidden on a guess."""
    copy = make_task(title="Refunds")
    tick(copy.worktree, "T001")
    save(copy.worktree, "feat: first")
    run(specs, "git", "merge", "-q", "--squash", copy.branch)
    save(specs, "feat: refunds")  # With the same message, in the same second, it is one commit.
    assert shown(project) == FOLDER
    tick(specs, "T002")
    assert shown(project) == [("001-refunds", ""), ("001-refunds", "Refunds"), FOLDER[1]]
    Task.objects.filter(pk=copy.pk).update(archived=True)
    assert shown(project) == FOLDER


def test_an_epic_just_written_is_shown_before_any_commit(project, specs, make_task) -> None:
    copy = make_task(title="New")
    write_epic(Path(copy.worktree), "003-new", "- [ ] T001 a\n")
    assert shown(project) == [*FOLDER, ("003-new", "New")]
    write_epic(specs, "003-new", "- [ ] T001 b\n")
    assert shown(project) == [*FOLDER, ("003-new", ""), ("003-new", "New")]


def test_an_epic_deleted_in_the_folder_does_not_come_back_from_an_old_copy(
    project, specs, make_task
) -> None:
    make_task(title="Old")
    run(specs, "git", "rm", "-rq", "specs/002-offline")
    save(specs, "docs: no more")
    assert shown(project) == FOLDER[:1]


def test_an_epic_deleted_in_a_copy_is_still_read_from_the_folder(project, specs, make_task):
    copy = make_task(title="Refunds")
    run(Path(copy.worktree), "git", "rm", "-rq", "specs/002-offline")
    assert shown(project) == FOLDER


def test_a_specification_without_tasks_is_an_epic_too(project, specs) -> None:
    (specs / "specs/002-offline/tasks.md").unlink()
    (specs / "specs/notes").mkdir()
    (specs / "specs/notes/readme.md").write_text("Not an epic")
    assert shown(project) == FOLDER


def test_the_folder_carries_its_own_task(project, specs, subscription, make_task) -> None:
    folder = repository.open_folder(project)
    assert [epic.task for epic in backlog.epics(project)] == [folder, folder]
    assert [epic.root for epic in backlog.epics(project)] == [specs, specs]


def test_a_copy_without_a_common_history_is_shown_beside_the_folder(project, specs, make_task):
    copy = make_task(title="Alone")
    root = Path(copy.worktree)
    run(root, "git", "checkout", "-q", "--orphan", "alone")
    tick(root, "T001")
    save(root, "feat: alone")
    assert shown(project) == [("001-refunds", ""), ("001-refunds", "Alone"), FOLDER[1]]


def test_a_copy_whose_folder_is_gone_is_left_out(project, specs, make_task) -> None:
    copy = make_task(title="Gone")
    Task.objects.filter(pk=copy.pk).update(worktree=f"{copy.worktree}-gone")
    assert shown(project) == FOLDER


def test_twenty_copies_do_not_slow_the_list(project, specs, make_task) -> None:
    """All of them behind the folder, so git is asked about each one."""
    for number in range(20):
        make_task(title=f"Copy {number}")
    tick(specs, "T001")
    save(specs, "feat: first")
    started = time.perf_counter()
    assert shown(project) == FOLDER
    assert time.perf_counter() - started < 2  # 0.5 on a free machine: this one runs tests too.
