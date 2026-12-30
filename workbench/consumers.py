"""The single WebSocket: change notifications out, terminal input in."""

import asyncio
import contextlib
import logging
import time
from importlib import import_module
from typing import Any
from urllib.parse import urlsplit

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.security.websocket import WebsocketDenier
from django.conf import settings
from django.contrib.auth import get_user
from django.http import HttpRequest
from django.http.request import split_domain_port, validate_host
from django.utils import translation

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services import language
from workbench.services.runtime import hub, runtime
from workbench.services.terminal import terminals

logger = logging.getLogger(__name__)
# A session may also end elsewhere: it expires, or the password changes from the command line.
RECHECK_SECONDS = 30


def signed_in(session_key: str | None) -> bool:
    """Read the session again: the one of the connection says how things were at the start."""
    request = HttpRequest()
    request.session = import_module(settings.SESSION_ENGINE).SessionStore(session_key)
    return get_user(request).is_authenticated


def own_pages_only(application: Any) -> Any:
    """Let in the pages of this Banco: same host and same port, or an origin the user trusts.

    The host alone is not enough. Cookies do not know ports, so a page of any other server of this
    machine carries the session of Banco, and here a connection means a shell.
    """

    async def guard(scope: dict[str, Any], receive: Any, send: Any) -> Any:
        headers = {name: value.decode("latin-1").lower() for name, value in scope["headers"]}
        origin, host = headers.get(b"origin", ""), headers.get(b"host", "")
        known = validate_host(split_domain_port(host)[0], settings.ALLOWED_HOSTS)
        if origin in settings.CSRF_TRUSTED_ORIGINS or (known and urlsplit(origin).netloc == host):
            return await application(scope, receive, send)
        return await WebsocketDenier()(scope, receive, send)

    return guard


class WorkbenchConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self) -> None:
        # No middleware speaks for a WebSocket: what this connection says follows its own cookie.
        chosen = self.scope.get("cookies", {}).get(settings.LANGUAGE_COOKIE_NAME, "")
        translation.activate(language.supported(chosen))
        self._allowed = await self._still_signed_in()
        if not self._allowed:
            await self.close(code=4401)
            return
        await self.accept()
        self._loop = asyncio.get_running_loop()
        self._outbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._sender = asyncio.create_task(self._send_all())
        hub.subscribe(self._sink)

    async def disconnect(self, code: int) -> None:
        if hasattr(self, "_sender"):
            hub.unsubscribe(self._sink)
            self._sender.cancel()

    def _sink(self, event: dict[str, Any]) -> None:
        if not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._outbox.put_nowait, event)

    async def _still_signed_in(self) -> bool:
        return await database_sync_to_async(signed_in)(self.scope["session"].session_key)

    async def _send_all(self) -> None:
        try:
            await self._relay()
        except Exception:  # taste-exempt: nobody waits for this task, the window would go deaf
            logger.exception("The live connection stopped")
            await self.close(code=1011)
        finally:
            # Whatever ended it, nobody looks at the session any more: no more commands.
            self._allowed = False

    async def _relay(self) -> None:
        checked = time.monotonic()
        while True:
            event = None
            with contextlib.suppress(TimeoutError):
                left = checked + RECHECK_SECONDS - time.monotonic()
                event = await asyncio.wait_for(self._outbox.get(), max(left, 0))
            if event is None or event["type"] == "session":
                self._allowed, checked = await self._still_signed_in(), time.monotonic()
                if not self._allowed:
                    await self.close(code=4401)
                    return
            else:
                await self.send_json(event)

    async def receive_json(self, content: dict[str, Any], **kwargs: Any) -> None:
        if not self._allowed:
            return
        kind, task_id = content.get("type"), content.get("task")
        name = str(content.get("name", ""))[:80]
        if not isinstance(task_id, int):
            return
        if kind == "terminal.list":
            names = terminals.names(task_id)
            self._outbox.put_nowait({"type": "terminals", "task": task_id, "names": names})
        elif kind == "terminal.open" and name:
            await self._open_terminal(task_id, name)
        elif terminal := terminals.get(task_id, name):
            if kind == "terminal.input":
                await asyncio.wrap_future(
                    runtime.submit(terminal.write(str(content.get("data", "")).encode()))
                )
            elif kind == "terminal.resize":
                rows, columns = int(content.get("rows", 24)), int(content.get("columns", 80))
                terminal.resize(min(max(rows, 2), 500), min(max(columns, 2), 1000))
            elif kind == "terminal.close":
                terminal.kill()

    async def _open_terminal(self, task_id: int, name: str) -> None:
        task = await database_sync_to_async(
            Task.objects.select_related("project").filter(pk=task_id).first
        )()
        if task is None:
            return
        opened = runtime.submit(
            terminals.open(task.pk, name, task.worktree, task.project.path, task.docker_name)
        )
        try:
            data = (await asyncio.wrap_future(opened)).buffer.decode("latin-1")
        except WorkbenchError as error:
            data = str(error).encode().decode("latin-1")
        self._outbox.put_nowait(
            {"type": "terminal_replay", "task": task_id, "name": name, "data": data}
        )
