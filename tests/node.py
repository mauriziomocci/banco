"""Runs a function of the page in Node, without a browser and without a bundler."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SOURCES = Path(__file__).parent.parent / "frontend/src"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")


def ask(expression: str, *values: object) -> object:
    """Calls a function written here, where `m` is `postman.ts`."""
    return evaluate("postman.ts", f"({expression})(...{json.dumps(values)})")


def call(source: str, function: str, *values: object) -> object:
    return evaluate(source, f"m.{function}(...{json.dumps(values)})")


def evaluate(source: str, expression: str) -> object:
    code = f"""import * as m from {json.dumps((SOURCES / source).as_uri())};
console.log(JSON.stringify({expression}));"""
    command = ["node", "--no-warnings", "--input-type=module", "-"]
    done = subprocess.run(
        command, input=code, capture_output=True, text=True, timeout=30, check=False
    )
    assert not done.returncode, done.stderr
    return json.loads(done.stdout)
