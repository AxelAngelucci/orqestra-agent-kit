"""Inbound: does the agent answer right now, or does the team?

The rule itself stays in :mod:`agent_kit.agent.schedule` — ``decide(business, now)``
reads ``agent_availability``, ``hours`` and ``team_hours_behavior`` from
``config/NEGOCIO.md``. This guardrail is the one caller inside the inbound stage, so
the availability decision is audited like every other guardrail decision.

The three schedule actions map onto guardrail actions:

============  =========  ==========================================================
schedule      guardrail  effect in ``AgentService``
============  =========  ==========================================================
``answer``    ``permit`` the graph runs
``handoff``   ``handoff`` the batch gets ``away_message`` and the team is notified
``silent``    ``block``  nothing is sent; the conversation stays pending
============  =========  ==========================================================
"""

from __future__ import annotations

from agent_kit.agent.schedule import ScheduleDecision, decide
from agent_kit.guardrails.base import GuardrailDecision, block, handoff, permit
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
AVAILABILITY = "availability"


class Availability:
    """Inbound: the agent only answers inside its declared window."""

    name = AVAILABILITY

    def schedule(self, context: GuardrailContext) -> ScheduleDecision:
        """The schedule decision for this turn (``answer`` when there is no business)."""
        if context.business is None:
            return ScheduleDecision(action="answer", reason="always")
        return decide(context.business, context.now)

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Map the schedule decision onto the guardrail vocabulary."""
        decision = self.schedule(context)
        if decision.action == "answer":
            return permit(self.name, reason=decision.reason)
        if decision.action == "silent":
            return block(self.name, decision.reason, severity="info")
        return handoff(self.name, decision.reason, severity="info")


__all__ = ["AVAILABILITY", "Availability"]
