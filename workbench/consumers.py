"""The single WebSocket: change notifications out, terminal input in."""

import asyncio
from typing import Any

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from workbench.models import Task
from workbench.services.runtime import hub, runtime
from workbench.services.terminal import terminals


class WorkbenchConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self) -> None:
        if not self.scope["user"].is_authenticated:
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

    async def _send_all(self) -> None:
        while True:
            await self.send_json(await self._outbox.get())

    async def receive_json(self, content: dict[str, Any], **kwargs: Any) -> None:
        kind, task_id = content.get("type"), content.get("task")
        if not isinstance(task_id, int):
            return
        if kind == "terminal.open":
            task = await database_sync_to_async(
                Task.objects.select_related("project").filter(pk=task_id).first
            )()
            if task is None:
                return
            opened = runtime.submit(terminals.open(task.pk, task.worktree, task.project.path))
            terminal = await asyncio.wrap_future(opened)
            self._outbox.put_nowait(
                {
                    "type": "terminal_replay",
                    "task": task_id,
                    "data": terminal.buffer.decode("latin-1"),
                }
            )
        elif terminal := terminals.get(task_id):
            if kind == "terminal.input":
                await asyncio.wrap_future(
                    runtime.submit(terminal.write(str(content.get("data", "")).encode()))
                )
            elif kind == "terminal.resize":
                rows, columns = int(content.get("rows", 24)), int(content.get("columns", 80))
                terminal.resize(min(max(rows, 2), 500), min(max(columns, 2), 1000))
