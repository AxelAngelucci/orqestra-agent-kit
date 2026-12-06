"""Unit tests for the Meta WhatsApp Cloud API channel gateway."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import pytest
import respx
from pydantic import SecretStr
from tests.contract.suite import check_channel_gateway

from agent_kit.adapters.channels.whatsapp_meta.gateway import MetaWhatsAppGateway
from agent_kit.domain import AttachmentKind, Channel, ConversationRef

APP_SECRET = "meta-app-secret"
VERIFY_TOKEN = "meta-verify-token"
PHONE_NUMBER_ID = "1234567890"
API_VERSION = "v21.0"
MESSAGES_URL = f"https://graph.facebook.com/{API_VERSION}/{PHONE_NUMBER_ID}/messages"


def signature(body: bytes, secret: str = APP_SECRET) -> str:
    """Return the ``X-Hub-Signature-256`` value Meta sends for ``body``."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def webhook_body(message: dict[str, object]) -> bytes:
    """Wrap one ``messages[]`` entry in the Cloud API webhook envelope."""
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550000000",
                                "phone_number_id": PHONE_NUMBER_ID,
                            },
                            "contacts": [{"profile": {"name": "Ada"}, "wa_id": "15551112222"}],
                            "messages": [message],
                        },
                    }
                ],
            }
        ],
    }
    return json.dumps(payload).encode("utf-8")


def text_message(body: str = "Hola, quiero un turno") -> dict[str, object]:
    return {
        "from": "15551112222",
        "id": "wamid.TEXT-1",
        "timestamp": "1737000000",
        "type": "text",
        "text": {"body": body},
    }


def headers_for(body: bytes, secret: str = APP_SECRET) -> dict[str, str]:
    return {"x-hub-signature-256": signature(body, secret), "content-type": "application/json"}


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


@pytest.fixture
async def gateway(http: httpx.AsyncClient) -> MetaWhatsAppGateway:
    return MetaWhatsAppGateway(
        verify_token=VERIFY_TOKEN,
        access_token="meta-access-token",
        phone_number_id=PHONE_NUMBER_ID,
        app_secret=APP_SECRET,
        api_version=API_VERSION,
        http=http,
    )


class TestParseInbound:
    async def test_text_message_becomes_inbound_message(self, gateway: MetaWhatsAppGateway) -> None:
        body = webhook_body(text_message())

        message = await gateway.parse_inbound(body, headers_for(body))

        assert message is not None
        assert message.id == "wamid.TEXT-1"
        assert message.text == "Hola, quiero un turno"
        assert message.sender_id == "15551112222"
        assert message.conversation.channel is Channel.WHATSAPP
        assert message.conversation.channel_account_id == PHONE_NUMBER_ID
        assert message.conversation.customer_id == "15551112222"
        assert message.received_at == datetime.fromtimestamp(1737000000, UTC)
        assert message.attachments == []

    async def test_signature_header_matching_is_case_insensitive(
        self, gateway: MetaWhatsAppGateway
    ) -> None:
        body = webhook_body(text_message())
        headers = {"X-Hub-Signature-256": signature(body)}

        message = await gateway.parse_inbound(body, headers)

        assert message is not None
        assert message.id == "wamid.TEXT-1"

    async def test_secret_str_credentials_are_accepted(self, http: httpx.AsyncClient) -> None:
        gateway = MetaWhatsAppGateway(
            verify_token=SecretStr(VERIFY_TOKEN),
            access_token=SecretStr("meta-access-token"),
            phone_number_id=PHONE_NUMBER_ID,
            app_secret=SecretStr(APP_SECRET),
            api_version=API_VERSION,
            http=http,
        )
        body = webhook_body(text_message())

        assert await gateway.parse_inbound(body, headers_for(body)) is not None

    async def test_rejects_payload_with_wrong_signature(self, gateway: MetaWhatsAppGateway) -> None:
        body = webhook_body(text_message())

        message = await gateway.parse_inbound(body, headers_for(body, "other-secret"))

        assert message is None

    async def test_rejects_payload_with_tampered_body(self, gateway: MetaWhatsAppGateway) -> None:
        body = webhook_body(text_message())
        headers = headers_for(body)
        tampered = webhook_body(text_message("transfer 1000 dollars"))

        assert await gateway.parse_inbound(tampered, headers) is None

    async def test_rejects_payload_without_signature_header(
        self, gateway: MetaWhatsAppGateway
    ) -> None:
        body = webhook_body(text_message())

        assert await gateway.parse_inbound(body, {}) is None

    async def test_rejects_everything_when_no_app_secret_is_configured(
        self, http: httpx.AsyncClient
    ) -> None:
        gateway = MetaWhatsAppGateway(
            verify_token=VERIFY_TOKEN,
            access_token="meta-access-token",
            phone_number_id=PHONE_NUMBER_ID,
            app_secret="",
            api_version=API_VERSION,
            http=http,
        )
        body = webhook_body(text_message())

        assert await gateway.parse_inbound(body, headers_for(body)) is None

    async def test_delivery_status_callback_is_ignored(self, gateway: MetaWhatsAppGateway) -> None:
        payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "waba-1",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {"phone_number_id": PHONE_NUMBER_ID},
                                "statuses": [
                                    {
                                        "id": "wamid.TEXT-1",
                                        "status": "delivered",
                                        "timestamp": "1737000000",
                                        "recipient_id": "15551112222",
                                    }
                                ],
                            },
                        }
                    ],
                }
            ],
        }
        body = json.dumps(payload).encode("utf-8")

        assert await gateway.parse_inbound(body, headers_for(body)) is None

    async def test_audio_message_becomes_an_attachment(self, gateway: MetaWhatsAppGateway) -> None:
        message = {
            "from": "15551112222",
            "id": "wamid.AUDIO-1",
            "timestamp": "1737000000",
            "type": "audio",
            "audio": {"id": "media-audio-1", "mime_type": "audio/ogg", "voice": True},
        }
        body = webhook_body(message)

        parsed = await gateway.parse_inbound(body, headers_for(body))

        assert parsed is not None
        assert parsed.text == ""
        assert len(parsed.attachments) == 1
        attachment = parsed.attachments[0]
        assert attachment.kind is AttachmentKind.AUDIO
        assert attachment.url == f"https://graph.facebook.com/{API_VERSION}/media-audio-1"
        assert attachment.data is None

    async def test_image_message_uses_caption_as_text(self, gateway: MetaWhatsAppGateway) -> None:
        message = {
            "from": "15551112222",
            "id": "wamid.IMAGE-1",
            "timestamp": "1737000000",
            "type": "image",
            "image": {"id": "media-image-1", "mime_type": "image/jpeg", "caption": "El auto"},
        }
        body = webhook_body(message)

        parsed = await gateway.parse_inbound(body, headers_for(body))

        assert parsed is not None
        assert parsed.text == "El auto"
        assert len(parsed.attachments) == 1
        attachment = parsed.attachments[0]
        assert attachment.kind is AttachmentKind.IMAGE
        assert attachment.url == f"https://graph.facebook.com/{API_VERSION}/media-image-1"
        assert attachment.description == "El auto"

    async def test_unsupported_message_type_is_ignored(self, gateway: MetaWhatsAppGateway) -> None:
        message = {
            "from": "15551112222",
            "id": "wamid.STICKER-1",
            "timestamp": "1737000000",
            "type": "sticker",
            "sticker": {"id": "media-sticker-1", "mime_type": "image/webp"},
        }
        body = webhook_body(message)

        assert await gateway.parse_inbound(body, headers_for(body)) is None

    async def test_malformed_body_is_ignored(self, gateway: MetaWhatsAppGateway) -> None:
        body = b"not json"

        assert await gateway.parse_inbound(body, headers_for(body)) is None


