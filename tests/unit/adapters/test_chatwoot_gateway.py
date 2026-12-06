"""Chatwoot WhatsApp channel gateway: inbound parsing, status sync and sending."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest
import respx
from tests.contract import suite as conformance
from tests.contract.support import MemoryConversationStore

from agent_kit.adapters.inbox.chatwoot.client import ChatwootClient
from agent_kit.adapters.inbox.chatwoot.gateway import ChatwootWhatsAppGateway
from agent_kit.adapters.inbox.chatwoot.webhook import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    InvalidSignatureError,
)
from agent_kit.domain import AttachmentKind, Channel, InboxStatus

BASE_URL = "https://chatwoot.example.com"
ACCOUNT_ID = 1
API_TOKEN = "api-token-123"
SECRET = "chatwoot-webhook-secret"
TIMESTAMP = "1768478400"


def sign(body: bytes, secret: str = SECRET) -> dict[str, str]:
    digest = hmac.new(
        secret.encode(), f"{TIMESTAMP}.{body.decode()}".encode(), hashlib.sha256
    ).hexdigest()
    return {SIGNATURE_HEADER: f"sha256={digest}", TIMESTAMP_HEADER: TIMESTAMP}


def fresh() -> float:
    """Clock of a delivery that arrived immediately after Chatwoot signed it."""
    return float(TIMESTAMP)


def webhook(**overrides: object) -> bytes:
    """Build a ``message_created`` webhook body for the WhatsApp inbox."""
    body: dict[str, object] = {
        "event": "message_created",
        "id": 101,
        "content": "Hola, me interesa el sedan",
        "created_at": "2026-01-15T12:00:00.000Z",
        "message_type": "incoming",
        "content_type": "text",
        "private": False,
        "sender": {"id": 7, "name": "Ada", "type": "contact"},
        "contact": {"id": 7, "name": "Ada", "phone_number": "+15550001111"},
        "inbox": {"id": 3, "name": "WhatsApp"},
        "conversation": {"id": 42, "status": "pending", "inbox_id": 3},
        "account": {"id": 1, "name": "Agent Kit"},
    }
    body.update(overrides)
    return json.dumps(body).encode()


def make_gateway(
    store: MemoryConversationStore | None = None,
    clock: Callable[[], float] = fresh,
) -> ChatwootWhatsAppGateway:
    client = ChatwootClient(BASE_URL, API_TOKEN, ACCOUNT_ID, http=httpx.AsyncClient())
    return ChatwootWhatsAppGateway(
        client,
        store if store is not None else MemoryConversationStore(),
        channel_account_id="inbox-3",
        secret=SECRET,
        clock=clock,
    )


async def test_gateway_exposes_the_whatsapp_channel() -> None:
    gateway = make_gateway()

    assert gateway.channel is Channel.WHATSAPP
    await gateway.client.aclose()


async def test_parse_inbound_maps_a_pending_customer_message() -> None:
    gateway = make_gateway()
    body = webhook()

    message = await gateway.parse_inbound(body, sign(body))

    assert message is not None
    assert message.id == "101"
    assert message.text == "Hola, me interesa el sedan"
    assert message.sender_id == "7"
    assert message.received_at == datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
    assert message.conversation.channel is Channel.WHATSAPP
    assert message.conversation.channel_account_id == "inbox-3"
    assert message.conversation.customer_id == "+15550001111"
    assert message.conversation.inbox_conversation_id == "42"
    assert message.attachments == []
    await gateway.client.aclose()


@pytest.mark.parametrize(
    "overrides",
    [
        {"message_type": "outgoing"},
        {"message_type": "template"},
        {"private": True},
        {"conversation": {"id": 42, "status": "open", "inbox_id": 3}},
        {"conversation": {"id": 42, "status": "resolved", "inbox_id": 3}},
        {"event": "message_updated"},
        {"event": "conversation_created"},
    ],
)
async def test_parse_inbound_ignores_payloads_that_are_not_new_customer_messages(
    overrides: dict[str, object],
) -> None:
    gateway = make_gateway()
    body = webhook(**overrides)

    assert await gateway.parse_inbound(body, sign(body)) is None
    await gateway.client.aclose()


async def test_parse_inbound_accepts_the_integer_message_type_of_the_platform_api() -> None:
    gateway = make_gateway()
    body = webhook(message_type=0)

    message = await gateway.parse_inbound(body, sign(body))

    assert message is not None
    assert message.text == "Hola, me interesa el sedan"
    await gateway.client.aclose()


async def test_parse_inbound_rejects_a_tampered_body() -> None:
    gateway = make_gateway()
    body = webhook()
    headers = sign(body)

    with pytest.raises(InvalidSignatureError):
        await gateway.parse_inbound(webhook(content="hacked"), headers)
    await gateway.client.aclose()


async def test_parse_inbound_rejects_a_missing_signature() -> None:
    gateway = make_gateway()
    body = webhook()

    with pytest.raises(InvalidSignatureError):
        await gateway.parse_inbound(body, {})

    with pytest.raises(InvalidSignatureError):
        await gateway.parse_inbound(body, sign(body, secret="wrong-secret"))
    await gateway.client.aclose()


async def test_parse_inbound_rejects_a_delivery_without_a_timestamp() -> None:
    gateway = make_gateway()
    body = webhook()
    headers = {SIGNATURE_HEADER: sign(body)[SIGNATURE_HEADER]}

    with pytest.raises(InvalidSignatureError):
        await gateway.parse_inbound(body, headers)
    await gateway.client.aclose()


async def test_parse_inbound_rejects_a_stale_delivery() -> None:
    gateway = make_gateway(clock=lambda: float(TIMESTAMP) + 301)
    body = webhook()

    with pytest.raises(InvalidSignatureError):
        await gateway.parse_inbound(body, sign(body))
    await gateway.client.aclose()


async def test_audio_attachment_carries_the_transcription() -> None:
    gateway = make_gateway()
    body = webhook(
        content="",
        content_type="voice_call",
        attachments=[
            {
                "id": 1,
                "file_type": "audio",
                "data_url": "https://cdn.example.com/audio/1.ogg",
                "transcribed_text": "Quiero cotizar un sedan",
            }
        ],
    )

    message = await gateway.parse_inbound(body, sign(body))

    assert message is not None
    assert message.text == "Quiero cotizar un sedan"
    assert len(message.attachments) == 1
    attachment = message.attachments[0]
    assert attachment.kind is AttachmentKind.AUDIO
    assert attachment.url == "https://cdn.example.com/audio/1.ogg"
    assert attachment.transcription == "Quiero cotizar un sedan"
    await gateway.client.aclose()


async def test_image_attachment_carries_the_caption_as_description() -> None:
    gateway = make_gateway()
    body = webhook(
        content="Mira este modelo",
        attachments=[
            {"id": 2, "file_type": "image", "data_url": "https://cdn.example.com/images/2.jpg"}
        ],
    )

    message = await gateway.parse_inbound(body, sign(body))

    assert message is not None
    assert message.text == "Mira este modelo"
    assert message.attachments[0].kind is AttachmentKind.IMAGE
    assert message.attachments[0].url == "https://cdn.example.com/images/2.jpg"
    assert message.attachments[0].description == "Mira este modelo"
    await gateway.client.aclose()


@pytest.mark.parametrize(
    ("status", "expected"),
    [("open", InboxStatus.OPEN), ("pending", InboxStatus.PENDING)],
)
async def test_conversation_status_changes_are_recorded_in_the_store(
    status: str, expected: InboxStatus
) -> None:
    store = MemoryConversationStore()
    gateway = make_gateway(store)
    body = json.dumps(
        {
            "event": "conversation_status_changed",
            "id": 42,
            "status": status,
            "conversation": {"id": 42, "status": status, "inbox_id": 3},
            "contact": {"id": 7, "phone_number": "+15550001111"},
        }
    ).encode()

    assert await gateway.parse_inbound(body, sign(body)) is None

    conversation = await store.get(
        conformance.make_ref(channel_account_id="inbox-3", customer_id="+15550001111")
    )
    assert conversation is not None
    assert conversation.status is expected
    await gateway.client.aclose()


async def test_send_posts_an_outgoing_public_message() -> None:
    gateway = make_gateway()
    body = webhook()
    message = await gateway.parse_inbound(body, sign(body))
    assert message is not None

    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post("/api/v1/accounts/1/conversations/42/messages").respond(
            200, json={"id": 901}
        )

        await gateway.send(message.conversation, "Claro, te paso la cotizacion.")

    assert json.loads(route.calls.last.request.content) == {
        "content": "Claro, te paso la cotizacion.",
        "message_type": "outgoing",
        "private": False,
    }
    await gateway.client.aclose()


async def test_channel_gateway_conformance() -> None:
    gateway = make_gateway()
    body = webhook()

    with respx.mock(base_url=BASE_URL) as mock:
        mock.post("/api/v1/accounts/1/conversations/42/messages").respond(200, json={"id": 901})

        await conformance.check_channel_gateway(
            gateway,
            inbound_payload=body,
            inbound_headers=sign(body),
            channel=Channel.WHATSAPP,
        )

        assert mock.calls.call_count == 1

    await gateway.client.aclose()
