"""Jira, GitLab and RabbitMQ: which credentials go where, and what is said when it goes wrong."""

import base64

import pytest

from tests.test_services import service  # noqa: F401
from workbench.errors import WorkbenchError
from workbench.models import Integration, Project
from workbench.services import integrations, vault

pytestmark = pytest.mark.django_db(transaction=True)


def connect(project, url: str, **values: str) -> Integration:
    return integrations.save(project, {"kind": "rabbitmq", "url": url} | values)


def test_each_service_wants_its_credentials(project, service) -> None:  # noqa: F811
    service.answers = {("GET", "/x"): (200, {"ok": True})}
    gitlab = integrations.save(project, {"kind": "gitlab", "url": service.url, "token": "fake"})
    named = connect(project, service.url, user="guest", token="fàke")
    token = connect(project, service.url, token="fake")
    open_to_all = connect(project, service.url)
    for item in (gitlab, named, token, open_to_all):
        assert integrations.call(item, "GET", "/x") == {"ok": True}
    sent = [headers for *_request, headers in service.seen]
    assert sent[0]["PRIVATE-TOKEN"] == "fake" and "Authorization" not in sent[0]
    pair = base64.b64encode("guest:fàke".encode()).decode()
    assert [headers.get("Authorization") for headers in sent[1:]] == [
        f"Basic {pair}",
        "Bearer fake",
        None,
    ]


@pytest.mark.parametrize("kind", ["gitlab", "rabbitmq"])
def test_a_token_is_never_in_an_error(api, project, service, kind) -> None:  # noqa: F811
    service.answers = {("GET", "/x"): (200, [])}
    for pasted in ("fake-token\n", " fake-token "):
        item = integrations.save(project, {"kind": kind, "url": service.url, "token": pasted})
        assert integrations.call(item, "GET", "/x") == []
        assert "fake-token" in str(service.seen[-1][3])
    for broken in ("fake\ntoken", "fake-tokèn"):
        item = integrations.save(project, {"kind": kind, "url": service.url, "token": broken})
        with pytest.raises(WorkbenchError, match="a character that cannot be sent") as error:
            integrations.call(item, "GET", "/x")
        assert "fake" not in str(error.value)


@pytest.mark.parametrize(
    ("status", "body", "said", "sure"),
    [
        (401, None, "rejects the credentials", True),
        (403, {}, "rejects the credentials", True),
        (404, {"errorMessages": ["No issue", "Look again"]}, "404: No issue; Look again", True),
        (400, {"errorMessages": [], "errors": {"summary": "empty"}}, "'summary': 'empty'", True),
        (409, {"message": "Already there"}, "409: Already there", True),
        (400, ["odd"], "400: ['odd']", True),
        (500, None, "500: Internal Server Error", True),
        (302, None, "302: Found", True),
        (502, None, "502: Bad Gateway", False),
        (504, None, "504: Gateway Timeout", False),
    ],
)
def test_what_a_service_answers_is_told(project, service, status, body, said, sure) -> None:  # noqa: F811
    service.answers = {("GET", "/x"): (status, body)}
    item = connect(project, service.url, name="The broker")
    with pytest.raises(WorkbenchError, match="^The broker ") as error:
        integrations.call(item, "GET", "/x")
    assert said in str(error.value)
    assert isinstance(error.value, integrations.Unconfirmed) is not sure


def test_an_answer_without_data(project, service, monkeypatch) -> None:  # noqa: F811
    service.answers = {("GET", "/x"): (200, None)}
    item = connect(project, service.url)
    assert integrations.call(item, "GET", "/x") is None
    monkeypatch.setattr("tests.test_services.json.dumps", lambda data: "<html>")
    service.answers = {("GET", "/x"): (200, {})}
    with pytest.raises(WorkbenchError, match="did not return data: check the address"):
        integrations.call(item, "GET", "/x")


def test_the_connections_of_a_project(project, repo) -> None:
    for wrong, reason in (
        ({"kind": "ftp", "url": "https://a.example"}, "Unknown integration"),
        ({"kind": "gitlab", "url": "http://a.example"}, "https address is required"),
        ({"kind": "rabbitmq", "url": "https://me:pw@a.example"}, "Invalid address"),
        ({"kind": "rabbitmq", "url": "ftp://a.example"}, "Invalid address"),
    ):
        with pytest.raises(WorkbenchError, match=reason):
            integrations.save(project, wrong)
    first = connect(project, "http://a.example:15672/", token="one", name=" Stage ")
    second = connect(project, "http://b.example", token="two")
    shared = integrations.save(
        project, {"kind": "jira", "url": "https://a.example", "token": "three"}
    )
    rows = integrations.listing(project)
    assert [row["id"] for row in rows] == [shared.pk, second.pk, first.pk]  # by name
    assert (rows[2]["name"], rows[2]["url"]) == ("Stage", "http://a.example:15672")
    assert "token" not in rows[2] and rows[2]["has_token"] is True
    changed = connect(project, "http://a.example:15672", id=first.pk, name="Test")
    assert (changed.pk, vault.get(integrations.vault_key(first))) == (first.pk, "one")

    other = Project.objects.create(name="other", path=str(repo.parent), base_branch="main")
    with pytest.raises(WorkbenchError, match="Integration not found"):
        integrations.remove(other, first.pk)
    integrations.remove(project, first.pk)
    assert vault.get(integrations.vault_key(first)) == ""
    integrations.forget(project)
    assert [vault.get(integrations.vault_key(item)) for item in (second, shared)] == ["", "three"]
    integrations.remove(other, shared.pk)  # one for every project is removed from any
    assert not Integration.objects.filter(pk=shared.pk).exists()


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://localhost:8000/a", True),
        ("http://[::1]:80", True),
        ("https://127.0.0.1", True),
        ("http://localhost.example", False),
        ("http://a@example.com", False),
        ("file://localhost/etc", False),
        ("http://[::1", False),
    ],
)
def test_what_is_of_this_machine(url, local) -> None:
    assert integrations.is_local(url) is local
