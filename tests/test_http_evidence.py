"""The text that "Save as evidence" writes in the window of the HTTP client."""

import pytest

from tests.node import call, needs_node
from workbench.services import evidence

WORDS = {"": "", "size": "Too long.", "time": "Interrupted."}


@needs_node
@pytest.mark.parametrize(
    ("cut", "line"), [("", ""), ("size", "Too long.\n"), ("time", "Interrupted.\n")]
)
def test_the_evidence_of_the_window_says_that_the_answer_was_cut(cut, line) -> None:
    sent = {"method": "POST", "url": "http://a/", "body": "{}"}
    answer = {"status": 200, "reason": "OK", "ms": 5, "body": "done", "cut": cut}
    assert call("http-evidence.ts", "evidenceOf", sent, answer, WORDS) == {
        "kind": "http",
        "title": "POST http://a/",
        "text": f"POST http://a/\n{{}}\n\n200 OK (5 ms)\n{line}done",
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("more", "said"), [(0, False), (1, True)])
def test_an_evidence_too_long_says_that_it_is_cut(task, more, said) -> None:
    text = "x" * (evidence.LIMIT + more)
    kept = evidence.record(task, "http", "GET", text).text
    assert kept.startswith("x" * evidence.LIMIT)
    assert ("Only the first 200000 characters are kept." in kept) is said
