"""Optional LangSmith tracing.

Tracing is off unless the deployment asks for it *and* provides an API key, so the
boilerplate never phones home by accident. LangChain reads these variables itself,
which is why this module only writes the environment.
"""

from __future__ import annotations

import os

from agent_kit.config import Settings

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def configure_tracing(settings: Settings) -> bool:
    """Enable LangSmith tracing when it is requested and possible.

    Returns:
        ``True`` when tracing was enabled, ``False`` when it is off.
    """
    if not settings.langsmith_tracing or settings.langsmith_api_key is None:
        return False

    api_key = settings.langsmith_api_key.get_secret_value()
    os.environ["LANGCHAIN_TRACING_V2"] = "true"
    os.environ["LANGCHAIN_PROJECT"] = settings.langsmith_project
    os.environ["LANGCHAIN_ENDPOINT"] = settings.langsmith_endpoint
    os.environ["LANGCHAIN_API_KEY"] = api_key
    return True


def tracing_enabled() -> bool:
    """Whether LangChain tracing is active in this process."""
    return os.environ.get("LANGCHAIN_TRACING_V2", "").strip().lower() in _TRUTHY


__all__ = ["configure_tracing", "tracing_enabled"]
