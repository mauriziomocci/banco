"""The list of work: what Banco reads in the tasks.md of Spec Kit."""

import re

from workbench.services import backlog, speckit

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
