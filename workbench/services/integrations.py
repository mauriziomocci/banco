"""Connections to Jira, GitLab and RabbitMQ. Tokens go only to the host they were saved for."""

from typing import Any
from urllib.parse import urlsplit

import httpx

from workbench.errors import WorkbenchError
from workbench.models import Integration, Project
from workbench.services import vault

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
SHARED = {Integration.Kind.JIRA, Integration.Kind.GITLAB}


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
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username:
        raise WorkbenchError("Indirizzo non valido: scrivi per esempio https://azienda.example")
    return url


def save(project: Project, data: dict[str, Any]) -> Integration:
    kind = str(data.get("kind", ""))
    if kind not in Integration.Kind.values:
        raise WorkbenchError("Integrazione sconosciuta.")
    owner = None if kind in SHARED else project
    url, token = clean_url(str(data.get("url", ""))), str(data.get("token", ""))
    if urlsplit(url).scheme == "http" and kind in SHARED:
        if urlsplit(url).hostname not in LOCAL_HOSTS:
            raise WorkbenchError("Serve un indirizzo https: il token non deve viaggiare in chiaro.")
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
        raise WorkbenchError("Integrazione non trovata.")
    vault.put(vault_key(item), "")
    item.delete()


def shared(kind: str) -> Integration | None:
    return Integration.objects.filter(kind=kind, project=None).first()


def call(item: Integration, method: str, path: str, **options: Any) -> Any:
    """One request to the service, authenticated the way it wants."""
    token, headers, auth = vault.get(vault_key(item)), {"Accept": "application/json"}, None
    if item.kind == Integration.Kind.GITLAB:
        headers["PRIVATE-TOKEN"] = token
    elif item.user:
        auth = (item.user, token)
    elif token:
        headers["Authorization"] = f"Bearer {token}"
    label = item.name or Integration.Kind(item.kind).label
    try:
        # No redirects: a token must not follow one to another host.
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            answer = client.request(method, item.url + path, headers=headers, auth=auth, **options)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        raise WorkbenchError(f"{label} non risponde: {error}") from error
    if answer.status_code in {401, 403}:
        raise WorkbenchError(f"{label} rifiuta le credenziali: controlla utente, token e permessi.")
    if not answer.is_success:
        raise WorkbenchError(f"{label} ha risposto {answer.status_code}: {reason(answer)}")
    if not answer.content:
        return None
    try:
        return answer.json()
    except ValueError as error:
        raise WorkbenchError(f"{label} non ha risposto con dati: controlla l'indirizzo.") from error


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
