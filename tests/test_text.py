"""Half an emoji is valid JSON, and neither a database nor a request can hold it."""

import pytest
from django.apps import apps
from django.db import models

from workbench.models import AgentRun

pytestmark = pytest.mark.django_db(transaction=True)


def test_every_text_of_the_database_can_hold_half_an_emoji() -> None:
    """A new field that does not is an error 500 on the day somebody writes one there."""
    texts = (models.CharField, models.TextField, models.JSONField)
    loose = [
        str(field)
        for model in apps.get_app_config("workbench").get_models()
        for field in model._meta.concrete_fields
        if isinstance(field, texts) and not field.choices and not hasattr(field, "storable")
    ]
    assert loose == []


def test_half_an_emoji_is_saved_whoever_writes_it(task) -> None:
    run = AgentRun.objects.create(task=task, call_id="a", name="\ud83d", activity="\ud83d" * 300)
    assert (run.name, len(run.activity)) == (r"\ud83d", 300)
    AgentRun.objects.filter(name="\ud83d").update(description="\ud83d")
    run.refresh_from_db()
    assert run.description == r"\ud83d"
    task.ticket = {"\ud83d": ["\ud83d"]}
    task.save()
    task.refresh_from_db()
    assert task.ticket == {r"\ud83d": [r"\ud83d"]}
