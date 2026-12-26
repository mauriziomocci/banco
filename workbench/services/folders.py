"""Browse the folders of the machine where Banco runs, to pick a repository."""

import os
from pathlib import Path
from typing import Any

from workbench.errors import WorkbenchError
from workbench.models import Project

# Looking inside these makes macOS ask for permission: wait until the user opens them.
GUARDED = {"Desktop", "Documents", "Downloads"}


def _is_repository(folder: Path) -> bool:
    try:
        return (folder / ".git").exists()
    except OSError:
        return False


def browse(path: str) -> dict[str, Any]:
    home = Path.home()
    folder = Path(path or home).expanduser()
    if not folder.is_absolute():
        raise WorkbenchError("Serve un percorso completo.")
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
            f"Il sistema non permette di leggere {folder}. Su Mac si consente in Impostazioni "
            "di Sistema, Privacy e sicurezza, File e cartelle."
        ) from error
    except OSError as error:
        raise WorkbenchError(f"La cartella {folder} non si può aprire.") from error
    folders.sort(key=lambda item: (not item["repository"], item["name"].lower()))
    return {
        "path": str(folder),
        "parent": "" if folder.parent == folder else str(folder.parent),
        "home": str(home),
        "repository": _is_repository(folder),
        "folders": folders,
    }
