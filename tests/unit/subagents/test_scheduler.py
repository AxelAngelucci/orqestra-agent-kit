"""The appointment scheduler subagent: free text in, calendar slots out."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.contract.support import MemoryCalendar

from agent_kit.agent.prompts import PromptLibrary
from agent_kit.domain import Slot
from agent_kit.subagents.scheduler import AppointmentScheduler, SlotQuery

START = datetime(2026, 1, 16, 9, 0, tzinfo=UTC)
END = datetime(2026, 1, 16, 18, 0, tzinfo=UTC)


def query(preference: str = "") -> SlotQuery:
    return SlotQuery(
        service="test-drive", window_start=START, window_end=END, preference=preference
    )


async def test_free_slots_asks_the_calendar_for_the_window() -> None:
    scheduler = AppointmentScheduler(MemoryCalendar())

    slots = await scheduler.free_slots(query())

    assert len(slots) == 9
    assert slots[0].start == START
    assert all(slot.service == "test-drive" for slot in slots)


async def test_suggest_returns_at_most_three_options() -> None:
    scheduler = AppointmentScheduler(MemoryCalendar())

    slots = await scheduler.suggest(query())

    assert len(slots) == 3


async def test_morning_preference_picks_the_earliest_slots() -> None:
    scheduler = AppointmentScheduler(MemoryCalendar())

    slots = await scheduler.suggest(query("prefiero la mañana"))

    assert all(slot.start.hour < 12 for slot in slots)


async def test_afternoon_preference_skips_the_morning() -> None:
    scheduler = AppointmentScheduler(MemoryCalendar())

    slots = await scheduler.suggest(query("me queda mejor por la tarde"))

    assert all(slot.start.hour >= 12 for slot in slots)


async def test_a_booked_slot_is_not_offered() -> None:
    calendar = MemoryCalendar()
    scheduler = AppointmentScheduler(calendar)
    from tests.unit.agent.support import contact

    first = (await scheduler.free_slots(query()))[0]
    await calendar.reserve(first, contact())

    slots = await scheduler.suggest(query())

    assert first not in slots


def test_choose_returns_none_for_no_slots() -> None:
    scheduler = AppointmentScheduler(MemoryCalendar())

    assert scheduler.choose([], "mañana") is None


def test_choose_explains_the_picked_slot() -> None:
    scheduler = AppointmentScheduler(MemoryCalendar())
    slot = Slot(start=START, end=START + timedelta(hours=1), service="test-drive")

    description = scheduler.describe([slot])

    assert "16/01" in description
    assert "09:00" in description
    assert "test-drive" in description


async def test_invalid_window_is_rejected() -> None:
    with pytest.raises(ValueError, match="window"):
        SlotQuery(service="test-drive", window_start=END, window_end=START)


def test_describe_renders_the_agendar_template() -> None:
    scheduler = AppointmentScheduler(MemoryCalendar(), prompts=PromptLibrary.load("prompts"))
    slot = Slot(start=START, end=START + timedelta(hours=1), service="test-drive")

    description = scheduler.describe([slot])

    assert "# Agendar un turno de test-drive" in description
    assert "- 16/01 a las 09:00 (test-drive)" in description
    assert "Nunca inventes horarios" in description
