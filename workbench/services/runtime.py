"""One background event loop for everything that outlives an HTTP request."""

import asyncio
import atexit
import logging
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from contextvars import Context
from functools import partial
from typing import Any

from channels.db import database_sync_to_async
from django.utils import translation

logger = logging.getLogger(__name__)
in_thread = partial(database_sync_to_async, thread_sensitive=False)


async def _speaking(language: str | None, coroutine: Coroutine[Any, Any, Any]) -> Any:
    """The language is a value of the thread that set it: here it is set again, on the loop."""
    if language:
        translation.activate(language)
    return await coroutine


class Runtime:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        with self._lock:
            if self._loop is None:
                self._loop = asyncio.new_event_loop()
                thread = threading.Thread(target=self._loop.run_forever, name="banco", daemon=True)
                thread.start()
                atexit.register(self._stand_still, self._loop, thread)
            return self._loop

    @staticmethod
    def _stand_still(loop: asyncio.AbstractEventLoop, thread: threading.Thread) -> None:
        """Before the programs end: a session that saw its own die would not be resumed."""
        loop.call_soon_threadsafe(loop.stop)
        thread.join(2)

    def submit(self, coroutine: Coroutine[Any, Any, Any]) -> Future[Any]:
        # An empty context: work must not inherit the thread or lifetime of the calling request.
        work = _speaking(translation.get_language(), coroutine)
        return Context().run(asyncio.run_coroutine_threadsafe, work, self.loop)

    def spawn(self, coroutine: Coroutine[Any, Any, Any]) -> None:
        """Fire and forget, but never lose an error."""

        def report(future: Future[Any]) -> None:
            if not future.cancelled() and (error := future.exception()):
                logger.error("Background job failed", exc_info=error)

        self.submit(coroutine).add_done_callback(report)

    def run(self, coroutine: Coroutine[Any, Any, Any], timeout: float = 30) -> Any:
        """Block the calling (request) thread until the coroutine finishes."""
        return self.submit(coroutine).result(timeout)


class Hub:
    """Fan-out of events to every connected browser, callable from any thread."""

    def __init__(self) -> None:
        self._sinks: set[Callable[[dict[str, Any]], None]] = set()

    def subscribe(self, sink: Callable[[dict[str, Any]], None]) -> None:
        self._sinks.add(sink)

    def unsubscribe(self, sink: Callable[[dict[str, Any]], None]) -> None:
        self._sinks.discard(sink)

    def publish(self, event: dict[str, Any]) -> None:
        for sink in tuple(self._sinks):
            sink(event)

    def task_changed(self, task_id: int) -> None:
        self.publish({"type": "task", "task": task_id})


runtime = Runtime()
hub = Hub()
