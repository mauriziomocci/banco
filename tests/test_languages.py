"""Banco answers in the language of its user, wherever the words are written."""

import ast
import os
import re
import struct
from collections.abc import Iterator
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.utils import translation
from django.utils.translation import gettext as _

from tests.conftest import run, wait_for
from tests.test_sessions import settled
from tests.test_tools import live, write
from workbench.errors import WorkbenchError
from workbench.models import Provider
from workbench.services import history
from workbench.services.git import git
from workbench.services.migrations import RULES
from workbench.services.repository import HINTS
from workbench.services.runtime import in_thread, runtime
from workbench.services.sessions import manager, restore

SOURCE = Path(__file__).resolve().parent.parent / "workbench"
LANGUAGES = ["it", "fr", "es", "de"]
WRITE = {"en": "Enter a message.", "it": "Scrivi un messaggio.", "de": "Schreibe eine Nachricht."}


@pytest.fixture(autouse=True)
def english() -> Iterator[None]:
    """The language belongs to the thread, and a test must not leave its own."""
    with translation.override("en"):
        yield


@pytest.fixture
def window(client, django_user_model):
    client.force_login(django_user_model.objects.create_user("t", password="x"))
    return client


def speak(client, language: str) -> None:
    client.cookies[django_settings.LANGUAGE_COOKIE_NAME] = language


# --- where the language comes from -----------------------------------------------------------
def test_english_until_the_user_chooses(api, task) -> None:
    answer = api.post(f"/api/tasks/{task.pk}/messages/", {"text": " "}, format="json")
    assert answer.json() == {"detail": WRITE["en"]}


def test_the_agents_of_banco_are_described_in_the_language_of_the_user(api, task) -> None:
    """The ones the user wrote stay as they are, also with the words of Banco."""
    folder = Path(task.project.path, ".claude", "agents")
    folder.mkdir(parents=True)
    words = "Reads the codebase and explains how something works."
    (folder / "mine.md").write_text(f"---\nname: mine\ndescription: {words}\n---\nExplain.")
    speak(api, "it")
    found = api.get(f"/api/projects/{task.project_id}/agents/").json()
    told = {item["name"]: item["description"] for item in found}
    assert told["tester"] == "Scrive ed esegue i test, compresi i casi limite e la concorrenza."
    assert told["mine"] == words


@pytest.mark.parametrize("language", ["en", "it", "de"])
def test_a_request_is_answered_in_the_language_of_the_cookie(api, task, language: str) -> None:
    speak(api, language)
    answer = api.post(f"/api/tasks/{task.pk}/messages/", {"text": " "}, format="json")
    assert answer.json() == {"detail": WRITE[language]}


def test_the_loop_speaks_like_who_started_the_work() -> None:
    async def words() -> list[str]:
        return [_("Enter a message."), await in_thread(lambda: _("Enter a message."))()]

    for language, phrase in WRITE.items():
        with translation.override(language):
            assert runtime.run(words()) == [phrase, phrase]


def test_an_error_of_the_engine_is_in_the_language_of_the_user(make_task) -> None:
    """It is raised inside the coroutine, not in a thread of the request."""
    broken = Provider.objects.create(name="Local", kind="openai", model="qwen", base_url="")
    task = make_task(provider=broken)
    with translation.override("it"):
        manager.send(task, "Ciao")
    settled(task, "failed")
    assert task.error.startswith("Manca l'indirizzo dell'API")


def test_a_resumed_turn_keeps_the_language(make_task, fake_claude) -> None:
    task = make_task()
    with translation.override("it"):
        manager.send(task, "Fix the bug")
    settled(task)
    type(task).objects.filter(pk=task.pk).update(status="working", active_prompt="Fix the bug")
    manager.recover()
    wait_for(lambda: task.messages.filter(text__contains="Ripresa automatica").exists())
    settled(task)


@pytest.mark.parametrize("saved", ["", "xx", "../../etc"])
def test_an_unknown_saved_language_is_english(make_task, fake_claude, home, saved: str) -> None:
    (home / "language").write_text(saved)
    task = make_task(status="working", active_prompt="Fix the bug")
    manager.recover()
    wait_for(lambda: task.messages.filter(text__contains="Resumed").exists())
    settled(task)


async def test_the_terminal_explains_a_refusal_in_the_language_of_the_window(
    task, window, monkeypatch
) -> None:
    async def full(*values: object) -> None:
        raise WorkbenchError(_("Too many terminals open: close one."))

    monkeypatch.setattr("workbench.consumers.terminals.open", full)
    socket = live(window)
    socket.scope["cookies"] = {django_settings.LANGUAGE_COOKIE_NAME: "it"}
    assert (await socket.connect())[0]
    await socket.send_json_to({"type": "terminal.open", "task": task.pk, "name": "1"})
    while (event := await socket.receive_json_from(timeout=5))["type"] != "terminal_replay":
        pass
    assert event["data"] == "Troppi terminali aperti: chiudine uno."
    await socket.disconnect()


