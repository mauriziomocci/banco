"""A file of the page, run in Node with the packages of the page."""

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

FRONTEND = Path(__file__).parent.parent / "frontend"

needs_node = pytest.mark.skipif(
    not shutil.which("node") or not (FRONTEND / "node_modules/vite").is_dir(),
    reason="Needs Node and the packages of the page: npm ci in frontend",
)

# As the page has it, without what it imports: React, and the languages.
LOAD = """
import { readFileSync } from "node:fs";
import { transformWithOxc } from "vite";
const source = readFileSync("src/FILE", "utf8").replace(/^import .*$/gm, "");
const { code } = await transformWithOxc(`const t = (text) => text;\\n${source}`, "FILE");
const page = await import(`data:text/javascript,${encodeURIComponent(code)}`);
const said = await (async () => { BODY })();
console.log(JSON.stringify(said));
"""


def in_node(file: str, body: str) -> Any:
    """What `body` returns, with the names that this file exports in `page`."""
    code = LOAD.replace("FILE", file).replace("BODY", body)
    command = ["node", "--no-warnings", "--input-type=module", "-e", code]
    done = subprocess.run(command, cwd=FRONTEND, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)
