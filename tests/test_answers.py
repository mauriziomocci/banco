"""What the page makes of an answer of the server."""

import json

import pytest

from tests.page import in_node, needs_node

pytestmark = needs_node

ASK = """
globalThis.fetch = async () => new Response(ANSWER, { status: STATUS });
const refused = ({ message, status }) => ({ message, status });
return await page.api("projects/1/backlog/").then((data) => ({ data }), refused);
"""


def asked(answer: str | None, status: int = 200) -> dict:
    said = ASK.replace("ANSWER", json.dumps(answer)).replace("STATUS", str(status))
    return in_node("api.ts", said)


@pytest.mark.parametrize("body", ['{"items": [{"id"', ""])
def test_an_answer_that_did_not_arrive_whole_is_an_error(body):
    # As nothing at all it left the window reading for ever, and nobody was told.
    assert asked(body) == {"message": "The server is not responding.", "status": 0}


def test_an_answer_that_arrived_is_what_the_server_said():
    assert asked('{"items": []}') == {"data": {"items": []}}
    assert asked("null") == {"data": None}
    assert asked(None, 204) == {}


def test_a_refusal_that_is_not_json_is_still_a_refusal():
    said = {"message": "The server returned an error.", "status": 502}
    assert asked("<h1>Bad gateway</h1>", 502) == said
    assert asked('{"detail": "No."}', 409) == {"message": "No.", "status": 409}
