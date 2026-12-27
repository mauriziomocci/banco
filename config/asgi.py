"""ASGI entry point: HTTP, WebSocket and the background runtime share one process."""

import os
import signal
import threading

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
http_application = get_asgi_application()

from channels.auth import AuthMiddlewareStack  # noqa: E402
from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from django.urls import path  # noqa: E402

from workbench.consumers import WorkbenchConsumer, own_pages_only  # noqa: E402
from workbench.services import shell  # noqa: E402
from workbench.services.sessions import manager  # noqa: E402

application = ProtocolTypeRouter(
    {
        "http": http_application,
        "websocket": own_pages_only(
            AuthMiddlewareStack(URLRouter([path("ws/", WorkbenchConsumer.as_asgi())]))
        ),
    }
)

if threading.current_thread() is threading.main_thread() and (
    signal.getsignal(signal.SIGHUP) == signal.SIG_DFL
):
    # Closing the terminal that runs Banco is a stop like the others, not a sudden death.
    signal.signal(signal.SIGHUP, lambda *_: os.kill(os.getpid(), signal.SIGTERM))

shell.sweep_at_exit()
manager.recover()
