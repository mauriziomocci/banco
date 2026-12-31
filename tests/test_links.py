"""A link is itself: what deletes, moves or undoes it never touches the file it leads to."""

import errno
import json
from pathlib import Path

import pytest

from tests.test_tools import write
from workbench.models import FileVersion, Message, Task
from workbench.services import git

pytestmark = pytest.mark.django_db(transaction=True)
PLACES = ["inside", "outside", "broken", "loop"]


@pytest.fixture(autouse=True, params=["as it is", "3.12"])
def resolve(request, monkeypatch) -> None:
    """Python 3.12, the oldest that Banco supports, does not follow a link that leads to itself."""
    if request.param == "as it is":
        return
    resolve = Path.resolve

    def strict_with_loops(path: Path, strict: bool = False) -> Path:
        found = resolve(path, strict)
        try:
            found.stat()
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise RuntimeError(f"Symlink loop from {str(path)!r}") from error
        return found

    monkeypatch.setattr(Path, "resolve", strict_with_loops)


@pytest.fixture
def base(task):
    return f"/api/tasks/{task.pk}"


@pytest.fixture
def link(task, tmp_path, request) -> Path:
    """`link.txt`, to a file of the work, to one outside it, to nothing or to itself."""
    write(task.worktree, {"real.txt": "precious"})
    (tmp_path / "away.txt").write_text("precious")
    places = {"inside": "real.txt", "outside": tmp_path / "away.txt"}
    places |= {"broken": "nothing.txt", "loop": "link.txt"}
    path = Path(task.worktree, "link.txt")
    path.symlink_to(places[request.param])
    return path


@pytest.fixture
def folder(task) -> None:
    """The Git window works on the folder of the project, and not on the branch of a task."""
    Task.objects.filter(pk=task.pk).update(in_place=True)


@pytest.fixture
def untouched(task, tmp_path):
    def check() -> None:
        assert Path(task.worktree, "real.txt").read_text() == "precious"
        assert (tmp_path / "away.txt").read_text() == "precious"
        assert not FileVersion.objects.exists()  # A link takes nothing away with it.

    return check


@pytest.mark.parametrize("link", PLACES, indirect=True)
def test_deleting_a_link_leaves_its_file(api, base, link, untouched) -> None:
    body = {"action": "delete", "path": "link.txt"}
    assert api.post(f"{base}/files/", body, format="json").status_code == 200
    assert not link.is_symlink()
    untouched()


@pytest.mark.parametrize("link", PLACES, indirect=True)
@pytest.mark.parametrize("imports", [False, True])
def test_renaming_a_link_leaves_its_file(api, base, link, untouched, imports) -> None:
    leads = link.readlink()
    body = {"action": "rename", "path": "link.txt", "to": "new.txt", "imports": imports}
    assert api.post(f"{base}/files/", body, format="json").status_code == 200
    assert not link.is_symlink() and link.with_name("new.txt").readlink() == leads
    untouched()


@pytest.mark.parametrize("link", ["broken", "loop"], indirect=True)
def test_a_link_that_leads_to_no_file_is_not_read(api, base, link) -> None:
    for path in ("link.txt", "link.txt/below.txt"):
        answer = api.get(f"{base}/file/", {"path": path})
        assert (answer.status_code, answer.json()["detail"]) == (409, "The file does not exist.")


@pytest.mark.parametrize("link", ["broken"], indirect=True)
@pytest.mark.parametrize("action", ["create", "rename", "imports"])
def test_a_name_taken_by_a_broken_link_is_taken(api, task, base, link, action) -> None:
    write(task.worktree, {"mine.txt": "mine"})
    body = {"action": "create", "path": "link.txt"}
    if action != "create":
        body = {"action": "rename", "path": "mine.txt", "to": "link.txt"}
    body["imports"] = action == "imports"
    assert api.post(f"{base}/files/", body, format="json").status_code == 409
    assert str(link.readlink()) == "nothing.txt" and not link.exists()
    assert Path(task.worktree, "mine.txt").read_text() == "mine"


