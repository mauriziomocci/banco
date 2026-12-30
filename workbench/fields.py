"""Fields that can hold every text, half an emoji included, whoever writes it and however.

The names are those of Django also in the migrations: the database does not change.
"""

from typing import Any

from django.db import models

from workbench.text import storable


class Storable:
    def storable(self, value: Any) -> Any:
        held = storable(value)
        # An escape is longer than what it stands for: the limit of the column still holds.
        return held[: self.max_length] if isinstance(held, str) and held != value else held

    def get_prep_value(self, value: Any) -> Any:
        return self.storable(super().get_prep_value(value))

    def pre_save(self, instance: models.Model, add: bool) -> Any:
        """The object in hand says what the database says."""
        value = self.storable(super().pre_save(instance, add))
        setattr(instance, self.attname, value)
        return value

    def deconstruct(self) -> tuple[str, str, list[Any], dict[str, Any]]:
        name, _path, args, options = super().deconstruct()
        return name, f"django.db.models.{type(self).__name__}", args, options


class CharField(Storable, models.CharField):
    pass


class TextField(Storable, models.TextField):
    pass


class URLField(Storable, models.URLField):
    pass


class JSONField(Storable, models.JSONField):
    pass
