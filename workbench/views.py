"""HTTP API. Views stay thin: the rules live in the services."""

import json
import shlex
import socket
import subprocess
import sys
from typing import Any

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.db import transaction
from django.http import FileResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils.decorators import method_decorator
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
from workbench.models import AgentRun, Approval, CheckRun, Comment, Message, Project, Provider, Task
from workbench.serializers import (
    CommentSerializer,
    ProjectSerializer,
    ProviderSerializer,
    TaskCreateSerializer,
    TaskDetailSerializer,
    TaskListSerializer,
    gate,
)
from workbench.services import (
    agents,
    checks,
    databases,
    django_tools,
    folders,
    git,
    history,
    inspections,
    interpreters,
    kubernetes,
    modules,
    refactoring,
    repository,
    vault,
)
from workbench.services.containers import containers
from workbench.services.debug import STEPS, debugger
from workbench.services.engines.base import Decision, EngineError
from workbench.services.engines.claude import claude_cli
from workbench.services.engines.openai import list_models
from workbench.services.review import reviews
from workbench.services.runtime import hub, runtime
from workbench.services.sessions import comments_prompt, manager, restore
from workbench.services.shell import capture, project_env
from workbench.services.terminal import terminals


@method_decorator(ensure_csrf_cookie, name="dispatch")
class AppView(TemplateView):
    template_name = "index.html"


class LoginThrottle(AnonRateThrottle):
    scope = "login"


@method_decorator(csrf_protect, name="dispatch")
class AuthView(APIView):
    permission_classes = [AllowAny]

    def get_throttles(self) -> list[Any]:
        return [LoginThrottle()] if self.request.method == "POST" else []

    def get(self, request: Request) -> Response:
        return Response(
            {"authenticated": request.user.is_authenticated, "csrf": get_token(request)}
        )

    def post(self, request: Request) -> Response:
        user = authenticate(
            request,
            username=str(request.data.get("username", "")),
            password=str(request.data.get("password", "")),
        )
        if user is None:
            return Response({"detail": "Nome utente o password errati."}, status=400)
        login(request, user)
        return Response({"authenticated": True, "csrf": get_token(request)})

    def delete(self, request: Request) -> Response:
        logout(request)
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

    def perform_destroy(self, provider: Provider) -> None:
        if provider.tasks.exists():
            raise WorkbenchError(
                "Alcuni task usano questo provider: prima elimina o cambia quelli."
            )
        if provider.is_default:
            raise WorkbenchError("Prima scegli un altro provider predefinito.")
        vault.put(provider.pk, "")
        provider.delete()

    @action(detail=True, methods=["get"])
    def models(self, request: Request, pk: str) -> Response:
        provider = self.get_object()
        if provider.kind == Provider.Kind.SUBSCRIPTION:
            return Response(["opus", "sonnet", "haiku"])
        base = provider.base_url.rstrip("/")
        if provider.kind == Provider.Kind.ANTHROPIC:
            return Response(["opus", "sonnet", "haiku"])
        if provider.kind == Provider.Kind.ANTHROPIC_COMPATIBLE and not base.endswith("/v1"):
            base = f"{base}/v1"
        try:
            return Response(runtime.run(list_models(base, vault.get(provider.pk))))
        except EngineError as error:
            raise WorkbenchError(str(error)) from error


def discard(task: Task) -> None:
    """Close a task. The project folder and its branches are never removed."""
    manager.stop(task.pk)
    debugger.stop(task.pk)
    terminals.close(task.pk)
    containers.forget(task)
    git.remove_worktree(task)
    task.delete()


