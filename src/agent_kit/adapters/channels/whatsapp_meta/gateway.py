"""WhatsApp Cloud API (Meta) channel gateway.

``MetaWhatsAppGateway`` is the direct WhatsApp transport (the alternative to going
through Chatwoot). It implements ``ports.ChannelGateway`` for
``Channel.WHATSAPP``:

* ``parse_inbound`` verifies the ``X-Hub-Signature-256`` header (HMAC-SHA256 over the
  *raw* body with the app secret, compared with ``hmac.compare_digest``) and fails
  closed: without a configured app secret every payload is dropped. Delivery
  receipts, unknown message types and malformed payloads return ``None``.
* ``send`` posts a text message; ``send_template`` sends a pre-approved template,
  which is the only way to reach a customer outside the 24-hour window.
* ``verify_challenge`` answers the ``GET`` webhook verification challenge.

Media messages carry a media id, not a URL, so the attachment ``url`` points at the
Graph media node (``{base}/{version}/{media_id}``); resolving it needs the access
token configured here.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import httpx
from pydantic import SecretStr

from agent_kit.domain import (
    Attachment,
    AttachmentKind,
    Channel,
    ConversationRef,
    InboundMessage,
)
from agent_kit.guardrails.inbound.authenticity import WebhookAuthenticity
from agent_kit.ports.audit import AuditLog

DEFAULT_BASE_URL = "https://graph.facebook.com"

#: Message types this gateway turns into inbound messages.
SUPPORTED_TYPES = frozenset({"text", "audio", "image"})


def _as_text(value: str | SecretStr) -> str:
    """Return the plain value of a setting that may be a ``SecretStr``."""
    return value.get_secret_value() if isinstance(value, SecretStr) else value


def _header(headers: Mapping[str, str], name: str) -> str | None:
    """Case-insensitive header lookup for raw HTTP headers."""
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


def _changes(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Flatten ``entry[].changes[]`` of a webhook envelope."""
    changes: list[Mapping[str, Any]] = []
    for entry in payload.get("entry") or []:
        if not isinstance(entry, Mapping):
            continue
        for change in entry.get("changes") or []:
            if isinstance(change, Mapping):
                changes.append(change)
    return changes


