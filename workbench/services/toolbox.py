"""Helpers written in other languages, downloaded once and checked against a known fingerprint."""

import hashlib
import shutil
import tarfile
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

import httpx
from django.conf import settings
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError

BUNDLED = Path(__file__).resolve().parent.parent / "tools"
_lock = threading.Lock()


@dataclass(frozen=True)
class Tool:
    name: str
    url: str
    sha256: str
    # Only what starts with one of these is unpacked.
    keep: tuple[str, ...]


TYPESCRIPT = Tool(
    "typescript-5.9.3",
    "https://registry.npmjs.org/typescript/-/typescript-5.9.3.tgz",
    "10e108c9cf7d5f2879053dff18515fb405abf2ccef63eaaf017d9c571687a1d3",
    ("package/lib/typescript.js", "package/lib/lib.", "package/LICENSE.txt"),
)
JS_DEBUG = Tool(
    "js-debug-v1.151.0",
    "https://github.com/microsoft/vscode-js-debug/releases/download/"
    "v1.151.0/js-debug-dap-v1.151.0.tar.gz",
    "e106f4b93e28240a6d02587709c9b243b866f0fa4a2db3fc44d6e7f69bef27d4",
    ("js-debug/",),
)


def folder(tool: Tool) -> Path:
    """The unpacked tool, fetched the first time it is needed."""
    target = settings.BANCO_HOME / "tools" / tool.name
    with _lock:
        if target.is_dir():
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as work:
            archive = Path(work, "archive.tgz")
            _download(tool, archive)
            unpacked = Path(work, "files")
            with tarfile.open(archive) as bundle:
                members = [m for m in bundle.getmembers() if m.name.startswith(tool.keep)]
                bundle.extractall(unpacked, members=members, filter="data")
            shutil.move(unpacked, target)
    return target


def _download(tool: Tool, archive: Path) -> None:
    digest = hashlib.sha256()
    try:
        with (
            httpx.stream("GET", tool.url, follow_redirects=True, timeout=60) as response,
            archive.open("wb") as file,
        ):
            response.raise_for_status()
            for chunk in response.iter_bytes():
                digest.update(chunk)
                file.write(chunk)
    except httpx.HTTPError as error:
        raise WorkbenchError(
            _(
                "{tool} is required and is downloaded the first time, but the network is "
                "not responding: {error}"
            ).format(tool=tool.name, error=error)
        ) from error
    if digest.hexdigest() != tool.sha256:
        raise WorkbenchError(
            _("The {tool} file is not the expected one: it will not be used.").format(
                tool=tool.name
            )
        )