class ProjectViewSet(viewsets.ModelViewSet):
    queryset = Project.objects.all()
    serializer_class = ProjectSerializer

    def perform_destroy(self, project: Project) -> None:
        if project.tasks.filter(in_place=False).exists():
            raise WorkbenchError(
                "Prima elimina i task del progetto. I tuoi file non vengono toccati."
            )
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

    @action(detail=True, methods=["get"])
    def interpreters(self, request: Request, pk: str) -> Response:
        return Response(interpreters.available(self.get_object()))

    @action(detail=True, methods=["get"])
    def agents(self, request: Request, pk: str) -> Response:
        found = agents.available(self.get_object().path)
        return Response(
            [
                {"name": item.name, "description": item.description, "source": item.source}
                for item in found
            ]
        )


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
            raise WorkbenchError("Il modello sta lavorando: aspetta o fermalo.")
        if task.check_runs.filter(status=CheckRun.Status.RUNNING).exists():
            raise WorkbenchError("Aspetta la fine delle verifiche in corso.")

    # --- lifecycle -------------------------------------------------------------
    def create(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        serializer = self.get_serializer(data=request.data)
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
                raise WorkbenchError(f"La preparazione del worktree è fallita:\n{detail}")
        if prompt:
            manager.send(task, prompt)
        hub.publish({"type": "tasks"})
        return Response({"id": task.pk}, status=status.HTTP_201_CREATED)

    def perform_update(self, serializer: Any) -> None:
        old = serializer.instance
        engine_changed = "provider" in serializer.validated_data and (
            serializer.validated_data["provider"] != old.provider
        )
        if engine_changed:
            self._idle(old)
            # Sessions belong to one engine and account: the next turn starts a fresh one.
            serializer.save(
                session_id="", history=[], model=serializer.validated_data.get("model", "")
            )
        else:
            serializer.save()
        hub.task_changed(old.pk)

    def perform_destroy(self, task: Task) -> None:
        discard(task)
        hub.publish({"type": "tasks"})

    # --- conversation ------------------------------------------------------------
    @action(detail=True, methods=["post"])
    def messages(self, request: Request, pk: str) -> Response:
        text = str(request.data.get("text", "")).strip()
        if not text:
            raise WorkbenchError("Scrivi un messaggio.")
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
            raise WorkbenchError("Questo agente non si può fermare da solo: ferma il task.")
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
                raise WorkbenchError("Non ci sono commenti da inviare.")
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
            raise WorkbenchError("Scrivi il messaggio di commit.")
        current = gate(task)
        if not current["ready"]:
            raise WorkbenchError("Il task non è approvabile: controlla verifiche e commenti.")
        if request.data.get("tree") != current["tree"]:
            raise WorkbenchError("Il codice è cambiato da quando lo hai letto: rivedi il diff.")
        amend = request.data.get("amend") is True
        paths = request.data.get("paths")
        if task.in_place:
            repository.refuse_markers(task)
            unfinished = bool(repository.operation(task))
            amend = amend and not unfinished
            if unfinished and paths is not None:
                paths = sorted({*paths, *repository.conflicts(task)})
            if amend and git.is_pushed(task):
                raise WorkbenchError("L'ultimo commit è già sul remoto: fanne uno nuovo.")
        else:
            amend, paths, unfinished = False, None, False
        if paths is not None and not paths:
            raise WorkbenchError("Scegli almeno un file.")
        # An in-place task keeps no draft: the next commit starts from an empty message.
        task.commit_message = "" if task.in_place else message
        task.commit_sha = git.commit(task, message, paths, amend=amend, unfinished=unfinished)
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
            raise WorkbenchError("Il branch di un task è suo: apri la cartella del progetto.")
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
                history.remember(task, path, "rinomina")
                target = str(request.data.get("to", ""))
                if request.data.get("imports") is True:
                    refactoring.move_file(task, path, target)
                else:
                    modules.rename_file(task.worktree, path, target)
            elif name == "delete":
                history.remember(task, path, "eliminazione")
                modules.delete_file(task.worktree, path)
            else:
                raise WorkbenchError("Azione sui file sconosciuta.")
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
            history.remember(task, path, "modifiche nell'editor", always=False)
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
                    raise WorkbenchError("Azione sconosciuta.")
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
            raise WorkbenchError("Definizione non trovata nel progetto.")
        return Response(found)

    @action(detail=True, methods=["post"], url_path="open-ide")
    def open_ide(self, request: Request, pk: str) -> Response:
        if request.META.get("REMOTE_ADDR") not in {"127.0.0.1", "::1"}:
            raise WorkbenchError("Si può aprire l'IDE solo dalla macchina dove gira Banco.")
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
            raise WorkbenchError(f"Non riesco ad avviare: {command}") from error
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
                raise WorkbenchError("Azione di debug sconosciuta.")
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
