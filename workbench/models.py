"""Persistent state. Anything needed to resume after a shutdown lives here.

The memory of a Claude conversation is a file instead: see `services/transcripts.py`.
"""

from django.conf import settings
from django.db import models


class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Provider(TimeStampedModel):
    """Where the model runs and how it is reached. Keys are kept outside the database."""

    class Kind(models.TextChoices):
        SUBSCRIPTION = "subscription", "Claude subscription"
        ANTHROPIC = "anthropic", "Anthropic API"
        OPENAI = "openai", "OpenAI compatible API or LM Studio"
        ANTHROPIC_COMPATIBLE = "anthropic_compatible", "Anthropic compatible endpoint"

    name = models.CharField(max_length=80, unique=True)
    kind = models.CharField(max_length=24, choices=Kind.choices)
    base_url = models.URLField(blank=True)
    model = models.CharField(max_length=160, blank=True)
    context_tokens = models.PositiveIntegerField(default=32_000)
    is_default = models.BooleanField(default=False)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return self.name

    @property
    def has_levels(self) -> bool:
        """Only Claude says which levels of effort its models accept."""
        return self.kind in {self.Kind.SUBSCRIPTION, self.Kind.ANTHROPIC}

    @property
    def keeps_history(self) -> bool:
        """The memory is in `Task.history`. Claude Code has its own, found by `session_id`."""
        return self.kind == self.Kind.OPENAI


class Project(TimeStampedModel):
    name = models.CharField(max_length=120)
    path = models.CharField(max_length=1024, unique=True)
    base_branch = models.CharField(max_length=255)
    checks = models.JSONField(default=list, blank=True)
    auto_checks = models.BooleanField(default=True)
    instructions = models.TextField(blank=True)
    setup_command = models.TextField(blank=True)
    # "local", "compose:<service>" or "image:<name>"
    interpreter = models.CharField(max_length=300, default="local")
    interpreter_python = models.CharField(max_length=200, default="python", blank=True)
    # Each one has a name, a type ("python" or "shell"), a command and maybe its own interpreter.
    run_configs = models.JSONField(default=list, blank=True)
    debug_attach = models.CharField(max_length=255, blank=True)
    debug_remote_root = models.CharField(max_length=512, default="/app", blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class Database(models.Model):
    """A connection the user added. Its password is in the vault."""

    class Engine(models.TextChoices):
        POSTGRES = "postgres", "PostgreSQL"
        SQLITE = "sqlite", "SQLite"

    project = models.ForeignKey(Project, models.CASCADE, related_name="databases")
    name = models.CharField(max_length=80)
    engine = models.CharField(max_length=16, choices=Engine.choices)
    database = models.CharField(max_length=1024)
    host = models.CharField(max_length=255, blank=True)
    port = models.PositiveIntegerField(default=0)
    user = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class FileVersion(models.Model):
    """A file as it was before a change: the local history."""

    project = models.ForeignKey(Project, models.CASCADE, related_name="versions")
    # The project folder or the worktree of a task: they hold different files.
    root = models.CharField(max_length=1024)
    path = models.CharField(max_length=1024)
    label = models.CharField(max_length=120)
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["project", "root", "path"])]

    def __str__(self) -> str:
        return self.path


class Integration(models.Model):
    """A service outside the machine. Its token is in the vault."""

    class Kind(models.TextChoices):
        JIRA = "jira", "Jira"
        GITLAB = "gitlab", "GitLab"
        RABBITMQ = "rabbitmq", "RabbitMQ"

    # Jira and GitLab serve every project, a RabbitMQ broker belongs to one.
    project = models.ForeignKey(
        Project, models.CASCADE, null=True, blank=True, related_name="integrations"
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    name = models.CharField(max_length=80, blank=True)
    url = models.CharField(max_length=500)
    user = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["kind", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["kind"],
                condition=models.Q(project__isnull=True),
                name="one_shared_integration_per_kind",
            )
        ]

    def __str__(self) -> str:
        return self.name or self.kind


