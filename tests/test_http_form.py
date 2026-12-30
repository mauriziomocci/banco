"""The request written in rows: its address, its parameters, and what leaves of it."""

from functools import partial

import pytest

from tests.node import ask, call, needs_node

pytestmark = needs_node
run = partial(call, "postman.ts")
URLS = {
    "http://localhost:8001/api/tickets/?page=2&open": {
        "protocol": "http",
        "host": ["localhost"],
        "port": "8001",
        "path": ["api", "tickets", ""],
        "query": [{"key": "page", "value": "2"}, {"key": "open", "value": None}],
    },
    "localhost/tickets/:id#top": {
        "host": ["localhost"],
        "path": ["tickets", ":id"],
        "hash": "top",
        "variable": [{"key": "id", "value": ""}],
    },
    "https://api.example.com": {"protocol": "https", "host": ["api", "example", "com"]},
    "http://user:p.w@[::1]:80/": {
        "protocol": "http",
        "host": ["user:p", "w@[::1]"],
        "port": "80",
        "path": [""],
    },
    "": {},
}


@pytest.mark.parametrize("text", URLS)
def test_an_address_and_its_parts_say_the_same(text) -> None:
    assert run("withAddress", {}, text) == URLS[text]
    assert run("addressOf", URLS[text]) == text


def test_an_address_can_be_typed_one_letter_at_a_time() -> None:
    texts = ["http://a.b:80/c/:d?e=f&g#h=i", "https://u:p@[::1]:8/?a&&b=", "a..b//?=", "/x?#"]
    code = """(texts) => texts.flatMap((text) => {
  let url = {};
  return [...text].map((_, at) => text.slice(0, at + 1)).filter((part) => {
    url = m.withAddress(url, part);
    return m.addressOf(url) !== part;
  });
})"""
    assert ask(code, texts) == []


def test_a_new_address_keeps_the_rows_that_are_off_and_the_values_of_the_path() -> None:
    off = {"key": "off", "value": "0", "disabled": True}
    old = {
        "protocol": "http",
        "host": ["a"],
        "path": [":id"],
        "query": [off, {"key": "x", "value": "1"}, {"key": "y", "value": "2"}],
        "variable": [{"key": "id", "value": "7"}],
    }
    new = run("withAddress", old, "http://a/:id/:other?x=5")
    assert new["query"] == [off, {"key": "x", "value": "5"}]
    assert new["variable"] == [{"key": "id", "value": "7"}, {"key": "other", "value": ""}]


def test_parameters_that_change_are_seen_in_the_address() -> None:
    url = run("withAddress", {}, "http://a/b?x=1#h")
    rows = [*url["query"], {"key": "y", "value": "2"}, {"key": "z", "value": "3", "disabled": True}]
    assert run("addressOf", {**url, "query": rows}) == "http://a/b?x=1&y=2#h"
    assert run("addressOf", {**url, "query": []}) == "http://a/b#h"


@pytest.mark.parametrize(
    ("before", "server"),
    [
        ("https://a.example:81?x=1", "https://a.example:81"),
        ("localhost:9000/x", "http://localhost:9000"),
        ("a.example/x", "http://a.example"),
        ("typing", "http://localhost:8000"),
        ("http://", "http://localhost:8000"),
        ("ftp://a.example/", "http://localhost:8000"),
    ],
)
def test_an_endpoint_of_django_goes_to_the_server_in_use(before, server) -> None:
    header = [{"key": "Accept", "value": "*/*"}]
    old = {"method": "GET", "url": run("withAddress", {}, before), "header": header}
    new = run("forRoute", old, "DELETE", "/tickets/<str:code>/<int:pk>/<slug>/")
    assert run("addressOf", new["url"]) == f"{server}/tickets/:code/:pk/:slug/"
    assert [pair["key"] for pair in new["url"]["variable"]] == ["code", "pk", "slug"]
    assert (new["method"], new["header"]) == ("DELETE", header)


@pytest.mark.parametrize(
    ("route", "address", "names"),
    [
        # As the routers of Django REST framework write them, without "^" and "$".
        ("/api/tickets/(?P<pk>[/.]+)/", "/api/tickets/:pk/", ["pk"]),
        ("/api/t\\.(?P<format>[a-z0-9]+)/?", "/api/t.<format>", []),
        ("/u/(?P<id>(a|b)\\)[0-9]{2})/x/", "/u/:id/x/", ["id"]),
        ("/report-<int:pk>/", "/report-<pk>/", []),
        ("/f/<name>.<str:ext>", "/f/<name>.<ext>", []),
    ],
)
def test_an_endpoint_asks_for_its_values_however_it_is_written(route, address, names) -> None:
    new = run("forRoute", {"method": "GET", "url": {}}, "GET", route)
    assert run("addressOf", new["url"]) == f"http://localhost:8000{address}"
    assert [pair["key"] for pair in new["url"].get("variable", [])] == names
    assert prepare(new)["ready"] is None


def test_a_sign_typed_in_a_row_stays_in_it_when_the_address_changes() -> None:
    query = [{"key": "q", "value": "R&D #1=2"}, {"key": "a=b&c#d", "value": "x"}]
    url = {"protocol": "http", "host": ["a"], "path": ["t"], "query": query}
    text = run("addressOf", url)
    assert text == "http://a/t?q=R%26D %231=2&a%3Db%26c%23d=x"
    changed = run("withAddress", url, text.replace("/t?", "/u?"))
    assert len(changed["query"]) == 2
    assert ready(changed)["url"] == ready(url)["url"].replace("/t?", "/u?")


