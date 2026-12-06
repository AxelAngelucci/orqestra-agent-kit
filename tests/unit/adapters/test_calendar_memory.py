"""Tests for the in-memory calendar adapter (30-minute slots in business hours)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.contract import suite as conformance

from agent_kit.adapters.calendar.memory import MemoryCalendar
from agent_kit.domain import Slot
from agent_kit.ports import Calendar

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
SUNDAY = datetime(2026, 1, 18, 12, 0, tzinfo=UTC)
CONTACT = conformance.make_contact()


def test_memory_calendar_satisfies_the_calendar_port() -> None:
    assert isinstance(MemoryCalendar(), Calendar)


async def test_memory_calendar_conformance() -> None:
    await conformance.check_calendar(
        MemoryCalendar(), service="oil change", start=NOW, end=NOW + timedelta(hours=3)
    )


async def test_memory_calendar_offers_half_hour_slots_inside_business_hours() -> None:
    calendar = MemoryCalendar()

    slots = await calendar.free_slots("oil change", NOW, NOW + timedelta(hours=2))

    assert len(slots) == 4
    assert all(slot.end - slot.start == timedelta(minutes=30) for slot in slots)
    assert slots[0].start == NOW
    assert slots[-1].end == NOW + timedelta(hours=2)


async def test_memory_calendar_skips_closed_days_and_hours() -> None:
    calendar = MemoryCalendar()

    assert await calendar.free_slots("oil change", SUNDAY, SUNDAY + timedelta(hours=3)) == []

    evening = datetime(2026, 1, 15, 18, 30, tzinfo=UTC)
    assert await calendar.free_slots("oil change", evening, evening + timedelta(hours=2)) == []


async def test_memory_calendar_detects_conflicts() -> None:
    calendar = MemoryCalendar()
    slot = (await calendar.free_slots("oil change", NOW, NOW + timedelta(hours=2)))[0]

    await calendar.reserve(slot, CONTACT)

    with pytest.raises(LookupError):
        await calendar.reserve(slot, CONTACT)

    overlapping = Slot(
        start=slot.start + timedelta(minutes=15),
        end=slot.end + timedelta(minutes=15),
        service=slot.service,
    )
    with pytest.raises(LookupError):
        await calendar.reserve(overlapping, CONTACT)


async def test_memory_calendar_rejects_bookings_outside_business_hours() -> None:
    calendar = MemoryCalendar()
    night = Slot(
        start=datetime(2026, 1, 16, 3, 0, tzinfo=UTC),
        end=datetime(2026, 1, 16, 3, 30, tzinfo=UTC),
        service="oil change",
    )

    with pytest.raises(LookupError):
        await calendar.reserve(night, CONTACT)


async def test_memory_calendar_rejects_unknown_bookings() -> None:
    calendar = MemoryCalendar()
    slot = (await calendar.free_slots("oil change", NOW, NOW + timedelta(hours=1)))[0]

    with pytest.raises(LookupError):
        await calendar.reschedule("unknown-booking", slot)

    with pytest.raises(LookupError):
        await calendar.cancel("unknown-booking")


async def test_memory_calendar_cancel_releases_the_slot() -> None:
    calendar = MemoryCalendar()
    free = await calendar.free_slots("oil change", NOW, NOW + timedelta(hours=2))
    booking = await calendar.reserve(free[0], CONTACT)

    await calendar.cancel(booking.id)

    after = await calendar.free_slots("oil change", NOW, NOW + timedelta(hours=2))
    assert [slot.start for slot in after] == [slot.start for slot in free]
    assert calendar.bookings[booking.id].status == "cancelled"
