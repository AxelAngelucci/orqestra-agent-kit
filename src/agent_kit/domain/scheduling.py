"""Deferred work: follow-ups and reminders."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from agent_kit.domain.messages import ConversationRef


class JobKind(StrEnum):
    """Why a job was scheduled."""

    FOLLOW_UP = "follow_up"
    REMINDER = "reminder"


@dataclass(frozen=True, slots=True)
class ScheduledJob:
    """A job the worker must run at ``due``.

    ``payload`` carries job-specific data (follow-up step number, appointment id...).
    """

    id: str
    conversation: ConversationRef
    kind: JobKind
    due: datetime
    payload: dict[str, Any] = field(default_factory=dict)


__all__ = ["JobKind", "ScheduledJob"]
