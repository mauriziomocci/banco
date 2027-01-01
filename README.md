<h1><img src="assets/banco.svg" alt="" height="40"> Banco</h1>

[Leggi in italiano](README.it.md)

A classic IDE with agents inside. The file tree, editor, debugger, terminal, Docker, Kubernetes and commit window are where a PyCharm user looks for them, with the shortcuts used most (they are listed below). On top of that, each task has an agent working on an isolated copy of the repository.

It runs in the browser, on your computer or on your own server, with a Claude subscription, the Anthropic API, LM Studio or any OpenAI-compatible API. The interface is in English, Italian, French, Spanish and German.

![Editor showing the changes of a task](docs/editor.png)

## Features

- **Editor.** Type straight into the file and it saves itself. Two files can stay side by side, each half with its own tabs (right click on a tab, **Open beside**). Python, TypeScript, Java, HTML, CSS, JSON, YAML, SQL and Markdown have their colours, the same in every language, in a light and a dark theme. Completion, go to definition, search, and diffs you can edit in place.
- **Local or container interpreter.** Run, debug, tests, checks and `manage.py` use the virtualenv, a Docker Compose service or a Docker image.
- **Refactoring.** Rename, extract, inline, move, change signature, with a preview of every change.
- **Debugger.** Python, Node and Java: breakpoints, stepping, variables and expressions. Python inside containers too.
- **Databases.** PostgreSQL, PostGIS and SQLite: structure, data, queries, diagram. Read-only until you say otherwise.
- **Django.** Endpoints with their views, an HTTP client, `manage.py` commands, tests you start from the gutter.
- **Docker and Kubernetes.** Services, logs, a terminal in the containers, pods, and manifests compared before they are applied.
- **Documents.** Preview of Markdown, Mermaid diagrams, PDF, Word, CSV and images, with PDF export.
- **Git.** Work in your own folder, on the branch it is on. Switch branch, fetch, pull, push, merge, rebase, stash, conflicts, history, line authors, partial commits.
- **Terminals.** As many as you need, in tabs that stay alive when you close the window.
- **Isolated tasks.** Each one has its own git worktree, branch and conversation. Your working folder is not touched.
- **Control over the agents' work.** Automatic checks, review by a second model, restore points. A failed or stale check blocks the commit.
- **Spec Kit included.** Specification, clarification, plan, tasks and implementation with [GitHub Spec Kit](https://github.com/github/spec-kit), in every project and with any model.
- **Plan first.** The agent reads the code and proposes a plan: you edit it, comment on it and approve it, and only then does the code change.
- **Evidence.** The agent uses the real debugger, HTTP requests and a browser. What it ran stays next to the diff, marked with the version of the code it refers to.
- **Durable sessions.** Turns interrupted by a shutdown resume when you restart Banco. Claude Code deletes its conversations after a month: Banco keeps a copy of those of its tasks in `~/.banco/sessions` for as long as the task exists, and puts it back when it is missing. The copy holds what the agent has read, and goes away with the task; the original in `~/.claude/projects` stays until Claude Code cleans it up. A broken disk is not covered.

## Install

You need macOS or Linux, git, and Python 3.12 or later (on a Mac: `brew install python@3.13`). Node is not required.

```sh
git clone https://github.com/mauriziomocci/banco.git
cd banco
./banco
```

The first start installs the dependencies. Then open http://localhost:8765 and create your account. After the first account sign-up closes, because whoever has an account sees the same projects and can run commands. To add others start Banco with `BANCO_SIGNUP=1`, again from this machine.

| Command | What it does |
| --- | --- |
| `./banco app` | Creates the Mac app in `~/Applications` (downloads Electron, about 120 MB, the first time only). One click starts Banco and opens its window |
| `./banco open` | Starts the server in the background, if needed, and opens the window. A server older than the code starts again, and its turns resume |
| `./banco stop` | Stops the server and the programs it was running, in containers too. Containers started from their window stay, and so do the services Compose starts as dependencies. Sessions resume at the next start |
| `./banco` | Starts the server |
| `./banco update [FILE]` | Updates Banco, from the remote or from a `.bundle` file |
| `./banco login` | Connects your Claude subscription, if `claude` is not already signed in on this machine |
| `./banco password USER` | Changes the password |

To update: `./banco update`, or `./banco update FILE.bundle` when the new version reaches you as a file. Banco stops, takes the new code, updates dependencies and data, rebuilds the app if you had it and starts again; sessions resume. If a step fails, or you interrupt it, the previous version comes back with its data. The update does not start when Banco's folder has uncommitted changes or is not on the `main` branch. If you change your `PATH` or move the folder, run `./banco app` again.

## How to use it

Banco starts in English. Choose another language when you sign in, or from the gear at the top right: windows, menus and messages change together. The commands of the terminal and the menus of the Mac app are in English only. Names saved in the project, such as a run configuration or a task, stay as they were written. The agent answers in the language you write in. The pictures here still show the Italian interface.

### 1. Add a project

Choose **Add project**, open folders until you reach a git repository with at least one commit, and press **Add**. Banco asks whether you trust the project, because from then on it runs the tools it finds in the folder. It detects checks and run configurations for Python, Django, Node, React and Java.

The project opens on your own folder, like in any IDE: you see and edit the real files, on the current branch, uncommitted changes included.

### Git

The **branch** name at the bottom left opens the list of local and remote branches. From there you switch, create, fetch, pull, push, merge and rebase. A rebase asks first, because it writes your commits again with a new hash. **Stash…**, in the Git menu and under the branches in the Git window, puts your changes aside and opens what is already there: a click on a stash shows its files, the new ones too, before you take it back. In the copy of a task these entries are not in the menu, and a line says where they are. **Merge…** in the Git menu opens the same list, ready to merge into the branch you are on. When it is done Banco names the branch it went into, or says that there was nothing to merge. If the last commit of the task did not arrive, because the agent works on another branch in the copy, it says where that commit is. Banco looks through the 20 newest tasks and the last 500 commits: past them, or if a reading fails, it says only that the branch is there. If a merge, a rebase, a cherry-pick or a revert finds conflicts, a bar lists the files. In the code each conflict shows the two versions, with the name of their branch: **Use this** keeps one, **Use both, one after the other** keeps the two, and undo brings the conflict back. **Resolve with the agent** writes the request in the conversation, where you read it before you send it, and the agent works with the model, the instructions and the skills it always has. A resolved file stays in the bar: a click shows the two versions with what is in the file between them, and **Open the conflict again** brings it back. **Continue** wakes up when nothing is left to resolve, and **Abort** asks first; what you corrected stays in the local history. For an operation made here, the commit message starts from the one git has ready, unless you already wrote one.

- **Commit** (Cmd/Ctrl + K): tick the files, commit, push, or amend the last commit if it was never pushed. In a task, **Push** is there when the repository has a remote and sends the branch the copy is on, or the last one it was on when it is on none, and **Undo commit** until another branch has the commit. After the commit Banco says that the work is in the copy, and **Merge into…** opens the project folder on the window that merges, with the branch of the task chosen: you see where it goes before you click. It waits for checks and comments like the commit does, and leaves its place to the merge request once you push. Cmd/Ctrl + Enter in the message commits. New files start without a tick, also those the agent creates in the project folder: a private file stays out until you say so. During a merge its own files go in anyway, and Banco cannot tell you which of the new ones they are.
- **Git** (Cmd/Ctrl + 9) takes the page. What you have not committed yet is the first row, and opens the commit.
  - The branches are on the left: a click shows the commits of one without moving you there, a double click, or **Switch to…** under the list, moves you, the three dots say what else you can do with it. A remote branch gets its local copy, unless another branch already has that name: then the command stays off, with the reason and **New branch from here** next to it. The changes you have not committed come along; where they would be overwritten, git refuses and nothing moves. When you are on no branch, Banco says how many commits would be left without a name, and offers to make a branch of them before you leave. It reads the folder again right before that: only a commit made in the terminal between that moment and the switch goes unseen. When the branches are more than twelve, a field above them filters by name. On a narrow page the branches are in a menu, with the same command next to it.
  - The arrows go up and down the branches and the commits, and Tab goes past the list. Where the commit takes the place of the list, Enter opens it, and going back finds the row you were on.
  - The history is on the right, searched by message or by hash, and under it the commit with its files, one at a time. A hash needs at least seven characters, and when a commit has it only that commit is shown, not the messages that quote it. The lines next to the commits show where branches leave and come back: the blue ones, with a full dot, are what the branch you are on has, or the one you chose. There is room for twelve: past them a commit has its dot and no line. The titles come first: where the list is narrower than 900 px the author is only in the open commit, and under 600 px there are no lines. With a search, or the history of a file, there are no lines, because some commits are missing. A commit shows its branch and its tags, and counts the other names: open, it says them all. A right click on a commit, or **Actions** next to its hash, opens the same menu: copy the hash, start a branch from there, move to the branch of its label, cherry-pick and revert. A commit whose changes are already here is not brought again: Banco says so and leaves nothing halfway. For a project on GitLab, away from the main branch, **Open merge request…** in the **Git** menu prepares one. The button at the top puts it back under the code. For a single file: right click, **File history**. The [chapter of the manual](docs/manual/git.md) goes step by step.
- **Authors**, above the editor or with a right click on the left margin, shows who wrote each line, with day and time. A click on the author opens the commit under the code; from the keyboard it is **Code > Commit of this line**. The menu of the margin also opens the history of the file and the breakpoint, and wraps long lines.

In your own folder checks warn but do not block the commit. In tasks they do.

![Git history](docs/git.png)

### 2. Open a task

Use a task to let an agent work without touching your folder: it has its own branch and a copy of the files, starting from the last commit of the base branch.

Press **New task** and write what has to be done, or choose **Open without agent** to work by hand. Pick the model, the permissions (edits files and asks for commands, always asks, plan only) and the subagents, including the ones you have in `~/.claude/agents`. A subagent has only the tools that its file declares with `tools` and `disallowedTools`, whatever the model; without them it has all of them. If Banco cannot read those two fields to the end, the subagent has no tools; the agents of your own folder, and those of a project whose settings you accepted, are read by Claude Code itself when it is the one that works, with its own rules. A rule for some commands, such as `Bash(git diff *)`, gives or takes away all commands, and a subagent that has commands can also write files with them. Of Banco's own, `explorer` only reads and `code-reviewer` reads and runs commands.

With **Plan first** the agent changes nothing until you approve. The plan opens on the right: edit it by hand, or select a passage and comment on it.

The conversation is on the right, and its edge can be dragged: a double click gives it back its own width. Without open files it takes the place of the editor. **Expand** does the same with files open, and opening a file moves it back to the side. Its title, above, opens the other conversations of the project; the three dots open the plan, the subagents and Spec Kit in its place. The box where you write says where the agent works, and holds the model, the permissions and the arrow that sends: the button of the model lists the ones of its connection, with their version, and the other connections. **Default model** leaves the choice to the settings of Claude Code. With Claude you also choose the effort, from low to maximum: the higher it is, the longer the model thinks and the more it uses. A model of another connection starts from a handoff of the conversation, which Banco writes: what you asked, what was answered, the plan, the changed files and the checks. The row **Handoff** shows the text it receives, before you send the next message. When the agent wants to run a command you can allow it, allow it for the whole turn, or deny it and say what to do instead. The whole turn means that same command, or changes to that same file, and nothing after the turn. With Claude Code your own settings, skills and hooks are in force: of what a hook tells the model when a conversation starts, one line of at most 200 characters is written at its top. The hooks and the MCP servers written in the project start by themselves too, when a conversation begins: add only projects whose author you trust. The **+** in the box of the text prepares common requests: tests, documentation, diagrams, Docker, Kubernetes. Files are read-only while the agent works. What the agent did between two answers is one grey line that counts what it asked for («Asked for 3 changes, 2 commands»): it opens on the list. The line does not say how it ended. Files named in an answer open in the editor. Pieces of code and the last answer of a turn have a button to copy them, where the browser allows it: on this machine or over https. A page the agent saved as evidence has a small picture that opens the whole one.

**New task**, in the bar at the top, starts a piece of work from any window. **Task** (⌘2) is the tree of the conversations of every project. A task made with **New task from here…** stays under the one it came from. A coloured dot and a word say who works, who waits for you and what is to be reviewed, and **Answer** replies to a request without leaving the open task. The menu of a row renames, archives and brings back. An archived task keeps its files, its branch and its conversation.

### Backlog

The **Backlog** window (Cmd/Ctrl + 7) keeps what is still to be done in a project, in six columns, from “Backlog” to “Done”. **New item** needs one line. A click on a card opens it: there you correct its text, choose its column and its priority, or delete it. To move a card, drag it with the mouse, press Alt and an arrow, or choose from its menu: the three dots, or the right button. The search looks in titles and descriptions. Before you open a folder, the same board is one button away on the page of the project.

### Spec Kit

The **Spec Kit** window (Cmd/Ctrl + 4) leads one step at a time: specify, clarify, plan, tasks, analyze, implement, converge. A step opens when the document it needs exists. Documents go to `specs/` and are committed; the scripts stay out of the repository. A project that already has its own Spec Kit keeps using it.

![The steps of Spec Kit](docs/speckit.png)

### Evidence

The **Evidence** window collects commands, requests, screenshots and debugger stops. Banco ties each one to a version of the code: before the change, current, or outdated. The agents' browser reaches only `localhost` and needs Chrome, Chromium, Edge or Brave. The agent asks before it runs a command, starts the debugger, evaluates an expression in the stopped program, sends a request that may change something or clicks in a page. With Claude Code, an `allow` rule in your settings, or in those of the project, may answer in your place: look at the `.claude` folder of a project that is not yours.

### 3. Write code

Files are on the left: double click to open, right click to create, rename or delete. Click the gutter for a breakpoint, or the arrow next to a test to run it.

| Shortcut | Action |
| --- | --- |
| Shift twice | Go to file |
| Cmd/Ctrl + Shift + F | Search in files |
| Cmd/Ctrl + B, or Cmd/Ctrl + click | Go to definition |
| Alt + Enter | Ask the agent about the selected lines |
| Shift + F10, Shift + F9 | Run, debug |
| F8, F7, Shift + F8, F9 | Step over, step into, step out, resume |
| Cmd/Ctrl + K | Commit |
| Cmd/Ctrl + 9 | Git history |
| Cmd/Ctrl + W | Close the file (in the app) |
| Alt + F12 | Terminal |
| Cmd/Ctrl + Alt + R | `manage.py` commands |
| Cmd/Ctrl + 1, 2, 3, 4, 5 | Project, tasks, conversation, Spec Kit, debug |
| Cmd/Ctrl + 7 | Backlog |

Banco shows the shortcuts as your keyboard has them. In the terminal, outside the Mac, Ctrl with a letter belongs to the shell: Ctrl + K cuts the line there.

The strip on the left has the windows used most; the three dots at its bottom open the others: endpoints, backlog, database, Docker, Kubernetes, evidence. A file changed since the last commit has the letter of git next to its name: M, A or R.

Everything is also in the menus at the top, with its shortcut. **Help** lists them.

Problems are underlined while you type: Ruff and Pyrefly (type checking) for Python, the TypeScript compiler for JavaScript and TypeScript. Hover to find the fix, when there is one. **F2** goes to the next. For the types Banco takes from the Pyrefly configuration at the root of the project only the rules of the check: the preset, the kinds of error, the version of Python and the platform, how the types that are not written are worked out, what to do with functions without types, missing imports and ignored lines. If the Pyrefly of Banco does not know one of them, none counts. The types of Django are in a package of its own, `django-stubs`: when the environment of the project does not have it, Banco says nothing about what comes from Django, instead of taking the field of a model for a mistake. It does not read search paths, excluded files, sub-configurations and programs, nor the configurations of the folders below, and uses the virtual environment of the project: a file of the project must not start programs. For the same reason there are no types when the temporary folder of the system is inside the project.

### Refactoring

Right click in the editor, or use PyCharm's shortcuts. You always see a preview and choose what to change. **Undo last refactoring** takes everything back. Renaming a Python module or package from the code renames its file or folder too.

| Shortcut | Action |
| --- | --- |
| Shift + F6 | Rename |
| Cmd/Ctrl + Alt + V, M | Extract variable, extract function |
| Cmd/Ctrl + Alt + N | Inline |
| F6, Cmd/Ctrl + F6 | Move to another module, change signature (Python only) |
| Alt + F7 | Find usages |
| Ctrl + Alt + O, Cmd/Ctrl + Alt + L | Optimize imports, reformat |

When renaming, the certain occurrences are already ticked. Those in strings, templates and comments, or whose type is unknown, are listed apart for you to choose. For Java and other languages a rename only looks at the text.

**Local history**, in the menu of a file, keeps for 60 days the version before each change made by Banco, even if never committed. A file that git ignores, as `.env`, is kept too when a branch, a merge or a pull brings another with its name: git writes over it without asking. Files over 1.5 MB and links are not kept; what you write through a link is kept under the file it leads to. Deleting, renaming or undoing a link acts on the link, never on the file it leads to, and leaves no version. If a link took the place of a file, Banco does not replace it: delete the link, then go back. A version comes back byte by byte; one from before a turn is written by git, with the line ends that git gives to that file. Deleted files are in the File menu.

### Databases

The **Database** window finds Django's connections by itself, and those to a Compose service go through its published port. You can add others.

- Every connection is read-only until you turn on **Write**. If it looks like production you have to type its name. The permission is for that database: a connection that you edit, or that leads elsewhere, is read-only again.
- What you change stays pending until you press **Save to database**. After 5 minutes it is undone; if you close the window before, the question is there when you open it again. It stays at the top of the window with the whole query; of one longer than 5,000 characters it says how many are missing. When more than one waits, each has its query and its own buttons. If the page is read again while a query that can write still runs, the query is there too: saving waits for its end, discarding stops it. For this reason `BEGIN`, `COMMIT`, `COPY`, `ATTACH` and the like cannot be used here.
- Read-only stops what writes in the database, not the functions that act outside of it, such as `dblink` or `lo_export`. For a production database use a user that can only read.
- Double click a cell to prepare its update query. A value that is not shown exactly as it is, because it is too long, or because in SQLite the screen shows two values in the same way, does not go into one: write that change by hand. In SQLite these are bytes and a text that looks like them; outside a text column, an infinite number and the word `inf`; in a column without a type or of type `blob`, a number with decimals and a text with its digits. This holds also for the rows that have such a value as key. **CSV** runs the whole text again without writing, and saves the last result. **Diagram** draws the tables and their links.
- **To agent** sends the agent only the structure, never the data.

![The Database window](docs/database.png)

### 4. Run and debug, in Docker too

Pick and edit **run configurations** from the menu at the top. Python ones can be debugged. So can commands starting with `node`, `npm`, `npx`, `yarn`, `pnpm`, `java`, `mvn` or `gradle`, but only on this machine. Java needs a JDK 17 or later.

**When something is missing, Banco says it before starting.** If the project has no `.venv` or `venv` and the Python of this machine lacks its packages, a dialog lists them and gives the two ways to go on: the Compose services to choose from, and the commands that create the environment. The copy of a task has only what is committed on the base branch: without the Compose file no service is offered, and Banco says which services of the project folder the copy does not have yet. It reads the packages from `requirements.txt`, a `requirements` folder or `pyproject.toml`, and the version of Python from the `Dockerfile`, `.python-version` or `requires-python`; it does not compare the versions of the packages already installed. The environment belongs to the project folder: when the copy of a task asks for more packages, the commands name the list of the copy, or say what to bring to the folder first. Banco installs nothing by itself. The **Endpoints** and **Database** windows explain it in the same way, and read the project again when you choose where it runs. A configuration of type **Command** starts as you wrote it, with no check.

The project **interpreter** is in **Project settings**: this machine, a service of the Compose file or a Docker image. When no file has the usual name, Banco also recognizes one for this machine, such as `docker-compose.local.yml` or `compose.dev.yaml`; if there are several it names them and chooses none. A configuration can use a different interpreter. With a container:

- the task's code is mounted in `/app`, or in the folder you set;
- the services it depends on, such as the database, start too;
- the debugger needs no change to the image: Banco brings `debugpy`;
- checks run there as well, except `docker`, `kubectl` and `git` commands and those starting with `host:`;
- after changing the Dockerfile, **Start all** in the Docker window rebuilds the images;
- ports are those of the service, so stop the service before debugging it.

![The debugger stopped inside a container](docs/debug.png)

Completion reads the standard library and the packages in the `.venv` (or `venv`) of the project, not those in the container: to have it for your dependencies you also need a local `.venv`.

**Docker** starts the Compose services or the Dockerfile from the task's worktree, with state, ports, logs and a terminal. **Kubernetes** shows pods, deployments and services of the chosen context. You see the differences before applying a manifest, and if the context looks like production you have to type its name.

If you run two Bancos on this machine, each with its own `BANCO_HOME`, a new task has a Docker name nobody else has. A task made before this version may share its name with one of the other Banco: Banco then leaves alone the services started from another folder, and says so.
For such a task, this is not covered:

- the same folder opened by both Bancos, and a container made by a version that did not label it;
- the volumes and images Compose leaves without a container;
- the other Banco when it is not updated yet: it touches the services of this one without asking;
- the other Banco starting its services while `docker compose up` here is downloading images;
- the commands you or an agent write by hand.

For every task, the Database window looks first at the services you started yourself with `docker compose`, whatever their folder.

![Docker Compose services](docs/docker.png)

### 5. Review and commit

**Commit** lists the changed files and opens them with their differences. You can fix them there, comment a line with the **+** in the gutter and send the comments to the agent, or ask another model for a review. `.env` files and keys stay out of what Banco sends to the reviewer, and the conversation says which ones; a model with tools can still open a file of the project by itself. **Restore to before**, on a message, takes the files back to that point.

The commit opens when checks pass and no comment is open. Afterwards you can undo it, push the branch or merge it into the one of the project folder.

### Documents

Markdown and Mermaid are shown next to the source while you type. **Export PDF** uses the browser's print dialog.

![Markdown with a diagram](docs/documents.png)

## Models

Manage them in **Model connections**. Each task can use a different one.

| Type | Engine | Notes |
| --- | --- | --- |
| Claude subscription | Claude Code | Uses this machine's login and your plan's limits |
| Anthropic API | Claude Code | Console key, pay as you go |
| LM Studio or OpenAI-compatible API | Banco | LM Studio, Ollama, OpenAI, OpenRouter and similar |
| Anthropic-compatible API | Claude Code | Anthropic does not support non-Claude models |

**LM Studio:** start its local server, load a model that supports tool use with at least 32,000 tokens of context, then open Modelli, LM Studio, and pick the model.

Banco's own engine has tools for files, search, commands, subagents, debugger, requests and browser. MCP servers and skills are available only with Claude Code, which also uses your `CLAUDE.md` files and permission settings. What Banco itself gives to a model, that is the `CLAUDE.md`, the agents and the Spec Kit steps of a project, has to be inside the project: a link to a file elsewhere is skipped. Claude Code reads those files by itself, together with skills, commands, workflows and the style of the answers, and would follow such links: Banco tells it which ones to leave out, also in the other repositories of the job. This was checked with Claude Code 2.1.358: another version may read other files, or not follow what Banco tells it. A skill or an agent of yours that has the same name as one left out is off in that project too. The conversation names the files that were left out.

A project can bring its own settings for Claude Code: `.claude/settings.json`, `.claude/settings.local.json` and `.mcp.json`. They can run commands and start programs, so Banco shows them to you and uses them only after your yes. Claude Code also reads the `.mcp.json` of the folders above the project, and in a git worktree the local settings of its repository: Banco shows those too. A yes holds for the whole project until one of those files changes, a no for one conversation. After a no the agent still has the first 12,000 characters of `CLAUDE.md` and the agents of the project that are in its team, but not the skills of the project, its MCP servers, `.claude/rules` and `CLAUDE.local.md`, and what those settings forbid to the agent is not forbidden. When one of those files is longer than 1 MB or is not a text, Banco cannot show it to you: the agent does not start until you shorten it, fix it or remove it. The settings cannot change the address of the connection you chose. After a yes their commands and servers run with your rights, like any program you start, and can read what you can read, your login too: say yes only to who you trust. A skill or a command that brings permissions or hooks of its own asks when the agent wants to use it; after your yes it asks nothing more.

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
- **Docker and container interpreters:** they do not work inside this container, because they would need the Docker socket, which amounts to root access. Use `./banco` if you need it.

> **Banco gives access to a shell. Never expose it directly to the internet.** The port listens only locally: reach it with `ssh -L 8765:localhost:8765 server`, a VPN, or an HTTPS proxy. Behind a tunnel or a proxy everybody shares the ten sign-in attempts a minute.
>
> **Cookies do not tell ports apart.** The browser also sends the session of Banco to the other servers open on `localhost`: run only programs you trust there.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `BANCO_HOME` | `~/.banco` | Database, keys and worktrees |
| `BANCO_HOST`, `BANCO_PORT` | `127.0.0.1`, `8765` | Listening address |
| `BANCO_MAX_SESSIONS` | `4` | Parallel sessions, about 1 GB each |
| `BANCO_AUTO_RESUME` | `true` | Resume interrupted turns |
| `BANCO_IDE_COMMAND` | `open -a PyCharm` on a Mac | Command behind **Open in external IDE** |
| `BANCO_CLAUDE_CLI` | the bundled one | Another Claude Code CLI |
| `BANCO_BROWSER` | the installed one | Browser for the agents |
| `BANCO_SIGNUP` | first account only | `1` opens sign-up of other accounts from this machine, `0` closes it altogether |
| `BANCO_CHECK_TIMEOUT` | `900` | Seconds allowed for each check |

New worktrees receive the project's `.env` and `node_modules`, and commands use its `.venv`. An `.env` that is a link to a file outside the project stays a link. If the rule that ignores `.env` is not yet in the branch the worktree starts from, Banco adds it to `.git/info/exclude`, so the task does not commit the file; if that branch has `!.env`, the worktree does not get it. If the project is installed there to be edited (`pip install -e`), a command run in the copy of a task imports the code of the copy, not that of the project folder; a package that the task deleted or renamed is still found in the project folder. With an interpreter in a container nothing changes. For anything else, set a preparation command in the project settings.

## Status

Version 1.0 is new. The automated tests run on Linux and macOS with scripted models, a real debugger, real containers and PostgreSQL. On a Mac the app was tried for real, closed and reopened while an agent was waiting, and so was a turn with Claude: plan, debugger, browser, evidence and the first Spec Kit step. Kubernetes was tested against a simulated `kubectl`. All five languages were tried in the browser, in light and dark theme, but nobody who speaks French, Spanish or German as a first language has read the texts yet. LM Studio, a real cluster and the Docker image of Banco still need testing.

The server already has these, still without a window: Jira, guided releases, migration analysis, Celery and RabbitMQ, map, Markdown to Word, compared attempts, tasks over several repositories.

## Development

```sh
.venv/bin/pip install pytest pytest-django pytest-asyncio ruff
.venv/bin/pytest && .venv/bin/ruff check .
cd frontend && npm ci && npm run build
```

One ASGI process: Django and DRF for the API, a WebSocket for events, and a background event loop for whatever outlives a request. The rules live in `workbench/services/`. Conventions are in `CLAUDE.md`, browser walkthroughs in `e2e/`. Agent engines live in `workbench/services/engines/`, behind the `Engine` interface. The built interface is committed in `workbench/web`, so rebuild it when you change `frontend`. The build also writes the licences of the packages the page depends on, in `workbench/web/licenses.md`.

## Licence

**You can use, change and share Banco for free, also at work: it is under the [Mozilla Public License 2.0](LICENSE).** If you give a changed Banco to others, the files of Banco you changed stay open under the same licence. What you write with Banco is yours, and has nothing to do with this licence.

Copyright 2026 Maurizio Mocci. For every file of Banco:

> This Source Code Form is subject to the terms of the Mozilla Public
> License, v. 2.0. If a copy of the MPL was not distributed with this
> file, You can obtain one at https://mozilla.org/MPL/2.0/.

The parts made by others keep their own licence. Spec Kit, in `workbench/speckit`, is by GitHub, under the [MIT licence](workbench/speckit/LICENSE). The packages the page depends on are in [`workbench/web/licenses.md`](workbench/web/licenses.md), each with its text. The Python packages are installed from their authors, each with its own, and so are the three programs Banco downloads when it needs them: TypeScript, the debugger for Node (js-debug) and Electron. One of the Python packages, the Claude Agent SDK, brings Claude Code along, which is not open source: Anthropic's terms apply to it.
