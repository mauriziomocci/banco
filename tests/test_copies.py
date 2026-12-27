"""One card, several copies of its epic: where what was done in a copy is worth."""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model

from tests.conftest import run
from workbench.models import Project, Task, WorkItem
from workbench.services import backlog, board, repository

EPIC = "specs/001-refunds"
KEY = "Add the model"
OTHERS = "\n\nSome text, so that\nthe lines of two items\nnever touch each other.\n\n"
TASKS = OTHERS.join(
    ["# Tasks", f"- [ ] T001 {KEY}", "- [ ] T002 Write the view", "- [ ] T003 Try it", ""]
)

MakeTask = Callable[..., Task]


@pytest.fixture
def root(project: Project) -> Path:
    """The folder of the project, with an epic that every copy starts from."""
    folder = Path(project.path, EPIC)
    folder.mkdir(parents=True)
    (folder / "spec.md").write_text("# Refunds\n")
    (folder / "tasks.md").write_text(TASKS)
    save(project.path)
    return Path(project.path)


def save(root: str | Path, message: str = "feat: x") -> None:
    run(Path(root), "git", "add", "-A")
    run(Path(root), "git", "commit", "-qm", message)


def merge(root: str | Path, name: str, how: str = "--no-edit") -> None:
    run(Path(root), "git", "merge", "-q", how, name)


def tick(root: str | Path, number: int, box: str = "x") -> None:
    file = Path(root, EPIC, "tasks.md")
    old = f"[{' ' if box == 'x' else 'x'}] T00{number}"
    assert old in file.read_text()
    file.write_text(file.read_text().replace(old, f"[{box}] T00{number}"))


def card(project: Project, task: Task | None = None, state: str = "done") -> WorkItem:
    return project.work_items.create(epic=EPIC, key=KEY, state=state, task=task)


def take(task: Task, item: WorkItem) -> None:
    Task.objects.filter(pk=task.pk).update(doing=item)


def seen(project: Project, number: str = "T001") -> dict[str, str]:
    """The column of an item in each copy on the board."""
    cards = {item.key: item for item in project.work_items.filter(epic=EPIC)}
    tips = backlog.tips(project)
    found = {}
    for epic in backlog.epics(project):
        groups = backlog.read((epic.root / EPIC / "tasks.md").read_text())
        for item, _card, column, _proofs in board.placed(epic, groups, cards, tips):
            if item.id == number:
                name = "folder" if epic.root == Path(project.path) else epic.task.title
                found[name] = column
    return found


# --- what was done in a copy counts there ----------------------------------------------------
def test_an_item_closed_in_a_copy_is_not_closed_in_another(project, root, make_task) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    tick(a.worktree, 1)
    tick(b.worktree, 3)
    card(project, a)
    assert seen(project) == {"A": "done", "B": "todo"}
    tick(b.worktree, 1)
    assert seen(project) == {"A": "done", "B": "review"}


def test_an_item_the_user_started_in_a_copy_is_started_only_there(project, root, make_task) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    tick(a.worktree, 2)
    tick(b.worktree, 3)
    card(project, a, "doing")
    assert seen(project) == {"A": "doing", "B": "todo"}


def test_the_folder_is_one_copy_with_or_without_its_conversation(
    project, root, subscription
) -> None:
    tick(root, 1)
    item = card(project)
    assert seen(project) == {"folder": "done"}
    own = repository.open_folder(project)
    assert seen(project) == {"folder": "done"}
    WorkItem.objects.filter(pk=item.pk).update(task=own)
    assert seen(project) == {"folder": "done"}


# --- and wherever git says it already is -----------------------------------------------------
def test_a_merged_item_stays_closed_while_both_go_on(project, root, make_task) -> None:
    a = make_task(title="A")
    tick(a.worktree, 1)
    save(a.worktree)
    card(project, a)
    merge(root, a.branch)
    assert seen(project) == {"folder": "done"}
    tick(root, 2)
    save(root)
    tick(a.worktree, 3)
    assert seen(project) == {"folder": "done", "A": "done"}


def test_a_merge_of_two_lines_of_work_keeps_the_item_closed(project, root, make_task) -> None:
    a = make_task(title="A")
    tick(a.worktree, 1)
    save(a.worktree)
    card(project, a)
    tick(root, 3)
    save(root)
    merge(root, a.branch)
    assert seen(project) == {"folder": "done"}


def test_an_item_closed_before_the_copies_left_is_closed_in_them(project, root, make_task) -> None:
    tick(root, 1)
    save(root)
    card(project)
    for title, number in (("A", 2), ("B", 3)):
        tick(make_task(title=title).worktree, number)
    assert seen(project) == {"A": "done", "B": "done"}


