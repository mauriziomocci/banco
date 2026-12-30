"""Texts that come from outside: a model, a program, the user."""

from typing import Any


def storable(value: Any) -> Any:
    """A text, or every text of a JSON value, that a database and a request can hold.

    Half an emoji can be in what a program or a model says. It becomes its escape, \\ud83d: a
    question mark would be something that nobody said.
    """
    if isinstance(value, str):
        return value.encode(errors="backslashreplace").decode()
    if isinstance(value, dict):
        return {storable(key): storable(item) for key, item in value.items()}
    return [storable(item) for item in value] if isinstance(value, list) else value
