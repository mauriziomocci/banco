"""Refactoring: previews, applying, undoing."""

import re
import shutil
from pathlib import Path

import pytest

from tests.test_tools import write
from workbench.errors import WorkbenchError
from workbench.services import refactoring

pytestmark = pytest.mark.django_db(transaction=True)
MODELS = """class Ticket:
    def __init__(self, code):
        self.code = code

    def price(self, days):
        total = days * 2 + 1
        return total


def cheap(ticket, limit=10):
    return ticket.price(1) < limit
"""
VIEWS = """from shop.models import Ticket, cheap


def view(code):
    ticket = Ticket(code)
    label = "cheap"
    return cheap(ticket), label
"""


@pytest.fixture
def code(task):
    write(
        task.worktree,
        {
            "shop/models.py": MODELS,
            "shop/views.py": VIEWS,
            "shop/other.py": '"""Altro."""\n',
            "templates/ticket.html": "<b>{{ cheap }}</b>\n",
        },
    )
    return task


@pytest.fixture
def at(code):
    """The position of a text in a file, as the editor sends it."""

    def find(path: str, text: str, length: int = 0) -> dict:
        source = refactoring.normalized(code.worktree, path)
        start = source.index(text)
        line, _ = refactoring.spot(source, start)
        column = start - (source.rfind("\n", 0, start) + 1)
        end, _ = refactoring.spot(source, start + length)
        end_column = start + length - (source.rfind("\n", 0, start + length) + 1)
        return {
            "path": path,
            "line": line,
            "column": column,
            "end_line": end,
            "end_column": end_column,
        }

    return find


@pytest.fixture
def do(api, code):
    def call(expected: int = 200, **data):
        response = api.post(f"/api/tasks/{code.pk}/refactor/", data, format="json")
        assert response.status_code == expected, response.json()
        return response.json()

    return call


def sure(found: dict) -> dict:
    """What the page sends when nothing is touched: the matches of the text alone are not ticked."""
    edits = [edit for edit in found["edits"] if edit["sure"]]
    return {"action": "apply", "edits": edits, "stamps": found["stamps"]}


def read(task, path: str) -> str:
    return refactoring.read_file(task.worktree, path)


def test_rename_separates_code_from_plain_text(code, do, at) -> None:
    found = do(action="rename", name="is_cheap", **at("shop/models.py", "cheap(ticket"))
    sure = [(e["path"], e["line"]) for e in found["edits"] if e["sure"]]
    assert sure == [("shop/models.py", 10), ("shop/views.py", 1), ("shop/views.py", 7)]
    loose = {(e["path"], e["line"]) for e in found["edits"] if not e["sure"]}
    assert loose == {("shop/views.py", 6), ("templates/ticket.html", 1)}
    assert "is_cheap" not in read(code, "shop/models.py")
    chosen = [e for e in found["edits"] if e["sure"] or e["path"].endswith("html")]
    assert do(action="apply", edits=chosen, stamps=found["stamps"])["count"] == 3
    assert "import Ticket, is_cheap" in read(code, "shop/views.py")
    assert 'label = "cheap"' in read(code, "shop/views.py")
    assert "{{ is_cheap }}" in read(code, "templates/ticket.html")
    do(action="undo")
    assert read(code, "shop/views.py") == VIEWS
    do(409, action="undo")


def test_rename_a_method_and_an_attribute(code, do, at) -> None:
    found = do(action="rename", name="cost", **at("shop/models.py", "price(self"))
    assert ("shop/models.py", 5) in {(e["path"], e["line"]) for e in found["edits"] if e["sure"]}
    # The type of "ticket" is unknown there: the user decides.
    assert 11 in {e["line"] for e in found["edits"]}


def test_a_stale_preview_is_refused(code, do, at) -> None:
    found = do(action="rename", name="is_cheap", **at("shop/models.py", "cheap(ticket"))
    write(code.worktree, {"shop/views.py": VIEWS + "\n"})
    do(409, action="apply", edits=found["edits"], stamps=found["stamps"])
    assert "is_cheap" not in read(code, "shop/models.py")
    do(409, action="apply", edits=[{"path": "../x", "start": 0, "end": 0, "text": "x"}], stamps={})


@pytest.mark.parametrize("name", ["", "1x", "class", "a b", "a-b"])
def test_invalid_names(do, at, name) -> None:
    do(409, action="rename", name=name, **at("shop/models.py", "cheap(ticket"))


