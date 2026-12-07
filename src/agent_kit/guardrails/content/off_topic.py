"""Inbound: sensitive topics the business does not advise on.

``off_topic_keywords`` defaults to health, finance and legal terms: things a business
agent must not answer with a guess. The rule matches the customer text and escalates
with the standard handoff, so the customer reads the natural handoff phrase and a
person continues.

Deterministic detection keeps it cheap and auditable; a model-based classifier would
recognise the same topic asked without the keyword (wave 2, see
``docs/guardrails.md``).
"""

from __future__ import annotations

from collections.abc import Sequence

from agent_kit.guardrails.base import GuardrailDecision, handoff, permit
from agent_kit.guardrails.content.keywords import KeywordSet
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
OFF_TOPIC = "off_topic"

#: Reason recorded when the customer asks about a topic the business avoids.
OFF_TOPIC_DETECTED = "off_topic"


class OffTopic:
    """Inbound: a sensitive question goes to a person instead of the model."""

    name = OFF_TOPIC

    def __init__(self, keywords: Sequence[str] = ()) -> None:
        self._keywords = KeywordSet(keywords)

    @property
    def keywords(self) -> tuple[str, ...]:
        """The configured keywords, as written in the YAML file."""
        return self._keywords.entries

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Hand off when the batch touches a topic outside the business scope."""
        if self._keywords.match(context.inbound_text()) is not None:
            return handoff(self.name, OFF_TOPIC_DETECTED, severity="warning")
        return permit(self.name, reason="in_scope")


__all__ = ["OFF_TOPIC", "OFF_TOPIC_DETECTED", "OffTopic"]
