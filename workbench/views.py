"""HTTP API. Views stay thin: the rules live in the services."""

import json
import shlex
import socket
import subprocess
import sys
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import QuerySet
from django.http import FileResponse, HttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop as noop
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.generic import TemplateView
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from workbench.errors import WorkbenchError
from workbench.models import (
    AgentRun,
    Approval,
    CheckRun,
    Comment,
    Evidence,
    Message,
    Project,
    Provider,
    Task,
    WorkComment,
    WorkItem,
)
from workbench.serializers import (
    CommentSerializer,
    EpicItemsSerializer,
    LineSerializer,
    ProjectSerializer,
    ProviderSerializer,
    TaskCreateSerializer,
    TaskDetailSerializer,
    TaskListSerializer,
    WorkCommentSerializer,
    WorkItemSerializer,
    gate,
)
from workbench.services import (
    agents,
    board,
    checks,
    databases,
    django_tools,
    documents,
    evidence,
    folders,
    git,
    gitlab,
    handoff,
    history,
    inspections,
    integrations,
    interpreters,
    jira,
    kubernetes,
    maps,
    migrations,
    modules,
    plans,
    queues,
    refactoring,
    releases,
    repository,
    speckit,
    taking,
    transcripts,
    tree,
    vault,
)
from workbench.services.backlog import Change
from workbench.services.containers import containers
from workbench.services.debug import STEPS, debugger
from workbench.services.engines import claude
from workbench.services.engines.base import Decision, EngineError
from workbench.services.engines.claude import claude_cli
from workbench.services.engines.openai import list_models
from workbench.services.review import reviews
from workbench.services.runtime import hub, runtime
from workbench.services.sessions import check_effort, comments_prompt, manager, restore
from workbench.services.shell import capture, project_env
from workbench.services.terminal import terminals
from workbench.services.typing_server import type_servers


@method_decorator(ensure_csrf_cookie, name="dispatch")
class AppView(TemplateView):
    template_name = "index.html"


class LoginThrottle(AnonRateThrottle):
    scope = "login"


def can_sign_up(request: Request) -> bool:
    here = request.META.get("REMOTE_ADDR") in {"127.0.0.1", "::1"}
    if not here or "HTTP_X_FORWARDED_FOR" in request.META:
        return False
    first = settings.BANCO_FIRST_SIGNUP and not get_user_model().objects.exists()
    return settings.BANCO_SIGNUP or first


@method_decorator(csrf_protect, name="dispatch")
class SignUpView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [LoginThrottle]

    @transaction.atomic
    def post(self, request: Request) -> Response:
        if not can_sign_up(request):
            raise WorkbenchError(
                _(
                    "Sign-up is closed: an account already exists, or others can reach Banco. "
                    "To open it, start Banco with BANCO_SIGNUP=1."
                )
            )
        users = get_user_model()
        name, password = (str(request.data.get(key, "")) for key in ("username", "password"))
        user = users(username=users.normalize_username(name.strip()))
        try:
            user.clean_fields(exclude=["password"])
            validate_password(password, user)
        except ValidationError as error:
            raise WorkbenchError(" ".join(error.messages)) from error
        if users.objects.filter(username__iexact=user.username).exists():
            raise WorkbenchError(_("This username already exists."))
        user.set_password(password)
        user.is_staff = user.is_superuser = not users.objects.exists()
        user.save()
        login(request, user, "django.contrib.auth.backends.ModelBackend")
        return Response({"authenticated": True, "csrf": get_token(request)})


@method_decorator(csrf_protect, name="dispatch")
class AuthView(APIView):
    permission_classes = [AllowAny]

    def get_throttles(self) -> list[Any]:
        return [LoginThrottle()] if self.request.method == "POST" else []

    def get(self, request: Request) -> Response:
        return Response(
            {
                "authenticated": request.user.is_authenticated,
                "csrf": get_token(request),
                "signup": can_sign_up(request),
                "first": not get_user_model().objects.exists(),
            }
        )

    def post(self, request: Request) -> Response:
        user = authenticate(
            request,
            username=str(request.data.get("username", "")),
            password=str(request.data.get("password", "")),
        )
        if user is None:
            return Response({"detail": _("Wrong username or password.")}, status=400)
        login(request, user)
        return Response({"authenticated": True, "csrf": get_token(request)})

    def delete(self, request: Request) -> Response:
        logout(request)
        # The other windows of this session still have a live connection, with a shell behind it.
        hub.publish({"type": "session"})
        return Response(status=status.HTTP_204_NO_CONTENT)


