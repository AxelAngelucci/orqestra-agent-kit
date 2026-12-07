"""Audit trail of everything the agent does."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from agent_kit.domain.messages import ConversationRef


class AuditEventType(StrEnum):
    """Kinds of events recorded in the audit log."""

    MESSAGE = "message"
    DECISION = "decision"
    TOOL_CALL = "tool_call"
    LATENCY = "latency"
    ERROR = "error"
    HANDOFF = "handoff"
    APPROVAL = "approval"
    GUARDRAIL = "guardrail"


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """A single auditable event, already associated with its conversation."""

    id: str
    conversation: ConversationRef
    type: AuditEventType
    data: dict[str, Any] = field(default_factory=dict)
    at: datetime = field(default_factory=lambda: datetime.now(UTC))
    duration_ms: int | None = None


__all__ = ["AuditEvent", "AuditEventType"]
