"""The whole board, as the window reads it: the items by hand and the epics of Spec Kit."""

import subprocess
from pathlib import Path
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from tests.conftest import run
from tests.test_copies import EPIC, KEY, card, merge, save, take, tick
from tests.test_copies import root as root  # the project with an epic
from workbench.models import Evidence, Project, Task, WorkItem
from workbench.services import backlog, git, repository

CARD = {
    "id",
    "epic",
    "key",
    "number",
    "title",
    "description",
    "state",
    "priority",
    "author",
    "task",
    "attached",
    "comments",
    "created_at",
    "updated_at",
}


@pytest.fixture
def read(api: APIClient, project: Project) -> Any:
    def ask() -> dict[str, Any]:
        answer = api.get(f"/api/projects/{project.pk}/backlog/")
        assert answer.status_code == 200, answer.data
        return answer.data

    return ask


def write(root: str | Path, text: str, name: str = EPIC) -> None:
    folder = Path(root, name)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "tasks.md").write_text(text)


def lines(epic: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {line["number"]: line for group in epic["groups"] for line in group["items"]}


def face(item: dict[str, Any], *names: str) -> list[Any]:
    return [item[name] for name in names]


def test_the_board_of_an_empty_project_is_empty(read) -> None:
    assert read() == {"items": [], "epics": []}


def test_the_board_is_only_for_who_signed_in_and_for_a_project_that_exists(api, project) -> None:
    assert APIClient().get(f"/api/projects/{project.pk}/backlog/").status_code == 403
    assert api.get(f"/api/projects/{project.pk + 1}/backlog/").status_code == 404


def test_the_items_by_hand_keep_the_order_of_the_user(project, read) -> None:
    for position, title in enumerate(("Second", "Third"), 1):
        project.work_items.create(title=title, position=position, state="review")
    project.work_items.create(title="First").comments.create(body="a")
    items = read()["items"]
    assert [face(item, "title", "state", "comments", "attached") for item in items] == [
        ["First", "backlog", 1, True],
        ["Second", "review", 0, True],
        ["Third", "review", 0, True],
    ]
    assert items[0].keys() == CARD


def test_an_epic_says_everything_its_page_shows(project, root, read) -> None:
    text = (
        "# Tasks: Refunds\n\n## Phase 2: Story 1 - Ask (Priority: P1)\n\n"
        "- [x] T001 [US1] Add the model\n- [ ] T002 [US1] Write the view, after T003\n"
        "- [ ] T003 [P] [US1] Try it\n  - by hand\n- [ ] T004 Close, after T003\n"
    )
    write(root, text)
    Path(root, EPIC, "spec.md").write_text("Notes\n# Feature Specification: Refunds: tickets\n")
    [epic] = read()["epics"]
    [group] = epic.pop("groups")
    assert epic == {
        "path": EPIC,
        "title": "Refunds: tickets",
        "task": None,
        "copy": "",
        "busy": False,
        "conflict": False,
        "error": "",
        "state": "todo",
    }
    items = group.pop("items")
    assert group == {"line": 3, "title": "Ask", "story": "US1", "priority": "P1"}
    assert items[2] == {
        "line": 7,
        "raw": "- [ ] T003 [P] [US1] Try it",
        "number": "T003",
        "title": "Try it",
        "details": "- by hand",
        "state": "backlog",
        "done": False,
        "proven": False,
        "evidence": [],
        "waits": [],
        "card": None,
    }
    assert [face(item, "state", "waits") for item in items] == [
        ["done", []],
        ["backlog", []],
        ["backlog", []],
        ["backlog", ["T003"]],
    ]


@pytest.mark.parametrize(
    ("first", "title"),
    [("# Refunds", "Refunds"), ("Only text", "001-refunds"), (None, "001-refunds")],
)
def test_an_epic_has_a_title_even_without_the_one_of_the_template(
    root, read, first: str | None, title: str
) -> None:
    file = Path(root, EPIC, "spec.md")
    file.unlink() if first is None else file.write_text(first)
    assert read()["epics"][0]["title"] == title


# --- one card for the epic, until its items are on the board ---------------------------------
def test_an_epic_is_one_card_until_an_item_is_on_the_board(project, root, read) -> None:
    def state() -> str | None:
        return read()["epics"][0]["state"]

    assert state() == "backlog"
    tick(root, 1)
    assert state() == "todo"
    item = card(project)
    assert state() == "todo"
    WorkItem.objects.filter(pk=item.pk).update(state="todo")
    assert state() is None
    item.delete()
    tick(root, 2)
    tick(root, 3)
    assert state() == "done"


def test_an_epic_still_without_its_items_is_in_the_backlog(root, read) -> None:
    Path(root, EPIC, "tasks.md").unlink()
    [epic] = read()["epics"]
    assert face(epic, "state", "error", "groups") == ["backlog", "", []]


# --- the card follows the text ---------------------------------------------------------------
def test_a_card_follows_its_text_and_takes_the_rest_from_the_file(project, root, read) -> None:
    item = project.work_items.create(epic=EPIC, key=KEY, number="T001", state="todo")
    text = f"## Ask (P4)\n\n- [ ] T001 Something else\n- [ ] T009 [US1] {KEY}\n  - in shop.py\n"
    write(root, text)
    data = read()
    [shown] = data["items"]
    names = ("number", "title", "description", "priority", "state", "attached")
    assert face(shown, *names) == ["T009", KEY, "- in shop.py", "P4", None, True]
    found = lines(data["epics"][0])
    assert (found["T001"]["card"], found["T009"]["card"]) == (None, item.pk)
    assert (found["T001"]["state"], found["T009"]["state"]) == ("backlog", "todo")


@pytest.mark.parametrize(("state", "column"), [("todo", "blocked"), ("done", "done")])
def test_a_card_whose_text_is_gone_is_detached(project, root, read, state, column) -> None:
    project.work_items.create(epic=EPIC, key="Gone", number="T007", state=state)
    [shown] = read()["items"]
    names = ("number", "title", "description", "priority", "state", "attached")
    assert face(shown, *names) == ["T007", "Gone", "", "", column, False]
    write(root, "- [ ] T001 Gone\n")
    assert face(read()["items"][0], "state", "attached") == [None, True]


def test_a_card_in_hand_whose_text_is_gone_is_detached_all_the_same(project, root, task, read):
    take(task, project.work_items.create(epic=EPIC, key="Gone", state="todo"))
    assert face(read()["items"][0], "state", "attached") == ["blocked", False]


def test_a_text_that_is_twice_does_not_detach_its_card(project, root, read) -> None:
    item = card(project)
    write(root, f"- [x] T001 {KEY}\n- [x] T002 {KEY}\n")
    data = read()
    assert face(data["items"][0], "state", "attached") == [None, True]
    found = lines(data["epics"][0]).values()
    assert [face(line, "card", "state") for line in found] == [[item.pk, "blocked"]] * 2


def test_the_cards_leave_the_board_with_their_epic(project, make_task, read) -> None:
    a = make_task(title="A")
    write(a.worktree, f"- [ ] T001 {KEY}\n")
    card(project, a, "todo")
    assert len(read()["items"]) == 1
    Task.objects.filter(pk=a.pk).update(archived=True)
    assert read() == {"items": [], "epics": []}
    Task.objects.filter(pk=a.pk).update(archived=False)
    assert len(read()["items"]) == 1


# --- several copies --------------------------------------------------------------------------
def test_every_copy_of_an_epic_has_its_row_and_its_name(project, root, make_task, read) -> None:
    a, b = make_task(title="A"), make_task(title="B", status="working")
    tick(a.worktree, 1)
    tick(b.worktree, 3)
    item = card(project, a)
    data = read()
    assert [face(epic, "task", "copy", "busy", "state") for epic in data["epics"]] == [
        [a.pk, "A", False, "todo"],
        [b.pk, "B", True, None],
    ]
    assert [lines(epic)["T001"]["state"] for epic in data["epics"]] == ["done", "todo"]
    assert [face(shown, "id", "task", "state") for shown in data["items"]] == [
        [item.pk, a.pk, None]
    ]


def test_the_folder_is_not_called_with_the_title_of_its_conversation(
    project, root, subscription, read
) -> None:
    own = repository.open_folder(project)
    assert face(read()["epics"][0], "task", "copy") == [own.pk, ""]


def prove(task: Task, item: WorkItem, passed: bool | None, kind: str = "command") -> int:
    made = Evidence.objects.create(
        task=task, item=item, kind=kind, title="pytest", passed=passed, tree="0" * 40
    )
    return made.pk


def test_the_evidence_counts_where_the_work_is(project, root, make_task, read) -> None:
    a, b = make_task(title="A"), make_task(title="B")
    item = card(project, state="todo")
    tick(a.worktree, 1)
    tick(b.worktree, 3)
    first = prove(a, item, True)

    def proofs() -> dict[str, list[Any]]:
        return {
            epic["copy"]: face(lines(epic)["T001"], "evidence", "proven")
            for epic in read()["epics"]
        }

    assert proofs() == {"A": [[first], True], "B": [[], False]}
    save(a.worktree)
    merge(root, a.branch)
    tick(root, 2)
    assert proofs() == {"": [[first], True], "B": [[], False]}
    page = prove(a, item, None, "page")
    assert proofs()[""] == [[first, page], True]
    failed = prove(a, item, False)
    assert proofs()[""] == [[first, page, failed], False]


# --- what goes wrong stays in its place ------------------------------------------------------
def test_an_epic_that_cannot_be_read_does_not_close_the_board(project, root, read) -> None:
    write(root, "- [ ] T001 a\n", "specs/002-offline")
    Path(root, EPIC, "tasks.md").write_text("x" * 2_000_000)
    card(project, state="todo")
    project.work_items.create(title="By hand")
    data = read()
    assert [face(epic, "path", "error", "state", "groups") for epic in data["epics"]][0] == [
        EPIC,
        "File too large for the editor.",
        "blocked",
        [],
    ]
    assert face(data["epics"][1], "error", "state") == ["", "backlog"]
    assert [item["title"] for item in data["items"]] == ["By hand"]


def test_a_copy_that_cannot_be_read_detaches_no_card(project, root, make_task, read) -> None:
    a = make_task(title="A")
    Path(a.worktree, EPIC, "tasks.md").write_bytes(b"\xff\xfe- [ ] T001 a")
    tick(root, 2)
    item = card(project, state="todo")
    project.work_items.create(epic=EPIC, key="Perhaps there", state="todo")
    data = read()
    assert [face(shown, "id", "attached") for shown in data["items"]] == [[item.pk, True]]
    assert [bool(epic["error"]) for epic in data["epics"]] == [False, True]


@pytest.mark.parametrize("own", [False, True])
def test_an_epic_in_conflict_says_so(project, root, subscription, read, own: bool) -> None:
    if own:
        repository.open_folder(project)
    run(root, "git", "checkout", "-qb", "other")
    write(root, "- [ ] T001 Theirs\n")
    save(root)
    run(root, "git", "checkout", "-q", "-")
    write(root, "- [ ] T001 Ours\n")
    save(root)
    assert read()["epics"][0]["conflict"] is False
    with pytest.raises(subprocess.CalledProcessError):
        merge(root, "other")
    assert read()["epics"][0]["conflict"] is True


# --- reading ---------------------------------------------------------------------------------
def test_reading_the_board_writes_nothing(project, root, make_task, read) -> None:
    a = make_task(title="A")
    item = card(project, a)
    prove(a, item, True)
    take(a, item)
    project.work_items.create(epic=EPIC, key="Gone", state="todo")
    with CaptureQueriesContext(
        connection,
    ) as queries:
        read()
    assert not [q["sql"] for q in queries if not q["sql"].startswith(("SELECT", "BEGIN"))]


def test_more_cards_do_not_ask_the_database_more_often(project, root, make_task, read) -> None:
    a = make_task(title="A")

    def asked(key: str) -> int:
        prove(a, project.work_items.create(epic=EPIC, key=key, state="todo", task=a), True)
        with CaptureQueriesContext(connection) as queries:
            read()
        return len(queries)

    assert asked(KEY) == asked("Try it")


def test_many_copies_do_not_slow_the_board(project, root, make_task, read, monkeypatch) -> None:
    for number in range(10):
        task = make_task(title=f"Copy {number}")
        write(task.worktree, "".join(f"- [x] T{n:03} Item {n}\n" for n in range(1, 61)))
        for n in range(1, 4):
            key = f"Item {number * 3 + n}"
            project.work_items.create(epic=EPIC, key=key, state="done", task=task)
    asked: list[list[str]] = []
    capture = git.capture
    for module in (git, backlog):
        monkeypatch.setattr(
            module, "capture", lambda *a, **k: asked.append(a[0]) or capture(*a, **k)
        )
    content, files = backlog.content, []
    monkeypatch.setattr(backlog, "content", lambda epic: files.append(epic) or content(epic))
    backlog.done_when_parted.cache_clear()
    assert len(read()["epics"]) == 10
    # Each question to git is a process: some for each copy, none for each item or card.
    assert 0 < len(asked) <= 10 * 10
    assert len(files) == 10


def test_a_folder_that_is_gone_is_said_in_plain_words(api, project) -> None:
    Path(project.path).rename(f"{project.path}-away")
    answer = api.get(f"/api/projects/{project.pk}/backlog/")
    assert answer.status_code == 409
    assert answer.data["detail"].startswith("The folder does not exist on the machine")
