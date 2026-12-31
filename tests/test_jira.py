"""The tickets of Jira: how they are looked for, and their text in both directions."""

from urllib.parse import parse_qs, urlsplit

import pytest

from tests.test_services import service  # noqa: F401
from workbench.errors import WorkbenchError
from workbench.services import integrations, jira

pytestmark = pytest.mark.django_db(transaction=True)


def connect(project, url: str, user: str = "me@x.it") -> None:
    integrations.save(project, {"kind": "jira", "url": url, "user": user, "token": "fake"})


@pytest.mark.parametrize(
    ("text", "asked"),
    [
        ("", jira.MINE),
        (" shop-12 ", 'key = "SHOP-12"'),
        ('red "seat" \\ 7', 'text ~ "red  seat    7" ORDER BY updated DESC'),
        ("shop-12 seat", 'text ~ "shop-12 seat" ORDER BY updated DESC'),
    ],
)
def test_what_is_looked_for(project, service, text, asked) -> None:  # noqa: F811
    fields = {"summary": "Seats", "status": {"name": "Open"}, "priority": None}
    service.answers = {
        ("GET", "/search"): (200, {"issues": [{"key": "SHOP-12", "fields": fields}]})
    }
    for user, path in (("me@x.it", "/rest/api/3/search/jql"), ("", "/rest/api/2/search")):
        connect(project, service.url, user)
        assert jira.search(text) == [
            {
                "key": "SHOP-12",
                "url": f"{service.url}/browse/SHOP-12",
                "summary": "Seats",
                "status": "Open",
                "priority": "",
                "type": "",
            }
        ]
        called = urlsplit(service.seen[-1][1])
        assert (called.path, parse_qs(called.query)["jql"]) == (path, [asked])


def test_without_a_connection_or_a_ticket(task) -> None:
    with pytest.raises(WorkbenchError, match="Jira is not connected"):
        jira.search("x")
    with pytest.raises(WorkbenchError, match="does not come from a ticket"):
        jira.answer(task, "Done", "")
    task.ticket = {"key": "SHOP-12"}
    with pytest.raises(WorkbenchError, match="Write the comment"):
        jira.answer(task, " \n", "")
    for wrong in ("SHOP", "../x-1", "SHOP-12/comment", "SHOP-12\n"):
        with pytest.raises(WorkbenchError, match="Invalid ticket key"):
            jira.checked(wrong)


@pytest.mark.parametrize(
    ("wiki", "markdown"),
    [
        ("h2. Steps\r\n# Open\n# Sell", "## Steps\n1. Open\n1. Sell"),
        ("* One\n** Two\n*bold*", "- One\n  - Two\n*bold*"),
        (
            "{{sell()}} is [here|https://a.example/x|smart-link]",
            "`sell()` is [here](https://a.example/x)",
        ),
        ("{color:red}Now{color} {quote}said{quote}", "Now said"),
        ("{panel:title=A}in{panel}", "in"),
        ("{code:python}\nx = 1\n{code}", "```python\nx = 1\n```"),
        ("{code:title=a.py|borderStyle=solid}\nx = 1\n{code}", "```\nx = 1\n```"),
        ("{code:java|title=A.java}\nint x;\n{code}", "```java\nint x;\n```"),
        ("{noformat}\n$ ls\n{noformat}", "```\n$ ls\n```"),
        # What is inside is code: nothing there is a list or a title of the ticket.
        (
            "{code}\n# note\nh1. x\n* y\n{{z}}\n{code}\n# One",
            "```\n# note\nh1. x\n* y\n{{z}}\n```\n1. One",
        ),
        ("{noformat}\n# note {color}\n{noformat}", "```\n# note {color}\n```"),
        ("Call {code:java}sell(){code} *now*", "Call ```sell()``` *now*"),
        ("{code}\n{noformat}\n# a\n{code}\n# One", "```\n{noformat}\n# a\n```\n1. One"),
        ("{code}\n# never closed", "```\n# never closed\n```"),
    ],
)
def test_a_ticket_as_markdown(wiki, markdown) -> None:
    assert jira.markdown(wiki) == markdown


@pytest.mark.parametrize(
    ("markdown", "wiki"),
    [
        ("## Done\n1. One\n- Two\n  - Three", "h2. Done\n# One\n* Two\n** Three"),
        ("**Red** `x` [a](https://a.example)", "*Red* {{x}} [a|https://a.example]"),
        (
            "```python\n# note\n- **x**\n```\n# End",
            "{code:python}\n# note\n- **x**\n{code}\nh1. End",
        ),
        ("```\nx\n```", "{code}\nx\n{code}"),
    ],
)
def test_a_comment_as_jira_shows_it(markdown, wiki) -> None:
    assert jira.wiki(markdown) == wiki