def accept(do, found) -> None:
    do(action="apply", edits=found["edits"], stamps=found["stamps"])


def test_extract_and_inline(code, do, at) -> None:
    place = at("shop/models.py", " days * 2", 9)
    found = do(action="extract_variable", name="double", **place)
    assert found["files"][0]["path"] == "shop/models.py"
    accept(do, found)
    assert "double = days * 2\n        total = double + 1" in read(code, "shop/models.py")
    accept(do, do(action="inline", **at("shop/models.py", "double =")))
    assert "total = days * 2 + 1" in read(code, "shop/models.py")
    accept(do, do(action="extract_function", name="compute", **at("shop/models.py", "days * 2", 8)))
    assert "def compute(self, days):" in read(code, "shop/models.py")
    do(409, action="extract_variable", name="x", **at("shop/models.py", "days"))


def test_move_a_function_and_fix_imports(code, do, at) -> None:
    accept(do, do(action="move", to="shop/other.py", **at("shop/models.py", "cheap(ticket")))
    assert "def cheap" in read(code, "shop/other.py")
    assert "def cheap" not in read(code, "shop/models.py")
    assert "shop.other" in read(code, "shop/views.py")
    do(409, action="move", to="shop/missing.py", **at("shop/models.py", "Ticket:"))


def test_change_signature(code, do, at) -> None:
    place = at("shop/models.py", "cheap(ticket")
    assert do(action="parameters", **place)["parameters"] == ["ticket", "limit"]
    wanted = [
        {"name": "currency", "new": True, "value": '"EUR"'},
        {"name": "ticket"},
    ]
    accept(do, do(action="signature", parameters=wanted, **place))
    assert "def cheap(currency, ticket):" in read(code, "shop/models.py")
    assert 'cheap("EUR", ticket)' in read(code, "shop/views.py")


def test_reorder_three_parameters(code, do, at) -> None:
    write(code.worktree, {"shop/other.py": "def f(a, b, c):\n    return a\n\n\nf(1, 2, 3)\n"})
    wanted = [{"name": "c"}, {"name": "a"}, {"name": "b"}]
    accept(do, do(action="signature", parameters=wanted, **at("shop/other.py", "f(a")))
    assert "def f(c, a, b):" in read(code, "shop/other.py")
    assert "f(3, 1, 2)" in read(code, "shop/other.py")


def test_a_new_signature_keeps_types_and_defaults(code, do, at) -> None:
    text = (
        "class A:\n    async def f(self, a: dict[str, int], b: 'B' = None, *, c: int = 3) -> int:\n"
        "        return a\n\n\ndef g(x: A):\n    return A().f({}, 2)\n"
    )
    write(code.worktree, {"shop/other.py": text})
    place = at("shop/other.py", "f(self")
    names = do(action="parameters", **place)["parameters"]
    assert names == ["a", "b", "c"]
    wanted = [{"name": name} for name in names]
    wanted.insert(2, {"name": "d", "new": True, "default": "0"})
    found = do(action="signature", parameters=wanted, **place)
    accept(do, found)
    result = read(code, "shop/other.py")
    assert "f(self, a: dict[str, int], b: 'B' = None, d=0, *, c: int = 3) -> int:" in result
    assert "A().f({}, 2)" in result and "def g(x: A):" in result


def change(definition: str, call: str, wanted: list) -> tuple[str, str]:
    """The new definition and call for a function given as text."""
    from workbench.services import signatures

    text = f"{definition}\n{call}\n"
    place = text.index("def ") + 4
    plan = signatures.Plan(signatures.find(text, place), wanted)
    names = {m.start() for m in re.finditer(r"(?<![\w])f(?=\()", text)} - {place}
    edits, doubts = signatures.rewrite_calls(text, names, plan)
    for start, end, value in sorted(edits, reverse=True):
        text = text[:start] + value + text[end:]
    return plan.header(), "?" if doubts else text.strip().split("\n")[-1]


NEW = {"name": "n", "new": True, "value": "0"}


