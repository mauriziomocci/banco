"""The application of the desktop: its window comes to the front, its server does not start."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

MAIN = Path(__file__).parent.parent / "desktop" / "main.js"
SCRIPT = Path(__file__).parent / "electron.js"


pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="the application is made of node")


def _run(folder: Path, launcher: str, **variables: str) -> Any:
    """What the application prints when Electron is pretended."""
    launch = folder / "launch.json"
    launch.write_text(json.dumps({"launcher": launcher, "env": {}}))
    environment = {"HOME": str(folder), "MAIN": str(MAIN), "BANCO_LAUNCH": str(launch)}
    done = subprocess.run(
        [shutil.which("node"), str(SCRIPT)],
        env=environment | variables,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.stdout.strip(), done.stderr[-800:]
    return json.loads(done.stdout)


@pytest.mark.parametrize("answers, launched", [("yes", []), ("", ["serve"])])
def test_coming_to_the_front_starts_only_a_server_that_is_not_there(tmp_path, answers, launched):
    """`serve` also restarts a server older than its code, and would cut the turn under way."""
    assert _run(tmp_path, "banco", ANSWERS=answers) == launched


def test_why_the_server_does_not_start_is_read_as_it_was_written(tmp_path) -> None:
    """The first half of a letter with an accent comes in one block, the second in the next."""
    launcher = tmp_path / "banco"
    launcher.write_text("#!/bin/sh\nprintf 'citt\\303'\nsleep 0.3\nprintf '\\240'\nexit 1\n")
    launcher.chmod(0o755)
    assert _run(tmp_path, str(launcher), REALLY="1") == "città"
