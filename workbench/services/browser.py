"""A headless browser for the agents, limited to pages served by this machine."""

import asyncio
import base64
import contextlib
import json
import shutil
import tempfile
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.utils.translation import gettext as _
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from workbench.errors import WorkbenchError
from workbench.services.integrations import LOCAL_HOSTS
from workbench.services.shell import ends_with_banco, kill_group

MAC_BROWSERS = (
    "Google Chrome.app/Contents/MacOS/Google Chrome",
    "Chromium.app/Contents/MacOS/Chromium",
    "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "Brave Browser.app/Contents/MacOS/Brave Browser",
)
NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")
# Nothing but this machine resolves: a page cannot send anything elsewhere.
ONLY_LOCAL = "MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1, EXCLUDE [::1]"
FIND = r"""
(target) => {
  const seen = (e) => e && e.getClientRects().length > 0;
  let found = null;
  try { found = [...document.querySelectorAll(target)].find(seen); } catch { /* not a selector */ }
  if (found) return found;
  const text = target.trim().toLowerCase();
  const label = [...document.querySelectorAll("label")]
    .find((e) => e.innerText.trim().toLowerCase() === text);
  if (label?.control) return label.control;
  const all = [...document.querySelectorAll(
    "button, a, input, textarea, select, summary, [role], [onclick], label")];
  const names = (e) => [e.innerText, e.value, e.getAttribute("aria-label"),
    e.getAttribute("placeholder"), e.getAttribute("name")]
    .filter((v) => typeof v === "string").map((v) => v.trim().toLowerCase());
  return all.find((e) => seen(e) && names(e).includes(text))
    ?? all.find((e) => seen(e) && names(e).some((v) => v.includes(text))) ?? null;
}
"""
CLICK = "(target) => { const e = (%s)(target); if (!e) return false; e.click(); return true; }"
FILL = """(target, text) => {
  const e = (%s)(target); if (!e) return false;
  e.focus();
  const kind = e instanceof HTMLTextAreaElement ? HTMLTextAreaElement
    : e instanceof HTMLSelectElement ? HTMLSelectElement : HTMLInputElement;
  Object.getOwnPropertyDescriptor(kind.prototype, "value").set.call(e, text);
  e.dispatchEvent(new Event("input", {bubbles: true}));
  e.dispatchEvent(new Event("change", {bubbles: true}));
  return true;
}"""


def executable() -> str:
    if settings.BANCO_BROWSER:
        return settings.BANCO_BROWSER
    for base in (Path("/Applications"), Path.home() / "Applications"):
        for name in MAC_BROWSERS:
            if (base / name).is_file():
                return str(base / name)
    if found := next(filter(None, map(shutil.which, NAMES)), None):
        return found
    raise WorkbenchError(_("Chrome, Chromium, Edge or Brave must be installed on this machine."))


def local_url(value: str) -> str:
    parts = urlsplit(value.strip())
    if parts.scheme not in {"http", "https"} or parts.hostname not in LOCAL_HOSTS:
        raise WorkbenchError("Only pages on localhost are allowed.")
    return value.strip()


