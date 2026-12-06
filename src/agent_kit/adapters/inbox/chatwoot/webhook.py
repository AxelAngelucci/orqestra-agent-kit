"""Chatwoot webhook signature verification and event parsing.

Chatwoot signs a webhook delivery with HMAC-SHA256 over ``"{timestamp}.{raw body}"``
and sends the digest as ``X-Chatwoot-Signature: sha256=<hex>`` together with the
``X-Chatwoot-Timestamp`` header (Platform API ``secret`` field of a webhook, and the
same scheme used by AgentBot webhooks). Verification follows the Chatwoot
documentation strictly:

* both headers are required. A delivery signed over the bare body (older Chatwoot
  versions, reverse proxies) is rejected: without a timestamp a captured delivery
  can be replayed forever;
* the timestamp must be epoch seconds (ASCII digits only: no sign, fraction or
  padding) and no more than :data:`MAX_SKEW_SECONDS` away from the local clock, in
  either direction, which bounds the replay window;
* the digest is compared as bytes with ``hmac.compare_digest``, so a non-ASCII
  header value is a failure instead of an exception.

Verification is closed by default: an empty secret, a missing header or a malformed
header is a failure, never a pass.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

SIGNATURE_HEADER = "x-chatwoot-signature"
TIMESTAMP_HEADER = "x-chatwoot-timestamp"
SIGNATURE_PREFIX = "sha256="

#: Largest accepted distance between the signed timestamp and the local clock.
MAX_SKEW_SECONDS = 300

#: Epoch seconds as Chatwoot sends them: ASCII digits, nothing else.
_EPOCH_SECONDS = re.compile(r"[0-9]{1,19}")


class InvalidSignatureError(ValueError):
    """The delivery is not signed with the configured webhook secret.

    An HTTP layer should answer ``401``; the message never includes the secret.
    """


class ChatwootEventKind(StrEnum):
    """Webhook event names the agent reacts to."""

    MESSAGE_CREATED = "message_created"
    MESSAGE_UPDATED = "message_updated"
    CONVERSATION_STATUS_CHANGED = "conversation_status_changed"
    CONTACT_UPDATED = "contact_updated"


def verify_signature(
    payload: bytes,
    headers: Mapping[str, str],
    secret: str,
    now: Callable[[], float] | None = None,
) -> bool:
    """Return ``True`` only for a fresh delivery signed with ``secret``.

    Args:
        payload: raw request body, exactly as received (never re-serialized JSON).
        headers: request headers; the signature/timestamp lookup is case-insensitive.
        secret: webhook secret configured in Chatwoot.
        now: clock in epoch seconds, injectable so tests do not depend on the wall
            clock (defaults to ``time.time``).
    """
    if not secret:
        return False

    signature = header_value(headers, SIGNATURE_HEADER)
    if not signature:
        return False
    digest = signature.strip()
    if digest.lower().startswith(SIGNATURE_PREFIX):
        digest = digest[len(SIGNATURE_PREFIX) :]
    digest = digest.strip()
    if not digest:
        return False

    timestamp = header_value(headers, TIMESTAMP_HEADER)
    if timestamp is None:
        return False
    signed_at = _epoch_seconds(timestamp)
    if signed_at is None:
        return False
    clock = now if now is not None else time.time
    if abs(float(clock()) - signed_at) > MAX_SKEW_SECONDS:
        return False

    expected = hmac.new(
        secret.encode("utf-8"), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    # Compare bytes: ``compare_digest`` raises on non-ASCII ``str`` operands.
    return hmac.compare_digest(expected.encode("utf-8"), digest.lower().encode("utf-8"))


def _epoch_seconds(timestamp: str) -> int | None:
    """Return ``timestamp`` as epoch seconds, or ``None`` when it is not one."""
    if _EPOCH_SECONDS.fullmatch(timestamp) is None:
        return None
    return int(timestamp)


def header_value(headers: Mapping[str, str], name: str) -> str | None:
    """Case-insensitive single header lookup (HTTP header names are not case sensitive)."""
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def parse_event(payload: bytes) -> ChatwootEvent:
    """Parse a webhook body into a :class:`ChatwootEvent`.

    Raises:
        ValueError: when the body is not a JSON object or the event is not one the
            agent reacts to. Callers treat that as "not a new customer message".
    """
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as error:
        raise ValueError(f"chatwoot webhook payload is not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("chatwoot webhook payload must be a JSON object")
    raw = dict(data)
    event_name = as_str(raw.get("event"))
    try:
        kind = ChatwootEventKind(event_name or "")
    except ValueError:
        raise ValueError(f"unsupported chatwoot webhook event: {event_name!r}") from None
    return ChatwootEvent(kind=kind, raw=raw)


@dataclass(frozen=True, slots=True)
class ChatwootEvent:
    """A parsed Chatwoot webhook delivery.

    ``raw`` keeps the whole payload so adapters can read fields this class does not
    model yet; the typed properties cover what the inbox, channel and CRM adapters
    need and never raise on missing or unexpected fields.
    """

    kind: ChatwootEventKind
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def message_id(self) -> str | None:
        """Id of the message a message event refers to."""
        return as_str(self.raw.get("id"))

    @property
    def content(self) -> str:
        """Message text, empty when Chatwoot sent an attachment without a caption."""
        return as_str(self.raw.get("content")) or ""

    @property
    def message_type(self) -> str | None:
        """``incoming``, ``outgoing`` or ``template``."""
        return as_str(self.raw.get("message_type"))

    @property
    def is_private(self) -> bool:
        """Whether the message is an internal note (never a customer message)."""
        return bool(self.raw.get("private"))

    @property
    def conversation_id(self) -> str | None:
        """Chatwoot conversation id."""
        return as_str(self.conversation.get("id")) or as_str(self.raw.get("conversation_id"))

    @property
    def conversation_status(self) -> str | None:
        """Conversation status: ``pending`` (bot), ``open`` (human), ``resolved``..."""
        return as_str(self.conversation.get("status")) or as_str(self.raw.get("status"))

    @property
    def inbox_id(self) -> str | None:
        """Inbox the conversation belongs to (the WhatsApp inbox)."""
        return as_str(self.conversation.get("inbox_id")) or as_str(
            as_dict(self.raw.get("inbox")).get("id")
        )

    @property
    def contact_id(self) -> str | None:
        """Chatwoot contact id of the customer."""
        return as_str(self.contact.get("id"))

    @property
    def contact_phone(self) -> str | None:
        """Customer phone number as Chatwoot stores it."""
        return as_str(self.contact.get("phone_number"))

    @property
    def sender_id(self) -> str | None:
        """Id of the message sender (falls back to the contact id)."""
        return as_str(as_dict(self.raw.get("sender")).get("id")) or self.contact_id

    @property
    def sender_type(self) -> str | None:
        """Sender kind: ``Contact``, ``User``, ``AgentBot``..."""
        return as_str(as_dict(self.raw.get("sender")).get("type"))

    @property
    def attachments(self) -> list[dict[str, Any]]:
        """Raw attachment objects (``file_type``, ``data_url``, ``transcribed_text``...)."""
        return as_dict_list(self.raw.get("attachments"))

    @property
    def received_at(self) -> datetime:
        """Event timestamp as a timezone-aware datetime (``now`` when absent)."""
        return parse_timestamp(self.raw.get("created_at"))

    @property
    def conversation(self) -> dict[str, Any]:
        """Raw conversation object of the event."""
        return as_dict(self.raw.get("conversation"))

    @property
    def contact(self) -> dict[str, Any]:
        """Raw contact object of the event."""
        return as_dict(self.raw.get("contact"))


def as_str(value: object) -> str | None:
    """Return a stripped string for numbers and strings, ``None`` otherwise."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str | int | float):
        text = str(value).strip()
        return text or None
    return None


def as_dict(value: object) -> dict[str, Any]:
    """Return ``value`` as a dict, or an empty dict when it is not one."""
    return dict(value) if isinstance(value, dict) else {}


def as_dict_list(value: object) -> list[dict[str, Any]]:
    """Return ``value`` as a list of dicts, skipping non-dict items."""
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, dict)]


def parse_timestamp(value: object) -> datetime:
    """Parse a Chatwoot timestamp (unix seconds, ISO-8601 or ``... UTC``)."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return datetime.fromtimestamp(float(value), UTC)
    text = as_str(value)
    if text is None:
        return datetime.now(UTC)
    normalized = text.replace(" UTC", "+00:00")
    if normalized.endswith(("Z", "z")):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return datetime.now(UTC)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


__all__ = [
    "MAX_SKEW_SECONDS",
    "SIGNATURE_HEADER",
    "SIGNATURE_PREFIX",
    "TIMESTAMP_HEADER",
    "ChatwootEvent",
    "ChatwootEventKind",
    "InvalidSignatureError",
    "as_dict",
    "as_dict_list",
    "as_str",
    "header_value",
    "parse_event",
    "parse_timestamp",
    "verify_signature",
]
