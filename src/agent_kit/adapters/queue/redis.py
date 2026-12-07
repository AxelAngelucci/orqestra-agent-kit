"""Redis-backed ``Queue``: lists plus a timestamped index, claimed per conversation.

Layout under ``prefix`` (``agentkit:queue`` by default) for conversation key ``K``:

* ``messages:K`` - list of pending messages (LPUSH front, RPUSH back).
* ``pending`` - sorted set of conversation keys scored by the enqueue time (ms) of
  the oldest pending message; the debounce window is a score cutoff.
* ``refs`` - hash from conversation key to the serialized ``ConversationRef``.
* ``inflight:K`` - list of messages claimed by a worker (dropped on ``ack``).
* ``claim:K`` - ``SET NX PX`` lease naming the worker that owns the conversation, so
  two workers can never be handed the same conversation.

The claim/read/trim sequence runs as a Lua script, so a claimed conversation is moved
to its in-flight list atomically. Claims carry a TTL: a crashed worker releases the
conversation after ``claim_ttl_seconds`` instead of blocking it forever.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, cast

from redis.asyncio import Redis

from agent_kit.config import Settings
from agent_kit.domain.channel import Channel
from agent_kit.domain.messages import (
    Attachment,
    AttachmentKind,
    ConversationRef,
    InboundMessage,
)

DEFAULT_PREFIX = "agentkit:queue"
DEFAULT_CLAIM_TTL_SECONDS = 120.0

#: Move up to ARGV[2] messages from the pending list to the in-flight list.
_CLAIM_SCRIPT = """
local items = redis.call('LRANGE', KEYS[1], 0, tonumber(ARGV[2]) - 1)
if #items == 0 then
  redis.call('ZREM', KEYS[3], ARGV[1])
  return {}
