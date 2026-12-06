"""Per-customer conversation memory stored behind the ConversationStore port."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent_kit.domain.messages import ConversationRef, InboundMessage, OutboundMessage

Message = InboundMessage | OutboundMessage


@dataclass(frozen=True, slots=True)
class Conversation:
    """A conversation ref plus its stored transcript."""

    ref: ConversationRef
    history: tuple[Message, ...] = ()
    updated_at: datetime | None = None


__all__ = ["Conversation", "Message"]