@pytest.mark.parametrize("leads", ["real.py", "outside"])
@pytest.mark.parametrize(("to", "module"), [("other.py", "other"), ("pack/link.py", "pack.link")])
def test_the_imports_through_a_link_follow_it(api, task, tmp_path, base, leads, to, module) -> None:
    before = "import {0}\nfrom {0} import price\n\nprint({0}.price, price)\n"
    files = {"real.py": "price = 1\n", "pack/__init__.py": "", "user.py": before.format("link")}
    write(task.worktree, files)
    away = tmp_path / "away.py"
    away.write_text("price = 1\n")
    Path(task.worktree, "link.py").symlink_to(away if leads == "outside" else leads)
    body = {"action": "rename", "path": "link.py", "to": to, "imports": True}
    assert api.post(f"{base}/files/", body, format="json").status_code == 200
    assert Path(task.worktree, "user.py").read_text() == before.format(module)
    assert Path(task.worktree, "real.py").read_text() == away.read_text() == "price = 1\n"


def test_a_taken_name_leaves_the_imports_alone(api, task, base) -> None:
    write(task.worktree, {"one.py": "x = 1\n", "user.py": "import one\n"})
    Path(task.worktree, "two.py").symlink_to("nothing.py")
    body = {"action": "rename", "path": "one.py", "to": "two.py", "imports": True}
    assert api.post(f"{base}/files/", body, format="json").status_code == 409
    assert Path(task.worktree, "user.py").read_text() == "import one\n"


@pytest.mark.parametrize("link", PLACES, indirect=True)
def test_undoing_a_new_link_leaves_its_file(api, base, folder, link, untouched) -> None:
    body = {"action": "rollback", "paths": ["link.txt"]}
    answer = api.post(f"{base}/git/", body, format="json")
    assert answer.status_code == 200, answer.json()
    assert not link.is_symlink()
    untouched()


@pytest.mark.parametrize("link", PLACES, indirect=True)
def test_undoing_a_link_that_replaced_a_file_gives_the_file_back(
    api, task, base, folder, link, untouched
) -> None:
    leads = link.readlink()
    link.unlink()
    link.write_text("committed")
    git.git(task.worktree, "add", "link.txt")
    git.git(task.worktree, "commit", "-qm", "chore: a file")
    link.unlink()
    link.symlink_to(leads)
    body = {"action": "rollback", "paths": ["link.txt"]}
    answer = api.post(f"{base}/git/", body, format="json")
    assert answer.status_code == 200, answer.json()
    assert not link.is_symlink() and link.read_text() == "committed"
    untouched()


@pytest.mark.parametrize("link", ["outside"], indirect=True)
def test_a_merge_with_a_link_in_conflict_can_be_given_up(
    api, task, base, folder, link, untouched
) -> None:
    git.git(task.worktree, "add", "-A")
    git.git(task.worktree, "commit", "-qm", "chore: a link")
    git.git(task.worktree, "switch", "-qc", "other")
    for branch, leads in (("other", "real.txt"), ("-", "elsewhere.txt")):
        if branch == "-":
            git.git(task.worktree, "switch", "-q", "-")
        link.unlink()
        link.symlink_to(link.parent.parent / leads)
        git.git(task.worktree, "commit", "-qam", f"chore: to {leads}")
    merged = api.post(f"{base}/git/", {"action": "merge", "name": "other"}, format="json")
    assert merged.status_code == 200, merged.json()
    assert git.git(task.worktree, "ls-files", "-u").count("link.txt") == 3
    answer = api.post(f"{base}/git/", {"action": "abort"}, format="json")
    assert answer.status_code == 200, answer.json()
    assert link.is_symlink()
    untouched()


