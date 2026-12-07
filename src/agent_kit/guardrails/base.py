"""The guardrail contract: one decision, four stages, one audit event per decision.

A guardrail is a small object with a ``name`` and an :meth:`evaluate` coroutine. It
receives a :class:`~agent_kit.guardrails.context.GuardrailContext` and answers with a
:class:`GuardrailDecision`: ``permit`` the turn to continue, ``block`` it (nothing is
sent back), ``handoff`` it to a person, or ``modify`` the payload that keeps flowing
(the reply text, today).

``block`` and ``handoff`` end the stage: the pipeline stops there and the caller
decides the effect. ``modify`` never stops the stage.

Every decision becomes an ``AuditEvent`` of type ``guardrail``, built by
:func:`guardrail_event` so each one carries exactly ``guardrail``, ``action``,
``reason`` and ``severity``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import uuid4

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.messages import ConversationRef
from agent_kit.guardrails.context import GuardrailContext

#: What a guardrail may do with the turn.
DecisionAction = Literal["permit", "block", "handoff", "modify"]

#: How loud the decision is in the audit trail.
Severity = Literal["info", "warning", "critical"]

#: The four points of the agent loop where guardrails run.
Stage = Literal["inbound", "model", "tool", "outbound"]

PERMIT: DecisionAction = "permit"
BLOCK: DecisionAction = "block"
HANDOFF: DecisionAction = "handoff"
MODIFY: DecisionAction = "modify"

#: The stages in the order a message goes through them.
STAGES: tuple[Stage, ...] = ("inbound", "model", "tool", "outbound")


@dataclass(frozen=True, slots=True)
class GuardrailDecision:
    """What one guardrail decided for one turn, and why."""

    guardrail: str = ""
    action: DecisionAction = PERMIT
    reason: str = ""
    severity: Severity = "info"
    modified: Any = None

    @property
    def stops(self) -> bool:
        """Whether the stage ends here: ``block`` and ``handoff`` do, ``modify`` does not."""
        return self.action in (BLOCK, HANDOFF)


def permit(guardrail: str, *, reason: str = "", severity: Severity = "info") -> GuardrailDecision:
    """Let the turn continue."""
    return GuardrailDecision(guardrail=guardrail, action=PERMIT, reason=reason, severity=severity)


def block(guardrail: str, reason: str, *, severity: Severity = "warning") -> GuardrailDecision:
    """Stop the turn without sending anything back."""
    return GuardrailDecision(guardrail=guardrail, action=BLOCK, reason=reason, severity=severity)


def handoff(guardrail: str, reason: str, *, severity: Severity = "warning") -> GuardrailDecision:
    """Stop the turn and give the conversation to a person."""
    return GuardrailDecision(guardrail=guardrail, action=HANDOFF, reason=reason, severity=severity)


def modify(
    guardrail: str,
    reason: str,
    *,
    modified: Any,
    severity: Severity = "warning",
) -> GuardrailDecision:
    """Keep the turn going but replace the payload that flows to the next guardrail."""
    return GuardrailDecision(
        guardrail=guardrail,
        action=MODIFY,
        reason=reason,
        severity=severity,
        modified=modified,
    )


@runtime_checkable
class Guardrail(Protocol):
    """One rule, checked at one stage of the agent loop."""

    name: str

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Return the decision for ``context``."""
        ...


def guardrail_event(conversation: ConversationRef, decision: GuardrailDecision) -> AuditEvent:
    """Build the audit event of one guardrail decision.

    The payload is exactly the four documented keys; the guardrail ``name`` says
    which stage the decision came from.
    """
    return AuditEvent(
        id=uuid4().hex,
        conversation=conversation,
        type=AuditEventType.GUARDRAIL,
        data={
            "guardrail": decision.guardrail,
            "action": decision.action,
            "reason": decision.reason,
            "severity": decision.severity,
        },
    )


__all__ = [
    "BLOCK",
    "HANDOFF",
    "MODIFY",
    "PERMIT",
    "STAGES",
    "DecisionAction",
    "Guardrail",
    "GuardrailDecision",
    "Severity",
    "Stage",
    "block",
    "guardrail_event",
    "handoff",
    "modify",
    "permit",
]
