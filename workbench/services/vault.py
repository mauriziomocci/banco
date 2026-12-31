"""API keys and database passwords, in a file only the owner can read.

They never leave through the API.
"""

import json
import os
import threading

from django.conf import settings
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError

_lock = threading.Lock()


def _path() -> os.PathLike[str]:
    return settings.BANCO_HOME / "keys.json"


def _load() -> dict[str, str]:
    try:
        with open(_path()) as handle:
            return json.load(handle)
    except FileNotFoundError:
        return {}


def get(owner: int | str) -> str:
    return _load().get(str(owner), "")


def in_header(key: str) -> str:
    """A key as a request carries it. The library would repeat a bad one in its error."""
    key = key.strip()
    if not (key.isascii() and key.isprintable()):
        raise WorkbenchError(
            _("The saved key has a character that cannot be sent: enter it again.")
        )
    return key


def put(owner: int | str, key: str) -> None:
    with _lock:
        keys = _load()
        keys.pop(str(owner), None)
        if key:
            keys[str(owner)] = key
        temporary = f"{_path()}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            json.dump(keys, handle)
        os.replace(temporary, _path())
