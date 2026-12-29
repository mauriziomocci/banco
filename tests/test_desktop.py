"""The application of the desktop, when it comes to the front."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

MAIN = Path(__file__).parent.parent / "desktop" / "main.js"
SCRIPT = Path(__file__).parent / "electron.js"


@pytest.mark.skipif(not shutil.which("node"), reason="the application is made of node")
@pytest.mark.parametrize("answers, launched", [("yes", []), ("", ["serve"])])
def test_coming_to_the_front_starts_only_a_server_that_is_not_there(tmp_path, answers, launched):
    """`serve` also restarts a server older than its code, and would cut the turn under way."""
    launch = tmp_path / "launch.json"
    launch.write_text(json.dumps({"launcher": "banco", "env": {}}))
    environment = {"HOME": str(tmp_path), "MAIN": str(MAIN), "BANCO_LAUNCH": str(launch)}
    done = subprocess.run(
        [shutil.which("node"), str(SCRIPT)],
        env={**environment, "ANSWERS": answers},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.stdout.strip(), done.stderr[-800:]
    assert json.loads(done.stdout) == launched