def test_a_copy_gets_the_closed_items_when_it_is_updated(project, root, make_task) -> None:
    a = make_task(title="A")
    tick(a.worktree, 3)
    save(a.worktree)
    tick(root, 1)
    save(root)
    card(project)
    assert seen(project) == {"folder": "done", "A": "todo"}
    merge(a.worktree, run(root, "git", "rev-parse", "HEAD").strip())
    assert seen(project) == {"A": "done"}


def test_a_copy_that_took_in_another_has_its_closed_items(project, root, make_task) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    tick(a.worktree, 1)
    save(a.worktree)
    card(project, a)
    merge(b.worktree, a.branch)
    tick(b.worktree, 3)
    assert seen(project) == {"A": "done", "B": "done"}


# --- when git cannot say it, the user looks again --------------------------------------------
def test_after_a_squash_the_item_is_to_be_looked_at_again(project, root, make_task) -> None:
    a = make_task(title="A")
    tick(a.worktree, 1)
    save(a.worktree)
    item = card(project, a)
    merge(root, a.branch, "--squash")
    save(root, "feat: squash")
    assert seen(project) == {"folder": "review"}
    WorkItem.objects.filter(pk=item.pk).update(task=None)
    assert seen(project) == {"folder": "done"}


def test_work_put_away_without_a_merge_is_not_done_in_the_folder(project, root, make_task) -> None:
    a = make_task(title="A")
    tick(a.worktree, 1)
    save(a.worktree)
    card(project, a)
    Task.objects.filter(pk=a.pk).update(archived=True)
    assert seen(project) == {"folder": "todo"}
    tick(root, 1)
    assert seen(project) == {"folder": "review"}


def test_a_copy_without_a_common_history_has_nothing_of_the_others(
    project, root, make_task
) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    tick(a.worktree, 1)
    card(project, a)
    tick(root, 1)
    save(root)
    run(Path(b.worktree), "git", "checkout", "-q", "--orphan", "alone")
    tick(b.worktree, 1)
    tick(b.worktree, 3)
    assert seen(project)["B"] == "review"
    save(b.worktree)
    assert seen(project)["B"] == "review"


def test_a_text_corrected_after_the_copy_left_is_looked_at_again(project, root, make_task) -> None:
    tick(root, 1)
    save(root)
    item = card(project)
    a = make_task(title="A")
    file = Path(a.worktree, EPIC, "tasks.md")
    file.write_text(file.read_text().replace(KEY, "Add the Refund model"))
    WorkItem.objects.filter(pk=item.pk).update(key="Add the Refund model")
    assert seen(project) == {"A": "review"}


NEW = "Add the Refund model"


def correct(root: str | Path, project: Project, state: str = "todo") -> WorkItem:
    """The user corrects the text of an item in this copy, and its card follows."""
    file = Path(root, EPIC, "tasks.md")
    file.write_text(file.read_text().replace(KEY, NEW))
    return project.work_items.create(epic=EPIC, key=NEW, state=state)


def test_an_old_text_ticked_in_a_copy_is_to_be_reviewed(project, root, make_task) -> None:
    """That copy was equal to the folder: nobody saw that it kept the text of before."""
    a = make_task(title="A")
    correct(root, project)
    tick(a.worktree, 2)
    assert seen(project) == {"folder": "todo", "A": "backlog"}
    tick(a.worktree, 1)
    assert seen(project) == {"folder": "todo", "A": "review"}
    save(a.worktree)
    assert seen(project)["A"] == "review"
    assert seen(project, "T002")["A"] == "done"  # Its text is the same everywhere.


def test_an_old_text_ticked_in_the_folder_is_to_be_reviewed(project, root, make_task) -> None:
    a = make_task(title="A")
    correct(a.worktree, project)
    tick(root, 1)
    save(root)
    assert seen(project)["folder"] == "review"


def test_an_old_text_that_was_done_before_the_copies_left_stays_done(
    project, root, make_task
) -> None:
    tick(root, 1)
    save(root)
    a = make_task(title="A")
    correct(root, project)
    tick(a.worktree, 2)
    assert seen(project)["A"] == "done"


def test_a_text_removed_in_a_copy_that_has_no_card_for_it_is_as_any_other(
    project, root, make_task
) -> None:
    a = make_task(title="A")
    project.work_items.create(epic=EPIC, key="Gone everywhere", state="todo")
    file = root / EPIC / "tasks.md"
    file.write_text(file.read_text().replace(KEY, NEW))
    tick(a.worktree, 1)
    assert seen(project)["A"] == "done"