class MetaWhatsAppGateway:
    """WhatsApp Cloud API adapter (Meta Graph API)."""

    channel = Channel.WHATSAPP

    def __init__(
        self,
        *,
        verify_token: str | SecretStr,
        access_token: str | SecretStr,
        phone_number_id: str,
        app_secret: str | SecretStr,
        api_version: str = "v21.0",
        http: httpx.AsyncClient,
        base_url: str = DEFAULT_BASE_URL,
        audit: AuditLog | None = None,
    ) -> None:
        self._verify_token = _as_text(verify_token)
        self._access_token = _as_text(access_token)
        self._phone_number_id = phone_number_id
        self._app_secret = _as_text(app_secret)
        self._api_version = api_version
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._audit = audit

    # --- inbound ----------------------------------------------------------
    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> InboundMessage | None:
        """Verify the Meta signature and parse one customer message.

        Returns ``None`` when the signature does not match, when no app secret is
        configured (closed by default), or when the payload is not a new customer
        text/audio/image message. The signature rule is the inbound
        ``webhook_authenticity`` guardrail; this gateway keeps its own reaction to a
        block (drop the payload).
        """
        if not await self._authenticity.check(payload, headers):
            return None
        try:
            data = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
        if not isinstance(data, Mapping) or data.get("object") != "whatsapp_business_account":
            return None
        for change in _changes(data):
            value = change.get("value")
            if not isinstance(value, Mapping):
                continue
            metadata = value.get("metadata")
            metadata = metadata if isinstance(metadata, Mapping) else {}
            for raw in value.get("messages") or []:
                if not isinstance(raw, Mapping):
                    continue
                message = self._build_message(raw, metadata)
                if message is not None:
                    return message
        return None

    @property
    def _authenticity(self) -> WebhookAuthenticity:
        """The inbound guardrail wrapping Meta's ``X-Hub-Signature-256`` verifier."""
        return WebhookAuthenticity(
            self._verifies,
            channel=self.channel,
            channel_account_id=self._phone_number_id,
            audit=self._audit,
        )

    def _verifies(self, payload: bytes, headers: Mapping[str, str]) -> bool:
        """Closed by default: no app secret means no delivery is trusted."""
        return bool(self._app_secret) and self._signature_matches(payload, headers)

    def _signature_matches(self, payload: bytes, headers: Mapping[str, str]) -> bool:
        provided = _header(headers, "X-Hub-Signature-256")
        if provided is None:
            return False
        digest = hmac.new(self._app_secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(f"sha256={digest}", provided.strip())

    def _build_message(
        self, raw: Mapping[str, Any], metadata: Mapping[str, Any]
    ) -> InboundMessage | None:
        kind = raw.get("type")
        message_id = raw.get("id")
        sender = raw.get("from")
        if kind not in SUPPORTED_TYPES or not message_id or not sender:
            return None
        text = ""
        attachments: list[Attachment] = []
        if kind == "text":
            body = raw.get("text")
            text = str(body.get("body") or "").strip() if isinstance(body, Mapping) else ""
        elif kind == "image":
            media = raw.get("image")
            media = media if isinstance(media, Mapping) else {}
            url = self._media_url(media.get("id"))
            if url is None:
                return None
            caption = media.get("caption")
            caption_text = str(caption) if caption else None
            attachments = [Attachment(kind=AttachmentKind.IMAGE, url=url, description=caption_text)]
            text = str(caption).strip() if caption else ""
        elif kind == "audio":
            media = raw.get("audio")
            media = media if isinstance(media, Mapping) else {}
            url = self._media_url(media.get("id"))
            if url is None:
                return None
            attachments = [Attachment(kind=AttachmentKind.AUDIO, url=url)]
        if not text and not attachments:
            return None
        account_id = metadata.get("phone_number_id") or self._phone_number_id
        return InboundMessage(
            id=str(message_id),
            conversation=ConversationRef(
                channel=Channel.WHATSAPP,
                channel_account_id=str(account_id),
                customer_id=str(sender),
            ),
            sender_id=str(sender),
            text=text,
            received_at=_received_at(raw.get("timestamp")),
            attachments=attachments,
        )

    def _media_url(self, media_id: Any) -> str | None:
        if not media_id:
            return None
        return f"{self._base_url}/{self._api_version}/{media_id}"

    # --- outbound ---------------------------------------------------------
    async def send(self, ref: ConversationRef, text: str) -> None:
        """Send a free-form text message (allowed inside the 24-hour window)."""
        await self._post_message(
            ref,
            {"type": "text", "text": {"preview_url": False, "body": text}},
        )

    async def send_template(
        self,
        ref: ConversationRef,
        template_name: str,
        params: Sequence[str],
        *,
        language: str = "en_US",
    ) -> None:
        """Send a pre-approved template with positional body parameters.

        Templates are required for outbound messages outside the 24-hour customer
        service window.
        """
        template: dict[str, Any] = {"name": template_name, "language": {"code": language}}
        if params:
            template["components"] = [
                {
                    "type": "body",
                    "parameters": [{"type": "text", "text": str(param)} for param in params],
                }
            ]
        await self._post_message(ref, {"type": "template", "template": template})

    async def _post_message(self, ref: ConversationRef, message: Mapping[str, Any]) -> None:
        body: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": ref.customer_id,
            **message,
        }
        response = await self._http.post(
            self._messages_url(),
            json=body,
            headers={"Authorization": f"Bearer {self._access_token}"},
        )
        response.raise_for_status()

    def _messages_url(self) -> str:
        return f"{self._base_url}/{self._api_version}/{self._phone_number_id}/messages"

    # --- webhook verification --------------------------------------------
    def verify_challenge(self, headers: dict[str, str], params: Mapping[str, str]) -> str | None:
        """Return the ``hub.challenge`` echo when the ``GET`` verification is valid.

        Meta sends ``hub.mode=subscribe``, ``hub.challenge`` and ``hub.verify_token``
        as query parameters; the gateway must answer with the challenge as plain
        text. ``headers`` is unused for verification and kept for the webhook
        contract.
        """
        del headers
        if params.get("hub.mode") != "subscribe":
            return None
        challenge = params.get("hub.challenge")
        token = params.get("hub.verify_token")
        if not challenge or not token or not self._verify_token:
            return None
        if not hmac.compare_digest(str(token), self._verify_token):
            return None
        return str(challenge)


def _received_at(timestamp: Any) -> datetime:
    """Convert the webhook unix timestamp to an aware datetime."""
    try:
        return datetime.fromtimestamp(float(timestamp), UTC)
    except (TypeError, ValueError, OSError):
        return datetime.now(UTC)


__all__ = ["DEFAULT_BASE_URL", "SUPPORTED_TYPES", "MetaWhatsAppGateway"]
