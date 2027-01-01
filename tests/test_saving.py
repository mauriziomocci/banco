"""What a window saves of a list another one has changed since the window was opened."""

import json

from .page import in_node, needs_node

pytestmark = needs_node


def run(name: str, command: str = "", was: int | None = None) -> dict:
    return {"name": name, "command": command} | ({} if was is None else {"was": was})


def merged(opened: list, mine: list, now: list) -> list:
    lists = ", ".join(json.dumps(item) for item in (opened, mine, now))
    return in_node("saving.ts", f"return page.withChanges({lists});")


OPENED = [run("Server", "a"), run("Tests", "b")]
AS_OPENED = [run("Server", "a", 0), run("Tests", "b", 1)]


def test_what_was_not_touched_here_stays_as_the_other_window_left_it() -> None:
    now = [run("Server", "other"), run("Tests", "b"), run("Shell", "c")]
    assert merged(OPENED, AS_OPENED, now) == now


def test_changes_and_additions_made_here_go_on_top() -> None:
    mine = [run("Server", "mine", 0), run("Tests", "b", 1), run("Here", "h")]
    now = [run("Server", "a"), run("Tests", "other"), run("Shell", "c")]
    assert merged(OPENED, mine, now) == [
        run("Server", "mine"),
        run("Tests", "other"),
        run("Shell", "c"),
        run("Here", "h"),
    ]


def test_what_was_removed_here_goes_and_what_was_removed_elsewhere_stays_removed() -> None:
    assert merged(OPENED, [run("Server", "a", 0)], OPENED) == [run("Server", "a")]
    assert merged(OPENED, AS_OPENED, [run("Tests", "b")]) == [run("Tests", "b")]


def test_a_new_name_keeps_the_place() -> None:
    mine = [run("Web", "a", 0), run("Tests", "b", 1)]
    assert merged(OPENED, mine, [*OPENED, run("Shell", "c")]) == [
        run("Web", "a"),
        run("Tests", "b"),
        run("Shell", "c"),
    ]


def test_two_of_a_name_are_two() -> None:
    """Add, pressed twice, makes two of them: and one added here replaces none of another window."""
    opened = [run("New", "1"), run("New", "2")]
    mine = [run("New", "1", 0), run("New", "changed", 1), run("New", "here")]
    assert merged(opened, mine, [*opened, run("New", "there")]) == [
        run("New", "1"),
        run("New", "changed"),
        run("New", "there"),
        run("New", "here"),
    ]


def test_a_change_made_here_is_not_lost_with_a_removal_made_elsewhere() -> None:
    mine = [run("Server", "mine", 0), run("Tests", "b", 1)]
    assert merged(OPENED, mine, [run("Tests", "b")]) == [run("Tests", "b"), run("Server", "mine")]
