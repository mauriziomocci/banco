"""The memory of a Claude conversation outlives what Claude Code cleans up."""

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import wait_for
from tests.test_sessions import settled
from workbench.models import Task
from workbench.services import transcripts
from workbench.services.sessions import manager

SESSION = "11111111-2222-4333-8444-555555555555"
MONTH = 40 * 86400


@pytest.fixture
def folder(claude_home: Path, tmp_path: Path) -> Path:
    """Where Claude Code keeps the sessions of the folder of these tests."""
    key = re.sub("[^a-zA-Z0-9]", "-", str(tmp_path.resolve()))
    path = claude_home / "projects" / key
    (path / SESSION / "tool-results").mkdir(parents=True)
    (path / SESSION / "tool-results" / "long.txt").write_text("a long result")
    (path / f"{SESSION}.jsonl").write_text("one\ntwo\nthree\n")
    return path


def keep(tmp_path: Path) -> None:
    transcripts.keep(7, str(tmp_path), SESSION)


def put_back(tmp_path: Path) -> None:
    transcripts.put_back(7, str(tmp_path), SESSION)


def test_a_session_that_was_cleaned_up_comes_back_whole(tmp_path, folder) -> None:
    keep(tmp_path)
    shutil.rmtree(folder)
    put_back(tmp_path)
    assert (folder / f"{SESSION}.jsonl").read_text() == "one\ntwo\nthree\n"
    assert (folder / SESSION / "tool-results" / "long.txt").read_text() == "a long result"


def test_one_missing_result_comes_back(tmp_path, folder) -> None:
    """Claude Code cleans them up by their own age, while the conversation is still there."""
    keep(tmp_path)
    result = folder / SESSION / "tool-results" / "long.txt"
    result.unlink()
    put_back(tmp_path)
    assert result.read_text() == "a long result"


def test_the_copy_does_not_follow_what_ruins_the_original(tmp_path, folder) -> None:
    keep(tmp_path)
    session = folder / f"{SESSION}.jsonl"
    os.truncate(session, 0)
    keep(tmp_path)
    put_back(tmp_path)
    assert session.read_text() == "one\ntwo\nthree\n"


def test_a_shorter_session_does_not_erase_the_longest_one(tmp_path, folder, home) -> None:
    """Deleted while a turn was writing it, a session is born again with its tail alone."""
    keep(tmp_path)
    session = folder / f"{SESSION}.jsonl"
    for text in ("three\n", "3\n"):
        session.write_text(text)
        keep(tmp_path)
    copy = home / "sessions" / "7" / f"{SESSION}.jsonl"
    assert copy.read_text() == "3\n"
    assert copy.with_name(f"{copy.name}.previous").read_text() == "one\ntwo\nthree\n"
    shutil.rmtree(folder)
    put_back(tmp_path)
    assert sorted(path.name for path in folder.iterdir()) == [SESSION, f"{SESSION}.jsonl"]


def test_a_copy_cut_short_leaves_the_one_before(tmp_path, folder, home, monkeypatch) -> None:
    keep(tmp_path)
    with (folder / f"{SESSION}.jsonl").open("a") as session:
        session.write("four\n")

    def full(source: Path, target: Path) -> None:
        Path(target).write_text("one")
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copyfile", full)
        with pytest.raises(OSError, match="No space"):
            keep(tmp_path)
    kept = home / "sessions" / "7"
    assert (kept / f"{SESSION}.jsonl").read_text() == "one\ntwo\nthree\n"
    keep(tmp_path)
    assert (kept / f"{SESSION}.jsonl").read_text().endswith("four\n")
    assert not list(kept.rglob("*.part"))


def test_an_old_session_in_use_is_not_old(tmp_path, folder) -> None:
    """The clean up goes by the date of each file, and starts with the turn itself."""
    keep(tmp_path)
    files = [path for path in folder.rglob("*") if path.is_file()]
    for path in files:
        os.utime(path, (time.time() - MONTH,) * 2)
    put_back(tmp_path)
    assert all(path.stat().st_mtime > time.time() - 60 for path in files)


def test_only_what_changed_is_copied_again(tmp_path, folder, monkeypatch) -> None:
    keep(tmp_path)
    put_back(tmp_path)
    copied = []
    real = shutil.copyfile
    monkeypatch.setattr(
        shutil, "copyfile", lambda a, b: (copied.append(Path(a).name), real(a, b))[1]
    )
    with (folder / f"{SESSION}.jsonl").open("a") as session:
        session.write("four\n")
    keep(tmp_path)
    assert copied == [f"{SESSION}.jsonl"]