# --- no behaviour depends on the words ----------------------------------------------------------
def test_the_agent_knows_of_a_restore_made_in_another_language(task, monkeypatch) -> None:
    async def wait(task_id: int) -> None:
        """The turn stays in the queue, to be read."""

    monkeypatch.setattr(manager, "_launch", wait)
    write(task.worktree, {"mine.txt": "keep\n"})
    manager.send(task, "Fix the bug")
    type(task).objects.filter(pk=task.pk).update(status="idle", queue=[], session_id="s1")
    with translation.override("it"):
        restore(task, task.messages.filter(role="user").get())
    with translation.override("de"):
        manager.send(task, "Again")
    task.refresh_from_db()
    job = manager._next_job(task.pk)
    assert job
    assert job.prompt == "Note: I restored the files to an earlier state. Read them again.\n\nAgain"


def test_git_answers_in_english_whatever_the_machine_speaks(repo, monkeypatch) -> None:
    """Banco reads the words of git to explain a refusal."""
    monkeypatch.setenv("LC_ALL", "it_IT.UTF-8")
    monkeypatch.setenv("LANGUAGE", "it")
    run(repo, "git", "config", "alias.speak", "!echo $LC_ALL $LANGUAGE.")
    assert git(str(repo), "speak").strip() == "C.UTF-8 ."


def test_the_history_of_a_file_is_in_the_language_of_who_reads(window, task) -> None:
    write(task.worktree, {"old.txt": "one\n"})
    speak(window, "it")
    body = {"action": "delete", "path": "old.txt"}
    answer = window.post(f"/api/tasks/{task.pk}/files/", body, "application/json")
    assert answer.status_code == 200
    with translation.override("de"):
        assert history.versions(task, "old.txt")[0]["label"] == "Vor: Löschung"


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
@pytest.mark.parametrize(
    "body",
    [
        {"action": "create", "path": "locked/new.py"},
        {"action": "rename", "path": "locked/a.py", "to": "locked/b.py"},
        {"action": "delete", "path": "locked/a.py"},
    ],
    ids=["create", "rename", "delete"],
)
def test_a_folder_closed_to_writing_is_said_in_the_language_of_who_reads(
    window, task, body
) -> None:
    write(task.worktree, {"locked/a.py": "x\n"})
    folder = Path(task.worktree, "locked")
    folder.chmod(0o555)
    try:
        speak(window, "it")
        answer = window.post(f"/api/tasks/{task.pk}/files/", body, "application/json")
    finally:
        folder.chmod(0o755)
    assert answer.status_code == 409
    said = answer.json()["detail"]
    assert "cartella" in said and "denied" not in said


def test_a_language_that_cannot_be_saved_leaves_no_turn_behind(make_task, monkeypatch) -> None:
    def full() -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("workbench.services.language.remember", full)
    task = make_task()
    with pytest.raises(OSError):
        manager.send(task, "Fix the bug")
    task.refresh_from_db()
    assert (task.status, task.queue) == ("idle", [])


# --- every phrase is translated -------------------------------------------------------------------
def sources() -> Iterator[tuple[Path, ast.Module]]:
    for path in sorted(SOURCE.rglob("*.py")):
        if "speckit" not in path.parts and "migrations" not in path.parts:
            yield path, ast.parse(path.read_text())


def called(node: ast.AST) -> str:
    function = getattr(node, "func", None)
    return getattr(function, "id", "") or getattr(function, "attr", "")


SHOWN = {"WorkbenchError", "EngineError", "ValidationError"}
MARKS = {"_", "lazy", "noop"}
FIELDS = {"detail", "error", "why", "fix", "lock", "label", "name"}
# What only an agent reads stays in English.
FOR_AGENTS = ("Only pages on localhost", "Nothing visible matches")


def shown(node: ast.AST) -> list[ast.expr]:
    """The texts that this piece of code puts in front of a person."""
    values = list(node.args) if called(node) in SHOWN else []
    if isinstance(node, ast.Dict):
        keys = [getattr(key, "value", None) for key in node.keys]
        values += [v for k, v in zip(keys, node.values, strict=True) if k in FIELDS]
    return [v for v in values if isinstance(v, ast.JoinedStr | ast.Constant)]


