"""Unit tests for the Twilio SMS channel gateway."""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import AsyncIterator
from urllib.parse import parse_qs, urlencode

import httpx
import pytest
import respx
from tests.contract.suite import check_channel_gateway

from agent_kit.adapters.channels.sms_twilio.gateway import TwilioSMSGateway
from agent_kit.domain import Channel, ConversationRef

ACCOUNT_SID = "AC00000000000000000000000000000000"
AUTH_TOKEN = "twilio-auth-token"
PHONE_NUMBER = "+15550000000"
WEBHOOK_URL = "https://agent.example.com/webhooks/sms"
CUSTOMER = "+15551112222"
MESSAGES_URL = f"https://api.twilio.com/2010-04-01/Accounts/{ACCOUNT_SID}/Messages.json"

# Known answer computed with the algorithm documented by Twilio (HMAC-SHA1 over the
# URL followed by the alphabetically sorted POST parameter names and values).
KNOWN_PARAMS = {
    "From": CUSTOMER,
    "Body": "Hola, quiero un turno",
    "MessageSid": "SM11111111111111111111111111111111",
    "To": PHONE_NUMBER,
}
KNOWN_SIGNATURE = "bpoJ/jXsGncltP0qFtXK3v5ECvg="


def twilio_signature(url: str, params: dict[str, str], token: str = AUTH_TOKEN) -> str:
    """Reimplement Twilio's documented signature algorithm for the tests."""
    signed = url + "".join(f"{name}{params[name]}" for name in sorted(params))
    digest = hmac.new(token.encode("utf-8"), signed.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def form_body(params: dict[str, str]) -> bytes:
    return urlencode(params).encode("utf-8")


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


@pytest.fixture
async def gateway(http: httpx.AsyncClient) -> TwilioSMSGateway:
    return TwilioSMSGateway(
        account_sid=ACCOUNT_SID,
        auth_token=AUTH_TOKEN,
        phone_number=PHONE_NUMBER,
        webhook_url=WEBHOOK_URL,
        http=http,
    )


def gateway_for(webhook_url: str, http: httpx.AsyncClient) -> TwilioSMSGateway:
    """Build a gateway whose configured public webhook URL varies."""
    return TwilioSMSGateway(
        account_sid=ACCOUNT_SID,
        auth_token=AUTH_TOKEN,
        phone_number=PHONE_NUMBER,
        webhook_url=webhook_url,
        http=http,
    )


class TestSignature:
    def test_known_signature_matches_the_documented_algorithm(self) -> None:
        # Pins the implementation to Twilio's published algorithm: URL + sorted params.
        assert twilio_signature(WEBHOOK_URL, KNOWN_PARAMS) == KNOWN_SIGNATURE
        assert twilio_signature(WEBHOOK_URL, dict(reversed(list(KNOWN_PARAMS.items())))) == (
            KNOWN_SIGNATURE
        )


class TestParseInbound:
    async def test_inbound_sms_becomes_an_inbound_message(self, gateway: TwilioSMSGateway) -> None:
        body = form_body(KNOWN_PARAMS)
        headers = {"x-twilio-signature": KNOWN_SIGNATURE}

        message = await gateway.parse_inbound(body, headers)

        assert message is not None
        assert message.id == "SM11111111111111111111111111111111"
        assert message.text == "Hola, quiero un turno"
        assert message.sender_id == CUSTOMER
        assert message.conversation.channel is Channel.SMS
        assert message.conversation.channel_account_id == PHONE_NUMBER
        assert message.conversation.customer_id == CUSTOMER
        assert message.received_at.tzinfo is not None

    async def test_signature_header_matching_is_case_insensitive(
        self, gateway: TwilioSMSGateway
    ) -> None:
        body = form_body(KNOWN_PARAMS)

        message = await gateway.parse_inbound(body, {"X-Twilio-Signature": KNOWN_SIGNATURE})

        assert message is not None

    async def test_rejects_a_payload_signed_with_another_token(
        self, gateway: TwilioSMSGateway
    ) -> None:
        body = form_body(KNOWN_PARAMS)
        headers = {"x-twilio-signature": twilio_signature(WEBHOOK_URL, KNOWN_PARAMS, "wrong")}

        assert await gateway.parse_inbound(body, headers) is None

    async def test_rejects_a_tampered_body(self, gateway: TwilioSMSGateway) -> None:
        headers = {"x-twilio-signature": KNOWN_SIGNATURE}
        tampered = form_body({**KNOWN_PARAMS, "Body": "transfer 1000 dollars"})

        assert await gateway.parse_inbound(tampered, headers) is None

    async def test_rejects_a_payload_without_signature(self, gateway: TwilioSMSGateway) -> None:
        body = form_body(KNOWN_PARAMS)

        assert await gateway.parse_inbound(body, {}) is None

    async def test_ignores_messages_without_a_body(self, gateway: TwilioSMSGateway) -> None:
        params = {k: v for k, v in KNOWN_PARAMS.items() if k != "Body"}
        body = form_body(params)
        headers = {"x-twilio-signature": twilio_signature(WEBHOOK_URL, params)}

        assert await gateway.parse_inbound(body, headers) is None

    async def test_ignores_delivery_status_callbacks(self, gateway: TwilioSMSGateway) -> None:
        params = {
            "MessageSid": "SM22222222222222222222222222222222",
            "MessageStatus": "delivered",
            "To": CUSTOMER,
            "From": PHONE_NUMBER,
        }
        body = form_body(params)
        headers = {"x-twilio-signature": twilio_signature(WEBHOOK_URL, params)}

        assert await gateway.parse_inbound(body, headers) is None

    async def test_ignores_a_malformed_body(self, gateway: TwilioSMSGateway) -> None:
        body = b"%%%not-a-form%%%"
        headers = {"x-twilio-signature": twilio_signature(WEBHOOK_URL, {})}

        assert await gateway.parse_inbound(body, headers) is None

    async def test_accepts_the_signature_of_the_same_url_with_the_default_port(
        self, http: httpx.AsyncClient
    ) -> None:
        # Twilio signs the URL it called, which may or may not carry the default port.
        body = form_body(KNOWN_PARAMS)
        signed_with_port = twilio_signature(
            "https://agent.example.com:443/webhooks/sms", KNOWN_PARAMS
        )

        assert (
            await gateway_for(WEBHOOK_URL, http).parse_inbound(
                body, {"x-twilio-signature": signed_with_port}
            )
            is not None
        )
        assert (
            await gateway_for("https://agent.example.com:443/webhooks/sms", http).parse_inbound(
                body, {"x-twilio-signature": KNOWN_SIGNATURE}
            )
            is not None
        )

    async def test_accepts_the_default_http_port_variant(self, http: httpx.AsyncClient) -> None:
        plain = "http://agent.example.com/webhooks/sms"
        body = form_body(KNOWN_PARAMS)
        signed_with_port = twilio_signature(
            "http://agent.example.com:80/webhooks/sms", KNOWN_PARAMS
        )

        assert (
            await gateway_for(plain, http).parse_inbound(
                body, {"x-twilio-signature": signed_with_port}
            )
            is not None
        )
        assert (
            await gateway_for("http://agent.example.com:80/webhooks/sms", http).parse_inbound(
                body, {"x-twilio-signature": twilio_signature(plain, KNOWN_PARAMS)}
            )
            is not None
        )

    @pytest.mark.parametrize(
        "url",
        [
            "https://agent.example.com:8443/webhooks/sms",
            "https://agent.example.com:80/webhooks/sms",
            "http://agent.example.com:443/webhooks/sms",
            "https://agent.example.com/webhooks/other",
            "https://attacker.example.com/webhooks/sms",
        ],
    )
    async def test_rejects_every_other_url_variant(
        self, gateway: TwilioSMSGateway, url: str
    ) -> None:
        body = form_body(KNOWN_PARAMS)
        headers = {"x-twilio-signature": twilio_signature(url, KNOWN_PARAMS)}

        assert await gateway.parse_inbound(body, headers) is None

    async def test_ignores_a_non_ascii_signature_header_without_raising(
        self, gateway: TwilioSMSGateway
    ) -> None:
        body = form_body(KNOWN_PARAMS)

        assert await gateway.parse_inbound(body, {"x-twilio-signature": "\u00fc"}) is None
        assert (
            await gateway.parse_inbound(body, {"x-twilio-signature": KNOWN_SIGNATURE + "\u00fc"})
            is None
        )


class TestSend:
    @respx.mock
    async def test_send_posts_a_message(self, gateway: TwilioSMSGateway) -> None:
        route = respx.post(MESSAGES_URL).mock(
            return_value=httpx.Response(201, json={"sid": "SM333"})
        )
        ref = ConversationRef(
            channel=Channel.SMS,
            channel_account_id=PHONE_NUMBER,
            customer_id=CUSTOMER,
        )

        result = await gateway.send(ref, "Hola Ada")

        assert result is None
        assert route.called
        request = route.calls[0].request
        assert request.headers["authorization"].startswith("Basic ")
        assert parse_qs(request.content.decode()) == {
            "From": [PHONE_NUMBER],
            "To": [CUSTOMER],
            "Body": ["Hola Ada"],
        }

    async def test_send_propagates_http_errors(self, gateway: TwilioSMSGateway) -> None:
        ref = ConversationRef(
            channel=Channel.SMS,
            channel_account_id=PHONE_NUMBER,
            customer_id=CUSTOMER,
        )
        with respx.mock:
            respx.post(MESSAGES_URL).mock(return_value=httpx.Response(400, json={"code": 21211}))

            with pytest.raises(httpx.HTTPStatusError):
                await gateway.send(ref, "Hola")


@respx.mock
async def test_gateway_satisfies_the_channel_gateway_contract(
    gateway: TwilioSMSGateway,
) -> None:
    respx.post(MESSAGES_URL).mock(return_value=httpx.Response(201, json={}))
    body = form_body(KNOWN_PARAMS)
    headers = {"x-twilio-signature": KNOWN_SIGNATURE}

    await check_channel_gateway(
        gateway,
        inbound_payload=body,
        inbound_headers=headers,
        channel=Channel.SMS,
    )
