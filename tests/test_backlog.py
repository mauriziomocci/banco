"""The list of work: what Banco reads in the tasks.md of Spec Kit."""

import difflib
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tests.conftest import run
from workbench.errors import WorkbenchError
from workbench.models import Project, Task
from workbench.services import backlog, board, history, repository, speckit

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


def test_the_details_of_an_item_are_the_lines_further_to_the_right() -> None:
    text = (
        "- [ ] T001 a\n  - in shop.py\n    with its reason\n  - [ ] T002 b\n"
        "- [ ] T003 c\r\n    first\r\n    second\r\n\n  not of T003\n- [ ] T004 d"
    )
    items = backlog.read(text)[0].items
    assert [item.details for item in items] == [
        "- in shop.py\n  with its reason",
        "",
        "first\nsecond",
        "",
    ]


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


def test_a_copy_on_a_branch_without_commits_does_not_stop_the_list(project, specs, make_task):
    task = make_task(title="Alone")
    run(Path(task.worktree), "git", "checkout", "-q", "--orphan", "alone")
    tick(task.worktree, "T001")
    assert shown(project) == [("001-refunds", ""), ("001-refunds", "Alone"), ("002-offline", "")]


def test_a_copy_whose_folder_is_gone_is_left_out(project, specs, make_task) -> None:
    copy = make_task(title="Gone")
    Task.objects.filter(pk=copy.pk).update(worktree=f"{copy.worktree}-gone")
    assert shown(project) == FOLDER


def test_a_project_whose_folder_is_gone_is_not_an_empty_list(project, specs) -> None:
    shutil.rmtree(specs)
    with pytest.raises(WorkbenchError, match="folder does not exist"):
        backlog.epics(project)


