#!/usr/bin/env python3
"""Speaks the Agent SDK's stdio protocol like the Claude Code CLI, following a script.

The prompt picks the behaviour, so tests exercise the real SDK without a model.
"""

import json
import os
import re
import sys
import time
from pathlib import Path

LEVELS = ["low", "medium", "high", "xhigh", "max"]
MODELS = [
    {"value": "default", "resolvedModel": "claude-opus-5-6", "supportedEffortLevels": LEVELS},
    {"value": "opus", "resolvedModel": "claude-opus-5-6", "supportedEffortLevels": LEVELS},
    {"value": "old", "resolvedModel": "claude-haiku-4-5-20251001", "displayName": "Haiku"},
    {"value": "odd", "displayName": "Something else", "supportedEffortLevels": ["low"]},
]
SESSION = "11111111-2222-4333-8444-555555555555"
REFUSED = {
    "type": "result",
    "subtype": "error_during_execution",
    "is_error": True,
    "errors": ["No conversation found with session ID: gone"],
    "duration_ms": 1,
    "duration_api_ms": 1,
    "num_turns": 0,
    "total_cost_usd": 0,
    "usage": {},
}
FIXED = """\
from shop.models import Ticket


def validate(ticket: Ticket) -> bool:
    if ticket.used:
        return False
    ticket.used = True
    return True
"""


def emit(**message):
    print(json.dumps({"session_id": SESSION, "uuid": "u", **message}), flush=True)


def assistant(*content, parent=None):
    emit(
        type="assistant",
        parent_tool_use_id=parent,
        message={"role": "assistant", "model": "fake", "content": list(content)},
    )


def result(text, error=False):
    emit(
        type="result",
        subtype="success",
        is_error=error,
        result=text,
        duration_ms=1,
        duration_api_ms=1,
        num_turns=1,
        total_cost_usd=0,
        usage={},
    )


def ask(tool, payload):
    print(
        json.dumps(
            {
                "type": "control_request",
                "request_id": "p1",
                "request": {
                    "subtype": "can_use_tool",
                    "tool_name": tool,
                    "input": payload,
                    "permission_suggestions": [
                        {
                            "type": "addRules",
                            "rules": [{"toolName": tool, "ruleContent": "make *"}],
                            "behavior": "allow",
                            "destination": "localSettings",
                        }
                    ],
                    "tool_use_id": "t9",
                },
            }
        ),
        flush=True,
    )
    for line in sys.stdin:
        message = json.loads(line)
        if message.get("type") == "control_response":
            return message["response"]["response"]
    raise SystemExit


def system(subtype, **fields):
    emit(type="system", subtype=subtype, **fields)


def hook(name, output):
    system("hook_response", hook_name=name, hook_event=name.split(":")[0], output=output)


def session_file():
    folder = re.sub("[^a-zA-Z0-9]", "-", os.getcwd())
    return Path(os.environ["CLAUDE_CONFIG_DIR"], "projects", folder, f"{SESSION}.jsonl")


def remembered():
    return len(session_file().read_text().splitlines()) if session_file().exists() else 0


