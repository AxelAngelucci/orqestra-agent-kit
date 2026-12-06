"""Chatwoot contacts as the CRM port, verified with the contract suite."""

from __future__ import annotations

import json
import re

import httpx
import pytest
import respx
from tests.contract import suite as conformance

from agent_kit.adapters.crm.chatwoot.crm import ChatwootCRM
from agent_kit.adapters.inbox.chatwoot.client import ChatwootClient
from agent_kit.domain import Contact

BASE_URL = "https://chatwoot.example.com"
ACCOUNT_ID = 1
API_TOKEN = "api-token-123"
PREFIX = f"{BASE_URL}/api/v1/accounts/{ACCOUNT_ID}"

_CONTACT_PATH = re.compile(rf"^{re.escape(PREFIX)}/contacts/(?P<contact_id>[^/]+)$")
_NOTE_PATH = re.compile(rf"^{re.escape(PREFIX)}/contacts/(?P<contact_id>[^/]+)/notes$")


class FakeContactsAPI:
    """Stateful stand-in for the Chatwoot contacts endpoints used by the CRM."""

    def __init__(self) -> None:
        self.records: dict[str, dict[str, object]] = {}
        self.notes: dict[str, list[str]] = {}
        self._sequence = 0

    def mount(self, mock: respx.MockRouter) -> None:
        mock.get(f"{PREFIX}/contacts/search").mock(side_effect=self.search)
        mock.post(f"{PREFIX}/contacts").mock(side_effect=self.create)
        mock.get(url__regex=_CONTACT_PATH).mock(side_effect=self.get)
        mock.put(url__regex=_CONTACT_PATH).mock(side_effect=self.update)
        mock.post(url__regex=_NOTE_PATH).mock(side_effect=self.note)

    async def search(self, request: httpx.Request) -> httpx.Response:
        needle = (request.url.params.get("q") or "").strip()
        matches = [
            record
            for record in self.records.values()
            if _same_phone(record.get("phone_number"), needle)
            or _same_email(record.get("email"), needle)
        ]
        return httpx.Response(200, json={"payload": matches})

    async def create(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self._sequence += 1
        record = {
            "id": self._sequence,
            "name": body.get("name"),
            "phone_number": body.get("phone_number"),
            "email": body.get("email"),
            "custom_attributes": dict(body.get("custom_attributes") or {}),
            "label_list": [],
        }
        self.records[str(self._sequence)] = record
        return httpx.Response(200, json={"payload": {"contact": record}})

    async def get(self, request: httpx.Request, contact_id: str = "") -> httpx.Response:
        if contact_id not in self.records:
            return _missing()
        return httpx.Response(200, json={"payload": self.records[contact_id]})

    async def update(self, request: httpx.Request, contact_id: str = "") -> httpx.Response:
        if contact_id not in self.records:
            return _missing()
        record = self.records[contact_id]
        body = json.loads(request.content)
        for key in ("name", "phone_number", "email"):
            if key in body:
                record[key] = body[key]
        custom = dict(record.get("custom_attributes") or {})
        for key, value in (body.get("custom_attributes") or {}).items():
            if value is None:
                custom.pop(key, None)  # Chatwoot clears an attribute sent as null
            else:
                custom[key] = value
        record["custom_attributes"] = custom
        return httpx.Response(200, json={"payload": record})

    async def note(self, request: httpx.Request, contact_id: str = "") -> httpx.Response:
        if contact_id not in self.records:
            return _missing()
        content = json.loads(request.content)["content"]
        self.notes.setdefault(contact_id, []).append(content)
        return httpx.Response(200, json={"id": len(self.notes[contact_id]), "content": content})


def _missing() -> httpx.Response:
    return httpx.Response(404, json={"error": "Contact not found"})


def _same_phone(value: object, needle: str) -> bool:
    if not isinstance(value, str) or not needle:
        return False
    digits = re.sub(r"\D", "", value)
    return bool(digits) and digits == re.sub(r"\D", "", needle)


def _same_email(value: object, needle: str) -> bool:
    return isinstance(value, str) and "@" in needle and value.casefold() == needle.casefold()


def make_crm() -> ChatwootCRM:
    client = ChatwootClient(BASE_URL, API_TOKEN, ACCOUNT_ID, http=httpx.AsyncClient())
    return ChatwootCRM(client)


async def test_crm_conformance() -> None:
    crm = make_crm()
    api = FakeContactsAPI()
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        api.mount(mock)

        await conformance.check_crm(crm)

    await crm.client.aclose()


async def test_created_contact_round_trips_stage_labels_and_attributes() -> None:
    crm = make_crm()
    api = FakeContactsAPI()
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        api.mount(mock)

        created = await crm.upsert_contact(
            Contact(
                name="Ada Lovelace",
                phone="+15550001111",
                email="ada@example.com",
                stage="qualified",
                labels=["inbound"],
                attributes={"source": "whatsapp"},
            )
        )
        found = await crm.find_contact("+15550001111")

    assert created.id == "1"
    assert created.stage == "qualified"
    assert created.attributes == {"source": "whatsapp"}
    assert found == created
    await crm.client.aclose()


async def test_upsert_updates_an_existing_contact_by_phone() -> None:
    crm = make_crm()
    api = FakeContactsAPI()
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        api.mount(mock)

        await crm.upsert_contact(Contact(name="Ada", phone="+15550001111"))
        updated = await crm.upsert_contact(Contact(name="Ada Byron", phone="+15550001111"))

    assert updated.id == "1"
    assert updated.name == "Ada Byron"
    assert len(api.records) == 1, "a contact with the same phone must be updated, not duplicated"
    await crm.client.aclose()


async def test_set_stage_and_next_step_write_custom_attributes() -> None:
    crm = make_crm()
    api = FakeContactsAPI()
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        api.mount(mock)

        created = await crm.upsert_contact(Contact(name="Ada", phone="+15550001111"))
        assert created.id is not None
        await crm.set_stage(created.id, "won")
        await crm.set_next_step(created.id, "send brochure")
        await crm.set_next_step(created.id, "call back", conformance.NOW)
        await crm.add_note(created.id, "Called about the SUV.")

    attributes = api.records["1"]["custom_attributes"]
    assert attributes == {
        "stage": "won",
        "next_step": "call back",
        "next_step_due": "2026-01-15T12:00:00+00:00",
    }
    assert api.notes["1"] == ["Called about the SUV."]
    await crm.client.aclose()


async def test_set_next_step_clears_the_due_date_when_omitted() -> None:
    crm = make_crm()
    api = FakeContactsAPI()
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        api.mount(mock)

        created = await crm.upsert_contact(Contact(name="Ada", phone="+15550001111"))
        assert created.id is not None
        await crm.set_next_step(created.id, "call back", conformance.NOW)
        await crm.set_next_step(created.id, "send brochure")

    attributes = api.records["1"]["custom_attributes"]
    assert attributes["next_step"] == "send brochure"
    assert "next_step_due" not in attributes
    await crm.client.aclose()


async def test_unknown_contact_ids_raise_lookuperror() -> None:
    crm = make_crm()
    api = FakeContactsAPI()
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        api.mount(mock)

        with pytest.raises(LookupError, match="unknown Chatwoot contact: 999"):
            await crm.set_stage("999", "lost")
        with pytest.raises(LookupError, match="unknown Chatwoot contact: 999"):
            await crm.add_note("999", "note")
        with pytest.raises(LookupError, match="unknown Chatwoot contact: 999"):
            await crm.set_next_step("999", "call back")

    await crm.client.aclose()


async def test_find_contact_returns_none_for_an_unknown_contact() -> None:
    crm = make_crm()
    api = FakeContactsAPI()
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        api.mount(mock)

        assert await crm.find_contact("+15559998888") is None
        assert await crm.find_contact("nobody@example.com") is None

    await crm.client.aclose()