@pytest.mark.parametrize(
    ("definition", "call", "wanted", "header", "result"),
    [
        ("def f(a, b, c=1): pass", "f(1, 2, 3)", ["c", "a", "b"], None, None),
        ("def f(a, b): pass", "f(1, b=2)", ["b", "a"], "b, a", "f(b=2, a=1)"),
        ("def f(a, b): pass", "f(1, 2)", ["b"], "b", "f(2)"),
        ("def f(a, b=2, c=3): pass", "f(1, c=9)", ["a", "c"], "a, c=3", "f(1, c=9)"),
        ("def f(a, b=2, c=3): pass", "f(1, 5, 9)", ["a", "c"], "a, c=3", "f(1, 9)"),
        ("def f(a, /, b): pass", "f(1, 2)", ["a", "b", NEW], "a, /, b, n", "f(1, 2, 0)"),
        ("def f(a, *, k): pass", "f(1, k=2)", [NEW, "a", "k"], "n, a, *, k", "f(0, 1, k=2)"),
        ("def f(a, *r, **k): pass", "f(1, x=2)", ["a", NEW], "a, n, *r, **k", "f(1, 0, x=2)"),
        ("def f(a, *r): pass", "f(1, 2, 3)", ["a", NEW], "a, n, *r", "?"),
        ("def f(a, b): pass", "f(*args)", ["b", "a"], "b, a", "?"),
        ("def f(a, b): pass", "f(f(1, 2), f(3, 4))", ["b", "a"], "b, a", "f(f(4, 3), f(2, 1))"),
        ("def f(a, b): pass", 'f("è🎫", 2)', ["b", "a"], "b, a", 'f(2, "è🎫")'),
        ("def f(a, b): pass", "x.f(1, g((2, 3)))", ["b", "a"], "b, a", "x.f(g((2, 3)), 1)"),
    ],
)
def test_signature_cases(definition, call, wanted, header, result) -> None:
    items = [item if isinstance(item, dict) else {"name": item} for item in wanted]
    found = change(definition, call, items)
    if header is not None:
        assert found == (header, result)
    else:
        assert found[1] == "f(3, 1, 2)"


def test_signature_that_would_not_compile(code, do, at) -> None:
    wanted = [{"name": "limit"}, {"name": "ticket"}]
    do(409, action="signature", parameters=wanted, **at("shop/models.py", "cheap(ticket"))


def test_signature_tells_what_it_cannot_change(code, do, at) -> None:
    text = "class A:\n    def run(self, a):\n        return a\n\n\ndef g(x):\n    x.run(1)\n"
    write(code.worktree, {"shop/other.py": text + "    A().run(2)\n    return map(A().run, x)\n"})
    wanted = [{"name": "a"}, {"name": "b", "new": True, "value": "0"}]
    found = do(action="signature", parameters=wanted, **at("shop/other.py", "run(self"))
    assert len(found["edits"]) == 2
    assert any(note.startswith("shop/other.py:7,") for note in found["notes"])
    assert any("used without being called" in note for note in found["notes"])


@pytest.mark.parametrize(
    ("other", "why"), [("gone", "The file does not exist."), ("not text", "The file is not UTF-8.")]
)
def test_a_new_signature_tells_the_file_it_could_not_read(
    code, do, at, monkeypatch, other, why
) -> None:
    place = at("shop/models.py", "cheap(ticket")
    unread, list_files = Path(code.worktree, "shop/other.py"), refactoring.list_files

    def then_gone(root):
        names = list_files(root)
        unread.unlink()
        return names

    if other == "gone":
        monkeypatch.setattr(refactoring, "list_files", then_gone)
    else:
        unread.write_bytes(b"\xff\xfe")
    wanted = [{"name": "currency", "new": True, "value": '"EUR"'}, {"name": "ticket"}]
    found = do(action="signature", parameters=wanted, **place)
    assert {edit["path"] for edit in found["edits"]} == {"shop/models.py", "shop/views.py"}
    assert f"shop/other.py: {why}" in found["notes"]


CURRENCY = [{"name": "currency", "new": True, "value": '"EUR"'}, {"name": "ticket"}]


@pytest.mark.parametrize(("doubts", "left_out"), [(99, 0), (100, 1), (103, 4)])
def test_the_file_not_read_comes_before_a_long_list_of_doubts(
    code, do, at, doubts, left_out
) -> None:
    write(code.worktree, {"shop/a.py": "x.cheap(1)\n" * doubts})
    Path(code.worktree, "shop/other.py").write_bytes(b"\xff\xfe")
    place = at("shop/models.py", "cheap(ticket")
    notes = do(action="signature", parameters=CURRENCY, **place)["notes"]
    assert notes[0] == "shop/other.py: The file is not UTF-8."
    assert notes[100:] == ([f"Other places not listed here: {left_out}."] if left_out else [])


