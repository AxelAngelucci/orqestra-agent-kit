"""Shared pytest configuration.

Every test runs isolated from the developer environment: no variable from the real
shell or from a local ``.env`` file may leak into ``Settings``.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from agent_kit.config import Settings, get_settings


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Remove every ``Settings`` environment variable and reset the settings cache."""
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
