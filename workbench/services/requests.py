"""The HTTP client: a request leaves from the server, so no CORS and the network of the project."""

import asyncio
import codecs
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
READ = 5_000_000  # Bytes.
SHOWN = 500_000  # Characters.


def send(method: str, url: str, headers: dict[str, str], body: str) -> dict[str, Any]:
    """`cut` says why the body is not whole: "size", "time", or nothing."""
    started = time.monotonic()
    try:
        content = body.encode() or None
        exchange = _exchange(method, url, headers, content)
        response, data, cut = runtime.run(exchange, timeout=TOTAL + 30)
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
            async for chunk in response.aiter_bytes():
                data += chunk
                if len(data) > READ:
                    return response, bytes(data), "size"
    except (TimeoutError, httpx.TimeoutException) as error:
        if response is None:
            raise WorkbenchError(_("The server did not answer in time.")) from error
        return response, bytes(data), "time"
    return response, bytes(data), ""


def _text(response: httpx.Response, data: bytes, whole: bool) -> str:
    if "json" in response.headers.get("content-type", ""):
        with contextlib.suppress(ValueError, RecursionError):
            return json.dumps(json.loads(data), indent=2, ensure_ascii=False)
    # A letter of two bytes may be cut in the middle: it is left out.
    decoder = codecs.getincrementaldecoder(response.encoding or "utf-8")("replace")
    return decoder.decode(data, final=whole)