def test_a_new_signature_passes_a_file_with_a_syntax_error(code, do, at) -> None:
    broken = "from shop.models import cheap\n\ncheap(1)\n\nif\n"
    write(code.worktree, {"shop/other.py": broken})
    found = do(action="signature", parameters=CURRENCY, **at("shop/models.py", "cheap(ticket"))
    assert {edit["path"] for edit in found["edits"]} == {"shop/models.py", "shop/views.py"}
    assert found["notes"][0].startswith("shop/other.py: The code has a syntax error: ")


def test_a_rename_names_the_file_it_cannot_read(code, do, at) -> None:
    old = "# coding: latin-1\nfrom shop.models import cheap\n\nword = 'perché'\ncheap(1)\n"
    Path(code.worktree, "shop/old.py").write_bytes(old.encode("latin-1"))
    found = do(409, action="rename", name="is_cheap", **at("shop/models.py", "cheap(ticket"))
    assert found["detail"] == "Cannot read shop/old.py. The file is not UTF-8."


def test_a_rename_says_which_files_it_did_not_search(code, do, at) -> None:
    write(code.worktree, {"templates/old.html": ""})
    Path(code.worktree, "templates/old.html").write_bytes("{{ cheap }} perché".encode("latin-1"))
    found = do(action="rename", name="is_cheap", **at("shop/models.py", "cheap(ticket"))
    assert found["notes"] == ["templates/old.html: The file is not UTF-8."]


@pytest.mark.parametrize("act", ["rename", "signature", "inline", "usages", "file rename"])
def test_a_module_that_may_not_be_read_is_named(api, code, do, at, act) -> None:
    write(code.worktree, {"shop/old.py": "from shop.models import cheap\n\ncheap(1)\n"})
    locked, place = Path(code.worktree, "shop/old.py"), at("shop/models.py", "cheap(ticket")
    locked.chmod(0)
    try:
        if act == "usages":
            answer = api.get(f"/api/tasks/{code.pk}/usages/", place)
        elif act == "file rename":
            to = {"action": "rename", "path": "shop/models.py", "to": "shop/m.py", "imports": True}
            answer = api.post(f"/api/tasks/{code.pk}/files/", to, format="json")
        else:
            body = {"action": act, "name": "is_cheap", "parameters": CURRENCY, **place}
            answer = api.post(f"/api/tasks/{code.pk}/refactor/", body, format="json")
    finally:
        locked.chmod(0o644)
    assert answer.status_code == 409
    assert answer.json()["detail"].startswith("Cannot read shop/old.py. You may not read this")


def test_renaming_a_module_updates_its_imports(api, code) -> None:
    body = {"action": "rename", "path": "shop/models.py", "to": "shop/entities.py", "imports": True}
    assert api.post(f"/api/tasks/{code.pk}/files/", body, format="json").status_code == 200
    assert "from shop.entities import" in read(code, "shop/views.py")
    body = {"action": "rename", "path": "shop/entities.py", "to": "shop/models.py"}
    api.post(f"/api/tasks/{code.pk}/files/", body, format="json")
    assert "from shop.entities import" in read(code, "shop/views.py")


@pytest.mark.parametrize("why", ["a package has the name", "the folder is locked"])
def test_a_file_that_cannot_be_renamed_keeps_its_imports(api, code, why) -> None:
    """They were corrected first, and named a module that is not there."""
    shop = Path(code.worktree, "shop")
    if why == "a package has the name":
        write(code.worktree, {"shop/entities/__init__.py": ""})
    before = shop.stat().st_mode
    shop.chmod(0o555 if why == "the folder is locked" else before)
    body = {"action": "rename", "path": "shop/models.py", "to": "shop/entities.py", "imports": True}
    try:
        assert api.post(f"/api/tasks/{code.pk}/files/", body, format="json").status_code == 409
    finally:
        shop.chmod(before)
    assert read(code, "shop/views.py") == VIEWS and read(code, "shop/models.py") == MODELS