def test_a_document_that_links_out_of_the_project_is_not_read(project, specs, tmp_path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text("- [ ] T001 secret\n")
    folder = specs / "specs/003-link"
    folder.mkdir()
    (folder / "tasks.md").symlink_to(outside)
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


# --- writing one item ------------------------------------------------------------------------
PLAN = """\
# Tasks: refunds

## Phase 1: Setup

- [ ] T001 Make the folder
- [x] T002 [P] Add the model

## Phase 2: User Story 1 - Ask (Priority: P1)

### Tests

- [ ] T003 [P] [US1] Refuse a used ticket
  - in shop/services.py
  - with its reason
- [ ] T004 [US1] Add the page

**Checkpoint**: it works
"""
REFUNDS = "specs/001-refunds"


@pytest.fixture
def plan(specs: Path, task: Task) -> Path:
    file = Path(task.worktree, REFUNDS, "tasks.md")
    file.write_text(PLAN)
    return file


def change(task: Task, action: str, line: int, **values: object) -> list[str]:
    """Do it as somebody who has just read the file, and tell which lines are not the same."""
    file = Path(task.worktree, REFUNDS, "tasks.md")
    before = file.read_text()
    expected = before.split("\n")[line - 1]
    board.write(task, REFUNDS, backlog.Change(action, line, expected, **values))
    rows = difflib.ndiff(before.splitlines(), file.read_text().splitlines())
    return [row for row in rows if row[0] in "+-"]


def test_editing_an_item_keeps_its_number_and_its_marks(plan, task) -> None:
    assert change(task, "edit", 12, text="  Refuse it\n twice ") == [
        "- - [ ] T003 [P] [US1] Refuse a used ticket",
        "+ - [ ] T003 [P] [US1] Refuse it twice",
    ]


def test_an_item_is_ticked_and_opened_again(plan, task) -> None:
    done = ["- - [ ] T001 Make the folder", "+ - [X] T001 Make the folder"]
    assert change(task, "tick", 5, state="done") == done
    assert change(task, "tick", 5, state="done") == []
    assert change(task, "tick", 6, state="done") == []  # Written [x], and it stays so.
    assert change(task, "tick", 5, state="todo") == [
        "- - [X] T001 Make the folder",
        "+ - [ ] T001 Make the folder",
    ]


def test_removing_an_item_takes_its_details_and_nothing_else(plan, task) -> None:
    assert change(task, "remove", 12) == [
        "- - [ ] T003 [P] [US1] Refuse a used ticket",
        "-   - in shop/services.py",
        "-   - with its reason",
    ]


def test_removing_an_item_leaves_the_ones_below_it(plan, task) -> None:
    plan.write_text("## A\n- [ ] T001 a\n  more\n  - [ ] T002 b\n")
    change(task, "remove", 2)
    assert plan.read_text() == "## A\n  - [ ] T002 b\n"


def test_an_item_moves_among_the_ones_of_its_section(plan, task) -> None:
    def order() -> list[str]:
        return [item.id for group in backlog.read(plan.read_text()) for item in group.items]

    change(task, "move", 15, step=-1)
    assert order() == ["T001", "T002", "T004", "T003"]
    assert "[US1] Refuse a used ticket\n  - in shop/services.py\n" in plan.read_text()
    change(task, "move", 12, step=1)
    assert plan.read_text() == PLAN
    # The first and the last of a section stay where they are.
    assert change(task, "move", 12, step=-1) == [] == change(task, "move", 15, step=1)


def test_a_new_item_goes_last_in_its_section_with_a_new_number(plan, task) -> None:
    assert change(task, "add", 8, text="Show the reason") == ["+ - [ ] T005 [US1] Show the reason"]
    assert plan.read_text().split("\n")[15] == "- [ ] T005 [US1] Show the reason"
    assert change(task, "add", 3, text="Install") == ["+ - [ ] T006 Install"]


def test_a_new_item_goes_after_the_details_of_the_last_one(plan, task) -> None:
    plan.write_text("## A\n- [ ] T001 a\n  more\n\nThe end\n")
    assert change(task, "add", 1, text="b") == ["+ - [ ] T002 b"]
    assert plan.read_text() == "## A\n- [ ] T001 a\n  more\n- [ ] T002 b\n\nThe end\n"


def test_the_ends_of_the_lines_stay_as_they_are(plan, task) -> None:
    plan.write_bytes(b"## A\r\n- [ ] T001 a\r\n- [ ] T002 b\r\n")
    for item in (
        backlog.Change("edit", 2, "- [ ] T001 a\r", text="c"),
        backlog.Change("add", 1, "## A\r", text="d"),
        backlog.Change("move", 3, "- [ ] T002 b\r", step=1),
    ):
        board.write(task, REFUNDS, item)
    assert plan.read_bytes() == b"## A\r\n- [ ] T001 c\r\n- [ ] T003 d\r\n- [ ] T002 b\r\n"


def test_an_old_reading_of_the_file_writes_nothing(plan, task) -> None:
    for line, expected in ((5, "- [ ] T001 Make"), (99, "- [ ] T001 Make the folder"), (0, "x")):
        with pytest.raises(WorkbenchError, match="changed in the meantime"):
            board.write(task, REFUNDS, backlog.Change("remove", line, expected))
    assert plan.read_text() == PLAN


@pytest.mark.parametrize(
    ("action", "line", "message"),
    [
        ("edit", 12, "Write the text"),
        ("add", 8, "Write the text"),
        ("remove", 8, "Unknown action"),
        ("add", 12, "Unknown action"),
        ("dance", 12, "Unknown action"),
    ],
)
def test_what_makes_no_sense_is_refused(plan, task, action: str, line: int, message: str) -> None:
    with pytest.raises(WorkbenchError, match=message):
        change(task, action, line, text=" \n ")
    assert plan.read_text() == PLAN


@pytest.mark.parametrize("path", ["specs/009-none", "../001-refunds", "", "specs/../specs/001"])
def test_only_an_epic_of_this_copy_is_written(plan, task, path: str) -> None:
    with pytest.raises(WorkbenchError, match="gone"):
        board.write(
            task, path, backlog.Change("tick", 5, "- [ ] T001 Make the folder", state="done")
        )


def test_a_file_that_leaves_the_project_is_not_written(plan, task, tmp_path) -> None:
    outside = tmp_path / "outside.md"
    outside.write_text(PLAN)
    plan.unlink()
    plan.symlink_to(outside)
    with pytest.raises(WorkbenchError, match="outside the worktree"):
        change(task, "tick", 5, state="done")
    assert outside.read_text() == PLAN


def test_a_file_in_conflict_is_not_written(project, specs, task) -> None:
    tick(task.worktree, "T001")
    save(task.worktree, "feat: here")
    run(specs, "sed", "-i.bak", "s/T001 a/T001 z/", "specs/001-refunds/tasks.md")
    save(specs, "docs: there")
    with pytest.raises(subprocess.CalledProcessError):
        run(Path(task.worktree), "git", "merge", "main")
    with pytest.raises(WorkbenchError, match="conflicts to resolve"):
        change(task, "tick", 1, state="done")


def test_what_was_there_before_can_be_brought_back(plan, task) -> None:
    assert change(task, "tick", 5, state="todo") == []
    assert history.versions(task, f"{REFUNDS}/tasks.md") == []
    change(task, "remove", 5)
    [version] = history.versions(task, f"{REFUNDS}/tasks.md")
    assert history.content(task, f"{REFUNDS}/tasks.md", version["id"]) == PLAN
    assert "edits in the backlog" in version["label"]
