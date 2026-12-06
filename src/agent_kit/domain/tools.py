"""Tool-call records and the value objects tools exchange with integrations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class ToolStatus(StrEnum):
    """Outcome of a tool call as seen by the ``verificar`` node and the audit log."""

    OK = "ok"
    ERROR = "error"
    BLOCKED = "blocked"
    NEEDS_APPROVAL = "needs_approval"


@dataclass(frozen=True, slots=True)
class ToolCallRecord:
    """One executed tool call, recorded for verification and auditing."""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    result: Any = None
    status: ToolStatus = ToolStatus.OK
    latency_ms: int = 0
    error: str | None = None


@dataclass(frozen=True, slots=True)
class Slot:
    """An available or booked appointment window."""

    start: datetime
    end: datetime
    service: str

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise ValueError("slot end must be after slot start")


class BookingStatus(StrEnum):
    """Lifecycle of an appointment."""

    CONFIRMED = "confirmed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class Booking:
    """An appointment reserved in the calendar."""

    id: str
    slot: Slot
    contact_id: str | None
    status: BookingStatus = BookingStatus.CONFIRMED


@dataclass(frozen=True, slots=True)
class QuoteDraft:
    """What the customer asked for, ready to become a quote or an order."""

    product: str
    quantity: int
    customer_id: str
    notes: str = ""

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError(f"quantity must be positive, got {self.quantity}")


__all__ = [
    "Booking",
    "BookingStatus",
    "QuoteDraft",
    "Slot",
    "ToolCallRecord",
    "ToolStatus",
]