def test_a_file_the_disk_does_not_move_is_said(api, code) -> None:
    shop = Path(code.worktree, "shop")
    before = shop.stat().st_mode
    shop.chmod(0o555)
    try:
        body = {"action": "rename", "path": "shop/other.py", "to": "shop/new/other.py"}
        answer = api.post(f"/api/tasks/{code.pk}/files/", body, format="json")
    finally:
        shop.chmod(before)
    detail = "You may not change this folder: check its permissions, then try again."
    assert (answer.status_code, answer.json()) == (409, {"detail": detail})


def test_undo_takes_a_renamed_file_back_with_its_imports(api, code, do) -> None:
    body = {"action": "rename", "path": "shop/models.py", "to": "shop/entities.py", "imports": True}
    api.post(f"/api/tasks/{code.pk}/files/", body, format="json")
    do(action="undo")
    assert read(code, "shop/models.py") == MODELS and read(code, "shop/views.py") == VIEWS


def test_undo_after_a_file_nobody_imports_was_renamed(api, code, do, at) -> None:
    """That rename has no imports to take back: what is undone is the refactoring before it."""

    def move(path: str, to: str) -> None:
        body = {"action": "rename", "path": path, "to": to, "imports": True}
        assert api.post(f"/api/tasks/{code.pk}/files/", body, format="json").status_code == 200

    do(**sure(do(action="rename", name="dear", **at("shop/models.py", "cheap(ticket"))))
    changed = read(code, "shop/models.py")
    assert changed != MODELS
    move("shop/views.py", "shop/pages.py")
    assert "changed afterwards" in do(409, action="undo")["detail"]
    assert read(code, "shop/models.py") == changed
    move("shop/pages.py", "shop/views.py")
    move("shop/other.py", "shop/spare.py")
    do(action="undo")
    assert read(code, "shop/models.py") == MODELS and read(code, "shop/views.py") == VIEWS
    assert Path(code.worktree, "shop/spare.py").exists()


def test_renaming_a_module_from_the_code_renames_its_file(code, do, at) -> None:
    """Imports that name a file which is not there stop the program."""
    old, new = (Path(code.worktree, "shop", name) for name in ("models.py", "entities.py"))
    found = do(action="rename", name="entities", **at("shop/views.py", "models import"))
    assert any("shop/entities.py" in note for note in found["notes"])
    assert old.exists() and not new.exists()
    do(**sure(found))
    assert new.read_text() == MODELS and not old.exists()
    assert "from shop.entities import Ticket, cheap" in read(code, "shop/views.py")
    assert do(action="undo")["count"] == len({edit["path"] for edit in sure(found)["edits"]})
    assert old.read_text() == MODELS and not new.exists()
    assert read(code, "shop/views.py") == VIEWS


def test_renaming_a_package_from_the_code_renames_its_folder(code, do, at) -> None:
    write(code.worktree, {"shop/__init__.py": "", "shop/views.py": VIEWS})
    root = Path(code.worktree)
    found = do(action="rename", name="store", **at("shop/views.py", "shop.models"))
    do(**sure(found))
    assert (root / "store/models.py").read_text() == MODELS and not (root / "shop").exists()
    assert "from store.models import" in read(code, "store/views.py")
    do(action="undo")
    assert (root / "shop/models.py").read_text() == MODELS and not (root / "store").exists()
    assert read(code, "shop/views.py") == VIEWS


def test_a_module_rename_that_cannot_be_done_writes_nothing(code, do, at) -> None:
    found = do(action="rename", name="entities", **at("shop/views.py", "models import"))
    write(code.worktree, {"shop/entities.py": "OTHER = 1\n"})
    do(409, action="apply", edits=found["edits"], stamps=found["stamps"])
    assert read(code, "shop/views.py") == VIEWS and read(code, "shop/entities.py") == "OTHER = 1\n"
    assert Path(code.worktree, "shop/models.py").read_text() == MODELS


def test_undo_does_not_write_over_a_file_that_took_the_old_name(code, do, at) -> None:
    found = do(action="rename", name="entities", **at("shop/views.py", "models import"))
    do(action="apply", edits=found["edits"], stamps=found["stamps"])
    write(code.worktree, {"shop/models.py": "OTHER = 1\n"})
    do(409, action="undo")
    assert read(code, "shop/entities.py") == MODELS
    assert read(code, "shop/models.py") == "OTHER = 1\n"


