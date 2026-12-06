"""In-memory calendar adapter (default: no credentials).

It offers 30-minute slots inside business hours and keeps bookings in a dictionary,
detecting conflicts so two customers can never be booked into the same window.
``LookupError`` is raised for unknown booking ids, for windows outside business
hours and for windows that are already taken.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, time

from agent_kit.adapters.calendar.slots import (
    DEFAULT_BUSINESS_HOURS,
    SLOT_MINUTES,
    business_window,
    drop_busy,
    iter_slots,
)
from agent_kit.domain.contact import Contact
from agent_kit.domain.tools import Booking, BookingStatus, Slot


class MemoryCalendar:
    """``Calendar`` port backed by a dictionary of bookings."""

    def __init__(
        self,
        *,
        slot_minutes: int = SLOT_MINUTES,
        business_hours: Mapping[int, tuple[time, time]] | None = None,
    ) -> None:
        self._slot_minutes = slot_minutes
        self._hours: Mapping[int, tuple[time, time]] = (
            dict(business_hours) if business_hours is not None else dict(DEFAULT_BUSINESS_HOURS)
        )
        self.bookings: dict[str, Booking] = {}
        self._sequence = 0

    async def free_slots(self, service: str, start: datetime, end: datetime) -> list[Slot]:
        busy = [
            (booking.slot.start, booking.slot.end)
            for booking in self.bookings.values()
            if booking.status is BookingStatus.CONFIRMED
        ]
        candidates = iter_slots(
            service,
            start,
            end,
            hours=self._hours,
            slot_minutes=self._slot_minutes,
        )
        return drop_busy(candidates, busy)

    async def reserve(self, slot: Slot, contact: Contact) -> Booking:
        self._ensure_available(slot)
        self._sequence += 1
        booking = Booking(
            id=f"booking-{self._sequence}",
            slot=slot,
            contact_id=contact.id,
            status=BookingStatus.CONFIRMED,
        )
        self.bookings[booking.id] = booking
        return booking

    async def reschedule(self, booking_id: str, new_slot: Slot) -> None:
        booking = self._require(booking_id)
        self._ensure_available(new_slot, ignore=booking_id)
        self.bookings[booking_id] = Booking(
            id=booking.id,
            slot=new_slot,
            contact_id=booking.contact_id,
            status=BookingStatus.CONFIRMED,
        )

    async def cancel(self, booking_id: str) -> None:
        booking = self._require(booking_id)
        self.bookings[booking_id] = Booking(
            id=booking.id,
            slot=booking.slot,
            contact_id=booking.contact_id,
            status=BookingStatus.CANCELLED,
        )

    def _require(self, booking_id: str) -> Booking:
        try:
            return self.bookings[booking_id]
        except KeyError:
            raise LookupError(f"unknown booking: {booking_id}") from None

    def _ensure_available(self, slot: Slot, *, ignore: str | None = None) -> None:
        window = business_window(slot.start.date(), self._hours, slot.start.tzinfo)
        if window is None or slot.start < window[0] or slot.end > window[1]:
            raise LookupError(f"slot {slot.start.isoformat()} is outside business hours")
        for booking in self.bookings.values():
            if booking.id == ignore or booking.status is not BookingStatus.CONFIRMED:
                continue
            if slot.start < booking.slot.end and booking.slot.start < slot.end:
                raise LookupError(f"slot {slot.start.isoformat()} is already booked")


__all__ = ["MemoryCalendar"]
