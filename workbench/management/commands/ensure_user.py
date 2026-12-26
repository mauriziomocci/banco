import os
import sys
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create the first user: from BANCO_USER and BANCO_PASSWORD, or by asking."

    def handle(self, *args: Any, **options: Any) -> None:
        users = get_user_model().objects
        if users.exists():
            return
        username, password = os.environ.get("BANCO_USER"), os.environ.get("BANCO_PASSWORD")
        if username and password:
            try:
                validate_password(password)
            except ValidationError as error:
                raise CommandError(" ".join(error.messages)) from error
            users.create_superuser(username, password=password)
        elif settings.BANCO_SIGNUP:
            self.stdout.write("Primo avvio: crea il tuo account nella pagina di Banco.")
        elif sys.stdin.isatty():
            self.stdout.write("Primo avvio: crea il tuo utente di Banco.")
            call_command("createsuperuser", email="")
        else:
            raise CommandError("Primo avvio: imposta BANCO_USER e BANCO_PASSWORD.")
