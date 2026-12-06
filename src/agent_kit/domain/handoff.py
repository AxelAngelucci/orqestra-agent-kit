"""Handoff summaries for humans and pending approval requests."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from agent_kit.domain.messages import ConversationRef


@dataclass(frozen=True, slots=True)
class HandoffSummary:
    """Everything a human needs to take over without re-reading the conversation."""

    who: str
    wants: str
    stage_and_score: str
    offered: list[str] = field(default_factory=list)
    requested: list[str] = field(default_factory=list)
    suggested_next_step: str = ""
    labels: list[str] = field(default_factory=list)


class ApprovalStatus(StrEnum):
    """Decision state of a tool call that required human approval."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class Approval:
    """A tool call waiting for (or decided by) a human supervisor."""

    id: str
    conversation: ConversationRef
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    status: ApprovalStatus = ApprovalStatus.PENDING
    decided_by: str | None = None


__all__ = ["Approval", "ApprovalStatus", "HandoffSummary"]
