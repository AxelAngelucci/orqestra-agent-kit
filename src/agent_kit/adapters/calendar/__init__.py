"""Calendar adapters: in-memory demo and Google Calendar."""

from __future__ import annotations

from agent_kit.adapters.calendar.google import GoogleCalendar
from agent_kit.adapters.calendar.memory import MemoryCalendar

__all__ = ["GoogleCalendar", "MemoryCalendar"]
