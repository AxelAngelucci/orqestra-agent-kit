"""Queue port: inbound message batches grouped per conversation."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from agent_kit.domain.messages import ConversationRef, InboundMessage


@runtime_checkable
class Queue(Protocol):
    """Buffers inbound messages so bursts from one customer are answered together.

    The worker dequeues batches after the debounce window in ``Settings``
    (``queue_debounce_seconds``), capped at ``queue_batch_size`` messages.
    """

    async def enqueue(self, ref: ConversationRef, message: InboundMessage) -> None:
        """Append a message to the conversation's pending buffer."""
        ...

    async def dequeue_batch(self) -> list[tuple[ConversationRef, list[InboundMessage]]]:
        """Claim and return pending messages grouped per conversation.

        Each returned conversation keeps its messages in enqueue order. Claimed
        messages stay in flight until ``ack`` or ``requeue``; a conversation is
        returned as soon as it has at least one pending message and has waited for
        the debounce window.
        """
        ...

    async def ack(self, ref: ConversationRef) -> None:
        """Drop the in-flight batch of the conversation after a successful run."""
        ...

    async def requeue(self, ref: ConversationRef, messages: Sequence[InboundMessage]) -> None:
        """Put messages back in front of the pending buffer after a failed run."""
        ...


__all__ = ["Queue"]