def test_renaming_the_alias_of_a_module_leaves_its_file(code, do, at) -> None:
    views = "from shop import services as shop_services\n\nshop_services.pay()\n"
    write(code.worktree, {"shop/services.py": "def pay():\n    pass\n", "shop/views.py": views})
    found = do(action="rename", name="billing", **at("shop/views.py", "shop_services.pay"))
    assert not found["notes"]
    do(action="apply", edits=found["edits"], stamps=found["stamps"])
    assert read(code, "shop/views.py") == views.replace("shop_services", "billing")
    assert Path(code.worktree, "shop/services.py").exists()
    assert not Path(code.worktree, "shop/billing.py").exists()


@pytest.mark.parametrize(
    ("there", "word", "place", "new"),
    [
        ("store/keep.py", "package", "shop.models", "store"),
        ("store.py", "package", "shop.models", "store"),
        ("shop/entities/__init__.py", "module", "models import", "entities"),
        ("shop/entities/part.py", "module", "models import", "entities"),
    ],
)
def test_a_rename_onto_a_name_already_taken_writes_nothing(
    code, do, at, there, word, place, new
) -> None:
    write(code.worktree, {there: ""})
    found = do(action="rename", name=new, **at("shop/views.py", place))
    do(409, action="apply", edits=found["edits"], stamps=found["stamps"])
    assert read(code, "shop/views.py") == VIEWS and read(code, "shop/models.py") == MODELS


def test_renaming_a_folder_without_init_renames_it_too(code, do, at) -> None:
    root = Path(code.worktree)
    (root / "shop/__init__.py").unlink()
    found = do(action="rename", name="store", **at("shop/views.py", "shop.models"))
    do(**sure(found))
    assert (root / "store/models.py").read_text() == MODELS and not (root / "shop").exists()
    assert "from store.models import" in read(code, "store/views.py")


@pytest.mark.parametrize(("locked", "mode"), [("shop", 0o555), ("shop/views.py", 0o444)])
def test_what_the_disk_refuses_leaves_a_rename_not_started(code, do, at, locked, mode) -> None:
    """Half of it would leave imports and files that no longer agree."""
    found = do(action="rename", name="entities", **at("shop/views.py", "models import"))
    path = Path(code.worktree, locked)
    before = path.stat().st_mode
    path.chmod(mode)
    try:
        do(409, action="apply", edits=found["edits"], stamps=found["stamps"])
    finally:
        path.chmod(before)
    assert read(code, "shop/views.py") == VIEWS and read(code, "shop/models.py") == MODELS
    assert not Path(code.worktree, "shop/entities.py").exists()


def test_an_undo_the_disk_refuses_takes_nothing_back(code, do, at) -> None:
    found = do(action="rename", name="entities", **at("shop/views.py", "models import"))
    do(action="apply", edits=found["edits"], stamps=found["stamps"])
    views = Path(code.worktree, "shop/views.py")
    views.chmod(0o444)
    try:
        do(409, action="undo")
    finally:
        views.chmod(0o644)
    assert Path(code.worktree, "shop/entities.py").exists()
    assert not Path(code.worktree, "shop/models.py").exists()


def test_a_module_that_git_ignores_keeps_its_file(code, do, at) -> None:
    """A library installed in the project: its next installation would bring the old name back."""
    views = "from vendor import prices\n\nprices.first()\n"
    write(
        code.worktree,
        {
            ".gitignore": "vendor/\n",
            "vendor/__init__.py": "",
            "vendor/prices.py": "def first():\n    pass\n",
            "shop/views.py": views,
        },
    )
    found = do(action="rename", name="costs", **at("shop/views.py", "prices\n"))
    assert not found["notes"] and not any(key.startswith("move:") for key in found["stamps"])


@pytest.mark.parametrize(
    ("path", "line", "word", "new"),
    [
        ("shop/views.py", "from .models import Ticket\n", "models import", "shop/entities.py"),
        ("tools/run.py", "import helper\n", "helper", "tools/entities.py"),
    ],
    ids=["dot", "beside"],
)
def test_the_module_is_found_from_where_it_is_imported(code, do, at, path, line, word, new) -> None:
    write(code.worktree, {"tools/helper.py": "", path: line})
    do(**sure(do(action="rename", name="entities", **at(path, word))))
    assert Path(code.worktree, new).exists()
    assert "entities" in read(code, path)


def test_what_rope_cannot_follow_is_not_called_bad_code(code, do, at) -> None:
    """It loses itself on a folder without __init__.py that is named with a dot."""
    line = "from .parts.wheel import turn\n"
    write(code.worktree, {"shop/parts/wheel.py": "", "shop/views.py": line})
    said = do(409, action="rename", name="bits", **at("shop/views.py", "parts.wheel"))["detail"]
    assert said.startswith("Banco cannot follow this code")


