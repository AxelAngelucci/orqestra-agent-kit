"""Tests for the Google Calendar adapter (service-account JWT + Calendar v3 API).

The Google side is faked with respx: a token endpoint, ``freeBusy`` and the
``events`` collection. The service-account key is generated at test time, so no
credential is ever committed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from tests.contract import suite as conformance

from agent_kit.adapters.calendar.google import GoogleCalendar
from agent_kit.ports import Calendar

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
CALENDAR_ID = "agenda@example.com"
TOKEN_URI = "https://oauth2.googleapis.com/token"
CALENDAR_API = "https://www.googleapis.com/calendar/v3"
CONTACT = conformance.make_contact()


def _private_key_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


@pytest.fixture(scope="module")
def service_account_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("google") / "service-account.json"
    path.write_text(
        json.dumps(
            {
                "type": "service_account",
                "client_email": "agent@demo-project.iam.gserviceaccount.com",
                "private_key": _private_key_pem(),
                "token_uri": TOKEN_URI,
                "project_id": "demo-project",
            }
        ),
        encoding="utf-8",
    )
    return path


class FakeCalendarApi:
    """Stateful fake of Google Calendar token, ``freeBusy`` and ``events`` endpoints."""

    def __init__(self) -> None:
        self.events: dict[str, dict[str, Any]] = {}
        self.created: list[dict[str, Any]] = []
        self.busy: list[dict[str, str]] = []
        self.requests: list[httpx.Request] = []
        self._sequence = 0

    @property
    def token_requests(self) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.host == "oauth2.googleapis.com"]

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        body: dict[str, Any] = {}
        if request.content and request.headers.get("content-type", "").startswith(
            "application/json"
        ):
            body = json.loads(request.content)

        if path == "/token":
            return httpx.Response(
                200, json={"access_token": "ya29.fake", "expires_in": 3600, "token_type": "Bearer"}
            )
        if path.endswith("/freeBusy"):
            return httpx.Response(
                200,
                json={
                    "kind": "calendar#freeBusy",
                    "calendars": {CALENDAR_ID: {"busy": self.busy}},
                },
            )
        if request.method == "POST" and path.endswith("/events"):
            self._sequence += 1
            event = {"id": f"event-{self._sequence}", **body}
            self.events[event["id"]] = event
            self.created.append(event)
            self._add_busy(body["start"]["dateTime"], body["end"]["dateTime"])
            return httpx.Response(200, json=event)
        event_id = path.rsplit("/", 1)[-1]
        if request.method == "PATCH" and event_id in self.events:
            self.events[event_id].update(body)
            self.busy = []
            for stored in self.events.values():
                self._add_busy(stored["start"]["dateTime"], stored["end"]["dateTime"])
            return httpx.Response(200, json=self.events[event_id])
        if request.method == "DELETE" and event_id in self.events:
            removed = self.events.pop(event_id)
            self.busy = [
                item for item in self.busy if item["start"] != removed["start"]["dateTime"]
            ]
            return httpx.Response(204)
        return httpx.Response(404, json={"error": {"code": 404, "message": "Not Found"}})

    def _add_busy(self, start: str, end: str) -> None:
        self.busy.append({"start": start, "end": end})


@pytest.fixture()
def calendar_api() -> Iterator[FakeCalendarApi]:
    fake = FakeCalendarApi()
    with respx.mock(assert_all_called=False) as router:
        router.route(url__regex=r"https://oauth2\.googleapis\.com/.*").mock(side_effect=fake.handle)
        router.route(url__regex=r"https://www\.googleapis\.com/.*").mock(side_effect=fake.handle)
        yield fake


def test_google_calendar_satisfies_the_calendar_port(
    service_account_file: Path,
) -> None:
    assert (
        isinstance(GoogleCalendar(service_account_file, CALENDAR_ID, httpx.AsyncClient()), Calendar)
        is True
    )


async def test_google_calendar_conformance(
    service_account_file: Path, calendar_api: FakeCalendarApi
) -> None:
    async with httpx.AsyncClient() as http:
        calendar = GoogleCalendar(service_account_file, CALENDAR_ID, http)
        await conformance.check_calendar(
            calendar, service="server", start=NOW, end=NOW + timedelta(hours=3)
        )

    assert calendar_api.created, "the booking must create a calendar event"
    assert len(calendar_api.token_requests) == 1, "the access token is cached between calls"


async def test_google_calendar_requests_events_with_contact_details(
    service_account_file: Path, calendar_api: FakeCalendarApi
) -> None:
    async with httpx.AsyncClient() as http:
        calendar = GoogleCalendar(service_account_file, CALENDAR_ID, http)
        slots = await calendar.free_slots("server", NOW, NOW + timedelta(hours=2))
        booking = await calendar.reserve(slots[0], CONTACT)

    event = calendar_api.events[booking.id]
    assert event["start"]["dateTime"] == slots[0].start.isoformat()
    assert event["end"]["dateTime"] == slots[0].end.isoformat()
    assert CONTACT.name in event["summary"]
    assert CONTACT.phone is not None
    assert CONTACT.phone in event["description"]


async def test_google_calendar_signs_a_service_account_jwt(
    service_account_file: Path, calendar_api: FakeCalendarApi
) -> None:
    async with httpx.AsyncClient() as http:
        calendar = GoogleCalendar(service_account_file, CALENDAR_ID, http)
        await calendar.free_slots("server", NOW, NOW + timedelta(hours=1))

    request = calendar_api.token_requests[0]
    form = parse_qs(request.content.decode())
    assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]

    claims = jwt.decode(form["assertion"][0], options={"verify_signature": False})
    assert claims["iss"] == "agent@demo-project.iam.gserviceaccount.com"
    assert claims["aud"] == TOKEN_URI
    assert "auth/calendar" in claims["scope"]
    assert int(claims["exp"]) > int(claims["iat"])

    free_busy = next(item for item in calendar_api.requests if item.url.path.endswith("freeBusy"))
    assert free_busy.headers["authorization"] == "Bearer ya29.fake"
    assert json.loads(free_busy.content)["items"] == [{"id": CALENDAR_ID}]


async def test_google_calendar_skips_busy_intervals(
    service_account_file: Path, calendar_api: FakeCalendarApi
) -> None:
    calendar_api.busy = [{"start": NOW.isoformat(), "end": (NOW + timedelta(hours=1)).isoformat()}]

    async with httpx.AsyncClient() as http:
        calendar = GoogleCalendar(service_account_file, CALENDAR_ID, http)
        slots = await calendar.free_slots("server", NOW, NOW + timedelta(hours=2))

    assert [slot.start for slot in slots] == [
        NOW + timedelta(hours=1),
        NOW + timedelta(hours=1, minutes=30),
    ]


async def test_google_calendar_rejects_a_busy_slot(
    service_account_file: Path, calendar_api: FakeCalendarApi
) -> None:
    calendar_api.busy = [{"start": NOW.isoformat(), "end": (NOW + timedelta(hours=1)).isoformat()}]

    async with httpx.AsyncClient() as http:
        calendar = GoogleCalendar(service_account_file, CALENDAR_ID, http)
        busy_slot = (
            await calendar.free_slots("server", NOW + timedelta(hours=2), NOW + timedelta(hours=3))
        )[0]
        calendar_api.busy.append(
            {"start": busy_slot.start.isoformat(), "end": busy_slot.end.isoformat()}
        )

        with pytest.raises(LookupError):
            await calendar.reserve(busy_slot, CONTACT)


async def test_google_calendar_rejects_unknown_events(
    service_account_file: Path, calendar_api: FakeCalendarApi
) -> None:
    async with httpx.AsyncClient() as http:
        calendar = GoogleCalendar(service_account_file, CALENDAR_ID, http)
        free = await calendar.free_slots("server", NOW, NOW + timedelta(hours=1))

        with pytest.raises(LookupError):
            await calendar.reschedule("missing-event", free[0])

        with pytest.raises(LookupError):
            await calendar.cancel("missing-event")
