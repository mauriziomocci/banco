"""What the page makes of an answer of the server, run in Node with the packages of the page."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

FRONTEND = Path(__file__).parent.parent / "frontend"

pytestmark = pytest.mark.skipif(
    not shutil.which("node") or not (FRONTEND / "node_modules/vite").is_dir(),
    reason="Needs Node and the packages of the page: npm ci in frontend",
)

# `api` as the page has it, without React and the languages, which it does not use to ask.
ASK = """
import { readFileSync } from "node:fs";
import { transformWithOxc } from "vite";
const source = readFileSync("src/api.ts", "utf8").replace(/^import .*$/gm, "");
const { code } = await transformWithOxc(`const t = (text) => text;\\n${source}`, "api.ts");
const { api } = await import(`data:text/javascript,${encodeURIComponent(code)}`);
globalThis.fetch = async () => new Response(BODY, { status: STATUS });
const refused = ({ message, status }) => ({ message, status });
const said = await api("projects/1/backlog/").then((data) => ({ data }), refused);
console.log(JSON.stringify(said));
"""


def asked(body: str | None, status: int = 200) -> dict:
    code = ASK.replace("BODY", json.dumps(body)).replace("STATUS", str(status))
    command = ["node", "--no-warnings", "--input-type=module", "-e", code]
    done = subprocess.run(command, cwd=FRONTEND, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize("body", ['{"items": [{"id"', ""])
def test_an_answer_that_did_not_arrive_whole_is_an_error(body):
    # As nothing at all it left the window reading for ever, and nobody was told.
    assert asked(body) == {"message": "The server is not responding.", "status": 0}


def test_an_answer_that_arrived_is_what_the_server_said():
    assert asked('{"items": []}') == {"data": {"items": []}}
    assert asked("null") == {"data": None}
    assert asked(None, 204) == {}


def test_a_refusal_that_is_not_json_is_still_a_refusal():
    said = {"message": "The server returned an error.", "status": 502}
    assert asked("<h1>Bad gateway</h1>", 502) == said
    assert asked('{"detail": "No."}', 409) == {"message": "No.", "status": 409}
