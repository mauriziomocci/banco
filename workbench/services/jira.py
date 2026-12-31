"""Jira issues: read them, answer on them, move them. Works with Cloud and Data Center."""

import re
from typing import Any
from urllib.parse import quote

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Integration, Task
from workbench.services import integrations

MINE = "assignee = currentUser() AND resolution = Unresolved ORDER BY updated DESC"
FIELDS = "summary,status,priority,issuetype,updated"
KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-\d+\Z")
BLOCK = re.compile(r"\{(code|noformat)(?::(\w+)(?=[|}]))?[^}]*\}(.*?)(?:\{\1\}|\Z)", re.DOTALL)


def connection() -> Integration:
    item = integrations.shared(Integration.Kind.JIRA)
    if item is None:
        raise WorkbenchError(_("Jira is not connected: add it from the integrations."))
    return item


def checked(key: str) -> str:
    if not KEY.match(key):
        raise WorkbenchError(_("Invalid ticket key."))
    return key.upper()


def is_cloud(item: Integration) -> bool:
    return bool(item.user)


def search(text: str) -> list[dict[str, Any]]:
    item, text = connection(), text.strip()
    query = MINE
    if KEY.match(text):
        query = f'key = "{text.upper()}"'
    elif text:
        words = text.replace("\\", " ").replace('"', " ")
        query = f'text ~ "{words}" ORDER BY updated DESC'
    # The old search is gone from Cloud, the new one does not exist on Data Center.
    path = "/rest/api/3/search/jql" if is_cloud(item) else "/rest/api/2/search"
    options = {"jql": query, "fields": FIELDS, "maxResults": 50}
    found = integrations.call(item, "GET", path, params=options)
    return [row(item, issue) for issue in found.get("issues", [])]


def row(item: Integration, issue: dict[str, Any]) -> dict[str, Any]:
    fields = issue["fields"]

    def name(field: str) -> str:
        return (fields.get(field) or {}).get("name", "")

    return {
        "key": issue["key"],
        "url": f"{item.url}/browse/{issue['key']}",
        "summary": fields.get("summary") or "",
        "status": name("status"),
        "priority": name("priority"),
        "type": name("issuetype"),
    }


def issue(key: str) -> dict[str, Any]:
    item = connection()
    path = f"/rest/api/2/issue/{quote(checked(key))}"
    data = integrations.call(
        item, "GET", path, params={"fields": f"{FIELDS},description,comment,attachment"}
    )
    fields = data["fields"]
    comments = (fields.get("comment") or {}).get("comments", [])
    moves = integrations.call(item, "GET", f"{path}/transitions").get("transitions", [])
    return {
        **row(item, data),
        "description": markdown(fields.get("description") or ""),
        "comments": [
            {
                "author": (entry.get("author") or {}).get("displayName", ""),
                "date": entry.get("created", ""),
                "text": markdown(entry.get("body") or ""),
            }
            for entry in comments[-20:]
        ],
        "attachments": [entry["filename"] for entry in fields.get("attachment") or []],
        "transitions": [{"id": move["id"], "name": move["name"]} for move in moves],
    }


def answer(task: Task, text: str, transition: str) -> None:
    """Comment the ticket of the task, and move it when the user chose where.

    The move goes first because Jira often refuses it, for a field that is required or a step that
    is not allowed from there. Who tries again must not leave the same comment twice.
    """
    if not (key := task.ticket.get("key")):
        raise WorkbenchError(_("This task does not come from a ticket."))
    if not text.strip():
        raise WorkbenchError(_("Write the comment."))
    item, path = connection(), f"/rest/api/2/issue/{quote(checked(key))}"
    moved = False
    try:
        if transition:
            body = {"transition": {"id": transition}}
            integrations.call(item, "POST", f"{path}/transitions", json=body)
            moved = True
        integrations.call(item, "POST", f"{path}/comment", json={"body": wiki(text)})
    except integrations.Unconfirmed as error:
        raise WorkbenchError(
            _(
                "Jira did not confirm, and may have done it all the same. "
                "Look at the ticket before you try again. {error}"
            ).format(error=error)
        ) from error
    except WorkbenchError as error:
        if not moved:
            raise
        raise WorkbenchError(
            _("The ticket was moved, send only the comment again: {error}").format(error=error)
        ) from error


# --- text formats ------------------------------------------------------------------------
def markdown(text: str) -> str:
    """Jira's wiki markup, close enough to Markdown to be read by people and models."""
    text, parts, end = text.replace("\r\n", "\n"), [], 0
    for block in BLOCK.finditer(text):
        parts += [_prose(text[end : block.start()]), _code(block[2] or "", block[3])]
        end = block.end()
    return "".join([*parts, _prose(text[end:])]).strip()


def _code(language: str, body: str) -> str:
    """As it is: a "#" in it is a comment, not a list."""
    if "\n" not in body:
        return f"```{body}```"
    return f"```{language}\n{body.strip(chr(10))}\n```"


def _prose(text: str) -> str:
    text = re.sub(r"\{(?:color|panel|quote)[^}]*\}", "", text)
    text = re.sub(r"^#+ ", "1. ", text, flags=re.MULTILINE)
    text = re.sub(r"^h([1-6])\.\s*", lambda m: "#" * int(m[1]) + " ", text, flags=re.MULTILINE)
    text = re.sub(r"^(\*+) ", lambda m: "  " * (len(m[1]) - 1) + "- ", text, flags=re.MULTILINE)
    text = re.sub(r"\{\{(.+?)\}\}", r"`\1`", text)
    return re.sub(r"\[([^\]|\n]+)\|([^\]|\n]+)(?:\|[^\]\n]*)?\]", r"[\1](\2)", text)


def wiki(text: str) -> str:
    """The Markdown that Banco and people write, as Jira shows it."""
    parts, inside, lines = [], False, text.split("\n")
    for line in lines:
        if fence := re.match(r"^\s*```(\w*)", line):
            opening = f"{{code:{fence[1]}}}" if fence[1] and not inside else "{code}"
            parts.append(opening)
            inside = not inside
            continue
        if not inside:
            line = re.sub(r"^(#{1,6})\s+", lambda m: f"h{len(m[1])}. ", line)
            line = re.sub(r"^(\s*)[-*]\s+", lambda m: "*" * (len(m[1]) // 2 + 1) + " ", line)
            line = re.sub(r"^\d+\.\s+", "# ", line)
            line = re.sub(r"\*\*(.+?)\*\*", r"*\1*", line)
            line = re.sub(r"`([^`]+)`", r"{{\1}}", line)
            line = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"[\1|\2]", line)
        parts.append(line)
    return "\n".join(parts)
