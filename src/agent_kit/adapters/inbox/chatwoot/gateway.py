"""Chatwoot inbox as the WhatsApp ``ChannelGateway``.

Chatwoot delivers every WhatsApp message to the agent bot through a signed webhook;
this adapter turns those deliveries into ``InboundMessage`` objects, mirrors the
conversation status into the ``ConversationStore`` (so the worker stops answering
once a human opens the conversation) and sends replies back through the REST API.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from agent_kit.adapters.inbox.chatwoot.client import ChatwootClient
from agent_kit.adapters.inbox.chatwoot.refs import (
    ChatwootConversation,
    ChatwootRefResolver,
    DefaultRefResolver,
)
from agent_kit.adapters.inbox.chatwoot.webhook import (
    ChatwootEvent,
    ChatwootEventKind,
    InvalidSignatureError,
    as_str,
    parse_event,
    verify_signature,
)
from agent_kit.domain.channel import Channel, InboxStatus
from agent_kit.domain.messages import Attachment, AttachmentKind, ConversationRef, InboundMessage
from agent_kit.guardrails.inbound.authenticity import WebhookAuthenticity
from agent_kit.ports.audit import AuditLog
from agent_kit.ports.store import ConversationStore

#: Chatwoot conversation statuses in which the bot must not answer.
HUMAN_STATUSES = frozenset({"open", "resolved", "snoozed"})

#: ``message_type`` values of a customer message (webhooks send ``incoming``; the
#: Platform API serializes the same value as ``0``).
INCOMING_MESSAGE_TYPES = frozenset({"incoming", "0"})

ATTACHMENT_KINDS = {
    "audio": AttachmentKind.AUDIO,
    "image": AttachmentKind.IMAGE,
}


@dataclass(frozen=True, slots=True)
class ChatwootWhatsAppGateway:
    """WhatsApp through a Chatwoot inbox (agent bot + signed webhook).

    Args:
        client: Chatwoot API client used to send replies.
        store: conversation store updated when a human takes over or hands back.
        channel_account_id: identified the connected WhatsApp inbox inside Chatwoot
            (it is part of the conversation key).
        secret: webhook secret; every delivery is verified against it.
        ref_resolver: optional custom mapping (defaults to a phone-keyed resolver).
        clock: wall clock in epoch seconds, used for the delivery freshness window.
        audit: audit sink that records a rejected delivery (``guardrail`` event).
    """

    client: ChatwootClient
    store: ConversationStore
    channel_account_id: str
    secret: str
    ref_resolver: ChatwootRefResolver | None = None
    clock: Callable[[], float] = time.time
    audit: AuditLog | None = None

    @property
    def channel(self) -> Channel:
        """Channel served by this gateway."""
        return Channel.WHATSAPP

    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> InboundMessage | None:
        """Parse a Chatwoot webhook delivery.

        Returns the customer message only when the delivery is signed with a fresh
        ``X-Chatwoot-Timestamp``, is a ``message_created`` of an incoming, non-private
        message and the conversation is still ``pending`` (the bot owns it).
        ``conversation_status_changed`` deliveries return ``None`` after mirroring the
        status into the store.

        The signature rule is the inbound ``webhook_authenticity`` guardrail: this
        gateway only hands it its verifier and keeps its own reaction to a block.

        Raises:
            InvalidSignatureError: when the delivery is unsigned, stale or tampered with.
        """
        if not await self._authenticity.check(payload, headers):
            raise InvalidSignatureError("chatwoot webhook signature is missing or invalid")

        try:
            event = parse_event(payload)
        except ValueError:
            return None  # not an event this gateway acts on (typing, widget...)

        if event.kind is ChatwootEventKind.CONVERSATION_STATUS_CHANGED:
            await self._apply_status(event)
            return None
        if event.kind is not ChatwootEventKind.MESSAGE_CREATED:
            return None
        return self._inbound_message(event)

    async def send(self, ref: ConversationRef, text: str) -> None:
        """Send a public reply through the Chatwoot conversation."""
        await self.client.create_message(self._resolver().chatwoot_id(ref), text)

    # --- internals --------------------------------------------------------

    @property
    def _authenticity(self) -> WebhookAuthenticity:
        """The inbound guardrail wrapping this channel's verifier."""
        return WebhookAuthenticity(
            self._verifies,
            channel=self.channel,
            channel_account_id=self.channel_account_id,
            audit=self.audit,
        )

    def _verifies(self, payload: bytes, headers: Mapping[str, str]) -> bool:
        """The Chatwoot scheme: ``HMAC-SHA256(timestamp.body)``, fresh and complete."""
        return verify_signature(payload, headers, self.secret, now=self.clock)

    def _resolver(self) -> ChatwootRefResolver:
        if self.ref_resolver is not None:
            return self.ref_resolver
        return DefaultRefResolver(channel_account_id=self.channel_account_id)

    def _conversation(self, event: ChatwootEvent) -> ChatwootConversation | None:
        conversation_id = event.conversation_id
        if conversation_id is None:
            return None
        return ChatwootConversation(
            conversation_id=conversation_id,
            contact_id=event.contact_id,
            phone=event.contact_phone,
            inbox_id=event.inbox_id,
        )

    def _inbound_message(self, event: ChatwootEvent) -> InboundMessage | None:
        """Build the inbound message, or ``None`` when a human owns the conversation."""
        if event.message_type not in INCOMING_MESSAGE_TYPES or event.is_private:
            return None  # outgoing/template messages are our own echo, notes are internal
        status = (event.conversation_status or "pending").lower()
        if status in HUMAN_STATUSES:
            return None
        conversation = self._conversation(event)
        if conversation is None:
            return None
        attachments = self._attachments(event)
        return InboundMessage(
            id=event.message_id or "",
            conversation=self._resolver().resolve(conversation),
            sender_id=event.sender_id or conversation.conversation_id,
            text=self._text(event, attachments),
            received_at=event.received_at,
            attachments=attachments,
        )

    async def _apply_status(self, event: ChatwootEvent) -> None:
        """Mirror a conversation status change into the conversation store."""
        conversation = self._conversation(event)
        if conversation is None:
            return
        value = (event.conversation_status or "").lower()
        try:
            status = InboxStatus(value)
        except ValueError:
            return  # resolved/snoozed map to no bot state
        ref = self._resolver().resolve(conversation)
        await self.store.upsert(ref)
        await self.store.set_status(ref, status)

    def _attachments(self, event: ChatwootEvent) -> list[Attachment]:
        """Map audio and image attachments, keeping Chatwoot transcriptions/captions."""
        attachments: list[Attachment] = []
        for raw in event.attachments:
            url = as_str(raw.get("data_url"))
            if url is None:
                continue
            file_type = (as_str(raw.get("file_type")) or "").lower()
            kind = ATTACHMENT_KINDS.get(file_type, AttachmentKind.FILE)
            attachments.append(
                Attachment(
                    kind=kind,
                    url=url,
                    transcription=as_str(raw.get("transcribed_text"))
                    if kind is AttachmentKind.AUDIO
                    else None,
                    description=event.content if kind is AttachmentKind.IMAGE else None,
                )
            )
        return attachments

    def _text(self, event: ChatwootEvent, attachments: list[Attachment]) -> str:
        """Message text, falling back to the media transcription/caption."""
        if event.content:
            return event.content
        for attachment in attachments:
            for candidate in (attachment.transcription, attachment.description):
                if candidate:
                    return candidate
        return ""


__all__ = [
    "ATTACHMENT_KINDS",
    "HUMAN_STATUSES",
    "INCOMING_MESSAGE_TYPES",
    "ChatwootWhatsAppGateway",
]
