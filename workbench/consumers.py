"""The single WebSocket: change notifications out, terminal input in."""

import asyncio
import contextlib
import time
from importlib import import_module
from typing import Any

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.conf import settings
from django.contrib.auth import get_user
from django.http import HttpRequest

from workbench.errors import WorkbenchError
from workbench.models import Task
from workbench.services.runtime import hub, runtime
from workbench.services.terminal import terminals

# A session may also end elsewhere: it expires, or the password changes from the command line.
RECHECK_SECONDS = 30


def signed_in(session_key: str | None) -> bool:
    """Read the session again: the one of the connection says how things were at the start."""
    request = HttpRequest()
    request.session = import_module(settings.SESSION_ENGINE).SessionStore(session_key)
    return get_user(request).is_authenticated


class WorkbenchConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self) -> None:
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
        opened = runtime.submit(terminals.open(task.pk, name, task.worktree, task.project.path))
        try:
            data = (await asyncio.wrap_future(opened)).buffer.decode("latin-1")
        except WorkbenchError as error:
            data = str(error).encode().decode("latin-1")
        self._outbox.put_nowait(
            {"type": "terminal_replay", "task": task_id, "name": name, "data": data}
        )
