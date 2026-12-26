import os
from typing import Any

from django.core.management.base import BaseCommand

from workbench.services.engines.claude import claude_cli


class Command(BaseCommand):
    help = "Sign in to Claude with the CLI that Banco uses."

    def handle(self, *args: Any, **options: Any) -> None:
        cli = claude_cli()
        os.execvp(cli, [cli, "auth", "login"])
