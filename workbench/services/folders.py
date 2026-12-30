"""Browse the folders of the machine where Banco runs, to pick a repository."""

import os
from pathlib import Path
from typing import Any

from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.models import Project

# Looking inside these makes macOS ask for permission: wait until the user opens them.
GUARDED = {"Desktop", "Documents", "Downloads"}


def _is_repository(folder: Path) -> bool:
    try:
        return (folder / ".git").exists()
    except OSError:
        return False


def _unopened(folder: str | Path) -> WorkbenchError:
    return WorkbenchError(_("The folder {folder} cannot be opened.").format(folder=folder))


def browse(path: str) -> dict[str, Any]:
    home = Path.home()
    try:
        folder = Path(path or home).expanduser()
    except (ValueError, RuntimeError) as error:  # after ~: a null, or a user that is not there
        raise _unopened(path) from error
    if not folder.is_absolute():
        raise WorkbenchError(_("A full path is required."))
    folder = Path(os.path.normpath(folder))
    added = set(Project.objects.values_list("path", flat=True))
    folders = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.startswith(".") or not entry.is_dir():
                    continue
                child = Path(entry.path)
                guarded = folder == home and entry.name in GUARDED
                folders.append(
                    {
                        "name": entry.name,
                        "path": str(child),
                        "repository": not guarded and _is_repository(child),
                        "added": str(child) in added,
                    }
                )
    except PermissionError as error:
        raise WorkbenchError(
            _(
                "The system does not allow reading {folder}. On a Mac, you can allow it in "
                "System Settings, Privacy & Security, Files and Folders."
            ).format(folder=folder)
        ) from error
    except (OSError, ValueError) as error:  # ValueError: a null in the name
        raise _unopened(folder) from error
    folders.sort(key=lambda item: (not item["repository"], item["name"].lower()))
    return {
        "path": str(folder),
        "parent": "" if folder.parent == folder else str(folder.parent),
        "home": str(home),
        "repository": _is_repository(folder),
        "folders": folders,
    }
