"""The HTTP client: a request leaves from the server, so no CORS and the network of the project."""

import asyncio
import contextlib
import json
import time
from typing import Any

import httpx
from django.utils.translation import gettext as _

from workbench.errors import WorkbenchError
from workbench.services.runtime import runtime
from workbench.text import storable

SILENCE = 30  # Seconds without a byte.
TOTAL = 300  # Seconds in all: an answer that never ends would hold the window.
MARGIN = 30  # Seconds more for the loop, to say that the time is over.
READ = 5_000_000  # Bytes.
SHOWN = 500_000  # Characters.


def send(method: str, url: str, headers: dict[str, str], body: str) -> dict[str, Any]:
    """`cut` says why the body is not whole: "size", "time", or nothing."""
    started = time.monotonic()
    try:
        content = body.encode() or None
        if not 0 <= (httpx.URL(url).port or 0) <= 65535:  # The loop raises it in a group.
            raise httpx.InvalidURL("port must be 0-65535")
        work = runtime.submit(_exchange(method, url, headers, content))
        response, data, cut = work.result(TOTAL + MARGIN)
    except TimeoutError as error:  # The loop is stuck: the request must not leave later.
        work.cancel()
        raise WorkbenchError(_("The server did not answer in time.")) from error
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as error:
        raise WorkbenchError(_("Request failed: {error}").format(error=error)) from error
    ms = round((time.monotonic() - started) * 1000)
    # Here and not on the loop: terminals and agents would wait for a long text.
    text = storable(_text(response, data, whole=not cut))
    return {
        "status": response.status_code,
        "reason": response.reason_phrase,
        "ms": ms,
        "headers": dict(response.headers),
        "body": text[:SHOWN],
        "cut": cut or ("size" if len(text) > SHOWN else ""),
    }


async def _exchange(
    method: str, url: str, headers: dict[str, str], content: bytes | None
) -> tuple[httpx.Response, bytes, str]:
    """The response, what was read of its body, and why that is not all."""
    data, response = bytearray(), None
    client = httpx.AsyncClient(timeout=SILENCE, follow_redirects=False)
    try:
        async with (
            asyncio.timeout(TOTAL),
            client,
            client.stream(method, url, headers=headers, content=content) as response,
        ):
            cut = await _read(response, data)
    except (TimeoutError, httpx.TimeoutException) as error:
        if response is None:
            raise WorkbenchError(_("The server did not answer in time.")) from error
        cut = "time"
    return response, bytes(data), cut


async def _read(response: httpx.Response, data: bytearray) -> str:
    """Fills `data`, which keeps what arrived when the time ends."""
    async for chunk in response.aiter_bytes():
        data.extend(chunk)
        if len(data) > READ:
            return "size"
    return ""


def _text(response: httpx.Response, data: bytes, whole: bool) -> str:
    if "json" in response.headers.get("content-type", ""):
        with contextlib.suppress(ValueError, RecursionError):
            return json.dumps(json.loads(data), indent=2, ensure_ascii=False)
    try:
        text = data.decode(response.encoding or "utf-8", "replace")
    except (LookupError, UnicodeError):  # Python knows the name, but it does not write text.
        text = data.decode("utf-8", "replace")
    # A letter of two bytes may be cut in the middle: it is left out.
    return text if whole else text.removesuffix("\ufffd")
