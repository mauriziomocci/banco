"""The problems shown while typing, for the files that are not Python, and Prettier."""

from pathlib import Path

import pytest

from workbench.errors import WorkbenchError
from workbench.services import inspections, refactoring

pytestmark = pytest.mark.django_db(transaction=True)


def test_a_json_says_where_it_breaks(task) -> None:
    assert inspections.inspect(task, "a.json", "") == []
    assert inspections.inspect(task, "a.json", '{"a": [1]}') == []
    (problem,) = inspections.inspect(task, "a.json", '{\n  "a": 1,\n}')
    assert (problem["line"], problem["column"], problem["severity"]) == (2, 9, "error")
    assert "trailing comma" in problem["message"]
    assert inspections.inspect(task, "a.md", "{") == []


@pytest.mark.parametrize(
    "name",
    [
        "tsconfig.json",
        "web/tsconfig.app.json",
        "jsconfig.json",
        ".vscode/launch.json",
        ".devcontainer.json",
        ".devcontainer/devcontainer.json",
    ],
)
def test_a_json_that_may_have_notes(task, name) -> None:
    text = '{\n  // what the compiler reads\n  "include": ["src"],\n}'
    assert inspections.inspect(task, name, text) == []


@pytest.mark.parametrize("name", ["package.json", "my-tsconfig.json", "a.vscode/launch.json"])
def test_a_json_that_may_not_have_notes(task, name) -> None:
    assert len(inspections.inspect(task, name, "{} // no")) == 1


def test_a_script_without_its_packages(task, monkeypatch) -> None:
    rows = [{"code": 2307, "message": "Cannot find module"}, {"code": 2322, "message": "Type"}]
    asked = []

    def scripts(*words: object) -> dict[str, object]:
        asked.append(words[1:3])
        return {"diagnostics": rows}

    monkeypatch.setattr(refactoring, "scripts", scripts)
    assert inspections.inspect(task, "a.tsx", "x") == rows[1:]
    assert asked == [("diagnostics", "a.tsx")]


def prettier(folder: Path, name: str) -> None:
    program = folder / "node_modules/.bin/prettier"
    program.parent.mkdir(parents=True)
    program.write_text(f'#!/bin/sh\necho "{name} $1"; cat\n')
    program.chmod(0o755)


def test_the_nearest_prettier_formats(task) -> None:
    root = Path(task.worktree)
    (root / "web/src").mkdir(parents=True)
    (root / "api").mkdir()
    prettier(root / "web", "its own")
    said = "its own --stdin-filepath\nlet a=1"
    assert inspections.reformat(task, "web/src/a.ts", "let a=1") == said
    assert inspections.reformat(task, "api/a.ts", "let a=1") == said  # the only one there is
    prettier(root, "of the root")
    assert inspections.reformat(task, "api/a.ts", "x").startswith("of the root")
    assert inspections.reformat(task, "web/src/a.ts", "x").startswith("its own")
    program = root / "node_modules/.bin/prettier"
    program.write_text("#!/bin/sh\necho 'SyntaxError: a.ts' >&2; exit 2\n")
    with pytest.raises(WorkbenchError, match=r"cannot be formatted:\nSyntaxError: a\.ts"):
        inspections.reformat(task, "a.ts", "x")
