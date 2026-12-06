"""Tests for the HubSpot CRM adapter, against a stateful fake of the v3 endpoints.

The fake mirrors the public API documented by HubSpot (``POST
/crm/v3/objects/contacts/search``, ``POST|PATCH /crm/v3/objects/contacts`` and
``POST /crm/v3/objects/notes`` with a ``HUBSPOT_DEFINED`` note-to-contact
association), so the tests exercise the real HTTP calls and payloads.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx
from tests.contract import suite as conformance

from agent_kit.adapters.crm.hubspot import HubSpotCRM
from agent_kit.ports import CRM

API_TOKEN = "pat-test-token"
NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


class FakeHubSpot:
    """Minimal stateful HubSpot CRM v3 stand-in for contacts and notes."""

    def __init__(self) -> None:
        self.contacts: dict[str, dict[str, Any]] = {}
        self.notes: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self._sequence = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        if request.method == "POST" and path == "/crm/v3/objects/contacts/search":
            return self._search(body)
        if request.method == "POST" and path == "/crm/v3/objects/contacts":
            return self._create(body)
        if request.method == "PATCH" and path.startswith("/crm/v3/objects/contacts/"):
            return self._update(path.rsplit("/", 1)[-1], body)
        if request.method == "POST" and path == "/crm/v3/objects/notes":
            return self._create_note(body)
        return self._not_found()

    def _search(self, body: dict[str, Any]) -> httpx.Response:
        filters = body["filterGroups"][0]["filters"]
        matches = [
            contact
            for contact in self.contacts.values()
            if all(
                contact["properties"].get(item["propertyName"]) == item["value"] for item in filters
            )
        ]
        return httpx.Response(200, json={"total": len(matches), "results": matches})

    def _create(self, body: dict[str, Any]) -> httpx.Response:
        self._sequence += 1
        contact = {"id": f"hs-{self._sequence}", "properties": dict(body["properties"])}
        self.contacts[contact["id"]] = contact
        return httpx.Response(201, json=contact)

    def _update(self, contact_id: str, body: dict[str, Any]) -> httpx.Response:
        contact = self.contacts.get(contact_id)
        if contact is None:
            return self._not_found()
        contact["properties"].update(body["properties"])
        return httpx.Response(200, json=contact)

    def _create_note(self, body: dict[str, Any]) -> httpx.Response:
        associations = body.get("associations") or []
        if associations:
            contact_id = associations[0]["to"]["id"]
            if contact_id not in self.contacts:
                return self._not_found()
        self.notes.append(body)
        return httpx.Response(201, json={"id": f"note-{len(self.notes)}"})

    @staticmethod
    def _not_found() -> httpx.Response:
        return httpx.Response(404, json={"message": "not found", "category": "OBJECT_NOT_FOUND"})

    def writes(self, method: str, needle: str) -> list[dict[str, Any]]:
        return [
            json.loads(request.content)
            for request in self.requests
            if request.method == method and needle in request.url.path
        ]


@pytest.fixture()
def hubspot() -> Iterator[FakeHubSpot]:
    fake = FakeHubSpot()
    with respx.mock(assert_all_called=False) as router:
        router.route(url__regex=r"https://api\.hubapi\.com/.*").mock(side_effect=fake.handle)
        yield fake


def test_hubspot_crm_satisfies_the_crm_port() -> None:
    assert isinstance(HubSpotCRM(api_token=API_TOKEN, http=httpx.AsyncClient()), CRM)


async def test_hubspot_crm_conformance(hubspot: FakeHubSpot) -> None:
    async with httpx.AsyncClient() as http:
        crm = HubSpotCRM(api_token=API_TOKEN, http=http)
        await conformance.check_crm(crm)

    assert hubspot.contacts, "the contact must be created through the API"
    assert all(
        request.headers["authorization"] == f"Bearer {API_TOKEN}" for request in hubspot.requests
    )


async def test_hubspot_crm_writes_stage_next_step_and_notes(hubspot: FakeHubSpot) -> None:
    async with httpx.AsyncClient() as http:
        crm = HubSpotCRM(api_token=API_TOKEN, http=http)
        created = await crm.upsert_contact(conformance.make_contact())
        await crm.set_stage(created.id or "", "qualified")
        await crm.set_next_step(created.id or "", "call back", NOW)
        await crm.set_next_step(created.id or "", "send brochure")
        await crm.add_note(created.id or "", "Called about the SUV.")

    stage = hubspot.writes("PATCH", "/contacts/")[0]["properties"]
    assert stage == {"stage": "qualified"}

    next_steps = hubspot.writes("PATCH", "/contacts/")[1:3]
    assert next_steps[0]["properties"]["next_step"] == "call back"
    assert next_steps[0]["properties"]["next_step_due"] == NOW.isoformat()
    assert next_steps[1]["properties"]["next_step_due"] == "", "a missing due date clears the field"

    note = hubspot.notes[0]
    assert note["properties"]["hs_note_body"] == "Called about the SUV."
    assert note["associations"] == [
        {
            "to": {"id": created.id},
            "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 202}],
        }
    ]


async def test_hubspot_crm_reads_the_contact_back_with_its_properties(hubspot: FakeHubSpot) -> None:
    hubspot.contacts["hs-9"] = {
        "id": "hs-9",
        "properties": {
            "firstname": "Ada",
            "lastname": "Lovelace",
            "phone": "+15550001111",
            "email": "ada@example.com",
            "stage": "qualified",
        },
    }

    async with httpx.AsyncClient() as http:
        crm = HubSpotCRM(api_token=API_TOKEN, http=http)
        found = await crm.find_contact("+15550001111")

    assert found is not None
    assert found.id == "hs-9"
    assert found.name == "Ada Lovelace"
    assert found.email == "ada@example.com"
    assert found.stage == "qualified"

    search = hubspot.writes("POST", "/contacts/search")[0]
    assert search["filterGroups"] == [
        {"filters": [{"propertyName": "phone", "operator": "EQ", "value": "+15550001111"}]}
    ]


async def test_hubspot_crm_searches_by_email(hubspot: FakeHubSpot) -> None:
    async with httpx.AsyncClient() as http:
        crm = HubSpotCRM(api_token=API_TOKEN, http=http)
        assert await crm.find_contact("ada@example.com") is None

    search = hubspot.writes("POST", "/contacts/search")[0]
    assert search["filterGroups"][0]["filters"][0]["propertyName"] == "email"


@pytest.mark.parametrize("method", ["set_stage", "add_note", "set_next_step"])
async def test_hubspot_crm_raises_lookup_error_for_unknown_contacts(
    hubspot: FakeHubSpot, method: str
) -> None:
    async with httpx.AsyncClient() as http:
        crm = HubSpotCRM(api_token=API_TOKEN, http=http)
        with pytest.raises(LookupError):
            if method == "set_stage":
                await crm.set_stage("missing", "qualified")
            elif method == "add_note":
                await crm.add_note("missing", "note")
            else:
                await crm.set_next_step("missing", "call back")
