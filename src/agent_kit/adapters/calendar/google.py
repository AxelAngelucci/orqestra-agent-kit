"""Google Calendar adapter: service-account JWT + Calendar API v3 over httpx.

A service account is the right credential for a server-side agent: no user consent
flow, no OAuth client secrets, and the calendar has to be shared with the service
account address. The flow is small enough to implement directly with ``httpx`` and
``PyJWT`` instead of pulling the Google client libraries:

1. sign a JWT assertion (``RS256``) with the service account private key and the
   ``calendar`` scope;
2. exchange it at ``token_uri`` for an access token (cached until shortly before
   it expires);
3. use the token to call ``freeBusy.query`` and the ``events`` collection.

Share the calendar with the service account e-mail (``GOOGLE_SERVICE_ACCOUNT_JSON_PATH``
points at the downloaded JSON key) and set ``GOOGLE_CALENDAR_ID``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import httpx
import jwt

from agent_kit.adapters.calendar.slots import (
    DEFAULT_BUSINESS_HOURS,
    SLOT_MINUTES,
    drop_busy,
    iter_slots,
)
from agent_kit.domain.contact import Contact
from agent_kit.domain.tools import Booking, BookingStatus, Slot

#: Calendar API root.
API_BASE = "https://www.googleapis.com/calendar/v3"

#: OAuth scope needed to read availability and write events.
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar"

#: Token endpoint used when the service account file does not declare ``token_uri``.
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"

#: Lifetime of the signed assertion; Google rejects anything longer than one hour.
ASSERTION_LIFETIME = timedelta(minutes=55)


class GoogleCalendar:
    """``Calendar`` port over Google Calendar, authenticated as a service account."""

    def __init__(
        self,
        service_account_file: str | Path,
        calendar_id: str,
        http: httpx.AsyncClient,
        *,
        slot_minutes: int = SLOT_MINUTES,
        business_hours: Mapping[int, tuple[time, time]] | None = None,
        api_base: str = API_BASE,
        token_uri: str | None = None,
    ) -> None:
        account = _read_service_account(service_account_file)
        self._client_email = account["client_email"]
        self._private_key = account["private_key"]
        self._token_uri = token_uri or account.get("token_uri") or DEFAULT_TOKEN_URI
        self._calendar_id = calendar_id
        self._http = http
        self._api_base = api_base.rstrip("/")
        self._slot_minutes = slot_minutes
        self._hours: Mapping[int, tuple[time, time]] = (
            dict(business_hours) if business_hours is not None else dict(DEFAULT_BUSINESS_HOURS)
        )
        self._access_token: str | None = None
        self._access_token_expires_at: datetime | None = None
        self.bookings: dict[str, Booking] = {}

    async def free_slots(self, service: str, start: datetime, end: datetime) -> list[Slot]:
        candidates = iter_slots(
            service, start, end, hours=self._hours, slot_minutes=self._slot_minutes
        )
        if not candidates:
            return []
        return drop_busy(candidates, await self._busy(start, end))

    async def reserve(self, slot: Slot, contact: Contact) -> Booking:
        await self._ensure_free(slot)
        event = await self._request(
            "POST",
            f"/calendars/{self._calendar_id}/events",
            body={
                "summary": f"{slot.service} - {contact.name}",
                "description": _contact_description(contact),
                "start": {"dateTime": slot.start.isoformat()},
                "end": {"dateTime": slot.end.isoformat()},
            },
        )
        booking = Booking(
            id=str(event["id"]),
            slot=slot,
            contact_id=contact.id,
            status=BookingStatus.CONFIRMED,
        )
        self.bookings[booking.id] = booking
        return booking

    async def reschedule(self, booking_id: str, new_slot: Slot) -> None:
        await self._ensure_free(new_slot, ignore=booking_id)
        await self._request(
            "PATCH",
            f"/calendars/{self._calendar_id}/events/{booking_id}",
            body={
                "start": {"dateTime": new_slot.start.isoformat()},
                "end": {"dateTime": new_slot.end.isoformat()},
            },
        )
        previous = self.bookings.get(booking_id)
        self.bookings[booking_id] = Booking(
            id=booking_id,
            slot=new_slot,
            contact_id=previous.contact_id if previous is not None else None,
            status=BookingStatus.CONFIRMED,
        )

    async def cancel(self, booking_id: str) -> None:
        await self._request("DELETE", f"/calendars/{self._calendar_id}/events/{booking_id}")
        previous = self.bookings.pop(booking_id, None)
        if previous is not None:
            self.bookings[booking_id] = Booking(
                id=booking_id,
                slot=previous.slot,
                contact_id=previous.contact_id,
                status=BookingStatus.CANCELLED,
            )

    async def _ensure_free(self, slot: Slot, *, ignore: str | None = None) -> None:
        current = self.bookings.get(ignore) if ignore is not None else None
        for start, end in await self._busy(slot.start, slot.end):
            if current is not None and current.slot.start == start and current.slot.end == end:
                continue
            if slot.start < end and start < slot.end:
                raise LookupError(f"slot {slot.start.isoformat()} is already booked")

    async def _busy(self, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
        """Busy intervals of the calendar inside ``[start, end)``."""
        payload = await self._request(
            "POST",
            "/freeBusy",
            body={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "items": [{"id": self._calendar_id}],
            },
        )
        calendars: dict[str, Any] = payload.get("calendars") or {}
        busy = (calendars.get(self._calendar_id) or {}).get("busy") or []
        intervals: list[tuple[datetime, datetime]] = []
        for item in busy:
            intervals.append(
                (
                    datetime.fromisoformat(str(item["start"])),
                    datetime.fromisoformat(str(item["end"])),
                )
            )
        return intervals

    async def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        token = await self._token()
        response = await self._http.request(
            method,
            f"{self._api_base}{path}",
            json=body,
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code in (404, 410):
            raise LookupError(f"Google Calendar has no such event: {response.request.url}")
        response.raise_for_status()
        if response.status_code == 204 or not response.content:
            return {}
        payload: Any = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"unexpected Google Calendar answer: {payload!r}")
        return payload

    async def _token(self) -> str:
        now = datetime.now(UTC)
        if (
            self._access_token is not None
            and self._access_token_expires_at is not None
            and now < self._access_token_expires_at - timedelta(seconds=60)
        ):
            return self._access_token

        issued_at = int(now.timestamp())
        assertion = jwt.encode(
            {
                "iss": self._client_email,
                "scope": CALENDAR_SCOPE,
                "aud": self._token_uri,
                "iat": issued_at,
                "exp": int((now + ASSERTION_LIFETIME).timestamp()),
            },
            self._private_key,
            algorithm="RS256",
        )
        response = await self._http.post(
            self._token_uri,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
        )
        response.raise_for_status()
        payload: Any = response.json()
        if not isinstance(payload, dict) or "access_token" not in payload:
            raise ValueError("Google token endpoint did not return an access_token")
        self._access_token = str(payload["access_token"])
        self._access_token_expires_at = now + timedelta(
            seconds=int(payload.get("expires_in", 3600))
        )
        return self._access_token


def _read_service_account(path: str | Path) -> dict[str, str]:
    account: Any = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(account, dict):
        raise ValueError(f"service account file {path} must contain a JSON object")
    try:
        return {
            "client_email": str(account["client_email"]),
            "private_key": str(account["private_key"]),
            "token_uri": str(account.get("token_uri") or DEFAULT_TOKEN_URI),
        }
    except KeyError as exc:
        raise ValueError(f"service account file {path} is missing {exc}") from None


def _contact_description(contact: Contact) -> str:
    parts = [f"Customer: {contact.name}"]
    if contact.phone:
        parts.append(f"Phone: {contact.phone}")
    if contact.email:
        parts.append(f"Email: {contact.email}")
    return "\n".join(parts)


__all__ = ["API_BASE", "CALENDAR_SCOPE", "DEFAULT_TOKEN_URI", "GoogleCalendar"]
