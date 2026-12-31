"""Connections to Jira, GitLab and RabbitMQ. Tokens go only to the host they were saved for."""

import contextlib
from typing import Any
from urllib.parse import urlsplit

import httpx
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Integration, Project
from workbench.services import vault

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
SHARED = {Integration.Kind.JIRA, Integration.Kind.GITLAB}
WAIT = 30  # Seconds, for each wait of a request.
# With these the request never left. With any other error it may have.
UNSENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.InvalidURL)
# A gateway replies with these when the service behind it gave no good answer, or none.
NOT_ANSWERED = {502, 504}


class Unconfirmed(WorkbenchError):
    """The service itself did not answer, and may have carried out the request all the same."""


def vault_key(item: Integration) -> str:
    return f"integration:{item.pk}"


def view(item: Integration) -> dict[str, Any]:
    return {
        "id": item.pk,
        "kind": item.kind,
        "name": item.name,
        "url": item.url,
        "user": item.user,
        "has_token": bool(vault.get(vault_key(item))),
    }


def listing(project: Project) -> list[dict[str, Any]]:
    shared = Integration.objects.filter(project=None)
    return [view(item) for item in [*shared, *project.integrations.all()]]


def clean_url(value: str) -> str:
    url = value.strip().rstrip("/")
    with contextlib.suppress(ValueError):  # an address that is not closed: http://[::1
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.hostname and not parts.username:
            return url
    raise WorkbenchError(_("Invalid address: enter, for example, https://company.example"))


def is_local(url: str) -> bool:
    """A page or a service of this machine."""
    try:
        parts = urlsplit(url)
    except ValueError:  # an address that is not closed: http://[::1
        return False
    return parts.scheme in {"http", "https"} and parts.hostname in LOCAL_HOSTS


def save(project: Project, data: dict[str, Any]) -> Integration:
    kind = str(data.get("kind", ""))
    if kind not in Integration.Kind.values:
        raise WorkbenchError(_("Unknown integration."))
    owner = None if kind in SHARED else project
    url, token = clean_url(str(data.get("url", ""))), str(data.get("token", ""))
    if urlsplit(url).scheme == "http" and kind in SHARED:
        if urlsplit(url).hostname not in LOCAL_HOSTS:
            raise WorkbenchError(
                _("An https address is required: the token must not travel in clear text.")
            )
    items = Integration.objects.filter(kind=kind, project=owner)
    if owner:
        item = items.filter(pk=data.get("id") or 0).first() or Integration(kind=kind, project=owner)
    else:
        item = items.first() or Integration(kind=kind)
    moved = bool(item.pk) and urlsplit(item.url).netloc != urlsplit(url).netloc
    item.url, item.user = url, str(data.get("user", "")).strip()
    item.name = str(data.get("name", "")).strip()[:80]
    item.save()
    if token or moved:
        vault.put(vault_key(item), token)
    return item


def remove(project: Project, key: int) -> None:
    item = Integration.objects.filter(pk=key).first()
    if item is None or item.project_id not in {None, project.pk}:
        raise WorkbenchError(_("Integration not found."))
    vault.put(vault_key(item), "")
    item.delete()


def forget(project: Project) -> None:
    """The project is being removed: its tokens go with it. The ones of every project stay."""
    for item in project.integrations.all():
        vault.put(vault_key(item), "")


def shared(kind: str) -> Integration | None:
    return Integration.objects.filter(kind=kind, project=None).first()


def call(item: Integration, method: str, path: str, **options: Any) -> Any:
    """One request to the service, authenticated the way it wants."""
    token, headers, auth = vault.get(vault_key(item)), {"Accept": "application/json"}, None
    if item.kind == Integration.Kind.GITLAB:
        headers["PRIVATE-TOKEN"] = vault.in_header(token)
    elif item.user:
        auth = (item.user, token.strip())
    elif token:
        headers["Authorization"] = f"Bearer {vault.in_header(token)}"
    label = item.name or Integration.Kind(item.kind).label
    try:
        # No redirects: a token must not follow one to another host.
        with httpx.Client(timeout=WAIT, follow_redirects=False) as client:
            answer = client.request(method, item.url + path, headers=headers, auth=auth, **options)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        kind = WorkbenchError if isinstance(error, UNSENT) else Unconfirmed
        raise kind(
            _("{label} is not responding: {error}").format(label=label, error=error)
        ) from error
    if answer.status_code in {401, 403}:
        raise WorkbenchError(
            _("{label} rejects the credentials: check the user, token and permissions.").format(
                label=label
            )
        )
    if not answer.is_success:
        kind = Unconfirmed if answer.status_code in NOT_ANSWERED else WorkbenchError
        raise kind(
            _("{label} replied {status}: {reason}").format(
                label=label, status=answer.status_code, reason=reason(answer)
            )
        )
    if not answer.content:
        return None
    try:
        return answer.json()
    except ValueError as error:
        raise WorkbenchError(
            _("{label} did not return data: check the address.").format(label=label)
        ) from error


def reason(answer: httpx.Response) -> str:
    try:
        data = answer.json()
    except ValueError:
        return answer.reason_phrase
    if not isinstance(data, dict):
        return str(data)[:500]
    found = data.get("errorMessages") or data.get("errors") or data.get("message") or data
    if isinstance(found, list):
        return "; ".join(map(str, found))[:500]
    return str(found or data)[:500]
