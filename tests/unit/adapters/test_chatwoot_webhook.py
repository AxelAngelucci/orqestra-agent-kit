"""Chatwoot webhook signature verification and event parsing."""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime

import pytest

from agent_kit.adapters.inbox.chatwoot.webhook import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    ChatwootEvent,
    ChatwootEventKind,
    parse_event,
    verify_signature,
)

SECRET = "chatwoot-webhook-secret"
TIMESTAMP = "1768478400"


def _signature(body: bytes, secret: str = SECRET, timestamp: str | None = TIMESTAMP) -> str:
    """Sign ``body`` the way Chatwoot signs webhook deliveries."""
    message = f"{timestamp}.{body.decode()}".encode() if timestamp else body
    digest = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def message_payload(**overrides: object) -> bytes:
    """Build a ``message_created`` webhook body for a pending WhatsApp conversation."""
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


def test_valid_signature_passes() -> None:
    body = message_payload()
    headers = {
        SIGNATURE_HEADER: _signature(body),
        TIMESTAMP_HEADER: TIMESTAMP,
    }

    assert verify_signature(body, headers, SECRET) is True


def test_signature_of_the_bare_body_passes_without_a_timestamp() -> None:
    body = message_payload()
    headers = {SIGNATURE_HEADER: _signature(body, timestamp=None)}

    assert verify_signature(body, headers, SECRET) is True


def test_header_lookup_is_case_insensitive() -> None:
    body = message_payload()
    headers = {
        "X-Chatwoot-Signature": _signature(body),
        "X-Chatwoot-Timestamp": TIMESTAMP,
    }

    assert verify_signature(body, headers, SECRET) is True


def test_tampered_body_fails() -> None:
    body = message_payload()
    headers = {SIGNATURE_HEADER: _signature(body), TIMESTAMP_HEADER: TIMESTAMP}
    tampered = message_payload(content="Hola, me interesa el sedan. Y un descuento.")

    assert verify_signature(tampered, headers, SECRET) is False


def test_wrong_secret_fails() -> None:
    body = message_payload()
    headers = {
        SIGNATURE_HEADER: _signature(body, secret="other-secret"),
        TIMESTAMP_HEADER: TIMESTAMP,
    }

    assert verify_signature(body, headers, SECRET) is False


def test_missing_signature_header_fails() -> None:
    body = message_payload()

    assert verify_signature(body, {TIMESTAMP_HEADER: TIMESTAMP}, SECRET) is False
    assert verify_signature(body, {SIGNATURE_HEADER: "not-a-signature"}, SECRET) is False


def test_empty_secret_fails_closed() -> None:
    body = message_payload()
    headers = {SIGNATURE_HEADER: _signature(body, secret=""), TIMESTAMP_HEADER: TIMESTAMP}

    assert verify_signature(body, headers, "") is False


def test_malformed_signature_header_fails_without_raising() -> None:
    body = message_payload()

    assert verify_signature(body, {SIGNATURE_HEADER: "sha256="}, SECRET) is False
    assert verify_signature(body, {SIGNATURE_HEADER: "sha256=zzzz"}, SECRET) is False
    assert verify_signature(body, {SIGNATURE_HEADER: ""}, SECRET) is False


def test_parse_message_created_event() -> None:
    event = parse_event(message_payload())

    assert isinstance(event, ChatwootEvent)
    assert event.kind is ChatwootEventKind.MESSAGE_CREATED
    assert event.message_id == "101"
    assert event.content == "Hola, me interesa el sedan"
    assert event.message_type == "incoming"
    assert event.is_private is False
    assert event.conversation_id == "42"
    assert event.conversation_status == "pending"
    assert event.contact_id == "7"
    assert event.contact_phone == "+15550001111"
    assert event.inbox_id == "3"
    assert event.received_at == datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def test_parse_conversation_status_changed_event() -> None:
    body = json.dumps(
        {
            "event": "conversation_status_changed",
            "id": 42,
            "status": "open",
            "conversation": {"id": 42, "status": "open", "inbox_id": 3},
            "contact": {"id": 7, "phone_number": "+15550001111"},
        }
    ).encode()

    event = parse_event(body)

    assert event.kind is ChatwootEventKind.CONVERSATION_STATUS_CHANGED
    assert event.conversation_id == "42"
    assert event.conversation_status == "open"


def test_parse_message_updated_event() -> None:
    event = parse_event(message_payload(event="message_updated"))

    assert event.kind is ChatwootEventKind.MESSAGE_UPDATED


def test_parse_contact_updated_event() -> None:
    body = json.dumps(
        {"event": "contact_updated", "id": 7, "contact": {"id": 7, "phone_number": "+1555"}}
    ).encode()

    event = parse_event(body)

    assert event.kind is ChatwootEventKind.CONTACT_UPDATED
    assert event.contact_phone == "+1555"


def test_parse_rejects_unknown_events_and_non_objects() -> None:
    with pytest.raises(ValueError, match="unsupported chatwoot webhook event"):
        parse_event(json.dumps({"event": "webwidget_triggered"}).encode())

    with pytest.raises(ValueError, match="must be a JSON object"):
        parse_event(b'"just-a-string"')

    with pytest.raises(ValueError):
        parse_event(b"not-json")
