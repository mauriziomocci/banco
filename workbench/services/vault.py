"""API keys, in a file only the owner can read. They never leave through the API."""

import json
import os
import threading

from django.conf import settings

_lock = threading.Lock()


def _path() -> os.PathLike[str]:
    return settings.BANCO_HOME / "keys.json"


def _load() -> dict[str, str]:
    try:
        with open(_path()) as handle:
            return json.load(handle)
    except FileNotFoundError:
        return {}


def get(provider_id: int) -> str:
    return _load().get(str(provider_id), "")


def put(provider_id: int, key: str) -> None:
    with _lock:
        keys = _load()
        keys.pop(str(provider_id), None)
        if key:
            keys[str(provider_id)] = key
        temporary = f"{_path()}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            json.dump(keys, handle)
        os.replace(temporary, _path())