def turn(prompt):
    session_file().parent.mkdir(parents=True, exist_ok=True)
    with session_file().open("a") as handle:
        handle.write(json.dumps({"type": "user", "content": prompt}) + "\n")
    if "own hooks" in prompt:
        told = {"hookSpecificOutput": {"additionalContext": "Say  first\nwhat broke. " + "x" * 400}}
        hook("SessionStart:startup", json.dumps(told))
        hook("SessionStart:startup", "")
        hook("SessionStart:startup", json.dumps({"systemMessage": "Only for the user"}))
        # A hook may answer anything: what is not a text is not said, and the turn goes on.
        for odd in (None, 7, {"a": "b"}):
            told = {"hookSpecificOutput": {"additionalContext": odd}}
            hook("SessionStart:startup", json.dumps(told))
        hook("SessionStart:startup", None)
        hook("SessionStart:startup", "Plain <b>words</b>\n")
        hook("SessionStart:resume", "Again")
        hook("Stop", "The end")
    system("init", cwd=os.getcwd(), tools=[], model="fake", agents=[], claude_code_version="9.9.9")
    # A handoff in front repeats the old requests: only the new one counts.
    asked = prompt.rsplit("The user now writes:\n\n", 1)[-1]
    if "compact" in asked:
        inside = {"parent_tool_use_id": "agent"} if "inside" in asked else {}
        emit(
            type="system",
            subtype="compact_boundary",
            compact_metadata={"trigger": "auto"},
            **inside,
        )
    if "not-logged-in" in asked:
        result("Not logged in · Please run /login", error=True)
    elif "slow" in asked:
        assistant({"type": "text", "text": "Working"})
        time.sleep(60)
    elif "own tool" in asked:
        answer = ask(
            "mcp__banco__" + asked.split()[-1], json.loads(os.environ["FAKE_CLAUDE_INPUT"])
        )
        assistant({"type": "text", "text": json.dumps(answer)})
        result("ok")
    elif "breaks" in asked:
        result("so \ud83d", error=True)
    elif "half" in asked:
        inside = {"subagent_type": "tester", "description": "so \ud83d", "prompt": "x"}
        assistant({"type": "tool_use", "id": "a1", "name": "Agent", "input": inside})
        run = {"command": "echo so \ud83d"}
        assistant({"type": "tool_use", "id": "b1", "name": "Bash", "input": run})
        ask("Bash", run | {"so \ud83d": 1})
        assistant({"type": "text", "text": "so \ud83d"})
        result("so \ud83d")
    elif "command" in asked:
        answer = ask("Bash", {"command": "make deploy"})
        kept = answer.get("updatedPermissions") or "none"
        assistant({"type": "text", "text": f"Rules to keep: {kept}"})
        result(f"Decision: {answer['behavior']}")
    elif "evaluate" in asked:
        answer = ask("mcp__banco__debug_evaluate", {"expression": "open('x', 'w')\n", "frame": 2})
        assistant({"type": "text", "text": f"Decision: {answer['behavior']}"})
        result("ok")
    elif "question" in asked:
        question = {
            "question": "Which code?",
            "header": "Code",
            "multiSelect": False,
            "options": [{"label": "409"}, {"label": "422"}],
        }
        answer = ask("AskUserQuestion", {"questions": [question]})
        assistant({"type": "text", "text": json.dumps(answer["updatedInput"]["answers"])})
        result("ok")
    else:
        assistant(
            {
                "type": "tool_use",
                "id": "a1",
                "name": "Agent",
                "input": {
                    "subagent_type": "tester",
                    "description": "Reproduce the bug",
                    "prompt": "x",
                },
            }
        )
        system(
            "task_started",
            task_id="k1",
            tool_use_id="a1",
            description="Reproduce",
            task_type="local_agent",
        )
        system(
            "task_progress",
            task_id="k1",
            tool_use_id="a1",
            description="Reproduce",
            last_tool_name="Bash",
            usage={"total_tokens": 1, "tool_uses": 1, "duration_ms": 1},
        )
        system(
            "task_notification",
            task_id="k1",
            tool_use_id="a1",
            status="completed",
            output_file="",
            summary="done",
        )
        path = Path("shop/services.py").resolve()
        assistant(
            {"type": "tool_use", "id": "e1", "name": "Edit", "input": {"file_path": str(path)}}
        )
        path.write_text(FIXED)
        final = (
            "Fixed.\n\n```commit\nfix(shop): reject used tickets\n"
            "CHANGE: Return False when the ticket was already used.\n\n"
            "Co-Authored-By: Claude <x@example.com>\n```"
        )
        assistant({"type": "text", "text": final})
        result(final)


def main():
    arguments = sys.argv[1:]
    if arguments[:1] == ["-v"] or "--version" in arguments:
        print("9.9.9 (Claude Code)")
        return
    if arguments[:2] == ["auth", "status"]:
        print(json.dumps({"loggedIn": True, "subscriptionType": "max"}))
        return
    keys = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")
    if log := os.environ.get("FAKE_CLAUDE_LOG"):
        entry = {
            "args": arguments,
            "cwd": os.getcwd(),
            "remembers": remembered(),
            "env": {key: os.environ[key] for key in keys if key in os.environ},
        }
        with open(log, "a") as handle:
            handle.write(json.dumps(entry) + "\n")
    if "--resume=gone" in arguments:
        print("No conversation found with session ID: gone", file=sys.stderr)
        raise SystemExit(1)
    if "--resume=gone-noisy" in arguments:
        print("These settings entries were skipped: hooks", file=sys.stderr)
        emit(**REFUSED)
        raise SystemExit(1)
    for line in sys.stdin:
        message = json.loads(line)
        if message.get("type") == "control_request":
            if os.environ.get("FAKE_CLAUDE_SILENT"):
                continue
            if os.environ.get("FAKE_CLAUDE_REFUSES"):
                refusal = {
                    "subtype": "error",
                    "request_id": message["request_id"],
                    "error": "not today",
                }
                print(json.dumps({"type": "control_response", "response": refusal}), flush=True)
                continue
            print(
                json.dumps(
                    {
                        "type": "control_response",
                        "response": {
                            "subtype": "success",
                            "request_id": message["request_id"],
                            "response": {"models": MODELS},
                        },
                    }
                ),
                flush=True,
            )
        elif message.get("type") == "user":
            if "--resume=gone-working" in arguments:
                assistant({"type": "text", "text": "Working"})
            if "--resume=gone-late" in arguments or "--resume=gone-working" in arguments:
                emit(**REFUSED)
                continue
            content = message["message"]["content"]
            turn(content if isinstance(content, str) else json.dumps(content))


if __name__ == "__main__":
    main()
