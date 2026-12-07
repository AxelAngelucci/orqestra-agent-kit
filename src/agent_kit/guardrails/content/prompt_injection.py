"""Inbound: a customer message that tries to override the assistant's instructions.

The patterns live in ``config/guardrails.yaml`` (``prompt_injection_patterns``): the
Spanish and English phrases people use to hijack a prompt, plus a regular expression
for long encoded blobs (base64 and friends). The rule is deterministic and cheap: a
match ends the agent's turn with a ``handoff`` and the ``prompt_injection`` reason, so
the message never reaches the model as an instruction.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from agent_kit.guardrails.base import GuardrailDecision, handoff, permit
from agent_kit.guardrails.content.keywords import normalize
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
PROMPT_INJECTION = "prompt_injection"

#: Reason recorded when a customer message tries to change the agent's instructions.
PROMPT_INJECTION_DETECTED = "prompt_injection"


class PromptInjection:
    """Inbound: a detected override attempt goes to a person, never to the model."""

    name = PROMPT_INJECTION

    def __init__(self, patterns: Sequence[str] = ()) -> None:
        self._entries = tuple(entry for entry in patterns if entry.strip())
        # Normalise both sides (lowercase, no accents) so Spanish spelling variants and
        # uppercase base64 blobs match, and compile without word boundaries so an
        # encoded blob that ends in ``=`` still fires.
        self._compiled = tuple(
            re.compile(normalize(entry), re.IGNORECASE) for entry in self._entries
        )

    @property
    def patterns(self) -> tuple[str, ...]:
        """The configured patterns, as written in the YAML file."""
        return self._entries

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Hand off when the batch carries an instruction-override attempt."""
        text = normalize(context.inbound_text())
        if any(pattern.search(text) for pattern in self._compiled):
            return handoff(self.name, PROMPT_INJECTION_DETECTED, severity="warning")
        return permit(self.name, reason="no_injection")


__all__ = [
    "PROMPT_INJECTION",
    "PROMPT_INJECTION_DETECTED",
    "PromptInjection",
]