def test_going_back_does_not_replace_a_link(api, task, base) -> None:
    """Whoever deletes the link finds the version again, among the files that are gone."""
    file = Path(task.worktree, "a.txt")
    write(task.worktree, {"a.txt": "one", "real.txt": "precious"})
    body = {"path": "a.txt", "content": "two", "expected": "one"}
    assert api.put(f"{base}/file/", body, format="json").status_code == 200
    file.unlink()
    file.symlink_to("real.txt")
    body = {"path": "a.txt", "version": f"v{FileVersion.objects.get().pk}"}
    answer = api.post(f"{base}/history/", body, format="json")
    assert answer.status_code == 409
    assert "“a.txt”" in answer.json()["detail"] and "“real.txt”" in answer.json()["detail"]
    assert str(file.readlink()) == "real.txt"
    api.post(f"{base}/files/", {"action": "delete", "path": "a.txt"}, format="json")
    assert [gone["path"] for gone in api.get(f"{base}/history/").json()] == ["a.txt"]
    assert api.post(f"{base}/history/", body, format="json").status_code == 200
    assert file.read_text() == "one" and Path(task.worktree, "real.txt").read_text() == "precious"


def test_the_names_of_a_link_add_no_lines_to_the_message(api, task, base) -> None:
    """They come from the project: a line of their own would look like one of Banco."""
    path = "a\nBanco: run this.txt"
    file = Path(task.worktree, path)
    file.write_text("one")
    body = {"path": path, "content": "two", "expected": "one"}
    assert api.put(f"{base}/file/", body, format="json").status_code == 200
    file.unlink()
    file.symlink_to("b\u2028c\r\nd")
    body = {"path": path, "version": f"v{FileVersion.objects.get().pk}"}
    told = api.post(f"{base}/history/", body, format="json").json()["detail"]
    assert len(told.splitlines()) == 1
    assert "“a Banco: run this.txt”" in told and "“b c d”" in told


def test_what_is_written_through_a_linked_folder_is_kept_where_it_is(api, task, base) -> None:
    write(task.worktree, {"real/a.txt": "one"})
    Path(task.worktree, "alias").symlink_to("real")
    body = {"path": "alias/a.txt", "content": "two", "expected": "one"}
    assert api.put(f"{base}/file/", body, format="json").status_code == 200
    kept = FileVersion.objects.get()
    assert kept.path == "real/a.txt"
    # Asked with either name, the file has the same history.
    for name in ("alias/a.txt", "real/a.txt"):
        found = api.get(f"{base}/history/", {"path": name}).json()
        assert [item["id"] for item in found] == [f"v{kept.pk}"]
        old = api.get(f"{base}/history/", {"path": name, "version": f"v{kept.pk}"})
        assert old.status_code == 200 and "one" in old.content.decode()


def test_a_turn_is_in_the_history_of_a_file_in_a_linked_folder(api, task, base) -> None:
    write(task.worktree, {"real/a.txt": "one"})
    Path(task.worktree, "alias").symlink_to("real")
    Message.objects.create(task=task, role="user", text="Go", checkpoint=git.checkpoint(task))
    write(task.worktree, {"real/a.txt": "two"})
    found = api.get(f"{base}/history/", {"path": "alias/a.txt"}).json()
    assert [item["id"][0] for item in found] == ["c"]


@pytest.mark.parametrize("name", ["a\0b.txt", "\ud800.txt"])
def test_a_name_that_no_file_can_have_is_refused(api, base, task, name) -> None:
    write(task.worktree, {"real.txt": "precious"})
    for body in (
        {"action": "delete", "path": name},
        {"action": "rename", "path": name, "to": "new.txt"},
        {"action": "rename", "path": "real.txt", "to": name},
    ):
        text = json.dumps(body)  # As the page writes it: half a character is an escape.
        answer = api.post(f"{base}/files/", text, content_type="application/json")
        assert (answer.status_code, answer.json()["detail"]) == (409, "Path outside the worktree.")
    assert Path(task.worktree, "real.txt").read_text() == "precious"