def test_the_copy_is_for_its_owner_only(tmp_path, folder, home) -> None:
    copy = home / "sessions" / "7" / f"{SESSION}.jsonl"
    (folder / f"{SESSION}.jsonl").chmod(0o644)
    keep(tmp_path)
    assert copy.stat().st_mode & 0o077 == 0
    put_back(tmp_path)
    assert copy.stat().st_mode & 0o077 == 0


def test_a_copy_that_stays_is_said(tmp_path, folder, home, caplog) -> None:
    """The guides say that it goes away with its task."""
    keep(tmp_path)
    kept = home / "sessions" / "7"
    kept.chmod(0o500)
    try:
        transcripts.forget(7)
    finally:
        kept.chmod(0o700)
    assert str(kept) in caplog.text
    caplog.clear()
    transcripts.forget(8)
    assert not caplog.text


@pytest.mark.django_db(transaction=True)
class TestTurns:
    def memory(self, log: Path) -> int:
        """How many turns the last start of Claude Code remembered."""
        return json.loads(log.read_text().splitlines()[-1])["remembers"]

    def test_the_next_turn_remembers_after_a_clean_up(self, task, fake_claude, claude_home) -> None:
        manager.send(task, "Fix the bug")
        settled(task)
        shutil.rmtree(claude_home / "projects")
        manager.send(task, "Again")
        settled(task)
        assert self.memory(fake_claude) == 1

    @pytest.mark.parametrize("prompt", ["slow job", "not-logged-in"])
    def test_a_turn_that_ends_badly_is_kept_too(
        self, task, fake_claude, claude_home, prompt
    ) -> None:
        manager.send(task, prompt)
        if prompt == "slow job":
            wait_for(lambda: task.messages.filter(text="Working").exists())
            manager.stop(task.pk)
        settled(task, "idle" if prompt == "slow job" else "failed")
        shutil.rmtree(claude_home / "projects")
        manager.send(task, "Again")
        settled(task)
        assert self.memory(fake_claude) == 1

    def test_a_full_disk_is_said_and_does_not_fail_the_turn(
        self, task, fake_claude, monkeypatch
    ) -> None:
        def full(*_: object) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(transcripts, "keep", full)
        manager.send(task, "Fix the bug")
        settled(task)
        [note] = task.messages.filter(role="system")
        assert note.text == (
            "Banco could not save its copy of this conversation's memory: "
            "[Errno 28] No space left on device"
        )

    def test_a_memory_that_got_shorter_is_said(self, task, fake_claude, home, claude_home) -> None:
        manager.send(task, "Fix the bug " * 50)
        settled(task)
        [session] = claude_home.rglob("*.jsonl")
        session.unlink()
        transcripts.forget(task.pk)
        kept = home / "sessions" / str(task.pk) / session.name
        kept.parent.mkdir(parents=True)
        kept.write_text("x" * 5000)
        session.write_text("the tail\n")
        manager.send(task, "Again")
        settled(task)
        [note] = task.messages.filter(role="system")
        assert note.text == (
            "Claude Code made its file of this conversation shorter: the model may remember less. "
            f"The longer copy is in `{kept}.previous`."
        )

    @pytest.mark.parametrize("resume", [True, False])
    def test_the_start_keeps_every_session_it_can(
        self, make_task, fake_claude, folder, tmp_path, settings, monkeypatch, resume
    ) -> None:
        """Those of before this copy existed, and those of a turn the shutdown cut."""
        settings.BANCO_AUTO_RESUME = resume
        broken = make_task(session_id="broken")
        good = make_task(title="Other", session_id=SESSION)
        Task.objects.filter(pk=good.pk).update(worktree=str(tmp_path))
        real = transcripts.keep

        def keep(task_id: int, *where: str) -> None:
            if task_id == broken.pk:
                raise PermissionError(13, "Permission denied")
            real(task_id, *where)

        monkeypatch.setattr(transcripts, "keep", keep)
        manager.recover()
        kept = settings.BANCO_HOME / "sessions" / str(good.pk) / f"{SESSION}.jsonl"
        wait_for(kept.exists)
        assert "Permission denied" in broken.messages.get().text

    def test_a_copy_that_does_not_come_back_does_not_stop_the_turn(
        self, task, fake_claude, monkeypatch
    ) -> None:
        def refuse(*where: Any) -> None:
            raise PermissionError(13, "Permission denied")

        monkeypatch.setattr(transcripts, "put_back", refuse)
        manager.send(task, "Fix the bug")
        settled(task)

    def test_deleting_a_task_deletes_its_copy(self, api, task, fake_claude, home) -> None:
        manager.send(task, "Fix the bug")
        settled(task)
        assert (home / "sessions" / str(task.pk)).exists()
        assert api.delete(f"/api/tasks/{task.pk}/").status_code == 204
        assert not (home / "sessions" / str(task.pk)).exists()