class TestSend:
    @respx.mock
    async def test_send_posts_a_text_message(self, gateway: MetaWhatsAppGateway) -> None:
        route = respx.post(MESSAGES_URL).mock(
            return_value=httpx.Response(200, json={"messages": [{"id": "wamid.OUT-1"}]})
        )
        ref = ConversationRef(
            channel=Channel.WHATSAPP,
            channel_account_id=PHONE_NUMBER_ID,
            customer_id="15551112222",
        )

        result = await gateway.send(ref, "Hola Ada")

        assert result is None
        assert route.called
        request = route.calls[0].request
        assert request.headers["authorization"] == "Bearer meta-access-token"
        assert json.loads(request.content) == {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": "15551112222",
            "type": "text",
            "text": {"preview_url": False, "body": "Hola Ada"},
        }

    @respx.mock
    async def test_send_template_posts_a_template_message(
        self, gateway: MetaWhatsAppGateway
    ) -> None:
        route = respx.post(MESSAGES_URL).mock(return_value=httpx.Response(200, json={}))
        ref = ConversationRef(
            channel=Channel.WHATSAPP,
            channel_account_id=PHONE_NUMBER_ID,
            customer_id="15551112222",
        )

        await gateway.send_template(ref, "follow_up", ["Ada", "turno"])

        assert route.called
        body = json.loads(route.calls[0].request.content)
        assert body["type"] == "template"
        assert body["to"] == "15551112222"
        assert body["template"] == {
            "name": "follow_up",
            "language": {"code": "en_US"},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": "Ada"},
                        {"type": "text", "text": "turno"},
                    ],
                }
            ],
        }

    async def test_send_propagates_http_errors(self, gateway: MetaWhatsAppGateway) -> None:
        ref = ConversationRef(
            channel=Channel.WHATSAPP,
            channel_account_id=PHONE_NUMBER_ID,
            customer_id="15551112222",
        )
        with respx.mock:
            respx.post(MESSAGES_URL).mock(return_value=httpx.Response(401, json={"error": "nope"}))

            with pytest.raises(httpx.HTTPStatusError):
                await gateway.send(ref, "Hola")


class TestVerifyChallenge:
    def test_returns_the_challenge_for_the_configured_token(
        self, gateway: MetaWhatsAppGateway
    ) -> None:
        params = {
            "hub.mode": "subscribe",
            "hub.challenge": "1158201444",
            "hub.verify_token": VERIFY_TOKEN,
        }

        assert gateway.verify_challenge({}, params) == "1158201444"

    def test_rejects_a_different_verify_token(self, gateway: MetaWhatsAppGateway) -> None:
        params = {
            "hub.mode": "subscribe",
            "hub.challenge": "1158201444",
            "hub.verify_token": "attacker",
        }

        assert gateway.verify_challenge({}, params) is None

    def test_rejects_a_non_subscribe_mode(self, gateway: MetaWhatsAppGateway) -> None:
        params = {
            "hub.mode": "unsubscribe",
            "hub.challenge": "1158201444",
            "hub.verify_token": VERIFY_TOKEN,
        }

        assert gateway.verify_challenge({}, params) is None


@respx.mock
async def test_gateway_satisfies_the_channel_gateway_contract(
    gateway: MetaWhatsAppGateway,
) -> None:
    respx.post(MESSAGES_URL).mock(return_value=httpx.Response(200, json={}))
    body = webhook_body(text_message())

    await check_channel_gateway(
        gateway,
        inbound_payload=body,
        inbound_headers=headers_for(body),
        channel=Channel.WHATSAPP,
    )
