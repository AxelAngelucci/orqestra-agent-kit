"""Calendar port: availability and appointments."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from agent_kit.domain.contact import Contact
from agent_kit.domain.tools import Booking, Slot


@runtime_checkable
class Calendar(Protocol):
    """Appointment backend (in-memory demo or Google Calendar).

    Implementations raise ``LookupError`` for unknown booking ids.
    """

    async def free_slots(self, service: str, start: datetime, end: datetime) -> list[Slot]:
        """Free windows for ``service`` inside ``[start, end)``, ordered by start."""
        ...

    async def reserve(self, slot: Slot, contact: Contact) -> Booking:
        """Book ``slot`` for ``contact``; the reserved slot is no longer free."""
        ...

    async def reschedule(self, booking_id: str, new_slot: Slot) -> None:
        """Move an existing booking to ``new_slot``, releasing the previous one."""
        ...

    async def cancel(self, booking_id: str) -> None:
        """Cancel a booking and release its slot."""
        ...


__all__ = ["Calendar"]