class SystemView(APIView):
    def get(self, request: Request) -> Response:
        account: dict[str, Any] = {"logged_in": False}
        try:
            result = capture([claude_cli(), "auth", "status"], settings.BANCO_HOME, timeout=20)
            data = json.loads(result.stdout)
            account = {
                "logged_in": bool(data.get("loggedIn")),
                "plan": data.get("subscriptionType") or "",
            }
        except (WorkbenchError, ValueError):
            pass
        local = request.META.get("REMOTE_ADDR") in {"127.0.0.1", "::1"}
        return Response(
            {
                "host": socket.gethostname(),
                "claude": account,
                "ide": bool(local and (settings.BANCO_IDE_COMMAND or sys.platform == "darwin")),
                "max_sessions": settings.BANCO_MAX_SESSIONS,
            }
        )


class ProviderViewSet(viewsets.ModelViewSet):
    queryset = Provider.objects.all()
    serializer_class = ProviderSerializer

    def perform_update(self, serializer: Any) -> None:
        before = serializer.instance.keeps_history
        provider = serializer.save()
        if provider.keeps_history != before:
            handoff.new_kind(provider)

    def perform_destroy(self, provider: Provider) -> None:
        if provider.tasks.exists():
            raise WorkbenchError(_("Some tasks use this provider: delete or change those first."))
        if provider.is_default:
            raise WorkbenchError(_("First choose another default provider."))
        vault.put(provider.pk, "")
        provider.delete()

    @action(detail=True, methods=["get"])
    def models(self, request: Request, pk: str) -> Response:
        provider = self.get_object()
        key = vault.get(provider.pk)
        base = provider.base_url.rstrip("/")
        if provider.kind == Provider.Kind.ANTHROPIC_COMPATIBLE and not base.endswith("/v1"):
            base = f"{base}/v1"
        try:
            if provider.has_levels:
                return Response(runtime.run(claude.list_models(provider.kind, key)))
            return Response(runtime.run(list_models(base, key)))
        except EngineError as error:
            raise WorkbenchError(str(error)) from error


def discard(task: Task) -> None:
    """Close a task. The project folder and its branches are never removed."""
    manager.stop(task.pk)
    debugger.stop(task.pk)
    terminals.close(task.pk)
    type_servers.forget(task)
    containers.forget(task)
    git.remove_worktree(task)
    tree.close_gap(task)
    transcripts.forget(task.pk)
    task.delete()


class ProjectViewSet(viewsets.ModelViewSet):
    queryset = Project.objects.all()
    serializer_class = ProjectSerializer

    def perform_destroy(self, project: Project) -> None:
        if project.tasks.filter(in_place=False).exists():
            raise WorkbenchError(_("First delete the project's tasks. Your files are not touched."))
        for task in project.tasks.all():
            discard(task)
        project.delete()

    @action(detail=True, methods=["post"])
    def open(self, request: Request, pk: str) -> Response:
        """Work in the project folder itself, on its current branch."""
        task = repository.open_folder(self.get_object())
        hub.publish({"type": "tasks"})
        return Response({"id": task.pk})

    @action(detail=False, methods=["get"])
    def folders(self, request: Request) -> Response:
        return Response(folders.browse(request.query_params.get("path", "")))

    @action(detail=True, methods=["get", "post"])
    def integrations(self, request: Request, pk: str) -> Response:
        project = self.get_object()
        if request.method == "POST":
            data = dict(request.data.items())
            if data.get("action") == "remove":
                integrations.remove(project, int(data["id"]))
            else:
                integrations.save(project, data)
        return Response(integrations.listing(project))

    @action(detail=False, methods=["get"])
    def tickets(self, request: Request) -> Response:
        """Issues of Jira: a search, or everything about one of them."""
        if key := request.query_params.get("key"):
            return Response(jira.issue(key))
        return Response(jira.search(request.query_params.get("text", "")))

    @action(detail=True, methods=["get"])
    def interpreters(self, request: Request, pk: str) -> Response:
        return Response(interpreters.available(self.get_object()))

    @action(detail=True, methods=["get"])
    def agents(self, request: Request, pk: str) -> Response:
        found = agents.available(self.get_object().path)
        return Response(
            [
                {"name": item.name, "description": agents.described(item), "source": item.source}
                for item in found
            ]
        )


