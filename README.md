# Banco

[Leggi in italiano](README.it.md)

An agent-first workbench for software development. You describe a task, an agent works on an isolated copy of your repository, you review the diff, the checks run on their own, and the commit opens only when everything is in order.

It runs on your machine or on your server, with your Claude subscription, the Anthropic API, LM Studio, or any OpenAI-compatible API. The interface is in Italian: this guide gives each label with its translation.

![A finished task, ready to commit](docs/task.png)

## What you get

- **Isolated tasks.** Each one has its own git worktree, branch and conversation. Your checkout is never touched.
- **Review.** Comment on diff lines and send the comments back to the agent.
- **Checks.** Linters, type checks and tests run after every turn. A failed or outdated check blocks the commit.
- **Agent teams.** Pick subagents per task, including the ones you already have in `~/.claude/agents`.
- **Persistent sessions.** Turns interrupted by a shutdown resume when Banco starts again.
- **Tools.** Editor with module links, Python debugger, Docker and Docker Compose, terminal, light and dark themes.

## Install

You need macOS or Linux, git, and Python 3.12 or later (on a Mac: `brew install python@3.13`). Node is not required.

```sh
git clone https://github.com/mauriziomocci/banco.git
cd banco
./banco
```

The first start installs the dependencies and asks you to create a user. Then open http://localhost:8765.

| Command | What it does |
| --- | --- |
| `./banco` | Starts the server |
| `./banco login` | Connects your Claude subscription, if `claude` is not already signed in on this machine |
| `./banco password USER` | Changes the password |

To update, run `git pull` and start it again.

## Use it

### 1. Add a repository

Press **Aggiungi** (Add) and type the folder of a git repository with at least one commit. Banco detects the checks and the debug command for Python, Django, Node, React and Java. Change them in **Impostazioni progetto** (Project settings).

### 2. Start a task

Press **Nuovo task** (New task) and choose:

- **Cosa va fatto?** What to do, in your words.
- **Chi lavora** and **Modello**: provider and model.
- **Permessi** (Permissions): edit files and ask before commands, always ask, or plan only.
- **Team di subagenti**: the subagents the coordinator can use.

### 3. Follow and answer

The **Task** tab shows the conversation. When the agent wants to run a command you can allow it (**Consenti**), allow it for the whole turn, or refuse (**Nega**) and say what to do instead. A message sent while it works waits for the end of the turn.

### 4. Review the diff

In **Diff**, select a line to comment on it, then send your comments to the agent. Mark each one as resolved (**Segna risolto**) when you are happy with the answer.

![Commenting on the diff](docs/diff.png)

### 5. Check and commit

**Verifiche** (Checks) shows every result. On a failure, **Passa l'errore all'agente** hands the output to the agent. When the checks pass and no comment is open, edit the commit message and press **Approva e committa** (Approve and commit). You can then undo the commit or push the branch.

### Code and debugger

In **Codice e debug**, click the margin or press F9 to set a breakpoint, then **Avvia debug** (Start debugging). Cmd/Ctrl + click or F12 goes to the definition, Cmd/Ctrl + S saves. Below the editor you find the modules this file uses and the ones that use it.

![The debugger stopped on a breakpoint](docs/debug.png)

The debugger is for Python: it starts a command, or attaches to `debugpy` in a container. Run Node and Java from the terminal and the checks.

### Docker and terminal

**Esegui** (Run) starts Docker Compose services or a Dockerfile from the task's worktree, with state, ports and logs. **Terminale** opens a shell in the same folder, which stays alive when you close the tab.

![Docker Compose services](docs/docker.png)

## Models

Manage them in **Modelli** (Models). Each task can use a different one.

| Type | Engine | Notes |
| --- | --- | --- |
| Claude subscription | Claude Code | Uses this machine's login and your plan's limits |
| Anthropic API | Claude Code | Console key, pay as you go |
| LM Studio or OpenAI-compatible API | Banco | LM Studio, Ollama, OpenAI, OpenRouter and similar |
| Claude Code on another endpoint | Claude Code | Anthropic does not support non-Claude models |

**LM Studio:** start its local server, load a model that supports tool use with at least 32,000 tokens of context, then open Modelli, LM Studio, and pick the model.

Banco's own engine has tools for files, search, commands and subagents. MCP servers and skills are available only with Claude Code, which also uses your `CLAUDE.md` files and permission settings.

Banco ignores `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_BASE_URL` from your shell, so a subscription never turns into pay-as-you-go by accident. Keys are stored in `~/.banco/keys.json`, readable only by you.

## Run it on a server

To keep sessions working while your computer is off, install Banco on a machine that stays on, either with `./banco` or with Docker:

```sh
cp .env.example .env      # set user, password and projects folder
docker compose up -d --build
```

- **Subscription:** run `claude setup-token` on your computer and put the result in `CLAUDE_CODE_OAUTH_TOKEN`.
- **Projects** appear under `/projects` and must be writable by uid 1000.
- **LM Studio on the same server:** use `http://host.docker.internal:1234/v1`.
- **Docker tab:** it does not work inside this container, because it would need the Docker socket, which amounts to root access. Use `./banco` if you need it.

> **Banco gives access to a shell. Never expose it directly to the internet.** The port listens only locally: reach it with `ssh -L 8765:localhost:8765 server`, a VPN, or an HTTPS proxy.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `BANCO_HOME` | `~/.banco` | Database, keys and worktrees |
| `BANCO_HOST`, `BANCO_PORT` | `127.0.0.1`, `8765` | Listening address |
| `BANCO_MAX_SESSIONS` | `4` | Parallel sessions, about 1 GB each |
| `BANCO_AUTO_RESUME` | `true` | Resume interrupted turns |
| `BANCO_IDE_COMMAND` | `open -a PyCharm` on a Mac | Command behind "Apri nell'IDE" (Open in the IDE) |
| `BANCO_CLAUDE_CLI` | the bundled one | Another Claude Code CLI |
| `BANCO_CHECK_TIMEOUT` | `900` | Seconds allowed for each check |

New worktrees receive the project's `.env` and `node_modules`, and commands use its `.venv`. For anything else, set a preparation command in the project settings.

## Status

Version 1.0 is new. The automated tests cover Linux with scripted models, a real debugger and real containers. macOS, live models and the Docker image still need testing in the field.

## Development

```sh
.venv/bin/pip install pytest pytest-django pytest-asyncio ruff
.venv/bin/pytest && .venv/bin/ruff check .
cd frontend && npm ci && npm run build
```

One ASGI process: Django and DRF for the API, a WebSocket for events, and a background event loop for whatever outlives a request. The rules live in `workbench/services/`. Agent engines live in `workbench/services/engines/`, behind the `Engine` interface. The built interface is committed in `workbench/web`, so rebuild it when you change `frontend`.
