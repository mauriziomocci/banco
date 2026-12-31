"""Folder picker for adding a project."""

import subprocess

import pytest

pytestmark = pytest.mark.django_db(transaction=True)
URL = "/api/projects/folders/"


def test_browse_lists_repositories_first(api, tmp_path) -> None:
    tmp_path = tmp_path / "code"
    for name in ("alpha", "zeta", ".hidden"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "file.txt").write_text("x")
    subprocess.run(["git", "init", "-q", str(tmp_path / "zeta")], check=True)
    data = api.get(URL, {"path": str(tmp_path)}).json()
    assert [(f["name"], f["repository"]) for f in data["folders"]] == [
        ("zeta", True),
        ("alpha", False),
    ]
    assert data["parent"] == str(tmp_path.parent)
    assert api.get(URL, {"path": f"{tmp_path}/zeta"}).json()["repository"]


def test_added_projects_are_marked(api, task) -> None:
    path = task.project.path
    data = api.get(URL, {"path": path.rsplit("/", 1)[0]}).json()
    assert next(f for f in data["folders"] if f["path"] == path)["added"]


def test_default_is_home_and_bad_paths_are_explained(api, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Documents" / ".git").mkdir(parents=True)
    data = api.get(URL).json()
    assert data["path"] == data["home"] == str(tmp_path)
    assert not data["folders"][0]["repository"]
    assert api.get(URL, {"path": "relative"}).status_code == 409
    assert "cannot be opened" in str(api.get(URL, {"path": "/missing/x"}).json())


@pytest.mark.parametrize(
    "path", ["/tmp/a\0b", "~\0", "~nobody-of-this-name/code"], ids=["null", "home", "user"]
)
def test_a_folder_that_cannot_be_named_is_refused(api, path) -> None:
    answer = api.get(URL, {"path": path})
    assert answer.status_code == 409 and "cannot be opened" in answer.json()["detail"]


def test_browsing_needs_a_login(client) -> None:
    assert client.get(URL).status_code == 403