class BacklogViewSet(viewsets.GenericViewSet):
    """The board of one project. An item of another project is not found."""

    serializer_class = WorkItemSerializer
    lookup_value_regex = r"\d+"

    def get_queryset(self) -> QuerySet[WorkItem]:
        return board.items(get_object_or_404(Project, pk=self.kwargs["project"]))

    def list(self, request: Request, project: str) -> Response:
        cards, epics = board.overview(get_object_or_404(Project, pk=project))
        return Response({"items": self._faces(cards), "epics": epics})

    def create(self, request: Request, project: str) -> Response:
        found = get_object_or_404(Project, pk=project)
        of_epic = "epic" in request.data
        kind = EpicItemsSerializer if of_epic else WorkItemSerializer
        serializer = kind(data=request.data, context=self.get_serializer_context())
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data
        if of_epic:
            path, keys, task = (values[name] for name in ("epic", "keys", "task"))
            cards = self._lines(found, board.bring(found, request.user, path, keys, task))
        else:
            cards = [self._card(board.add(found, request.user, values))]
        return Response({"items": cards}, status=status.HTTP_201_CREATED)

    def partial_update(self, request: Request, project: str, pk: str) -> Response:
        serializer = self.get_serializer(self.get_object(), data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        item = board.change(serializer.instance, serializer.validated_data)
        [card] = self._lines(item.project, [item.pk]) if item.epic else [self._card(item)]
        return Response(card)

    def destroy(self, request: Request, project: str, pk: str) -> Response:
        board.delete(self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _faces(self, cards: list[tuple[WorkItem, dict[str, Any]]]) -> list[dict[str, Any]]:
        return [self.get_serializer(card).data | face for card, face in cards]

    def _lines(self, project: Project, keys: list[int]) -> list[dict[str, Any]]:
        """These cards with what they take from their file, in the order of the board."""
        cards, _epics = board.overview(project)
        return self._faces([(card, face) for card, face in cards if card.pk in keys])

    def _card(self, item: WorkItem) -> dict[str, Any]:
        """Read again: the count of the comments is not in what was just written."""
        return self.get_serializer(self.get_queryset().get(pk=item.pk)).data

    @action(detail=True, methods=["get", "post"], serializer_class=WorkCommentSerializer)
    def comments(self, request: Request, project: str, pk: str) -> Response:
        item = self.get_object()
        if request.method == "GET":
            rows = item.comments.select_related("author")
            return Response(self.get_serializer(rows, many=True).data)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.instance = board.comment(item, request.user, serializer.validated_data["body"])
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["delete"], url_path=r"comments/(?P<comment>\d+)")
    def comment(self, request: Request, project: str, pk: str, comment: str) -> Response:
        found = get_object_or_404(WorkComment, pk=comment, item=self.get_object())
        board.delete_comment(found, request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class TaskViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    queryset = Task.objects.select_related("project", "provider")

    def get_serializer_class(self) -> type:
        return {"list": TaskListSerializer, "create": TaskCreateSerializer}.get(
            self.action, TaskDetailSerializer
        )

    def get_object(self) -> Task:
        task = super().get_object()
        repository.sync(task)
        return task

    def _detail(self, task: Task) -> Response:
        task.refresh_from_db()
        repository.sync(task)
        return Response(TaskDetailSerializer(task).data)

    def _idle(self, task: Task) -> None:
        if task.is_busy:
            raise WorkbenchError(_("The model is working: wait or stop it."))
        if task.check_runs.filter(status=CheckRun.Status.RUNNING).exists():
            raise WorkbenchError(_("Wait for the running checks to finish."))

    # --- lifecycle -------------------------------------------------------------
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        """One task, several attempts at it, or one job over several repositories."""
        data = dict(request.data.items())
        others = [int(pk) for pk in data.pop("projects", [])]
        attempts = data.pop("attempts", [])
        if key := (data.pop("ticket", None) or ""):
            issue = jira.issue(str(key))
            data["ticket"] = {name: issue[name] for name in ("key", "url", "summary")}
            data["prompt"] = plans.ticket_prompt(issue, str(data.get("prompt", "")))
        if attempts and others:
            raise WorkbenchError(_("Choose: several attempts, or several repositories."))
        if len(attempts) > 4:
            raise WorkbenchError(_("At most five attempts at once."))
        made: list[Task] = []
        group = uuid4().hex if attempts else ""
        try:
            for change in [{}, *attempts]:
                task, prompt = self._new({**data, **change})
                task.group = group
                task.save(update_fields=["group"])
                made.append(task)
            for project in others:
                body = {**data, "project": project, "prompt": prompt, "planning": False}
                body.pop("parent", None)  # The tree shows it under the task that leads it.
                task = self._new(body)[0]
                made.append(task)
                task.lead = made[0]
                task.save(update_fields=["lead"])
        except BaseException:
            for task in made:
                discard(task)
            raise
        if prompt:
            for task in made:
                if not task.lead_id:
                    manager.send(task, prompt)
        hub.publish({"type": "tasks"})
        return Response({"id": made[0].pk}, status=status.HTTP_201_CREATED)

    def _new(self, data: dict[str, Any]) -> tuple[Task, str]:
        serializer = self.get_serializer(data=data)
        serializer.is_valid(raise_exception=True)
        prompt = serializer.validated_data["prompt"]
        task = serializer.save()
        if command := task.project.setup_command.strip():
            result = capture(
                ["/bin/sh", "-c", command],
                task.worktree,
                env=project_env(task.project.path),
                timeout=600,
            )
            if result.returncode:
                detail = (result.stderr or result.stdout)[-1500:]
                git.remove_worktree(task)
                task.delete()
                raise WorkbenchError(
                    _("Preparing the worktree failed:\n{detail}").format(detail=detail)
                )
        return task, prompt

    def perform_update(self, serializer: Any) -> None:
        old = serializer.instance
        if serializer.validated_data.get("archived"):
            tree.check_put_away(old)
        check_effort(
            serializer.validated_data.get("provider", old.provider),
            serializer.validated_data.get("effort", ""),
        )
        engine_changed = "provider" in serializer.validated_data and (
            serializer.validated_data["provider"] != old.provider
        )
        if engine_changed:
            self._idle(old)
            # Sessions belong to one engine and account: the next turn starts a fresh one.
            serializer.save(
                session_id="",
                history=[],
                model=serializer.validated_data.get("model", ""),
                effort=serializer.validated_data.get("effort", ""),
            )
            handoff.new_connection(serializer.instance)
        else:
            serializer.save()
        hub.task_changed(old.pk)

    def perform_destroy(self, task: Task) -> None:
        discard(task)
        hub.publish({"type": "tasks"})

    # --- plan, evidence, attempts ----------------------------------------------------
    @action(detail=True, methods=["get", "put", "post"])
    def plan(self, request: Request, pk: str) -> Response:
        """Read it with its ticket report, save the edits, or approve it and start the work."""
        task = self.get_object()
        if request.method == "GET":
            return Response({"report": plans.report(task)})
        if request.method == "PUT":
            plans.save(task, str(request.data.get("plan", "")))
        else:
            manager.send(task, plans.approve(task), _("Plan approved: go ahead."))
        return self._detail(task)

    @action(detail=True, methods=["get", "post"], url_path="spec")
    def spec(self, request: Request, pk: str) -> Response:
        """Spec Kit: where the feature stands, and the next step."""
        task = self.get_object()
        if request.method == "POST":
            self._idle(task)
            if name := request.data.get("feature"):
                speckit.choose(task, str(name))
            else:
                text = str(request.data.get("text", ""))
                manager.send(task, *speckit.prompt(task, str(request.data.get("step", "")), text))
        return Response(speckit.view(task))

    @action(detail=True, methods=["post"])
    def ticket(self, request: Request, pk: str) -> Response:
        text, move = str(request.data.get("text", "")), str(request.data.get("transition", ""))
        jira.answer(self.get_object(), text, move)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def backlog(self, request: Request, pk: str) -> Response:
        """Change one item of an epic in the copy of this conversation, or give it to the agent."""
        task = self.get_object()
        serializer = LineSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = dict(serializer.validated_data)
        path = values.pop("path")
        change = Change(**values)
        if change.action == "take":
            self._idle(task)
            manager.send(task, *taking.take(task, request.user, path, change))
        else:
            board.write(task, path, change)
        task.refresh_from_db()
        return Response(board.read(task, path))

    @action(detail=True, methods=["get", "post"])
    def evidence(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "POST":
            data = request.data
            kind, title, text = (str(data.get(name, "")) for name in ("kind", "title", "text"))
            evidence.record(task, kind, title, text, author="user")
        return Response(evidence.listing(task))

    @action(detail=True, methods=["get", "delete"], url_path=r"evidence/(?P<item_id>\d+)")
    def evidence_item(self, request: Request, pk: str, item_id: str) -> HttpResponse:
        item = get_object_or_404(Evidence, pk=item_id, task_id=pk)
        if request.method == "DELETE":
            item.delete()
            hub.publish({"type": "evidence", "task": int(pk)})
            return Response(status=status.HTTP_204_NO_CONTENT)
        return HttpResponse(bytes(item.image or b""), content_type="image/png")

    @action(detail=True, methods=["get", "post"])
    def attempts(self, request: Request, pk: str) -> Response:
        """Compare the attempts at the same job, or keep this one and close the others."""
        task = self.get_object()
        found = list(Task.objects.filter(group=task.group).select_related("project", "provider"))
        if not task.group:
            found = [task]
        if request.method == "POST":
            for other in found:
                if other.pk != task.pk:
                    discard(other)
            Task.objects.filter(pk=task.pk).update(group="")
            hub.publish({"type": "tasks"})
            return Response([])
        rows = []
        for item in found:
            files = git.diff(item, git.snapshot(item))
            last = item.messages.filter(role=Message.Role.ASSISTANT, author="").last()
            rows.append(
                {
                    "id": item.pk,
                    "provider": item.provider.name,
                    "model": item.model or item.provider.model,
                    "state": TaskListSerializer(item).data["state"],
                    "checks": checks.summary(item, git.snapshot(item)),
                    "evidence": item.evidence.count(),
                    "answer": last.text if last else "",
                    "files": files,
                }
            )
        return Response(rows)

    # --- release -------------------------------------------------------------------------
    @action(detail=True, methods=["get", "post"])
    def releases(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "GET":
            return Response(releases.overview(task))
        keys = [str(key) for key in request.data.get("keys", [])]
        version = str(request.data.get("version", "")).strip()
        if request.data.get("action") == "prepare":
            release = releases.prepare(task, keys, version)
            hub.publish({"type": "tasks"})
            return Response({"id": release.pk})
        return Response(releases.preview(task, keys, version))

    @action(detail=True, methods=["get", "post"], url_path="merge-request")
    def merge_request(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "GET":
            return Response(gitlab.draft(task))
        gitlab.open_request(task, dict(request.data.items()))
        return self._detail(task)

    # --- services ------------------------------------------------------------------------
    @action(detail=True, methods=["get"])
    def migrations(self, request: Request, pk: str) -> Response:
        return Response(migrations.pending(self.get_object()))

    @action(detail=True, methods=["get", "post"])
    def celery(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "POST":
            name, key = str(request.data.get("action", "")), str(request.data.get("id", ""))
            if name not in {"retry", "revoke"} or not key:
                raise WorkbenchError(_("Unknown action."))
            queues.celery(task, name, id=key, terminate=request.data.get("terminate") is True)
        return Response(queues.celery(task, "view"))

    @action(detail=True, methods=["post"])
    def broker(self, request: Request, pk: str) -> Response:
        project, data = self.get_object().project, dict(request.data.items())
        key, vhost, name = int(data["id"]), str(data.get("vhost", "")), str(data.get("queue", ""))
        match data.get("action"):
            case "peek":
                return Response(queues.peek(project, key, vhost, name))
            case "purge":
                queues.purge(project, key, vhost, name, str(data.get("confirm", "")))
        return Response(queues.queues(project, key))

    @action(detail=True, methods=["get", "post"], url_path="map")
    def map(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "GET":
            return Response(maps.sources(task))
        data = {key: str(value) for key, value in request.data.items()}
        if data.get("url"):
            return Response(maps.download(data["url"]))
        if data.get("path"):
            return Response(maps.read_file(task, data["path"]))
        return Response(maps.query(task, data.get("connection", ""), data.get("sql", "")))

    @action(detail=True, methods=["post"])
    def word(self, request: Request, pk: str) -> HttpResponse:
        data = request.data
        diagrams = [str(item) for item in data.get("diagrams", [])]
        content = documents.word(self.get_object(), str(data["path"]), str(data["text"]), diagrams)
        kind = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        return HttpResponse(content, content_type=kind)

    # --- conversation ------------------------------------------------------------
    @action(detail=True, methods=["post"])
    def messages(self, request: Request, pk: str) -> Response:
        text = str(request.data.get("text", "")).strip()
        if not text:
            raise WorkbenchError(_("Enter a message."))
        task = self.get_object()
        manager.send(task, text)
        return self._detail(task)

    @action(detail=True, methods=["post"])
    def stop(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        manager.stop(task.pk)
        return self._detail(task)

    @action(detail=True, methods=["post"], url_path=r"agents/(?P<run_id>\d+)/stop")
    def stop_agent(self, request: Request, pk: str, run_id: str) -> Response:
        run = get_object_or_404(AgentRun, pk=run_id, task_id=pk)
        if not manager.stop_agent(run):
            raise WorkbenchError(_("This agent cannot be stopped on its own: stop the task."))
        return Response(status=status.HTTP_204_NO_CONTENT)

    # --- review --------------------------------------------------------------------
    @action(detail=True, methods=["get"])
    def diff(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        return Response(git.diff(task, git.snapshot(task)))

    @action(detail=True, methods=["post"])
    def comments(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        serializer = CommentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save(task=task)
        hub.task_changed(task.pk)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="comments/send")
    def send_comments(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        with transaction.atomic():
            drafts = list(task.comments.filter(state=Comment.State.DRAFT))
            if not drafts:
                raise WorkbenchError(_("There are no comments to send."))
            task.comments.filter(state=Comment.State.DRAFT).update(state=Comment.State.SENT)
        manager.send(task, comments_prompt(drafts))
        return self._detail(task)

    @action(detail=True, methods=["patch", "delete"], url_path=r"comments/(?P<comment_id>\d+)")
    def comment(self, request: Request, pk: str, comment_id: str) -> Response:
        comment = get_object_or_404(Comment, pk=comment_id, task_id=pk)
        if request.method == "DELETE":
            comment.delete()
        else:
            comment.state = Comment.State.RESOLVED
            comment.save(update_fields=["state"])
        hub.task_changed(int(pk))
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def review(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        self._idle(task)
        provider = get_object_or_404(Provider, pk=request.data.get("provider"))
        reviews.start(task, provider, str(request.data.get("model", "")))
        return self._detail(task)

    @action(detail=True, methods=["post"], url_path=r"messages/(?P<message_id>\d+)/restore")
    def restore(self, request: Request, pk: str, message_id: str) -> Response:
        task = self.get_object()
        self._idle(task)
        restore(task, get_object_or_404(Message, pk=message_id, task_id=pk))
        return self._detail(task)

    @action(detail=True, methods=["post"], url_path="run-line")
    def run_line(self, request: Request, pk: str) -> Response:
        config = {key: str(value) for key, value in request.data.items()}
        return Response({"text": interpreters.run_line(self.get_object(), config)})

    @action(detail=True, methods=["get"], url_path="django")
    def django_project(self, request: Request, pk: str) -> Response:
        return Response(django_tools.inspect_project(self.get_object()))

    @action(detail=True, methods=["post"], url_path="http")
    def http_client(self, request: Request, pk: str) -> Response:
        data = request.data
        headers = {str(key): str(value) for key, value in dict(data.get("headers") or {}).items()}
        return Response(
            django_tools.send_request(
                str(data["method"]), str(data["url"]), headers, str(data.get("body", ""))
            )
        )

    @action(detail=True, methods=["post"], url_path="checks/run")
    def run_checks(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        checks.start(task)
        return self._detail(task)

    @action(detail=True, methods=["post"], url_path=r"checks/(?P<run_id>\d+)/fix")
    def fix_check(self, request: Request, pk: str, run_id: str) -> Response:
        run = get_object_or_404(CheckRun, pk=run_id, task_id=pk, status=CheckRun.Status.FAILED)
        task = self.get_object()
        manager.send(task, checks.failure_prompt(run))
        return self._detail(task)

    @action(detail=True, methods=["post"])
    def commit(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        message = str(request.data.get("message", "")).strip()
        if not message:
            raise WorkbenchError(_("Enter the commit message."))
        current = gate(task)
        if not current["ready"]:
            raise WorkbenchError(_("The task cannot be approved: check the checks and comments."))
        if request.data.get("tree") != current["tree"]:
            raise WorkbenchError(
                _("The code has changed since you read it: review the diff again.")
            )
        if task.in_place:
            paths, amend = request.data.get("paths"), request.data.get("amend") is True
            task.commit_sha = repository.commit(task, message, paths, amend=amend)
        else:
            task.commit_sha = git.commit(task, message)
        # An in-place task keeps no draft: the next commit starts from an empty message.
        task.commit_message = "" if task.in_place else message
        task.save(update_fields=["commit_message", "commit_sha", "updated_at"])
        hub.task_changed(task.pk)
        return self._detail(task)

    @action(detail=True, methods=["post"])
    def uncommit(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        self._idle(task)
        git.undo_commit(task)
        task.commit_sha = ""
        task.save(update_fields=["commit_sha", "updated_at"])
        hub.task_changed(task.pk)
        return self._detail(task)

    @action(detail=True, methods=["post"])
    def push(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        self._idle(task)
        git.push(task)
        task.pushed_sha = git.head(task)[0]
        task.save(update_fields=["pushed_sha", "updated_at"])
        hub.task_changed(task.pk)
        return self._detail(task)

    # --- git ----------------------------------------------------------------------------
    @action(detail=True, methods=["get", "post"], url_path="git")
    def git_actions(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "GET":
            return Response(repository.branches(task))
        if not task.in_place:
            raise WorkbenchError(_("A task's branch belongs to it: open the project folder."))
        self._idle(task)
        data = dict(request.data.items())
        try:
            repository.act(task, str(data.get("action", "")), data)
        finally:
            hub.task_changed(task.pk)
        return self._detail(task)

    @action(detail=True, methods=["get"])
    def log(self, request: Request, pk: str) -> Response:
        query = request.query_params
        rows = repository.log(
            self.get_object(),
            ref=query.get("ref", ""),
            path=query.get("path", ""),
            text=query.get("text", ""),
            skip=max(int(query.get("skip", 0)), 0),
        )
        return Response(rows)

    @action(detail=True, methods=["get"], url_path=r"log/(?P<sha>[0-9a-f]{7,64})")
    def commit_detail(self, request: Request, pk: str, sha: str) -> Response:
        return Response(repository.show(self.get_object(), sha))

    @action(detail=True, methods=["get"])
    def blame(self, request: Request, pk: str) -> Response:
        return Response(repository.blame(self.get_object(), request.query_params["path"]))

    # --- code -------------------------------------------------------------------------
    @action(detail=True, methods=["get", "post"])
    def files(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "POST":
            self._idle(task)
            path, name = str(request.data.get("path", "")), request.data.get("action")
            if name == "create":
                modules.create_file(task.worktree, path)
            elif name == "rename":
                history.remember(task, path, noop("rename"))
                target = str(request.data.get("to", ""))
                if request.data.get("imports") is True:
                    refactoring.move_file(task, path, target)
                else:
                    modules.rename_file(task.worktree, path, target)
            elif name == "delete":
                history.remember(task, path, noop("deletion"))
                modules.delete_file(task.worktree, path)
            else:
                raise WorkbenchError(_("Unknown file action."))
            hub.task_changed(task.pk)
        return Response(modules.list_files(task.worktree))

    @action(detail=True, methods=["get"])
    def original(self, request: Request, pk: str) -> Response:
        return Response({"content": git.original(self.get_object(), request.query_params["path"])})

    @action(detail=True, methods=["get"])
    def search(self, request: Request, pk: str) -> Response:
        text = request.query_params.get("text", "")
        return Response(modules.search(self.get_object().worktree, text) if text.strip() else [])

    @action(detail=True, methods=["post"])
    def complete(self, request: Request, pk: str) -> Response:
        data = request.data
        found = modules.complete(
            self.get_object().worktree,
            str(data["path"]),
            str(data["content"]),
            int(data["line"]),
            int(data["column"]),
        )
        return Response(found)

    @action(detail=True, methods=["get", "put"])
    def file(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "PUT":
            self._idle(task)
            path = str(request.data["path"])
            history.remember(task, path, noop("edits in the editor"), always=False)
            modules.write_file(
                task.worktree, path, str(request.data["content"]), str(request.data["expected"])
            )
            hub.task_changed(task.pk)
        else:
            path = request.query_params["path"]
        content = modules.read_file(task.worktree, path)
        return Response({"path": path, "content": content, **modules.links(task.worktree, path)})

    @action(detail=True, methods=["get", "post"], url_path="history")
    def local_history(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "POST":
            self._idle(task)
            history.restore(task, str(request.data["path"]), str(request.data["version"]))
            hub.task_changed(task.pk)
            return self._detail(task)
        path = request.query_params.get("path", "")
        if version := request.query_params.get("version"):
            return Response(history.compare(task, path, version))
        return Response(history.versions(task, path) if path else history.deleted(task))

    @action(detail=True, methods=["post"])
    def inspect(self, request: Request, pk: str) -> Response:
        path, text = str(request.data["path"]), str(request.data["content"])
        return Response(inspections.inspect(self.get_object(), path, text))

    @action(detail=True, methods=["post"])
    def hover(self, request: Request, pk: str) -> Response:
        data = request.data
        place = int(data["line"]), int(data["column"])
        text = type_servers.hover(
            self.get_object(), str(data["path"]), str(data["content"]), *place
        )
        return Response({"text": text})

    @action(detail=True, methods=["post"], url_path="format")
    def reformat(self, request: Request, pk: str) -> Response:
        path, text = str(request.data["path"]), str(request.data["content"])
        return Response({"content": inspections.reformat(self.get_object(), path, text)})

    @action(detail=True, methods=["get", "post"])
    def databases(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "POST":
            data = dict(request.data.items())
            key, token = str(data.get("connection", "")), str(data.get("token", ""))
            match str(data.get("action", "")):
                case "save":
                    databases.save(task, data)
                case "remove":
                    databases.remove(task, key)
                case "write":
                    confirm = str(data.get("confirm", ""))
                    databases.set_writable(task, key, data.get("writable") is True, confirm)
                case "schema":
                    return Response(databases.schema(task, key))
                case "table":
                    query = databases.table_query(task, key, data)
                    return Response({"sql": query, **databases.execute(task, key, query)})
                case "run":
                    return Response(databases.execute(task, key, str(data.get("sql", "")), token))
                case "commit" | "rollback" as name:
                    databases.close(task, token, commit=name == "commit")
                case "cancel":
                    databases.cancel(task, token)
                case "csv":
                    return Response({"csv": databases.export(task, key, str(data.get("sql", "")))})
                case _:
                    raise WorkbenchError(_("Unknown action."))
        found, problem = databases.targets(task)
        return Response({"connections": [item.view() for item in found], "problem": problem})

    @action(detail=True, methods=["get"])
    def usages(self, request: Request, pk: str) -> Response:
        query = request.query_params
        place = query["path"], int(query["line"]), int(query["column"])
        return Response(refactoring.usages(self.get_object(), *place))

    @action(detail=True, methods=["post"])
    def refactor(self, request: Request, pk: str) -> Response:
        task, data = self.get_object(), dict(request.data.items())
        name = str(data.get("action", ""))
        if name in {"apply", "undo"}:
            self._idle(task)
            if name == "apply":
                count = refactoring.apply(task, data.get("edits", []), data.get("stamps", {}))
            else:
                count = refactoring.undo(task)
            hub.task_changed(task.pk)
            return Response({"count": count})
        path = str(data.get("path", ""))
        if name == "parameters":
            return Response({"parameters": refactoring.parameters(task, path, data)})
        return Response(refactoring.preview(task, name, path, data))

    @action(detail=True, methods=["get"])
    def definition(self, request: Request, pk: str) -> Response:
        query = request.query_params
        found = modules.definition(
            self.get_object().worktree, query["path"], int(query["line"]), int(query["column"])
        )
        if found is None:
            raise WorkbenchError(_("Definition not found in the project."))
        return Response(found)

    @action(detail=True, methods=["post"], url_path="open-ide")
    def open_ide(self, request: Request, pk: str) -> Response:
        if request.META.get("REMOTE_ADDR") not in {"127.0.0.1", "::1"}:
            raise WorkbenchError(_("The IDE can be opened only from the machine where Banco runs."))
        command = settings.BANCO_IDE_COMMAND or (
            "open -a PyCharm" if sys.platform == "darwin" else "pycharm"
        )
        try:
            subprocess.Popen(
                [*shlex.split(command), self.get_object().worktree],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError as error:
            raise WorkbenchError(_("Cannot start: {command}").format(command=command)) from error
        return Response(status=status.HTTP_204_NO_CONTENT)

    # --- debug and containers -------------------------------------------------------------
    @action(detail=True, methods=["get", "post"])
    def debug(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "POST":
            data = request.data
            name = data.get("action")
            if name in {"launch", "attach"}:
                command = str(data.get("command", ""))
                place = str(data.get("interpreter", ""))
                if data.get("type") == "shell":
                    debugger.start_other(task, command, place)
                else:
                    debugger.start(task, name == "attach", command, place)
            elif name == "stop":
                debugger.stop(task.pk)
            elif name in STEPS:
                runtime.run(debugger.active(task.pk).step(name))
            elif name == "pause":
                runtime.run(debugger.active(task.pk).pause())
            elif name == "expand":
                session = debugger.active(task.pk)
                return Response(runtime.run(session.expand(int(data["ref"]))))
            elif name == "scope":
                session = debugger.active(task.pk)
                return Response(runtime.run(session.scope(int(data["frame"]))))
            elif name == "evaluate":
                session = debugger.active(task.pk)
                result = session.evaluate(str(data["expression"]), int(data["frame"]))
                return Response({"result": runtime.run(result)})
            else:
                raise WorkbenchError(_("Unknown debug action."))
        return Response(debugger.view(task.pk))

    @action(detail=True, methods=["put"])
    def breakpoints(self, request: Request, pk: str) -> Response:
        path = str(request.data["path"])
        lines = sorted({int(line) for line in request.data["lines"] if int(line) > 0})
        with transaction.atomic():
            task = Task.objects.select_for_update().get(pk=pk)
            modules.safe_path(task.worktree, path)
            points = {key: value for key, value in task.breakpoints.items() if key != path}
            task.breakpoints = points | ({path: lines} if lines else {})
            task.save(update_fields=["breakpoints"])
        debugger.sync_breakpoints(task.pk, path, lines)
        hub.task_changed(task.pk)
        return Response(task.breakpoints)

    @action(detail=True, methods=["get"])
    def media(self, request: Request, pk: str) -> FileResponse:
        path, kind = modules.media(self.get_object().worktree, request.query_params["path"])
        response = FileResponse(path.open("rb"), content_type=kind)
        # Project files are not trusted: opened on their own they may not run anything.
        response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        response.headers["Cache-Control"] = "no-store"
        return response

    @action(detail=True, methods=["get", "post"])
    def kubernetes(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "GET":
            return Response(kubernetes.contexts(task))
        data = {key: str(value) for key, value in request.data.items()}
        name, context = data.get("action", ""), data.get("context", "")
        namespace = data.get("namespace", "")
        if name == "list":
            return Response(kubernetes.resources(task, context, namespace))
        if name == "diff":
            text = kubernetes.diff(task, context, namespace, data["path"])
        elif name in {"apply", "restart"}:
            options = {key: data[key] for key in ("path", "kind", "name") if key in data}
            confirm = data.get("confirm", "")
            text = kubernetes.change(task, context, namespace, confirm, **options)
        else:
            text = kubernetes.read(
                task, name, context, namespace, data.get("kind", ""), data.get("name", "")
            )
        return Response({"text": text})

    @action(detail=True, methods=["get", "post"])
    def docker(self, request: Request, pk: str) -> Response:
        task = self.get_object()
        if request.method == "POST":
            containers.act(task, str(request.data["action"]), str(request.data.get("service", "")))
        return Response(containers.view(task))


class ApprovalView(APIView):
    def post(self, request: Request, pk: int) -> Response:
        approval = get_object_or_404(Approval, pk=pk, status=Approval.Status.PENDING)
        answers = request.data.get("answers")
        manager.decide(
            approval,
            Decision(
                allowed=request.data.get("allow") is True,
                always=request.data.get("always") is True,
                message=str(request.data.get("message", "")),
                answers=answers if isinstance(answers, dict) else None,
            ),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
