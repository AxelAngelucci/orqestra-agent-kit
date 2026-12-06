"""Redis queue: protocol shape always, full behaviour against a live Redis.

``fakeredis`` is not part of ``uv.lock``, so the behavioural tests need a real
server. They are skipped with the reason below unless ``TEST_REDIS_URL`` points at
one (for example ``redis://localhost:6379/0``).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis
from tests.contract import suite as conformance

from agent_kit.adapters.queue.memory import MemoryQueue
from agent_kit.adapters.queue.redis import RedisQueue, _message_from_json, _message_to_json
from agent_kit.config import Settings
from agent_kit.domain import (
    Attachment,
    AttachmentKind,
    Channel,
    ConversationRef,
    InboundMessage,
)
from agent_kit.ports import Queue

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "")
SKIP_REASON = (
    "TEST_REDIS_URL is unset and fakeredis is not in uv.lock; "
    "run `docker run -p 6379:6379 redis:7` and export TEST_REDIS_URL=redis://localhost:6379/0"
)


def make_ref(customer_id: str) -> ConversationRef:
    return ConversationRef(
        channel=Channel.WHATSAPP, channel_account_id="acct-queue", customer_id=customer_id
    )


def make_queue() -> RedisQueue:
    return RedisQueue(TEST_REDIS_URL or "redis://localhost:6379/0", debounce_seconds=0.0)


@pytest.fixture
async def live_queue() -> AsyncIterator[RedisQueue]:
    """Queue bound to an isolated key prefix on the real Redis server."""
    if not TEST_REDIS_URL:
        pytest.skip(SKIP_REASON)
    queue = RedisQueue(
        TEST_REDIS_URL,
        debounce_seconds=0.0,
        batch_size=20,
        prefix=f"agentkit:test:{uuid.uuid4().hex}",
    )
    try:
        yield queue
    finally:
        await queue.client.flushdb()
        await queue.aclose()


def test_redis_queue_satisfies_the_queue_port() -> None:
    queue = RedisQueue("redis://localhost:6379/0", debounce_seconds=1.5, batch_size=5)

    assert isinstance(queue, Queue)
    assert queue.debounce_seconds == 1.5
    assert queue.batch_size == 5
    assert queue.claim_key(make_ref("cust-key")).startswith(queue.prefix)


async def test_queue_conformance(live_queue: RedisQueue) -> None:
    await conformance.check_queue(live_queue, [make_ref("cust-queue-1"), make_ref("cust-queue-2")])


async def test_debounce_window_holds_messages_back(live_queue: RedisQueue) -> None:
    queue = RedisQueue(
        TEST_REDIS_URL,
        debounce_seconds=60.0,
        prefix=live_queue.prefix,
        client=live_queue.client,
    )
    ref = make_ref("cust-debounce")

    await queue.enqueue(ref, conformance.make_inbound(ref, "debounce-1"))

    assert await queue.dequeue_batch() == []


async def test_a_claimed_conversation_is_not_handed_to_a_second_worker(
    live_queue: RedisQueue,
) -> None:
    ref = make_ref("cust-claim")
    await live_queue.enqueue(ref, conformance.make_inbound(ref, "claim-1"))

    first = await live_queue.dequeue_batch()
    assert [message.id for _, items in first for message in items] == ["claim-1"]

    await live_queue.enqueue(ref, conformance.make_inbound(ref, "claim-2"))
    assert await live_queue.dequeue_batch() == []

    await live_queue.ack(ref)
    second = await live_queue.dequeue_batch()
    assert [message.id for _, items in second for message in items] == ["claim-2"]


async def test_requeue_restores_messages_at_the_front(live_queue: RedisQueue) -> None:
    queue = RedisQueue(
        TEST_REDIS_URL,
        debounce_seconds=0.0,
        prefix=live_queue.prefix,
        client=live_queue.client,
    )
    ref = make_ref("cust-requeue")
    first = conformance.make_inbound(ref, "requeue-1")
    await queue.enqueue(ref, first)

    claimed = await queue.dequeue_batch()
    assert [message.id for _, items in claimed for message in items] == ["requeue-1"]

    await queue.requeue(ref, [first])
    await queue.enqueue(ref, conformance.make_inbound(ref, "requeue-2"))

    redelivered = await queue.dequeue_batch()
    assert [message.id for _, items in redelivered for message in items] == [
        "requeue-1",
        "requeue-2",
    ]


async def test_an_injected_redis_client_is_reused_and_left_open() -> None:
    client = Redis.from_url("redis://localhost:6379/0")
    closed: list[bool] = []

    async def aclose() -> None:
        closed.append(True)

    client.aclose = aclose  # type: ignore[method-assign]
    queue = RedisQueue("redis://localhost:6379/0", client=client)

    assert queue.client is client
    await queue.aclose()
    assert closed == [], "a client the queue did not create stays open"


def test_message_serialization_round_trips_attachments() -> None:
    ref = make_ref("cust-json")
    message = InboundMessage(
        id="json-1",
        conversation=ref,
        sender_id="+15550001111",
        text="voice note",
        received_at=conformance.NOW,
        attachments=[
            Attachment(
                kind=AttachmentKind.AUDIO,
                url="https://cdn.example.com/audio/1.ogg",
                transcription="Quiero cotizar un sedan",
            ),
            Attachment(kind=AttachmentKind.IMAGE, url="https://cdn.example.com/i.jpg"),
        ],
    )

    restored = _message_from_json(_message_to_json(message))

    assert restored == message


def test_keys_are_namespaced_by_prefix_and_conversation() -> None:
    queue = RedisQueue("redis://localhost:6379/0", prefix="deploy-a:queue")
    ref = make_ref("cust-keys")

    assert queue.messages_key(ref) == f"deploy-a:queue:messages:{ref.key}"
    assert queue.inflight_key(ref) == f"deploy-a:queue:inflight:{ref.key}"
    assert queue.claim_key(ref) != queue.messages_key(ref)
    assert queue.pending_key() == "deploy-a:queue:pending"
    assert queue.refs_key() == "deploy-a:queue:refs"


def test_batching_settings_come_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("QUEUE_DEBOUNCE_SECONDS", "3.5")
    monkeypatch.setenv("QUEUE_BATCH_SIZE", "7")
    monkeypatch.setenv("REDIS_URL", "redis://cache:6379/2")
    settings = Settings()

    queue = RedisQueue.from_settings(settings)
    memory = MemoryQueue.from_settings(settings)

    assert queue.debounce_seconds == 3.5
    assert queue.batch_size == 7
    assert queue.client.connection_pool.connection_kwargs["host"] == "cache"
    assert memory.debounce_seconds == 3.5
    assert memory.batch_size == 7


def test_invalid_batching_windows_are_rejected() -> None:
    with pytest.raises(ValueError, match="debounce_seconds"):
        RedisQueue("redis://localhost:6379/0", debounce_seconds=-1)
    with pytest.raises(ValueError, match="batch_size"):
        RedisQueue("redis://localhost:6379/0", batch_size=0)
    with pytest.raises(ValueError, match="batch_size"):
        MemoryQueue(batch_size=0)
