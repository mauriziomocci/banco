"""What Banco started ends with it: each program has its own group, so nobody else would end it."""

import os
import subprocess
import sys

from tests.conftest import wait_for

SERVER = """
import os, sys, threading
import django
django.setup()
from workbench.services.runtime import runtime
from workbench.services.shell import stream
said = threading.Event()
def on_output(text):
    print(text, end="", flush=True)
    said.set()
runtime.submit(stream("echo $$; exec sleep 300", "/", dict(os.environ), on_output))
said.wait(10)
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_a_running_program_ends_with_banco(tmp_path) -> None:
    env = os.environ | {"DJANGO_SETTINGS_MODULE": "config.settings", "BANCO_HOME": str(tmp_path)}
    server = subprocess.run(
        [sys.executable, "-c", SERVER], env=env, capture_output=True, text=True, timeout=30
    )
    program = int(server.stdout.split()[0])
    try:
        wait_for(lambda: not alive(program), timeout=3)
    finally:
        if alive(program):
            os.kill(program, 9)
