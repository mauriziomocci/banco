"""Requests of the HTTP client: how long an answer may take, and how much of it is read."""

import json
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import serving
from tests.test_agent_tools import call
from workbench.services import requests

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def web() -> Iterator[SimpleNamespace]:
    """A server whose response is written by `answer`."""
    state = SimpleNamespace(answer=None, url="")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state.answer(self)

        def log_message(self, *args: Any) -> None: ...

    with serving(Handler) as port:
        state.url = f"http://127.0.0.1:{port}"
        yield state


@pytest.fixture
def send(api, task) -> Callable[..., Any]:
    return lambda url: api.post(
        f"/api/tasks/{task.pk}/http/", {"method": "GET", "url": url}, format="json"
    )


def whole(body: bytes, kind: str = "text/plain") -> Callable[..., None]:
    def answer(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", kind)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    return answer


def slow(*parts: bytes, pause: float, announced: int = 99) -> Callable[..., None]:
    def answer(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(200)
        handler.send_header("Content-Length", str(announced))
        handler.end_headers()
        for part in parts:
            handler.wfile.write(part)
            handler.wfile.flush()
            time.sleep(pause)

    return answer


def test_an_answer_that_never_ends_is_cut_at_the_limit(send, web, monkeypatch) -> None:
    monkeypatch.setattr(requests, "TOTAL", 1)
    web.answer = slow(*[b"drop "] * 15, pause=0.2)
    answer = send(web.url).json()
    assert (answer["status"], answer["cut"]) == (200, "time")
    assert answer["body"].startswith("drop drop")


def test_a_slow_answer_that_keeps_talking_is_whole(send, web, monkeypatch) -> None:
    monkeypatch.setattr(requests, "SILENCE", 1)
    web.answer = slow(*[b"drop "] * 8, pause=0.2, announced=40)
    answer = send(web.url).json()
    assert (answer["body"], answer["cut"]) == ("drop " * 8, "")


def test_a_silence_leaves_what_arrived(send, web, monkeypatch) -> None:
    monkeypatch.setattr(requests, "SILENCE", 0.5)
    web.answer = slow(b"so far", pause=1.5)
    answer = send(web.url).json()
    assert (answer["status"], answer["body"], answer["cut"]) == (200, "so far", "time")


def test_a_connection_that_drops_halfway_is_an_error(send, web) -> None:
    web.answer = slow(b"so far ", pause=0)
    answer = send(web.url)
    assert answer.status_code == 409
    assert answer.json()["detail"].startswith("Request failed: ")


def test_headers_that_never_end_are_an_error(send, web, monkeypatch) -> None:
    monkeypatch.setattr(requests, "TOTAL", 1)

    def drip(handler: BaseHTTPRequestHandler) -> None:
        for letter in b"HTTP/1.1 200 OK":
            handler.wfile.write(bytes([letter]))
            handler.wfile.flush()
            time.sleep(0.2)

    web.answer = drip
    answer = send(web.url)
    assert answer.status_code == 409
    assert answer.json()["detail"] == "The server did not answer in time."


def test_a_server_that_says_nothing_is_an_error(send, web, monkeypatch) -> None:
    monkeypatch.setattr(requests, "SILENCE", 0.5)
    web.answer = lambda _handler: time.sleep(1.5)
    answer = send(web.url)
    assert answer.status_code == 409
    assert answer.json()["detail"] == "The server did not answer in time."


def test_a_body_too_large_is_not_read_to_the_end(send, web, monkeypatch) -> None:
    monkeypatch.setattr(requests, "READ", 100_000)
    web.answer = whole(b"x" * 3_000_000)
    answer = send(web.url).json()
    assert answer["cut"] == "size"
    assert 100_000 <= len(answer["body"]) < 500_000


@pytest.mark.parametrize(("size", "cut"), [(500_000, ""), (500_001, "size")])
def test_a_body_is_shown_up_to_its_limit(send, web, size, cut) -> None:
    web.answer = whole(b"x" * size)
    answer = send(web.url).json()
    assert (len(answer["body"]), answer["cut"]) == (500_000, cut)


def test_a_letter_cut_in_the_middle_is_left_out(send, web, monkeypatch) -> None:
    monkeypatch.setattr(requests, "SILENCE", 0.5)
    web.answer = slow("così".encode()[:-1], pause=1.5)
    answer = send(web.url).json()
    assert (answer["body"], answer["cut"]) == ("cos", "time")


def test_half_an_emoji_in_a_text_is_shown_as_its_escape(send, web) -> None:
    web.answer = whole(b"so +2D0-", "text/plain; charset=utf-7")
    answer = send(web.url)
    assert answer.status_code == 200
    assert json.loads(answer.content)["body"] == r"so \ud83d"


@pytest.mark.parametrize(("size", "said"), [(10, False), (500_001, True)])
def test_the_agent_knows_that_an_answer_was_cut(task, web, size, said) -> None:
    web.answer = whole(b"x" * size)
    answer = call(task, "http_request", method="GET", url=web.url, title="The list")
    assert ("(answer cut)" in answer.text) is said
    assert ("(answer cut)" in task.evidence.get().text) is said


def test_a_redirect_is_shown_and_not_followed(send, web) -> None:
    def leads(handler: BaseHTTPRequestHandler) -> None:
        handler.send_response(302 if handler.path == "/" else 200)
        handler.send_header("Location", "/elsewhere")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    web.answer = leads
    answer = send(web.url).json()
    assert (answer["status"], answer["headers"]["location"]) == (302, "/elsewhere")


def test_a_long_answer_is_laid_out_away_from_the_loop(send, web, monkeypatch) -> None:
    """Terminals and agents live on the loop: they would wait for it."""
    where = lambda *_args, **_more: threading.current_thread().name  # noqa: E731
    monkeypatch.setattr(requests, "_text", where)
    web.answer = whole(b"fine")
    assert send(web.url).json()["body"] != "banco"
