"""The appointment scheduler subagent: free-text preference in, calendar slots out.

It only reads the calendar port: it never books. Reserving stays a tool call, so the
permission hooks still see it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from agent_kit.agent.skills import fold
from agent_kit.domain import Slot
from agent_kit.ports import Calendar

MORNING_HINTS = ("manana", "morning", "temprano", "primera hora")
AFTERNOON_HINTS = ("tarde", "afternoon", "despues de almorzar")


@dataclass(frozen=True, slots=True)
class SlotQuery:
    """What the customer asked for, already parsed by the caller."""

    service: str
    window_start: datetime
    window_end: datetime
    preference: str = ""

    def __post_init__(self) -> None:
        if self.window_end <= self.window_start:
            raise ValueError("slot window end must be after window start")


class AppointmentScheduler:
    """Turns free-text preferences into concrete options from the calendar."""

    def __init__(self, calendar: Calendar) -> None:
        self._calendar = calendar

    async def free_slots(self, query: SlotQuery) -> list[Slot]:
        """Every free slot for ``query``, ordered by start."""
        return await self._calendar.free_slots(query.service, query.window_start, query.window_end)

    async def suggest(self, query: SlotQuery, *, limit: int = 3) -> list[Slot]:
        """Up to ``limit`` options, filtered and ordered by the stated preference."""
        slots = await self.free_slots(query)
        ordered = [slot for slot in slots if self._matches(slot, query.preference)]
        if not ordered:
            ordered = slots
        return ordered[:limit]

    def choose(self, slots: Sequence[Slot], preference: str = "") -> Slot | None:
        """Pick the first slot that fits ``preference``, or the earliest one."""
        if not slots:
            return None
        for slot in slots:
            if self._matches(slot, preference):
                return slot
        return slots[0]

    @staticmethod
    def _matches(slot: Slot, preference: str) -> bool:
        text = fold(preference)
        if not text:
            return True
        if any(hint in text for hint in MORNING_HINTS):
            return slot.start.hour < 12
        if any(hint in text for hint in AFTERNOON_HINTS):
            return slot.start.hour >= 12
        return True

    @staticmethod
    def describe(slots: Sequence[Slot]) -> str:
        """Format slots as the list a human would read in the chat."""
        return "\n".join(
            f"- {slot.start.strftime('%d/%m')} a las {slot.start.strftime('%H:%M')} "
            f"({slot.service})"
            for slot in slots
        )


__all__ = ["AppointmentScheduler", "SlotQuery"]
