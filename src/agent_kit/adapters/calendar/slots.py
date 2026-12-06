"""Slot arithmetic shared by the calendar adapters.

A calendar adapter answers the same question for a different backend: which
30-minute windows inside business hours are still free? ``memory`` filters the
windows against its own bookings; ``google`` filters them against the ``busy``
intervals returned by ``freeBusy.query``. The window grid lives here so both
backends offer exactly the same slots.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta, tzinfo

from agent_kit.domain.tools import Slot

#: Length of one bookable window.
SLOT_MINUTES = 30

#: Weekday (Monday=0) to opening/closing time. Saturday is a short day, Sunday is
#: closed; a deployment overrides this mapping with its own schedule.
DEFAULT_BUSINESS_HOURS: dict[int, tuple[time, time]] = {
    0: (time(9, 0), time(18, 0)),
    1: (time(9, 0), time(18, 0)),
    2: (time(9, 0), time(18, 0)),
    3: (time(9, 0), time(18, 0)),
    4: (time(9, 0), time(18, 0)),
    5: (time(9, 0), time(13, 0)),
}


def business_window(
    day: date,
    hours: Mapping[int, tuple[time, time]],
    tz: tzinfo | None,
) -> tuple[datetime, datetime] | None:
    """Opening and closing datetimes for ``day``, or ``None`` when closed.

    ``tz`` is the ``tzinfo`` of the requested range, so a naive request gets naive
    windows and an aware request gets aware ones.
    """
    window = hours.get(day.weekday())
    if window is None:
        return None
    opens, closes = window
    return (
        datetime.combine(day, opens, tzinfo=tz),
        datetime.combine(day, closes, tzinfo=tz),
    )


def iter_slots(
    service: str,
    start: datetime,
    end: datetime,
    *,
    hours: Mapping[int, tuple[time, time]] = DEFAULT_BUSINESS_HOURS,
    slot_minutes: int = SLOT_MINUTES,
) -> list[Slot]:
    """Every slot of ``service`` fully inside ``[start, end)`` and business hours."""
    if end <= start:
        return []
    duration = timedelta(minutes=slot_minutes)
    tz = start.tzinfo
    slots: list[Slot] = []
    day = start.date()
    last_day = (end - timedelta(microseconds=1)).date()
    while day <= last_day:
        window = business_window(day, hours, tz)
        if window is not None:
            cursor = window[0]
            while cursor + duration <= window[1]:
                if cursor >= start and cursor + duration <= end:
                    slots.append(Slot(start=cursor, end=cursor + duration, service=service))
                cursor += duration
        day += timedelta(days=1)
    return slots


def overlaps(slot: Slot, start: datetime, end: datetime) -> bool:
    """Whether ``slot`` intersects the ``[start, end)`` interval."""
    return slot.start < end and start < slot.end


def drop_busy(
    slots: Iterable[Slot],
    busy: Iterable[tuple[datetime, datetime]],
) -> list[Slot]:
    """Remove the slots that intersect any busy interval, keeping the order."""
    intervals = list(busy)
    return [
        slot for slot in slots if not any(overlaps(slot, start, end) for start, end in intervals)
    ]


__all__ = [
    "DEFAULT_BUSINESS_HOURS",
    "SLOT_MINUTES",
    "business_window",
    "drop_busy",
    "iter_slots",
    "overlaps",
]