class Page:
    """One tab, driven through the DevTools protocol."""

    def __init__(self) -> None:
        self._process: asyncio.subprocess.Process | None = None
        self._profile = ""
        self._socket: ClientConnection | None = None
        self._reading: asyncio.Task[None] | None = None
        self._sequence = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._session = ""
        self._loaded = asyncio.Event()
        self.problems: deque[str] = deque(maxlen=50)

    async def start(self) -> None:
        self._profile = tempfile.mkdtemp(prefix="banco-browser-")
        self._process = await asyncio.create_subprocess_exec(
            executable(),
            "--headless=new",
            "--remote-debugging-port=0",
            f"--user-data-dir={self._profile}",
            f"--host-resolver-rules={ONLY_LOCAL}",
            # A proxy would resolve names on its own, around the rule above.
            "--no-proxy-server",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-extensions",
            "--window-size=1280,900",
            *settings.BANCO_BROWSER_FLAGS,
            "about:blank",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        ends_with_banco(self._process)
        try:
            await self._open(await self._endpoint())
        except BaseException:
            await self.close()
            raise

    async def _endpoint(self) -> str:
        assert self._process
        port_file = Path(self._profile, "DevToolsActivePort")
        for _try in range(150):
            if self._process.returncode is not None:
                raise WorkbenchError(_("The browser closed as soon as it started."))
            with contextlib.suppress(OSError, ValueError):
                port, path = port_file.read_text().split()
                return f"ws://127.0.0.1:{port}{path}"
            await asyncio.sleep(0.1)
        raise WorkbenchError(_("The browser is not responding."))

    async def _open(self, endpoint: str) -> None:
        self._socket = await connect(endpoint, max_size=60_000_000, proxy=None)
        self._reading = asyncio.create_task(self._read(self._socket))
        targets = (await self.send("Target.getTargets"))["targetInfos"]
        page = next(item["targetId"] for item in targets if item["type"] == "page")
        attached = await self.send("Target.attachToTarget", targetId=page, flatten=True)
        self._session = attached["sessionId"]
        for domain in ("Page", "Runtime", "Network", "Log"):
            await self.send(f"{domain}.enable")

    async def send(self, method: str, **params: Any) -> dict[str, Any]:
        if self._socket is None:
            raise WorkbenchError(_("The browser is closed."))
        self._sequence += 1
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[self._sequence] = future
        message: dict[str, Any] = {"id": self._sequence, "method": method, "params": params}
        if self._session:
            message["sessionId"] = self._session
        await self._socket.send(json.dumps(message))
        answer = await asyncio.wait_for(future, 30)
        if "error" in answer:
            raise WorkbenchError(answer["error"].get("message", method))
        return answer["result"]

    async def _read(self, socket: ClientConnection) -> None:
        with contextlib.suppress(ConnectionClosed):
            async for raw in socket:
                message = json.loads(raw)
                if future := self._pending.pop(message.get("id", 0), None):
                    if not future.done():
                        future.set_result(message)
                else:
                    self._event(message.get("method", ""), message.get("params", {}))
        for future in self._pending.values():
            if not future.done():
                future.set_exception(WorkbenchError(_("The browser closed.")))

    def _event(self, name: str, body: dict[str, Any]) -> None:
        if name == "Page.loadEventFired":
            self._loaded.set()
        elif name == "Runtime.exceptionThrown":
            detail = body["exceptionDetails"]
            text = (detail.get("exception") or {}).get("description") or detail.get("text", "")
            self.problems.append(f"Uncaught: {text[:500]}")
        elif name == "Runtime.consoleAPICalled" and body["type"] in {"error", "warning"}:
            parts = [str(arg.get("value", arg.get("description", ""))) for arg in body["args"]]
            self.problems.append(f"console.{body['type']}: {' '.join(parts)[:500]}")
        elif name == "Network.responseReceived" and body["response"]["status"] >= 400:
            answer = body["response"]
            self.problems.append(f"HTTP {answer['status']}: {answer['url'][:300]}")
        elif name == "Network.loadingFailed" and not body.get("canceled"):
            self.problems.append(f"Request failed: {body.get('errorText', '')}")

    async def run(self, function: str, *arguments: Any) -> Any:
        call = f"({function})({', '.join(json.dumps(item) for item in arguments)})"
        result = await self.send(
            "Runtime.evaluate", expression=call, returnByValue=True, awaitPromise=True
        )
        if "exceptionDetails" in result:
            raise WorkbenchError(_("The script in the page failed."))
        return result["result"].get("value")

    async def open(self, url: str) -> None:
        self.problems.clear()
        self._loaded.clear()
        result = await self.send("Page.navigate", url=local_url(url))
        if problem := result.get("errorText"):
            raise WorkbenchError(_("The page does not open: {problem}").format(problem=problem))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._loaded.wait(), 20)
        await self.settle()

    async def settle(self) -> None:
        """Let the page react: a click may start requests and redraws."""
        await asyncio.sleep(0.6)

    async def click(self, target: str) -> None:
        if not await self.run(CLICK % FIND, target):
            raise WorkbenchError(f"Nothing visible matches: {target}")
        await self.settle()

    async def fill(self, target: str, text: str) -> None:
        if not await self.run(FILL % FIND, target, text):
            raise WorkbenchError(f"Nothing visible matches: {target}")

    async def look(self) -> str:
        where = await self.run("() => location.href")
        title = await self.run("() => document.title")
        body = await self.run("() => document.body ? document.body.innerText : ''")
        lines = [f"Page: {where}", f"Title: {title}", "", str(body)[:8000]]
        if self.problems:
            lines += ["", "Problems seen by the browser:", *self.problems]
        return "\n".join(lines)

    async def picture(self) -> bytes:
        shot = await self.send("Page.captureScreenshot", format="png")
        return base64.b64decode(shot["data"])

    async def close(self) -> None:
        if self._socket:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._socket.close(), 3)
            self._socket = None
        if self._reading:
            self._reading.cancel()
        if self._process and self._process.returncode is None:
            kill_group(self._process)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._process.wait(), 5)
        if self._profile:
            await asyncio.to_thread(shutil.rmtree, self._profile, ignore_errors=True)
