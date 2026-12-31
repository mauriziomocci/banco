from typing import Any
from uuid import uuid4

from django.db.models import QuerySet
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as lazy
from rest_framework import serializers
from rest_framework.exceptions import NotFound

from workbench.errors import WorkbenchError
from workbench.models import (
    AgentRun,
    Approval,
    CheckRun,
    Comment,
    Message,
    Project,
    Provider,
    Task,
    WorkItem,
)
from workbench.services import checks, git, gitlab, repository, tree, vault
from workbench.services.review import reviews
from workbench.services.sessions import agent_worked


class ProviderSerializer(serializers.ModelSerializer):
    api_key = serializers.CharField(write_only=True, required=False, allow_blank=True)
    has_key = serializers.SerializerMethodField()

    class Meta:
        model = Provider
        fields = [
            "id",
            "name",
            "kind",
            "base_url",
            "model",
            "context_tokens",
            "is_default",
            "api_key",
            "has_key",
        ]

    def get_has_key(self, provider: Provider) -> bool:
        return bool(vault.get(provider.pk))

    def validate(self, data: dict[str, Any]) -> dict[str, Any]:
        def value(name: str) -> Any:
            return data.get(name, getattr(self.instance, name, ""))

        if value("kind") in {Provider.Kind.OPENAI, Provider.Kind.ANTHROPIC_COMPATIBLE}:
            if not value("base_url"):
                raise serializers.ValidationError({"base_url": _("The API address is required.")})
        return data

    def save(self, **kwargs: Any) -> Provider:
        key = self.validated_data.pop("api_key", None)
        moved = self.instance and self.instance.base_url != self.validated_data.get(
            "base_url", self.instance.base_url
        )
        provider = super().save(**kwargs)
        if key or moved:
            # A stored key must never follow the provider to a different server.
            vault.put(provider.pk, key or "")
        if provider.is_default:
            Provider.objects.exclude(pk=provider.pk).update(is_default=False)
        return provider


class RunConfigSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=80)
    type = serializers.ChoiceField(choices=["python", "shell"])
    command = serializers.CharField(max_length=2000)
    interpreter = serializers.CharField(max_length=300, allow_blank=True, default="")


class ProjectSerializer(serializers.ModelSerializer):
    run_configs = RunConfigSerializer(many=True, required=False)
    name = serializers.CharField(max_length=120, required=False, allow_blank=True)
    checks = serializers.ListField(child=serializers.CharField(max_length=2000), required=False)

    class Meta:
        model = Project
        fields = [
            "id",
            "name",
            "path",
            "base_branch",
            "checks",
            "auto_checks",
            "instructions",
            "setup_command",
            "interpreter",
            "interpreter_python",
            "run_configs",
            "debug_attach",
            "debug_remote_root",
        ]
        extra_kwargs = {"base_branch": {"required": False}, "path": {"validators": []}}

    def validate_base_branch(self, value: str) -> str:
        if value.startswith("-"):
            raise serializers.ValidationError(_("Invalid branch."))
        if self.instance:
            git.git(self.instance.path, "rev-parse", "--verify", f"{value}^{{commit}}")
        return value

    def create(self, data: dict[str, Any]) -> Project:
        root, branch = git.inspect_repository(data["path"])
        if Project.objects.filter(path=root).exists():
            raise serializers.ValidationError(
                {"path": _("This repository has already been added.")}
            )
        return Project.objects.create(
            name=data.get("name") or root.rstrip("/").rsplit("/", 1)[-1],
            path=root,
            base_branch=branch,
            checks=checks.detect(root),
            run_configs=checks.detect_run_configs(root),
        )

    def update(self, project: Project, data: dict[str, Any]) -> Project:
        data.pop("path", None)
        if "checks" in data:
            data["checks"] = [item.strip() for item in data["checks"] if item.strip()]
        configs = data.pop("run_configs", None)
        if configs is not None:
            project.run_configs = [{"interpreter": ""} | item for item in configs]
        return super().update(project, data)


class MessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Message
        fields = ["id", "role", "author", "text", "checkpoint", "created_at"]


class AgentRunSerializer(serializers.ModelSerializer):
    can_stop = serializers.SerializerMethodField()

    class Meta:
        model = AgentRun
        fields = ["id", "name", "description", "activity", "status", "can_stop"]

    def get_can_stop(self, run: AgentRun) -> bool:
        return run.status == AgentRun.Status.RUNNING and bool(run.sdk_task_id)