class Task(TimeStampedModel):
    class Status(models.TextChoices):
        IDLE = "idle", "Idle"
        QUEUED = "queued", "Queued"
        WORKING = "working", "Working"
        FAILED = "failed", "Failed"

    class PermissionMode(models.TextChoices):
        ACCEPT_EDITS = "acceptEdits", "Edits files, asks for commands"
        DEFAULT = "default", "Always asks"
        PLAN = "plan", "Plan only, no changes"

    class Effort(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"
        EXTRA = "xhigh", "Extra high"
        MAX = "max", "Maximum"

    class PlanState(models.TextChoices):
        WRITING = "writing", "In preparation"
        DRAFT = "draft", "To approve"
        APPROVED = "approved", "Approved"

    project = models.ForeignKey(Project, models.CASCADE, related_name="tasks")
    provider = models.ForeignKey(Provider, models.PROTECT, related_name="tasks")
    model = models.CharField(max_length=160, blank=True)
    # Empty: the level the model has by itself.
    effort = models.CharField(max_length=8, choices=Effort.choices, blank=True)
    title = models.CharField(max_length=200)
    branch = models.CharField(max_length=255)
    worktree = models.CharField(max_length=1024)
    base_commit = models.CharField(max_length=64)
    # Works in the project folder itself, on its current branch, instead of a worktree.
    in_place = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.IDLE)
    error = models.TextField(blank=True)
    permission_mode = models.CharField(
        max_length=16, choices=PermissionMode.choices, default=PermissionMode.ACCEPT_EDITS
    )
    team = models.JSONField(default=list, blank=True)
    session_id = models.CharField(max_length=64, blank=True)
    history = models.JSONField(default=list, blank=True)
    queue = models.JSONField(default=list, blank=True)
    active_prompt = models.TextField(blank=True)
    commit_message = models.TextField(blank=True)
    commit_sha = models.CharField(max_length=64, blank=True)
    pushed_sha = models.CharField(max_length=64, blank=True)
    # The merge request, once Banco has opened it.
    request_url = models.CharField(max_length=500, blank=True)
    breakpoints = models.JSONField(default=dict, blank=True)
    # The Jira issue it comes from: key, url and summary.
    ticket = models.JSONField(default=dict, blank=True)
    plan = models.TextField(blank=True)
    plan_state = models.CharField(max_length=16, choices=PlanState.choices, blank=True)
    # Tasks with the same group are attempts at the same job.
    group = models.CharField(max_length=32, blank=True, db_index=True)
    # The task whose agent also works here: one change over several repositories.
    lead = models.ForeignKey(
        "self", models.SET_NULL, null=True, blank=True, related_name="companions"
    )
    # The task it came from, and whether the user put it away: the tree of the conversations.
    parent = models.ForeignKey(
        "self", models.SET_NULL, null=True, blank=True, related_name="children"
    )
    archived = models.BooleanField(default=False)
    # The item its agent has begun and not finished: it outlives the turn, a stop and a restart.
    doing = models.ForeignKey(
        "WorkItem", models.SET_NULL, null=True, blank=True, related_name="workers"
    )

    class Meta:
        ordering = ["-in_place", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["project"],
                condition=models.Q(in_place=True),
                name="one_in_place_task_per_project",
            )
        ]

    def __str__(self) -> str:
        return self.title

    @property
    def is_busy(self) -> bool:
        busy = {self.Status.QUEUED, self.Status.WORKING}
        return self.status in busy or bool(self.lead and self.lead.status in busy)


class WorkItem(TimeStampedModel):
    """A card of the board: written by hand, or on top of a line of a `tasks.md`.

    The card of a line holds what the file cannot: the text and its tick are read from there.
    """

    class State(models.TextChoices):
        BACKLOG = "backlog", "Backlog"
        TODO = "todo", "To do"
        DOING = "doing", "In progress"
        BLOCKED = "blocked", "Blocked"
        REVIEW = "review", "To review"
        DONE = "done", "Done"

    class Priority(models.TextChoices):
        HIGH = "P1", "High"
        MEDIUM = "P2", "Medium"
        LOW = "P3", "Low"

    project = models.ForeignKey(Project, models.CASCADE, related_name="work_items")
    # The folder of the epic and the text of the line, never its number: that one is reassigned.
    epic = models.CharField(max_length=300, blank=True)
    key = models.CharField(max_length=500, blank=True)
    # The last number seen, to say which line it was once the line is gone.
    number = models.CharField(max_length=20, blank=True)
    title = models.CharField(max_length=200, blank=True)
    description = models.TextField(blank=True)
    state = models.CharField(max_length=8, choices=State.choices, default=State.BACKLOG)
    priority = models.CharField(max_length=2, choices=Priority.choices, blank=True)
    position = models.PositiveIntegerField(default=0)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+"
    )
    # Of an item by hand, its conversation. Of a line, the copy where the user decided the state.
    task = models.ForeignKey(
        Task, models.SET_NULL, null=True, blank=True, related_name="work_items"
    )

    class Meta:
        ordering = ["position", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    state__in=["backlog", "todo", "doing", "blocked", "review", "done"]
                ),
                name="work_item_in_a_column",
            ),
            models.CheckConstraint(
                condition=models.Q(epic="", key="") & ~models.Q(title="")
                | ~models.Q(epic="")
                & ~models.Q(key="")
                & models.Q(title="", description="", priority="")
                # The other columns of a line are read from the file, never saved.
                & models.Q(state__in=["todo", "doing", "done"]),
                name="work_item_by_hand_or_of_a_line",
            ),
            # Only for lines: items by hand have no epic, and there may be many.
            models.UniqueConstraint(
                fields=["project", "epic", "key"],
                condition=~models.Q(epic=""),
                name="one_card_per_line",
            ),
        ]

    def __str__(self) -> str:
        return self.title or self.key


