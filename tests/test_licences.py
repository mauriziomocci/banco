"""Banco gives its page away with the code of others inside: their licences ask to go with it."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
# ## [@scope/name](link) - 1.2.3 (MIT). A licence may have titles of its own, without a version.
TITLE = re.compile(r"^## (?:\[(?P<linked>[^\]]+)\]\S*|(?P<name>\S+)) - (?P<version>\S+) \(", re.M)


def test_the_built_page_carries_the_licence_of_every_package_in_it() -> None:
    wanted = json.loads((ROOT / "frontend/package.json").read_text())["dependencies"]
    lock = json.loads((ROOT / "frontend/package-lock.json").read_text())["packages"]
    text = (ROOT / "workbench/web/licenses.md").read_text()
    titles = list(TITLE.finditer(text))
    ends = [title.start() for title in titles[1:]] + [len(text)]
    written = {
        (title["linked"] or title["name"], title["version"]): text[title.end() : end]
        for title, end in zip(titles, ends, strict=True)
    }
    needed = {(name, lock[f"node_modules/{name}"]["version"]) for name in wanted}
    assert needed - written.keys() == set()
    # isarray is published without the text of its licence.
    assert {name for (name, _), body in written.items() if len(body) < 400} <= {"isarray"}