class ApprovalSerializer(serializers.ModelSerializer):
    class Meta:
        model = Approval
        fields = ["id", "tool", "payload", "status"]


class CommentSerializer(serializers.ModelSerializer):
    # Indentation matters: the page finds the commented line by its exact text.
    line_text = serializers.CharField(trim_whitespace=False, allow_blank=True, default="")

    class Meta:
        model = Comment
        fields = ["id", "path", "line", "side", "line_text", "body", "author", "state"]
        read_only_fields = ["author", "state"]


class OfTheProject(serializers.PrimaryKeyRelatedField):
    """A row of the project in the address. One of another project is not found: 404 in the body
    too, as the approved design of the board says."""

    def get_queryset(self) -> QuerySet:
        return super().get_queryset().filter(project=self.context["view"].kwargs["project"])

    def fail(self, key: str, **values: Any) -> None:
        if key == "does_not_exist":
            raise NotFound
        super().fail(key, **values)


class WorkItemSerializer(serializers.ModelSerializer):
    # The page shows what is refused without the name of the field: the sentence has it.
    description = serializers.CharField(
        max_length=20_000,
        required=False,
        allow_blank=True,
        error_messages={
            "max_length": lazy("The description can have at most {max_length} characters.")
        },
    )
    author = serializers.CharField(source="author.username", default="", read_only=True)
    task = OfTheProject(queryset=Task.objects.all(), required=False, allow_null=True)
    # The card to go under: null for the first place.
    after = OfTheProject(
        queryset=WorkItem.objects.all(), required=False, allow_null=True, write_only=True
    )
    # An item by hand has no line to lose.
    attached = serializers.ReadOnlyField(default=True)
    comments = serializers.IntegerField(source="comment_count", read_only=True)

    class Meta:
        model = WorkItem
        fields = [
            "id",
            "epic",
            "key",
            "number",
            "title",
            "description",
            "state",
            "priority",
            "author",
            "task",
            "after",
            "attached",
            "comments",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["number"]
        extra_kwargs = {
            "title": {
                "required": True,
                "allow_blank": False,
                "error_messages": {
                    "required": lazy("Write a title."),
                    "blank": lazy("Write a title."),
                    "max_length": lazy("The title can have at most {max_length} characters."),
                },
            }
        }


class CheckRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = CheckRun
        fields = ["id", "command", "status", "output", "exit_code", "seconds"]


class TaskListSerializer(serializers.ModelSerializer):
    state = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = [
            "id",
            "project",
            "title",
            "state",
            "in_place",
            "group",
            "lead",
            "parent",
            "archived",
        ]

    def get_state(self, task: Task) -> str:
        if task.approvals.filter(status=Approval.Status.PENDING).exists():
            return "approval"
        if task.status != Task.Status.IDLE:
            return task.status
        if task.is_busy:
            return Task.Status.WORKING
        if task.plan_state == Task.PlanState.DRAFT:
            return "plan"
        runs = list(task.check_runs.values_list("status", flat=True))
        if CheckRun.Status.RUNNING in runs:
            return "checking"
        try:
            dirty = bool(git.git(task.worktree, "status", "--porcelain").strip())
        except WorkbenchError:
            return "missing"
        if not dirty:
            return "committed" if task.commit_sha and not task.in_place else "empty"
        if CheckRun.Status.FAILED in runs:
            return "checks_failed"
        if task.comments.exclude(state=Comment.State.RESOLVED).exists():
            return "comments"
        # What only the user changed by hand is not waiting to be read by the user.
        return "review" if agent_worked(task) else "empty"


class TaskCreateSerializer(serializers.ModelSerializer):
    # Without a prompt the task is a plain worktree, for working by hand.
    prompt = serializers.CharField(max_length=100_000, allow_blank=True)
    # Ask for a plan before any change.
    planning = serializers.BooleanField(default=False)

    class Meta:
        model = Task
        fields = [
            "project",
            "provider",
            "model",
            "permission_mode",
            "team",
            "prompt",
            "planning",
            "ticket",
            "parent",
        ]

    def create(self, data: dict[str, Any]) -> Task:
        tree.check_origin(data.get("parent"), data["project"])
        prompt = data.pop("prompt").strip()
        first_line = prompt.splitlines()[0] if prompt else _("Manual work")
        title = first_line if len(first_line) <= 90 else f"{first_line[:87]}..."
        if data.pop("planning") and prompt:
            data["plan_state"] = Task.PlanState.WRITING
        location = git.create_worktree(data["project"], title, uuid4().hex[:5])
        return Task.objects.create(title=title, **data, **location)


class TaskDetailSerializer(serializers.ModelSerializer):
    messages = serializers.SerializerMethodField()
    agents = AgentRunSerializer(source="agent_runs", many=True)
    approvals = serializers.SerializerMethodField()
    comments = CommentSerializer(many=True)
    checks = CheckRunSerializer(source="check_runs", many=True)
    gate = serializers.SerializerMethodField()
    queued = serializers.SerializerMethodField()
    reviewing = serializers.SerializerMethodField()
    request_url = serializers.SerializerMethodField()
    repository = serializers.SerializerMethodField()
    leader = serializers.CharField(source="lead.title", default="")
    companions = serializers.SerializerMethodField()
    gitlab = serializers.SerializerMethodField()

    class Meta:
        model = Task
        fields = [
            "id",
            "project",
            "provider",
            "model",
            "effort",
            "title",
            "branch",
            "base_commit",
            "in_place",
            "repository",
            "worktree",
            "status",
            "error",
            "permission_mode",
            "team",
            "commit_message",
            "commit_sha",
            "pushed_sha",
            "breakpoints",
            "ticket",
            "plan",
            "plan_state",
            "group",
            "lead",
            "leader",
            "parent",
            "archived",
            "companions",
            "gitlab",
            "messages",
            "agents",
            "approvals",
            "comments",
            "checks",
            "gate",
            "queued",
            "reviewing",
            "request_url",
        ]
        read_only_fields = [
            field
            for field in fields
            if field
            not in {
                "title",
                "provider",
                "model",
                "effort",
                "permission_mode",
                "team",
                "commit_message",
                "archived",
            }
        ]

    def get_companions(self, task: Task) -> list[dict[str, Any]]:
        rows = task.companions.select_related("project")
        return [{"id": row.pk, "project": row.project.name} for row in rows]

    def get_gitlab(self, task: Task) -> bool:
        """Whether the merge request can be opened from here."""
        return bool(task.pushed_sha and not task.request_url and gitlab.available(task))

    def get_queued(self, task: Task) -> int:
        return len(task.queue)

    def get_reviewing(self, task: Task) -> bool:
        return task.pk in reviews.running

    def get_request_url(self, task: Task) -> str:
        if task.request_url:
            return task.request_url
        own_base = task.branch == task.project.base_branch
        return git.merge_request_url(task) if task.pushed_sha and not own_base else ""

    def get_repository(self, task: Task) -> dict[str, Any] | None:
        return repository.state(task) if task.in_place else None

    def get_messages(self, task: Task) -> list[dict[str, Any]]:
        recent = list(task.messages.order_by("-id")[:500])[::-1]
        return MessageSerializer(recent, many=True).data

    def get_approvals(self, task: Task) -> list[dict[str, Any]]:
        pending = task.approvals.filter(status=Approval.Status.PENDING)
        return ApprovalSerializer(pending, many=True).data

    def get_gate(self, task: Task) -> dict[str, Any]:
        return gate(task)


def gate(task: Task) -> dict[str, Any]:
    """The conditions for a commit. The server enforces them; the page only shows them."""
    tree = git.snapshot(task, looking=True)  # the task opens also with a file that may not be read
    commit, committed_tree = git.head(task)
    result = checks.summary(task, tree)
    open_comments = task.comments.exclude(state=Comment.State.RESOLVED).count()
    changed = tree != committed_tree
    if task.in_place:
        # The user's folder works like any IDE: checks and comments warn, they do not block.
        pushed = git.is_pushed(task)
        return {
            "checks": result,
            "open_comments": open_comments,
            "changed": changed,
            "tree": tree,
            "committed": not changed and commit == task.commit_sha,
            "can_undo": commit == task.commit_sha and not pushed,
            "can_push": git.has_remote(task)
            and not git.is_sent(task)
            and not task.branch.startswith("HEAD "),
            "ready": changed and not task.is_busy,
        }
    undoable = not changed and commit == task.commit_sha
    return {
        "checks": result,
        "open_comments": open_comments,
        "changed": changed,
        "tree": tree,
        "committed": not changed and commit != task.base_commit,
        "can_undo": undoable and not git.is_pushed(task) and not git.is_merged(task),
        "can_push": (
            not changed
            and commit not in {task.base_commit, task.pushed_sha}
            and git.has_remote(task)
        ),
        "ready": (
            changed
            and not task.is_busy
            and not open_comments
            and result["state"] in {"passed", "none"}
        ),
    }
