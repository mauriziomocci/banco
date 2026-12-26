# Banco

An IDE in the browser (and in Electron) with agents inside. Read `README.md` for what it does.

## Commands

```sh
.venv/bin/pip install pytest pytest-django pytest-asyncio ruff
.venv/bin/pytest -q                    # about 3 minutes
.venv/bin/ruff check . && .venv/bin/ruff format .
.venv/bin/python manage.py makemigrations --check --dry-run
cd frontend && npm ci && npx tsc --noEmit && npm run build
uv pip compile pyproject.toml --universal --python-version 3.12 -o requirements.txt
```

Optional tests: `BANCO_TEST_POSTGRES=host:port:user:password:db` (the map test also needs a `postgis` database), `BANCO_TEST_IMAGE=python:3.13-slim`, `BANCO_TEST_BROWSER=/path/to/chrome`. Browser walkthroughs are in `e2e/`.

## Architecture

- One ASGI process: Django and DRF, one WebSocket `/ws/`, a background event loop (`services/runtime.py`). Request threads call it with `runtime.run`, the loop calls blocking code with `in_thread`. **Never call `runtime.run` from the loop: it deadlocks.**
- Views stay thin. Rules live in `workbench/services/`. Expected failures raise `WorkbenchError` with a message for the user, in Italian.
- Engines are behind `Engine` in `services/engines/`: `claude.py` (Agent SDK), `openai.py` (own loop). Both share the tools in `services/agent_tools.py`.
- A `Task` is a git worktree, or the project folder itself when `in_place`.
- `frontend/src/ide.tsx` holds the layout, one file for each window. State that must survive goes through `useStored`. The build output `workbench/web` is committed.
- `workbench/speckit` is GitHub Spec Kit, unchanged. Its `VERSION` says how it was generated.

## Rules

- Interface in Italian, code and commits in English. Conventional commits followed by a `CHANGE:` line, no AI attribution.
- Every change comes with a test. Fix the cause, never the check.
- Icons, colours and names are Banco's own: PyCharm is the model for behaviour, not for artwork.
- New windows need a menu entry in `menus` (`ide.tsx`), a shortcut if frequent, dark and light theme.

## Security decisions, not to be loosened

- The Claude subscription login is never sent to another endpoint. `ANTHROPIC_*` variables of the shell are dropped at startup.
- Tokens and passwords live in `~/.banco/keys.json` (0600), never leave through the API, and do not follow a connection moved to another host. Requests with a token do not follow redirects.
- Databases are read-only until the user says otherwise, writes wait for a confirmation, production needs its name typed. "All'agente" sends the structure, never the data.
- Kubernetes changes name their context. Only `localhost` is reachable from the agents' browser and HTTP tool.
- Sign-up is open only while Banco serves this machine alone.
- Downloaded tools are checked by sha256.

## Traps already met

- A resumed Claude session keeps its first system prompt: instructions that change between turns go in the message.
- A commit with `CHANGE:` right under the subject has no blank line: `git log %s` joins the two. Use `%B` and split.
- The terminal swallows shortcuts, and Alt+letter types symbols on macOS: read `event.code`.
- An application on macOS kills its process group: the server starts in its own session.
- Headless Chrome behind a proxy ignores `--host-resolver-rules`: keep `--no-proxy-server`.
