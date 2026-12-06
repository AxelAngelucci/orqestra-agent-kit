"""Messages exchanged with a customer on any channel."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from agent_kit.domain.channel import Channel


class AttachmentKind(StrEnum):
    """Kind of media attached to an inbound message."""

    AUDIO = "audio"
    IMAGE = "image"
    FILE = "file"


@dataclass(frozen=True, slots=True)
class Attachment:
    """Media attached to an inbound message.

    Exactly one of ``url`` (remote media the adapter can download) or ``data``
    (base64 payload) must be provided. ``transcription`` carries the audio-to-text
    result and ``description`` the image caption, when the adapter provides them.
    """

    kind: AttachmentKind
    url: str | None = None
    data: str | None = None
    transcription: str | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        if self.url is None and self.data is None:
            raise ValueError("attachment requires either url or data")


@dataclass(frozen=True, slots=True)
class ConversationRef:
    """Address of a conversation across channels and inboxes.

    ``channel_account_id`` identifies the receiving account (Meta phone number id,
    IMAP mailbox, Twilio number, Chatwoot inbox...). ``inbox_conversation_id`` is
    the id in the external inbox (Chatwoot) when the conversation lives there.
    """

    channel: Channel
    channel_account_id: str
    customer_id: str
    inbox_conversation_id: str | None = None

    @property
    def key(self) -> str:
        """Stable storage key for this conversation (also used as LangGraph thread id)."""
        return f"{self.channel.value}:{self.channel_account_id}:{self.customer_id}"


@dataclass(frozen=True, slots=True)
class InboundMessage:
    """A new customer message, as parsed from a channel webhook or poller."""

    id: str
    conversation: ConversationRef
    sender_id: str
    text: str
    received_at: datetime
    attachments: list[Attachment] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class OutboundMessage:
    """A reply to send back on the conversation's channel."""

    conversation: ConversationRef
    text: str
    is_template: bool = False


__all__ = [
    "Attachment",
    "AttachmentKind",
    "ConversationRef",
    "InboundMessage",
    "OutboundMessage",
]
