"""The summary Banco writes of a conversation, for a model that does not remember it."""

import shutil
from pathlib import Path

import pytest

from workbench.models import Message, Task
from workbench.services import evidence, handoff

pytestmark = pytest.mark.django_db(transaction=True)


def tell(task: Task, *rows: tuple[str, str]) -> None:
    """`user` starts a turn, `queued` was written while the agent worked."""
    for role, text in rows:
        Message.objects.create(
            task=task,
            role="user" if role == "queued" else role,
            author="Banco" if role == "system" else "",
            checkpoint="abc" if role == "user" else "",
            text=text,
        )


def in_order(text: str, *parts: str) -> bool:
    places = [text.find(part) for part in parts]
    return -1 not in places and places == sorted(places)


def test_requests_answers_and_decisions_are_told_in_order(task: Task) -> None:
    tell(
        task,
        ("user", "Reject used tickets"),
        ("assistant", "Let me look."),
        ("tool", "Read: shop/services.py"),
        ("system", "You answered:\n\n**Which error?**\n\nA 409"),
        ("assistant", "Done, with a 409."),
        ("system", "Files restored to before an earlier turn."),
        ("user", "Now the tests"),
        ("assistant", "Tests written."),
    )
    text = handoff.write(task, 60_000)
    assert in_order(
        text,
        "Reject used tickets",
        "A 409",
        "Done, with a 409.",
        "Files restored",
        "Now the tests",
        "Tests written.",
    )
    assert "Let me look." not in text
    assert "Read: shop" not in text


def test_the_final_answer_of_a_turn_survives_a_queued_request(task: Task) -> None:
    """Written while the agent worked, the second request comes before the answer to the first."""
    tell(
        task,
        ("user", "First"),
        ("assistant", "I start."),
        ("queued", "Second"),
        ("assistant", "First is done."),
        ("assistant", "Second is done."),
    )
    text = handoff.write(task, 60_000)
    assert in_order(text, "Second", "more than one request", "First is done.")
    assert "Second is done." in text


def test_the_answers_after_a_failed_turn_are_all_told(task: Task) -> None:
    """The first turn failed with the second request in the queue, then the user wrote again."""
    tell(
        task,
        ("user", "First"),
        ("queued", "Second"),
        ("user", "Third"),
        ("assistant", "Second is done."),
        ("assistant", "Third is done."),
        ("user", "Fourth"),
    )
    text = handoff.write(task, 60_000)
    assert in_order(text, "Third", "more than one request", "Second is done.", "Third is done.")
    assert text.count("No answer before the next request.") == 2
    assert text.count("No answer.") == 1


def test_a_request_without_an_answer_says_so(task: Task) -> None:
    tell(task, ("user", "First"), ("user", "Second"), ("assistant", "Second is done."))
    text = handoff.write(task, 60_000)
    assert in_order(text, "First", "No answer before", "Second", "Second is done.")
    assert text.count("No answer") == 1


def test_a_request_about_to_run_is_not_told_twice(task: Task) -> None:
    """The model receives it as the message itself: the answers written after it stay."""
    tell(
        task,
        ("user", "First"),
        ("queued", "Second"),
        ("assistant", "First is done."),
        ("queued", "Third"),
    )
    text = handoff.write(task, 60_000, waiting=2)
    assert "First is done." in text
    assert "Second" not in text
    assert "Third" not in text


def test_what_a_turn_did_before_it_died_is_told(task: Task) -> None:
    """The request runs again, and the model that runs it has no memory of the first time."""
    tell(
        task,
        ("user", "First"),
        ("assistant", "First is done."),
        ("user", "Second"),
        ("assistant", "Halfway through the second."),
    )
    text = handoff.write(task, 60_000, waiting=1)
    assert "**Request**\n\nSecond" not in text
    assert "Halfway through the second." in text


def test_helpers_and_reviewers_are_not_the_agent(task: Task) -> None:
    tell(task, ("user", "First"), ("assistant", "Done."))
    Message.objects.create(task=task, role="assistant", author="tester", text="Helper report")
    Message.objects.create(task=task, role="system", author="Reviewer (x)", text="Review report")
    text = handoff.write(task, 60_000)
    assert "Done." in text
    assert "report" not in text


def test_a_summary_holds_no_other_summary(task: Task) -> None:
    tell(task, ("user", "First"), ("assistant", "Done."))
    tell(task, ("system", handoff.row("The connection changed.", "OLD SUMMARY")))
    text = handoff.write(task, 60_000)
    assert "OLD SUMMARY" not in text
    assert "The connection changed." not in text


def test_an_empty_conversation_has_no_summary(task: Task) -> None:
    assert handoff.write(task, 60_000) == ""
    tell(task, ("system", "Files restored to before an earlier turn."), ("user", "First"))
    assert handoff.write(task, 60_000, waiting=1) == ""


@pytest.mark.parametrize("limit", [100_000, 3_500])
def test_the_oldest_give_way_and_the_summary_says_it(task: Task, limit: int) -> None:
    for number in range(60):
        tell(task, ("user", f"Request {number}: {'x' * 3000}"), ("assistant", f"Answer {number}"))
    task.plan = "p" * 100_000
    text = handoff.write(task, limit)
    assert len(text) <= limit
    assert "Answer 59" in text
    assert "Request 0:" not in text
    assert "Earlier messages left out" in text


def test_one_long_message_keeps_its_two_ends(task: Task) -> None:
    tell(task, ("user", f"START{'x' * 50_000}END"), ("assistant", "Done."))
    text = handoff.write(task, 60_000)
    assert len(text) < 10_000
    assert in_order(text, "START", "omitted", "END", "Done.")


def test_the_present_state_closes_the_summary(task: Task) -> None:
    tell(task, ("user", "First"), ("assistant", "Done."))
    (Path(task.worktree) / "shop" / "new.py").write_text("a = 1\n")
    task.plan = "1. Reject the ticket"
    task.check_runs.create(command="pytest -q", status="failed", tree="old")
    evidence.record(task, "command", "Second validation", "OUTPUT", passed=True)
    text = handoff.write(task, 60_000)
    assert in_order(text, "Done.", "shop/new.py", "1. Reject the ticket")
    assert "pytest -q" in text
    assert "Second validation" in text
    assert "OUTPUT" not in text


def test_files_that_cannot_be_read_do_not_stop_the_summary(task: Task) -> None:
    tell(task, ("user", "First"), ("assistant", "Done."))
    shutil.rmtree(task.worktree)
    text = handoff.write(task, 60_000)
    assert "Done." in text
    assert "could not be read" in text


@pytest.mark.parametrize(
    "text", ["plain", "```handoff\ninside\n```", "````\nfour\n````\n\n```handoff\nx\n```"]
)
def test_what_the_row_shows_is_what_is_sent(task: Task, text: str) -> None:
    tell(task, ("system", handoff.row("The connection changed.", text)))
    assert handoff.read(task.messages.get()) == text


def test_other_rows_are_not_summaries(task: Task) -> None:
    tell(task, ("system", "You answered:\n\n**How?**\n\n```handoff\nno\n```"), ("user", "```x```"))
    assert [handoff.read(message) for message in task.messages.all()] == ["", ""]


def test_a_block_of_code_holds_other_blocks() -> None:
    assert handoff.fenced("a\n```\nb") == "````\na\n```\nb\n````"
