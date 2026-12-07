"""Inbound: a conversation a human opened belongs to that human.

``InboxStatus.OPEN`` means someone from the team took the conversation over; until it
goes back to ``PENDING`` the agent must not answer. The worker keeps its fast path
(skip and ``ack`` without building the agent turn) and calls
:meth:`HumanInControl.holds` for the rule, so the condition is written once here.
"""

from __future__ import annotations

from agent_kit.domain.channel import InboxStatus
from agent_kit.guardrails.base import GuardrailDecision, block, permit
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
HUMAN_IN_CONTROL = "human_in_control"

#: Reason recorded when a human owns the conversation.
HUMAN_OWNED = "human_in_control"


class HumanInControl:
    """Inbound: ``OPEN`` conversations are skipped without an answer."""

    name = HUMAN_IN_CONTROL

    @staticmethod
    def holds(status: InboxStatus) -> bool:
        """Whether a human owns a conversation in this status."""
        return status is InboxStatus.OPEN

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Block the turn when the stored conversation is ``OPEN``."""
        if self.holds(context.status):
            return block(self.name, HUMAN_OWNED, severity="info")
        return permit(self.name, reason=context.status.value)


__all__ = ["HUMAN_IN_CONTROL", "HUMAN_OWNED", "HumanInControl"]