class WorkComment(models.Model):
    """What people say about an item. Its agent reads it, and never writes here."""

    item = models.ForeignKey(WorkItem, models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, related_name="+"
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return self.body


class Message(models.Model):
    class Role(models.TextChoices):
        USER = "user"
        ASSISTANT = "assistant"
        TOOL = "tool"
        SYSTEM = "system"

    task = models.ForeignKey(Task, models.CASCADE, related_name="messages")
    role = models.CharField(max_length=16, choices=Role.choices)
    author = models.CharField(max_length=120, blank=True)
    text = models.TextField()
    checkpoint = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.role}: {self.text[:40]}"


class AgentRun(TimeStampedModel):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"
        STOPPED = "stopped", "Stopped"

    task = models.ForeignKey(Task, models.CASCADE, related_name="agent_runs")
    call_id = models.CharField(max_length=120)
    sdk_task_id = models.CharField(max_length=120, blank=True)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    activity = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["task", "call_id"], name="unique_agent_call_per_task")
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.status})"


class Approval(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending"
        ALLOWED = "allowed"
        DENIED = "denied"
        EXPIRED = "expired"

    task = models.ForeignKey(Task, models.CASCADE, related_name="approvals")
    tool = models.CharField(max_length=120)
    payload = models.JSONField(default=dict)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.tool} ({self.status})"


class Comment(models.Model):
    class State(models.TextChoices):
        DRAFT = "draft", "To send"
        SENT = "sent", "Sent"
        RESOLVED = "resolved", "Resolved"

    task = models.ForeignKey(Task, models.CASCADE, related_name="comments")
    path = models.CharField(max_length=1024)
    line = models.PositiveIntegerField()
    side = models.CharField(max_length=3, choices=[("new", "new"), ("old", "old")], default="new")
    line_text = models.TextField(blank=True)
    body = models.TextField()
    author = models.CharField(max_length=120, blank=True)
    state = models.CharField(max_length=16, choices=State.choices, default=State.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.path}:{self.line}"


class CheckRun(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "Running"
        PASSED = "passed", "Passed"
        FAILED = "failed", "Failed"

    task = models.ForeignKey(Task, models.CASCADE, related_name="check_runs")
    position = models.PositiveSmallIntegerField(default=0)
    command = models.TextField()
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RUNNING)
    output = models.TextField(blank=True)
    exit_code = models.IntegerField(null=True)
    seconds = models.FloatField(default=0)
    tree = models.CharField(max_length=64, blank=True)

    class Meta:
        ordering = ["position"]

    def __str__(self) -> str:
        return f"{self.command} ({self.status})"


class Evidence(models.Model):
    """Something that really happened while working on a task, recorded by Banco."""

    class Kind(models.TextChoices):
        COMMAND = "command", "Command"
        HTTP = "http", "HTTP request"
        PAGE = "page", "Page"
        DEBUG = "debug", "Debug"
        QUERY = "query", "Query"

    task = models.ForeignKey(Task, models.CASCADE, related_name="evidence")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    title = models.CharField(max_length=200)
    passed = models.BooleanField(null=True)
    text = models.TextField(blank=True)
    image = models.BinaryField(null=True)
    author = models.CharField(max_length=20, default="agent")
    # The state of the code when it was recorded.
    tree = models.CharField(max_length=64)
    # The item the agent had in its hands: the proof of one does not finish another.
    item = models.ForeignKey(
        WorkItem, models.SET_NULL, null=True, blank=True, related_name="evidence"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        verbose_name_plural = "evidence"

    def __str__(self) -> str:
        return self.title