def test_a_space_before_an_address_is_not_part_of_it() -> None:
    assert ready(" http://a/t")["url"] == "http://a/t"
    assert ready("  ")["problem"] == "address"


def test_a_body_put_aside_comes_back() -> None:
    body = {**raw("{}", "json"), "urlencoded": [{"key": "a", "value": "1"}]}
    aside = run("ofKind", body, "")
    assert run("kindOf", aside) == ""
    assert ready(body=aside)["body"] == ""
    assert "Content-Type" not in ready(body=aside)["headers"]
    assert run("ofKind", aside, "json") == body
    assert run("kindOf", run("ofKind", aside, "urlencoded")) == "urlencoded"
    assert ask("(kind) => m.kindOf(m.ofKind(undefined, kind))", "text") == "text"


def prepare(request: dict) -> dict:
    return call("postman-send.ts", "prepare", request)


def ready(url: str | dict = "http://localhost:8001/", **request: object) -> dict:
    """What leaves, if it does, and what stops it."""
    address = run("withAddress", {}, url) if isinstance(url, str) else url
    answer = prepare({"method": "POST", "url": address, **request})
    left = answer.pop("ready") or {}
    return {**answer, **left}


def raw(text: str, language: str) -> dict:
    return {"mode": "raw", "raw": text, "options": {"raw": {"language": language}}}


def test_a_request_leaves_with_the_rows_that_are_on() -> None:
    rows = [
        {"key": "Accept", "value": "*/*"},
        {"key": "X-Off", "value": "1", "disabled": True},
        {"key": "", "value": ""},
    ]
    assert ready(method="GET", header=rows, body=raw("{}", "json")) == {
        "method": "GET",
        "url": "http://localhost:8001/",
        "headers": {"Accept": "*/*"},
        "body": "",
        "missing": [],
        "problem": "",
    }


def test_values_are_encoded_for_the_place_where_they_go() -> None:
    url = {
        "host": ["localhost:8001"],
        "path": ["t", ":id", "è b%20"],
        "query": [{"key": "a=b", "value": "a b&c#d+é%20"}, {"key": "v", "value": "1/2&3"}],
        "variable": [{"key": "id", "value": "1/2&3"}],
        "hash": "only for the browser",
    }
    assert ready(url)["url"] == (
        "http://localhost:8001/t/1%2F2%263/%C3%A8%20b%20?a%3Db=a%20b%26c%23d+%C3%A9%20&v=1/2%263"
    )


def test_a_value_missing_in_the_path_stops_the_request() -> None:
    answer = prepare({"method": "GET", "url": run("withAddress", {}, "http://a/:id/:x/p-<n>")})
    assert answer == {"ready": None, "missing": [":id", ":x", "<n>"], "problem": ""}


@pytest.mark.parametrize(
    ("body", "sent", "kind"),
    [
        (raw('{"a": 1}', "json"), '{"a": 1}', "application/json"),
        (raw("<a/>", "text"), "<a/>", "text/plain"),
        (raw("", "json"), "", None),
        (
            {
                "mode": "urlencoded",
                "urlencoded": [
                    {"key": "a b", "value": "1&2=é+"},
                    {"key": "off", "value": "1", "disabled": True},
                    {"key": "c", "value": ""},
                ],
            },
            "a%20b=1%262%3D%C3%A9%2B&c=",
            "application/x-www-form-urlencoded",
        ),
        (None, "", None),
    ],
)
def test_a_body_leaves_with_its_type(body, sent, kind) -> None:
    answer = ready(body=body)
    assert (answer["body"], answer["headers"].get("Content-Type")) == (sent, kind)


def test_the_type_written_by_hand_wins() -> None:
    header = [{"key": "content-type", "value": "application/xml"}]
    assert ready(header=header, body=raw("<a/>", "text"))["headers"] == {
        "content-type": "application/xml"
    }


def test_what_cannot_leave_says_why() -> None:
    twice = [{"key": "X-A", "value": "1"}, {"key": "x-a", "value": "2"}]
    spaced = [{"key": "X-A", "value": "1"}, {"key": " X-A ", "value": "2"}]
    for request, problem in [("", "address"), (twice, "twice"), (spaced, "twice")]:
        answer = ready("") if request == "" else ready(header=request)
        assert (answer["problem"], "url" in answer) == (problem, False)


def test_spaces_around_a_header_do_not_leave() -> None:
    rows = [{"key": " X-A ", "value": " v w "}, {"key": "  ", "value": "1"}]
    assert ready(header=rows)["headers"] == {"X-A": "v w"}


@pytest.mark.parametrize(
    ("text", "sent"), [("a/100%?p=100%&open", "a/100%25?p=100%25&open"), ("a/%2F?p=%26", None)]
)
def test_a_percent_sign_leaves_as_what_it_means(text, sent) -> None:
    assert ready(f"http://{text}")["url"] == f"http://{sent or text}"


def test_headers_pasted_as_text_become_rows() -> None:
    assert call("postman-send.ts", "headerRows", "A: 1\nnothing\nB: x: y\n") == [
        {"key": "A", "value": "1"},
        {"key": "B", "value": "x: y"},
    ]


def test_one_header_pasted_in_the_empty_row_fills_both_fields() -> None:
    pasted = partial(call, "postman-send.ts", "pastedRows")
    line, row = "Authorization: Bearer a:b", {"key": "Authorization", "value": "Bearer a:b"}
    assert pasted(line, True) == [row]
    assert pasted(line, False) == []  # An address in a parameter has a ":" too.
    assert pasted("A: 1\nB: 2", False) == [{"key": "A", "value": "1"}, {"key": "B", "value": "2"}]
