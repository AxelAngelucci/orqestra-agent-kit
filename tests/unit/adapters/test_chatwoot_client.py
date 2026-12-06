"""Chatwoot Platform API client: paths, payloads and error mapping."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from agent_kit.adapters.inbox.chatwoot.client import ChatwootAPIError, ChatwootClient
from agent_kit.config import Settings
from agent_kit.domain import InboxStatus

BASE_URL = "https://chatwoot.example.com"
API_TOKEN = "api-token-123"
ACCOUNT_ID = 1
PREFIX = f"{BASE_URL}/api/v1/accounts/{ACCOUNT_ID}"


def make_client(http: httpx.AsyncClient | None = None) -> ChatwootClient:
    return ChatwootClient(BASE_URL, API_TOKEN, ACCOUNT_ID, http=http)


async def test_create_message_posts_content_and_privacy() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/api/v1/accounts/1/conversations/42/messages").respond(
            200, json={"id": 900, "content": "hola"}
        )

        result = await client.create_message(42, "hola")
        await client.create_message(42, "internal", private=True)

    assert result == {"id": 900, "content": "hola"}
    first, second = route.calls[0].request, route.calls[1].request
    assert json.loads(first.content) == {
        "content": "hola",
        "message_type": "outgoing",
        "private": False,
    }
    assert json.loads(second.content)["private"] is True
    assert route.calls[0].request.headers["api_access_token"] == API_TOKEN
    assert route.calls[0].request.headers["content-type"] == "application/json"
    await client.aclose()


async def test_toggle_status_accepts_the_port_enum() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/api/v1/accounts/1/conversations/42/toggle_status").respond(
            200,
            json={"payload": {"success": True, "current_status": "open", "conversation_id": 42}},
        )

        result = await client.toggle_status(42, InboxStatus.OPEN)
        await client.toggle_status(42, InboxStatus.PENDING)

    assert result["payload"]["current_status"] == "open"
    assert json.loads(route.calls[0].request.content) == {"status": "open"}
    assert json.loads(route.calls[1].request.content) == {"status": "pending"}
    await client.aclose()


async def test_add_labels_posts_the_label_list() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/api/v1/accounts/1/conversations/42/labels").respond(
            200, json={"payload": ["hot-lead", "handoff"]}
        )

        result = await client.add_labels(42, ["hot-lead", "handoff"])

    assert result == {"payload": ["hot-lead", "handoff"]}
    assert json.loads(route.calls.last.request.content) == {"labels": ["hot-lead", "handoff"]}
    await client.aclose()


async def test_list_conversations_unwraps_payload_and_sends_filters() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.get("/api/v1/accounts/1/conversations").respond(
            200,
            json={
                "data": {
                    "meta": {"all_count": 2},
                    "payload": [{"id": 42, "status": "pending"}, {"id": 43, "status": "open"}],
                }
            },
        )

        conversations = await client.list_conversations(status="pending", page=2)

    assert [item["id"] for item in conversations] == [42, 43]
    params = route.calls.last.request.url.params
    assert params["status"] == "pending"
    assert params["page"] == "2"
    await client.aclose()


async def test_get_contact_unwraps_payload() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        mock.get("/api/v1/accounts/1/contacts/7").respond(
            200, json={"payload": {"id": 7, "name": "Ada", "phone_number": "+15550001111"}}
        )

        contact = await client.get_contact(7)

    assert contact == {"id": 7, "name": "Ada", "phone_number": "+15550001111"}
    await client.aclose()


async def test_search_contacts_queries_by_term() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.get("/api/v1/accounts/1/contacts/search").respond(
            200, json={"payload": [{"id": 7, "phone_number": "+15550001111"}]}
        )

        contacts = await client.search_contacts("+15550001111")

    assert [item["id"] for item in contacts] == [7]
    assert route.calls.last.request.url.params["q"] == "+15550001111"
    await client.aclose()


async def test_create_contact_posts_a_contact_payload() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/api/v1/accounts/1/contacts").respond(
            200, json={"payload": {"contact": {"id": 8, "name": "Ada"}}}
        )

        contact = await client.create_contact(
            name="Ada",
            phone_number="+15550001111",
            custom_attributes={"stage": "new"},
        )

    assert contact == {"id": 8, "name": "Ada"}
    body = json.loads(route.calls.last.request.content)
    assert body == {
        "name": "Ada",
        "phone_number": "+15550001111",
        "custom_attributes": {"stage": "new"},
    }
    await client.aclose()


async def test_update_contact_puts_only_the_fields_it_receives() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.put("/api/v1/accounts/1/contacts/8").respond(
            200, json={"payload": {"id": 8, "name": "Ada Lovelace"}}
        )

        contact = await client.update_contact(8, name="Ada Lovelace")

    assert contact == {"id": 8, "name": "Ada Lovelace"}
    assert json.loads(route.calls.last.request.content) == {"name": "Ada Lovelace"}
    await client.aclose()


async def test_add_contact_note_posts_content() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/api/v1/accounts/1/contacts/8/notes").respond(
            200, json={"id": 55, "content": "Called about the SUV."}
        )

        note = await client.add_contact_note(8, "Called about the SUV.")

    assert note["id"] == 55
    assert json.loads(route.calls.last.request.content) == {"content": "Called about the SUV."}
    await client.aclose()


async def test_api_errors_are_raised_with_status_and_path() -> None:
    client = make_client()
    with respx.mock(base_url=BASE_URL) as mock:
        mock.post("/api/v1/accounts/1/conversations/42/messages").respond(
            404, json={"error": "Conversation not found"}
        )

        with pytest.raises(ChatwootAPIError) as excinfo:
            await client.create_message(42, "hola")

    assert excinfo.value.status_code == 404
    assert "conversations/42/messages" in str(excinfo.value)
    await client.aclose()


async def test_injected_http_client_is_used_and_left_open() -> None:
    with respx.mock(base_url=BASE_URL) as mock:
        mock.post("/api/v1/accounts/1/conversations/42/messages").respond(200, json={"id": 1})
        http = httpx.AsyncClient()
        client = make_client(http=http)

        await client.create_message(42, "hola")

        assert mock.calls.call_count == 1
        await client.aclose()
        assert http.is_closed is False, "an injected client belongs to the caller"
    await http.aclose()


async def test_base_url_trailing_slash_is_normalized() -> None:
    client = ChatwootClient(f"{BASE_URL}/", API_TOKEN, ACCOUNT_ID)
    with respx.mock as mock:
        route = mock.post(f"{PREFIX}/conversations/42/messages").respond(200, json={"id": 1})

        await client.create_message(42, "hola")

    assert route.called
    await client.aclose()


def test_from_settings_builds_a_client_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CHATWOOT_BASE_URL", "https://chatwoot.example.com/")
    monkeypatch.setenv("CHATWOOT_ACCOUNT_ID", "7")
    monkeypatch.setenv("CHATWOOT_API_TOKEN", "token-from-env")

    client = ChatwootClient.from_settings(Settings())

    assert client.base_url == "https://chatwoot.example.com"
    assert client.account_id == "7"


def test_from_settings_rejects_incomplete_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHATWOOT_BASE_URL", "https://chatwoot.example.com")
    monkeypatch.setenv("CHATWOOT_ACCOUNT_ID", "7")

    with pytest.raises(ValueError, match="CHATWOOT_API_TOKEN"):
        ChatwootClient.from_settings(Settings())
