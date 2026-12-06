"""ChannelGateway port: one adapter per customer-facing transport."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agent_kit.domain.channel import Channel
from agent_kit.domain.messages import ConversationRef, InboundMessage


@runtime_checkable
class ChannelGateway(Protocol):
    """Turns channel payloads into inbound messages and sends replies back.

    One implementation exists per channel (WhatsApp via Chatwoot, WhatsApp via the
    Meta Cloud API, IMAP/SMTP email, Twilio SMS). Adapters never import each other.
    """

    channel: Channel

    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> InboundMessage | None:
        """Parse a raw payload (webhook body or fetched mail).

        Returns ``None`` when the payload is not a new customer message (delivery
        receipts, status callbacks, the account's own echo, duplicate retries...).
        Headers are the raw HTTP headers for webhook channels; pollers may pass an
        empty mapping.
        """
        ...

    async def send(self, ref: ConversationRef, text: str) -> None:
        """Deliver ``text`` to the conversation on this channel."""
        ...


__all__ = ["ChannelGateway"]
