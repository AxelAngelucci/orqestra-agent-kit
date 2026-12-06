"""LangSmith tracing is configured only when it is asked for and possible."""

from __future__ import annotations

import os

import pytest

from agent_kit.config import Settings
from agent_kit.observability.tracing import configure_tracing, tracing_enabled


@pytest.fixture(autouse=True)
def clean_tracing_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "LANGCHAIN_TRACING_V2",
        "LANGSMITH_TRACING",
        "LANGCHAIN_API_KEY",
        "LANGSMITH_API_KEY",
        "LANGCHAIN_PROJECT",
        "LANGSMITH_PROJECT",
        "LANGCHAIN_ENDPOINT",
        "LANGSMITH_ENDPOINT",
    ):
        monkeypatch.delenv(name, raising=False)


def test_tracing_is_disabled_when_the_flag_is_off() -> None:
    settings = Settings(langsmith_tracing=False, langsmith_api_key="lsv2-secret")

    assert configure_tracing(settings) is False
    assert tracing_enabled() is False


def test_tracing_is_disabled_without_an_api_key() -> None:
    settings = Settings(langsmith_tracing=True, langsmith_api_key=None)

    assert configure_tracing(settings) is False
    assert tracing_enabled() is False


def test_tracing_sets_the_langsmith_environment_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        langsmith_tracing=True,
        langsmith_api_key="lsv2-secret",
        langsmith_project="agent-kit-tests",
        langsmith_endpoint="https://smith.example.com",
    )

    assert configure_tracing(settings) is True

    assert tracing_enabled() is True
    assert os.environ["LANGCHAIN_TRACING_V2"] == "true"
    assert os.environ["LANGCHAIN_PROJECT"] == "agent-kit-tests"
    assert os.environ["LANGCHAIN_ENDPOINT"] == "https://smith.example.com"
    assert os.environ["LANGCHAIN_API_KEY"] == "lsv2-secret"


def test_refuses_to_leak_the_secret_in_settings_repr() -> None:
    settings = Settings(langsmith_tracing=True, langsmith_api_key="lsv2-secret")

    assert "lsv2-secret" not in repr(settings)
