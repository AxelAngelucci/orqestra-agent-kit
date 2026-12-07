"""Twilio SMS channel gateway.

``TwilioSMSGateway`` implements ``ports.ChannelGateway`` for ``Channel.SMS``:

* ``parse_inbound`` validates the ``X-Twilio-Signature`` header using Twilio's
  documented algorithm (HMAC-SHA1 of the webhook URL followed by the alphabetically
  sorted POST parameter names and values, base64 encoded, compared with
  ``hmac.compare_digest``). The public webhook URL is configuration, because Twilio
  signs the URL it called, not the one this process sees.
* ``send`` posts to ``/2010-04-01/Accounts/{account_sid}/Messages.json``.

Inbound payloads are ``application/x-www-form-urlencoded``; status callbacks and
messages without a body return ``None``.

Signature checks follow Twilio's reference validator: the digest is accepted when it
matches the configured ``webhook_url``, or the same URL with the scheme's default
port (``:443`` for https, ``:80`` for http) added or removed, because the URL Twilio
called may carry the port while the configured one omits it (or the reverse). Every
other difference, including a non-default port, fails closed.

Limitation: only the form-encoded body is verified. Twilio's ``bodySHA256`` JSON
validation mode (``Content-Type: application/json``) is not supported, so this
gateway must be pointed at a ``form``-encoded webhook URL in the Twilio console.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from collections.abc import Mapping
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit, urlunsplit

import httpx
from pydantic import SecretStr

from agent_kit.domain import Channel, ConversationRef, InboundMessage
from agent_kit.guardrails.inbound.authenticity import WebhookAuthenticity
from agent_kit.ports.audit import AuditLog

DEFAULT_BASE_URL = "https://api.twilio.com"

#: Ports Twilio's reference validator adds or removes when comparing signatures.
DEFAULT_PORTS = {"http": "80", "https": "443"}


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


def _port_variant(url: str) -> list[str]:
    """Return ``url`` with the default port of its scheme flipped.

    An URL without a port yields the variant carrying the default port; an URL whose
    port is already the default yields the variant without it. Anything else (another
    port, a scheme without a default) yields no variant, so it stays fail-closed.
    """
    parts = urlsplit(url)
    default_port = DEFAULT_PORTS.get(parts.scheme.lower())
    if default_port is None:
        return []
    if parts.port is None:
        netloc = f"{parts.netloc}:{default_port}"
    elif str(parts.port) == default_port:
        netloc = parts.netloc.rsplit(":", 1)[0]
    else:
        return []
    return [urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))]


class TwilioSMSGateway:
    """Twilio Programmable Messaging adapter."""

    channel = Channel.SMS

    def __init__(
        self,
        *,
        account_sid: str | SecretStr,
        auth_token: str | SecretStr,
        phone_number: str,
        webhook_url: str,
        http: httpx.AsyncClient,
        base_url: str = DEFAULT_BASE_URL,
        audit: AuditLog | None = None,
    ) -> None:
        self._account_sid = _as_text(account_sid)
        self._auth_token = _as_text(auth_token)
        self._phone_number = phone_number
        self._webhook_url = webhook_url
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._audit = audit

    # --- inbound ----------------------------------------------------------
    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> InboundMessage | None:
        """Validate the Twilio signature and parse one inbound SMS.

        Returns ``None`` when the signature is missing or wrong, when no auth token
        is configured (closed by default), and for status callbacks. The signature rule
        is the inbound ``webhook_authenticity`` guardrail; this gateway keeps its own
        reaction to a block (drop the payload).
        """
        params = _form_params(payload)
        if params is None:
            return None
        if not await self._authenticity.check(payload, headers):
            return None
        if params.get("MessageStatus"):
            return None
        message_sid = params.get("MessageSid") or params.get("SmsSid")
        sender = params.get("From")
        text = params.get("Body")
        if not message_sid or not sender or not text:
            return None
        return InboundMessage(
            id=message_sid,
            conversation=ConversationRef(
                channel=Channel.SMS,
                channel_account_id=params.get("To") or self._phone_number,
                customer_id=sender,
            ),
            sender_id=sender,
            text=text,
            received_at=datetime.now(UTC),
        )

    @property
    def _authenticity(self) -> WebhookAuthenticity:
        """The inbound guardrail wrapping Twilio's URL-plus-params verifier."""
        return WebhookAuthenticity(
            self._verifies,
            channel=self.channel,
            channel_account_id=self._phone_number,
            audit=self._audit,
        )

    def _verifies(self, payload: bytes, headers: Mapping[str, str]) -> bool:
        """Closed by default: no auth token means no delivery is trusted."""
        if not self._auth_token:
            return False
        params = _form_params(payload)
        if params is None:
            return False
        return self._signature_matches(params, headers)

    def _signature_matches(self, params: Mapping[str, str], headers: Mapping[str, str]) -> bool:
        provided = _header(headers, "X-Twilio-Signature")
        if provided is None:
            return False
        # Compare bytes: ``compare_digest`` raises on non-ASCII ``str`` operands.
        provided_bytes = provided.strip().encode("utf-8")
        suffix = "".join(f"{name}{params[name]}" for name in sorted(params))
        matched = False
        for url in (self._webhook_url, *_port_variant(self._webhook_url)):
            signed = f"{url}{suffix}".encode()
            digest = hmac.new(self._auth_token.encode("utf-8"), signed, hashlib.sha1).digest()
            expected = base64.b64encode(digest)
            matched = hmac.compare_digest(expected, provided_bytes) or matched
        return matched

    # --- outbound ---------------------------------------------------------
    async def send(self, ref: ConversationRef, text: str) -> None:
        """Send an SMS with the configured number as sender."""
        response = await self._http.post(
            f"{self._base_url}/2010-04-01/Accounts/{self._account_sid}/Messages.json",
            data={"From": self._phone_number, "To": ref.customer_id, "Body": text},
            auth=(self._account_sid, self._auth_token),
        )
        response.raise_for_status()


def _form_params(payload: bytes) -> dict[str, str] | None:
    """Decode a ``application/x-www-form-urlencoded`` body into single values."""
    try:
        decoded = payload.decode("utf-8")
    except UnicodeDecodeError:
        return None
    try:
        parsed = parse_qs(decoded, keep_blank_values=True, strict_parsing=False)
    except ValueError:
        return None
    return {name: values[0] for name, values in parsed.items() if values}


__all__ = ["DEFAULT_BASE_URL", "DEFAULT_PORTS", "TwilioSMSGateway"]