def test_a_module_that_is_missing_is_not_looked_for_elsewhere(code, do, at) -> None:
    """`.tools` is a folder of shop which is not there, not the one of the project."""
    write(code.worktree, {"tools/run.py": "", "shop/views.py": "from .tools import run\n"})
    assert not do(action="rename", name="kit", **at("shop/views.py", "tools import"))["notes"]


def test_renaming_a_variable_that_holds_a_module_leaves_its_file(code, do, at) -> None:
    views = "import shop.models\n\n\ndef first():\n    models = shop.models\n    return models\n"
    write(code.worktree, {"shop/views.py": views})
    found = do(action="rename", name="entities", **at("shop/views.py", "models = shop"))
    assert not found["notes"]
    do(**sure(found))
    assert Path(code.worktree, "shop/models.py").exists()
    assert not Path(code.worktree, "shop/entities.py").exists()
    assert read(code, "shop/views.py").startswith("import shop.models\n")
    assert "entities = shop.models\n    return entities" in read(code, "shop/views.py")


def test_usages(api, code, at) -> None:
    place = at("shop/models.py", "cheap(ticket")
    data = api.get(f"/api/tasks/{code.pk}/usages/", place).json()
    assert data["word"] == "cheap" and data["exact"]
    assert [(h["path"], h["line"]) for h in data["hits"]] == [
        ("shop/models.py", 10),
        ("shop/views.py", 1),
        ("shop/views.py", 7),
    ]


def test_a_usage_in_a_file_that_is_not_utf_8_is_listed(api, code, at) -> None:
    """jedi finds it: leaving it out, and calling the list exact, said there was none."""
    old = "from shop.models import cheap\n\nlabel = 'perché'\ncheap(1)\n"
    Path(code.worktree, "shop/old.py").write_bytes(old.encode("latin-1"))
    data = api.get(f"/api/tasks/{code.pk}/usages/", at("shop/models.py", "cheap(ticket")).json()
    assert data["exact"]
    assert [(h["line"], h["text"]) for h in data["hits"] if h["path"] == "shop/old.py"] == [
        (1, "from shop.models import cheap"),
        (4, "cheap(1)"),
    ]


def test_windows_line_endings_and_wide_characters_survive(code, do, at) -> None:
    text = 'icon = "🎫"; value = 1\r\nprint(value)\r\n'
    write(code.worktree, {"shop/other.py": ""})
    with open(f"{code.worktree}/shop/other.py", "wb") as file:
        file.write(text.encode())
    place = {"path": "shop/other.py", "line": 1, "column": 13, "end_line": 1, "end_column": 13}
    found = do(action="rename", name="amount", **place)
    sure = [e for e in found["edits"] if e["sure"]]
    do(action="apply", edits=sure, stamps=found["stamps"])
    with open(f"{code.worktree}/shop/other.py", "rb") as file:
        assert file.read().decode() == text.replace("value", "amount")


def test_java_rename_is_text_only(code, do, at) -> None:
    write(code.worktree, {"A.java": "class A { int total; int get() { return total; } }\n"})
    found = do(action="rename", name="sum", **at("A.java", "total"))
    assert [e["sure"] for e in found["edits"] if e["path"] == "A.java"] == [False, False]
    do(409, action="inline", **at("A.java", "total"))


# --- JavaScript and TypeScript ---------------------------------------------------------------
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="Node is not installed")


@pytest.fixture
def web(code, monkeypatch):
    from workbench.services import toolbox

    cached = Path.home() / ".cache" / "banco-tests"
    original = toolbox.folder

    def folder(tool):
        from django.test import override_settings

        with override_settings(BANCO_HOME=cached):
            return original(tool)

    monkeypatch.setattr(toolbox, "folder", folder)
    write(
        code.worktree,
        {
            "web/price.ts": "export function total(days: number) {\n  const base = days * 2;\n"
            "  return base + 1;\n}\nexport const other = 1;\n",
            "web/app.tsx": 'import { total } from "./price";\n\nexport const App = () => '
            '<p title="total">{total(3)}</p>;\n',
            "web/util.ts": "export const unused = 0;\n",
            "node_modules/x/index.ts": "export const total = 1;\n",
        },
    )
    return code


