"""Agent engines. Each provider kind maps to exactly one of them."""

from workbench.models import Provider
from workbench.services.engines.base import Engine
from workbench.services.engines.claude import ClaudeEngine
from workbench.services.engines.openai import OpenAIEngine


def engine_for(kind: str) -> Engine:
    return OpenAIEngine() if kind == Provider.Kind.OPENAI else ClaudeEngine()