def test_a_copy_that_cannot_be_read_does_not_close_the_board(project, root, make_task) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    correct(root, project)
    tick(a.worktree, 1)
    Path(b.worktree, EPIC, "tasks.md").write_text("x" * 2_000_000)
    epics = board.overview(project)[1]
    [found] = [epic for epic in epics if epic["task"] == a.pk]
    assert found["groups"][0]["items"][0]["state"] == "review"


def test_an_old_text_is_closed_once_it_is_on_the_board(api, project, root, make_task) -> None:
    a = make_task(title="A")
    correct(root, project)
    for number in (1, 2, 3):
        tick(a.worktree, number)

    def epic() -> dict:
        return next(it for it in board.overview(project)[1] if it["task"] == a.pk)

    assert epic()["state"] is None  # Not done: one of its items is to be reviewed.
    line = epic()["groups"][0]["items"][0]
    board.bring(project, get_user_model().objects.get(), EPIC, [KEY], a)
    assert seen(project)["A"] == "review"
    board.write(a, EPIC, backlog.Change("tick", line["line"], line["raw"], state="done"))
    assert seen(project)["A"] == "done"


def test_a_copy_whose_folder_is_gone_says_nothing_to_the_others(project, root, make_task) -> None:
    a = make_task(title="A")
    tick(a.worktree, 1)
    card(project, a)
    shutil.rmtree(a.worktree)
    tick(root, 1)
    assert seen(project) == {"folder": "review"}
    run(root, "git", "worktree", "prune")
    assert seen(project) == {"folder": "review"}


def test_a_project_whose_git_folder_is_elsewhere_is_read_like_the_others(
    project, root, make_task, tmp_path
) -> None:
    """As in a submodule: git lists that folder instead of the one of the project."""
    run(root, "git", "init", "-q", "--separate-git-dir", str(tmp_path / "elsewhere"))
    a = make_task(title="A")
    tick(a.worktree, 1)
    save(a.worktree)
    card(project, a)
    merge(root, a.branch)
    tick(root, 2)
    assert seen(project) == {"folder": "done"}


# --- the copy that has an item in its hands --------------------------------------------------
def test_a_copy_equal_to_the_folder_is_shown_when_it_takes_an_item(
    project, root, make_task
) -> None:
    a = make_task(title="A")
    item = card(project, state="todo")
    assert seen(project) == {"folder": "todo"}
    take(a, item)
    assert seen(project) == {"A": "doing"}
    tick(root, 2)
    assert seen(project) == {"folder": "todo", "A": "doing"}


def test_only_the_item_in_hand_is_in_progress(project, root, make_task) -> None:
    a = make_task(title="A")
    take(a, project.work_items.create(epic=EPIC, key="Write the view", state="todo"))
    card(project, state="todo")
    tick(a.worktree, 1)
    assert (seen(project), seen(project, "T002")) == ({"A": "review"}, {"A": "doing"})


def test_an_item_by_hand_shows_no_copy_of_an_epic(project, root, make_task) -> None:
    take(make_task(title="A"), project.work_items.create(title="By hand", state="doing"))
    assert seen(project) == {"folder": "backlog"}


def test_a_copy_that_lost_the_epic_it_works_on_is_not_shown(project, root, make_task) -> None:
    a = make_task(title="A")
    take(a, card(project, state="todo"))
    shutil.rmtree(Path(a.worktree, EPIC))
    assert seen(project) == {"folder": "todo"}


# --- the same text twice ---------------------------------------------------------------------
def test_a_text_that_is_twice_in_a_copy_stops_only_that_copy(project, root, make_task) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    tick(a.worktree, 1)
    card(project, a)
    with Path(b.worktree, EPIC, "tasks.md").open("a") as file:
        file.write(f"- [x] T004 {KEY}\n")
    assert seen(project) == {"A": "done", "B": "blocked"}
    assert seen(project, "T004") == {"B": "blocked"}


def test_a_text_that_is_twice_without_a_card_is_read_as_any_other(project, root) -> None:
    with Path(root, EPIC, "tasks.md").open("a") as file:
        file.write(f"- [x] T004 {KEY}\n")
    assert (seen(project), seen(project, "T004")) == ({"folder": "backlog"}, {"folder": "done"})


def test_the_common_point_of_two_copies_is_asked_once(
    project, root, make_task, monkeypatch
) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    tick(a.worktree, 1)
    tick(b.worktree, 3)
    for key in (KEY, "Write the view", "Try it"):
        project.work_items.create(epic=EPIC, key=key, state="done", task=a)
    asked: list[str] = []
    real = backlog.capture
    monkeypatch.setattr(
        backlog, "capture", lambda args, *more: asked.append(args[1]) or real(args, *more)
    )
    assert seen(project) == seen(project) == {"A": "done", "B": "todo"}
    assert (asked.count("merge-base"), asked.count("show")) == (1, 1)
