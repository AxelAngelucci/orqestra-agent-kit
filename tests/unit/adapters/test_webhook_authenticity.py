"""Independent authenticity probes: closed-by-default webhook verification (S7, S8)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
from urllib.parse import urlencode

import pytest
from tests.contract.support import MemoryAuditLog, MemoryConversationStore

from agent_kit.adapters.channels.sms_twilio.gateway import TwilioSMSGateway
from agent_kit.adapters.channels.whatsapp_meta.gateway import MetaWhatsAppGateway
from agent_kit.adapters.inbox.chatwoot.gateway import ChatwootWhatsAppGateway
from agent_kit.adapters.inbox.chatwoot.webhook import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    InvalidSignatureError,
    verify_signature,
)
from agent_kit.domain import AuditEventType

SECRET, TS, BODY = "s", "1768478400", b'{"event":"message_created"}'


def sig(body: bytes, secret: str = SECRET, ts: str | None = TS) -> str:
    msg = f"{ts}.".encode() + body if ts is not None else body
    return "sha256=" + hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


@pytest.mark.parametrize(
    "headers",
    [
        {SIGNATURE_HEADER: "sha256="},
        {SIGNATURE_HEADER: "sha256=zzzz"},
        {SIGNATURE_HEADER: ""},
        {SIGNATURE_HEADER: "garbage"},
        {TIMESTAMP_HEADER: TS},
        {},
    ],
)
def test_chatwoot_rejects_malformed_and_missing_headers_without_raising(headers):
    assert verify_signature(BODY, headers, SECRET, now=lambda: int(TS)) is False


def test_chatwoot_empty_secret_is_closed():
    assert (
        verify_signature(
            BODY,
            {SIGNATURE_HEADER: sig(BODY, secret=""), TIMESTAMP_HEADER: TS},
            "",
            now=lambda: int(TS),
        )
        is False
    )


def test_chatwoot_rejects_a_bare_body_signature():
    assert (
        verify_signature(BODY, {SIGNATURE_HEADER: sig(BODY, ts=None)}, SECRET, now=lambda: int(TS))
        is False
    )


def test_chatwoot_rejects_a_stale_timestamp():
    assert (
        verify_signature(
            BODY,
            {SIGNATURE_HEADER: sig(BODY), TIMESTAMP_HEADER: TS},
            SECRET,
            now=lambda: int(TS) + 301,
        )
        is False
    )


def test_chatwoot_accepts_a_fresh_timestamped_signature():
    assert (
        verify_signature(
            BODY,
            {SIGNATURE_HEADER: sig(BODY), TIMESTAMP_HEADER: TS},
            SECRET,
            now=lambda: int(TS) + 10,
        )
        is True
    )


def test_chatwoot_does_not_raise_on_non_ascii_signature_header():
    assert (
        verify_signature(
            BODY,
            {SIGNATURE_HEADER: "sha256=\u00fc", TIMESTAMP_HEADER: TS},
            SECRET,
            now=lambda: int(TS),
        )
        is False
    )


def test_meta_is_closed_when_app_secret_is_empty():
    gw = MetaWhatsAppGateway(
        verify_token="v",
        access_token="a",
        phone_number_id="1",
        app_secret="",
        http=object(),  # type: ignore[arg-type]
    )
    bad = "sha256=" + hmac.new(b"", BODY, hashlib.sha256).hexdigest()
    assert asyncio.run(gw.parse_inbound(BODY, {"X-Hub-Signature-256": bad})) is None


def test_twilio_signature_covers_every_sorted_param_and_port_variants():
    gw = TwilioSMSGateway(
        account_sid="AC1",
        auth_token="t",
        phone_number="+1",
        webhook_url="https://h/w",
        http=object(),  # type: ignore[arg-type]
    )
    params = {"From": "+1", "Body": "hi", "MessageSid": "SM1", "To": "+2"}

    def sig_for(url):
        return base64.b64encode(
            hmac.new(
                b"t",
                (url + "".join(f"{k}{params[k]}" for k in sorted(params))).encode(),
                hashlib.sha1,
            ).digest()
        ).decode()

    body = urlencode(params).encode()
    assert (
        asyncio.run(gw.parse_inbound(body, {"X-Twilio-Signature": sig_for("https://h/w")}))
        is not None
    )
    assert (
        asyncio.run(gw.parse_inbound(body, {"X-Twilio-Signature": sig_for("https://h:443/w")}))
        is not None
    )
    assert (
        asyncio.run(gw.parse_inbound(body, {"X-Twilio-Signature": sig_for("https://h/w") + "x"}))
        is None
    )


def test_a_rejected_chatwoot_delivery_is_audited_by_the_authenticity_guardrail() -> None:
    port = MemoryAuditLog()
    gateway = ChatwootWhatsAppGateway(
        client=object(),  # type: ignore[arg-type]
        store=MemoryConversationStore(),
        channel_account_id="inbox-1",
        secret=SECRET,
        clock=lambda: int(TS),
        audit=port,
    )

    with pytest.raises(InvalidSignatureError):
        asyncio.run(gateway.parse_inbound(BODY, {SIGNATURE_HEADER: sig(BODY, secret="other")}))

    events = [event for event in port.events if event.type is AuditEventType.GUARDRAIL]
    assert [event.data for event in events] == [
        {
            "guardrail": "webhook_authenticity",
            "action": "block",
            "reason": "signature_invalid",
            "severity": "warning",
        }
    ]
    assert events[0].conversation.channel_account_id == "inbox-1"


def test_a_signed_chatwoot_delivery_writes_no_guardrail_event() -> None:
    port = MemoryAuditLog()
    gateway = ChatwootWhatsAppGateway(
        client=object(),  # type: ignore[arg-type]
        store=MemoryConversationStore(),
        channel_account_id="inbox-1",
        secret=SECRET,
        clock=lambda: int(TS),
        audit=port,
    )

    payload = b'{"event":"typing_on"}'
    asyncio.run(
        gateway.parse_inbound(
            payload,
            {
                SIGNATURE_HEADER: "sha256="
                + hmac.new(
                    SECRET.encode(), f"{TS}.".encode() + payload, hashlib.sha256
                ).hexdigest(),
                TIMESTAMP_HEADER: TS,
            },
        )
    )

    assert port.events == []
