"""``config/guardrails.yaml`` loading: the shipped file is the source of the defaults."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from agent_kit.guardrails.loader import (
    DEFAULT_MAX_REPLIES_PER_CONVERSATION,
    DEFAULT_MAX_REPLIES_PER_CUSTOMER_PER_DAY,
    DEFAULT_MAX_REPLY_CHARS,
    GuardrailsConfig,
    load_guardrails_config,
)

ROOT = Path(__file__).parents[3]
SHIPPED = ROOT / "config" / "guardrails.yaml"


class TestShippedFile:
    def test_the_shipped_file_equals_the_code_defaults(self) -> None:
        assert load_guardrails_config(SHIPPED) == GuardrailsConfig()

    def test_the_shipped_file_carries_the_documented_defaults(self) -> None:
        config = load_guardrails_config(SHIPPED)

        assert (
            config.max_replies_per_customer_per_day
            == DEFAULT_MAX_REPLIES_PER_CUSTOMER_PER_DAY
            == 30
        )
        assert config.max_replies_per_conversation == DEFAULT_MAX_REPLIES_PER_CONVERSATION == 200
        assert config.max_reply_chars == DEFAULT_MAX_REPLY_CHARS == 4096
        assert config.llm_timeout_seconds == 30
        assert config.max_model_calls_per_day == 2000
        assert config.blocked_contacts == []
        assert "salud" in config.off_topic_keywords
        assert "no soy un bot" in config.honesty_denial_phrases

    def test_the_shipped_settings_path_points_at_the_file(self) -> None:
        from agent_kit.config import Settings

        assert Settings(_env_file=None).guardrails_config_path == "config/guardrails.yaml"


class TestLoading:
    def test_a_partial_file_keeps_the_other_defaults(self, tmp_path: Path) -> None:
        path = tmp_path / "guardrails.yaml"
        path.write_text(
            "max_replies_per_customer_per_day: 5\nblocked_contacts:\n  - '+54911'\n",
            encoding="utf-8",
        )

        config = load_guardrails_config(path)

        assert config.max_replies_per_customer_per_day == 5
        assert config.blocked_contacts == ["+54911"]
        assert config.max_reply_chars == DEFAULT_MAX_REPLY_CHARS

    def test_an_empty_file_is_the_default_config(self, tmp_path: Path) -> None:
        path = tmp_path / "guardrails.yaml"
        path.write_text("", encoding="utf-8")

        assert load_guardrails_config(path) == GuardrailsConfig()

    def test_a_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            load_guardrails_config(tmp_path / "nope.yaml")

    def test_an_unknown_key_is_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "guardrails.yaml"
        path.write_text("max_reply_char: 10\n", encoding="utf-8")

        with pytest.raises(ValidationError):
            load_guardrails_config(path)

    def test_a_non_mapping_file_is_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "guardrails.yaml"
        path.write_text("- just\n- a list\n", encoding="utf-8")

        with pytest.raises(ValueError):
            load_guardrails_config(path)

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("max_replies_per_customer_per_day", 0),
            ("max_replies_per_conversation", -1),
            ("max_reply_chars", 0),
            ("llm_timeout_seconds", 0),
            ("max_model_calls_per_day", 0),
        ],
    )
    def test_limits_must_be_positive(self, key: str, value: int) -> None:
        with pytest.raises(ValidationError):
            GuardrailsConfig(**{key: value})

    def test_the_keyword_lists_are_independent_per_instance(self) -> None:
        first = GuardrailsConfig()
        second = GuardrailsConfig()
        first.abuse_keywords.append("extra")

        assert "extra" not in second.abuse_keywords