end
redis.call('LTRIM', KEYS[1], #items, -1)
for index = 1, #items do
  redis.call('RPUSH', KEYS[2], items[index])
end
if redis.call('LLEN', KEYS[1]) > 0 then
  redis.call('ZADD', KEYS[3], ARGV[3], ARGV[1])
else
  redis.call('ZREM', KEYS[3], ARGV[1])
end
return items
"""

#: Delete the claim only when the caller still owns it.
_RELEASE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
  return redis.call('DEL', KEYS[1])
end
return 0
"""


class RedisQueue:
    """Message queue shared by every worker process through Redis.

    Args:
        url: Redis URL used when no client is injected.
        debounce_seconds: how long a conversation waits after its oldest message.
        batch_size: maximum number of messages returned by one ``dequeue_batch``.
        prefix: key prefix, so several deployments can share one Redis database.
        claim_ttl_seconds: lease of a claimed conversation before another worker may
            take it over (bound for a crashed worker).
        client: optional shared Redis client (tests and deployments reuse one).
        clock: wall-clock source in seconds (injected by tests).
    """

    def __init__(
        self,
        url: str,
        *,
        debounce_seconds: float = 0.0,
        batch_size: int = 20,
        prefix: str = DEFAULT_PREFIX,
        claim_ttl_seconds: float = DEFAULT_CLAIM_TTL_SECONDS,
        client: Redis | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if debounce_seconds < 0:
            raise ValueError("debounce_seconds must be >= 0")
        if batch_size <= 0:
            raise ValueError("batch_size must be > 0")
        self._url = url
        self.debounce_seconds = debounce_seconds
        self.batch_size = batch_size
        self.prefix = prefix
        self.claim_ttl_seconds = claim_ttl_seconds
        self._clock = clock
        self._client = client
        self._owns_client = client is None
        self._owner = uuid.uuid4().hex

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        client: Redis | None = None,
        clock: Callable[[], float] = time.time,
    ) -> RedisQueue:
        """Build the queue from ``Settings`` (``redis_url`` plus the batching window)."""
        return cls(
            settings.redis_url,
            debounce_seconds=settings.queue_debounce_seconds,
            batch_size=settings.queue_batch_size,
            client=client,
            clock=clock,
        )

    @property
    def client(self) -> Redis:
        """Redis client (created on first use when none was injected)."""
        if self._client is None:
            self._client = Redis.from_url(self._url, decode_responses=True)
        return self._client

    async def aclose(self) -> None:
        """Close the Redis client when this queue created it."""
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    # --- keys -------------------------------------------------------------

    def _key(self, *parts: str) -> str:
        return ":".join((self.prefix, *parts))

    def messages_key(self, ref: ConversationRef) -> str:
        """Redis key holding the pending messages of ``ref``."""
        return self._key("messages", ref.key)

    def inflight_key(self, ref: ConversationRef) -> str:
        """Redis key holding the claimed messages of ``ref``."""
        return self._key("inflight", ref.key)

    def claim_key(self, ref: ConversationRef) -> str:
        """Redis key of the claim lease of ``ref``."""
        return self._key("claim", ref.key)

    def pending_key(self) -> str:
        """Sorted set of conversations waiting for the debounce window."""
        return self._key("pending")

    def dead_letter_key(self, ref: ConversationRef) -> str:
        """Redis key holding the dead-letter messages of ``ref``."""
        return self._key("deadletter", ref.key)

    def dead_letters_key(self) -> str:
        """Set of conversation keys that have dead-letter messages."""
        return self._key("deadletters")

    def refs_key(self) -> str:
        """Hash of serialized conversation references."""
        return self._key("refs")

    # --- Queue port -------------------------------------------------------

    async def enqueue(self, ref: ConversationRef, message: InboundMessage) -> None:
        """Append a message to the conversation's pending buffer."""
        now = self._now_ms()
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.rpush(self.messages_key(ref), _message_to_json(message))
            pipe.zadd(self.pending_key(), {ref.key: now}, nx=True)
            pipe.hset(self.refs_key(), ref.key, _ref_to_json(ref))
            await pipe.execute()

    async def dequeue_batch(self) -> list[tuple[ConversationRef, list[InboundMessage]]]:
        """Claim pending batches, one entry per conversation, oldest first."""
        now = self._now_ms()
        cutoff = now - int(self.debounce_seconds * 1000)
        candidates = await self.client.zrangebyscore(
            self.pending_key(),
            "-inf",
            cutoff,
            start=0,
            num=max(self.batch_size * 5, 10),
        )
        batch: list[tuple[ConversationRef, list[InboundMessage]]] = []
        remaining = self.batch_size
        for candidate in candidates:
            if remaining <= 0:
                break
            key = _decode(candidate)
            if not await self._claim(key):
                continue  # another worker owns this conversation
            ref = await self._load_ref(key)
            if ref is None:
                await self._release(self._claim_key_for(key))
                await self.client.zrem(self.pending_key(), key)
                continue
            raw_messages = await self.client.eval(
                _CLAIM_SCRIPT,
                3,
                self._messages_key_for(key),
                self._inflight_key_for(key),
                self.pending_key(),
                key,
                str(remaining),
                str(now),
            )
            messages = [_message_from_json(item) for item in cast(list[str], raw_messages or [])]
            if not messages:
                await self._release(self._claim_key_for(key))
                continue
            remaining -= len(messages)
            batch.append((ref, messages))
        return batch

    async def ack(self, ref: ConversationRef) -> None:
        """Drop the in-flight batch of the conversation and release its claim."""
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.delete(self.inflight_key(ref))
            pipe.hdel(self.refs_key(), ref.key)
            await pipe.execute()
        await self._release(self.claim_key(ref))

    async def requeue(self, ref: ConversationRef, messages: Sequence[InboundMessage]) -> None:
        """Put messages back in front of the buffer and restart the debounce window."""
        if not messages:
            return
        now = self._now_ms()
        payloads = [_message_to_json(message) for message in messages]
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.delete(self.inflight_key(ref))
            pipe.lpush(self.messages_key(ref), *reversed(payloads))
            pipe.hset(self.refs_key(), ref.key, _ref_to_json(ref))
            pipe.zadd(self.pending_key(), {ref.key: now})
            await pipe.execute()
        await self._release(self.claim_key(ref))

    async def dead_letter(self, ref: ConversationRef) -> None:
        """Move the in-flight batch of ``ref`` to the dead-letter list."""
        payloads = await self.client.lrange(self.inflight_key(ref), 0, -1)
        if not payloads:
            return
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.delete(self.inflight_key(ref))
            pipe.rpush(self.dead_letter_key(ref), *payloads)
            pipe.hset(self.refs_key(), ref.key, _ref_to_json(ref))
            pipe.sadd(self.dead_letters_key(), ref.key)
            await pipe.execute()
        await self._release(self.claim_key(ref))

    async def list_dead_letters(self) -> list[tuple[ConversationRef, list[InboundMessage]]]:
        """The dead-letter batches, one entry per conversation key."""
        keys = await self.client.smembers(self.dead_letters_key())
        batches: list[tuple[ConversationRef, list[InboundMessage]]] = []
        for candidate in keys:
            key = _decode(candidate)
            ref = await self._load_ref(key)
            if ref is None:
                continue
            payloads = await self.client.lrange(self._dead_letter_key_for(key), 0, -1)
            batches.append((ref, [_message_from_json(item) for item in cast(list[str], payloads)]))
        return batches

    # --- internals --------------------------------------------------------

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    def _messages_key_for(self, key: str) -> str:
        return self._key("messages", key)

    def _inflight_key_for(self, key: str) -> str:
        return self._key("inflight", key)

    def _claim_key_for(self, key: str) -> str:
        return self._key("claim", key)

    def _dead_letter_key_for(self, key: str) -> str:
        return self._key("deadletter", key)

    async def _claim(self, key: str) -> bool:
        claimed = await self.client.set(
            self._claim_key_for(key),
            self._owner,
            nx=True,
            px=max(int(self.claim_ttl_seconds * 1000), 1),
        )
        return bool(claimed)

    async def _release(self, claim_key: str) -> None:
        await self.client.eval(_RELEASE_SCRIPT, 1, claim_key, self._owner)

    async def _load_ref(self, key: str) -> ConversationRef | None:
        raw = await self.client.hget(self.refs_key(), key)
        if raw is None:
            return None
        return _ref_from_json(_decode(raw))


def _decode(value: object) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _ref_to_json(ref: ConversationRef) -> str:
    return json.dumps(
        {
            "channel": ref.channel.value,
            "channel_account_id": ref.channel_account_id,
            "customer_id": ref.customer_id,
            "inbox_conversation_id": ref.inbox_conversation_id,
        }
    )


def _ref_from_json(raw: str) -> ConversationRef:
    data: dict[str, Any] = json.loads(raw)
    return ConversationRef(
        channel=Channel(data["channel"]),
        channel_account_id=data["channel_account_id"],
        customer_id=data["customer_id"],
        inbox_conversation_id=data.get("inbox_conversation_id"),
    )


def _message_to_json(message: InboundMessage) -> str:
    return json.dumps(
        {
            "id": message.id,
            "conversation": json.loads(_ref_to_json(message.conversation)),
            "sender_id": message.sender_id,
            "text": message.text,
            "received_at": message.received_at.isoformat(),
            "attachments": [
                {
                    "kind": attachment.kind.value,
                    "url": attachment.url,
                    "data": attachment.data,
                    "transcription": attachment.transcription,
                    "description": attachment.description,
                }
                for attachment in message.attachments
            ],
        }
    )


def _message_from_json(raw: str) -> InboundMessage:
    data: dict[str, Any] = json.loads(raw)
    return InboundMessage(
        id=data["id"],
        conversation=_ref_from_json(json.dumps(data["conversation"])),
        sender_id=data["sender_id"],
        text=data["text"],
        received_at=_parse_datetime(data["received_at"]),
        attachments=[
            Attachment(
                kind=AttachmentKind(attachment["kind"]),
                url=attachment.get("url"),
                data=attachment.get("data"),
                transcription=attachment.get("transcription"),
                description=attachment.get("description"),
            )
            for attachment in data.get("attachments") or []
        ],
    )


def _parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


__all__ = ["DEFAULT_CLAIM_TTL_SECONDS", "DEFAULT_PREFIX", "RedisQueue"]
