"""The wave-2 keys of ``config/guardrails.yaml`` and their shipped defaults."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_kit.guardrails.loader import GuardrailsConfig, load_guardrails_config

ROOT = Path(__file__).parents[3]
SHIPPED = ROOT / "config" / "guardrails.yaml"


def test_the_shipped_file_still_equals_the_code_defaults() -> None:
    assert load_guardrails_config(SHIPPED) == GuardrailsConfig()


def test_the_documented_wave_two_defaults() -> None:
    config = load_guardrails_config(SHIPPED)

    assert config.retention_days == 365
    assert config.max_requeue_attempts == 3
    assert config.error_rate_window_minutes == 10
    assert config.error_rate_threshold == 5
    assert config.alert_recipient == "human-inbox"
    assert config.model_review_enabled is False
    assert config.prices_need_confirmation_phrase
    assert config.pii_patterns
    assert config.prompt_injection_patterns


@pytest.mark.parametrize(
    "key",
    [
        "retention_days",
        "max_requeue_attempts",
        "error_rate_window_minutes",
        "error_rate_threshold",
    ],
)
def test_the_new_limits_must_be_positive(key: str) -> None:
    with pytest.raises(ValidationError):
        GuardrailsConfig(**{key: 0})
