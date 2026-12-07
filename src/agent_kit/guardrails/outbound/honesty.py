"""Outbound: the reply never denies that the agent is an assistant.

``prompts/sistema.md`` carries the honesty rule (never claim to be a human on your own
initiative, answer honestly when asked). A model can still drift and write "no soy un
bot" or "I'm a real person"; this guardrail catches the wording before the reply is
stored or sent:

1. no denial phrase → ``permit``;
2. a denial phrase and the composer can be asked again → ``modify`` with the
   ``honesty_denial`` reason, and ``AgentService`` re-runs the reply composer once;
3. the re-written reply still denies it → ``handoff``, so a person answers.

The phrase list lives in ``config/guardrails.yaml`` (``honesty_denial_phrases``).
"""

from __future__ import annotations

from collections.abc import Sequence

from agent_kit.guardrails.base import GuardrailDecision, handoff, modify, permit
from agent_kit.guardrails.content.keywords import KeywordSet
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
HONESTY = "honesty"

#: Reason recorded when the reply claims the agent is not an assistant.
HONESTY_DENIAL = "honesty_denial"


class Honesty:
    """Outbound: rewrite a reply that denies being an assistant, then hand off."""

    name = HONESTY

    def __init__(self, phrases: Sequence[str] = ()) -> None:
        self._phrases = KeywordSet(phrases)

    @property
    def phrases(self) -> tuple[str, ...]:
        """The configured denial phrases, as written in the YAML file."""
        return self._phrases.entries

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Ask for one more draft, or hand off when the denial survives the rewrite."""
        text = context.reply or ""
        if self._phrases.match(text) is None:
            return permit(self.name, reason="honest_reply")
        if context.can_recompose and context.compose_retries == 0:
            return modify(self.name, HONESTY_DENIAL, modified=None, severity="warning")
        return handoff(self.name, HONESTY_DENIAL, severity="critical")


__all__ = ["HONESTY", "HONESTY_DENIAL", "Honesty"]
