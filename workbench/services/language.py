"""The language of the user: a cookie of the window, kept on disk for the work nobody asks for."""

from pathlib import Path

from django.conf import settings
from django.utils import translation


def supported(code: str) -> str:
    return code if code in dict(settings.LANGUAGES) else settings.LANGUAGE_CODE


def _file() -> Path:
    return Path(settings.BANCO_HOME) / "language"


def remember() -> None:
    """After a shutdown the turns start again before any window is open."""
    if (code := translation.get_language()) != last():
        _file().write_text(code or settings.LANGUAGE_CODE)


def last() -> str:
    try:
        return supported(_file().read_text().strip())
    except (OSError, ValueError):
        return settings.LANGUAGE_CODE
