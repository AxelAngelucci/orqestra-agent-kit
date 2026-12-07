"""In-memory ``Queue``: one buffer per conversation, debounced batches.

The debounce window is measured on an injectable clock (``time.monotonic`` by
default) so tests control time instead of sleeping. Claimed conversations stay
in flight until ``ack`` (success) or ``requeue`` (failure); a conversation that is
in flight is never handed out again, which is what keeps a burst of messages from
being processed by two workers at once.

The in-memory queue is single process only: it is the credential-free default for
local runs and tests. Deployments with more than one worker use the Redis queue.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from agent_kit.config import Settings
from agent_kit.domain.messages import ConversationRef, InboundMessage


@dataclass(slots=True)
class _Pending:
    """Messages waiting for one conversation plus when the oldest one arrived."""

    ref: ConversationRef
    messages: list[InboundMessage] = field(default_factory=list)
    first_at: float = 0.0


class MemoryQueue:
    """Process-local message queue honoring the debounce window and batch cap.

    Args:
        debounce_seconds: how long a conversation waits after its oldest pending
            message before it is handed to a worker.
        batch_size: maximum number of messages returned by one ``dequeue_batch``.
        clock: monotonic time source (injected by tests).
    """

    def __init__(
        self,
        *,
        debounce_seconds: float = 0.0,
        batch_size: int = 20,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if debounce_seconds < 0:
            raise ValueError("debounce_seconds must be >= 0")
        if batch_size <= 0:
            raise ValueError("batch_size must be > 0")
        self.debounce_seconds = debounce_seconds
        self.batch_size = batch_size
        self._clock = clock
        self._pending: dict[str, _Pending] = {}
        self._in_flight: dict[str, list[InboundMessage]] = {}
        self.dead_letters: dict[str, list[InboundMessage]] = {}
        self._dead_refs: dict[str, ConversationRef] = {}
        self._lock = asyncio.Lock()

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> MemoryQueue:
        """Build the queue from ``Settings`` (``queue_debounce_seconds``/``queue_batch_size``)."""
        return cls(
            debounce_seconds=settings.queue_debounce_seconds,
            batch_size=settings.queue_batch_size,
            clock=clock,
        )

    async def enqueue(self, ref: ConversationRef, message: InboundMessage) -> None:
        """Append a message to the conversation's pending buffer."""
        async with self._lock:
            entry = self._pending.get(ref.key)
            if entry is None:
                self._pending[ref.key] = _Pending(
                    ref=ref, messages=[message], first_at=self._clock()
                )
            else:
                entry.messages.append(message)

    async def dequeue_batch(self) -> list[tuple[ConversationRef, list[InboundMessage]]]:
        """Claim pending batches, one entry per conversation, in arrival order."""
        async with self._lock:
            now = self._clock()
            batch: list[tuple[ConversationRef, list[InboundMessage]]] = []
            remaining = self.batch_size
            ready = sorted(self._pending.items(), key=lambda item: (item[1].first_at, item[0]))
            for key, entry in ready:
                if remaining <= 0:
                    break
                if key in self._in_flight:
                    continue  # a worker still owns this conversation
                if now - entry.first_at < self.debounce_seconds:
                    continue  # still inside the debounce window
                taken = entry.messages[:remaining]
                leftover = entry.messages[remaining:]
                if leftover:
                    self._pending[key] = _Pending(ref=entry.ref, messages=leftover, first_at=now)
                else:
                    del self._pending[key]
                remaining -= len(taken)
                self._in_flight[key] = taken
                batch.append((entry.ref, taken))
            return batch

    async def ack(self, ref: ConversationRef) -> None:
        """Drop the in-flight batch of the conversation."""
        async with self._lock:
            self._in_flight.pop(ref.key, None)

    async def requeue(self, ref: ConversationRef, messages: Sequence[InboundMessage]) -> None:
        """Put messages back in front of the buffer and restart the debounce window."""
        if not messages:
            return
        async with self._lock:
            self._in_flight.pop(ref.key, None)
            now = self._clock()
            restored = list(messages)
            entry = self._pending.get(ref.key)
            if entry is None:
                self._pending[ref.key] = _Pending(ref=ref, messages=restored, first_at=now)
            else:
                entry.messages[:0] = restored
                entry.first_at = now

    async def dead_letter(self, ref: ConversationRef) -> None:
        """Move the in-flight batch of ``ref`` to the dead-letter list."""
        async with self._lock:
            messages = self._in_flight.pop(ref.key, [])
            if not messages:
                return
            self.dead_letters[ref.key] = messages
            self._dead_refs[ref.key] = ref

    async def list_dead_letters(self) -> list[tuple[ConversationRef, list[InboundMessage]]]:
        """The dead-letter batches, in insertion order."""
        return [
            (self._dead_refs[key], messages)
            for key, messages in self.dead_letters.items()
            if key in self._dead_refs
        ]

    @property
    def dead_letter_count(self) -> int:
        """How many batches are in the dead-letter list."""
        return len(self.dead_letters)


__all__ = ["MemoryQueue"]
