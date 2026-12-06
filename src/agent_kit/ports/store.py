"""ConversationStore port: per-customer transcript memory."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from agent_kit.domain.channel import InboxStatus
from agent_kit.domain.conversation import Conversation, Message
from agent_kit.domain.messages import ConversationRef


@runtime_checkable
class ConversationStore(Protocol):
    """Durable conversation memory, keyed by ``ConversationRef.key``.

    It complements the LangGraph checkpointer: the checkpointer holds graph state,
    the store keeps the customer transcript that survives restarts.
    """

    async def get(self, ref: ConversationRef) -> Conversation | None:
        """Return the stored conversation, or ``None`` when it is unknown."""
        ...

    async def upsert(self, ref: ConversationRef) -> Conversation:
        """Create the conversation when missing and return the stored one."""
        ...

    async def append_history(self, ref: ConversationRef, messages: Sequence[Message]) -> None:
        """Append messages to the transcript, preserving order."""
        ...

    async def list_conversations(self) -> list[Conversation]:
        """List known conversations, for admin views and follow-up scans."""
        ...

    async def set_status(self, ref: ConversationRef, status: InboxStatus) -> None:
        """Record who is in control: ``PENDING`` (agent) or ``OPEN`` (human)."""
        ...


__all__ = ["ConversationStore"]
