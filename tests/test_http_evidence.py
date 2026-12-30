"""The text that "Save as evidence" writes in the window of the HTTP client."""

import pytest

from tests.node import call, needs_node


@needs_node
@pytest.mark.parametrize(("note", "line"), [("", ""), ("Response cut.", "Response cut.\n")])
def test_the_evidence_of_the_window_says_that_the_answer_was_cut(note, line) -> None:
    sent = {"method": "POST", "url": "http://a/", "body": "{}"}
    answer = {"status": 200, "reason": "OK", "ms": 5, "body": "done"}
    assert call("http-evidence.ts", "evidenceOf", sent, answer, note) == {
        "kind": "http",
        "title": "POST http://a/",
        "text": f"POST http://a/\n{{}}\n\n200 OK (5 ms)\n{line}done",
    }