@needs_node
def test_typescript_refactorings(web, do, at) -> None:
    found = do(action="rename", name="price", **at("web/price.ts", "total"))
    assert [(e["path"], e["line"]) for e in found["edits"] if e["sure"]] == [
        ("web/app.tsx", 1),
        ("web/app.tsx", 3),
        ("web/price.ts", 1),
    ]
    sure = [e for e in found["edits"] if e["sure"]]
    do(action="apply", edits=sure, stamps=found["stamps"])
    assert '<p title="total">{price(3)}</p>' in read(web, "web/app.tsx")
    place = at("web/price.ts", "base + 1", 8)
    accept(do, do(action="extract_variable", name="result", **place))
    assert "const result = base + 1;" in read(web, "web/price.ts")
    accept(do, do(action="inline", **at("web/price.ts", "base =")))
    assert "const result = days * 2 + 1;" in read(web, "web/price.ts")
    place = at("web/price.ts", "days * 2", 8)
    accept(do, do(action="extract_function", name="twice", **place))
    assert "function twice(days: number)" in read(web, "web/price.ts")
    accept(do, do(action="move", to="web/util.ts", **at("web/price.ts", "price(")))
    assert "function price" in read(web, "web/util.ts")
    assert './util"' in read(web, "web/app.tsx")


@needs_node
def test_a_typescript_usage_in_a_file_that_is_not_utf_8_is_listed(api, web, at) -> None:
    """One such file refused the whole list, without saying which one."""
    old = 'import { total } from "./price";\n\nconst label = "perché";\ntotal([]);\n'
    Path(web.worktree, "web/old.ts").write_bytes(old.encode("latin-1"))
    answer = api.get(f"/api/tasks/{web.pk}/usages/", at("web/price.ts", "total"))
    assert answer.status_code == 200
    hits = answer.json()["hits"]
    assert [h["line"] for h in hits if h["path"] == "web/old.ts"] == [1, 4]


@needs_node
def test_typescript_usages_and_file_rename(api, web, at) -> None:
    data = api.get(f"/api/tasks/{web.pk}/usages/", at("web/price.ts", "total")).json()
    assert [h["path"] for h in data["hits"]] == ["web/app.tsx", "web/app.tsx", "web/price.ts"]
    body = {"action": "rename", "path": "web/price.ts", "to": "web/lib/cost.ts", "imports": True}
    assert api.post(f"/api/tasks/{web.pk}/files/", body, format="json").status_code == 200
    assert 'from "./lib/cost"' in read(web, "web/app.tsx")


@needs_node
def test_a_typescript_rename_names_the_file_it_cannot_read(web, do, at) -> None:
    old = 'import { total } from "./price";\nconst word = "perché";\ntotal(1);\n'
    Path(web.worktree, "web/old.ts").write_bytes(old.encode("latin-1"))
    found = do(409, action="rename", name="price", **at("web/price.ts", "total"))
    assert found["detail"] == "Cannot read web/old.ts. The file is not UTF-8."


def test_a_file_that_is_not_the_expected_one_is_refused(tmp_path, settings, monkeypatch) -> None:
    from dataclasses import replace

    from workbench.services import toolbox

    def fake(tool, archive):
        archive.write_bytes(b"other")
        if tool.sha256 != "expected":
            raise WorkbenchError("no")

    tool = replace(toolbox.TYPESCRIPT, name="fake")
    monkeypatch.setattr(toolbox, "_download", fake)
    with pytest.raises(WorkbenchError):
        toolbox.folder(tool)
    assert not (settings.BANCO_HOME / "tools" / "fake").exists()


@needs_node
def test_moving_a_link_does_not_rewrite_its_file(web) -> None:
    """A module that moves has its own imports corrected: here the module stays where it is."""
    text = 'import { total } from "./price";\nexport const twice = total(2);\n'
    user = 'import { twice } from "./link";\ntwice;\n'
    write(web.worktree, {"web/real.ts": text, "web/user.ts": user, "lib/x.ts": ""})
    Path(web.worktree, "web/link.ts").symlink_to("real.ts")
    refactoring.move_file(web, "web/link.ts", "lib/link.ts")
    assert read(web, "web/real.ts") == text
    assert Path(web.worktree, "lib/link.ts").is_symlink()
    assert 'from "../lib/link"' in read(web, "web/user.ts")
