"""Inbound: insults and threats end the agent's turn.

Detection is deterministic on purpose: a keyword list from ``config/guardrails.yaml``
(``abuse_keywords``) instead of a model call, so the rule is cheap, auditable and
reproducible. It fires on the customer text of the batch and hands the conversation to
a person with the ``abuse`` reason — the agent never answers back.

A model-based classifier would catch sarcasm and implicit aggression that a word list
misses; see ``docs/guardrails.md`` (wave 2).
"""

from __future__ import annotations

from collections.abc import Sequence

from agent_kit.guardrails.base import GuardrailDecision, handoff, permit
from agent_kit.guardrails.content.keywords import KeywordSet
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
ABUSE = "abuse"

#: Reason recorded when the customer insults or threatens the agent.
ABUSE_DETECTED = "abuse"


class Abuse:
    """Inbound: an abusive message goes to a person, never to the model."""

    name = ABUSE

    def __init__(self, keywords: Sequence[str] = ()) -> None:
        self._keywords = KeywordSet(keywords)

    @property
    def keywords(self) -> tuple[str, ...]:
        """The configured keywords, as written in the YAML file."""
        return self._keywords.entries

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Hand off when the batch carries an insult or a threat."""
        if self._keywords.match(context.inbound_text()) is not None:
            return handoff(self.name, ABUSE_DETECTED, severity="warning")
        return permit(self.name, reason="no_abuse")


__all__ = ["ABUSE", "ABUSE_DETECTED", "Abuse"]
