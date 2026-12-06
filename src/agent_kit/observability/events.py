"""Builder functions for every kind of :class:`agent_kit.domain.audit.AuditEvent`.

Nodes never build ``AuditEvent`` instances by hand: they call one of these builders
so every event of the same kind carries the same fields.
"""

from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.decision import Decision
from agent_kit.domain.handoff import Approval, HandoffSummary
from agent_kit.domain.messages import ConversationRef, InboundMessage, OutboundMessage
from agent_kit.domain.tools import ToolCallRecord

Direction = Literal["in", "out"]

Message = InboundMessage | OutboundMessage


def _new_id() -> str:
    return uuid4().hex


def message_event(
    conversation: ConversationRef,
    message: Message,
    *,
    direction: Direction,
) -> AuditEvent:
    """Record an inbound customer message or an outbound reply."""
    data: dict[str, Any] = {"direction": direction, "text": message.text}
    if isinstance(message, InboundMessage):
        data["message_id"] = message.id
        data["sender_id"] = message.sender_id
        data["received_at"] = message.received_at.isoformat()
        if message.attachments:
            data["attachments"] = [attachment.kind.value for attachment in message.attachments]
    return AuditEvent(
        id=_new_id(), conversation=conversation, type=AuditEventType.MESSAGE, data=data
    )


def decision_event(conversation: ConversationRef, decision: Decision) -> AuditEvent:
    """Record what the ``decidir`` node decided and why."""
    return AuditEvent(
        id=_new_id(),
        conversation=conversation,
        type=AuditEventType.DECISION,
        data={
            "action": decision.action,
            "reasoning": decision.reasoning,
            "tool": decision.tool,
            "tool_args": decision.tool_args,
            "delegate": decision.delegate,
        },
    )


def tool_call_event(conversation: ConversationRef, record: ToolCallRecord) -> AuditEvent:
    """Record one tool call with its status, arguments and latency."""
    return AuditEvent(
        id=_new_id(),
        conversation=conversation,
        type=AuditEventType.TOOL_CALL,
        data={
            "tool": record.tool,
            "args": record.args,
            "status": record.status.value,
            "error": record.error,
            "result": record.result if record.status.value == "ok" else None,
        },
        duration_ms=record.latency_ms,
    )


def latency_event(conversation: ConversationRef, *, node: str, duration_ms: int) -> AuditEvent:
    """Record how long one graph node took."""
    return AuditEvent(
        id=_new_id(),
        conversation=conversation,
        type=AuditEventType.LATENCY,
        data={"node": node},
        duration_ms=duration_ms,
    )


def error_event(
    conversation: ConversationRef,
    error: str,
    *,
    where: str,
    code: str | None = None,
) -> AuditEvent:
    """Record a failure and the node (or tool) where it happened."""
    data: dict[str, Any] = {"error": error, "where": where}
    if code is not None:
        data["code"] = code
    return AuditEvent(id=_new_id(), conversation=conversation, type=AuditEventType.ERROR, data=data)


def handoff_event(conversation: ConversationRef, summary: HandoffSummary) -> AuditEvent:
    """Record that the conversation was handed over to a human."""
    return AuditEvent(
        id=_new_id(),
        conversation=conversation,
        type=AuditEventType.HANDOFF,
        data={
            "who": summary.who,
            "wants": summary.wants,
            "stage_and_score": summary.stage_and_score,
            "labels": list(summary.labels),
            "suggested_next_step": summary.suggested_next_step,
        },
    )


def skip_event(conversation: ConversationRef, *, what: str, reason: str, **data: Any) -> AuditEvent:
    """Record a deferred action the agent deliberately did not take."""
    payload: dict[str, Any] = {"skipped": True, "what": what, "reason": reason, **data}
    return AuditEvent(
        id=_new_id(), conversation=conversation, type=AuditEventType.DECISION, data=payload
    )


def approval_event(conversation: ConversationRef, approval: Approval) -> AuditEvent:
    """Record that a tool call is waiting for (or received) a human decision."""
    return AuditEvent(
        id=_new_id(),
        conversation=conversation,
        type=AuditEventType.APPROVAL,
        data={
            "approval_id": approval.id,
            "tool": approval.tool,
            "args": approval.args,
            "status": approval.status.value,
            "decided_by": approval.decided_by,
        },
    )


__all__ = [
    "approval_event",
    "decision_event",
    "error_event",
    "handoff_event",
    "latency_event",
    "message_event",
    "skip_event",
    "tool_call_event",
]
