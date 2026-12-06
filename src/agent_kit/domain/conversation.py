"""Per-customer conversation memory stored behind the ConversationStore port."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from agent_kit.domain.channel import InboxStatus
from agent_kit.domain.messages import ConversationRef, InboundMessage, OutboundMessage

Message = InboundMessage | OutboundMessage


@dataclass(frozen=True, slots=True)
class Conversation:
    """A conversation ref plus its stored transcript.

    ``status`` mirrors the inbox state cycle: ``PENDING`` means the agent answers,
    ``OPEN`` means a human is in control and the worker must not run the agent.
    """

    ref: ConversationRef
    history: tuple[Message, ...] = ()
    updated_at: datetime | None = None
    status: InboxStatus = InboxStatus.PENDING


__all__ = ["Conversation", "Message"]