def test_errors_for_people_can_be_translated() -> None:
    """A phrase built with f"" is never found in a catalogue, and nobody says so."""
    problems = []
    for path, tree in sources():
        marked = {id(c) for n in ast.walk(tree) if called(n) in MARKS for c in ast.walk(n)}
        if path.name == "agent_tools.py":
            continue
        for node in ast.walk(tree):
            place = f"{path.relative_to(SOURCE)}:{getattr(node, 'lineno', 0)}"
            if called(node) in MARKS and any(isinstance(a, ast.JoinedStr) for a in node.args):
                problems.append(f"{place} f-string in _()")
            bare = [ast.unparse(v) for v in shown(node) if id(v) not in marked]
            problems += [
                f"{place} {text[:60]}"
                for text in bare
                if " " in text and not text.strip("f\"'").startswith(FOR_AGENTS)
            ]
    assert not problems, "\n".join(problems)


def test_the_history_keeps_its_labels_in_english() -> None:
    """The reader translates them: a label that is already translated stays in that language."""
    labels = [
        node.args[2]
        for __, tree in sources()
        for node in ast.walk(tree)
        if called(node) in {"remember", "remember_itself"}
        and len(node.args) > 2
        and getattr(node.args[2], "id", "") != "label"  # What one passes on to the other.
    ]
    # A label that says more than itself has a name: it is written once, in the same way.
    named = {
        node.targets[0].id
        for __, tree in sources()
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign) and called(node.value) == "noop"
    }
    assert len(labels) > 5
    assert not [x for x in labels if called(x) != "noop" and getattr(x, "attr", "") not in named]


ITALIAN = re.compile(
    r"[àèéìòù«»]|\b(il|gli|della?|che|nel|sul|più|questo|questa|scegli|scrivi"
    r"|modifiche|rinomina|rilascio|servizio|\w+zion[ei])\b",
    re.IGNORECASE,
)


def test_no_italian_is_left_in_the_code() -> None:
    root = SOURCE.parent
    problems = [
        f"{name}: {line.strip()[:80]}"
        for name in ("banco", "desktop/main.js")
        for line in (root / name).read_text().splitlines()
        if ITALIAN.search(line)
    ]
    for path, tree in sources():
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if ITALIAN.search(node.value):
                    problems.append(f"{path.relative_to(SOURCE)}:{node.lineno} {node.value[:60]}")
    assert not problems, "\n".join(problems)


def test_the_rules_of_a_migration_and_the_hints_of_git_speak_every_language() -> None:
    """Constants of a module are read before anybody has chosen a language."""
    texts = [text for __, lock, __, why, fix in RULES for text in (lock, why, fix) if text]
    texts += [hint for __, hint in HINTS]
    english = [str(text) for text in texts]
    with translation.override("it"):
        assert not set(english) & {str(text) for text in texts}


def compiled(language: str) -> dict[str, str]:
    data = (SOURCE / "locale" / language / "LC_MESSAGES" / "django.mo").read_bytes()
    __, __, count, first, second = struct.unpack("<5I", data[:20])

    def text(table: int, index: int) -> str:
        length, start = struct.unpack("<2I", data[table + 8 * index : table + 8 * index + 8])
        return data[start : start + length].decode()

    return {text(first, index): text(second, index) for index in range(count)}


def written() -> set[str]:
    return {
        node.args[0].value
        for __, tree in sources()
        for node in ast.walk(tree)
        if called(node) in MARKS and isinstance(node.args[0], ast.Constant)
    }


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_phrase_of_the_server_has_its_translation(language: str) -> None:
    catalogue, phrases = compiled(language), written()
    assert len(phrases) > 200
    assert phrases - catalogue.keys() == set()
    assert catalogue.keys() - phrases - {""} == set(), "phrases that nobody says any more"
    fields = re.compile(r"\{\w+\}")
    for phrase in phrases:
        translated = catalogue[phrase]
        assert sorted(fields.findall(translated)) == sorted(fields.findall(phrase)), phrase
        assert translated.strip(), phrase


def test_in_german_a_conversation_has_one_name() -> None:
    """Who reads "Gespräch" and then "Unterhaltung" looks for two things."""
    page = (SOURCE.parent / "frontend/src/languages/de.ts").read_text()
    server = (SOURCE / "locale/de/LC_MESSAGES/django.po").read_text()
    assert [line for line in (page + server).splitlines() if "Gespräch" in line] == []


def test_an_anthropic_compatible_address_finds_its_type_by_that_word() -> None:
    """Whoever has one looks for "compatible Anthropic" in the list, before choosing."""
    page = SOURCE.parent / "frontend/src"
    name = re.search(r'anthropic_compatible: \[t\("([^"]+)"\)', (page / "settings.tsx").read_text())
    assert name and "Anthropic-compatible" in name[1]
    for language, word in zip(
        LANGUAGES, ["compatibile", *["compatible"] * 2, "kompatib"], strict=True
    ):
        catalogue = (page / f"languages/{language}.ts").read_text()
        said = re.search(rf'"{re.escape(name[1])}": "([^"]+)"', catalogue)
        assert said and "Anthropic" in said[1] and word in said[1], language
